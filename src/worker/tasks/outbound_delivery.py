"""Delivering a reply, and what to do when it cannot be delivered.

Split out of `process_inbound_message` to keep both modules under the file-size
ceiling. The split is also the honest one: everything here answers a single
question — **if the customer cannot be sent this reply, who picks it up?**

The answer is never "nobody". A blocked send (outside the 24h window) and a
failed send (Meta refused) both end in a handoff, because a bot that goes quiet
with no one told is the worst outcome this phase can produce.
"""

import logging

from src.channels.base_adapter import SendBlocked, SendFailed
from src.channels.conversation_models import ROLE_ASSISTANT, Message
from src.channels.handoff_models import TRIGGER_ERROR, TRIGGER_TOOL
from src.channels.handoff_service import set_handoff
from src.channels.meta.send_errors import is_token_error, scrub_token
from src.channels.models import Channel
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)


async def send_reply(session, adapter, conversation, text: str, config) -> bool:
    """Deliver the reply, converting every failure into the right escalation."""
    try:
        result = await adapter.send(conversation, text)
    except SendBlocked as exc:
        # Policy, not transport. Retrying would break the rule again.
        await _escalate(
            session, conversation, config, reason=f"Không gửi được: {exc.reason}"
        )
        return False
    except SendFailed as exc:
        if is_token_error(exc):
            await _disable_channel(session, conversation, str(exc))
        await _escalate(
            session, conversation, config, reason=f"Gửi tin thất bại: {exc}", is_error=True
        )
        return False

    if result.external_message_id:
        await _stamp_external_id(session, conversation, result.external_message_id)
    await session.commit()
    return True


async def _escalate(session, conversation, config, *, reason: str, is_error: bool = False) -> None:
    await set_handoff(
        session,
        conversation,
        reason=reason,
        triggered_by=TRIGGER_ERROR if is_error else TRIGGER_TOOL,
        config=config,
    )
    await session.commit()


async def _disable_channel(session, conversation, error: str) -> None:
    """An expired token means every future send fails the same way.

    Switching the channel off stops the bot from burning through the retry budget
    on a credential nobody has replaced yet, and puts the reason somewhere the
    admin screen shows it.
    """
    channel = await session.get(Channel, conversation.channel_id)
    if channel is None:
        return
    channel.is_enabled = False
    channel.last_error = scrub_token(error)[:500]
    channel.last_error_at = utc_now()
    await session.flush()
    logger.error(
        "channel_disabled_bad_token",
        extra={"channel_id": channel.id, "channel_type": channel.type},
    )


async def _stamp_external_id(session, conversation, external_id: str) -> None:
    """Record the provider's id on our newest assistant row.

    Without it, an echo of our own reply cannot be matched back to the message we
    sent, and Phase 06 cannot line up a transcript with what the customer saw.
    """
    from sqlalchemy import select

    message = await session.scalar(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.role == ROLE_ASSISTANT)
        .order_by(Message.id.desc())
        .limit(1)
    )
    if message is not None and not message.external_message_id:
        message.external_message_id = external_id[:160]
        await session.flush()
