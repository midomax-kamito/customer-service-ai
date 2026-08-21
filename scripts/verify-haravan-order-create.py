"""Phase 03 gate: find out what `POST /orders.json` on Haravan actually accepts.

Implementation Step 3. `research/researcher-02-integrations-report.md` §2.1 marks
the order schema UNVERIFIED, and `src/orders/haravan_push.py` cannot be written
against a guess — a wrong field name here means orders silently stop reaching the
shop in production.

    python scripts/verify-haravan-order-create.py            # scope probe only, free
    python scripts/verify-haravan-order-create.py --create   # CREATES A REAL ORDER

`--create` is deliberately opt-in and deliberately not the default: the order it
makes is real and has to be cancelled by hand in the Haravan admin afterwards.
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from src.app.settings import get_settings  # noqa: E402
from src.catalog.models import ProductVariant  # noqa: E402
from src.core.db import SessionFactory, engine  # noqa: E402

# A test order must not consume a real customer's stock, so the smallest
# possible quantity of one variant is used and nothing else.
TEST_QUANTITY = 1


async def pick_variant() -> ProductVariant | None:
    async with SessionFactory() as session:
        stmt = (
            select(ProductVariant)
            .where(ProductVariant.inventory_quantity > 5)
            .order_by(ProductVariant.id)
            .limit(1)
        )
        return (await session.execute(stmt)).scalar_one_or_none()


def dump(label: str, payload: object) -> None:
    print(f"\n--- {label} ---")
    print(json.dumps(payload, ensure_ascii=False, indent=2)[:4000])


async def main() -> int:
    settings = get_settings()
    if not settings.haravan_access_token:
        print("HARAVAN_ACCESS_TOKEN chưa có trong .env")
        return 2

    base = settings.haravan_api_base.rstrip("/")
    headers = {
        "Authorization": f"Bearer {settings.haravan_access_token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        # Step 1 — does the token carry order scopes at all? A 403 here means the
        # private app needs com.read_orders / com.write_orders before anything else.
        probe = await client.get(f"{base}/orders/count.json", headers=headers)
        print(f"GET /orders/count.json -> {probe.status_code} {probe.text[:300]}")
        if probe.status_code == 200:
            listing = await client.get(f"{base}/orders.json?limit=1", headers=headers)
            if listing.status_code == 200:
                orders = listing.json().get("orders") or []
                if orders:
                    # The shape of an EXISTING order is the most reliable schema
                    # documentation there is — better than the published docs.
                    dump("existing order (field reference)", orders[0])

        if "--create" not in sys.argv:
            print("\n(dừng ở đây — thêm --create để tạo đơn thật)")
            return 0

        variant = await pick_variant()
        if variant is None:
            print("Không tìm thấy biến thể còn hàng trong DB — chạy sync catalog trước")
            return 2

        # Attempt 1 (order #10155, 2026-08-21) sent `customer` + `billing_address`
        # only, and Haravan SILENTLY dropped every one of them: the order came
        # back attached to the shared `guest@haravan.com` customer with a blank
        # name and a null phone. An order the shop cannot deliver is worse than a
        # rejected one, so the payload below carries the address on BOTH address
        # objects and gives the customer an email, which is what Haravan appears
        # to match a customer record on.
        phone = "0900000000"
        address = {
            "first_name": "Test",
            "last_name": "AI Agent",
            "name": "Test AI Agent",
            "phone": phone,
            "address1": "So 1 Duong Test",
            "province": "Hồ Chí Minh",
            "district": "Quận 1",
            "ward": "Phường Bến Nghé",
            "country": "Vietnam",
        }
        payload = {
            "order": {
                "line_items": [
                    {"variant_id": variant.haravan_variant_id, "quantity": TEST_QUANTITY}
                ],
                "email": f"ai-agent-test-{variant.haravan_variant_id}@example.com",
                "customer": {
                    "first_name": "Test",
                    "last_name": "AI Agent",
                    "email": f"ai-agent-test-{variant.haravan_variant_id}@example.com",
                    "phone": phone,
                },
                "billing_address": dict(address),
                "shipping_address": dict(address),
                "note": "ĐƠN TEST tạo bởi scripts/verify-haravan-order-create.py — huỷ giúp",
                "financial_status": "pending",
                "send_receipt": False,
                "send_fulfillment_receipt": False,
            }
        }
        dump("request payload", payload)

        response = await client.post(f"{base}/orders.json", headers=headers, json=payload)
        print(f"\nPOST /orders.json -> {response.status_code}")
        try:
            dump("response", response.json())
        except ValueError:
            print(response.text[:2000])

    await engine.dispose()
    return 0 if response.status_code < 400 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
