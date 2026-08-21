"""Public order lookup: order code AND matching phone number.

The threat is enumeration. There is no endpoint that lists orders by phone, and
this one refuses to distinguish "no such order" from "wrong phone" — both give
the same generic miss, so a caller with a valid code cannot use the response as
an oracle for whose order it is.

M16 — two independent throttles, because they fail differently:

* Redis, per IP, applied by the router. **Fail-closed**: if Redis is unreachable
  the endpoint refuses rather than opening the door to unlimited guessing.
* Postgres, per ORDER, applied here. Survives a Redis restart, which the IP
  counter does not, and cannot be evaded by rotating source addresses.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig
from src.core.time_utils import utc_in, utc_now
from src.orders.models import Order, OrderItem
from src.orders.phone import InvalidPhoneError, normalise_vn_phone

logger = logging.getLogger(__name__)

# One message for every miss. Do not add detail to it.
NOT_FOUND_MESSAGE = "Không tìm thấy đơn hàng khớp mã và số điện thoại này."
LOCKED_MESSAGE = "Đơn này đã bị tạm khoá tra cứu do nhập sai nhiều lần, thử lại sau ít phút nha."


class OrderLookupError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class OrderView:
    order_code: str
    status: str
    total_amount: int
    created_at: str
    paid_at: str | None
    items: list[dict]


async def lookup_order(
    session: AsyncSession, config: AgentConfig, order_code: str, phone: str
) -> OrderView:
    """The order, or `OrderLookupError` with a message that reveals nothing."""
    code = (order_code or "").strip().upper()
    if not code:
        raise OrderLookupError(NOT_FOUND_MESSAGE)
    try:
        normalised_phone = normalise_vn_phone(phone)
    except InvalidPhoneError as exc:
        # A malformed phone cannot match any stored order, so it is a miss rather
        # than a validation error — same message, no extra signal.
        raise OrderLookupError(NOT_FOUND_MESSAGE) from exc

    order = await session.scalar(select(Order).where(Order.order_code == code))
    if order is None:
        raise OrderLookupError(NOT_FOUND_MESSAGE)

    now = utc_now()
    if order.lookup_locked_until and order.lookup_locked_until > now:
        raise OrderLookupError(LOCKED_MESSAGE)

    if order.customer_phone != normalised_phone:
        await _record_failed_attempt(session, config, order)
        raise OrderLookupError(NOT_FOUND_MESSAGE)

    # A success clears the counter: a customer who mistyped twice and then got it
    # right should not stay one attempt from a lockout.
    order.lookup_failed_attempts = 0
    order.lookup_locked_until = None

    items = (
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id)))
        .scalars()
        .all()
    )
    return OrderView(
        order_code=order.order_code,
        status=order.status,
        total_amount=order.total_amount,
        created_at=order.created_at.isoformat(),
        paid_at=order.paid_at.isoformat() if order.paid_at else None,
        items=[
            {
                "product_title": item.product_title,
                "variant_title": item.variant_title,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
            }
            for item in items
        ],
    )


async def _record_failed_attempt(
    session: AsyncSession, config: AgentConfig, order: Order
) -> None:
    order.lookup_failed_attempts += 1
    if order.lookup_failed_attempts >= config.orders.lookup_max_attempts:
        order.lookup_locked_until = utc_in(minutes=config.orders.lookup_lockout_minutes)
        order.lookup_failed_attempts = 0
        logger.warning(
            "order_lookup_locked",
            extra={
                "order_code": order.order_code,
                "lockout_minutes": config.orders.lookup_lockout_minutes,
            },
        )
    await session.flush()
