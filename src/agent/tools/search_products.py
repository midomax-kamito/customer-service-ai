"""Tool: find products when the pre-loaded RAG block does not cover the question.

The context block already carries the top matches for what the customer just
said, so this exists for the turn AFTER that — "có cái nào rẻ hơn không", "màu
khác thì sao". Every call costs an embedding and a wait, which is why the persona
tells the model not to reach for it reflexively.
"""

import logging

from pydantic import BaseModel, Field
from pydantic_ai import RunContext

from src.agent.tools.deps import ToolDeps, fail, ok, tool_error
from src.catalog.product_context import format_price_vnd
from src.catalog.runtime import build_embedding_provider
from src.catalog.search_service import search_similar_products
from src.orders import reservation_service

logger = logging.getLogger(__name__)


class SearchProductsInput(BaseModel):
    query: str = Field(description="Điều khách đang tìm, viết bằng tiếng Việt tự nhiên")
    limit: int | None = Field(
        default=None, ge=1, le=10, description="Số sản phẩm tối đa muốn xem"
    )


async def search_products(ctx: RunContext[ToolDeps], data: SearchProductsInput) -> dict:
    """Tìm sản phẩm trong kho theo mô tả của khách."""
    deps = ctx.deps
    try:
        if not data.query.strip():
            return fail("Chưa rõ khách muốn tìm gì, hỏi lại khách giúp em nha")

        provider = await build_embedding_provider(deps.config)
        hits = await search_similar_products(
            deps.session,
            provider,
            deps.config,
            data.query,
            top_k=data.limit,
            workspace_id=deps.workspace_id,
            channel_id=deps.channel_id,
        )
        if not hits:
            return ok(products=[], message="Không tìm thấy sản phẩm nào khớp trong kho")

        # Availability is recomputed from reservations rather than read off the
        # variant row: the catalogue number does not know about holds placed in
        # the last few minutes.
        variant_ids = [variant.variant_id for hit in hits for variant in hit.variants]
        available = await reservation_service.available_quantities(
            deps.session, variant_ids, include_sandbox=deps.is_sandbox
        )

        products = []
        for hit in hits:
            variants = [
                {
                    "variant_id": variant.variant_id,
                    "title": variant.title,
                    "price": variant.price,
                    "price_text": format_price_vnd(variant.price),
                    "available": available.get(variant.variant_id, 0),
                }
                for variant in hit.variants
                if available.get(variant.variant_id, 0) > 0
            ]
            if variants:
                products.append({"title": hit.title, "vendor": hit.vendor, "variants": variants})

        if not products:
            return ok(products=[], message="Có sản phẩm khớp nhưng hiện đều hết hàng")
        return ok(products=products)
    except Exception as exc:  # noqa: BLE001 — a tool never raises into the agent loop
        return tool_error("search_products", exc, known=())
