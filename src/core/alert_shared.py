"""Constants and types shared between the API process (`src/app/metrics.py`)
and the worker process (`src/worker/tasks/alert_rules.py`,
`alert_redis_rules.py`, `monitor_alerts.py`).

Living here — not in `src/worker/tasks/` — is the whole point (M-6): the API
process must never import `src.worker.tasks`, because that package's
`__init__.py` eagerly imports every task module and registers every
`@broker.task` with the broker. `docker/Dockerfile.worker` states the intended
boundary as "the worker never imports the FastAPI app"; pulling the entire
worker into uvicorn via `/metrics` broke it in the other direction. A plain
`src/core` module has no such side effects to import.
"""

AlertResult = tuple[str, str] | None

WORKER_ALIVE_REDIS_KEY = "alerts:worker_alive_at"

# Matches `ListQueueBroker`'s own default (`queue_name="taskiq"` in
# `taskiq_redis`) since `src/worker/broker.py` never overrides it. Duplicated
# here as a plain constant, not read off `broker.queue_name`, so `/metrics`
# never has to import a worker module just to learn the queue's name.
TASK_QUEUE_NAME = "taskiq"
