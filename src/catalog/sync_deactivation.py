"""M19 — the guards that stand between a full sync and an empty shop.

Hiding what disappeared is the one destructive thing a sync does, so it is
gated separately from the sync itself and lives in its own file:

* **Gate 2 — no page errors.** A run whose page 3 of 40 threw did not see the
  catalogue. Anything it failed to touch is *unknown*, not missing.
* **Gate 3 — ratio.** Even a clean run refuses to deactivate more than
  `sync.mass_deactivation_abort_pct` of the active catalogue, and asks for a
  human instead. A truncated API response must not wipe the shop silently.

(Gate 1, the advisory lock, is in `sync_lock.py` — it has to wrap the whole run.)
"""

import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.catalog import catalog_repository as repo
from src.catalog.models import SYNC_STATUS_ABORTED
from src.catalog.sync_log_service import SyncOutcome
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)


async def should_deactivate(
    session: AsyncSession, started_at: datetime, config: AgentConfig, workspace_id: int
) -> tuple[bool, str | None]:
    """Gate 3. Returns (allowed, reason-when-refused)."""
    stale = await repo.count_stale_active(session, started_at, workspace_id)
    if stale == 0:
        return True, None
    active = await repo.count_active(session, workspace_id)
    if active == 0:
        return True, None

    ratio = stale / active * 100
    limit = config.sync.mass_deactivation_abort_pct
    if ratio > limit:
        return False, (
            f"Full sync định ẩn {stale}/{active} sản phẩm ({ratio:.1f}% > ngưỡng {limit}%). "
            "Đã dừng để admin kiểm tra thủ công — không ẩn sản phẩm nào."
        )
    return True, None


async def sweep_missing(
    session_factory: async_sessionmaker[AsyncSession],
    outcome: SyncOutcome,
    started_at: datetime,
    config: AgentConfig,
    workspace_id: int,
) -> None:
    """Both gates, then the actual soft delete. Mutates `outcome` in place."""
    if outcome.error_count:
        outcome.error_message = (
            f"{outcome.error_count} sản phẩm lỗi trong lần chạy này nên KHÔNG ẩn hàng biến mất "
            "(tránh ẩn oan khi dữ liệu tải về thiếu)."
        )
        return

    async with session_factory() as session:
        allowed, reason = await should_deactivate(session, started_at, config, workspace_id)
        if not allowed:
            outcome.status = SYNC_STATUS_ABORTED
            outcome.error_message = reason
            logger.error("catalog_sync_mass_deactivation_aborted", extra={"reason": reason})
            return
        outcome.deactivated_count = await repo.mark_missing_inactive(
            session, started_at, workspace_id
        )
        await session.commit()
