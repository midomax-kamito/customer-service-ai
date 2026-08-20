"""Shared Redis client.

Redis backs the broker, config cache, rate limiter and conversation locks. It is
therefore a correlated failure point: callers must decide their own degradation
behaviour rather than assuming Redis is up (see `core.rate_limit`).
"""

import logging

from redis.asyncio import Redis, from_url

from src.app.settings import get_settings

logger = logging.getLogger(__name__)

_client: Redis | None = None


def get_redis() -> Redis:
    global _client
    if _client is None:
        _client = from_url(
            get_settings().redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
    return _client


def set_redis(client: Redis | None) -> None:
    """Test seam: inject a fake client, or reset between tests."""
    global _client
    _client = client


async def check_redis() -> bool:
    try:
        return bool(await get_redis().ping())
    except Exception:
        return False


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
