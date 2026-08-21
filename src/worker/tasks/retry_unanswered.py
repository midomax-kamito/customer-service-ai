"""H10 — the sweep that makes a dead worker survivable.

`ListQueueBroker` is at-most-once: a worker that dies between BRPOP and commit
loses the task silently. The project rule (see `worker/broker.py`) is that every
task with a side effect also has a Postgres record and a cron that re-scans it.
For inbound messages that means two distinct failures, and BOTH are checked here
because they look nothing alike in the database:

1. **The turn was lost.** A `message(role=user)` exists with no assistant reply
   after it. The queue hop died, or the worker did. Re-enqueue it.
2. **The ingest was lost.** An `inbound_event` row exists with `message_id IS
   NULL` — the dedup row committed but the message did not. This one is nastier:
   Meta WILL retry the same `mid`, and the unique constraint will swallow the
   retry, so without this check the customer's message is gone forever. Nothing
   can be re-enqueued (there is no message), so it is logged at ERROR for a human
   — the payload is not stored, and inventing a reply would be worse than saying
   so.

Only conversations still `active` are touched. A conversation a human owns must
never have the bot wake up and start talking over them.
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select

from src.channels.adapter_registry import OUTBOUND_CHANNEL_TYPES
from src.channels.conversation_models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    STATUS_ACTIVE,
    Conversation,
    InboundEvent,
    Message,
)
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="retry_unanswered", schedule=[{"cron": "*/5 * * * *"}])
async def retry_unanswered() -> dict:
    async with SessionFactory() as session:
        config = await get_active_config(session)
        channels = config.channels
        now = utc_now()
        stale_before = now - timedelta(minutes=channels.unanswered_after_minutes)
        lookback = now - timedelta(hours=channels.unanswered_lookback_hours)

        stranded = await _find_stranded_messages(
            session, stale_before, lookback, channels.unanswered_max_per_run
        )
        orphans = await _count_orphaned_events(session, stale_before, lookback)

    requeued = 0
    for conversation_id, message_id, content in stranded:
        # A stranded sticker must stay a sticker: pushing it to the model on
        # recovery is the exact spend the template path exists to avoid.
        if await _requeue(conversation_id, message_id, _looks_unsupported(content)):
            requeued += 1

    if requeued:
        logger.warning("unanswered_messages_requeued", extra={"count": requeued})
    if orphans:
        # Cannot be fixed automatically: there is no message to answer, and Meta's
        # retry was already absorbed by the dedup constraint.
        logger.error("inbound_events_without_message", extra={"count": orphans})

    return {"stranded": len(stranded), "requeued": requeued, "orphaned_events": orphans}


async def _find_stranded_messages(
    session, stale_before, lookback, limit: int
) -> list[tuple[str, int, str]]:
    """Customer messages with nothing said after them.

    The `NOT EXISTS` compares on `Message.id` rather than `created_at`: two rows
    written in the same transaction can share a timestamp, and an assistant reply
    that tied with its own question would look like no reply at all.
    """
    assistant = Message.__table__.alias("assistant_reply")
    stmt = (
        select(Message.conversation_id, Message.id, Message.content)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.role == ROLE_USER,
            Message.created_at < stale_before,
            Message.created_at > lookback,
            Conversation.status == STATUS_ACTIVE,
            # ONLY channels the worker can actually reply on. The web widget
            # answers over SSE and has no adapter, so its rows would be
            # requeued and skipped forever — and because the query is
            # `ORDER BY id LIMIT n`, those permanently-stuck rows would sit at
            # the head of every run and starve the messages that CAN be saved.
            Conversation.channel_type.in_(OUTBOUND_CHANNEL_TYPES),
            ~select(assistant.c.id)
            .where(
                assistant.c.conversation_id == Message.conversation_id,
                assistant.c.role == ROLE_ASSISTANT,
                assistant.c.id > Message.id,
            )
            .exists(),
        )
        .order_by(Message.id)
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [(str(row[0]), row[1], row[2] or "") for row in rows]


def _looks_unsupported(content: str) -> bool:
    """Recover the flag the webhook passed, from what it wrote in the transcript.

    `inbound_service` records unreadable media as `[sticker]` / `[audio]`, so the
    placeholder shape is the record. Cheaper than a column, and wrong only in the
    harmless direction: a customer who literally types "[audio]" gets a template
    reply instead of a model call.
    """
    stripped = content.strip()
    return stripped.startswith("[") and stripped.endswith("]")


async def _count_orphaned_events(session, stale_before, lookback) -> int:
    """Dedup rows whose ingest transaction never produced a message."""
    return (
        await session.scalar(
            select(func.count())
            .select_from(InboundEvent)
            .where(
                InboundEvent.message_id.is_(None),
                InboundEvent.received_at < stale_before,
                InboundEvent.received_at > lookback,
            )
        )
        or 0
    )


async def _requeue(conversation_id: str, message_id: int, is_unsupported: bool) -> bool:
    try:
        from src.worker.tasks.process_inbound_message import process_inbound_message

        await process_inbound_message.kiq(conversation_id, message_id, is_unsupported)
        return True
    except Exception:  # noqa: BLE001
        logger.exception("requeue_failed", extra={"conversation_id": conversation_id})
        return False
