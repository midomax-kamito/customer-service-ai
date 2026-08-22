"""Rules (a) and (b) of the six `monitor_alerts.py` alerts: worker heartbeat
and the webhook-error counter. Split out of `alert_rules.py` to keep both
files under the 200-line ceiling, along a real seam — everything here reads
and writes Redis only, nothing here opens a DB session. `alert_rules.py`
re-exports these three names so `monitor_alerts.py` and `/metrics` keep
calling `alert_rules.*` unchanged.
"""

import logging
from datetime import datetime

from src.core.alert_shared import WORKER_ALIVE_REDIS_KEY, AlertResult
from src.core.redis_client import get_redis
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

_WEBHOOK_ERROR_KEY_PREFIX = "alerts:webhook_errors:"
# Sources with a webhook handler in this codebase. Kept as a fixed list, not
# config: it is a code fact (which handlers exist), not a business value.
_WEBHOOK_ERROR_SOURCES = ("meta", "sepay", "haravan")


async def check_worker_heartbeat(cfg) -> AlertResult:
    """(a) Compares the PREVIOUS `WORKER_ALIVE_REDIS_KEY` stamp against now,
    then overwrites it. Only fires on the run right after a worker recovers
    from a stall — see the field's docstring in `AlertsConfig` for why this
    cannot be real-time detection of a worker that is down right now.
    """
    redis = get_redis()
    previous = await redis.get(WORKER_ALIVE_REDIS_KEY)
    now = utc_now()
    await redis.set(WORKER_ALIVE_REDIS_KEY, now.isoformat())

    if not previous:
        return None
    try:
        previous_at = datetime.fromisoformat(previous)
    except ValueError:
        return None
    gap_minutes = (now - previous_at).total_seconds() / 60
    if gap_minutes <= cfg.worker_heartbeat_stale_minutes:
        return None
    return (
        "worker_heartbeat",
        f"Worker vừa im lặng {gap_minutes:.0f} phút trước khi chạy lại "
        f"(ngưỡng {cfg.worker_heartbeat_stale_minutes} phút). Đây chỉ phát "
        "hiện được SAU KHI worker đã hồi phục — xem worker_heartbeat_age_seconds "
        "ở /metrics để theo dõi tức thời.",
    )


async def record_webhook_error(source: str, window_seconds: int) -> None:
    """Bump the error counter for one webhook source. NOT CALLED ANYWHERE in
    this codebase yet — see `AlertsConfig.webhook_error_threshold` for the
    exact gap this leaves and which lines would need to call it.
    """
    if source not in _WEBHOOK_ERROR_SOURCES:
        logger.warning("webhook_error_source_unknown", extra={"source": source})
        return
    key = f"{_WEBHOOK_ERROR_KEY_PREFIX}{source}"
    try:
        redis = get_redis()
        await redis.incr(key)
        # Refreshed on every error, so the counter reflects "errors since the
        # last quiet period longer than the window" rather than a strict
        # sliding sum — an approximation, not a metering system.
        await redis.expire(key, window_seconds)
    except Exception:
        logger.warning("webhook_error_record_failed", extra={"source": source})


async def check_webhook_errors(cfg) -> AlertResult:
    """(b) Sum of the per-source counters `record_webhook_error` maintains.
    Reads zero until something calls it — see that function's docstring.
    """
    redis = get_redis()
    total = 0
    try:
        for source in _WEBHOOK_ERROR_SOURCES:
            value = await redis.get(f"{_WEBHOOK_ERROR_KEY_PREFIX}{source}")
            total += int(value) if value else 0
    except Exception:
        logger.warning("webhook_error_count_failed")
        return None

    if total < cfg.webhook_error_threshold:
        return None
    return (
        "webhook_errors",
        f"{total} lỗi webhook trong khoảng {cfg.webhook_error_window_minutes} phút "
        f"(ngưỡng {cfg.webhook_error_threshold}).",
    )
