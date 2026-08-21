"""Tell a human the bot stepped aside.

Phase 03 leaves the delivery half unbuilt on purpose: which channel to notify is
a Phase 05 question (Messenger takeover, Slack, email), and guessing now would
mean writing an integration against an API nobody has verified.

What IS built is everything around it — the `handoff_event` row, the queue hop,
the `notified_at` / `notify_result` columns — so Phase 05 fills in one function
rather than threading a new concern through the orchestrator.

Until then the task records that there was nowhere to send it, which is
honest and greppable. It does not pretend to have notified anyone.
"""

import logging

from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="notify_handoff")
async def notify_handoff(event_id: int) -> dict:
    from src.channels.handoff_models import HandoffEvent

    async with SessionFactory() as session:
        event = await session.get(HandoffEvent, event_id)
        if event is None:
            return {"skipped": "missing"}

        config = await get_active_config(session)
        targets = config.handoff.notify_targets

        if not targets:
            result = "no_targets_configured"
        else:
            # Phase 05 plugs the real senders in here.
            result = f"pending_channel_integration:{','.join(targets)}"
            logger.warning(
                "handoff_notify_not_implemented",
                extra={"event_id": event_id, "targets": len(targets)},
            )

        event.notified_at = utc_now()
        event.notify_result = result
        await session.commit()

    return {"event_id": event_id, "result": result}
