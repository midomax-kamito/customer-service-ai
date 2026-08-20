"""The SQL behind catalogue retrieval, separated from the orchestration.

Two rules the legacy project learned the hard way live here, in SQL rather than
in a caller, so nothing downstream can forget them:

* **Only sellable stock reaches the agent.** A hit must have at least one active
  variant with `inventory_quantity - committed_quantity > 0`. The bot cheerfully
  recommending an out-of-stock item and then failing to order it was a real defect.
* **Vector search is bad at SKUs.** "KMVH260121.M" has no semantics; embeddings
  rank it near every other alphanumeric string. H14 therefore puts an exact
  SKU / title lookup in front of the vector path.
"""

from sqlalchemy import Select, bindparam, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.embedding_models import ProductEmbedding
from src.catalog.models import Product, ProductVariant


def sellable_variant_exists(product_id_column) -> Select:
    """EXISTS clause for "has something we can actually sell right now"."""
    return (
        select(ProductVariant.id)
        .where(
            ProductVariant.product_id == product_id_column,
            ProductVariant.is_active.is_(True),
            ProductVariant.inventory_quantity - ProductVariant.committed_quantity > 0,
        )
        .exists()
    )


async def exact_match_products(
    session: AsyncSession, query: str, top_k: int, workspace_id: int = 1
) -> list[tuple[int, float]]:
    """SKU or title hit, scored 1.0. Empty list when nothing matches exactly.

    Deliberately narrow: an exact SKU, or a title containing the query as a whole
    phrase. Anything looser would hijack ordinary questions away from the vector
    path, which is the one that actually understands them.
    """
    term = (query or "").strip()
    if len(term) < 2:
        return []

    by_sku = (
        select(ProductVariant.product_id)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(
            Product.workspace_id == workspace_id,
            Product.is_active.is_(True),
            ProductVariant.is_active.is_(True),
            func.lower(ProductVariant.sku) == term.lower(),
        )
        .limit(top_k)
    )
    ids = list((await session.execute(by_sku)).scalars().all())

    if not ids:
        by_title = (
            select(Product.id)
            .where(
                Product.workspace_id == workspace_id,
                Product.is_active.is_(True),
                Product.title.ilike(f"%{term}%"),
            )
            .limit(top_k)
        )
        ids = list((await session.execute(by_title)).scalars().all())

    return [(product_id, 1.0) for product_id in dict.fromkeys(ids)]


async def vector_search(
    session: AsyncSession,
    vector: list[float],
    top_k: int,
    min_similarity: float,
    workspace_id: int,
) -> list[tuple[int, float]]:
    """Nearest products by cosine distance through the HNSW index.

    `<=>` is cosine DISTANCE, so similarity is `1 - distance`. The ORDER BY uses
    the raw distance rather than the similarity expression: only the plain
    distance operator can be answered by the index.
    """
    distance = ProductEmbedding.embedding.cosine_distance(bindparam("query_vector", value=vector))
    stmt = (
        select(ProductEmbedding.product_id, (1 - distance).label("score"))
        .join(Product, Product.id == ProductEmbedding.product_id)
        .where(
            Product.workspace_id == workspace_id,
            Product.is_active.is_(True),
            sellable_variant_exists(Product.id),
            (1 - distance) >= min_similarity,
        )
        .order_by(distance)
        .limit(top_k)
    )
    rows = (await session.execute(stmt)).all()
    return [(int(product_id), float(score)) for product_id, score in rows]


async def load_sellable_variants(
    session: AsyncSession, product_ids: list[int]
) -> list[ProductVariant]:
    """Active, in-stock variants of the given products, cheapest first."""
    if not product_ids:
        return []
    stmt = (
        select(ProductVariant)
        .where(
            ProductVariant.product_id.in_(product_ids),
            ProductVariant.is_active.is_(True),
            ProductVariant.inventory_quantity - ProductVariant.committed_quantity > 0,
        )
        .order_by(ProductVariant.price)
    )
    return list((await session.execute(stmt)).scalars().all())


async def load_active_products(
    session: AsyncSession, product_ids: list[int], workspace_id: int
) -> list[Product]:
    if not product_ids:
        return []
    stmt = select(Product).where(
        Product.id.in_(product_ids),
        Product.workspace_id == workspace_id,
        Product.is_active.is_(True),
    )
    return list((await session.execute(stmt)).scalars().all())
