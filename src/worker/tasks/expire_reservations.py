"""Return stock that nobody came back for.

Runs every minute. A hold that outlives `orders.reservation_ttl_minutes` becomes
`expired` and its quantity re-enters the availability formula — without this the
first abandoned conversation of the day would take stock off the shelf until
someone noticed.

Only `held` rows expire. A `committed` reservation belongs to a real order and
leaves the formula through the order's lifecycle, never through a clock. See
`expire_orders` for the order-level timeout.
"""

import logging

from src.core.db import SessionFactory
from src.orders.reservation_service import expire_due
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="expire_reservations", schedule=[{"cron": "* * * * *"}])
async def expire_reservations() -> dict:
    async with SessionFactory() as session:
        try:
            count = await expire_due(session)
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("expire_reservations_failed")
            raise
    return {"expired": count}
