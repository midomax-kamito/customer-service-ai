"""`/api/admin/metrics`: admin-only, and reports what infra it can see."""

from datetime import timedelta

from src.app import metrics
from src.core.redis_client import get_redis
from src.core.time_utils import utc_now
from src.worker.tasks import alert_rules
from tests.conftest import login


async def test_metrics_requires_admin_session(client, seeded):
    response = await client.get("/api/admin/metrics")
    assert response.status_code == 401


async def test_metrics_reports_expected_shape(client, seeded):
    await login(client)
    response = await client.get("/api/admin/metrics")
    body = response.json()

    assert response.status_code == 200, body
    assert body["db_reachable"] is True
    assert body["redis_reachable"] is True
    assert set(body["http"]) == {
        "total_requests",
        "error_count",
        "error_rate",
        "p50_latency_ms",
        "p95_latency_ms",
        "sample_size",
    }
    assert body["queue_depth"] >= 0


def test_registry_tracks_requests_and_errors():
    registry = metrics._RequestRegistry()
    registry.record(200, 10)
    registry.record(500, 30)

    snapshot = registry.snapshot()

    assert snapshot["total_requests"] == 2
    assert snapshot["error_count"] == 1
    assert snapshot["error_rate"] == 0.5
    assert snapshot["p95_latency_ms"] == 30
    assert snapshot["sample_size"] == 2


def test_registry_is_empty_before_any_request():
    registry = metrics._RequestRegistry()
    snapshot = registry.snapshot()

    assert snapshot == {
        "total_requests": 0,
        "error_count": 0,
        "error_rate": 0.0,
        "p50_latency_ms": None,
        "p95_latency_ms": None,
        "sample_size": 0,
    }


async def test_worker_heartbeat_age_is_none_when_never_set(fake_redis):
    assert await metrics.worker_heartbeat_age_seconds() is None


async def test_worker_heartbeat_age_reflects_last_stamp(fake_redis):
    stamp = utc_now() - timedelta(seconds=120)
    await get_redis().set(alert_rules.WORKER_ALIVE_REDIS_KEY, stamp.isoformat())

    age = await metrics.worker_heartbeat_age_seconds()

    assert age is not None
    assert 110 <= age <= 150


async def test_queue_depth_reflects_pending_jobs(fake_redis):
    from src.worker.broker import broker

    await get_redis().lpush(broker.queue_name, "fake-task-payload")

    assert await metrics._queue_depth() == 1
