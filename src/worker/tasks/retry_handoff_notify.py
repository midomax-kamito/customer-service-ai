"""H8 — resend handoff notifications that never landed.

`notify_handoff` stamps `notified_at` only when something was actually
delivered. Anything still NULL means one of: the Taskiq task was dropped (the
broker is at-most-once), Telegram was down, or the bot token was missing when it
ran. All three end the same way if nobody checks — a customer sitting in
`handoff_pending` while the bot stays silent and no human knows they exist.

So this cron re-runs the notify task for those rows. Re-running is safe because
`notify_handoff` is idempotent in the way that matters: passing thread control
twice is a no-op, and a duplicate Telegram message is a far smaller problem than
a customer nobody answered.

`give_up_after_hours` stops an unfixable row (a deleted chat id) from being
retried forever. It is logged at ERROR when it happens, not dropped quietly.
"""

import logging
from datetime import timedelta

from sqlalchemy import select

from src.channels.handoff_models import HandoffEvent
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.worker.broker import broker

logger = logging.getLogger(__name__)

# Not config: this is a recovery cadence, not a business value. Retrying a failed
# notification every 5 minutes for a day is the same answer for every shop.
RETRY_AFTER_MINUTES = 5
GIVE_UP_AFTER_HOURS = 24
# Both scans are bounded by this. Without a limit the abandoned query would
# re-fetch and re-log the same undeliverable rows every five minutes forever,
# and the result set would grow without bound as the table does.
MAX_PER_RUN = 50


@broker.task(task_name="retry_handoff_notify", schedule=[{"cron": "*/5 * * * *"}])
async def retry_handoff_notify() -> dict:
    now = utc_now()
    retry_before = now - timedelta(minutes=RETRY_AFTER_MINUTES)
    give_up_before = now - timedelta(hours=GIVE_UP_AFTER_HOURS)

    async with SessionFactory() as session:
        pending = (
            (
                await session.execute(
                    select(HandoffEvent.id)
                    .where(
                        HandoffEvent.notified_at.is_(None),
                        HandoffEvent.created_at < retry_before,
                        HandoffEvent.created_at > give_up_before,
                        HandoffEvent.resolved_at.is_(None),
                    )
                    .order_by(HandoffEvent.id)
                    .limit(MAX_PER_RUN)
                )
            )
            .scalars()
            .all()
        )

        abandoned = (
            (
                await session.execute(
                    select(HandoffEvent.id)
                    .where(
                        HandoffEvent.notified_at.is_(None),
                        HandoffEvent.created_at <= give_up_before,
                        HandoffEvent.resolved_at.is_(None),
                    )
                    .limit(MAX_PER_RUN)
                )
            )
            .scalars()
            .all()
        )

    requeued = 0
    for event_id in pending:
        try:
            from src.worker.tasks.notify_handoff import notify_handoff

            await notify_handoff.kiq(event_id)
            requeued += 1
        except Exception:  # noqa: BLE001
            logger.exception("handoff_notify_requeue_failed", extra={"event_id": event_id})

    if requeued:
        logger.warning("handoff_notifications_requeued", extra={"count": requeued})
    if abandoned:
        logger.error(
            "handoff_notifications_never_delivered",
            extra={"count": len(abandoned), "hours": GIVE_UP_AFTER_HOURS},
        )

    return {"requeued": requeued, "abandoned": len(abandoned)}
