"""Task registry.

Importing a task module here is what registers it with the broker, so anything
the worker or scheduler must know about belongs in this list.
"""

from src.worker.tasks import (
    embed_products,  # noqa: F401
    expire_orders,  # noqa: F401
    expire_reservations,  # noqa: F401
    heartbeat,  # noqa: F401
    monitor_alerts,  # noqa: F401
    notify_handoff,  # noqa: F401
    outbound_delivery,  # noqa: F401
    process_inbound_message,  # noqa: F401
    purge_expired_data,  # noqa: F401
    purge_preview_conversations,  # noqa: F401
    push_order_to_haravan,  # noqa: F401
    reconcile_usage,  # noqa: F401
    reindex_kb,  # noqa: F401
    retry_handoff_notify,  # noqa: F401
    retry_unanswered,  # noqa: F401
    run_scenarios,  # noqa: F401
    sync_catalog,  # noqa: F401
)
