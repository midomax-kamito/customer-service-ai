"""Rate limiting: counting, and the split degradation policy when Redis dies."""

import pytest

from src.core import rate_limit
from src.core.errors import RateLimitedError
from src.core.redis_client import set_redis
from tests.conftest import login


async def test_counts_within_the_window(fake_redis):
    allowed = [await rate_limit.check_limit("t", "ip-1", limit=3) for _ in range(5)]
    assert allowed == [True, True, True, False, False]


async def test_identities_are_counted_separately(fake_redis):
    for _ in range(3):
        await rate_limit.check_limit("t", "ip-1", limit=3)

    assert await rate_limit.check_limit("t", "ip-2", limit=3) is True


async def test_enforce_raises_429(fake_redis):
    await rate_limit.enforce("t", "ip-1", limit=1)

    with pytest.raises(RateLimitedError):
        await rate_limit.enforce("t", "ip-1", limit=1)


async def test_read_routes_fail_open_when_redis_is_down():
    """Availability wins for ordinary reads — but the failure is logged and alerted."""
    set_redis(None)
    rate_limit.reset_fallback()

    class DeadRedis:
        def pipeline(self):
            raise ConnectionError("redis down")

    import src.core.redis_client as redis_client

    redis_client.set_redis(DeadRedis())
    try:
        results = [await rate_limit.check_limit("read", "ip-1", limit=1) for _ in range(3)]
    finally:
        redis_client.set_redis(None)

    assert results == [True, True, True]


async def test_login_falls_back_to_a_strict_limiter_when_redis_is_down():
    """M16: brute-force protection must survive a Redis outage."""
    rate_limit.reset_fallback()

    class DeadRedis:
        def pipeline(self):
            raise ConnectionError("redis down")

    import src.core.redis_client as redis_client

    redis_client.set_redis(DeadRedis())
    try:
        results = [
            await rate_limit.check_limit("login:ip", "ip-1", limit=100, fail_closed=True)
            for _ in range(8)
        ]
    finally:
        redis_client.set_redis(None)

    # The configured limit was 100, but the in-process floor caps it far lower.
    assert results.count(True) == 5
    assert results[-1] is False


async def test_public_route_is_throttled_at_the_configured_limit(client, seeded):
    """`limits.rate_limit_public_per_minute` (default 60) applies to every
    non-probe, non-webhook route.

    Deliberately an unrouted path: the middleware runs before routing, so this
    measures the throttle alone without a handler's own stricter limit joining in.
    """
    statuses = []
    for _ in range(65):
        response = await client.get("/api/definitely-not-a-route")
        statuses.append(response.status_code)

    assert statuses.count(429) > 0
    assert statuses.index(429) == 60


async def test_provider_webhooks_get_their_own_far_higher_bucket(client, seeded):
    """Meta delivers from a small pool of IPs, so the public per-IP bucket is the
    wrong shape: every 429 is a FAILED DELIVERY, and an hour of those makes Meta
    unsubscribe the endpoint and take the shop's Messenger offline.

    65 calls is past the public limit of 60 and nowhere near the webhook one, so
    none of these may be throttled. (403 = bad signature, which is the correct
    answer to an unsigned body and proves the request reached the handler.)
    """
    statuses = []
    for _ in range(65):
        response = await client.post("/api/webhooks/meta", content=b"{}")
        statuses.append(response.status_code)

    assert 429 not in statuses
    assert set(statuses) == {403}


async def test_probes_are_never_throttled(client, seeded):
    """Throttling /health would tell the orchestrator the service is dead."""
    statuses = [(await client.get("/health")).status_code for _ in range(80)]
    assert set(statuses) == {200}


async def test_ready_is_never_throttled(client, seeded):
    """Same reasoning as /health: the probe scope is exempt in `EXEMPT_PATHS`.
    503 never actually fires here (DB/Redis are healthy in the suite) — the
    point is that none of the 80 calls come back 429.
    """
    statuses = [(await client.get("/ready")).status_code for _ in range(80)]
    assert 429 not in statuses
    assert set(statuses) <= {200, 503}


async def test_admin_scope_returns_429_at_the_configured_limit(
    client, seeded, fake_published_config, frozen_rate_limit_window
):
    """`limits.rate_limit_admin_per_minute` throttles `/api/admin/*` on its own,
    higher-than-public bucket, keyed by the same middleware `scope`."""
    limit = 3
    await fake_published_config(**{"limits.rate_limit_admin_per_minute": limit})
    # `/api/admin/auth/login` itself is under the `/api/admin` prefix, so it
    # already spends one hit of the same bucket before the loop below starts.
    await login(client)

    statuses = []
    for _ in range(6):
        response = await client.get("/api/admin/config/active")
        statuses.append(response.status_code)

    assert statuses.count(429) > 0
    assert statuses.index(429) == limit - 1


async def test_webhook_scope_returns_429_at_the_configured_limit(
    client, seeded, fake_published_config, frozen_rate_limit_window
):
    """`limits.rate_limit_webhook_per_minute` is its own bucket (see
    `RateLimitMiddleware` docstring) — a low override still trips it, proving the
    429 path exists without waiting out the real (default 6000/min) ceiling.
    """
    await fake_published_config(**{"limits.rate_limit_webhook_per_minute": 3})

    statuses = []
    for _ in range(6):
        response = await client.post("/api/webhooks/meta", content=b"{}")
        statuses.append(response.status_code)

    assert statuses.count(429) > 0
    assert statuses.index(429) == 3
