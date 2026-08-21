"""orders + payments: order, order_item, stock_reservation, payment_transaction, handoff_event

Also widens `channel.type` to accept the two sandbox channel kinds (C2) and adds
`conversation.is_sandbox`.

DANGER — downgrade() drops real money records. It is written and it works, but
once a single genuine order or bank transfer exists, rolling back destroys data
that has no other copy. Fix forward with a new migration instead; the rollback
plan in the phase document says the same.

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Written as literals, not imported from src: a migration records what the schema
# became on the day it ran and must not shift when the constants move.
OLD_CHANNEL_TYPES = "type IN ('web','messenger','instagram','zalo','tiktok')"
NEW_CHANNEL_TYPES = "type IN ('web','messenger','instagram','zalo','tiktok','preview','scenario')"


def upgrade() -> None:
    # --- C2: sandbox surfaces ------------------------------------------------
    op.drop_constraint("ck_channel_type", "channel", type_="check")
    op.create_check_constraint("ck_channel_type", "channel", NEW_CHANNEL_TYPES)
    op.add_column(
        "conversation",
        sa.Column("is_sandbox", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )

    # --- order ---------------------------------------------------------------
    op.create_table(
        "order",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("order_code", sa.String(length=40), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("customer_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("customer_phone", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending_payment"),
        sa.Column("total_amount", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_test", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("haravan_order_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "haravan_push_status", sa.String(length=16), nullable=False, server_default="skipped"
        ),
        sa.Column("haravan_push_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("haravan_last_error", sa.Text(), nullable=True),
        sa.Column("lookup_failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lookup_locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_order_idempotency_key"),
        sa.CheckConstraint(
            "status IN ('pending_payment','paid','cancelled','expired')", name="ck_order_status"
        ),
        sa.CheckConstraint(
            "haravan_push_status IN ('skipped','pending','pushed','failed')",
            name="ck_order_push_status",
        ),
        sa.CheckConstraint("total_amount >= 0", name="ck_order_total_nonneg"),
    )
    op.create_index("ix_order_order_code", "order", ["order_code"], unique=True)
    op.create_index("ix_order_ws_status", "order", ["workspace_id", "status"])
    op.create_index("ix_order_phone", "order", ["customer_phone"])
    op.create_index("ix_order_status_created", "order", ["status", "created_at"])

    # --- order_item ----------------------------------------------------------
    op.create_table(
        "order_item",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("variant_id", sa.BigInteger(), nullable=False),
        sa.Column("product_title", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("variant_title", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("sku", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["order.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variant.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("quantity > 0", name="ck_order_item_qty_positive"),
        sa.CheckConstraint("unit_price >= 0", name="ck_order_item_price_nonneg"),
    )
    op.create_index("ix_order_item_order", "order_item", ["order_id"])

    # --- stock_reservation ---------------------------------------------------
    op.create_table(
        "stock_reservation",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("variant_id", sa.BigInteger(), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("order_id", sa.BigInteger(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="held"),
        sa.Column("is_sandbox", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["order_id"], ["order.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('held','committed','released','expired')", name="ck_reservation_status"
        ),
        sa.CheckConstraint("quantity > 0", name="ck_reservation_qty_positive"),
    )
    op.create_index(
        "ix_reservation_variant_status",
        "stock_reservation",
        ["variant_id", "status", "expires_at"],
    )
    op.create_index("ix_reservation_conversation", "stock_reservation", ["conversation_id"])

    # --- payment_transaction -------------------------------------------------
    op.create_table(
        "payment_transaction",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("sepay_transaction_id", sa.BigInteger(), nullable=False),
        sa.Column("gateway", sa.String(length=100), nullable=False, server_default=""),
        # TEXT on purpose: SePay sends a local-time string with no offset and
        # parsing it stamped the wrong timezone in the legacy project.
        sa.Column("transaction_date", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("account_number", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("sub_account", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("transfer_type", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("transfer_amount", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("reference_code", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("matched_order_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="webhook"),
        sa.Column("recorded_by", sa.String(length=200), nullable=True),
        sa.Column("raw_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["matched_order_id"], ["order.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        # The idempotency gate for SePay's 7 retries over 5 hours.
        sa.UniqueConstraint("sepay_transaction_id", name="uq_payment_transaction_sepay_id"),
        sa.CheckConstraint(
            "status IN ('matched','partial','unmatched','ignored')",
            name="ck_payment_transaction_status",
        ),
        sa.CheckConstraint(
            "source IN ('webhook','manual')", name="ck_payment_transaction_source"
        ),
    )
    op.create_index("ix_payment_transaction_order", "payment_transaction", ["matched_order_id"])
    op.create_index("ix_payment_transaction_created", "payment_transaction", ["created_at"])

    # --- handoff_event -------------------------------------------------------
    op.create_table(
        "handoff_event",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("triggered_by", sa.String(length=20), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notify_result", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "triggered_by IN ('keyword','max_replies','budget','tool','manual','error')",
            name="ck_handoff_event_trigger",
        ),
    )
    op.create_index("ix_handoff_event_conversation", "handoff_event", ["conversation_id"])
    op.create_index("ix_handoff_event_unresolved", "handoff_event", ["resolved_at"])


def downgrade() -> None:
    """Destroys every order and every recorded bank transfer. Read the module docstring."""
    op.drop_table("handoff_event")
    op.drop_table("payment_transaction")
    op.drop_table("stock_reservation")
    op.drop_table("order_item")
    op.drop_table("order")
    op.drop_column("conversation", "is_sandbox")
    op.drop_constraint("ck_channel_type", "channel", type_="check")
    op.create_check_constraint("ck_channel_type", "channel", OLD_CHANNEL_TYPES)
