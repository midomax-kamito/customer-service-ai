"""Send a paid order to Haravan, in the background, with bounded retries.

The rule that governs this whole module: **Haravan failing must never damage the
internal order.** Our database is the source of truth for what the customer
bought and paid. A push that fails moves `haravan_push_status` to `failed` and
writes the reason — it does not touch `status`, `total_amount`, or anything the
customer can see.

C2 — a `is_test` order is skipped outright, whatever the config flag says. A
preview conversation must never put an order on the real shop.

The retry sweep is a second entry point on a cron: at-most-once delivery means an
enqueued task can be lost, and a lost order push has to be recoverable without
anyone noticing it went missing.
"""

import logging

from sqlalchemy import select

from src.catalog.models import ProductVariant
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.orders.haravan_push import HaravanPushError, build_order_payload, push_order
from src.orders.models import (
    ORDER_PAID,
    PUSH_FAILED,
    PUSH_PENDING,
    PUSH_PUSHED,
    Order,
    OrderItem,
)
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="push_order_to_haravan")
async def push_order_to_haravan(order_code: str) -> dict:
    async with SessionFactory() as session:
        config = await get_active_config(session)
        order = await session.scalar(select(Order).where(Order.order_code == order_code))
        if order is None:
            logger.warning("haravan_push_order_missing", extra={"order_code": order_code})
            return {"skipped": "missing"}

        if order.is_test:
            return {"skipped": "sandbox"}
        if not config.orders.push_to_haravan:
            return {"skipped": "disabled"}
        if order.haravan_push_status == PUSH_PUSHED:
            return {"skipped": "already_pushed"}
        if config.orders.haravan_push_trigger == "on_paid" and order.status != ORDER_PAID:
            return {"skipped": "not_paid_yet"}
        if order.haravan_push_attempts >= config.runtime.task_max_retries:
            return {"skipped": "attempts_exhausted"}

        items = list(
            (
                await session.execute(select(OrderItem).where(OrderItem.order_id == order.id))
            )
            .scalars()
            .all()
        )
        haravan_ids = dict(
            (
                await session.execute(
                    select(ProductVariant.id, ProductVariant.haravan_variant_id).where(
                        ProductVariant.id.in_([item.variant_id for item in items])
                    )
                )
            ).all()
        )

        order.haravan_push_attempts += 1
        try:
            payload = build_order_payload(order, items, haravan_ids)
            haravan_id = await push_order(payload, config)
        except HaravanPushError as exc:
            order.haravan_last_error = str(exc)[:2000]
            # `pending` keeps it in the retry sweep; `failed` takes it out and
            # asks for a human. The distinction is whether trying again could
            # plausibly work.
            order.haravan_push_status = (
                PUSH_PENDING
                if exc.retryable and order.haravan_push_attempts < config.runtime.task_max_retries
                else PUSH_FAILED
            )
            await session.commit()
            logger.error(
                "haravan_push_failed",
                extra={
                    "order_code": order_code,
                    "attempt": order.haravan_push_attempts,
                    "status": order.haravan_push_status,
                },
            )
            return {"ok": False, "status": order.haravan_push_status}

        order.haravan_order_id = haravan_id
        order.haravan_push_status = PUSH_PUSHED
        order.haravan_last_error = None
        # Pushing releases the C1 hold: Haravan's own stock now reflects the sale,
        # so continuing to subtract it locally would double-count.
        from src.orders.reservation_service import release_for_order

        await release_for_order(session, order.id)
        await session.commit()

    logger.info("haravan_push_ok", extra={"order_code": order_code, "haravan_id": haravan_id})
    return {"ok": True, "haravan_order_id": haravan_id}


@broker.task(task_name="retry_haravan_pushes", schedule=[{"cron": "*/5 * * * *"}])
async def retry_haravan_pushes() -> dict:
    """Sweep up pushes that failed retryably or were lost in the queue."""
    async with SessionFactory() as session:
        config = await get_active_config(session)
        if not config.orders.push_to_haravan:
            return {"skipped": "disabled"}

        codes = (
            (
                await session.execute(
                    select(Order.order_code).where(
                        Order.haravan_push_status == PUSH_PENDING,
                        Order.is_test.is_(False),
                        Order.haravan_push_attempts < config.runtime.task_max_retries,
                    )
                )
            )
            .scalars()
            .all()
        )

    for code in codes:
        await push_order_to_haravan.kiq(code)
    return {"requeued": len(codes)}
