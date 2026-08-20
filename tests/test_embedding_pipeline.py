"""Embedding pipeline: the hash skip, batching, cost accounting, KB indexing.

Every case runs through `FakeEmbeddingProvider`, so the suite makes no network
call and consumes no quota — which is the whole reason the legacy project had no
tests here at all.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select

from src.agent.llm.embedding_provider import (
    EmbeddingProviderError,
    FakeEmbeddingProvider,
    build_provider,
)
from src.catalog.embedding_models import KbChunk, KbDocument, ProductEmbedding
from src.catalog.embedding_service import embed_products
from src.catalog.kb_service import reindex_document, search_kb
from src.catalog.models import Product, ProductVariant
from src.config.defaults import DEFAULT_EMBEDDING_DIM, build_default_config
from src.usage.models import LlmUsage
from src.usage.service import embedding_cost_usd

# Must match the vector column width in migration 0002 — the database rejects
# anything else, which is exactly the fail-fast this phase is built around.
DIM = DEFAULT_EMBEDDING_DIM


@pytest.fixture
def config():
    cfg = build_default_config()
    cfg.embedding.dim = DIM
    cfg.embedding.model = "fake-embedding"
    cfg.embedding.batch_size = 2
    return cfg


@pytest.fixture
def provider():
    return FakeEmbeddingProvider(dim=DIM, model="fake-embedding")


async def make_products(session, count: int, title_prefix: str = "Giày") -> list[Product]:
    products = []
    for index in range(count):
        product = Product(
            workspace_id=1,
            haravan_id=1000 + index,
            title=f"{title_prefix} {index}",
            description_text="mô tả",
            vendor="KAMITO",
            product_type="Chạy bộ",
            tags="the thao",
            handle=f"sp-{index}",
        )
        session.add(product)
        await session.flush()
        session.add(
            ProductVariant(
                workspace_id=1,
                product_id=product.id,
                haravan_variant_id=(1000 + index) * 10,
                sku=f"SKU-{index}",
                title="42",
                price=500000,
                inventory_quantity=5,
                option1="42",
            )
        )
        products.append(product)
    await session.commit()
    return products


class TestHashSkip:
    async def test_second_run_calls_the_provider_zero_times(
        self, seeded, session, config, provider
    ):
        await make_products(session, 3)

        first = await embed_products(session, provider, config)
        assert first.embedded == 3
        calls_after_first = len(provider.calls)

        second = await embed_products(session, provider, config)
        assert second.embedded == 0
        assert second.skipped_unchanged == 3
        assert len(provider.calls) == calls_after_first  # no new provider call

    async def test_changed_title_is_re_embedded(self, seeded, session, config, provider):
        products = await make_products(session, 2)
        await embed_products(session, provider, config)

        products[0].title = "Giày chạy bộ mới"
        await session.commit()

        outcome = await embed_products(session, provider, config)
        assert outcome.embedded == 1
        assert outcome.skipped_unchanged == 1

    async def test_model_change_invalidates_every_row(self, seeded, session, config, provider):
        await make_products(session, 2)
        await embed_products(session, provider, config)

        config.embedding.model = "fake-embedding-v2"
        outcome = await embed_products(session, provider, config)
        assert outcome.embedded == 2

    async def test_force_ignores_the_hash(self, seeded, session, config, provider):
        await make_products(session, 2)
        await embed_products(session, provider, config)

        outcome = await embed_products(session, provider, config, force=True)
        assert outcome.embedded == 2
        assert outcome.skipped_unchanged == 0


class TestBatching:
    async def test_batch_size_is_respected(self, seeded, session, config, provider):
        await make_products(session, 5)
        config.embedding.batch_size = 2

        await embed_products(session, provider, config)

        assert [len(call) for call in provider.calls] == [2, 2, 1]

    async def test_run_cap_defers_the_remainder(self, seeded, session, config, provider):
        await make_products(session, 5)
        config.embedding.batch_size = 2
        config.embedding.max_batches_per_run = 1

        outcome = await embed_products(session, provider, config)

        assert outcome.embedded == 2
        assert len(outcome.remaining_product_ids) == 3

    async def test_vectors_are_stored_with_model_and_dim(self, seeded, session, config, provider):
        await make_products(session, 1)
        await embed_products(session, provider, config)

        row = (await session.execute(select(ProductEmbedding))).scalar_one()
        assert row.dim == DIM
        assert row.model == "fake-embedding"
        assert len(row.embedding) == DIM
        assert "Giày 0" in row.source_text


class TestUsageAccounting:
    async def test_ledger_row_is_written_with_a_price_snapshot(
        self, seeded, session, config, provider
    ):
        await make_products(session, 2)
        config.pricing.embedding_per_1m_usd = 0.20
        config.pricing.usd_to_vnd = 25000.0

        outcome = await embed_products(session, provider, config)

        rows = (await session.execute(select(LlmUsage))).scalars().all()
        assert rows
        assert all(row.purpose == "embedding" for row in rows)
        assert sum(row.tokens_in for row in rows) == outcome.tokens_in
        snapshot = rows[0].unit_price_snapshot
        assert snapshot["embedding_per_1m_usd"] == 0.20
        assert snapshot["dim"] == DIM

    def test_cost_uses_decimal_arithmetic(self):
        assert embedding_cost_usd(1_000_000, 0.20) == Decimal("0.20")
        assert embedding_cost_usd(0, 0.20) == Decimal(0)
        # An unpublished price yields zero, never an invented rate.
        assert embedding_cost_usd(1_000_000, 0.0) == Decimal(0)


class TestProviderContract:
    async def test_fake_provider_is_deterministic_and_normalised(self, provider):
        first = await provider.embed(["giày chạy bộ"], "RETRIEVAL_DOCUMENT")
        second = await provider.embed(["giày chạy bộ"], "RETRIEVAL_DOCUMENT")
        assert first.vectors == second.vectors
        assert abs(sum(v * v for v in first.vectors[0]) - 1.0) < 1e-9

    async def test_unknown_provider_is_rejected(self, config):
        config.embedding.provider = "somethingelse"
        with pytest.raises(EmbeddingProviderError):
            await build_provider(config, "key")

    async def test_gemini_provider_without_key_fails_loudly(self, config):
        config.embedding.provider = "gemini"
        with pytest.raises(EmbeddingProviderError, match="EMBEDDING_API_KEY"):
            await build_provider(config, "")


class TestKnowledgeBase:
    async def test_document_is_chunked_and_embedded(self, seeded, session, config, provider):
        config.rag.kb_chunk_chars = 50
        config.rag.kb_chunk_overlap_chars = 10
        document = KbDocument(
            workspace_id=1, title="Chính sách đổi trả", raw_text="x" * 200, source_type="text"
        )
        session.add(document)
        await session.flush()

        count = await reindex_document(session, provider, config, document)
        await session.commit()

        chunks = (await session.execute(select(KbChunk))).scalars().all()
        assert count == len(chunks) > 1
        assert all(len(chunk.embedding) == DIM for chunk in chunks)

    async def test_reindex_is_free_when_nothing_changed(self, seeded, session, config, provider):
        document = KbDocument(workspace_id=1, title="FAQ", raw_text="nội dung", source_type="text")
        session.add(document)
        await session.flush()

        await reindex_document(session, provider, config, document)
        calls = len(provider.calls)
        await reindex_document(session, provider, config, document)
        assert len(provider.calls) == calls

    async def test_shortened_document_drops_its_tail_chunks(
        self, seeded, session, config, provider
    ):
        config.rag.kb_chunk_chars = 20
        config.rag.kb_chunk_overlap_chars = 0
        document = KbDocument(workspace_id=1, title="FAQ", raw_text="a" * 100, source_type="text")
        session.add(document)
        await session.flush()
        await reindex_document(session, provider, config, document)
        await session.commit()

        document.raw_text = "a" * 20
        await reindex_document(session, provider, config, document)
        await session.commit()

        chunks = (await session.execute(select(KbChunk))).scalars().all()
        assert len(chunks) == 1

    async def test_search_kb_returns_nothing_when_disabled(self, seeded, session, config, provider):
        config.rag.include_kb = False
        assert await search_kb(session, provider, config, "chính sách") == []
