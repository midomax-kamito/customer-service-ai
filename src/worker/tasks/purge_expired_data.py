"""H7 — PII retention + erasure (PDPD NĐ13/2023).

Scheduled purge for `conversation` and `order`, each on its own config'd
window (`config.privacy`), plus payload redaction for `payment_transaction`.
Modelled on `purge_preview_conversations.py`: select ids first, delete a
bounded batch, never a bare `DELETE FROM table`.

Deliberately does NOT delete `payment_transaction` rows — that table is the
bank-reconciliation audit log the H12 runbook step compares against provider
invoices, and losing it would break that process. What H7 actually requires of
it is REDACTING `raw_payload` (it can carry the payer's own account number),
which this task does in place, past its own `payment_payload_redaction_days`
window (H-2/M-8: this field controls redaction, not deletion — renamed from
`payment_transaction_retention_days` because the old name implied otherwise).

H-2: because the `payment_transaction` row survives, `_purge_orders` REFUSES
to delete any `order` a live `payment_transaction.matched_order_id` still
points at — see that function for why and what this actually costs.

Terminal-state safety: an `order` still in `pending_payment` is never purged
(see `ORDER_OPEN_STATUSES`) — deleting it would be data loss for a sale that
has not finished, not a privacy cleanup. A `conversation` still linked to an
open order is skipped for the same reason, even past its own retention window.

GAP for the phase-07 owner: the WRITE path that populates
`payment_transaction.raw_payload` (`src/payments/sepay_webhook.py:98` area,
and `src/payments/manual_record.py` for the manual-entry path) is outside this
task's file ownership and still stores the payload unredacted at insert time.
This task only cleans up existing rows after the fact; minimising what gets
written in the first place is the real fix and belongs in those files.
"""

import logging
from datetime import timedelta

from sqlalchemy import delete, select, update

from src.channels.conversation_models import Conversation
from src.config.resolver import get_active_config
from src.config.sections import PrivacyConfig
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.orders.models import ORDER_OPEN_STATUSES, ORDER_STATUSES, Order
from src.payments.models import PaymentTransaction
from src.worker.broker import broker

logger = logging.getLogger(__name__)

TERMINAL_ORDER_STATUSES = tuple(s for s in ORDER_STATUSES if s not in ORDER_OPEN_STATUSES)

# Replaces `raw_payload` once redacted. Not NULL: several admin screens branch
# on "payload present" to decide whether to show a raw-data expander, and a
# non-null marker keeps that branch honest about "there was data, it is gone"
# versus "nothing was ever recorded".
REDACTED_PAYLOAD = {"redacted": True}


@broker.task(task_name="purge_expired_data", schedule=[{"cron": "40 3 * * *"}])
async def purge_expired_data() -> dict:
    async with SessionFactory() as session:
        config = await get_active_config(session)
    privacy = config.privacy

    if not privacy.enabled:
        return {"skipped": "disabled"}

    result = {
        "orders_purged": await _purge_orders(privacy),
        "conversations_purged": await _purge_conversations(privacy),
        "payloads_redacted": await _redact_payment_payloads(privacy),
    }
    logger.info("expired_data_purged", extra=result)
    return result


async def _purge_orders(privacy: PrivacyConfig) -> int:
    cutoff = utc_now() - timedelta(days=privacy.order_retention_days)
    # H-2: `payment_transaction` rows are never deleted (see module docstring),
    # and `matched_order_id` is `ondelete="SET NULL"` — so deleting an order a
    # payment still references does not fail, it silently orphans the payment:
    # the amount survives with `matched_order_id = NULL` while the order and
    # its line items vanish, breaking the audit link H12 reconciliation needs.
    # Refuse to purge any order a live payment row still points at, regardless
    # of age. CONSEQUENCE, stated plainly: a paid order with a recorded
    # payment is therefore retained for as long as its `payment_transaction`
    # row exists (indefinitely — that table is never purged). This task alone
    # cannot honour a PDPD erasure request for such an order; that case goes
    # through the manual data-subject procedure in the H12 runbook instead.
    orders_with_live_payment = select(PaymentTransaction.matched_order_id).where(
        PaymentTransaction.matched_order_id.is_not(None)
    )
    async with SessionFactory() as session:
        try:
            ids = list(
                (
                    await session.execute(
                        select(Order.id)
                        .where(
                            Order.status.in_(TERMINAL_ORDER_STATUSES),
                            Order.created_at < cutoff,
                            Order.id.not_in(orders_with_live_payment),
                        )
                        .limit(privacy.batch_size)
                    )
                )
                .scalars()
                .all()
            )
            if ids:
                await session.execute(
                    delete(Order).where(
                        Order.id.in_(ids), Order.id.not_in(orders_with_live_payment)
                    )
                )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("purge_orders_failed")
            raise
    return len(ids)


async def _purge_conversations(privacy: PrivacyConfig) -> int:
    cutoff = utc_now() - timedelta(days=privacy.conversation_retention_days)
    # M-4: this subquery is inlined into BOTH the SELECT (to pick a batch of
    # candidates) and the DELETE's own WHERE (to re-check the guard at delete
    # time) — one condition, evaluated fresh by each statement, not a Python
    # round trip of ids captured once and trusted later. That closes the race
    # this used to only claim to close: an order created on an old conversation
    # between the SELECT and the DELETE is caught by the DELETE's own copy of
    # the check, not lost to a stale id list.
    open_order_conversation_ids = select(Order.conversation_id).where(
        Order.status.in_(ORDER_OPEN_STATUSES), Order.conversation_id.is_not(None)
    )
    async with SessionFactory() as session:
        try:
            ids = list(
                (
                    await session.execute(
                        select(Conversation.id)
                        .where(
                            Conversation.is_sandbox.is_(False),
                            Conversation.created_at < cutoff,
                            Conversation.id.not_in(open_order_conversation_ids),
                        )
                        .limit(privacy.batch_size)
                    )
                )
                .scalars()
                .all()
            )
            if ids:
                # `message`/`stock_reservation` cascade on `conversation_id`;
                # `order.conversation_id` is SET NULL, so a still-referenced
                # (but terminal) order survives with its history intact.
                await session.execute(
                    delete(Conversation).where(
                        Conversation.id.in_(ids),
                        Conversation.id.not_in(open_order_conversation_ids),
                    )
                )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("purge_conversations_failed")
            raise
    return len(ids)


async def _redact_payment_payloads(privacy: PrivacyConfig) -> int:
    cutoff = utc_now() - timedelta(days=privacy.payment_payload_redaction_days)
    async with SessionFactory() as session:
        try:
            ids = list(
                (
                    await session.execute(
                        select(PaymentTransaction.id)
                        .where(
                            PaymentTransaction.raw_payload.is_not(None),
                            PaymentTransaction.created_at < cutoff,
                        )
                        .limit(privacy.batch_size)
                    )
                )
                .scalars()
                .all()
            )
            if ids:
                await session.execute(
                    update(PaymentTransaction)
                    .where(PaymentTransaction.id.in_(ids))
                    .values(raw_payload=REDACTED_PAYLOAD)
                )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("redact_payment_payloads_failed")
            raise
    return len(ids)
