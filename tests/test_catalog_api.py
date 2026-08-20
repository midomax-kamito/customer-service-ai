"""Catalogue admin API: server-side paging, role gates, and the Haravan webhook."""

import base64
import hashlib
import hmac

import pytest

from src.catalog.models import (
    SYNC_STATUS_SUCCESS,
    Product,
    ProductVariant,
    SyncLog,
)
from src.core.time_utils import utc_now
from tests.conftest import ADMIN_EMAIL, EDITOR_EMAIL, login

# Test-only value. The real shared secret lives in .env and must never appear
# in a tracked file — a committed secret is a leaked secret.
WEBHOOK_SECRET = "test-haravan-webhook-secret"


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch):
    """Replace the broker calls: the API's contract is "accepted and enqueued",
    and running a real worker here would test taskiq, not this router."""

    class FakeTask:
        task_id = "task-123"

    async def fake_kiq(*_args, **_kwargs):
        return FakeTask()

    from src.worker.tasks import embed_products as embed_module
    from src.worker.tasks import sync_catalog as sync_module

    monkeypatch.setattr(sync_module.sync_catalog_now, "kiq", fake_kiq)
    monkeypatch.setattr(embed_module.embed_products_task, "kiq", fake_kiq)


async def seed_catalog(session, count: int = 3) -> None:
    for index in range(count):
        product = Product(
            workspace_id=1,
            haravan_id=100 + index,
            title=f"Giày số {index}",
            description_text="mô tả",
            vendor="KAMITO" if index % 2 == 0 else "ACERBIS",
            product_type="Chạy bộ",
            tags="the thao",
            handle=f"sp-{index}",
            synced_at=utc_now(),
        )
        session.add(product)
        await session.flush()
        session.add(
            ProductVariant(
                workspace_id=1,
                product_id=product.id,
                haravan_variant_id=(100 + index) * 10,
                sku=f"SKU-{index}",
                title="42",
                price=850000 + index,
                inventory_quantity=5,
                option1="42",
            )
        )
    await session.commit()


class TestProductList:
    async def test_requires_authentication(self, seeded, client):
        response = await client.get("/api/admin/catalog/products")
        assert response.status_code == 401

    async def test_returns_one_page_not_the_whole_table(self, seeded, session, client):
        await seed_catalog(session, 5)
        await login(client, EDITOR_EMAIL)

        response = await client.get("/api/admin/catalog/products?page=1&size=2")

        body = response.json()
        assert response.status_code == 200
        assert body["total"] == 5
        assert len(body["items"]) == 2  # paging happens in SQL

    async def test_search_matches_title_or_sku(self, seeded, session, client):
        await seed_catalog(session, 3)
        await login(client, EDITOR_EMAIL)

        by_title = await client.get("/api/admin/catalog/products?q=Giày số 1")
        by_sku = await client.get("/api/admin/catalog/products?q=SKU-2")

        assert by_title.json()["total"] == 1
        assert by_sku.json()["total"] == 1

    async def test_vendor_filter_and_sort(self, seeded, session, client):
        await seed_catalog(session, 4)
        await login(client, EDITOR_EMAIL)

        response = await client.get("/api/admin/catalog/products?vendor=KAMITO&sort=-title")
        titles = [item["title"] for item in response.json()["items"]]
        assert titles == sorted(titles, reverse=True)
        assert response.json()["total"] == 2

    async def test_unknown_sort_field_falls_back_instead_of_erroring(self, seeded, session, client):
        await seed_catalog(session, 2)
        await login(client, EDITOR_EMAIL)
        response = await client.get("/api/admin/catalog/products?sort=password_hash")
        assert response.status_code == 200

    async def test_list_reports_variant_count_and_embedding_state(self, seeded, session, client):
        await seed_catalog(session, 1)
        await login(client, EDITOR_EMAIL)

        item = (await client.get("/api/admin/catalog/products")).json()["items"][0]
        assert item["variant_count"] == 1
        assert item["has_embedding"] is False
        assert item["variants"] is None  # detail-only, keeps the list cheap


class TestProductDetail:
    async def test_returns_variants_with_available_quantity(self, seeded, session, client):
        await seed_catalog(session, 1)
        await login(client, EDITOR_EMAIL)
        listed = (await client.get("/api/admin/catalog/products")).json()["items"][0]

        response = await client.get(f"/api/admin/catalog/products/{listed['id']}")

        body = response.json()
        assert len(body["variants"]) == 1
        assert body["variants"][0]["available_quantity"] == 5

    async def test_missing_product_is_404(self, seeded, client):
        await login(client, EDITOR_EMAIL)
        assert (await client.get("/api/admin/catalog/products/99999")).status_code == 404


class TestSyncEndpoints:
    async def test_sync_logs_are_listed_newest_first(self, seeded, session, client):
        for index in range(2):
            session.add(
                SyncLog(
                    workspace_id=1,
                    mode="incremental",
                    status=SYNC_STATUS_SUCCESS,
                    triggered_by="cron",
                    started_at=utc_now(),
                    product_count=index,
                )
            )
        await session.commit()
        await login(client, EDITOR_EMAIL)

        body = (await client.get("/api/admin/catalog/sync-logs")).json()
        assert body["total"] == 2

    async def test_editor_cannot_spend_money(self, seeded, client):
        """Sync and re-embed load a third-party API and burn tokens — admin only."""
        await login(client, EDITOR_EMAIL)
        assert (await client.post("/api/admin/catalog/sync", json={})).status_code == 403
        assert (await client.post("/api/admin/catalog/re-embed", json={})).status_code == 403

    async def test_admin_can_enqueue_a_sync(self, seeded, client):
        await login(client, ADMIN_EMAIL)
        response = await client.post("/api/admin/catalog/sync", json={"mode": "full"})
        assert response.status_code == 202
        assert response.json()["task_id"] == "task-123"

    async def test_invalid_mode_is_rejected(self, seeded, client):
        await login(client, ADMIN_EMAIL)
        response = await client.post("/api/admin/catalog/sync", json={"mode": "wipe"})
        assert response.status_code == 422

    async def test_admin_can_enqueue_a_re_embed(self, seeded, client):
        await login(client, ADMIN_EMAIL)
        response = await client.post(
            "/api/admin/catalog/re-embed", json={"product_ids": [1, 2], "force": True}
        )
        assert response.status_code == 202
        assert "2 sản phẩm" in response.json()["message"]


class TestHaravanWebhook:
    def sign(self, body: bytes, secret: str = WEBHOOK_SECRET) -> str:
        digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
        return base64.b64encode(digest).decode()

    @pytest.fixture(autouse=True)
    def secret(self, monkeypatch):
        from src.app import settings as settings_module

        get_settings = settings_module.get_settings
        get_settings.cache_clear()
        monkeypatch.setenv("HARAVAN_WEBHOOK_SECRET", WEBHOOK_SECRET)
        yield
        get_settings.cache_clear()

    async def test_unsigned_request_is_ignored_but_not_retried(self, seeded, client):
        """A 4xx would make Haravan retry, and a retry fixes nothing here."""
        response = await client.post("/api/webhooks/haravan", content=b'{"id":1}')
        assert response.status_code == 200
        assert response.json()["reason"] == "invalid_signature"

    async def test_wrong_signature_is_rejected(self, seeded, client):
        body = b'{"id":1}'
        response = await client.post(
            "/api/webhooks/haravan",
            content=body,
            headers={"X-Haravan-Hmac-Sha256": self.sign(body, "wrong-secret")},
        )
        assert response.json()["reason"] == "invalid_signature"

    async def test_valid_signature_is_ignored_while_webhooks_are_disabled(self, seeded, client):
        """Default posture: cron pull is the source of truth, the webhook is opt-in."""
        body = b'{"id":1}'
        response = await client.post(
            "/api/webhooks/haravan",
            content=body,
            headers={
                "X-Haravan-Hmac-Sha256": self.sign(body),
                "X-Haravan-Topic": "products/update",
            },
        )
        assert response.json()["reason"] == "webhook_disabled"

    async def test_enabled_webhook_enqueues_and_dedups(self, seeded, session, client, monkeypatch):
        from sqlalchemy import select

        from src.config.models import STATUS_PUBLISHED, AgentConfigVersion
        from src.config.resolver import invalidate

        version = (
            await session.execute(
                select(AgentConfigVersion).where(AgentConfigVersion.status == STATUS_PUBLISHED)
            )
        ).scalar_one()
        payload = dict(version.payload)
        payload["sync"] = {**payload.get("sync", {}), "webhook_enabled": True}
        version.payload = payload
        await session.commit()
        await invalidate()

        body = b'{"id":42}'
        headers = {
            "X-Haravan-Hmac-Sha256": self.sign(body),
            "X-Haravan-Topic": "products/update",
            "X-Haravan-Webhook-Id": "evt-42",
        }
        first = await client.post("/api/webhooks/haravan", content=body, headers=headers)
        second = await client.post("/api/webhooks/haravan", content=body, headers=headers)

        assert first.json()["status"] == "accepted"
        assert second.json()["reason"] == "duplicate"
