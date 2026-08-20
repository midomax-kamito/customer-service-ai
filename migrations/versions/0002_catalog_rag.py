"""catalog + rag: product, product_variant, sync_log, product_embedding, kb_document, kb_chunk

The HNSW indexes are written by hand rather than by autogenerate: Alembic knows
nothing about pgvector operator classes, and the build parameters (m,
ef_construction) matter enough to be reviewed in the diff.

Both indexes are created here, while the tables are empty, which is the only
moment building them is free. Rebuilding one later on a populated table takes an
ACCESS EXCLUSIVE lock and must be done with CREATE INDEX CONCURRENTLY outside
Alembic — see docs/system-architecture.md.

Revision ID: 0002
Revises: 0001
Create Date: 2026-08-20
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Must equal src.config.defaults.DEFAULT_EMBEDDING_DIM. Written as a literal on
# purpose: a migration records what the schema became on the day it ran, so it
# must not shift underneath history when the default is bumped later.
EMBEDDING_DIM = 1536

HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64


def _create_hnsw(table: str) -> None:
    op.execute(
        f"CREATE INDEX ix_{table}_embedding_hnsw ON {table} "
        f"USING hnsw (embedding vector_cosine_ops) "
        f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION})"
    )


def upgrade() -> None:
    # 0001 already ran CREATE EXTENSION vector; repeated here so this migration
    # can also be applied to a database restored without it.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "product",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("haravan_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("description_text", sa.Text(), nullable=False),
        sa.Column("vendor", sa.String(length=200), nullable=False),
        sa.Column("product_type", sa.String(length=200), nullable=False),
        sa.Column("tags", sa.Text(), nullable=False),
        sa.Column("handle", sa.String(length=300), nullable=False),
        sa.Column("image_url", sa.String(length=1000), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_product_haravan_id"), "product", ["haravan_id"], unique=True)
    op.create_index("ix_product_ws_active", "product", ["workspace_id", "is_active"])
    op.create_index("ix_product_synced_at", "product", ["synced_at"])

    op.create_table(
        "product_variant",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("haravan_variant_id", sa.BigInteger(), nullable=False),
        sa.Column("sku", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("price", sa.BigInteger(), nullable=False),
        sa.Column("inventory_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("committed_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("inventory_management", sa.String(length=60), nullable=False),
        sa.Column("option1", sa.String(length=200), nullable=True),
        sa.Column("option2", sa.String(length=200), nullable=True),
        sa.Column("option3", sa.String(length=200), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint("price >= 0", name="ck_product_variant_price_nonneg"),
        sa.CheckConstraint("committed_quantity >= 0", name="ck_product_variant_committed_nonneg"),
        sa.ForeignKeyConstraint(["product_id"], ["product.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_product_variant_haravan_variant_id"),
        "product_variant",
        ["haravan_variant_id"],
        unique=True,
    )
    op.create_index(
        "ix_product_variant_product_active", "product_variant", ["product_id", "is_active"]
    )
    op.create_index("ix_product_variant_sku", "product_variant", ["sku"])

    op.create_table(
        "sync_log",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("triggered_by", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("product_count", sa.Integer(), nullable=False),
        sa.Column("variant_count", sa.Integer(), nullable=False),
        sa.Column("deactivated_count", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("api_call_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("triggered_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint("mode IN ('full','incremental')", name="ck_sync_log_mode"),
        sa.CheckConstraint(
            "status IN ('running','success','failed','skipped','aborted')",
            name="ck_sync_log_status",
        ),
        sa.CheckConstraint(
            "triggered_by IN ('cron','manual','webhook')", name="ck_sync_log_triggered_by"
        ),
        sa.ForeignKeyConstraint(["triggered_by_user_id"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sync_log_ws_started", "sync_log", ["workspace_id", "started_at"])

    op.create_table(
        "product_embedding",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["product.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("product_id", name="uq_product_embedding_product"),
    )
    op.create_index(
        op.f("ix_product_embedding_text_hash"), "product_embedding", ["text_hash"]
    )
    _create_hnsw("product_embedding")

    op.create_table(
        "kb_document",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("file_name", sa.String(length=300), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("workspace_id", sa.BigInteger(), server_default="1", nullable=False),
        sa.CheckConstraint("source_type IN ('text','file')", name="ck_kb_document_source_type"),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_kb_document_ws_active", "kb_document", ["workspace_id", "is_active"])

    op.create_table(
        "kb_chunk",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kb_document_id", sa.BigInteger(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_estimate", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["kb_document_id"], ["kb_document.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kb_document_id", "chunk_index", name="uq_kb_chunk_doc_index"),
    )
    op.create_index(op.f("ix_kb_chunk_text_hash"), "kb_chunk", ["text_hash"])
    _create_hnsw("kb_chunk")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_kb_chunk_embedding_hnsw")
    op.drop_index(op.f("ix_kb_chunk_text_hash"), table_name="kb_chunk")
    op.drop_table("kb_chunk")

    op.drop_index("ix_kb_document_ws_active", table_name="kb_document")
    op.drop_table("kb_document")

    op.execute("DROP INDEX IF EXISTS ix_product_embedding_embedding_hnsw")
    op.drop_index(op.f("ix_product_embedding_text_hash"), table_name="product_embedding")
    op.drop_table("product_embedding")

    op.drop_index("ix_sync_log_ws_started", table_name="sync_log")
    op.drop_table("sync_log")

    op.drop_index("ix_product_variant_sku", table_name="product_variant")
    op.drop_index("ix_product_variant_product_active", table_name="product_variant")
    op.drop_index(
        op.f("ix_product_variant_haravan_variant_id"), table_name="product_variant"
    )
    op.drop_table("product_variant")

    op.drop_index("ix_product_synced_at", table_name="product")
    op.drop_index("ix_product_ws_active", table_name="product")
    op.drop_index(op.f("ix_product_haravan_id"), table_name="product")
    op.drop_table("product")
    # The vector extension is left in place: 0001 created it and other schemas
    # may depend on it.
