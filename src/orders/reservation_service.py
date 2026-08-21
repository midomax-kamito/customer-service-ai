"""Temporary claims on stock, and the availability arithmetic built on them.

C1 — the formula has THREE subtrahends, not two:

    available = inventory_quantity
              - Σ held      reservations that have not expired
              - Σ committed reservations whose order is still open AND whose
                            order Haravan has not been told about yet

The third term is the one the first design missed. A reservation used to vanish
from the maths the moment it became `committed`, which opened a window between
"order created" and "Haravan re-sync reflects it" where the same last item could
be sold again. That window is minutes long on a 15-minute sync.

C2 — sandbox reservations are excluded entirely. A preview conversation must not
be able to make a real customer see "hết hàng".
"""

import logging
from dataclasses import dataclass

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.models import ProductVariant
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_in, utc_now
from src.orders.models import (
    ORDER_PENDING_PAYMENT,
    PUSH_PUSHED,
    RESERVATION_COMMITTED,
    RESERVATION_EXPIRED,
    RESERVATION_HELD,
    RESERVATION_RELEASED,
    Order,
    StockReservation,
)

logger = logging.getLogger(__name__)


class OutOfStockError(RuntimeError):
    """Message is customer-facing Vietnamese — tools surface it verbatim."""

    def __init__(self, message: str, variant_id: int, available: int) -> None:
        self.variant_id = variant_id
        self.available = available
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class ReservationRequest:
    variant_id: int
    quantity: int


def _blocking_reservation_filter(include_sandbox: bool):
    """The two reservation kinds that consume availability.

    Kept as one expression so `available_quantity` and the bulk variant cannot
    drift apart — two copies of this formula is precisely how the window reopens.
    """
    now = utc_now()
    held = and_(
        StockReservation.status == RESERVATION_HELD,
        StockReservation.expires_at > now,
    )
    # A committed reservation stops blocking only once Haravan's own stock
    # reflects the sale; until then our inventory number is stale by that amount.
    committed = and_(
        StockReservation.status == RESERVATION_COMMITTED,
        Order.status == ORDER_PENDING_PAYMENT,
        Order.haravan_push_status != PUSH_PUSHED,
    )
    clause = or_(held, committed)
    if not include_sandbox:
        clause = and_(clause, StockReservation.is_sandbox.is_(False))
    return clause


async def reserved_quantities(
    session: AsyncSession, variant_ids: list[int], *, include_sandbox: bool = False
) -> dict[int, int]:
    """Blocked quantity per variant, in one query rather than N."""
    if not variant_ids:
        return {}
    stmt = (
        select(StockReservation.variant_id, func.coalesce(func.sum(StockReservation.quantity), 0))
        .select_from(StockReservation)
        .outerjoin(Order, Order.id == StockReservation.order_id)
        .where(StockReservation.variant_id.in_(variant_ids))
        .where(_blocking_reservation_filter(include_sandbox))
        .group_by(StockReservation.variant_id)
    )
    rows = await session.execute(stmt)
    return {variant_id: int(total) for variant_id, total in rows}


async def available_quantities(
    session: AsyncSession, variant_ids: list[int], *, include_sandbox: bool = False
) -> dict[int, int]:
    """Sellable quantity per variant. Never negative — a stale sync must not
    produce a number that reads as "we owe stock"."""
    if not variant_ids:
        return {}
    stock_rows = await session.execute(
        select(ProductVariant.id, ProductVariant.inventory_quantity).where(
            ProductVariant.id.in_(variant_ids)
        )
    )
    blocked = await reserved_quantities(session, variant_ids, include_sandbox=include_sandbox)
    return {
        variant_id: max(0, int(stock) - blocked.get(variant_id, 0))
        for variant_id, stock in stock_rows
    }


async def available_quantity(
    session: AsyncSession, variant_id: int, *, include_sandbox: bool = False
) -> int:
    return (await available_quantities(session, [variant_id], include_sandbox=include_sandbox)).get(
        variant_id, 0
    )


async def project_committed_quantity(session: AsyncSession, variant_ids: list[int]) -> None:
    """Refresh `product_variant.committed_quantity` from the reservation rows.

    Phase 02 added that column and the catalogue search filters on
    `inventory_quantity - committed_quantity > 0`, so a variant fully claimed by
    open orders stops being offered at all. This table is the source of truth and
    the column is a PROJECTION of it — recomputed, never incremented, so a missed
    decrement cannot accumulate into a permanently unsellable variant.

    Called inside the same transaction as every reservation state change. Sandbox
    holds are excluded, exactly as they are from `available_quantities`.
    """
    if not variant_ids:
        return
    blocked = await reserved_quantities(session, variant_ids, include_sandbox=False)
    variants = (
        (await session.execute(select(ProductVariant).where(ProductVariant.id.in_(variant_ids))))
        .scalars()
        .all()
    )
    for variant in variants:
        variant.committed_quantity = blocked.get(variant.id, 0)
    await session.flush()


async def hold(
    session: AsyncSession,
    config: AgentConfig,
    items: list[ReservationRequest],
    *,
    conversation_id=None,
    is_sandbox: bool = False,
) -> list[StockReservation]:
    """Claim stock for `orders.reservation_ttl_minutes`.

    Locks the variant rows FOR UPDATE first. Without that lock two concurrent
    turns both read "1 available" and both succeed — the exact oversell this
    table exists to prevent. The lock is taken in ascending variant order so two
    multi-item carts cannot deadlock against each other.
    """
    if not items:
        return []

    variant_ids = sorted({item.variant_id for item in items})
    await session.execute(
        select(ProductVariant.id)
        .where(ProductVariant.id.in_(variant_ids))
        .order_by(ProductVariant.id)
        .with_for_update()
    )

    wanted: dict[int, int] = {}
    for item in items:
        if item.quantity < 1:
            raise ValueError("Số lượng phải lớn hơn 0")
        wanted[item.variant_id] = wanted.get(item.variant_id, 0) + item.quantity

    titles = dict(
        (
            await session.execute(
                select(ProductVariant.id, ProductVariant.title).where(
                    ProductVariant.id.in_(variant_ids)
                )
            )
        ).all()
    )
    # Asymmetric on purpose. A REAL customer never sees sandbox holds, so a
    # preview cannot make the shop look sold out (include_sandbox=False). A
    # SANDBOX turn counts everything, so a preview fails exactly where a real
    # customer would and the demo stays honest (include_sandbox=True).
    available = await available_quantities(session, variant_ids, include_sandbox=is_sandbox)

    for variant_id, quantity in wanted.items():
        if variant_id not in titles:
            raise OutOfStockError(
                f"Không tìm thấy phiên bản sản phẩm (id {variant_id})", variant_id, 0
            )
        free = available.get(variant_id, 0)
        if free < quantity:
            label = titles.get(variant_id) or f"id {variant_id}"
            raise OutOfStockError(
                f"Phiên bản '{label}' chỉ còn {free} cái, không đủ {quantity} cái",
                variant_id,
                free,
            )

    expires_at = utc_in(minutes=config.orders.reservation_ttl_minutes)
    reservations = [
        StockReservation(
            variant_id=variant_id,
            conversation_id=conversation_id,
            quantity=quantity,
            status=RESERVATION_HELD,
            is_sandbox=is_sandbox,
            expires_at=expires_at,
        )
        for variant_id, quantity in wanted.items()
    ]
    session.add_all(reservations)
    await session.flush()
    await project_committed_quantity(session, variant_ids)
    return reservations


async def commit(
    session: AsyncSession, reservations: list[StockReservation], order_id: int
) -> None:
    """Attach held reservations to the order they became.

    They stay in the availability formula — see the module docstring — until the
    order is paid, cancelled, or reflected in Haravan.
    """
    for reservation in reservations:
        reservation.status = RESERVATION_COMMITTED
        reservation.order_id = order_id
    await session.flush()
    await project_committed_quantity(session, [r.variant_id for r in reservations])


async def release(session: AsyncSession, reservations: list[StockReservation]) -> None:
    for reservation in reservations:
        reservation.status = RESERVATION_RELEASED
    await session.flush()
    await project_committed_quantity(session, [r.variant_id for r in reservations])


async def release_for_order(session: AsyncSession, order_id: int) -> int:
    """Free everything an order was holding — used when it is cancelled."""
    rows = (
        (
            await session.execute(
                select(StockReservation).where(
                    StockReservation.order_id == order_id,
                    StockReservation.status.in_((RESERVATION_HELD, RESERVATION_COMMITTED)),
                )
            )
        )
        .scalars()
        .all()
    )
    await release(session, list(rows))
    return len(rows)


async def expire_due(session: AsyncSession) -> int:
    """Cron body: turn timed-out holds into `expired`, returning the stock.

    Only `held` rows expire. A `committed` reservation belongs to a real order
    and is released by the order's own lifecycle, never by a clock.
    """
    rows = (
        (
            await session.execute(
                select(StockReservation).where(
                    StockReservation.status == RESERVATION_HELD,
                    StockReservation.expires_at <= utc_now(),
                )
            )
        )
        .scalars()
        .all()
    )
    for reservation in rows:
        reservation.status = RESERVATION_EXPIRED
    await session.flush()
    await project_committed_quantity(session, [r.variant_id for r in rows])
    if rows:
        logger.info("reservations_expired", extra={"count": len(rows)})
    return len(rows)
