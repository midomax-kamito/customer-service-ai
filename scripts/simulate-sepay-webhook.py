"""Fire a SePay-shaped callback at the local webhook, correctly signed.

SePay has no sandbox, and until an account exists this is the only way to
exercise the real HTTP path — auth, parsing, reconciliation, response body — end
to end. `sepay_webhook.process_payload` is unit-tested separately; this covers
the wiring around it.

    python scripts/simulate-sepay-webhook.py DH-7K3M9QX2ZP 850000
    python scripts/simulate-sepay-webhook.py DH-7K3M9QX2ZP 850000 --repeat 3
    python scripts/simulate-sepay-webhook.py DH-7K3M9QX2ZP 100000 --tamper

`--repeat` proves idempotency: three identical deliveries, one
`payment_transaction` row, one transition to paid.
`--tamper` signs a different body than it sends, so the endpoint must answer 401.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import httpx  # noqa: E402

from src.app.settings import get_settings  # noqa: E402

DEFAULT_URL = "http://localhost:8000/api/webhooks/sepay"


def build_body(order_code: str, amount: int, transaction_id: int, account: str) -> bytes:
    payload = {
        "id": transaction_id,
        "gateway": "MBBank",
        # No timezone offset, exactly as SePay sends it — the reason the column
        # is TEXT rather than a timestamp.
        "transactionDate": "2026-08-21 09:12:33",
        "accountNumber": account,
        "subAccount": "",
        "code": "",
        "content": f"CHUYEN TIEN {order_code}",
        "transferType": "in",
        "description": "",
        "transferAmount": amount,
        "accumulated": 0,
        "referenceCode": f"FT{transaction_id}",
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("order_code")
    parser.add_argument("amount", type=int)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--transaction-id", type=int, default=92704)
    parser.add_argument(
        "--account", default=None, help="Mặc định lấy từ config; đổi để thử nhánh C5"
    )
    parser.add_argument(
        "--tamper", action="store_true", help="Ký một body khác với body gửi đi (phải bị 401)"
    )
    args = parser.parse_args()

    settings = get_settings()
    if not settings.sepay_webhook_secret:
        print("SEPAY_WEBHOOK_SECRET chưa đặt trong .env — endpoint sẽ từ chối mọi request")
        return 2

    account = args.account
    if account is None:
        from src.config.resolver import get_config_or_default
        from src.core.db import SessionFactory, engine

        async with SessionFactory() as session:
            account = (await get_config_or_default(session)).payment.account_number
        await engine.dispose()
        if not account:
            print("payment.account_number chưa cấu hình — dùng --account để chỉ định")
            return 2

    body = build_body(args.order_code, args.amount, args.transaction_id, account)
    signed_body = b'{"tampered":true}' if args.tamper else body
    signature = sign(signed_body, settings.sepay_webhook_secret)

    async with httpx.AsyncClient(timeout=30) as client:
        for attempt in range(1, args.repeat + 1):
            response = await client.post(
                args.url,
                content=body,
                headers={"Content-Type": "application/json", "X-Signature": signature},
            )
            print(f"[{attempt}/{args.repeat}] {response.status_code} {response.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
