"""The public order lookup.

There is deliberately NO endpoint that lists orders by phone number, and no way
for the public route to tell "wrong code" apart from "wrong phone". Both are the
same 404 with the same message.

M16 — the public route is rate limited **fail-closed**: when Redis is
unreachable, `check_limit(fail_closed=True)` falls back to an in-process counter
rather than waving everyone through. Losing Redis must not become open season on
guessing order codes.

The admin listing that used to live here moved to `admin_api/reconciliation_router.py`
in Phase 04 Track B: it predated the shared pagination contract, returned raw
dicts and had no search or date filter. Two order lists would have drifted.
"""

import logging

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from src.auth.dependencies import SessionDep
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
