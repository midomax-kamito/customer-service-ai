"""Finding — or creating — the one conversation a customer owns on a channel.

Split out of `inbound_service` to keep both modules under the file-size ceiling,
and because this is where the only race in the ingest path lives.

`uq_conversation_thread` is `(channel_id, external_thread_id)`, which is the right
rule for a provider thread: on Messenger there is exactly ONE conversation with a
given person and it stays in their inbox forever. Two simultaneous first-messages
therefore collide, and the collision is handled HERE, in its own committed
transaction — never inside the caller's atomic dedup+message block, where a
rollback would take the `inbound_event` row with it and lose the message for good.
"""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.base_adapter import NormalizedMessage
from src.channels.conversation_models import STATUS_ACTIVE, STATUS_CLOSED, Conversation
from src.channels.models import Channel
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)


async def ensure_conversation(
    session: AsyncSession, channel: Channel, event: NormalizedMessage
) -> Conversation:
    """One conversation per (channel, customer) — reopened, never duplicated.

    `uq_conversation_thread` makes that a database rule, not a preference, and
    the rule is right for a provider thread: on Messenger there IS only one
    conversation with a given person, and it stays in their inbox forever.
    Starting a second row would split one visible thread across two transcripts
    and make the admin screen disagree with what the customer sees.

    So a CLOSED conversation is reopened rather than replaced. A conversation a
    human currently owns (`handoff_*`) is left exactly as it is — reopening it
    would put the bot back in a chat someone is already answering.

    Commits before returning, so the caller's atomic block starts clean and a
    lost race here cannot take the dedup row down with it.
    """
    # Captured up front: a rollback expires every object in the session, and
    # reading `channel.id` afterwards would lazy-load from inside an exception
    # handler and raise `MissingGreenlet` over the error being handled.
    channel_id = channel.id
    workspace_id = channel.workspace_id
    channel_type = channel.type

    existing = await find_thread(session, channel_id, event.sender_id)
    if existing is not None:
        if existing.status == STATUS_CLOSED:
            existing.status = STATUS_ACTIVE
            existing.handoff_reason = None
            existing.handoff_at = None
            await session.commit()
        return existing

    session.add(
        Conversation(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            channel_id=channel_id,
            channel_type=channel_type,
            external_thread_id=event.sender_id,
            external_user_id=event.sender_id,
            # A real customer surface is never sandbox, whatever else is going on.
            is_sandbox=False,
            last_message_at=utc_now(),
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        # Another delivery for the same brand-new customer committed first.
        await session.rollback()
        logger.info("conversation_create_raced", extra={"channel_id": channel_id})
        raced = await find_thread(session, channel_id, event.sender_id)
        if raced is None:
            # The constraint fired but the row is not there: something other than
            # this race broke, and guessing would hide it.
            raise
        return raced

    found = await find_thread(session, channel_id, event.sender_id)
    if found is None:
        raise RuntimeError("Vừa tạo conversation xong nhưng đọc lại không thấy")
    return found


async def find_thread(
    session: AsyncSession, channel_id: int, sender_id: str
) -> Conversation | None:
    """The existing thread for this customer, whatever its status.

    Its own function because the window between this read and the INSERT that
    follows is the race the savepoint above exists to survive — and a test can
    only reproduce that race by taking control of this lookup.
    """
    return await session.scalar(
        select(Conversation).where(
            Conversation.channel_id == channel_id,
            Conversation.external_thread_id == sender_id,
        )
    )
