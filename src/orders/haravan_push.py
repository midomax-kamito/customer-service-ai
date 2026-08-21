"""Map an internal order onto Haravan's `POST /orders.json` and send it.

Every mapping decision below came out of creating two real orders on the live
store on 2026-08-21 (`plans/reports/verify-260821-0822-haravan-orders-sepay.md`),
because the published docs carry no example request body.

The four rules that are NOT obvious, and that cost a silently broken order each:

1. **`email` is mandatory in practice.** Without it Haravan attaches the order to
   the shared `guest@haravan.com` customer and DISCARDS the name, phone and
   address — no error, no warning. Chat orders have no email, so a stable
   placeholder is derived from the phone number.
2. **Both `billing_address` and `shipping_address` must be sent.** Sending only
   billing loses both.
3. **`name` is composed by Haravan as `"{last_name} {first_name}"`** and the
   `name` field we send is ignored. So the whole customer name goes in
   `last_name`.
4. **`province` / `district` / `ward` are matched by CODE, not by text.** Free
   text is dropped. Chat gives us an address line, not codes, so everything goes
   into `address1` where a human can read it.

Prices are NOT sent. Haravan reads them off `variant_id`, which keeps the
"prices never travel from outside" rule true across the integration boundary.
"""

import logging

import httpx

from src.app.settings import get_settings
from src.catalog.haravan_limiter import LeakyBucketLimiter, get_shared_limiter
from src.config.schemas import AgentConfig
from src.orders.models import Order, OrderItem

logger = logging.getLogger(__name__)

# Haravan needs an email to create a distinct customer; chat orders have none.
# `.invalid` is the RFC-reserved TLD, so this can never reach a real mailbox.
PLACEHOLDER_EMAIL_DOMAIN = "no-email.invalid"

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


class HaravanPushError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 0, retryable: bool = False) -> None:
        self.status_code = status_code
        self.retryable = retryable
        super().__init__(message)


def placeholder_email(phone: str) -> str:
    return f"{phone}@{PLACEHOLDER_EMAIL_DOMAIN}"


def build_order_payload(
    order: Order, items: list[OrderItem], variant_haravan_ids: dict[int, int]
) -> dict:
    """The request body. Raises when a line has no Haravan counterpart."""
    missing = [item.variant_id for item in items if item.variant_id not in variant_haravan_ids]
    if missing:
        raise HaravanPushError(
            f"Không tìm thấy haravan_variant_id cho biến thể {missing}", retryable=False
        )

    email = placeholder_email(order.customer_phone)
    address = {
        # Rule 3: the whole name goes in last_name.
        "first_name": "",
        "last_name": order.customer_name,
        "phone": order.customer_phone,
        # Rule 4: one free-text line, no province/district/ward codes.
        "address1": order.address or "",
        "country": "Vietnam",
    }
    note_parts = [f"Đơn từ AI sales agent: {order.order_code}"]
    if order.note:
        note_parts.append(order.note)

    return {
        "order": {
            "line_items": [
                {"variant_id": variant_haravan_ids[item.variant_id], "quantity": item.quantity}
                for item in items
            ],
            "email": email,
            "customer": {
                "first_name": "",
                "last_name": order.customer_name,
                "email": email,
                "phone": order.customer_phone,
            },
            "billing_address": dict(address),
            "shipping_address": dict(address),
            "note": " | ".join(note_parts),
            "financial_status": "paid" if order.paid_at else "pending",
            "send_receipt": False,
            "send_fulfillment_receipt": False,
        }
    }


async def push_order(
    payload: dict,
    config: AgentConfig,
    *,
    client: httpx.AsyncClient | None = None,
    limiter: LeakyBucketLimiter | None = None,
) -> int:
    """POST the order, returning Haravan's order id.

    Draws from the SAME leaky bucket as the catalogue sync: both spend one shop's
    quota, and two independent limiters would each think they were under budget.
    """
    settings = get_settings()
    if not settings.haravan_access_token:
        raise HaravanPushError("HARAVAN_ACCESS_TOKEN chưa được cấu hình", retryable=False)

    bucket = limiter or get_shared_limiter(
        capacity=config.sync.rate_limit_burst, leak_rate=config.sync.rate_limit_rps
    )
    owns_client = client is None
    http = client or httpx.AsyncClient(
        timeout=httpx.Timeout(config.sync.request_timeout_seconds)
    )
    url = f"{settings.haravan_api_base.rstrip('/')}/orders.json"

    try:
        await bucket.acquire()
        response = await http.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.haravan_access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
    finally:
        if owns_client:
            await http.aclose()

    if response.status_code in RETRYABLE_STATUSES:
        raise HaravanPushError(
            f"Haravan tạm thời từ chối (HTTP {response.status_code})",
            status_code=response.status_code,
            retryable=True,
        )
    if response.status_code >= 400:
        raise HaravanPushError(
            f"Haravan từ chối đơn (HTTP {response.status_code}): {response.text[:300]}",
            status_code=response.status_code,
            retryable=False,
        )

    body = response.json()
    haravan_id = (body.get("order") or {}).get("id")
    if not haravan_id:
        raise HaravanPushError("Haravan trả về 2xx nhưng không có order id", retryable=False)
    return int(haravan_id)
