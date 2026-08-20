"""Probe what a Haravan account exposes: scopes, paging behaviour, webhook topics.

Run by hand against a DEV store, never in CI — it makes real API calls. Every
request is a GET; the script cannot modify the shop.

    python scripts/verify-haravan-webhook-topics.py

Result of the 2026-08-20 run is recorded in
`plans/reports/verify-260820-1442-haravan-embedding-baseline.md`. The short
version: products and orders read fine, `limit` is clamped to 50, and every
webhook-management endpoint answers 404 — so the topic names remain unverified
and nothing in the codebase depends on them.
"""

import asyncio
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows consoles default to a legacy code page that cannot encode Vietnamese;
# without this the script dies on its first print instead of on a real problem.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.app.settings import get_settings  # noqa: E402

# Endpoints to probe. Kept as data so adding a candidate is a one-line change.
READ_PROBES = [
    ("products/count.json", "scope com.read_products"),
    ("orders/count.json", "scope com.read_orders"),
    ("shop.json", "shop metadata"),
]
WEBHOOK_PROBES = [
    "webhooks.json",
    "webhook.json",
    "webhooks/count.json",
]
PAGE_SIZES = (50, 250)


async def probe(client: httpx.AsyncClient, base: str, path: str, token: str, **params):
    url = f"{base.rstrip('/')}/{path}"
    try:
        response = await client.get(
            url,
            params=params or None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
    except httpx.HTTPError as exc:
        return None, f"lỗi mạng: {exc}"
    snippet = response.text[:160].replace("\n", " ")
    return response, snippet


async def main() -> int:
    settings = get_settings()
    token = os.environ.get("HARAVAN_ACCESS_TOKEN") or settings.haravan_access_token
    base = os.environ.get("HARAVAN_API_BASE") or settings.haravan_api_base
    if not token:
        print("HARAVAN_ACCESS_TOKEN chưa được đặt trong .env — không có gì để kiểm tra.")
        return 1

    print(f"Base URL: {base}")
    print(f"Token: ...{token[-4:]}\n")

    async with httpx.AsyncClient(timeout=30) as client:
        print("== Quyền đọc ==")
        for path, label in READ_PROBES:
            response, snippet = await probe(client, base, path, token)
            status = response.status_code if response else "—"
            print(f"  {path:<24} HTTP {status:<4} {label}: {snippet}")

        print("\n== Trần page_size (doc ghi 250, thực tế cần đo) ==")
        for size in PAGE_SIZES:
            response, _ = await probe(client, base, "products.json", token, page=1, limit=size)
            count = len(response.json().get("products") or []) if response else 0
            print(f"  limit={size:<4} -> trả về {count} sản phẩm")

        print("\n== Quản lý webhook ==")
        found = False
        for path in WEBHOOK_PROBES:
            response, snippet = await probe(client, base, path, token)
            status = response.status_code if response else "—"
            print(f"  {path:<24} HTTP {status:<4} {snippet}")
            if response is not None and response.status_code == 200:
                found = True

        if not found:
            print(
                "\n  KHÔNG lấy được danh sách topic qua API. Endpoint webhook trong dự án "
                "này không phụ thuộc tên topic, nên đây không phải là blocker — nhưng phải "
                "khai báo webhook thủ công trong trang quản trị Haravan."
            )

        header = None
        response, _ = await probe(client, base, "products/count.json", token)
        if response is not None:
            header = response.headers.get("X-Haravan-Api-Call-Limit")
        print(f"\n== Rate limit ==\n  X-Haravan-Api-Call-Limit: {header}")

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
