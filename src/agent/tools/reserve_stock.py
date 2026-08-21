"""Tool: hold stock while the customer types their name and phone number.

That gap is where the legacy project oversold. The customer says "lấy đôi đó
đi", the bot asks for a phone number, and thirty seconds pass — long enough for
another conversation to buy the last pair.

The hold expires after `orders.reservation_ttl_minutes` whether or not the order
happens, so an abandoned conversation cannot sit on stock forever.
"""

import logging

from pydantic import BaseModel, Field
from pydantic_ai import RunContext

from src.agent.tools.deps import ToolDeps, fail, ok, tool_error
from src.orders import reservation_service
from src.orders.reservation_service import OutOfStockError, ReservationRequest

logger = logging.getLogger(__name__)


class ReserveItem(BaseModel):
    variant_id: int = Field(description="Id biến thể lấy từ search_products hoặc check_stock")
    quantity: int = Field(ge=1, description="Số lượng khách muốn mua")


class ReserveStockInput(BaseModel):
    items: list[ReserveItem] = Field(description="Danh sách biến thể và số lượng cần giữ")


async def reserve_stock(ctx: RunContext[ToolDeps], data: ReserveStockInput) -> dict:
    """Giữ hàng tạm cho khách trong lúc lấy thông tin đặt đơn."""
    deps = ctx.deps
    try:
        if not data.items:
            return fail("Chưa có món nào để giữ")
        if len(data.items) > deps.config.orders.max_items_per_order:
            return fail(
                f"Một đơn tối đa {deps.config.orders.max_items_per_order} loại sản phẩm"
            )
        over = [item for item in data.items if item.quantity > deps.config.orders.max_qty_per_item]
        if over:
            return fail(f"Mỗi loại tối đa {deps.config.orders.max_qty_per_item} cái một đơn")

        reservations = await reservation_service.hold(
            deps.session,
            deps.config,
            [ReservationRequest(item.variant_id, item.quantity) for item in data.items],
            conversation_id=deps.conversation_id,
            is_sandbox=deps.is_sandbox,
        )
        expires_at = reservations[0].expires_at if reservations else None
        return ok(
            reservation_ids=[r.id for r in reservations],
            hold_minutes=deps.config.orders.reservation_ttl_minutes,
            expires_at=expires_at.isoformat() if expires_at else None,
        )
    except Exception as exc:  # noqa: BLE001
        return tool_error("reserve_stock", exc, known=(OutOfStockError, ValueError))
