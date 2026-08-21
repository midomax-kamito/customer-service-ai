"""Orders and payment reconciliation — the H9 recovery path.

The cases that matter are the ones an operator reaches for when money has gone
missing: an order nobody paid, a callback that matched nothing, and a Haravan
push that failed. Plus the rule that keeps a third party's bank details out of
an editor's hands.
"""

from datetime import timedelta

from src.core.time_utils import utc_now
from src.orders.models import ORDER_PAID, ORDER_PENDING_PAYMENT, Order
from src.payments.models import TX_MATCHED, TX_UNMATCHED, PaymentTransaction
from tests.conftest import EDITOR_EMAIL, login
from tests.factories import make_product


async def make_order(session, *, code, status=ORDER_PENDING_PAYMENT, hours_ago=0, **extra):
    order = Order(
        workspace_id=1,
        order_code=code,
        idempotency_key=f"key-{code}",
        status=status,
        total_amount=extra.pop("total_amount", 1_300_000),
        customer_name=extra.pop("customer_name", "Trần Nhơn Hoà"),
        customer_phone=extra.pop("customer_phone", "0912345678"),
        created_at=utc_now() - timedelta(hours=hours_ago),
        **extra,
    )
    session.add(order)
    await session.flush()
    return order


async def make_transaction(session, *, tx_id, status=TX_UNMATCHED, order=None, amount=1_300_000):
    row = PaymentTransaction(
        workspace_id=1,
        sepay_transaction_id=tx_id,
        transfer_amount=amount,
        content=f"DH-TEST{tx_id}",
        reference_code=f"REF{tx_id}",
        status=status,
        source="webhook",
        matched_order_id=order.id if order else None,
        raw_payload={"accountNumber": "9999888877", "gateway": "MBBank"},
    )
    session.add(row)
    await session.flush()
    return row


# --- orders -------------------------------------------------------------------


async def test_order_list_hides_test_orders(client, seeded, session):
    """C2 on the money side: a preview order is not a sale."""
    await make_order(session, code="DH-REAL000001")
    await make_order(session, code="DH-TEST000001", is_test=True)
    await session.commit()

    await login(client)
    assert (await client.get("/api/admin/orders")).json()["total"] == 1
    assert (await client.get("/api/admin/orders?include_test=true")).json()["total"] == 2


async def test_overdue_flag_uses_the_configured_threshold(client, seeded, session):
    """H9: an order awaiting payment past the alert window must be visible."""
    await make_order(session, code="DH-FRESH00001", hours_ago=0)
    await make_order(session, code="DH-STALE00001", hours_ago=48)
    await session.commit()

    await login(client)
    body = (await client.get("/api/admin/orders")).json()
    flags = {item["order_code"]: item["is_overdue"] for item in body["items"]}
    assert flags["DH-STALE00001"] is True
    assert flags["DH-FRESH00001"] is False

    only = (await client.get("/api/admin/orders?overdue_only=true")).json()
    assert only["total"] == 1
    assert only["items"][0]["order_code"] == "DH-STALE00001"


async def test_a_paid_order_is_never_overdue(client, seeded, session):
    await make_order(session, code="DH-PAID000001", status=ORDER_PAID, hours_ago=72)
    await session.commit()

    await login(client)
    assert (await client.get("/api/admin/orders")).json()["items"][0]["is_overdue"] is False


async def test_order_search_matches_code_and_phone(client, seeded, session):
    await make_order(session, code="DH-FINDME0001", customer_phone="0987654321")
    await session.commit()

    await login(client)
    assert (await client.get("/api/admin/orders?q=FINDME")).json()["total"] == 1
    assert (await client.get("/api/admin/orders?q=0987654321")).json()["total"] == 1
    assert (await client.get("/api/admin/orders?q=khongco")).json()["total"] == 0


async def test_order_detail_freezes_the_line_items(client, seeded, session):
    from src.orders.models import OrderItem

    # A real variant: `order_item.variant_id` is a RESTRICT foreign key, which is
    # what stops a line item outliving the thing it refers to.
    _, variants = await make_product(session)
    order = await make_order(session, code="DH-DETAIL0001")
    session.add(
        OrderItem(
            order_id=order.id,
            variant_id=variants[0].id,
            product_title="Giày Pickleball Kamito",
            variant_title="Đỏ đen / 42",
            sku="KMT-42",
            quantity=2,
            unit_price=650_000,
        )
    )
    await session.commit()

    await login(client)
    body = (await client.get("/api/admin/orders/DH-DETAIL0001")).json()
    assert body["items"][0]["title"] == "Giày Pickleball Kamito — Đỏ đen / 42"
    assert body["items"][0]["line_total"] == 1_300_000


async def test_order_code_lookup_is_case_insensitive(client, seeded, session):
    await make_order(session, code="DH-UPPER00001")
    await session.commit()

    await login(client)
    assert (await client.get("/api/admin/orders/dh-upper00001")).status_code == 200


# --- Haravan retry ------------------------------------------------------------


async def test_a_pushed_order_cannot_be_pushed_again(client, seeded, session):
    """Re-pushing a live order would duplicate it in the shop's system."""
    await make_order(session, code="DH-PUSHED0001", haravan_push_status="pushed")
    await session.commit()

    await login(client)
    response = await client.post("/api/admin/orders/DH-PUSHED0001/push")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "push_not_retryable"


async def test_a_skipped_order_cannot_be_pushed(client, seeded, session):
    """`skipped` was a decision (sandbox, or the feature is off), not a failure."""
    await make_order(session, code="DH-SKIP000001", haravan_push_status="skipped")
    await session.commit()

    await login(client)
    assert (await client.post("/api/admin/orders/DH-SKIP000001/push")).status_code == 422


# --- payment transactions -----------------------------------------------------


async def test_unmatched_callbacks_are_filterable(client, seeded, session):
    order = await make_order(session, code="DH-MATCHED001", status=ORDER_PAID)
    await make_transaction(session, tx_id=1001, status=TX_MATCHED, order=order)
    await make_transaction(session, tx_id=1002, status=TX_UNMATCHED)
    await session.commit()

    await login(client)
    assert (await client.get("/api/admin/payments/transactions")).json()["total"] == 2

    unmatched = (
        await client.get("/api/admin/payments/transactions?status_filter=unmatched")
    ).json()
    assert unmatched["total"] == 1
    assert unmatched["items"][0]["sepay_transaction_id"] == 1002
    assert unmatched["items"][0]["matched_order_code"] is None


async def test_a_matched_callback_names_its_order(client, seeded, session):
    order = await make_order(session, code="DH-MATCHED002", status=ORDER_PAID)
    await make_transaction(session, tx_id=2001, status=TX_MATCHED, order=order)
    await session.commit()

    await login(client)
    item = (await client.get("/api/admin/payments/transactions")).json()["items"][0]
    assert item["matched_order_code"] == "DH-MATCHED002"


async def test_raw_payload_never_appears_in_a_list(client, seeded, session):
    """It holds the PAYER's account number — a third party's data."""
    await make_transaction(session, tx_id=3001)
    await session.commit()

    await login(client)
    body = (await client.get("/api/admin/payments/transactions")).json()
    assert body["items"][0]["raw_payload"] is None


async def test_raw_payload_is_admin_only_on_the_detail(client, seeded, session):
    row = await make_transaction(session, tx_id=4001)
    await session.commit()

    await login(client, EDITOR_EMAIL)
    as_editor = (await client.get(f"/api/admin/payments/transactions/{row.id}")).json()
    assert as_editor["raw_payload"] is None

    await login(client)
    as_admin = (await client.get(f"/api/admin/payments/transactions/{row.id}")).json()
    assert as_admin["raw_payload"]["accountNumber"] == "9999888877"


async def test_reconciliation_requires_authentication(client, seeded):
    assert (await client.get("/api/admin/orders")).status_code == 401
    assert (await client.get("/api/admin/payments/transactions")).status_code == 401
