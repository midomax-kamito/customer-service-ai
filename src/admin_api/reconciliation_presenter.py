"""Row → response shaping for the reconciliation screens.

Kept apart from the router so the "is this order overdue" rule lives in exactly
one place. Two screens ask that question and an answer that differed between
them would be a support ticket nobody could reproduce.
"""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.admin_api.reconciliation_schemas import OrderSummary, PaymentTransactionOut
from src.core.time_utils import utc_now
from src.orders.models import ORDER_PENDING_PAYMENT, Order
from src.payments.models import PaymentTransaction


def overdue_before(hours: int) -> datetime:
    """Orders created before this instant have waited too long to be paid (H9)."""
    return utc_now() - timedelta(hours=hours)


def to_order_summary(order: Order, cutoff: datetime) -> OrderSummary:
    return OrderSummary(
        id=order.id,
        order_code=order.order_code,
        status=order.status,
        total_amount=order.total_amount,
        customer_name=order.customer_name,
        customer_phone=order.customer_phone,
        haravan_push_status=order.haravan_push_status,
        haravan_push_attempts=order.haravan_push_attempts,
        haravan_order_id=order.haravan_order_id,
        is_test=order.is_test,
        paid_at=order.paid_at,
        created_at=order.created_at,
        is_overdue=order.status == ORDER_PENDING_PAYMENT and order.created_at < cutoff,
    )


async def order_codes(session: AsyncSession, order_ids: list[int | None]) -> dict[int, str]:
    """Order codes for the matched rows, in ONE query."""
    wanted = [order_id for order_id in order_ids if order_id is not None]
    if not wanted:
        return {}
    rows = await session.execute(select(Order.id, Order.order_code).where(Order.id.in_(wanted)))
    return dict(rows.all())


def to_transaction(
    row: PaymentTransaction, matched_order_code: str | None
) -> PaymentTransactionOut:
    """Deliberately omits `raw_payload`: the caller adds it, admin-only."""
    return PaymentTransactionOut(
        id=row.id,
        sepay_transaction_id=row.sepay_transaction_id,
        gateway=row.gateway,
        transaction_date=row.transaction_date,
        transfer_amount=row.transfer_amount,
        content=row.content,
        reference_code=row.reference_code,
        status=row.status,
        source=row.source,
        matched_order_code=matched_order_code,
        created_at=row.created_at,
    )
