"""Redis fixed-window rate limiting with an explicit degradation policy (M16).

Limits are read from config (`limits.*`) through the resolver, so tuning them is
a config publish, not a deploy.

When Redis is unavailable the behaviour is deliberately split:

  * ordinary read routes  -> fail OPEN (availability wins) and raise an alert,
  * login and order lookup -> fall back to a strict in-process limiter,

because those two routes are the brute-force surfaces (credentials and customer
PII) and must not lose throttling while Redis flaps.
"""

import logging
import time
from collections import defaultdict, deque

from src.core.errors import RateLimitedError
from src.core.redis_client import get_redis

logger = logging.getLogger(__name__)

# Conservative ceiling used only while Redis is down. Not a business value: it is
# a safety floor, intentionally stricter than any configured limit.
_FALLBACK_LIMIT = 5
_FALLBACK_WINDOW = 60

_fallback_hits: dict[str, deque[float]] = defaultdict(deque)


def _fallback_allows(key: str) -> bool:
    now = time.monotonic()
    hits = _fallback_hits[key]
    while hits and now - hits[0] > _FALLBACK_WINDOW:
        hits.popleft()
    if len(hits) >= _FALLBACK_LIMIT:
        return False
    hits.append(now)
    return True


def reset_fallback() -> None:
    """Test seam."""
    _fallback_hits.clear()


async def check_limit(
    scope: str,
    identity: str,
    limit: int,
    window_seconds: int = 60,
    *,
    fail_closed: bool = False,
) -> bool:
    """Count one hit. Returns True when the caller is still under the limit."""
    if limit <= 0:
        return True

    bucket = int(time.time()) // window_seconds
    key = f"rl:{scope}:{identity}:{bucket}"
    try:
        redis = get_redis()
        pipe = redis.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds + 1)
        count, _ = await pipe.execute()
        return int(count) <= limit
    except Exception as exc:
        # Visible degradation window: alert, never silently disable throttling.
        logger.error(
            "rate_limit_redis_unavailable",
            extra={"scope": scope, "fail_closed": fail_closed, "error": str(exc)},
        )
        if fail_closed:
            return _fallback_allows(f"{scope}:{identity}")
        return True


async def enforce(
    scope: str,
    identity: str,
    limit: int,
    window_seconds: int = 60,
    *,
    fail_closed: bool = False,
) -> None:
    """`check_limit` but raises the 429 envelope."""
    if not await check_limit(scope, identity, limit, window_seconds, fail_closed=fail_closed):
        raise RateLimitedError()


def client_ip(request) -> str:
    """Client address, honouring the reverse proxy header set by Caddy."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
