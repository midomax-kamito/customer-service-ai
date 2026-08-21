"""Catalogue retrieval for the agent: embed the query, rank, hydrate.

The SQL — including the sellable-stock filter and the SKU shortcut — lives in
`search_queries.py`. This module decides *which* path to take and what it costs.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llm.embedding_provider import EmbeddingProvider
from src.catalog.product_context import ProductHit, VariantView
from src.catalog.search_queries import (
    exact_match_products,
    load_active_products,
    load_sellable_variants,
    vector_search,
)
from src.config.schemas import AgentConfig
from src.usage.service import record_embedding_usage

logger = logging.getLogger(__name__)


async def _load_hits(
    session: AsyncSession, scored: list[tuple[int, float]], workspace_id: int
) -> list[ProductHit]:
    """Hydrate products and their sellable variants, preserving score order.

    A product whose variants all turn out to be unsellable is dropped here rather
    than returned empty: an entry with no buyable option is worse than no entry,
    because the model will still talk about it.
    """
    if not scored:
        return []
    order = {product_id: index for index, (product_id, _) in enumerate(scored)}
    scores = dict(scored)

    products = await load_active_products(session, list(order), workspace_id)
    variants = await load_sellable_variants(session, list(order))

    grouped: dict[int, list[VariantView]] = {}
    for variant in variants:
        grouped.setdefault(variant.product_id, []).append(
            VariantView(
                variant_id=variant.id,
                sku=variant.sku,
                title=variant.title,
                price=variant.price,
                available_quantity=variant.available_quantity,
                options=[o for o in (variant.option1, variant.option2, variant.option3) if o],
            )
        )

    hits = [
        ProductHit(
            product_id=product.id,
            title=product.title,
            vendor=product.vendor,
            product_type=product.product_type,
            description_text=product.description_text,
            score=scores.get(product.id, 0.0),
            variants=grouped[product.id],
        )
        for product in products
        if product.id in grouped
    ]
    hits.sort(key=lambda hit: order[hit.product_id])
    return hits


async def search_similar_products(
    session: AsyncSession,
    provider: EmbeddingProvider,
    config: AgentConfig,
    query: str,
    *,
    top_k: int | None = None,
    min_similarity: float | None = None,
    workspace_id: int = 1,
    channel_id: int | None = None,
    vector_out: list | None = None,
) -> list[ProductHit]:
    """Products relevant to `query` that the shop can actually sell.

    `top_k` / `min_similarity` default to the published config, so changing them
    takes effect on the next turn without a restart.

    The exact-match shortcut runs first and, when it hits, returns without ever
    calling the provider — so a customer pasting a SKU costs nothing.
    """
    limit = top_k if top_k is not None else config.rag.top_k
    threshold = min_similarity if min_similarity is not None else config.rag.min_similarity

    if config.rag.exact_match_shortcut:
        exact = await exact_match_products(session, query, limit, workspace_id)
        hits = await _load_hits(session, exact, workspace_id)
        if hits:
            logger.info("catalog_search_exact_hit", extra={"count": len(hits)})
            return hits[:limit]

    result = await provider.embed([query], config.embedding.task_type_query)
    await record_embedding_usage(
        session,
        config,
        model=result.model,
        tokens_in=result.tokens_in,
        workspace_id=workspace_id,
        channel_id=channel_id,
    )
    if vector_out is not None:
        # Hand the embedding back so the caller can reuse it for the knowledge
        # base search instead of paying for the same vector twice.
        vector_out.append(result.vectors[0])
    scored = await vector_search(session, result.vectors[0], limit, threshold, workspace_id)
    return await _load_hits(session, scored, workspace_id)
