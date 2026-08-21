"""channel operational state + inbound_event -> message link

M21 kept the handoff-mechanism fields out of migration 0001 until the behaviour
had been verified against the live API. That verification happened on 2026-08-21
(plans/reports/verify-260821-1528-meta-graph-tags-conversation-routing.md) and
changed the answer: Instagram's Handover Protocol is gone for new apps and the
replacement needs a scope Meta's own docs would not confirm. So the MECHANISM
itself is config (`handoff.instagram_mechanism`), switchable without a deploy,
and what lands in the schema is only the operational state a column can answer
better than a config value can:

* `webhook_subscribed_at` / `token_expires_at` — a page token that expires
  silently is the most likely way this integration dies in production. The admin
  screen warns before it happens.
* `last_error` / `last_error_at` — the Send API rejecting us has to be visible
  somewhere an operator looks, not only in a log line.
* `inbound_event.message_id` — H10. Ingest writes the dedup row and the message
  in one transaction, so this column is NULL only when that transaction died
  half-way. The retry sweep looks for exactly those rows, because the provider's
  own retry of the same event would be swallowed by the unique constraint.

downgrade() drops operational metadata only; no customer data lives in these
columns.

Revision ID: 0005
Revises: 0004
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "channel", sa.Column("webhook_subscribed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "channel", sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("channel", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column(
        "channel", sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True)
    )

    op.add_column("inbound_event", sa.Column("message_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_inbound_event_message",
        "inbound_event",
        "message",
        ["message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_inbound_event_message_id", "inbound_event", ["message_id"])
    # The recovery sweep asks "which accepted events never produced a message?".
    # A partial index keeps that scan cheap no matter how large the table grows,
    # because the healthy rows — the overwhelming majority — are not in it.
    op.create_index(
        "ix_inbound_event_orphaned",
        "inbound_event",
        ["received_at"],
        postgresql_where=sa.text("message_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_inbound_event_orphaned", table_name="inbound_event")
    op.drop_index("ix_inbound_event_message_id", table_name="inbound_event")
    op.drop_constraint("fk_inbound_event_message", "inbound_event", type_="foreignkey")
    op.drop_column("inbound_event", "message_id")

    op.drop_column("channel", "last_error_at")
    op.drop_column("channel", "last_error")
    op.drop_column("channel", "token_expires_at")
    op.drop_column("channel", "webhook_subscribed_at")
