"""Task registry.

Importing a task module here is what registers it with the broker, so anything
the worker or scheduler must know about belongs in this list.
"""

from src.worker.tasks import heartbeat  # noqa: F401
