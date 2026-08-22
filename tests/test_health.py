"""Liveness and readiness probes."""

from src.core.redis_client import set_redis


async def test_health_is_dependency_free(client):
    """`status` must never depend on a data store.

    `/health` is what an orchestrator restarts the container on, so a blinking
    Redis must not read as a dead API. The heartbeat age rides along for an
    external prober (the worker-down alert cannot report its own worker's
    death), but it is allowed to be null and must never change `status`.
    """
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body) == {"status", "worker_heartbeat_age_seconds"}


async def test_health_still_ok_when_redis_is_down(client):
    """The heartbeat lookup degrades to null; liveness is unaffected."""

    class _BrokenRedis:
        async def get(self, *_args, **_kwargs):
            raise ConnectionError("redis down")

    set_redis(_BrokenRedis())
    try:
        response = await client.get("/health")
    finally:
        set_redis(None)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["worker_heartbeat_age_seconds"] is None


async def test_ready_reports_dependencies(client):
    response = await client.get("/ready")
    body = response.json()

    assert response.status_code == 200, body
    assert body["db"] is True
    assert body["redis"] is True


async def test_ready_is_503_when_redis_is_down(client):
    """A dependency outage must fail readiness so the proxy stops sending traffic."""
    import src.core.redis_client as redis_client

    class DeadRedis:
        async def ping(self):
            raise ConnectionError("redis down")

    redis_client.set_redis(DeadRedis())
    try:
        response = await client.get("/ready")
    finally:
        redis_client.set_redis(None)

    assert response.status_code == 503
    assert response.json()["redis"] is False


async def test_request_id_header_is_echoed(client):
    response = await client.get("/health", headers={"X-Request-ID": "trace-me"})
    assert response.headers["X-Request-ID"] == "trace-me"


async def test_security_headers_present(client):
    response = await client.get("/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
