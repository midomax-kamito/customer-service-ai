"""Liveness and readiness probes."""


async def test_health_is_dependency_free(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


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
