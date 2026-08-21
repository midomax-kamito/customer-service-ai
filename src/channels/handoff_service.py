"""Hand the conversation to a human, and leave a trail saying why.

One function, called from four places (a keyword, the reply cap, the budget
ceiling, the tool), so the state change and the audit row can never come apart.

Notification is enqueued, never awaited: whatever Phase 05 plugs in — Messenger
takeover, Slack, email — must not be able to make the customer wait, or fail the
turn if it is down.
"""

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import STATUS_HANDOFF_PENDING, Conversation
from src.channels.handoff_models import HandoffEvent
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)


async def set_handoff(
    session: AsyncSession,
    conversation: Conversation,
    *,
    reason: str,
    triggered_by: str,
    config: AgentConfig | None = None,
) -> HandoffEvent:
    """Flip the conversation and record the event. Safe to call twice."""
    conversation.status = STATUS_HANDOFF_PENDING
    conversation.handoff_reason = reason[:120]
    conversation.handoff_at = utc_now()

    event = HandoffEvent(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        reason=reason[:300],
        triggered_by=triggered_by,
    )
    session.add(event)
    await session.flush()

    logger.info(
        "handoff",
        extra={
            "conversation_id": str(conversation.id),
            "triggered_by": triggered_by,
            # `reason` can quote the customer, so it is not logged.
        },
    )
    await _enqueue_notify(event.id, config)
    return event


async def _enqueue_notify(event_id: int, config: AgentConfig | None) -> None:
    """Queue the notification.

    Imported lazily because the worker module imports the broker, and a webhook
    handler that only wants to flag a conversation should not drag Redis in.
    Failure to enqueue is logged and swallowed: a missed notification is bad, a
    failed customer turn is worse.
    """
    if config is not None and not config.handoff.notify_targets:
        # Nothing configured to notify yet (targets land in Phase 05). The
        # `handoff_event` row is still the record; skip the queue round trip.
        return
    try:
        from src.worker.tasks.notify_handoff import notify_handoff

        await notify_handoff.kiq(event_id)
    except Exception:  # noqa: BLE001
        logger.exception("handoff_notify_enqueue_failed", extra={"event_id": event_id})


async def is_handed_off(session: AsyncSession, conversation_id: uuid.UUID) -> bool:
    conversation = await session.get(Conversation, conversation_id)
    return conversation is not None and conversation.status != "active"
