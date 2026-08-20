"""Catalogue tables mirrored from Haravan.

Two rules carried over from the legacy project, both written for real incidents:

* **Soft delete only.** A product or variant that disappears from Haravan is
  flagged `is_active=False`, never deleted. `order_item` (Phase 03) points at
  these rows, and an order's history has to stay readable years later.
* **Price is BIGINT VND.** Haravan serialises prices as JSON decimals
  (`850000.0000`) even though the currency has no minor unit. Storing a float
  invites 849999.9999 rounding down to 849999 in a customer-facing quote.

C1 (red team): `inventory_quantity` is Haravan's number and sync overwrites it
freely. What sync must never touch is `committed_quantity` — stock this system
has already promised to a local order that has not been pushed to Haravan yet.
Available stock is therefore `inventory_quantity - committed_quantity`, so a
sync landing mid-order cannot "heal" stock back to its pre-order level.
Phase 03 owns the writer for `committed_quantity`; Phase 02 only guarantees a
sync leaves it alone.
"""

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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

# `sync_log.triggered_by_user_id` points at `app_user`, and SQLAlchemy resolves
# that by NAME against `Base.metadata`. Importing the owning module here is what
# puts the table there — without it any caller that does not happen to import
# auth first fails at the first flush with "could not find table".
from src.auth import models as auth_models  # noqa: F401
from src.core.base_model import Base, TimestampMixin, WorkspaceMixin

SYNC_MODE_FULL = "full"
SYNC_MODE_INCREMENTAL = "incremental"

SYNC_STATUS_RUNNING = "running"
SYNC_STATUS_SUCCESS = "success"
SYNC_STATUS_FAILED = "failed"
SYNC_STATUS_SKIPPED = "skipped"
SYNC_STATUS_ABORTED = "aborted"

TRIGGER_CRON = "cron"
TRIGGER_MANUAL = "manual"
TRIGGER_WEBHOOK = "webhook"


class Product(Base, TimestampMixin, WorkspaceMixin):
    __tablename__ = "product"
    __table_args__ = (
        Index("ix_product_ws_active", "workspace_id", "is_active"),
        Index("ix_product_synced_at", "synced_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    haravan_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    # Already stripped of HTML on the way in — nothing downstream re-parses it.
    description_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    vendor: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    product_type: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    tags: Mapped[str] = mapped_column(Text, nullable=False, default="")
    handle: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    image_url: Mapped[str | None] = mapped_column(String(1000))
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # Stamped with the RUN start time, not the row write time: rows left with an
    # older stamp after a full sync are exactly the ones Haravan dropped.
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    variants: Mapped[list["ProductVariant"]] = relationship(
        back_populates="product", lazy="selectin"
    )


class ProductVariant(Base, TimestampMixin, WorkspaceMixin):
    __tablename__ = "product_variant"
    __table_args__ = (
        Index("ix_product_variant_product_active", "product_id", "is_active"),
        Index("ix_product_variant_sku", "sku"),
        CheckConstraint("price >= 0", name="ck_product_variant_price_nonneg"),
        CheckConstraint("committed_quantity >= 0", name="ck_product_variant_committed_nonneg"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("product.id", ondelete="CASCADE"), nullable=False
    )
    haravan_variant_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, unique=True, index=True
    )
    sku: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    # Haravan's own number. Verified 2026-08-20: it CAN be negative on the live
    # store, so every "sellable" filter compares > 0 rather than != 0.
    inventory_quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # C1: local promises not yet reflected in Haravan's number. Never written by sync.
    committed_quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    inventory_management: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    option1: Mapped[str | None] = mapped_column(String(200))
    option2: Mapped[str | None] = mapped_column(String(200))
    option3: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    product: Mapped[Product] = relationship(back_populates="variants")

    @property
    def available_quantity(self) -> int:
        """What a customer can actually still buy (C1). Never negative."""
        return max(0, self.inventory_quantity - self.committed_quantity)


class SyncLog(Base, WorkspaceMixin):
    """One row per sync attempt, including the ones that refused to start.

    A skipped run (lock held) and an aborted run (mass-deactivation guard) are
    recorded too — the legacy project's silently no-op sync went unnoticed for
    days because nothing was written when nothing happened.
    """

    __tablename__ = "sync_log"
    __table_args__ = (
        CheckConstraint("mode IN ('full','incremental')", name="ck_sync_log_mode"),
        CheckConstraint(
            "status IN ('running','success','failed','skipped','aborted')",
            name="ck_sync_log_status",
        ),
        CheckConstraint(
            "triggered_by IN ('cron','manual','webhook')", name="ck_sync_log_triggered_by"
        ),
        Index("ix_sync_log_ws_started", "workspace_id", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=SYNC_STATUS_RUNNING)
    triggered_by: Mapped[str] = mapped_column(String(20), nullable=False, default=TRIGGER_CRON)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    product_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    variant_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deactivated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    api_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    triggered_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
