"""Taskiq scheduler.

Schedules are declared as labels on the tasks themselves (see
`tasks/heartbeat.py`), so a task and its cadence stay in one file.
"""

from taskiq import TaskiqScheduler
from taskiq.schedule_sources import LabelScheduleSource

from src.worker import tasks  # noqa: F401  (import registers the task modules)
from src.worker.broker import broker

scheduler = TaskiqScheduler(broker=broker, sources=[LabelScheduleSource(broker)])
