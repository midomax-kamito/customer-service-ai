"""message rating: the columns behind the thumbs-up / thumbs-down on a bot reply

M21 deferred these out of migration 0001 so the schema would not carry columns
nobody used yet. Phase 04 Track B builds the rating UI, so this is the point at
which they are actually needed — which is exactly the trigger M21 described.
Phase 06 consumes what is written here; `corrected_content` (rewriting a bad
answer) stays with Phase 06, because nothing reads or writes it before then.

`rated_by` is SET NULL on purpose: deleting a staff account must not erase the
judgement they made about a reply. The score outlives the reviewer.

downgrade() drops human judgements that exist nowhere else. It is written and it
works, but prefer fixing forward once anyone has actually rated a reply.

Revision ID: 0004
Revises: 0003
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Literal, not imported from src: a migration records the schema as it was on the
# day it ran and must not shift when a constant moves.
RATING_CHECK = "rating IN (-1, 1)"


def upgrade() -> None:
    op.add_column("message", sa.Column("rating", sa.SmallInteger(), nullable=True))
    op.add_column("message", sa.Column("rating_note", sa.Text(), nullable=True))
    op.add_column("message", sa.Column("rated_by", sa.BigInteger(), nullable=True))
    op.add_column(
        "message", sa.Column("rated_at", sa.DateTime(timezone=True), nullable=True)
    )

    # -1 or 1, never 0: an unrated message is NULL. A third "neutral" value would
    # be indistinguishable from "nobody looked at it yet", which is the one thing
    # the training loop in Phase 06 must be able to tell apart.
    op.create_check_constraint("ck_message_rating", "message", RATING_CHECK)
    op.create_foreign_key(
        "fk_message_rated_by", "message", "app_user", ["rated_by"], ["id"], ondelete="SET NULL"
    )

    # Phase 06 reads "every rated message, newest first". Partial index: the vast
    # majority of rows are never rated and would otherwise bloat it.
    op.create_index(
        "ix_message_rated",
        "message",
        ["rated_at"],
        postgresql_where=sa.text("rating IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_message_rated", table_name="message")
    op.drop_constraint("fk_message_rated_by", "message", type_="foreignkey")
    op.drop_constraint("ck_message_rating", "message", type_="check")
    op.drop_column("message", "rated_at")
    op.drop_column("message", "rated_by")
    op.drop_column("message", "rating_note")
    op.drop_column("message", "rating")
