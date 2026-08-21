"""Tell a human the bot stepped aside, and transfer the thread if the channel can.

Two jobs, in this order and not the other:

1. **Transfer** — `pass_thread_control` where the channel supports it, so staff
   can reply inside Messenger/Instagram rather than only in our admin.
2. **Notify** — Telegram, so somebody actually knows to go and do that.

Transfer failing does NOT stop the notify. That is the whole tiering decision
from Phase 05: if Meta refuses the handover (Instagram scope not granted, token
expired, API down), the fallback is "bot stays quiet + staff are told" — which is
degraded, not broken. Skipping the notification because an API call failed is how
a customer ends up talking to nobody.

H8 — `notified_at` is only stamped once something was actually delivered. A row
that got nowhere stays NULL and `retry_handoff_notify` picks it up, because a
dropped Taskiq task must not leave a customer waiting forever.
"""

import logging

from src.channels.adapter_registry import get_adapter
from src.channels.conversation_models import Conversation
from src.channels.handoff_models import HandoffEvent
from src.channels.handoff_service import mark_human_owned
from src.channels.models import Channel
from src.channels.notify.base import HandoffNotification
from src.channels.notify.registry import deliver
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.worker.broker import broker

logger = logging.getLogger(__name__)

RESULT_MISSING = "event_missing"


@broker.task(task_name="notify_handoff")
async def notify_handoff(event_id: int) -> dict:
    async with SessionFactory() as session:
        event = await session.get(HandoffEvent, event_id)
        if event is None:
            return {"skipped": RESULT_MISSING}

        conversation = await session.get(Conversation, event.conversation_id)
        if conversation is None:
            event.notified_at = utc_now()
            event.notify_result = "conversation_missing"
            await session.commit()
            return {"event_id": event_id, "result": "conversation_missing"}

        config = await get_active_config(session, conversation.workspace_id)

        transfer_result = await _transfer(session, conversation, event, config)
        delivered, notify_result = await deliver(
            config.handoff.notify_targets,
            _to_notification(event, conversation),
            config.handoff.notify_message_template,
        )

        event.notify_result = f"transfer={transfer_result};notify={notify_result}"
        if delivered:
            event.notified_at = utc_now()
        else:
            logger.error(
                "handoff_notify_undelivered",
                extra={"event_id": event_id, "result": notify_result},
            )
        await session.commit()

    return {
        "event_id": event_id,
        "transfer": transfer_result,
        "notify": notify_result,
        "delivered": delivered,
    }


async def _transfer(session, conversation, event, config) -> str:
    """Hand the thread to the provider inbox. Never raises."""
    channel = await session.get(Channel, conversation.channel_id)
    if channel is None:
        return "channel_missing"

    adapter = get_adapter(channel, config)
    if adapter is None:
        # Web widget and friends: there is no provider inbox to pass to, and the
        # admin conversation screen is where staff answer.
        return "no_adapter"

    result = await adapter.handoff(session, conversation, reason=event.reason)
    # Whatever the provider said, a human is now the owner as far as this system
    # is concerned — the bot must not speak again until someone takes it back.
    await mark_human_owned(session, conversation)
    return result


def _to_notification(event: HandoffEvent, conversation: Conversation) -> HandoffNotification:
    return HandoffNotification(
        event_id=event.id,
        conversation_id=str(conversation.id),
        channel_type=conversation.channel_type,
        reason=event.reason,
        triggered_by=event.triggered_by,
        # A name or phone if the conversation collected one — never the message
        # text, which would put customer words on a third-party server.
        customer=conversation.customer_name or conversation.customer_phone or "",
    )
