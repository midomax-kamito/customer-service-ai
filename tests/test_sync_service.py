"""Catalogue sync against a mocked Haravan and a real database.

No network: `respx` answers every request. The database is real because the
behaviours under test — idempotence, soft delete, the advisory lock — are
database behaviours, and a mocked session would only prove the mock works.
"""

import httpx
import pytest
import respx
from sqlalchemy import select

from src.catalog.haravan_client import HaravanClient
from src.catalog.haravan_limiter import LeakyBucketLimiter, reset_shared_limiter
from src.catalog.models import (
    SYNC_MODE_FULL,
    SYNC_MODE_INCREMENTAL,
    SYNC_STATUS_ABORTED,
    SYNC_STATUS_FAILED,
    SYNC_STATUS_SKIPPED,
    SYNC_STATUS_SUCCESS,
    Product,
    ProductVariant,
    SyncLog,
)
from src.catalog.sync_lock import catalog_sync_lock
from src.catalog.sync_service import run_sync
from src.config.defaults import build_default_config
from src.core.db import SessionFactory

API_BASE = "https://haravan.test/com"
PRODUCTS_URL = f"{API_BASE}/products.json"


def product_payload(haravan_id: int, *, title: str = None, variants=None, price=500000.0):
    return {
        "id": haravan_id,
        "title": title or f"Sản phẩm {haravan_id}",
        "body_html": "<p>mô tả</p>",
        "vendor": "KAMITO",
        "product_type": "Chạy bộ",
        "tags": "the thao",
        "handle": f"sp-{haravan_id}",
        "images": [{"src": "https://cdn/a.jpg", "position": 1}],
        "variants": variants
        if variants is not None
        else [
            {
                "id": haravan_id * 10,
                "title": "42",
                "sku": f"SKU-{haravan_id}",
                "price": price,
                "inventory_quantity": 7,
                "inventory_management": "haravan",
                "option1": "42",
            }
        ],
    }


@pytest.fixture
def config():
    cfg = build_default_config()
    # One product per page so paging is genuinely exercised by two-item fixtures.
    cfg.sync.page_size = 1
    cfg.sync.max_retries = 1
    return cfg


def make_client(config) -> HaravanClient:
    reset_shared_limiter()
    return HaravanClient(
        base_url=API_BASE,
        access_token="test-token",
        config=config,
        # Effectively unthrottled: the limiter has its own unit tests, and real
        # sleeps here would make the suite slow for no extra coverage.
        limiter=LeakyBucketLimiter(capacity=1000, leak_rate=10000),
        client=httpx.AsyncClient(),
    )


def paged(pages: list[list[dict]]):
    """Respond page-by-page, then an empty page to end the walk."""

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", 1))
        items = pages[page - 1] if page <= len(pages) else []
        return httpx.Response(200, json={"products": items})

    return handler


async def run(config, mode=SYNC_MODE_INCREMENTAL, **kwargs):
    client = make_client(config)
    try:
        return await run_sync(SessionFactory, client, config, mode=mode, **kwargs)
    finally:
        await client.aclose()


async def active_products(session) -> list[Product]:
    return list(
        (await session.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
    )


class TestPagingAndUpsert:
    @respx.mock
    async def test_two_pages_are_both_consumed(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(
            side_effect=paged([[product_payload(1)], [product_payload(2)]])
        )
        outcome = await run(config)

        assert outcome.status == SYNC_STATUS_SUCCESS
        assert outcome.product_count == 2
        assert outcome.error_count == 0
        assert len(await active_products(session)) == 2

    @respx.mock
    async def test_running_twice_does_not_duplicate(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        await run(config)
        await run(config)

        products = await active_products(session)
        assert len(products) == 1
        variants = (await session.execute(select(ProductVariant))).scalars().all()
        assert len(variants) == 1

    @respx.mock
    async def test_one_bad_product_does_not_stop_the_run(self, seeded, session, config):
        bad = product_payload(2)
        bad["variants"][0]["price"] = "miễn phí"
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)], [bad]]))

        outcome = await run(config)

        assert outcome.product_count == 1
        assert outcome.error_count == 1
        assert outcome.status == SYNC_STATUS_SUCCESS

    @respx.mock
    async def test_price_and_fields_land_correctly(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1, price=849999.9999)]]))
        await run(config)

        variant = (await session.execute(select(ProductVariant))).scalar_one()
        assert variant.price == 850000
        assert variant.inventory_quantity == 7
        assert variant.committed_quantity == 0


class TestSoftDelete:
    @respx.mock
    async def test_full_sync_hides_products_that_vanished(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(
            side_effect=paged([[product_payload(1)], [product_payload(2)]])
        )
        await run(config, mode=SYNC_MODE_FULL)

        # Product 2 disappears from Haravan; the abort ratio is raised so the
        # guard under test here is the soft delete, not the mass-deactivation cap.
        config.sync.mass_deactivation_abort_pct = 90.0
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        outcome = await run(config, mode=SYNC_MODE_FULL)

        assert outcome.deactivated_count == 1
        await session.commit()
        gone = (await session.execute(select(Product).where(Product.haravan_id == 2))).scalar_one()
        await session.refresh(gone)
        assert gone.is_active is False  # hidden, NOT deleted — order history needs it

    @respx.mock
    async def test_incremental_sync_never_deactivates(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(
            side_effect=paged([[product_payload(1)], [product_payload(2)]])
        )
        await run(config, mode=SYNC_MODE_FULL)

        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        outcome = await run(config, mode=SYNC_MODE_INCREMENTAL)

        assert outcome.deactivated_count == 0
        assert len(await active_products(session)) == 2

    @respx.mock
    async def test_removed_variant_is_hidden_not_deleted(self, seeded, session, config):
        two_variants = product_payload(
            1,
            variants=[
                {"id": 11, "sku": "A", "price": 100.0, "inventory_quantity": 1, "option1": "S"},
                {"id": 12, "sku": "B", "price": 200.0, "inventory_quantity": 1, "option1": "M"},
            ],
        )
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[two_variants]]))
        await run(config, mode=SYNC_MODE_FULL)

        one_variant = product_payload(
            1,
            variants=[
                {"id": 11, "sku": "A", "price": 100.0, "inventory_quantity": 1, "option1": "S"}
            ],
        )
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[one_variant]]))
        await run(config, mode=SYNC_MODE_FULL)

        await session.commit()
        rows = (
            (await session.execute(select(ProductVariant).order_by(ProductVariant.sku)))
            .scalars()
            .all()
        )
        assert len(rows) == 2
        assert [r.is_active for r in rows] == [True, False]


class TestRedTeamGuards:
    @respx.mock
    async def test_c1_sync_does_not_heal_committed_stock(self, seeded, session, config):
        """A sync landing mid-order must not undo a local reservation."""
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        await run(config)

        variant = (await session.execute(select(ProductVariant))).scalar_one()
        variant.committed_quantity = 3
        await session.commit()

        await run(config)  # Haravan still reports 7 in stock

        await session.refresh(variant)
        assert variant.inventory_quantity == 7
        assert variant.committed_quantity == 3
        assert variant.available_quantity == 4  # not back to 7

    @respx.mock
    async def test_m19_page_error_blocks_the_deactivation_sweep(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(
            side_effect=paged([[product_payload(1)], [product_payload(2)]])
        )
        await run(config, mode=SYNC_MODE_FULL)

        # Page 1 succeeds, page 2 dies: the run never saw the whole catalogue.
        def flaky(request: httpx.Request) -> httpx.Response:
            if int(request.url.params.get("page", 1)) == 1:
                return httpx.Response(200, json={"products": [product_payload(1)]})
            return httpx.Response(500, json={"error": "boom"})

        respx.get(PRODUCTS_URL).mock(side_effect=flaky)
        outcome = await run(config, mode=SYNC_MODE_FULL)

        assert outcome.status == SYNC_STATUS_FAILED
        assert outcome.deactivated_count == 0
        assert len(await active_products(session)) == 2

    @respx.mock
    async def test_m19_mass_deactivation_is_aborted(self, seeded, session, config):
        payloads = [[product_payload(i)] for i in range(1, 6)]
        respx.get(PRODUCTS_URL).mock(side_effect=paged(payloads))
        await run(config, mode=SYNC_MODE_FULL)

        # Now Haravan returns only one of five — 80% would vanish.
        config.sync.mass_deactivation_abort_pct = 20.0
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        outcome = await run(config, mode=SYNC_MODE_FULL)

        assert outcome.status == SYNC_STATUS_ABORTED
        assert outcome.deactivated_count == 0
        assert len(await active_products(session)) == 5
        assert "ngưỡng" in outcome.error_message

    @respx.mock
    async def test_m19_second_sync_is_skipped_while_one_runs(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))

        async with SessionFactory() as holder, catalog_sync_lock(holder) as acquired:
            assert acquired
            outcome = await run(config)

        assert outcome.status == SYNC_STATUS_SKIPPED
        assert outcome.product_count == 0


class TestSyncLog:
    @respx.mock
    async def test_log_records_the_run(self, seeded, session, config):
        respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        outcome = await run(config, triggered_by="manual")

        row = (await session.execute(select(SyncLog))).scalar_one()
        assert row.id == outcome.sync_log_id
        assert row.status == SYNC_STATUS_SUCCESS
        assert row.triggered_by == "manual"
        assert row.product_count == 1
        assert row.variant_count == 1
        assert row.api_call_count >= 1
        assert row.finished_at is not None

    @respx.mock
    async def test_incremental_run_sends_updated_at_min_after_a_success(
        self, seeded, session, config
    ):
        route = respx.get(PRODUCTS_URL).mock(side_effect=paged([[product_payload(1)]]))
        await run(config)
        assert "updated_at_min" not in route.calls[0].request.url.params

        await run(config)
        last = route.calls[-1].request.url.params
        assert "updated_at_min" in last
