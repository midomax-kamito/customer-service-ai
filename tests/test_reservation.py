"""Stock holds and the C1 availability formula.

The formula has three subtrahends and the third one is the one the first design
missed, so it gets a test of its own: a COMMITTED reservation whose order has not
yet reached Haravan must still block the stock.
"""

import pytest
from sqlalchemy import select

from src.core.time_utils import utc_in
from src.orders import reservation_service
from src.orders.models import (
    PUSH_PUSHED,
    RESERVATION_COMMITTED,
    RESERVATION_EXPIRED,
    RESERVATION_HELD,
    Order,
    StockReservation,
)
from src.orders.reservation_service import OutOfStockError, ReservationRequest
from src.orders.service import CartLine, OrderDraft, create_order
from tests.factories import build_config, make_conversation, make_product, make_sandbox_channel


async def _one_left(session):
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": 500_000, "inventory_quantity": 1}]
    )
    return variants[0]


async def test_available_starts_at_inventory(session, seeded):
    variant = await _one_left(session)
    assert await reservation_service.available_quantity(session, variant.id) == 1


async def test_hold_subtracts_from_availability(session, seeded):
    variant = await _one_left(session)
    conversation = await make_conversation(session, seeded["channel"])

    await reservation_service.hold(
        session,
        build_config(),
        [ReservationRequest(variant.id, 1)],
        conversation_id=conversation.id,
    )
    assert await reservation_service.available_quantity(session, variant.id) == 0


async def test_second_hold_on_the_last_item_is_refused(session, seeded):
    variant = await _one_left(session)
    first = await make_conversation(session, seeded["channel"])
    second = await make_conversation(session, seeded["channel"])
    config = build_config()

    await reservation_service.hold(
        session, config, [ReservationRequest(variant.id, 1)], conversation_id=first.id
    )
    with pytest.raises(OutOfStockError):
        await reservation_service.hold(
            session, config, [ReservationRequest(variant.id, 1)], conversation_id=second.id
        )


async def test_committed_reservation_still_blocks_stock(session, seeded):
    """C1. The oversell window between "order created" and "Haravan knows"."""
    variant = await _one_left(session)
    buyer = await make_conversation(session, seeded["channel"])
    config = build_config()

    result = await create_order(
        session,
        config,
        OrderDraft(
            conversation_id=buyer.id,
            items=[CartLine(variant.id, 1)],
            customer_name="Chị A",
            customer_phone="0912345678",
        ),
    )
    reservation = await session.scalar(
        select(StockReservation).where(StockReservation.order_id == result.order.id)
    )
    assert reservation.status == RESERVATION_COMMITTED
    assert await reservation_service.available_quantity(session, variant.id) == 0

    # A second buyer arriving AFTER the first order exists must be refused.
    latecomer = await make_conversation(session, seeded["channel"])
    with pytest.raises(OutOfStockError):
        await reservation_service.hold(
            session, config, [ReservationRequest(variant.id, 1)], conversation_id=latecomer.id
        )


async def test_pushed_order_releases_the_block(session, seeded):
    """Once Haravan's own stock reflects the sale, blocking again double-counts."""
    variant = await _one_left(session)
    buyer = await make_conversation(session, seeded["channel"])

    result = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=buyer.id,
            items=[CartLine(variant.id, 1)],
            customer_name="Chị A",
            customer_phone="0912345678",
        ),
    )
    result.order.haravan_push_status = PUSH_PUSHED
    await session.flush()

    assert await reservation_service.available_quantity(session, variant.id) == 1


async def test_expired_hold_returns_the_stock(session, seeded):
    variant = await _one_left(session)
    conversation = await make_conversation(session, seeded["channel"])

    reservations = await reservation_service.hold(
        session,
        build_config(),
        [ReservationRequest(variant.id, 1)],
        conversation_id=conversation.id,
    )
    # Reach back in time rather than sleeping through the configured TTL.
    reservations[0].expires_at = utc_in(minutes=-1)
    await session.flush()

    assert await reservation_service.expire_due(session) == 1
    await session.refresh(reservations[0])
    assert reservations[0].status == RESERVATION_EXPIRED
    assert await reservation_service.available_quantity(session, variant.id) == 1


async def test_sandbox_hold_does_not_starve_real_customers(session, seeded):
    """C2. A preview conversation must not make the shop look sold out."""
    variant = await _one_left(session)
    sandbox_channel = await make_sandbox_channel(session)
    preview = await make_conversation(session, sandbox_channel, is_sandbox=True)
    config = build_config()

    await reservation_service.hold(
        session,
        config,
        [ReservationRequest(variant.id, 1)],
        conversation_id=preview.id,
        is_sandbox=True,
    )
    # Invisible to a real customer...
    assert await reservation_service.available_quantity(session, variant.id) == 1
    # ...but visible to another sandbox turn, so the demo stays honest.
    assert (
        await reservation_service.available_quantity(session, variant.id, include_sandbox=True) == 0
    )


async def test_committed_quantity_projection_tracks_reservations(session, seeded):
    """The Phase 02 column that catalogue search filters on stays in step."""
    variant = await _one_left(session)
    conversation = await make_conversation(session, seeded["channel"])

    reservations = await reservation_service.hold(
        session,
        build_config(),
        [ReservationRequest(variant.id, 1)],
        conversation_id=conversation.id,
    )
    await session.refresh(variant)
    assert variant.committed_quantity == 1

    await reservation_service.release(session, reservations)
    await session.refresh(variant)
    assert variant.committed_quantity == 0


async def test_release_for_order_frees_everything(session, seeded):
    variant = await _one_left(session)
    buyer = await make_conversation(session, seeded["channel"])

    result = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=buyer.id,
            items=[CartLine(variant.id, 1)],
            customer_name="Chị A",
            customer_phone="0912345678",
        ),
    )
    freed = await reservation_service.release_for_order(session, result.order.id)
    assert freed == 1
    assert await reservation_service.available_quantity(session, variant.id) == 1


async def test_holds_do_not_survive_as_held_after_commit(session, seeded):
    variant = await _one_left(session)
    buyer = await make_conversation(session, seeded["channel"])
    config = build_config()

    await reservation_service.hold(
        session, config, [ReservationRequest(variant.id, 1)], conversation_id=buyer.id
    )
    await create_order(
        session,
        config,
        OrderDraft(
            conversation_id=buyer.id,
            items=[CartLine(variant.id, 1)],
            customer_name="Chị A",
            customer_phone="0912345678",
        ),
    )
    rows = (
        (
            await session.execute(
                select(StockReservation).where(StockReservation.variant_id == variant.id)
            )
        )
        .scalars()
        .all()
    )
    # Exactly one reservation, converted rather than duplicated by create_order.
    assert len(rows) == 1
    assert rows[0].status == RESERVATION_COMMITTED
    assert rows[0].status != RESERVATION_HELD


async def test_order_row_is_linked_to_its_reservation(session, seeded):
    variant = await _one_left(session)
    buyer = await make_conversation(session, seeded["channel"])
    result = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=buyer.id,
            items=[CartLine(variant.id, 1)],
            customer_name="Chị A",
            customer_phone="0912345678",
        ),
    )
    order = await session.scalar(select(Order).where(Order.id == result.order.id))
    reservation = await session.scalar(
        select(StockReservation).where(StockReservation.order_id == order.id)
    )
    assert reservation is not None
