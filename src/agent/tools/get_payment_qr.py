"""Tool: the VietQR for an order.

H6 — this is the ONLY route by which a bank account number reaches a customer.
The persona carries a matching hard rule forbidding the model from writing an
account number in free text, because a product description or KB article is
attacker-writable and could otherwise talk the bot into reciting someone else's
account.

The amount is not a parameter. `vietqr.build_payment_qr` takes the Order row and
reads `total_amount` off it, so there is no argument to poison.

The order is looked up scoped to THIS conversation. Handing the tool another
customer's order code returns "không tìm thấy", which is also what a wrong code
returns — the model cannot use it as an oracle.
"""

import logging

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from sqlalchemy import select

from src.agent.tools.deps import ToolDeps, fail, ok, tool_error
from src.catalog.product_context import format_price_vnd
from src.orders.models import ORDER_CANCELLED, ORDER_EXPIRED, ORDER_PAID, Order
from src.payments.vietqr import build_payment_qr

logger = logging.getLogger(__name__)


class GetPaymentQrInput(BaseModel):
    order_code: str = Field(description="Mã đơn vừa tạo, ví dụ DH-7K3M9QX2ZP")


async def get_payment_qr(ctx: RunContext[ToolDeps], data: GetPaymentQrInput) -> dict:
    """Lấy mã QR chuyển khoản cho một đơn hàng."""
    deps = ctx.deps
    try:
        code = (data.order_code or "").strip().upper()
        if not code:
            return fail("Chưa có mã đơn")

        stmt = select(Order).where(Order.order_code == code)
        # Scoped to this conversation: the bot has no business fetching an order
        # that belongs to someone else's chat, whatever the customer claims.
        if deps.conversation_id is not None:
            stmt = stmt.where(Order.conversation_id == deps.conversation_id)
        order = await deps.session.scalar(stmt)
        if order is None:
            return fail(f"Không tìm thấy đơn {code} trong cuộc trò chuyện này")

        if order.status == ORDER_PAID:
            return ok(
                order_code=order.order_code,
                already_paid=True,
                amount=order.total_amount,
                amount_text=format_price_vnd(order.total_amount),
                message="Đơn này đã thanh toán rồi",
            )
        if order.status in (ORDER_CANCELLED, ORDER_EXPIRED):
            return fail(
                f"Đơn {code} đã hết hiệu lực, mình đặt lại đơn mới giúp khách nha"
            )

        qr = build_payment_qr(order, deps.config)
        # Hand the channel what it needs to SHOW the QR. The model still gets
        # the same dict back and still narrates it; this is a side channel for
        # rendering, not a replacement for the tool result.
        deps.payment_qr = {
            "order_code": order.order_code,
            "qr_image_url": qr.qr_image_url,
            "amount": qr.amount,
            "transfer_content": qr.transfer_content,
        }
        return ok(
            order_code=order.order_code,
            already_paid=False,
            qr_image_url=qr.qr_image_url,
            amount=qr.amount,
            amount_text=format_price_vnd(qr.amount),
            transfer_content=qr.transfer_content,
            bank_code=qr.bank_code,
            account_number=qr.account_number,
        )
    except Exception as exc:  # noqa: BLE001
        # PaymentNotConfiguredError is deliberately NOT in `known`: its message
        # names config keys, and reading "thiếu payment.account_number" to a
        # customer helps nobody. It is logged with a traceback instead.
        return tool_error("get_payment_qr", exc, known=())
