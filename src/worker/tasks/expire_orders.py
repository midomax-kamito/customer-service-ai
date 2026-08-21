"""H9 — close the loop on orders nobody paid for, and shout about the stuck ones.

Two jobs on one schedule:

* **Expire.** `pending_payment` older than `orders.payment_timeout_minutes`
  becomes `expired` and its reservations are released. A GUARDED UPDATE, so an
  order that got paid a millisecond ago is untouched — the `WHERE status=` clause
  is what makes this safe to run against live traffic.
* **Alert.** Orders still awaiting payment after `orders.pending_payment_alert_hours`
  get logged at ERROR. That is the window in which SePay has already burned all
  seven of its retries, so a stuck order here means a callback that never
  arrived and a human has to use the manual-record endpoint.
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select, update

from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.orders.models import ORDER_EXPIRED, ORDER_PENDING_PAYMENT, Order
from src.orders.reservation_service import release_for_order
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="expire_orders", schedule=[{"cron": "*/5 * * * *"}])
async def expire_orders() -> dict:
    async with SessionFactory() as session:
        config = await get_active_config(session)
        now = utc_now()
        cutoff = now - timedelta(minutes=config.orders.payment_timeout_minutes)

        try:
            due = (
                (
                    await session.execute(
                        select(Order.id).where(
                            Order.status == ORDER_PENDING_PAYMENT, Order.created_at < cutoff
                        )
                    )
                )
                .scalars()
                .all()
            )
            expired = 0
            for order_id in due:
                result = await session.execute(
                    update(Order)
                    .where(Order.id == order_id, Order.status == ORDER_PENDING_PAYMENT)
                    .values(status=ORDER_EXPIRED)
                )
                if result.rowcount:
                    # Free the stock in the same transaction that expired the
                    # order, so the two can never disagree.
                    await release_for_order(session, order_id)
                    expired += 1

            alert_cutoff = now - timedelta(hours=config.orders.pending_payment_alert_hours)
            stuck = (
                await session.scalar(
                    select(func.count())
                    .select_from(Order)
                    .where(
                        Order.status == ORDER_PENDING_PAYMENT,
                        Order.created_at < alert_cutoff,
                    )
                )
                or 0
            )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("expire_orders_failed")
            raise

    if stuck:
        logger.error(
            "orders_pending_payment_too_long",
            extra={"count": stuck, "hours": config.orders.pending_payment_alert_hours},
        )
    return {"expired": expired, "stuck_pending": stuck}
