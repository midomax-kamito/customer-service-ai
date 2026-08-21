"""Public order lookup: it must not become an enumeration oracle.

The central assertion repeated here is that a wrong code and a wrong phone give
the SAME answer. Anything that distinguishes them tells an attacker which order
codes are real.
"""

import pytest

from src.core.time_utils import utc_in
from src.orders.lookup_service import NOT_FOUND_MESSAGE, OrderLookupError, lookup_order
from src.orders.service import CartLine, OrderDraft, create_order
from tests.factories import build_config, make_conversation, make_product


async def _order(session, seeded, phone="0912345678"):
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": 500_000, "inventory_quantity": 5}]
    )
    conversation = await make_conversation(session, seeded["channel"])
    result = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=conversation.id,
            items=[CartLine(variants[0].id, 1)],
            customer_name="Chị Lan",
            customer_phone=phone,
        ),
    )
    return result.order


async def test_correct_code_and_phone_returns_the_order(session, seeded):
    order = await _order(session, seeded)
    view = await lookup_order(session, build_config(), order.order_code, "0912345678")

    assert view.order_code == order.order_code
    assert view.total_amount == 500_000
    assert len(view.items) == 1


async def test_phone_is_normalised_before_comparison(session, seeded):
    order = await _order(session, seeded)
    view = await lookup_order(session, build_config(), order.order_code, "+84 912 345 678")
    assert view.order_code == order.order_code


async def test_lowercase_code_still_matches(session, seeded):
    order = await _order(session, seeded)
    view = await lookup_order(session, build_config(), order.order_code.lower(), "0912345678")
    assert view.order_code == order.order_code


async def test_right_code_wrong_phone_is_indistinguishable_from_no_such_order(session, seeded):
    order = await _order(session, seeded)
    config = build_config()

    with pytest.raises(OrderLookupError) as wrong_phone:
        await lookup_order(session, config, order.order_code, "0987654321")
    with pytest.raises(OrderLookupError) as no_such_order:
        await lookup_order(session, config, "DH-ZZZZZZZZZZ", "0912345678")

    assert str(wrong_phone.value) == str(no_such_order.value) == NOT_FOUND_MESSAGE


async def test_malformed_phone_is_also_a_plain_miss(session, seeded):
    order = await _order(session, seeded)
    with pytest.raises(OrderLookupError) as exc:
        await lookup_order(session, build_config(), order.order_code, "not-a-phone")
    assert str(exc.value) == NOT_FOUND_MESSAGE


async def test_repeated_wrong_guesses_lock_the_order(session, seeded):
    """M16: a per-order counter in Postgres survives a Redis restart."""
    order = await _order(session, seeded)
    config = build_config()
    config.orders.lookup_max_attempts = 3

    for _ in range(3):
        with pytest.raises(OrderLookupError):
            await lookup_order(session, config, order.order_code, "0987654321")

    await session.refresh(order)
    assert order.lookup_locked_until is not None

    # Even the CORRECT phone is refused while the lockout stands.
    with pytest.raises(OrderLookupError):
        await lookup_order(session, config, order.order_code, "0912345678")


async def test_lockout_expires(session, seeded):
    order = await _order(session, seeded)
    order.lookup_locked_until = utc_in(minutes=-1)
    await session.flush()

    view = await lookup_order(session, build_config(), order.order_code, "0912345678")
    assert view.order_code == order.order_code


async def test_a_success_clears_the_failure_counter(session, seeded):
    order = await _order(session, seeded)
    config = build_config()
    config.orders.lookup_max_attempts = 5

    with pytest.raises(OrderLookupError):
        await lookup_order(session, config, order.order_code, "0987654321")
    await session.refresh(order)
    assert order.lookup_failed_attempts == 1

    await lookup_order(session, config, order.order_code, "0912345678")
    await session.refresh(order)
    assert order.lookup_failed_attempts == 0


async def test_http_route_returns_a_generic_404(client, seeded):
    response = await client.post(
        "/api/orders/lookup", json={"order_code": "DH-ZZZZZZZZZZ", "phone": "0912345678"}
    )
    assert response.status_code == 404
    assert response.json()["message"] == NOT_FOUND_MESSAGE


async def test_http_route_needs_no_login(client, seeded):
    """Customers are not users; the route is public by design (and throttled)."""
    response = await client.post(
        "/api/orders/lookup", json={"order_code": "DH-AAAAAAAAAA", "phone": "0912345678"}
    )
    assert response.status_code in (404, 429)
