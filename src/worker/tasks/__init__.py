"""Task registry.

Importing a task module here is what registers it with the broker, so anything
the worker or scheduler must know about belongs in this list.
"""

from src.worker.tasks import (
    embed_products,  # noqa: F401
    heartbeat,  # noqa: F401
    sync_catalog,  # noqa: F401
)
