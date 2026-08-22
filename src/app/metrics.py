"""`GET /api/admin/metrics` — basic operational numbers for a single-instance
deploy (phase-07 step 9).

Format is JSON, not the Prometheus text exposition format: this deployment is
one API container behind Caddy (see the phase-07 architecture diagram), there
is no `prometheus_client` dependency in `pyproject.toml`, and every other
admin surface in this codebase already speaks JSON. Adding a second wire
format and a new dependency for one endpoint is not worth it under YAGNI — if
a real Prometheus/Grafana stack shows up later, this module is the only place
that changes.

Request/error/latency counters are populated by `record_request()`, which
`RequestContextMiddleware` (`src/app/middleware.py`, owned by a different
phase-07 task) needs to call once per response. That wiring is outside this
file's ownership — until it lands, `http.*` below reads as zero, which is
reported as a gap rather than faked.

This is deliberately NOT public surface: it requires an authenticated admin
session, same as the rest of `src/admin_api`.

M-6: this module deliberately does NOT import `src.worker.broker` or
`src.worker.tasks` — the queue name and the heartbeat Redis key it needs come
from `src.core.alert_shared` instead. `src.worker.tasks/__init__.py` eagerly
imports every task module (registering every `@broker.task`), and this router
is mounted in `src/app/router.py`, i.e. inside the FastAPI app — importing
either would pull the entire worker into uvicorn, the opposite of the
boundary `docker/Dockerfile.worker` documents.
"""

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock

from fastapi import APIRouter

from src.auth.dependencies import RequireAdmin
from src.core.alert_shared import TASK_QUEUE_NAME, WORKER_ALIVE_REDIS_KEY
from src.core.db import check_db
from src.core.redis_client import check_redis, get_redis
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["ops"])

# Bounded so a busy hour cannot grow memory without limit; a rolling sample is
# enough for an operational p50/p95, not a billing-grade histogram.
_MAX_LATENCY_SAMPLES = 1000


@dataclass
class _RequestRegistry:
    """Single-process counters. Correct for exactly one API container — a
    multi-replica deploy would need a shared store (Redis) instead, which is
    out of scope while `docker-compose.prod.yml` runs one instance (same M20
    reasoning as the config cache)."""

    total: int = 0
    errors: int = 0
    _latencies_ms: deque[int] = field(default_factory=lambda: deque(maxlen=_MAX_LATENCY_SAMPLES))
    _lock: Lock = field(default_factory=Lock)

    def record(self, status_code: int, duration_ms: int) -> None:
        with self._lock:
            self.total += 1
            if status_code >= 500:
                self.errors += 1
            self._latencies_ms.append(duration_ms)

    def snapshot(self) -> dict:
        with self._lock:
            samples = sorted(self._latencies_ms)
            total, errors = self.total, self.errors
        return {
            "total_requests": total,
            "error_count": errors,
            "error_rate": round(errors / total, 4) if total else 0.0,
            "p50_latency_ms": _percentile(samples, 0.50),
            "p95_latency_ms": _percentile(samples, 0.95),
            "sample_size": len(samples),
        }


def _percentile(sorted_samples: list[int], pct: float) -> int | None:
    if not sorted_samples:
        return None
    # `int(len * pct)` rounds DOWN, so with e.g. 2 samples p50 lands on index 1
    # (the upper value) rather than interpolating — acceptable for an
    # operational p50/p95, not a billing-grade percentile.
    index = min(len(sorted_samples) - 1, int(len(sorted_samples) * pct))
    return sorted_samples[index]


_registry = _RequestRegistry()


def record_request(status_code: int, duration_ms: int) -> None:
    """Call once per response. See module docstring for who needs to call it."""
    _registry.record(status_code, duration_ms)


async def _queue_depth() -> int:
    """Pending Taskiq jobs. -1 (not 0) on failure, so "could not ask" is
    distinguishable from "queue is genuinely empty"."""
    try:
        return int(await get_redis().llen(TASK_QUEUE_NAME))
    except Exception:
        logger.warning("metrics_queue_depth_failed")
        return -1


# Ceiling on the Redis round trip when `/health` asks for the heartbeat age.
# `/health` is the liveness probe an orchestrator restarts the container on, so
# it must answer fast even when Redis is wedged rather than merely down: an
# unreachable Redis raises quickly, but a hung one would block the probe and get
# a healthy process killed. Not a business value — a safety ceiling.
HEARTBEAT_LOOKUP_TIMEOUT_SECONDS = 1.0


async def worker_heartbeat_age_seconds() -> float | None:
    """Seconds since `monitor_alerts` last completed a run — see
    `src/core/alert_shared.py`'s `WORKER_ALIVE_REDIS_KEY` for why it, not
    `heartbeat.py`, is the source.

    Public because `/health` serves it too. The alert rule inside the worker can
    only ever report a gap AFTER the worker comes back; an external prober
    polling this value on its own schedule is what actually detects a worker
    that is down RIGHT NOW, because the number simply grows without bound while
    nothing updates the key. `None` means "cannot tell" (Redis unreachable, or
    the worker has never run) and a prober must treat it as unknown, never as
    healthy.
    """
    try:
        raw = await asyncio.wait_for(
            get_redis().get(WORKER_ALIVE_REDIS_KEY), HEARTBEAT_LOOKUP_TIMEOUT_SECONDS
        )
    except (Exception, TimeoutError):
        logger.warning("metrics_worker_heartbeat_failed")
        return None
    if not raw:
        return None
    try:
        last_seen = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return (utc_now() - last_seen).total_seconds()


@router.get("/metrics")
async def metrics(_admin: RequireAdmin) -> dict:
    return {
        "generated_at": utc_now().isoformat(),
        "http": _registry.snapshot(),
        "queue_depth": await _queue_depth(),
        "worker_heartbeat_age_seconds": await worker_heartbeat_age_seconds(),
        "db_reachable": await check_db(),
        "redis_reachable": await check_redis(),
    }
