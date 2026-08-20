"""Heartbeat task: proof that the scheduler and worker are actually running.

Read-only, so it is exempt from the "side effect needs a Postgres status column"
rule in `broker.py`. It doubles as the canary that would have caught a dead cron
in the old project, where a stalled sync went unnoticed for days.
"""

import logging

from src.core.time_utils import utc_now
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="heartbeat", schedule=[{"cron": "*/5 * * * *"}])
async def heartbeat() -> str:
    stamp = utc_now().isoformat()
    logger.info("worker_heartbeat", extra={"at": stamp})
    return stamp
