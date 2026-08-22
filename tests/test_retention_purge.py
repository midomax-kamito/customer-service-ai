"""H7 purge task: only terminal-state, past-retention rows are ever touched."""

from datetime import timedelta

from src.channels.conversation_models import Conversation
from src.core.time_utils import utc_now
from src.orders.models import ORDER_CANCELLED, ORDER_PAID, ORDER_PENDING_PAYMENT, Order
from src.payments.models import SOURCE_WEBHOOK, TX_MATCHED, PaymentTransaction
from src.worker.tasks import purge_expired_data
from tests.factories import make_conversation

# The schema floor for every `privacy.*_retention_days` field (`ge=30`).
RETENTION_DAYS = 30


def _order(*, code: str, status: str, created_at, conversation_id=None) -> Order:
    return Order(
        workspace_id=1,
        order_code=code,
        idempotency_key=f"idem-{code}",
        status=status,
        total_amount=100_000,
        conversation_id=conversation_id,
        created_at=created_at,
    )


async def test_purge_is_a_no_op_when_privacy_is_disabled(session, seeded):
    """Schema default: `privacy.enabled=False`. Nothing here even needs a
    republish, since `seeded` already publishes the default config."""
    old = _order(code="DH-OLD1", status=ORDER_PAID, created_at=utc_now() - timedelta(days=400))
    session.add(old)
    await session.commit()

    result = await purge_expired_data.purge_expired_data()

    assert result == {"skipped": "disabled"}
    assert (await session.get(Order, old.id)) is not None


async def test_purge_deletes_terminal_orders_past_retention(session, seeded, fake_published_config):
    await fake_published_config(
        **{"privacy.enabled": True, "privacy.order_retention_days": RETENTION_DAYS}
    )
    old_created = utc_now() - timedelta(days=RETENTION_DAYS + 10)
    expired_paid = _order(code="DH-EXP1", status=ORDER_PAID, created_at=old_created)
    fresh_paid = _order(code="DH-NEW1", status=ORDER_PAID, created_at=utc_now() - timedelta(days=1))
    old_pending = _order(code="DH-PEND1", status=ORDER_PENDING_PAYMENT, created_at=old_created)
    session.add_all([expired_paid, fresh_paid, old_pending])
    await session.commit()
    expired_id, fresh_id, pending_id = expired_paid.id, fresh_paid.id, old_pending.id

    result = await purge_expired_data.purge_expired_data()
    session.expire_all()

    assert result["orders_purged"] == 1
    assert (await session.get(Order, expired_id)) is None
    assert (await session.get(Order, fresh_id)) is not None
    assert (
        await session.get(Order, pending_id)
    ) is not None, "an order still awaiting payment must survive regardless of age"


async def test_purge_orders_respects_batch_size(session, seeded, fake_published_config):
    await fake_published_config(
        **{
            "privacy.enabled": True,
            "privacy.order_retention_days": RETENTION_DAYS,
            "privacy.batch_size": 2,
        }
    )
    old_created = utc_now() - timedelta(days=RETENTION_DAYS + 5)
    for i in range(5):
        session.add(_order(code=f"DH-B{i}", status=ORDER_CANCELLED, created_at=old_created))
    await session.commit()

    result = await purge_expired_data.purge_expired_data()

    assert result["orders_purged"] == 2


async def test_purge_conversation_respects_open_order_guard(session, seeded, fake_published_config):
    await fake_published_config(
        **{"privacy.enabled": True, "privacy.conversation_retention_days": RETENTION_DAYS}
    )
    old_created = utc_now() - timedelta(days=RETENTION_DAYS + 10)

    lonely = await make_conversation(session, seeded["channel"])
    lonely.created_at = old_created
    guarded = await make_conversation(session, seeded["channel"])
    guarded.created_at = old_created
    fresh = await make_conversation(session, seeded["channel"])

    session.add(
        _order(
            code="DH-OPEN1",
            status=ORDER_PENDING_PAYMENT,
            created_at=old_created,
            conversation_id=guarded.id,
        )
    )
    await session.commit()
    lonely_id, guarded_id, fresh_id = lonely.id, guarded.id, fresh.id

    result = await purge_expired_data.purge_expired_data()
    session.expire_all()

    assert result["conversations_purged"] == 1
    assert (await session.get(Conversation, lonely_id)) is None
    assert (
        await session.get(Conversation, guarded_id)
    ) is not None, "a conversation behind a still-open order must survive regardless of age"
    assert (await session.get(Conversation, fresh_id)) is not None


async def test_purge_orders_skips_an_order_a_live_payment_still_references(
    session, seeded, fake_published_config
):
    """H-2: `payment_transaction` rows are never deleted, and
    `matched_order_id` is `ondelete="SET NULL"` — so purging an order a
    payment still points at would silently orphan that payment (amount
    survives, `matched_order_id` goes NULL, the order and its items vanish).
    An order past its retention window with a live payment row must survive
    the purge; the payment row is what is keeping it alive."""
    await fake_published_config(
        **{"privacy.enabled": True, "privacy.order_retention_days": RETENTION_DAYS}
    )
    old_created = utc_now() - timedelta(days=RETENTION_DAYS + 10)
    paid_with_payment = _order(code="DH-PAY1", status=ORDER_PAID, created_at=old_created)
    session.add(paid_with_payment)
    await session.flush()
    session.add(
        PaymentTransaction(
            workspace_id=1,
            sepay_transaction_id=2001,
            status=TX_MATCHED,
            source=SOURCE_WEBHOOK,
            matched_order_id=paid_with_payment.id,
        )
    )
    await session.commit()
    order_id = paid_with_payment.id

    result = await purge_expired_data.purge_expired_data()
    session.expire_all()

    assert result["orders_purged"] == 0
    assert (
        await session.get(Order, order_id)
    ) is not None, "an order a live payment_transaction still references must survive the purge"


async def test_purge_redacts_old_payment_payloads_only(session, seeded, fake_published_config):
    await fake_published_config(
        **{"privacy.enabled": True, "privacy.payment_payload_redaction_days": RETENTION_DAYS}
    )
    old_tx = PaymentTransaction(
        workspace_id=1,
        sepay_transaction_id=1001,
        status=TX_MATCHED,
        source=SOURCE_WEBHOOK,
        raw_payload={"payer_account": "0123456789"},
        created_at=utc_now() - timedelta(days=RETENTION_DAYS + 10),
    )
    fresh_tx = PaymentTransaction(
        workspace_id=1,
        sepay_transaction_id=1002,
        status=TX_MATCHED,
        source=SOURCE_WEBHOOK,
        raw_payload={"payer_account": "0987654321"},
        created_at=utc_now() - timedelta(days=1),
    )
    session.add_all([old_tx, fresh_tx])
    await session.commit()
    old_id, fresh_id = old_tx.id, fresh_tx.id

    result = await purge_expired_data.purge_expired_data()
    session.expire_all()

    assert result["payloads_redacted"] == 1
    redacted = await session.get(PaymentTransaction, old_id)
    kept = await session.get(PaymentTransaction, fresh_id)
    # The row itself always survives — H12 reconciliation needs the audit trail.
    assert redacted is not None
    assert redacted.raw_payload == purge_expired_data.REDACTED_PAYLOAD
    assert kept.raw_payload == {"payer_account": "0987654321"}
