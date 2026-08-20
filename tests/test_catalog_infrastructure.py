"""Limiter, config-driven cron matching, startup dim guard, Haravan client retries."""

import asyncio

import httpx
import pytest
import respx
from sqlalchemy import text

from src.catalog.embedding_dim_check import (
    EmbeddingDimMismatch,
    assert_embedding_dim,
    column_vector_dim,
)
from src.catalog.haravan_client import HARAVAN_MAX_PAGE_SIZE, HaravanApiError, HaravanClient
from src.catalog.haravan_limiter import (
    LeakyBucketLimiter,
    get_shared_limiter,
    reset_shared_limiter,
)
from src.config.defaults import DEFAULT_EMBEDDING_DIM, build_default_config
from src.core.cron_match import cron_matches, cron_matches_now
from src.core.db import engine
from src.core.time_utils import utc_now

API_BASE = "https://haravan.test/com"


class TestLeakyBucket:
    async def test_burst_up_to_capacity_is_immediate(self):
        limiter = LeakyBucketLimiter(capacity=5, leak_rate=1)
        loop = asyncio.get_running_loop()
        start = loop.time()
        for _ in range(5):
            await limiter.acquire()
        assert loop.time() - start < 0.1

    async def test_exceeding_capacity_waits_for_a_refill(self):
        limiter = LeakyBucketLimiter(capacity=1, leak_rate=20)  # a token every 50ms
        loop = asyncio.get_running_loop()
        await limiter.acquire()
        start = loop.time()
        await limiter.acquire()
        assert loop.time() - start >= 0.03

    async def test_pause_drains_the_bucket(self):
        """After a 429 the local tokens are a lie; spending them re-triggers it."""
        limiter = LeakyBucketLimiter(capacity=10, leak_rate=1000)
        await limiter.pause(0.0)
        assert limiter._tokens == 0.0

    @pytest.mark.parametrize("bad", [(0, 1), (5, 0), (5, -1)])
    def test_invalid_parameters_are_rejected(self, bad):
        with pytest.raises(ValueError):
            LeakyBucketLimiter(capacity=bad[0], leak_rate=bad[1])

    def test_shared_limiter_is_reused_until_the_config_changes(self):
        reset_shared_limiter()
        first = get_shared_limiter(80, 3.0)
        assert get_shared_limiter(80, 3.0) is first
        assert get_shared_limiter(80, 1.0) is not first
        reset_shared_limiter()


class TestHaravanClient:
    def make_client(self, config, transport_client):
        return HaravanClient(
            base_url=API_BASE,
            access_token="tok-ABCD",
            config=config,
            limiter=LeakyBucketLimiter(capacity=1000, leak_rate=10000),
            client=transport_client,
        )

    @pytest.fixture
    def config(self):
        cfg = build_default_config()
        cfg.sync.max_retries = 2
        return cfg

    def test_missing_token_fails_at_construction(self, config):
        with pytest.raises(HaravanApiError, match="HARAVAN_ACCESS_TOKEN"):
            HaravanClient(
                base_url=API_BASE,
                access_token="",
                config=config,
                limiter=LeakyBucketLimiter(80, 3),
            )

    @respx.mock
    async def test_page_size_is_clamped_to_the_verified_ceiling(self, config):
        """The API advertises 250 and silently returns 50. Asking for 250 would
        make the pager believe a full page was short, and stop early."""
        config.sync.page_size = 250
        route = respx.get(f"{API_BASE}/products.json").mock(
            return_value=httpx.Response(200, json={"products": []})
        )
        async with httpx.AsyncClient() as http:
            client = self.make_client(config, http)
            [product async for product in client.iter_products()]
        assert route.calls[0].request.url.params["limit"] == str(HARAVAN_MAX_PAGE_SIZE)

    @respx.mock
    async def test_429_is_retried_after_the_retry_after_delay(self, config):
        responses = [
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"count": 7}),
        ]
        respx.get(f"{API_BASE}/products/count.json").mock(side_effect=responses)
        async with httpx.AsyncClient() as http:
            client = self.make_client(config, http)
            assert await client.count_products() == 7
            assert client.call_count == 2

    @respx.mock
    async def test_5xx_is_retried_then_surfaces(self, config):
        respx.get(f"{API_BASE}/products/count.json").mock(
            return_value=httpx.Response(503, text="down")
        )
        async with httpx.AsyncClient() as http:
            client = self.make_client(config, http)
            with pytest.raises(HaravanApiError):
                await client.count_products()
            assert client.call_count == config.sync.max_retries + 1

    @respx.mock
    async def test_401_message_masks_the_token(self, config):
        respx.get(f"{API_BASE}/products/count.json").mock(
            return_value=httpx.Response(401, text="unauthorized")
        )
        async with httpx.AsyncClient() as http:
            client = self.make_client(config, http)
            with pytest.raises(HaravanApiError) as excinfo:
                await client.count_products()
        message = str(excinfo.value)
        assert "tok-ABCD" not in message
        assert "...ABCD" in message

    @respx.mock
    async def test_pager_stops_on_a_short_page(self, config):
        config.sync.page_size = 2

        def handler(request):
            page = int(request.url.params["page"])
            items = [{"id": 1}, {"id": 2}] if page == 1 else [{"id": 3}]
            return httpx.Response(200, json={"products": items})

        route = respx.get(f"{API_BASE}/products.json").mock(side_effect=handler)
        async with httpx.AsyncClient() as http:
            client = self.make_client(config, http)
            items = [item async for item in client.iter_products()]
        assert len(items) == 3
        assert len(route.calls) == 2


class TestCronMatching:
    def test_every_fifteen_minutes(self):
        moment = utc_now().replace(minute=15)
        assert cron_matches("*/15 * * * *", moment)
        assert not cron_matches("*/15 * * * *", moment.replace(minute=16))

    def test_specific_hour(self):
        moment = utc_now().replace(hour=3, minute=0)
        assert cron_matches("0 3 * * *", moment)
        assert not cron_matches("0 3 * * *", moment.replace(hour=4))

    def test_lists_and_ranges(self):
        moment = utc_now().replace(minute=5, hour=9)
        assert cron_matches("5,10 8-10 * * *", moment)
        assert not cron_matches("5,10 8-10 * * *", moment.replace(hour=11))

    def test_weekday_field(self):
        # 2026-08-24 is a Monday.
        monday = utc_now().replace(year=2026, month=8, day=24, hour=1, minute=0)
        assert cron_matches("0 1 * * 1", monday)
        assert not cron_matches("0 1 * * 0", monday)

    @pytest.mark.parametrize("bad", ["not a cron", "* * *", "99 * * * *", "* * * * */0"])
    def test_unparseable_expression_errs_towards_running(self, bad):
        """Refusing to sync because of a typo is worse than syncing too often."""
        assert cron_matches(bad, utc_now()) is True

    def test_now_helper_accepts_a_timezone(self):
        assert cron_matches_now("* * * * *", "Asia/Ho_Chi_Minh") is True


class TestEmbeddingDimGuard:
    async def test_live_columns_match_the_configured_dim(self, migrated_database):
        async with engine.connect() as conn:
            assert (
                await column_vector_dim(conn, "product_embedding", "embedding")
                == DEFAULT_EMBEDDING_DIM
            )
            await assert_embedding_dim(conn, DEFAULT_EMBEDDING_DIM)

    async def test_mismatch_refuses_and_names_both_numbers(self, migrated_database):
        async with engine.connect() as conn:
            with pytest.raises(EmbeddingDimMismatch) as excinfo:
                await assert_embedding_dim(conn, 768)
        message = str(excinfo.value)
        assert "768" in message
        assert str(DEFAULT_EMBEDDING_DIM) in message

    async def test_absent_table_is_tolerated(self, migrated_database):
        """A fresh checkout before `alembic upgrade head` must not be a hard stop."""
        async with engine.connect() as conn:
            assert await column_vector_dim(conn, "no_such_table", "embedding") is None
            await conn.execute(text("SELECT 1"))
