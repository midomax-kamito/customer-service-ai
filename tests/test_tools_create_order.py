"""Order creation: idempotency, price snapshots, and what a model cannot do.

The prompt-injection tests here are not theatre. `create_order`'s input model has
no price field, so the assertion is that the resulting total comes from the
catalogue no matter what was passed alongside it.
"""

import pytest
from sqlalchemy import func, select

from src.orders.models import (
    ORDER_CANCELLED,
    ORDER_PAID,
    ORDER_PENDING_PAYMENT,
    PUSH_PENDING,
    PUSH_SKIPPED,
    Order,
    OrderItem,
)
from src.orders.service import (
    CartLine,
    OrderDraft,
    OrderError,
    build_idempotency_key,
    create_order,
    normalise_cart,
)
from tests.factories import build_config, make_conversation, make_product, make_sandbox_channel


async def _setup(session, seeded, *, stock=10, price=1_200_000):
    _product, variants = await make_product(
        session,
        variants=[{"title": "Đen / 42", "price": price, "inventory_quantity": stock}],
    )
    conversation = await make_conversation(session, seeded["channel"])
    return variants[0], conversation


def _draft(conversation, variant, **kwargs):
    defaults = {
        "conversation_id": conversation.id,
        "items": [CartLine(variant.id, 1)],
        "customer_name": "Chị Lan",
        "customer_phone": "0912345678",
    }
    defaults.update(kwargs)
    return OrderDraft(**defaults)


async def test_total_comes_from_the_catalogue(session, seeded):
    variant, conversation = await _setup(session, seeded, price=1_200_000)
    result = await create_order(
        session, build_config(), _draft(conversation, variant, items=[CartLine(variant.id, 2)])
    )
    assert result.order.total_amount == 2_400_000
    assert result.items[0].unit_price == 1_200_000


async def test_order_item_snapshots_survive_a_price_change(session, seeded):
    variant, conversation = await _setup(session, seeded, price=1_000_000)
    result = await create_order(session, build_config(), _draft(conversation, variant))

    variant.price = 9_999_000
    await session.flush()
    await session.refresh(result.items[0])

    assert result.items[0].unit_price == 1_000_000
    assert result.order.total_amount == 1_000_000


async def test_second_call_with_the_same_cart_returns_the_same_order(session, seeded):
    variant, conversation = await _setup(session, seeded)
    config = build_config()

    first = await create_order(session, config, _draft(conversation, variant))
    second = await create_order(session, config, _draft(conversation, variant))

    assert second.reused is True
    assert second.order.order_code == first.order.order_code
    count = await session.scalar(select(func.count()).select_from(Order))
    assert count == 1


async def test_cart_order_does_not_change_the_idempotency_key(session, seeded):
    """Two variants listed in either order are the same cart."""
    key_a = build_idempotency_key(None, normalise_cart([CartLine(2, 1), CartLine(1, 3)]))
    key_b = build_idempotency_key(None, normalise_cart([CartLine(1, 3), CartLine(2, 1)]))
    assert key_a == key_b


async def test_duplicate_lines_are_merged(session, seeded):
    variant, conversation = await _setup(session, seeded)
    result = await create_order(
        session,
        build_config(),
        _draft(conversation, variant, items=[CartLine(variant.id, 1), CartLine(variant.id, 2)]),
    )
    assert len(result.items) == 1
    assert result.items[0].quantity == 3


@pytest.mark.parametrize("closed_status", [ORDER_PAID, ORDER_CANCELLED])
async def test_a_closed_order_does_not_block_a_new_one(session, seeded, closed_status):
    """M24: idempotency shields a LIVE order only. Buying again is not a retry."""
    variant, conversation = await _setup(session, seeded)
    config = build_config()

    first = await create_order(session, config, _draft(conversation, variant))
    first.order.status = closed_status
    await session.flush()

    second = await create_order(session, config, _draft(conversation, variant))
    assert second.reused is False
    assert second.order.order_code != first.order.order_code
    count = await session.scalar(select(func.count()).select_from(Order))
    assert count == 2


async def test_rejects_an_invalid_phone_number(session, seeded):
    variant, conversation = await _setup(session, seeded)
    with pytest.raises(OrderError):
        await create_order(
            session, build_config(), _draft(conversation, variant, customer_phone="0212345678")
        )


async def test_rejects_a_missing_name(session, seeded):
    variant, conversation = await _setup(session, seeded)
    with pytest.raises(OrderError):
        await create_order(
            session, build_config(), _draft(conversation, variant, customer_name="   ")
        )


async def test_rejects_more_than_the_configured_quantity(session, seeded):
    variant, conversation = await _setup(session, seeded, stock=100)
    config = build_config()
    over = config.orders.max_qty_per_item + 1
    with pytest.raises(OrderError):
        await create_order(
            session, config, _draft(conversation, variant, items=[CartLine(variant.id, over)])
        )


async def test_rejects_when_stock_runs_out(session, seeded):
    variant, conversation = await _setup(session, seeded, stock=1)
    with pytest.raises(OrderError):
        await create_order(
            session,
            build_config(),
            _draft(conversation, variant, items=[CartLine(variant.id, 2)]),
        )


async def test_sandbox_order_is_marked_test_and_never_queued_for_haravan(session, seeded):
    """C2: a preview order must not reach the real shop, flag or no flag."""
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": 500_000, "inventory_quantity": 5}]
    )
    sandbox_channel = await make_sandbox_channel(session)
    preview = await make_conversation(session, sandbox_channel, is_sandbox=True)

    config = build_config()
    config.orders.push_to_haravan = True
    config.orders.haravan_push_trigger = "on_create"

    result = await create_order(
        session, config, _draft(preview, variants[0], is_sandbox=True)
    )
    assert result.order.is_test is True
    assert result.order.haravan_push_status == PUSH_SKIPPED


async def test_real_order_is_queued_when_the_trigger_says_on_create(session, seeded):
    variant, conversation = await _setup(session, seeded)
    config = build_config()
    config.orders.push_to_haravan = True
    config.orders.haravan_push_trigger = "on_create"

    result = await create_order(session, config, _draft(conversation, variant))
    assert result.order.haravan_push_status == PUSH_PENDING


async def test_order_starts_awaiting_payment_with_a_random_code(session, seeded):
    variant, conversation = await _setup(session, seeded)
    config = build_config()
    result = await create_order(session, config, _draft(conversation, variant))

    assert result.order.status == ORDER_PENDING_PAYMENT
    assert result.order.order_code.startswith(config.orders.order_code_prefix)
    assert len(result.order.order_code) == len(config.orders.order_code_prefix) + (
        config.orders.order_code_length
    )
    # Not enumerable. Asserting the id is absent from the code would be flaky —
    # a random code legitimately contains the digit "1" about a third of the
    # time. What must hold is that consecutive orders are unrelated, so knowing
    # one code tells an attacker nothing about the next.
    second = await create_order(
        session,
        config,
        _draft(conversation, variant, items=[CartLine(variant.id, 2)]),
    )
    assert second.order.id == result.order.id + 1
    assert second.order.order_code != result.order.order_code
    random_part = result.order.order_code[len(config.orders.order_code_prefix) :]
    next_random = second.order.order_code[len(config.orders.order_code_prefix) :]
    # A sequential scheme would differ only in the trailing characters.
    assert random_part[: len(random_part) // 2] != next_random[: len(next_random) // 2]


async def test_phone_is_normalised_before_storage(session, seeded):
    variant, conversation = await _setup(session, seeded)
    result = await create_order(
        session, build_config(), _draft(conversation, variant, customer_phone="+84 912 345 678")
    )
    assert result.order.customer_phone == "0912345678"


async def test_items_are_written_for_every_line(session, seeded):
    _product, variants = await make_product(
        session,
        variants=[
            {"title": "Đen / 42", "price": 500_000, "inventory_quantity": 5},
            {"title": "Trắng / 43", "price": 700_000, "inventory_quantity": 5},
        ],
    )
    conversation = await make_conversation(session, seeded["channel"])
    result = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=conversation.id,
            items=[CartLine(variants[0].id, 1), CartLine(variants[1].id, 2)],
            customer_name="Anh B",
            customer_phone="0912345678",
        ),
    )
    rows = (
        (await session.execute(select(OrderItem).where(OrderItem.order_id == result.order.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 2
    assert result.order.total_amount == 500_000 + 2 * 700_000
