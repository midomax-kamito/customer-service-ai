"""Create an order, and be safe to call twice.

Three invariants, each of which the tool layer relies on:

1. **Price comes from the database, inside the transaction.** Nothing the model
   said, and nothing in the tool arguments, can influence `total_amount`. A
   prompt injection that talks the bot into "bán 0đ" produces an order at the
   catalogue price.
2. **Stock is re-checked under a row lock**, not trusted from the earlier
   `reserve_stock` call, because a reservation may have expired in between.
3. **M24 — idempotency only shields an order that is still live.** Calling twice
   with the same cart returns the existing order while it is `pending_payment`;
   once it is paid, cancelled or expired the customer is buying again, so a new
   order is created.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.models import Product, ProductVariant
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_in, utc_now
from src.orders import reservation_service
from src.orders.models import (
    ORDER_OPEN_STATUSES,
    ORDER_PENDING_PAYMENT,
    PUSH_PENDING,
    PUSH_SKIPPED,
    RESERVATION_COMMITTED,
    RESERVATION_HELD,
    Order,
    OrderItem,
    StockReservation,
)
from src.orders.order_code import generate_order_code
from src.orders.phone import InvalidPhoneError, mask_phone, normalise_vn_phone

logger = logging.getLogger(__name__)


class OrderError(RuntimeError):
    """Carries Vietnamese the bot can repeat to the customer."""


@dataclass(frozen=True, slots=True)
class CartLine:
    variant_id: int
    quantity: int


@dataclass(frozen=True, slots=True)
class OrderDraft:
    conversation_id: uuid.UUID | None
    items: list[CartLine]
    customer_name: str
    customer_phone: str
    address: str | None = None
    note: str | None = None
    is_sandbox: bool = False
    workspace_id: int = 1


@dataclass(frozen=True, slots=True)
class OrderResult:
    order: Order
    items: list[OrderItem]
    # True when an existing open order was returned rather than a new one made.
    reused: bool


def normalise_cart(items: list[CartLine]) -> list[CartLine]:
    """Merge duplicate variants and sort, so cart order cannot change the hash."""
    merged: dict[int, int] = {}
    for line in items:
        if line.quantity < 1:
            raise OrderError("Số lượng phải lớn hơn 0")
        merged[line.variant_id] = merged.get(line.variant_id, 0) + line.quantity
    return [CartLine(variant_id=vid, quantity=qty) for vid, qty in sorted(merged.items())]


def build_idempotency_key(conversation_id: uuid.UUID | None, items: list[CartLine]) -> str:
    cart = ",".join(f"{line.variant_id}:{line.quantity}" for line in items)
    return hashlib.sha256(f"{conversation_id}|{cart}".encode()).hexdigest()


def _validate_draft(draft: OrderDraft, config: AgentConfig) -> tuple[list[CartLine], str]:
    if not draft.customer_name or not draft.customer_name.strip():
        raise OrderError("Chưa có tên khách hàng")
    try:
        phone = normalise_vn_phone(draft.customer_phone)
    except InvalidPhoneError as exc:
        raise OrderError(str(exc)) from exc

    items = normalise_cart(draft.items)
    if not items:
        raise OrderError("Giỏ hàng trống")
    if len(items) > config.orders.max_items_per_order:
        raise OrderError(
            f"Đơn tối đa {config.orders.max_items_per_order} loại sản phẩm, đơn này có {len(items)}"
        )
    over = [line for line in items if line.quantity > config.orders.max_qty_per_item]
    if over:
        raise OrderError(f"Mỗi loại tối đa {config.orders.max_qty_per_item} cái một đơn")
    return items, phone


async def _find_reusable_order(session: AsyncSession, idempotency_key: str) -> Order | None:
    """M24: an existing order blocks a repeat only while it is still open."""
    order = await session.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
    if order is None:
        return None
    if order.status in ORDER_OPEN_STATUSES:
        return order
    # The old order is done with. Free the key so the same cart can be ordered
    # again — the column is UNIQUE, so it cannot simply be left in place.
    # Re-hashed rather than suffixed: the column is CHAR(64) sized for a sha256
    # digest, and appending anything overflows it.
    order.idempotency_key = hashlib.sha256(
        f"retired|{idempotency_key}|{order.id}".encode()
    ).hexdigest()
    await session.flush()
    return None


async def create_order(
    session: AsyncSession, config: AgentConfig, draft: OrderDraft
) -> OrderResult:
    items, phone = _validate_draft(draft, config)
    idempotency_key = build_idempotency_key(draft.conversation_id, items)

    existing = await _find_reusable_order(session, idempotency_key)
    if existing is not None:
        existing_items = list(
            (await session.execute(select(OrderItem).where(OrderItem.order_id == existing.id)))
            .scalars()
            .all()
        )
        return OrderResult(order=existing, items=existing_items, reused=True)

    variant_ids = [line.variant_id for line in items]
    # FOR UPDATE in ascending id order: same lock discipline as the reservation
    # service, so the two paths cannot deadlock against one another.
    rows = (
        await session.execute(
            select(ProductVariant, Product.title)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(ProductVariant.id.in_(variant_ids))
            .order_by(ProductVariant.id)
            .with_for_update(of=ProductVariant)
        )
    ).all()
    catalogue = {variant.id: (variant, product_title) for variant, product_title in rows}

    missing = [vid for vid in variant_ids if vid not in catalogue]
    if missing:
        raise OrderError("Có sản phẩm trong giỏ không còn tồn tại, mình chọn lại giúp em nha")

    # Reservations this conversation already holds count towards its own claim,
    # so re-checking availability must not treat them as somebody else's block.
    own_holds = await _conversation_holds(session, draft.conversation_id, variant_ids)
    available = await reservation_service.available_quantities(
        session, variant_ids, include_sandbox=draft.is_sandbox
    )
    for line in items:
        variant, _product_title = catalogue[line.variant_id]
        free = available.get(line.variant_id, 0) + own_holds.get(line.variant_id, 0)
        if free < line.quantity:
            raise OrderError(f"'{variant.title}' chỉ còn {free} cái, không đủ {line.quantity} cái")

    order = Order(
        workspace_id=draft.workspace_id,
        order_code=await generate_order_code(session, config),
        conversation_id=draft.conversation_id,
        customer_name=draft.customer_name.strip()[:200],
        customer_phone=phone,
        address=(draft.address or None),
        note=(draft.note or None),
        status=ORDER_PENDING_PAYMENT,
        idempotency_key=idempotency_key,
        is_test=draft.is_sandbox,
        haravan_push_status=_initial_push_status(config, draft.is_sandbox),
    )
    session.add(order)
    await session.flush()

    order_items: list[OrderItem] = []
    total = 0
    for line in items:
        variant, product_title = catalogue[line.variant_id]
        # Snapshot. `variant.price` is read here and never joined to again.
        unit_price = int(variant.price)
        total += unit_price * line.quantity
        order_items.append(
            OrderItem(
                order_id=order.id,
                variant_id=variant.id,
                product_title=product_title,
                variant_title=variant.title,
                sku=variant.sku,
                quantity=line.quantity,
                unit_price=unit_price,
            )
        )
    session.add_all(order_items)
    order.total_amount = total

    await _claim_stock_for_order(session, config, draft, items, order.id)
    await session.flush()

    logger.info(
        "order_created",
        extra={
            "order_code": order.order_code,
            "total_amount": total,
            "phone": mask_phone(phone),
            "is_test": order.is_test,
        },
    )
    return OrderResult(order=order, items=order_items, reused=False)


def _initial_push_status(config: AgentConfig, is_sandbox: bool) -> str:
    """C2: a sandbox order is never queued for Haravan, whatever the flag says."""
    if is_sandbox or not config.orders.push_to_haravan:
        return PUSH_SKIPPED
    return PUSH_PENDING if config.orders.haravan_push_trigger == "on_create" else PUSH_SKIPPED


async def _conversation_holds(
    session: AsyncSession, conversation_id: uuid.UUID | None, variant_ids: list[int]
) -> dict[int, int]:
    if conversation_id is None:
        return {}
    rows = await session.execute(
        select(StockReservation.variant_id, StockReservation.quantity).where(
            StockReservation.conversation_id == conversation_id,
            StockReservation.variant_id.in_(variant_ids),
            StockReservation.status == RESERVATION_HELD,
            StockReservation.expires_at > utc_now(),
        )
    )
    held: dict[int, int] = {}
    for variant_id, quantity in rows:
        held[variant_id] = held.get(variant_id, 0) + int(quantity)
    return held


async def _claim_stock_for_order(
    session: AsyncSession,
    config: AgentConfig,
    draft: OrderDraft,
    items: list[CartLine],
    order_id: int,
) -> None:
    """Make sure every ordered line is represented by a committed reservation.

    Two paths reach here. The normal one is that `reserve_stock` already ran and
    the conversation holds rows to convert. The other is that the model skipped
    straight to `create_order`, or the tool is disabled by config — and then the
    order would exist with NOTHING blocking its stock, so C1's availability
    formula would happily sell the same last item again. Any shortfall is
    therefore reserved here, already `committed`, inside the same transaction and
    under the same row lock that priced the order.
    """
    existing: dict[int, list[StockReservation]] = {}
    if draft.conversation_id is not None:
        rows = (
            (
                await session.execute(
                    select(StockReservation).where(
                        StockReservation.conversation_id == draft.conversation_id,
                        StockReservation.variant_id.in_([line.variant_id for line in items]),
                        StockReservation.status == RESERVATION_HELD,
                    )
                )
            )
            .scalars()
            .all()
        )
        for reservation in rows:
            existing.setdefault(reservation.variant_id, []).append(reservation)
        await reservation_service.commit(session, list(rows), order_id)

    expires_at = utc_in(minutes=config.orders.payment_timeout_minutes)
    for line in items:
        held = sum(r.quantity for r in existing.get(line.variant_id, []))
        shortfall = line.quantity - held
        if shortfall <= 0:
            continue
        session.add(
            StockReservation(
                workspace_id=draft.workspace_id,
                variant_id=line.variant_id,
                conversation_id=draft.conversation_id,
                order_id=order_id,
                quantity=shortfall,
                status=RESERVATION_COMMITTED,
                is_sandbox=draft.is_sandbox,
                # Committed rows leave the formula via the order lifecycle, not
                # the clock, but the column is NOT NULL so it gets the order's
                # own deadline rather than a meaningless value.
                expires_at=expires_at,
            )
        )
    await session.flush()
    # Keep the catalogue's denormalised counter in step inside this transaction,
    # so search stops offering a variant the moment it is fully claimed.
    await reservation_service.project_committed_quantity(
        session, [line.variant_id for line in items]
    )
