"""Scheduled and on-demand catalogue sync.

Schedules are declared here, next to the task, but the CRON EXPRESSION IS ONLY A
BOOTSTRAP. taskiq's label source reads the label once at scheduler start, so the
task itself re-checks `config.sync.haravan_cron` on every tick and returns early
when the current minute does not match. That is what lets an admin retime the
sync with a config publish instead of a restart, which the plan requires.

H8: the queue is at-most-once, so a lost task must be recoverable. It is — every
run writes a `sync_log` row, the next cron tick simply syncs again, and the
advisory lock (M19) stops two ticks from overlapping.
"""

import logging

from src.catalog.models import (
    SYNC_MODE_FULL,
    SYNC_MODE_INCREMENTAL,
    TRIGGER_CRON,
    TRIGGER_MANUAL,
)
from src.catalog.runtime import build_haravan_client
from src.catalog.sync_service import run_sync
from src.config.resolver import get_active_config
from src.core.cron_match import cron_matches_now
from src.core.db import SessionFactory
from src.worker.broker import broker

logger = logging.getLogger(__name__)


async def _load_config():
    async with SessionFactory() as session:
        return await get_active_config(session)


async def _run(mode: str, triggered_by: str, user_id: int | None = None) -> dict:
    config = await _load_config()
    client = build_haravan_client(config)
    try:
        outcome = await run_sync(
            SessionFactory,
            client,
            config,
            mode=mode,
            triggered_by=triggered_by,
            triggered_by_user_id=user_id,
        )
    finally:
        await client.aclose()

    if outcome.changed_product_ids:
        from src.worker.tasks.embed_products import embed_products_task

        await embed_products_task.kiq(product_ids=outcome.changed_product_ids)

    return {
        "sync_log_id": outcome.sync_log_id,
        "status": outcome.status,
        "product_count": outcome.product_count,
        "error_count": outcome.error_count,
        "deactivated_count": outcome.deactivated_count,
    }


@broker.task(task_name="sync_catalog_incremental", schedule=[{"cron": "*/5 * * * *"}])
async def sync_catalog_incremental() -> dict:
    """Fires every 5 minutes; runs only on the minutes `sync.haravan_cron` allows."""
    config = await _load_config()
    if not cron_matches_now(config.sync.haravan_cron, config.general.timezone):
        return {"status": "not_due"}
    return await _run(SYNC_MODE_INCREMENTAL, TRIGGER_CRON)


@broker.task(task_name="sync_catalog_full", schedule=[{"cron": "0 * * * *"}])
async def sync_catalog_full() -> dict:
    """Hourly tick; the full sweep runs on `sync.full_sync_hour` only."""
    config = await _load_config()
    from src.core.time_utils import to_display, utc_now

    hour = to_display(utc_now(), config.general.timezone).hour
    if hour != config.sync.full_sync_hour:
        return {"status": "not_due"}
    return await _run(SYNC_MODE_FULL, TRIGGER_CRON)


@broker.task(task_name="sync_catalog_now")
async def sync_catalog_now(mode: str = SYNC_MODE_INCREMENTAL, user_id: int | None = None) -> dict:
    """What the admin "sync now" button enqueues."""
    return await _run(mode, TRIGGER_MANUAL, user_id)
