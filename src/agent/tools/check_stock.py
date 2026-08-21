"""Tool: "còn size 42 không em?"

The interesting part is not the count, it is `variant_matcher`: matching what the
customer called a variant against what Haravan calls it. See that module for why
a plain substring search silently sells the wrong size.

The number returned is availability computed from reservations, not the raw
catalogue figure, and it is stamped with `synced_at` so the model can be honest
that stock is a snapshot rather than live.
"""

import logging

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from sqlalchemy import select

from src.agent.tools.deps import ToolDeps, fail, ok, tool_error
from src.agent.variant_matcher import find_matching_variants
from src.catalog.models import Product, ProductVariant
from src.catalog.product_context import format_price_vnd
from src.orders import reservation_service

logger = logging.getLogger(__name__)


class CheckStockInput(BaseModel):
    product_id: int | None = Field(
        default=None, description="Id sản phẩm, nếu đã biết từ kết quả tìm kiếm"
    )
    variant_id: int | None = Field(
        default=None, description="Id biến thể cụ thể, nếu khách đã chốt màu và size"
    )
    variant_hint: str | None = Field(
        default=None, description="Khách mô tả biến thể, ví dụ 'đen size 42' hoặc 'xanh nhạt M'"
    )


async def check_stock(ctx: RunContext[ToolDeps], data: CheckStockInput) -> dict:
    """Kiểm tra tồn kho của một sản phẩm hoặc một biến thể."""
    deps = ctx.deps
    try:
        if data.product_id is None and data.variant_id is None:
            return fail("Cần biết sản phẩm nào — gọi search_products trước giúp em nha")

        stmt = (
            select(ProductVariant, Product.title, Product.synced_at)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(ProductVariant.is_active.is_(True))
        )
        if data.variant_id is not None:
            stmt = stmt.where(ProductVariant.id == data.variant_id)
        else:
            stmt = stmt.where(ProductVariant.product_id == data.product_id)

        max_variants = deps.config.rag.max_variants_in_tool_reply
        rows = (await deps.session.execute(stmt)).all()
        if not rows:
            return fail("Không tìm thấy sản phẩm đó trong kho")

        variants = [row[0] for row in rows]
        product_title = rows[0][1]
        synced_at = rows[0][2]

        # Only filter by the hint when the customer gave one AND asked about a
        # whole product; a hint alongside an explicit variant_id is noise.
        if data.variant_id is None and data.variant_hint:
            matched = find_matching_variants(variants, data.variant_hint)
            if not matched:
                options = ", ".join(v.title for v in variants[:max_variants])
                return fail(
                    f"Không có phiên bản nào khớp '{data.variant_hint}'. Sản phẩm này có: {options}"
                )
            variants = matched

        available = await reservation_service.available_quantities(
            deps.session, [v.id for v in variants], include_sandbox=deps.is_sandbox
        )
        return ok(
            product_title=product_title,
            synced_at=synced_at.isoformat() if synced_at else None,
            variants=[
                {
                    "variant_id": variant.id,
                    "title": variant.title,
                    "sku": variant.sku,
                    "price": variant.price,
                    "price_text": format_price_vnd(variant.price),
                    "available": available.get(variant.id, 0),
                }
                for variant in variants[:max_variants]
            ],
        )
    except Exception as exc:  # noqa: BLE001
        return tool_error("check_stock", exc, known=())
