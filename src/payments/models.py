"""Bank transfer audit log.

Append-only. Every recognised SePay callback leaves a row here even when it
matches no order — an unexplained transfer that the system never recorded is the
one failure mode nobody can reconcile afterwards.

`sepay_transaction_id` is UNIQUE and that uniqueness IS the idempotency gate:
SePay retries a failed delivery up to 7 times over 5 hours, and a duplicate
insert failing is what stops an order being paid twice.

`transaction_date` stays TEXT deliberately. SePay sends a local-time string with
no offset; parsing it into a timestamp stamped it with the wrong zone in the
legacy project. `created_at` is the instant the code may reason about.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.base_model import Base, WorkspaceMixin
from src.core.time_utils import utc_now

# Foreign key target lives in the orders module.
from src.orders import models as order_models  # noqa: F401

TX_MATCHED = "matched"
TX_PARTIAL = "partial"
TX_UNMATCHED = "unmatched"
TX_IGNORED = "ignored"
TX_STATUSES = (TX_MATCHED, TX_PARTIAL, TX_UNMATCHED, TX_IGNORED)

SOURCE_WEBHOOK = "webhook"
SOURCE_MANUAL = "manual"


class PaymentTransaction(Base, WorkspaceMixin):
    __tablename__ = "payment_transaction"
    __table_args__ = (
        CheckConstraint(
            "status IN ('matched','partial','unmatched','ignored')",
            name="ck_payment_transaction_status",
        ),
        CheckConstraint("source IN ('webhook','manual')", name="ck_payment_transaction_source"),
        Index("ix_payment_transaction_order", "matched_order_id"),
        Index("ix_payment_transaction_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sepay_transaction_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    gateway: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    transaction_date: Mapped[str] = mapped_column(
        String(50), nullable=False, default="", server_default=""
    )
    account_number: Mapped[str] = mapped_column(
        String(50), nullable=False, default="", server_default=""
    )
    sub_account: Mapped[str] = mapped_column(
        String(50), nullable=False, default="", server_default=""
    )
    transfer_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default=""
    )
    transfer_amount: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    reference_code: Mapped[str] = mapped_column(
        String(100), nullable=False, default="", server_default=""
    )
    matched_order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("order.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # H9: the recovery path when SePay burns all 7 retries and gives up. An admin
    # records the transfer by hand and the row is distinguishable from a callback.
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SOURCE_WEBHOOK, server_default=SOURCE_WEBHOOK
    )
    recorded_by: Mapped[str | None] = mapped_column(String(200))
    # Contains the payer's account number: admin-only, never exposed publicly.
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
