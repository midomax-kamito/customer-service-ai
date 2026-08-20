"""Persistence for the catalogue sync. Pure SQL/ORM, no HTTP, no orchestration.

Everything keys off `haravan_id` / `haravan_variant_id`, which is what makes the
sync idempotent: re-running overwrites instead of duplicating.

Soft delete only. `order_item` (Phase 03) will reference these rows, so a hard
delete would either abort the transaction or erase a customer's order history.
"""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.haravan_mapper import MappedProduct
from src.catalog.models import Product, ProductVariant


async def upsert_product(
    session: AsyncSession, mapped: MappedProduct, synced_at: datetime, workspace_id: int = 1
) -> tuple[Product, int]:
    """Insert or update one product plus its variants. Returns (product, variant_count).

    The caller commits — one transaction per product, so a single bad row cannot
    abort a whole run.
    """
    product = (
        await session.execute(select(Product).where(Product.haravan_id == mapped.haravan_id))
    ).scalar_one_or_none()

    if product is None:
        product = Product(haravan_id=mapped.haravan_id, workspace_id=workspace_id)
        session.add(product)

    product.title = mapped.title
    product.description_text = mapped.description_text
    product.vendor = mapped.vendor
    product.product_type = mapped.product_type
    product.tags = mapped.tags
    product.handle = mapped.handle
    product.image_url = mapped.image_url
    product.is_active = True
    product.synced_at = synced_at
    await session.flush()

    existing = {
        variant.haravan_variant_id: variant
        for variant in (
            await session.execute(
                select(ProductVariant).where(ProductVariant.product_id == product.id)
            )
        )
        .scalars()
        .all()
    }

    kept: set[int] = set()
    for mapped_variant in mapped.variants:
        variant = existing.get(mapped_variant.haravan_variant_id)
        if variant is None:
            variant = ProductVariant(
                product_id=product.id,
                haravan_variant_id=mapped_variant.haravan_variant_id,
                workspace_id=workspace_id,
            )
            session.add(variant)
        variant.sku = mapped_variant.sku
        variant.title = mapped_variant.title
        variant.price = mapped_variant.price
        # C1: `inventory_quantity` is Haravan's number and is refreshed freely.
        # `committed_quantity` is this system's promise to a local order that has
        # not been pushed yet, and is deliberately NOT touched here — otherwise a
        # sync landing mid-order would heal stock back to its pre-order level and
        # the shop would oversell.
        variant.inventory_quantity = mapped_variant.inventory_quantity
        variant.inventory_management = mapped_variant.inventory_management
        variant.option1 = mapped_variant.option1
        variant.option2 = mapped_variant.option2
        variant.option3 = mapped_variant.option3
        variant.is_active = True
        kept.add(mapped_variant.haravan_variant_id)

    # Variants that vanished from Haravan are hidden, not deleted. An empty
    # `kept` correctly hides every variant of a product that no longer has any.
    for haravan_variant_id, variant in existing.items():
        if haravan_variant_id not in kept and variant.is_active:
            variant.is_active = False

    await session.flush()
    return product, len(mapped.variants)


async def count_stale_active(
    session: AsyncSession, synced_at: datetime, workspace_id: int = 1
) -> int:
    """Active products this run did not touch — the deactivation candidates."""
    stmt = select(Product.id).where(
        Product.workspace_id == workspace_id,
        Product.is_active.is_(True),
        (Product.synced_at.is_(None)) | (Product.synced_at < synced_at),
    )
    return len((await session.execute(stmt)).scalars().all())


async def count_active(session: AsyncSession, workspace_id: int = 1) -> int:
    stmt = select(Product.id).where(
        Product.workspace_id == workspace_id, Product.is_active.is_(True)
    )
    return len((await session.execute(stmt)).scalars().all())


async def mark_missing_inactive(
    session: AsyncSession, synced_at: datetime, workspace_id: int = 1
) -> int:
    """Hide products a FULL run did not touch. Returns how many were hidden.

    Full sync only. An incremental run sees a filtered slice of the catalogue, so
    calling this after one would hide everything that simply had not changed.
    Callers must also have checked the mass-deactivation guard first (M19).
    """
    stmt = (
        update(Product)
        .where(
            Product.workspace_id == workspace_id,
            Product.is_active.is_(True),
            (Product.synced_at.is_(None)) | (Product.synced_at < synced_at),
        )
        .values(is_active=False)
    )
    result = await session.execute(stmt)
    return int(result.rowcount or 0)
