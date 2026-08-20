"""Admin API for the catalogue.

Filtering, sorting and paging are done in SQL. The list endpoint must never ship
the whole table for the browser to filter — with 10.000 products that is a slow
page and a wasted database.

`POST /sync` and `POST /re-embed` require `admin`, not `editor`: both spend money
(third-party API load, embedding tokens), which is the same trust level as
setting a channel credential.

Response building lives in `product_presenter.py`.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from src.auth.dependencies import RequireAdmin, RequireEditor, SessionDep
from src.catalog.models import Product, ProductVariant, SyncLog
from src.catalog.product_presenter import product_detail, product_page_items
from src.catalog.schemas import (
    ProductOut,
    ProductPage,
    ReEmbedRequest,
    SyncLogOut,
    SyncLogPage,
    SyncRequest,
    TaskAccepted,
)
from src.core.errors import NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params, paginate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/catalog", tags=["catalog"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1


@router.get("/products", response_model=ProductPage)
async def list_products(
    session: SessionDep,
    params: PageDep,
    _: RequireEditor,
    is_active: bool | None = None,
    vendor: str | None = None,
    product_type: str | None = None,
) -> ProductPage:
    stmt = select(Product).where(Product.workspace_id == DEFAULT_WORKSPACE_ID)
    if params.q:
        term = f"%{params.q}%"
        # Title or SKU: the two things an operator actually types.
        sku_match = (
            select(ProductVariant.id)
            .where(ProductVariant.product_id == Product.id, ProductVariant.sku.ilike(term))
            .exists()
        )
        stmt = stmt.where(Product.title.ilike(term) | sku_match)
    if is_active is not None:
        stmt = stmt.where(Product.is_active.is_(is_active))
    if vendor:
        stmt = stmt.where(Product.vendor == vendor)
    if product_type:
        stmt = stmt.where(Product.product_type == product_type)

    stmt = apply_sort(
        stmt,
        Product,
        params.sort,
        allowed={"id", "title", "vendor", "product_type", "synced_at", "updated_at"},
        default="-synced_at",
    )
    rows, total = await paginate(session, stmt, params)
    items = await product_page_items(session, rows)
    return ProductPage(items=items, total=total, page=params.page, size=params.size)


@router.get("/products/{product_id}", response_model=ProductOut)
async def read_product(product_id: int, session: SessionDep, _: RequireEditor) -> ProductOut:
    product = await session.get(Product, product_id)
    if product is None or product.workspace_id != DEFAULT_WORKSPACE_ID:
        raise NotFoundError("Không tìm thấy sản phẩm")
    return await product_detail(session, product)


@router.get("/sync-logs", response_model=SyncLogPage)
async def list_sync_logs(session: SessionDep, params: PageDep, _: RequireEditor) -> SyncLogPage:
    stmt = select(SyncLog).where(SyncLog.workspace_id == DEFAULT_WORKSPACE_ID)
    stmt = apply_sort(
        stmt, SyncLog, params.sort, allowed={"id", "started_at", "status"}, default="-started_at"
    )
    rows, total = await paginate(session, stmt, params)
    return SyncLogPage(
        items=[SyncLogOut.model_validate(row) for row in rows],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.post("/sync", response_model=TaskAccepted, status_code=status.HTTP_202_ACCEPTED)
async def trigger_sync(body: SyncRequest, user: RequireAdmin) -> TaskAccepted:
    """Enqueue a sync. Returns immediately — progress is read from `/sync-logs`."""
    from src.worker.tasks.sync_catalog import sync_catalog_now

    task = await sync_catalog_now.kiq(mode=body.mode, user_id=user.id)
    logger.info(
        "catalog_sync_requested",
        extra={"mode": body.mode, "user_id": user.id, "task_id": task.task_id},
    )
    return TaskAccepted(
        task_id=task.task_id, message=f"Đã xếp hàng sync {body.mode}. Theo dõi ở /sync-logs."
    )


@router.post("/re-embed", response_model=TaskAccepted, status_code=status.HTTP_202_ACCEPTED)
async def trigger_re_embed(body: ReEmbedRequest, user: RequireAdmin) -> TaskAccepted:
    """Enqueue an embedding pass. `force=true` re-embeds regardless of hash and costs money."""
    from src.worker.tasks.embed_products import embed_products_task

    task = await embed_products_task.kiq(product_ids=body.product_ids or None, force=body.force)
    logger.info(
        "catalog_re_embed_requested",
        extra={"count": len(body.product_ids), "force": body.force, "user_id": user.id},
    )
    scope = f"{len(body.product_ids)} sản phẩm" if body.product_ids else "toàn bộ catalog"
    return TaskAccepted(task_id=task.task_id, message=f"Đã xếp hàng embed {scope}.")
