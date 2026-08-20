"""Turn catalogue rows into API responses.

Split from the router so the endpoints read as routing and authorisation, and
this file owns the one thing that is easy to get wrong: filling in the derived
fields (`variant_count`, `has_embedding`, `available_quantity`) for a whole page
with a bounded number of queries instead of one per row.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.embedding_models import ProductEmbedding
from src.catalog.models import Product, ProductVariant
from src.catalog.schemas import ProductOut, VariantOut


def variant_out(variant: ProductVariant) -> VariantOut:
    return VariantOut(
        id=variant.id,
        haravan_variant_id=variant.haravan_variant_id,
        sku=variant.sku,
        title=variant.title,
        price=variant.price,
        inventory_quantity=variant.inventory_quantity,
        committed_quantity=variant.committed_quantity,
        available_quantity=variant.available_quantity,
        option1=variant.option1,
        option2=variant.option2,
        option3=variant.option3,
        is_active=variant.is_active,
    )


async def _active_variant_counts(session: AsyncSession, product_ids: list[int]) -> dict[int, int]:
    if not product_ids:
        return {}
    rows = await session.execute(
        select(ProductVariant.product_id, func.count())
        .where(ProductVariant.product_id.in_(product_ids), ProductVariant.is_active.is_(True))
        .group_by(ProductVariant.product_id)
    )
    return dict(rows.all())


async def _embedded_ids(session: AsyncSession, product_ids: list[int]) -> set[int]:
    if not product_ids:
        return set()
    rows = await session.execute(
        select(ProductEmbedding.product_id).where(ProductEmbedding.product_id.in_(product_ids))
    )
    return set(rows.scalars().all())


async def product_page_items(session: AsyncSession, products: list[Product]) -> list[ProductOut]:
    """One page of list rows. Two extra queries total, not two per product.

    `variants` is left None on purpose: shipping every variant of every row is
    how a product list becomes a megabyte. The detail endpoint has them.
    """
    ids = [product.id for product in products]
    counts = await _active_variant_counts(session, ids)
    embedded = await _embedded_ids(session, ids)

    items: list[ProductOut] = []
    for product in products:
        item = ProductOut.model_validate(product)
        item.variant_count = counts.get(product.id, 0)
        item.has_embedding = product.id in embedded
        item.variants = None
        items.append(item)
    return items


async def product_detail(session: AsyncSession, product: Product) -> ProductOut:
    """Detail row, including every variant — inactive ones too, so an operator
    can see what a sync hid rather than wondering where it went."""
    variants = (
        (
            await session.execute(
                select(ProductVariant)
                .where(ProductVariant.product_id == product.id)
                .order_by(ProductVariant.price)
            )
        )
        .scalars()
        .all()
    )
    embedded = await _embedded_ids(session, [product.id])

    out = ProductOut.model_validate(product)
    out.variants = [variant_out(v) for v in variants]
    out.variant_count = sum(1 for v in variants if v.is_active)
    out.has_embedding = product.id in embedded
    return out
