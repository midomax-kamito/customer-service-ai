"""Order endpoints: one public lookup, the rest admin-only.

There is deliberately NO endpoint that lists orders by phone number, and no way
for the public route to tell "wrong code" apart from "wrong phone". Both are the
same 404 with the same message.

M16 — the public route is rate limited **fail-closed**: when Redis is
unreachable, `check_limit(fail_closed=True)` falls back to an in-process counter
rather than waving everyone through. Losing Redis must not become open season on
guessing order codes.
"""

import logging

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from src.auth.dependencies import RequireEditor, SessionDep
from src.config.resolver import get_config_or_default
from src.core import rate_limit
from src.orders.lookup_service import OrderLookupError, lookup_order

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orders", tags=["orders"])

LOOKUP_SCOPE = "order-lookup"


class OrderLookupRequest(BaseModel):
    order_code: str = Field(max_length=40)
    phone: str = Field(max_length=32)


@router.post("/lookup")
async def lookup(
    data: OrderLookupRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> dict:
    config = await get_config_or_default(session)
    await rate_limit.enforce(
        LOOKUP_SCOPE,
        rate_limit.client_ip(request),
        config.limits.rate_limit_public_per_minute,
        fail_closed=True,
    )

    try:
        view = await lookup_order(session, config, data.order_code, data.phone)
    except OrderLookupError as exc:
        # The per-order counter in `lookup_service` was just incremented, so the
        # failed attempt has to be committed even though the request "failed".
        await session.commit()
        response.status_code = status.HTTP_404_NOT_FOUND
        return {"ok": False, "message": str(exc)}

    await session.commit()
    return {"ok": True, "order": view.__dict__}


@router.get("")
async def list_orders(
    session: SessionDep,
    _user: RequireEditor,
    status_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """Admin listing. Behind auth, unlike anything customer-facing."""
    from sqlalchemy import func, select

    from src.orders.models import Order

    stmt = select(Order).order_by(Order.id.desc())
    count_stmt = select(func.count()).select_from(Order)
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
        count_stmt = count_stmt.where(Order.status == status_filter)

    total = await session.scalar(count_stmt) or 0
    rows = (
        (await session.execute(stmt.limit(min(limit, 200)).offset(offset))).scalars().all()
    )
    return {
        "total": total,
        "items": [
            {
                "order_code": order.order_code,
                "status": order.status,
                "total_amount": order.total_amount,
                "customer_name": order.customer_name,
                "customer_phone": order.customer_phone,
                "is_test": order.is_test,
                "haravan_push_status": order.haravan_push_status,
                "created_at": order.created_at.isoformat(),
            }
            for order in rows
        ],
    }
