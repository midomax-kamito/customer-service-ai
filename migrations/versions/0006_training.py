"""training loop: few_shot_example, scenario, scenario_run, message.corrected_content

What is deliberately NOT here (C2): `order.is_test` and the sandbox flag on
`conversation`. Both landed in migration 0003 with Phase 03, and the scenario
runner only CONSUMES them — a scenario conversation is `channel_type='scenario'`,
which already makes it `is_sandbox`, which already stops reservations, Haravan
pushes and real-channel sends. Adding a second isolation mechanism here would
mean two places to keep in agreement.

`corrected_content` is the other half of the rating columns from 0004. M21 held
it back until something read it; Phase 06 is that something, because a corrected
answer is what becomes a `few_shot_example`.

The HNSW index on `few_shot_example.embedding` is written by hand for the same
reason as in 0002: Alembic does not know pgvector operator classes, and the build
parameters belong in the diff.

downgrade() drops the training corpus and the run history. Neither can be
reconstructed from anything else, so prefer fixing forward.

Revision ID: 0006
Revises: 0005
Create Date: 2026-08-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Literal for the same reason as in 0002: a migration records the schema as it
# was on the day it ran and must not shift when a default is bumped.
EMBEDDING_DIM = 1536
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64

RUN_STATUS_CHECK = "status IN ('running','passed','failed','error','aborted_budget')"


def upgrade() -> None:
    op.add_column("message", sa.Column("corrected_content", sa.Text(), nullable=True))

    op.create_table(
        "few_shot_example",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        # SET NULL: the example outlives the conversation it was learned from.
        sa.Column("source_message_id", sa.BigInteger(), nullable=True),
        sa.Column("user_text", sa.Text(), nullable=False),
        sa.Column("reply_text", sa.Text(), nullable=False),
        sa.Column("tags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        # Off until a human turns it on: a corrected answer is one reviewer
        # opinion until someone decides the bot should repeat it.
        sa.Column("is_active", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["source_message_id"], ["message.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_few_shot_example_ws_active", "few_shot_example", ["workspace_id", "is_active"]
    )
    op.create_index(op.f("ix_few_shot_example_text_hash"), "few_shot_example", ["text_hash"])
    op.execute(
        "CREATE INDEX ix_few_shot_example_embedding_hnsw ON few_shot_example "
        "USING hnsw (embedding vector_cosine_ops) "
        f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION})"
    )

    op.create_table(
        "scenario",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("persona_prompt", sa.Text(), nullable=False),
        sa.Column("goal", sa.Text(), server_default="", nullable=False),
        sa.Column("max_turns", sa.Integer(), nullable=False),
        sa.Column("assertions_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_scenario_ws_name"),
    )

    op.create_table(
        "scenario_run",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("scenario_id", sa.BigInteger(), nullable=False),
        sa.Column("config_version_id", sa.BigInteger(), nullable=True),
        # Groups the runs started by one click, so the Runs screen can show
        # "20 scenarios against draft v7" as one row instead of twenty.
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("turns", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tokens_in", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tokens_out", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "cost_vnd", sa.Numeric(precision=14, scale=2), server_default="0", nullable=False
        ),
        sa.Column("pass_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("fail_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("transcript_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "assertion_results_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(RUN_STATUS_CHECK, name="ck_scenario_run_status"),
        sa.ForeignKeyConstraint(["scenario_id"], ["scenario.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["config_version_id"], ["agent_config_version.id"], ondelete="SET NULL"
        ),
        # SET NULL: the sandbox-purge cron deletes scenario conversations, and
        # losing the transcript link must not delete the run record itself.
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    # "Latest run of scenario X against config version Y" is the query behind the
    # publish comparison, and it runs once per scenario on that screen.
    op.create_index(
        "ix_scenario_run_scenario_config",
        "scenario_run",
        ["scenario_id", "config_version_id", "started_at"],
    )
    op.create_index("ix_scenario_run_ws_started", "scenario_run", ["workspace_id", "started_at"])
    # The worker selects one batch, and the recovery sweep selects by status.
    # Both run on every sweep tick, against a table that grows by one row per
    # scenario per publish.
    op.create_index("ix_scenario_run_batch", "scenario_run", ["batch_id"])
    op.create_index("ix_scenario_run_status", "scenario_run", ["status", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_scenario_run_status", table_name="scenario_run")
    op.drop_index("ix_scenario_run_batch", table_name="scenario_run")
    op.drop_index("ix_scenario_run_ws_started", table_name="scenario_run")
    op.drop_index("ix_scenario_run_scenario_config", table_name="scenario_run")
    op.drop_table("scenario_run")
    op.drop_table("scenario")

    op.execute("DROP INDEX IF EXISTS ix_few_shot_example_embedding_hnsw")
    op.drop_index(op.f("ix_few_shot_example_text_hash"), table_name="few_shot_example")
    op.drop_index("ix_few_shot_example_ws_active", table_name="few_shot_example")
    op.drop_table("few_shot_example")

    op.drop_column("message", "corrected_content")
