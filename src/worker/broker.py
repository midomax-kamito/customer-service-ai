"""Taskiq broker.

RELIABILITY RULE FOR THE WHOLE PROJECT (H8):

`ListQueueBroker` is at-most-once. A worker that dies between BRPOP and commit
loses the task silently. Therefore every task with a side effect MUST also have:

  1. a status column in Postgres recording the work to be done, and
  2. a cron that re-scans for rows still unfinished.

The queue is the fast path; Postgres is the recovery path. Tasks that only read
or log are exempt. Retries are bounded by `runtime.task_max_retries`; exhausting
them marks the business row `failed` and alerts — never a silent drop, never a
poison message occupying a worker forever.

The worker process never imports the FastAPI app; it shares `src.core` only.
"""

import logging

from taskiq import SimpleRetryMiddleware
from taskiq_redis import ListQueueBroker, RedisAsyncResultBackend

from src.app.settings import get_settings
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

_settings = get_settings()

# Schema defaults at import time; refreshed from the published config on startup.
_defaults = AgentConfig().runtime

retry_middleware = SimpleRetryMiddleware(default_retry_count=_defaults.task_max_retries)

# `socket_timeout=None` is required, not a preference: redis-py 8 defaults it to
# 5 seconds, while the broker's BRPOP blocks until a task arrives. With the
# default the worker dies every 5 idle seconds and restarts in a loop.
broker = (
    ListQueueBroker(
        url=_settings.redis_url,
        socket_timeout=None,
        socket_connect_timeout=5,
    )
    .with_result_backend(RedisAsyncResultBackend(redis_url=_settings.redis_url))
    .with_middlewares(retry_middleware)
)


@broker.on_event("startup")
async def _load_runtime_config() -> None:
    """Adopt the published retry policy so tuning it is a config publish."""
    from src.config.resolver import get_config_or_default
    from src.core.db import SessionFactory

    try:
        async with SessionFactory() as session:
            runtime = (await get_config_or_default(session)).runtime
        retry_middleware.default_retry_count = runtime.task_max_retries
        logger.info(
            "worker_retry_policy_loaded",
            extra={
                "task_max_retries": runtime.task_max_retries,
                "task_retry_backoff_seconds": runtime.task_retry_backoff_seconds,
            },
        )
    except Exception as exc:
        # Starting with schema defaults beats refusing to start the worker.
        logger.error("worker_retry_policy_load_failed", extra={"error": str(exc)})
