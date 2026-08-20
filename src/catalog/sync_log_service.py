"""`sync_log` lifecycle and the incremental watermark.

Split out of `sync_service.py` so the orchestration file stays readable: this
module only knows how a run is recorded, not how one is performed.

Every attempt gets a row, including the ones that decline to do anything. A run
that is skipped (lock held) or aborted (mass-deactivation guard) is exactly the
event an operator needs to see — the legacy project's silently no-op sync went
unnoticed for days because nothing was written when nothing happened.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.models import SYNC_STATUS_RUNNING, SYNC_STATUS_SUCCESS, SyncLog
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now


@dataclass(slots=True)
class SyncOutcome:
    sync_log_id: int
    status: str
    product_count: int = 0
    variant_count: int = 0
    deactivated_count: int = 0
    error_count: int = 0
    changed_product_ids: list[int] | None = None
    error_message: str | None = None


async def open_log(
    session: AsyncSession,
    mode: str,
    triggered_by: str,
    user_id: int | None,
    workspace_id: int,
) -> SyncLog:
    """Record the attempt before doing any work, and commit immediately.

    Committing up front matters: a worker killed mid-run then leaves a visible
    `running` row instead of no trace at all.
    """
    row = SyncLog(
        workspace_id=workspace_id,
        mode=mode,
        status=SYNC_STATUS_RUNNING,
        triggered_by=triggered_by,
        started_at=utc_now(),
        triggered_by_user_id=user_id,
    )
    session.add(row)
    await session.commit()
    return row


async def close_log(session: AsyncSession, row: SyncLog, outcome: SyncOutcome) -> None:
    row.status = outcome.status
    row.product_count = outcome.product_count
    row.variant_count = outcome.variant_count
    row.deactivated_count = outcome.deactivated_count
    row.error_count = outcome.error_count
    row.error_message = outcome.error_message
    row.finished_at = utc_now()
    await session.commit()


async def last_successful_started_at(
    session: AsyncSession, workspace_id: int = 1
) -> datetime | None:
    """Start time of the newest successful run — the anchor for `updated_at_min`."""
    stmt = (
        select(SyncLog.started_at)
        .where(SyncLog.workspace_id == workspace_id, SyncLog.status == SYNC_STATUS_SUCCESS)
        .order_by(SyncLog.started_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def resolve_updated_at_min(
    session: AsyncSession, config: AgentConfig, workspace_id: int
) -> str | None:
    """Watermark for an incremental run, minus a deliberate overlap.

    The overlap (`sync.incremental_overlap_minutes`) exists because our clock and
    Haravan's are not the same clock. Re-reading a few unchanged products costs
    one page; missing an edit because of two seconds of skew costs a wrong price
    in front of a customer.
    """
    anchor = await last_successful_started_at(session, workspace_id)
    if anchor is None:
        return None
    overlap = timedelta(minutes=config.sync.incremental_overlap_minutes)
    return (anchor - overlap).isoformat()
