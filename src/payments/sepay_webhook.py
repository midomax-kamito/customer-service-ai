"""Reconcile an incoming bank transfer against an order.

Pure logic, no HTTP: the router calls it and so does
`scripts/simulate-sepay-webhook.py`, which is how this gets tested without a
SePay account.

Rules ported from the legacy handler, each one paid for:

* **No network calls, no LLM.** SePay times out at 30 seconds and retries 7 times
  over 5 hours; anything slow here turns one payment into seven.
* **`sepay_transaction_id` UNIQUE is the idempotency gate.** A duplicate insert
  failing is what stops an order being paid twice.
* **Every recognised callback leaves a row**, matched or not. A transfer nobody
  recorded is the one thing that cannot be reconciled later.
* **The order update is a GUARDED UPDATE.** `WHERE status='pending_payment'`
  returning zero rows means somebody already paid or cancelled it — that is
  information, not a retry.

C5 adds: the money must have landed in OUR account. A transfer into an account
the config does not name is recorded and alerted, never allowed to flip an order.

H9 adds: a transfer arriving for an already-expired order is recorded as
unmatched and alerted, because the goods may already have been sold to someone
else.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now
from src.orders.models import (
    ORDER_EXPIRED,
    ORDER_PAID,
    ORDER_PENDING_PAYMENT,
    Order,
)
from src.orders.order_code import parse_order_code
from src.payments.models import (
    SOURCE_WEBHOOK,
    TX_IGNORED,
    TX_MATCHED,
    TX_PARTIAL,
    TX_UNMATCHED,
    PaymentTransaction,
)
from src.payments.schemas import SepayWebhookPayload

logger = logging.getLogger(__name__)

# Money arriving. Anything else (an outgoing transfer on the same account) is
# recorded and ignored rather than rejected — a 400 makes SePay retry it 7 times.
TRANSFER_TYPE_IN = "in"


@dataclass(frozen=True, slots=True)
class WebhookOutcome:
    status: str
    order_code: str | None = None
    order_paid: bool = False
    duplicate: bool = False
    alert: str = ""

    @property
    def response_body(self) -> dict:
        # SePay treats a delivery as successful only on 200/201 WITH this body.
        return {"success": True, "status": self.status}


def _normalise_account(value: str | None) -> str:
    return (value or "").strip().lstrip("0")


def accounts_match(payload_account: str | None, configured: str | None) -> bool:
    """C5. Compared with leading zeros stripped: banks are inconsistent about
    them, and a false mismatch would alert on every genuine payment."""
    if not configured:
        # Nothing configured to compare against — treat as a mismatch so the
        # transfer is recorded and alerted rather than silently trusted.
        return False
    return _normalise_account(payload_account) == _normalise_account(configured)


async def process_payload(
    session: AsyncSession, config: AgentConfig, payload: SepayWebhookPayload
) -> WebhookOutcome:
    """Record one callback and, when everything lines up, mark the order paid."""
    raw = payload.model_dump()

    if payload.transferType.strip().lower() != TRANSFER_TYPE_IN:
        return await _insert(session, config, payload, raw, TX_IGNORED, None)

    if not accounts_match(payload.accountNumber, config.payment.account_number):
        logger.error(
            "sepay_account_mismatch",
            extra={"sepay_transaction_id": payload.id, "status": TX_UNMATCHED},
        )
        outcome = await _insert(session, config, payload, raw, TX_UNMATCHED, None)
        return WebhookOutcome(
            status=outcome.status,
            duplicate=outcome.duplicate,
            alert="Tiền vào tài khoản không khớp cấu hình",
        )

    # Our own parse of `content`, not SePay's `code` field: ours works whether or
    # not the shop configured a prefix inside SePay's dashboard.
    order_code = parse_order_code(payload.content, config) or parse_order_code(
        payload.code, config
    )
    if not order_code:
        return await _insert(session, config, payload, raw, TX_UNMATCHED, None)

    order = await session.scalar(select(Order).where(Order.order_code == order_code))
    if order is None:
        return await _insert(session, config, payload, raw, TX_UNMATCHED, None)

    if payload.transferAmount < order.total_amount:
        # Under-payment leaves the order alone; a human decides whether to accept
        # it. The row records exactly how much arrived.
        return await _insert(session, config, payload, raw, TX_PARTIAL, order.id)

    if order.status == ORDER_EXPIRED:
        # H9: the customer paid for something that timed out and may already be
        # sold. Recorded, alerted, NOT flipped to paid.
        logger.error(
            "sepay_payment_for_expired_order",
            extra={"order_code": order.order_code, "amount": payload.transferAmount},
        )
        outcome = await _insert(session, config, payload, raw, TX_UNMATCHED, order.id)
        return WebhookOutcome(
            status=outcome.status,
            order_code=order.order_code,
            duplicate=outcome.duplicate,
            alert="Khách chuyển tiền cho đơn đã hết hạn",
        )

    # Guarded update. Zero rows affected means the order was already paid or
    # cancelled between the read above and now.
    result = await session.execute(
        update(Order)
        .where(Order.id == order.id, Order.status == ORDER_PENDING_PAYMENT)
        .values(status=ORDER_PAID, paid_at=utc_now())
    )
    if result.rowcount == 0:
        return await _insert(session, config, payload, raw, TX_UNMATCHED, order.id)

    outcome = await _insert(session, config, payload, raw, TX_MATCHED, order.id)
    if outcome.duplicate:
        # The insert lost the idempotency race, so this callback did not do the
        # flip — the earlier delivery did. Nothing more to do.
        return outcome

    logger.info(
        "order_paid",
        extra={"order_code": order.order_code, "amount": payload.transferAmount},
    )
    return WebhookOutcome(status=TX_MATCHED, order_code=order.order_code, order_paid=True)


async def _insert(
    session: AsyncSession,
    config: AgentConfig,
    payload: SepayWebhookPayload,
    raw: dict,
    status: str,
    order_id: int | None,
) -> WebhookOutcome:
    """Append the audit row, or report that this callback was already handled."""
    row = PaymentTransaction(
        sepay_transaction_id=payload.id,
        gateway=payload.gateway,
        transaction_date=payload.transactionDate,
        account_number=payload.accountNumber,
        sub_account=payload.subAccount,
        transfer_type=payload.transferType,
        transfer_amount=payload.transferAmount,
        content=payload.content,
        reference_code=payload.referenceCode,
        matched_order_id=order_id,
        status=status,
        source=SOURCE_WEBHOOK,
        raw_payload=raw,
    )
    try:
        # SAVEPOINT: a duplicate must not poison the surrounding transaction, the
        # one that may just have flipped an order to paid.
        #
        # `session.add` belongs INSIDE the savepoint. Added outside, the pending
        # object survives the savepoint rollback and is re-flushed with the outer
        # transaction, which then fails for real.
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        logger.info("sepay_duplicate_callback", extra={"sepay_transaction_id": payload.id})
        if row in session:
            session.expunge(row)
        return WebhookOutcome(status=status, duplicate=True)
    return WebhookOutcome(status=status, order_paid=status == TX_MATCHED)
