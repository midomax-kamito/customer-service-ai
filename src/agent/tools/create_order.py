"""Tool: turn a confirmed cart into an order.

Note what the input model does NOT have: no price, no total, no discount, no
`conversation_id`. The model cannot express those, so no wording of a prompt can
smuggle them in. `orders.service` reads price and stock from the database inside
the transaction, and the conversation comes from `ToolDeps`, which the server
built.

`confirmed_by_customer` is the one thing only the model can know — whether the
customer actually said yes. It is checked here rather than trusted implicitly,
so a model that calls this while still negotiating is refused rather than
creating an order the customer never agreed to.
"""

import logging

from pydantic import BaseModel, Field
from pydantic_ai import RunContext

from src.agent.tools.deps import ToolDeps, fail, ok, tool_error
from src.catalog.product_context import format_price_vnd
from src.orders.service import CartLine, OrderDraft, OrderError
from src.orders.service import create_order as create_order_row

logger = logging.getLogger(__name__)


class OrderLineInput(BaseModel):
    variant_id: int = Field(description="Id biến thể lấy từ search_products hoặc check_stock")
    quantity: int = Field(ge=1, description="Số lượng")


class CreateOrderInput(BaseModel):
    items: list[OrderLineInput] = Field(description="Các món khách đặt")
    customer_name: str = Field(description="Họ tên khách, đúng như khách đưa")
    customer_phone: str = Field(description="Số điện thoại khách, đúng như khách đưa")
    address: str | None = Field(default=None, description="Địa chỉ giao hàng nếu khách có nói")
    note: str | None = Field(default=None, description="Ghi chú thêm của khách")
    confirmed_by_customer: bool = Field(
        description="Chỉ đặt true khi khách đã xác nhận rõ ràng là muốn chốt đơn"
    )


async def create_order(ctx: RunContext[ToolDeps], data: CreateOrderInput) -> dict:
    """Tạo đơn hàng sau khi khách đã xác nhận."""
    deps = ctx.deps
    try:
        if not data.confirmed_by_customer:
            return fail(
                "Khách chưa xác nhận. Tóm tắt đơn rồi hỏi khách đồng ý trước khi đặt giúp em nha"
            )

        result = await create_order_row(
            deps.session,
            deps.config,
            OrderDraft(
                conversation_id=deps.conversation_id,
                items=[CartLine(item.variant_id, item.quantity) for item in data.items],
                customer_name=data.customer_name,
                customer_phone=data.customer_phone,
                address=data.address,
                note=data.note,
                is_sandbox=deps.is_sandbox,
                workspace_id=deps.workspace_id,
            ),
        )
        order = result.order
        deps.created_order_code = order.order_code
        return ok(
            order_code=order.order_code,
            total_amount=order.total_amount,
            total_text=format_price_vnd(order.total_amount),
            # M24: the model must say something different when it is handed back
            # an order that already existed, instead of "đã tạo đơn mới".
            already_existed=result.reused,
            items=[
                {
                    "product_title": item.product_title,
                    "variant_title": item.variant_title,
                    "quantity": item.quantity,
                    "unit_price": item.unit_price,
                    "unit_price_text": format_price_vnd(item.unit_price),
                }
                for item in result.items
            ],
        )
    except Exception as exc:  # noqa: BLE001
        return tool_error("create_order", exc, known=(OrderError,))
