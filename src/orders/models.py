"""Orders, order lines and stock reservations.

Three decisions here are load-bearing and were each paid for by a defect in the
legacy project:

* **`order_code` is random, not sequential.** `DH12` let anyone walk the order
  table by incrementing a number. Codes now come from `core.id_generator`.
* **`order_item` snapshots title and price.** Reading them back through a join
  meant a later price change silently rewrote history on old invoices.
* **`total_amount` is BIGINT đồng, never a float.** VND has no minor unit and a
  binary float cannot hold 3.290.000 exactly.

C2: `is_test` marks orders born in a preview/scenario conversation. They never
reach Haravan and never consume real stock, so a demo cannot sell a real shoe.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

# Foreign keys resolve by table NAME against `Base.metadata`; importing the
# owning modules is what puts those tables there.
from src.catalog import models as catalog_models  # noqa: F401
from src.channels import conversation_models  # noqa: F401
from src.core.base_model import Base, TimestampMixin, WorkspaceMixin
from src.core.time_utils import utc_now

ORDER_PENDING_PAYMENT = "pending_payment"
ORDER_PAID = "paid"
ORDER_CANCELLED = "cancelled"
ORDER_EXPIRED = "expired"
ORDER_STATUSES = (ORDER_PENDING_PAYMENT, ORDER_PAID, ORDER_CANCELLED, ORDER_EXPIRED)
# M24: only an order in this set blocks a repeat of the same cart. A paid,
# cancelled or expired order means the customer is buying again, not retrying.
ORDER_OPEN_STATUSES = (ORDER_PENDING_PAYMENT,)

PUSH_SKIPPED = "skipped"
PUSH_PENDING = "pending"
PUSH_PUSHED = "pushed"
PUSH_FAILED = "failed"

RESERVATION_HELD = "held"
RESERVATION_COMMITTED = "committed"
RESERVATION_RELEASED = "released"
RESERVATION_EXPIRED = "expired"


class Order(Base, TimestampMixin, WorkspaceMixin):
    __tablename__ = "order"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_payment','paid','cancelled','expired')", name="ck_order_status"
        ),
        CheckConstraint(
            "haravan_push_status IN ('skipped','pending','pushed','failed')",
            name="ck_order_push_status",
        ),
        CheckConstraint("total_amount >= 0", name="ck_order_total_nonneg"),
        Index("ix_order_ws_status", "workspace_id", "status"),
        Index("ix_order_phone", "customer_phone"),
        # `expire_orders` and the pending-payment alert both scan by age.
        Index("ix_order_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True, index=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation.id", ondelete="SET NULL")
    )
    customer_name: Mapped[str] = mapped_column(
        String(200), nullable=False, default="", server_default=""
    )
    customer_phone: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )
    address: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=ORDER_PENDING_PAYMENT,
        server_default=ORDER_PENDING_PAYMENT,
    )
    total_amount: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    # Hash of (conversation, normalised cart). Unique, so a double-tapped tool
    # call cannot produce two orders. See M24 for why it is scoped to open orders.
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_test: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    haravan_order_id: Mapped[int | None] = mapped_column(BigInteger)
    haravan_push_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PUSH_SKIPPED, server_default=PUSH_SKIPPED
    )
    haravan_push_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    haravan_last_error: Mapped[str | None] = mapped_column(Text)
    # M16: lookup throttle counted in Postgres, so it survives a Redis restart.
    lookup_failed_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    lookup_locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrderItem(Base):
    """One line, frozen at purchase time.

    `product_title`, `variant_title` and `unit_price` are copies on purpose: the
    catalogue is re-synced from Haravan every 15 minutes and would otherwise
    rewrite what the customer agreed to pay.
    """

    __tablename__ = "order_item"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_order_item_qty_positive"),
        CheckConstraint("unit_price >= 0", name="ck_order_item_price_nonneg"),
        Index("ix_order_item_order", "order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("order.id", ondelete="CASCADE"), nullable=False
    )
    variant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("product_variant.id", ondelete="RESTRICT"), nullable=False
    )
    product_title: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", server_default=""
    )
    variant_title: Mapped[str] = mapped_column(
        String(300), nullable=False, default="", server_default=""
    )
    sku: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[int] = mapped_column(BigInteger, nullable=False)


class StockReservation(Base, WorkspaceMixin):
    """A temporary claim on stock.

    C1: a reservation stays in the availability formula after it is `committed`
    and until Haravan has been told about the order. Dropping it at commit time
    is what let two customers buy the same last item minutes apart.
    """

    __tablename__ = "stock_reservation"
    __table_args__ = (
        CheckConstraint(
            "status IN ('held','committed','released','expired')", name="ck_reservation_status"
        ),
        CheckConstraint("quantity > 0", name="ck_reservation_qty_positive"),
        Index("ix_reservation_variant_status", "variant_id", "status", "expires_at"),
        Index("ix_reservation_conversation", "conversation_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    variant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("product_variant.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation.id", ondelete="CASCADE")
    )
    order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("order.id", ondelete="SET NULL")
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=RESERVATION_HELD, server_default=RESERVATION_HELD
    )
    # C2: a sandbox hold is invisible to real customers' availability maths.
    is_sandbox: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
