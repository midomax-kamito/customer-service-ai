"""Rules (c)-(f) of the six `monitor_alerts.py` alerts: daily LLM cost, disk
usage, Meta token expiry, handoff rate. Every threshold comes from
`config.alerts` / `config.channels` — never a literal.

Rules (a) worker heartbeat and (b) webhook errors live in
`alert_redis_rules.py` (Redis-only, no DB session — the real seam this file
was split along to stay under the 200-line ceiling) and are re-exported below
so `monitor_alerts.py` and `/metrics` keep calling `alert_rules.*` unchanged.
"""

import logging
import shutil
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import Conversation
from src.channels.handoff_models import HandoffEvent
from src.channels.models import CHANNEL_INSTAGRAM, CHANNEL_MESSENGER, Channel
from src.config.schemas import AgentConfig
from src.core.alert_shared import WORKER_ALIVE_REDIS_KEY, AlertResult  # noqa: F401 re-exported
from src.core.time_utils import local_date, utc_now
from src.usage.models import ChannelDailyUsage
from src.worker.tasks.alert_redis_rules import (  # noqa: F401 re-exported
    check_webhook_errors,
    check_worker_heartbeat,
    record_webhook_error,
)

logger = logging.getLogger(__name__)

# Channel types with a Meta Graph API token that can expire — see
# `src/channels/meta/{messenger,instagram}_adapter.py`. Zalo and TikTok are
# not Meta, so `check_meta_token_expiry` filters to exactly these, keeping the
# function's name (and the alert's `triggered_by`) honest about what it checks.
META_CHANNEL_TYPES = (CHANNEL_MESSENGER, CHANNEL_INSTAGRAM)


async def check_daily_llm_cost(session: AsyncSession, config: AgentConfig) -> AlertResult:
    """(c) Same `channel_daily_usage` total the Phase 04 dashboard reads."""
    threshold = config.alerts.daily_llm_cost_threshold_vnd
    if threshold <= 0:
        return None
    today = local_date(utc_now(), tz_name=config.general.timezone)
    total = await session.scalar(
        select(func.coalesce(func.sum(ChannelDailyUsage.cost_vnd), 0)).where(
            ChannelDailyUsage.usage_date == today
        )
    )
    if total is None or total <= threshold:
        return None
    return (
        "daily_llm_cost",
        f"Chi phí LLM hôm nay ({today}) đã {total:,.0f}đ, vượt ngưỡng {threshold:,.0f}đ.",
    )


def check_disk_usage(cfg) -> AlertResult:
    """(d) `shutil.disk_usage` — stdlib, no dependency added."""
    try:
        usage = shutil.disk_usage(cfg.disk_check_path)
    except OSError as exc:
        logger.warning(
            "disk_usage_check_failed", extra={"path": cfg.disk_check_path, "error": str(exc)}
        )
        return None
    if usage.total <= 0:
        return None
    used_pct = usage.used / usage.total * 100
    if used_pct < cfg.disk_usage_threshold_pct:
        return None
    return (
        "disk_usage",
        f"Đĩa tại {cfg.disk_check_path} đã dùng {used_pct:.1f}%, "
        f"vượt ngưỡng {cfg.disk_usage_threshold_pct:.0f}%.",
    )


async def check_meta_token_expiry(session: AsyncSession, config: AgentConfig) -> AlertResult:
    """(e) Reuses `channels.token_expiry_warning_days` — the same number the
    Channels admin screen already warns with. Filtered to `META_CHANNEL_TYPES`
    (messenger, instagram): Zalo/TikTok tokens have their own lifecycle and
    should not be reported under a "meta_token_expiry" rule name."""
    warning_days = config.channels.token_expiry_warning_days
    if warning_days <= 0:
        return None
    cutoff = utc_now() + timedelta(days=warning_days)
    stmt = select(Channel.name).where(
        Channel.type.in_(META_CHANNEL_TYPES),
        Channel.is_enabled.is_(True),
        Channel.token_expires_at.is_not(None),
        Channel.token_expires_at <= cutoff,
    )
    expiring = [row for row in (await session.execute(stmt)).scalars().all()]
    if not expiring:
        return None
    return (
        "meta_token_expiry",
        f"Token sắp hết hạn trong {warning_days} ngày: {', '.join(expiring)}.",
    )


async def check_handoff_rate(session: AsyncSession, config: AgentConfig) -> AlertResult:
    """(f) Mirrors the Phase 04 dashboard's `handoff_rate`, windowed instead
    of range-picked.

    H-4 fix: numerator and denominator MUST be the same population —
    conversations CREATED in the window, non-sandbox. Counting every
    `HandoffEvent` in the window regardless of when/what its conversation was
    let a handoff on yesterday's conversation, or on an admin-preview one,
    inflate the rate past what the denominator ever counted (observed: rate
    could exceed 100%). The join+filter below pins the numerator to exactly
    the conversations the denominator counted.
    """
    cfg = config.alerts
    window_start = utc_now() - timedelta(minutes=cfg.handoff_rate_window_minutes)
    population_filter = (
        Conversation.created_at >= window_start,
        Conversation.is_sandbox.is_(False),
    )

    total_conversations = await session.scalar(
        select(func.count(Conversation.id)).where(*population_filter)
    )
    if not total_conversations or total_conversations < cfg.handoff_rate_min_conversations:
        return None

    handoffs = await session.scalar(
        select(func.count(func.distinct(HandoffEvent.conversation_id)))
        .join(Conversation, Conversation.id == HandoffEvent.conversation_id)
        .where(*population_filter)
    )
    rate_pct = (handoffs or 0) / total_conversations * 100
    if rate_pct < cfg.handoff_rate_threshold_pct:
        return None
    return (
        "handoff_rate",
        f"Tỷ lệ handoff {rate_pct:.1f}% trong {cfg.handoff_rate_window_minutes} phút qua "
        f"(ngưỡng {cfg.handoff_rate_threshold_pct:.0f}%, "
        f"{handoffs}/{total_conversations} hội thoại).",
    )
