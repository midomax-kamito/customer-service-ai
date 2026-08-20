"""Orchestrate one catalogue sync run.

Shape of a run:

    advisory lock -> open sync_log(running) -> page through Haravan
      -> per product: one transaction, upsert, count errors, keep going
      -> full mode only: mass-deactivation guard, then mark_missing_inactive
      -> close sync_log with real numbers

M19 turns the "hide what disappeared" step into three separate safety gates,
because the failure it prevents is a shop whose whole catalogue goes dark:

1. **Lock.** No second sync may be writing `synced_at` at the same time.
2. **No page errors.** A run whose page 3 of 40 threw did not see the catalogue,
   so anything it did not touch is unknown, not missing.
3. **Ratio.** Even a clean run refuses to deactivate more than
   `sync.mass_deactivation_abort_pct` of the active catalogue, and asks for a
   human instead. A truncated API response must not wipe the shop silently.

Gates 2 and 3 live in `sync_deactivation.py`; record-keeping in `sync_log_service.py`.
"""

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.catalog import catalog_repository as repo
from src.catalog.haravan_client import HaravanClient
from src.catalog.haravan_mapper import ProductMappingError, map_haravan_product
from src.catalog.models import (
    SYNC_MODE_FULL,
    SYNC_STATUS_FAILED,
    SYNC_STATUS_SKIPPED,
    SYNC_STATUS_SUCCESS,
    TRIGGER_CRON,
    SyncLog,
)
from src.catalog.sync_deactivation import sweep_missing
from src.catalog.sync_lock import catalog_sync_lock
from src.catalog.sync_log_service import SyncOutcome, close_log, open_log, resolve_updated_at_min
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

__all__ = ["SyncOutcome", "run_sync"]


async def _skipped_run(
    session_factory: async_sessionmaker[AsyncSession],
    mode: str,
    triggered_by: str,
    user_id: int | None,
    workspace_id: int,
) -> SyncOutcome:
    """Record a run that never started because another one holds the lock."""
    async with session_factory() as session:
        row = await open_log(session, mode, triggered_by, user_id, workspace_id)
        outcome = SyncOutcome(
            sync_log_id=row.id,
            status=SYNC_STATUS_SKIPPED,
            error_message="Một lần sync khác đang chạy — bỏ qua lần này.",
        )
        await close_log(session, row, outcome)
        return outcome


async def run_sync(
    session_factory: async_sessionmaker[AsyncSession],
    client: HaravanClient,
    config: AgentConfig,
    *,
    mode: str,
    triggered_by: str = TRIGGER_CRON,
    triggered_by_user_id: int | None = None,
    workspace_id: int = 1,
) -> SyncOutcome:
    """Run one sync. Never raises for per-product problems; only for a dead run."""
    async with (
        session_factory() as lock_session,
        catalog_sync_lock(lock_session, workspace_id) as acquired,
    ):
        if not acquired:
            return await _skipped_run(
                session_factory, mode, triggered_by, triggered_by_user_id, workspace_id
            )

        async with session_factory() as session:
            row = await open_log(session, mode, triggered_by, triggered_by_user_id, workspace_id)
            started_at, log_id = row.started_at, row.id

        updated_at_min = None
        if mode != SYNC_MODE_FULL:
            async with session_factory() as session:
                updated_at_min = await resolve_updated_at_min(session, config, workspace_id)

        outcome = await _consume_pages(
            session_factory, client, log_id, started_at, updated_at_min, workspace_id
        )

        if mode == SYNC_MODE_FULL and outcome.status != SYNC_STATUS_FAILED:
            await sweep_missing(session_factory, outcome, started_at, config, workspace_id)

        async with session_factory() as session:
            row = await session.get(SyncLog, log_id)
            row.api_call_count = client.call_count
            await close_log(session, row, outcome)

        logger.info(
            "catalog_sync_finished",
            extra={
                "mode": mode,
                "status": outcome.status,
                "products": outcome.product_count,
                "errors": outcome.error_count,
                "deactivated": outcome.deactivated_count,
                "api_calls": client.call_count,
            },
        )
        return outcome


async def _consume_pages(
    session_factory: async_sessionmaker[AsyncSession],
    client: HaravanClient,
    log_id: int,
    started_at: datetime,
    updated_at_min: str | None,
    workspace_id: int,
) -> SyncOutcome:
    """Page through Haravan, upserting each product in its own transaction."""
    outcome = SyncOutcome(sync_log_id=log_id, status=SYNC_STATUS_SUCCESS, changed_product_ids=[])
    try:
        async for raw in client.iter_products(updated_at_min=updated_at_min):
            try:
                mapped = map_haravan_product(raw)
            except ProductMappingError as exc:
                outcome.error_count += 1
                logger.warning("catalog_sync_map_failed", extra={"error": str(exc)})
                continue
            try:
                async with session_factory() as session:
                    product, variant_count = await repo.upsert_product(
                        session, mapped, started_at, workspace_id
                    )
                    await session.commit()
                    outcome.changed_product_ids.append(product.id)
                    outcome.product_count += 1
                    outcome.variant_count += variant_count
            except Exception as exc:
                outcome.error_count += 1
                logger.warning(
                    "catalog_sync_upsert_failed",
                    extra={"haravan_id": mapped.haravan_id, "error": str(exc)},
                )
    except Exception as exc:
        # A page-level failure (HTTP, auth, timeout) means the run did not see
        # the catalogue. Mark it failed so gate 2 blocks the deactivation sweep.
        outcome.status = SYNC_STATUS_FAILED
        outcome.error_count += 1
        outcome.error_message = str(exc)[:500]
        logger.error("catalog_sync_page_failed", extra={"error": str(exc)})
    return outcome
