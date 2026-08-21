"""Hand the conversation to a human, and leave a trail saying why.

One function, called from five places (a keyword, the reply cap, the budget
ceiling, the tool, a send failure), so the state change and the audit row can
never come apart.

Two things are deliberately NOT done inline:

* **Notification is enqueued, never awaited.** Telegram being slow must not make
  the customer wait or fail the turn.
* **The provider transfer is enqueued too.** `set_handoff` runs inside the
  orchestrator's transaction; calling Meta from there would hold a database
  transaction open across a network round trip.

Ordering is what makes this safe: the conversation flips to `handoff_pending`
FIRST, so the bot is already silenced (guard 1) before anything slow happens. If
every downstream step then fails, the worst outcome is a quiet conversation
waiting in the admin list — never a bot that keeps talking over a human.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import (
    STATUS_ACTIVE,
    STATUS_HANDOFF_HUMAN,
    STATUS_HANDOFF_PENDING,
    Conversation,
)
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
            "channel_type": conversation.channel_type,
            "triggered_by": triggered_by,
            # `reason` can quote the customer, so it is not logged.
        },
    )
    await _enqueue_notify(event.id, config)
    return event


async def _enqueue_notify(event_id: int, config: AgentConfig | None) -> None:
    """Queue the notification + provider transfer.

    Imported lazily because the worker module imports the broker, and a webhook
    handler that only wants to flag a conversation should not drag Redis in.
    Failure to enqueue is logged and swallowed: the `handoff_event` row is
    already committed, and the recovery cron scans for rows with no
    `notified_at`.
    """
    if config is not None and not config.handoff.notify_targets:
        # Nothing configured to notify. The provider transfer still needs to
        # happen, so the task is queued anyway — it reports `no_targets_configured`.
        logger.warning("handoff_no_notify_targets", extra={"event_id": event_id})
    try:
        from src.worker.tasks.notify_handoff import notify_handoff

        await notify_handoff.kiq(event_id)
    except Exception:  # noqa: BLE001
        logger.exception("handoff_notify_enqueue_failed", extra={"event_id": event_id})


async def mark_human_owned(session: AsyncSession, conversation: Conversation) -> None:
    """A human now owns the thread — `pending` became `handoff_human`.

    Separate from `set_handoff` because the two answer different questions.
    `handoff_pending` means "the bot stopped"; `handoff_human` means "someone can
    actually reply". Collapsing them would make a failed transfer look like a
    staffed conversation.
    """
    conversation.status = STATUS_HANDOFF_HUMAN
    await session.flush()


async def reopen_for_bot(session: AsyncSession, conversation: Conversation) -> None:
    """Give the conversation back to the bot after staff close it out."""
    conversation.status = STATUS_ACTIVE
    conversation.handoff_reason = None
    await session.flush()
