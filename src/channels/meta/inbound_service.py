"""Turn a parsed webhook event into rows, atomically.

H10 — the whole point of this module is the transaction boundary:

    BEGIN
      insert inbound_event      <- the dedup gate; unique violation stops here
      upsert  conversation
      insert  message(role=user)
      link    inbound_event.message_id
    COMMIT
    ...only then enqueue

Enqueueing before the commit is the bug this shape exists to prevent: the worker
is a separate process and would read a message that is not there yet. And writing
the dedup row in a SEPARATE transaction from the message is the other one — a
crash between the two would leave the event marked seen with nothing to show for
it, and Meta's retry of the same `mid` would be swallowed by the unique
constraint. Both rows commit together or neither does.

The webhook handler must answer in under five seconds or Meta starts
unsubscribing, so nothing slow happens here: no LLM call, no provider round trip,
just the writes above.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.base_adapter import KIND_UNSUPPORTED, NormalizedMessage
from src.channels.conversation_models import (
    ROLE_USER,
    Conversation,
    InboundEvent,
    Message,
)
from src.channels.meta.conversation_upsert import ensure_conversation
from src.channels.models import Channel
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

# What a sticker / voice note / video looks like in the transcript. An admin
# reading the conversation has to see that something arrived, even though the
# bot could not read it.
UNSUPPORTED_PLACEHOLDER = "[{kind}]"


@dataclass(frozen=True, slots=True)
class IngestOutcome:
    """What the router should do next. Nothing here is enqueued yet."""

    accepted: bool
    reason: str = ""
    conversation_id: uuid.UUID | None = None
    message_id: int | None = None
    channel_id: int | None = None
    is_unsupported: bool = False


def payload_hash(raw_body: bytes) -> str:
    return hashlib.sha256(raw_body).hexdigest()


async def find_channel(
    session: AsyncSession, channel_type: str, external_id: str
) -> Channel | None:
    """The Page / IG account the event was addressed to.

    Matched on `recipient_id`, never on `sender_id`: the sender is an
    unauthenticated stranger, and letting them pick the channel would let them
    pick whose token answers them.
    """
    return await session.scalar(
        select(Channel).where(Channel.type == channel_type, Channel.external_id == external_id)
    )


async def ingest_event(
    session: AsyncSession, event: NormalizedMessage, *, raw_hash: str = ""
) -> IngestOutcome:
    """Write one event's rows. Commits on success, rolls back on any failure."""
    channel = await find_channel(session, event.channel_type, event.recipient_id)
    if channel is None:
        # Someone else's Page pointed at our endpoint, or a channel that was
        # deleted. Nothing to write, and nothing to alarm about.
        return IngestOutcome(False, reason="channel_not_found")
    if not channel.is_enabled:
        # The operator's kill switch. Returning 200 without processing is the
        # point: Meta stays subscribed, the bot stays quiet.
        return IngestOutcome(False, reason="channel_disabled", channel_id=channel.id)

    # Read before any rollback. A rolled-back session expires its objects, and
    # touching `channel.id` afterwards triggers a lazy reload from inside an
    # exception handler — which surfaces as `MissingGreenlet` and buries the
    # error that actually happened.
    channel_id = channel.id

    # STEP 1 — the conversation, in its own committed transaction.
    #
    # Deliberately OUTSIDE the atomic block below. `uq_conversation_thread` means
    # two simultaneous first-messages from the same customer race here, and a
    # unique violation inside the atomic block would roll back the `inbound_event`
    # row with it. That is the worst possible outcome: the webhook has already
    # answered 200, so Meta's retry of that `mid` never comes, and the message is
    # gone with nothing left to find it by.
    #
    # Splitting it costs nothing, because a conversation with no message is
    # harmless — it is an empty row an admin never sees. A LOST MESSAGE is not.
    try:
        conversation = await ensure_conversation(session, channel, event)
    except Exception:
        await session.rollback()
        logger.exception("meta_conversation_upsert_failed", extra={"channel_id": channel_id})
        raise

    # STEP 2 — H10: dedup gate and the message itself, atomically.
    try:
        inbound = InboundEvent(
            channel_id=channel_id,
            external_event_id=event.dedup_key[:200],
            payload_hash=raw_hash or None,
        )
        session.add(inbound)
        await session.flush()
    except IntegrityError:
        await session.rollback()
        logger.info("meta_event_duplicate", extra={"channel_id": channel_id, "kind": event.kind})
        return IngestOutcome(False, reason="duplicate", channel_id=channel_id)

    try:
        message = await _record_customer_message(session, conversation, event)
        inbound.message_id = message.id
        await session.commit()
    except Exception:
        await session.rollback()
        logger.exception("meta_ingest_failed", extra={"channel_id": channel_id, "kind": event.kind})
        raise

    return IngestOutcome(
        accepted=True,
        conversation_id=conversation.id,
        message_id=message.id,
        channel_id=channel_id,
        is_unsupported=event.kind == KIND_UNSUPPORTED,
    )


async def _record_customer_message(
    session: AsyncSession, conversation: Conversation, event: NormalizedMessage
) -> Message:
    content = event.text or UNSUPPORTED_PLACEHOLDER.format(
        kind=event.unsupported_type or "không đọc được"
    )
    message = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ROLE_USER,
        content=content,
        external_message_id=event.external_message_id or None,
    )
    session.add(message)

    # `last_customer_message_at` is what opens Meta's 24h window, and it is
    # anchored to OUR receipt rather than the provider timestamp: a replayed old
    # event must never re-open a window that has actually closed.
    now = utc_now()
    conversation.last_message_at = now
    conversation.last_customer_message_at = now
    await session.flush()
    return message
