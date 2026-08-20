"""Embed products, skipping anything whose text has not changed.

The skip is the whole point. A nightly full sync touches every product row, but
only the handful whose title, options or description actually moved should cost
tokens. `text_hash` (text + model + dim) decides that, so a model swap also
invalidates correctly without anyone remembering to force a re-embed.

Batching is bounded twice: `embedding.batch_size` per provider call, and
`embedding.max_batches_per_run` per worker run. The second bound exists because
there is one worker process — a full re-embed of 10.000 products must not hold it
for an hour while customer messages queue behind it. Whatever is left over is
reported back so the caller can enqueue the remainder.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llm.embedding_provider import EmbeddingProvider
from src.catalog.embedding_models import ProductEmbedding
from src.catalog.embedding_text import build_embedding_text, text_hash
from src.catalog.models import Product, ProductVariant
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now
from src.usage.service import record_embedding_usage

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class EmbedOutcome:
    considered: int = 0
    skipped_unchanged: int = 0
    embedded: int = 0
    tokens_in: int = 0
    remaining_product_ids: list[int] | None = None


async def _load_products(
    session: AsyncSession, product_ids: list[int] | None, workspace_id: int
) -> list[Product]:
    """Active products to consider. `None` means the whole active catalogue."""
    stmt = select(Product).where(Product.workspace_id == workspace_id, Product.is_active.is_(True))
    if product_ids is not None:
        if not product_ids:
            return []
        stmt = stmt.where(Product.id.in_(product_ids))
    return list((await session.execute(stmt.order_by(Product.id))).scalars().all())


async def _variants_by_product(
    session: AsyncSession, product_ids: list[int]
) -> dict[int, list[ProductVariant]]:
    if not product_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(ProductVariant).where(ProductVariant.product_id.in_(product_ids))
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[int, list[ProductVariant]] = {}
    for row in rows:
        grouped.setdefault(row.product_id, []).append(row)
    return grouped


async def _existing_hashes(session: AsyncSession, product_ids: list[int]) -> dict[int, str]:
    if not product_ids:
        return {}
    rows = await session.execute(
        select(ProductEmbedding.product_id, ProductEmbedding.text_hash).where(
            ProductEmbedding.product_id.in_(product_ids)
        )
    )
    return {product_id: digest for product_id, digest in rows.all()}


async def _upsert_embedding(
    session: AsyncSession,
    product_id: int,
    vector: list[float],
    source_text: str,
    digest: str,
    model: str,
    dim: int,
) -> None:
    row = (
        await session.execute(
            select(ProductEmbedding).where(ProductEmbedding.product_id == product_id)
        )
    ).scalar_one_or_none()
    if row is None:
        row = ProductEmbedding(product_id=product_id)
        session.add(row)
    row.model = model
    row.dim = dim
    row.embedding = vector
    row.source_text = source_text
    row.text_hash = digest
    row.embedded_at = utc_now()


async def embed_products(
    session: AsyncSession,
    provider: EmbeddingProvider,
    config: AgentConfig,
    *,
    product_ids: list[int] | None = None,
    force: bool = False,
    workspace_id: int = 1,
) -> EmbedOutcome:
    """Embed the products whose text changed. `force=True` re-embeds regardless.

    `force` is what the admin "re-embed everything" button uses after a model
    change; it is an explicit, paid-for action, never a default.
    """
    products = await _load_products(session, product_ids, workspace_id)
    outcome = EmbedOutcome(considered=len(products), remaining_product_ids=[])
    if not products:
        return outcome

    ids = [product.id for product in products]
    variants = await _variants_by_product(session, ids)
    hashes = await _existing_hashes(session, ids)

    model = config.embedding.model
    dim = config.embedding.dim
    pending: list[tuple[int, str, str]] = []
    for product in products:
        text = build_embedding_text(product, variants.get(product.id, []), config.embedding)
        digest = text_hash(text, model, dim)
        if not force and hashes.get(product.id) == digest:
            outcome.skipped_unchanged += 1
            continue
        pending.append((product.id, text, digest))

    if not pending:
        logger.info("embed_products_all_fresh", extra={"considered": outcome.considered})
        return outcome

    batch_size = config.embedding.batch_size
    max_batches = config.embedding.max_batches_per_run
    batches = [pending[i : i + batch_size] for i in range(0, len(pending), batch_size)]

    for batch in batches[:max_batches]:
        result = await provider.embed(
            [text for _, text, _ in batch], config.embedding.task_type_document
        )
        for (product_id, text, digest), vector in zip(batch, result.vectors, strict=True):
            await _upsert_embedding(session, product_id, vector, text, digest, model, dim)
        await record_embedding_usage(
            session,
            config,
            model=result.model,
            tokens_in=result.tokens_in,
            workspace_id=workspace_id,
        )
        outcome.embedded += len(batch)
        outcome.tokens_in += result.tokens_in
        await session.commit()

    outcome.remaining_product_ids = [
        product_id for batch in batches[max_batches:] for product_id, _, _ in batch
    ]
    logger.info(
        "embed_products_done",
        extra={
            "considered": outcome.considered,
            "skipped": outcome.skipped_unchanged,
            "embedded": outcome.embedded,
            "tokens_in": outcome.tokens_in,
            "remaining": len(outcome.remaining_product_ids),
        },
    )
    return outcome
