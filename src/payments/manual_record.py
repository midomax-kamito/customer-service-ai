"""H9 — the recovery path when SePay's 7 retries all fail.

A customer transfers money, our endpoint is down for the whole five-hour retry
window, and the callback is gone for good. Without this, the only way to mark the
order paid would be an UPDATE by hand, which leaves the payment ledger claiming
the order was never paid for.

So an admin records it through the same shape the webhook writes:
`payment_transaction` with `source='manual'` and their email in `recorded_by`.
The synthetic `sepay_transaction_id` is negative, keeping it clearly outside
SePay's own id space and unable to collide with a real callback that turns up
later.
"""

import hashlib
import logging

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now
from src.orders.models import ORDER_PAID, ORDER_PENDING_PAYMENT, Order
from src.payments.models import SOURCE_MANUAL, TX_MATCHED, TX_PARTIAL, PaymentTransaction
from src.payments.schemas import ManualPaymentInput

logger = logging.getLogger(__name__)


class ManualRecordError(RuntimeError):
    pass


def synthetic_transaction_id(order_code: str, reference_code: str) -> int:
    """Stable negative id derived from the order and the bank reference.

    Stable so recording the same transfer twice hits the unique constraint
    instead of double-crediting; negative so it can never be mistaken for, or
    collide with, an id SePay assigned.
    """
    digest = hashlib.sha256(f"manual|{order_code}|{reference_code}".encode()).digest()
    return -int.from_bytes(digest[:6], "big")


async def record_manual_payment(
    session: AsyncSession,
    config: AgentConfig,
    data: ManualPaymentInput,
    *,
    recorded_by: str,
) -> dict:
    code = data.order_code.strip().upper()
    order = await session.scalar(select(Order).where(Order.order_code == code))
    if order is None:
        raise ManualRecordError(f"Không tìm thấy đơn {code}")

    tx_id = synthetic_transaction_id(code, data.reference_code)
    already = await session.scalar(
        select(PaymentTransaction.id).where(PaymentTransaction.sepay_transaction_id == tx_id)
    )
    if already is not None:
        raise ManualRecordError("Giao dịch này đã được ghi nhận trước đó")

    enough = data.transfer_amount >= order.total_amount
    status = TX_MATCHED if enough else TX_PARTIAL

    if enough:
        # Guarded exactly like the webhook: never flip an order that is not
        # awaiting payment.
        result = await session.execute(
            update(Order)
            .where(Order.id == order.id, Order.status == ORDER_PENDING_PAYMENT)
            .values(status=ORDER_PAID, paid_at=utc_now())
        )
        if result.rowcount == 0:
            raise ManualRecordError(
                f"Đơn {code} không ở trạng thái chờ thanh toán (hiện tại: {order.status})"
            )

    session.add(
        PaymentTransaction(
            workspace_id=order.workspace_id,
            sepay_transaction_id=tx_id,
            gateway="manual",
            transaction_date=utc_now().isoformat(),
            account_number=config.payment.account_number,
            transfer_type="in",
            transfer_amount=data.transfer_amount,
            content=f"{code} {data.note}".strip(),
            reference_code=data.reference_code,
            matched_order_id=order.id,
            status=status,
            source=SOURCE_MANUAL,
            recorded_by=recorded_by,
            raw_payload={"note": data.note, "recorded_by": recorded_by},
        )
    )
    await session.flush()

    logger.warning(
        "manual_payment_recorded",
        extra={"order_code": code, "status": status, "recorded_by": recorded_by},
    )
    return {"order_code": code, "status": status, "order_paid": enough}
