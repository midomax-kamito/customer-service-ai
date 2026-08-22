"""Route table: probes plus every module router mounted in one place."""

from fastapi import APIRouter, Response, status

from src.admin_api.channel_ops_router import router as channel_ops_router
from src.admin_api.conversation_resume_router import router as conversation_resume_router
from src.admin_api.conversation_router import router as conversation_router
from src.admin_api.dashboard_router import router as dashboard_router
from src.admin_api.preview_router import router as preview_router
from src.admin_api.reconciliation_router import router as reconciliation_router
from src.admin_api.user_router import router as user_router
from src.agent.router import router as agent_router
from src.app.metrics import router as metrics_router
from src.app.metrics import worker_heartbeat_age_seconds
from src.auth.router import router as auth_router
from src.catalog.kb_router import router as kb_router
from src.catalog.router import router as catalog_router
from src.channels.meta.webhook_router import router as meta_webhook_router
from src.channels.router import router as channels_router
from src.channels.web.widget_router import router as widget_router
from src.config.router import router as config_router
from src.core.db import check_db
from src.core.redis_client import check_redis
from src.orders.router import router as orders_router
from src.payments.router import router as payments_router
from src.training.correction_router import router as correction_router
from src.training.few_shot_router import router as few_shot_router
from src.training.scenario_router import router as scenario_router
from src.webhooks.haravan_router import router as haravan_webhook_router

api_router = APIRouter()

api_router.include_router(auth_router)
api_router.include_router(config_router)
api_router.include_router(channels_router)
api_router.include_router(catalog_router)
api_router.include_router(kb_router)
api_router.include_router(agent_router)
api_router.include_router(dashboard_router)
api_router.include_router(conversation_router)
api_router.include_router(conversation_resume_router)
api_router.include_router(channel_ops_router)
api_router.include_router(preview_router)
api_router.include_router(reconciliation_router)
api_router.include_router(user_router)
api_router.include_router(metrics_router)
api_router.include_router(scenario_router)
api_router.include_router(few_shot_router)
api_router.include_router(correction_router)
api_router.include_router(widget_router)
api_router.include_router(orders_router)
api_router.include_router(payments_router)
api_router.include_router(meta_webhook_router)
api_router.include_router(haravan_webhook_router)


@api_router.get("/health", tags=["ops"])
async def health() -> dict[str, object]:
    """Liveness: the process is up.

    `status` is unconditional — it must never depend on Redis or the database,
    or an orchestrator would restart a healthy API because a data store blinked.

    `worker_heartbeat_age_seconds` rides along because the worker-down alert
    cannot page anyone on its own: `monitor_alerts` is itself a task, so a dead
    worker also kills the thing meant to report it, and it can only describe the
    gap once the worker returns. Something OUTSIDE the stack has to notice, and
    an uptime prober can only reach an unauthenticated endpoint — `/metrics` is
    admin-session gated by design and cannot serve that role.

    It is one integer of operational state, not customer data: an observer
    learns only how long ago a background job last ran, which is the same thing
    the response time of this endpoint already hints at. `None` means "cannot
    tell" (Redis unreachable, or the worker has never run) — a prober must treat
    that as unknown, never as healthy. Alert threshold and cadence stay in
    `config.alerts`; this endpoint only reports the number.
    """
    return {"status": "ok", "worker_heartbeat_age_seconds": await worker_heartbeat_age_seconds()}


@api_router.get("/ready", tags=["ops"])
async def ready(response: Response) -> dict[str, object]:
    """Readiness: can this instance actually serve traffic?"""
    db_ok = await check_db()
    redis_ok = await check_redis()

    if not (db_ok and redis_ok):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {"status": "ok" if db_ok and redis_ok else "degraded", "db": db_ok, "redis": redis_ok}
