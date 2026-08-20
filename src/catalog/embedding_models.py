"""Vector tables: product embeddings and the knowledge base.

`model` and `dim` are stored on every row on purpose. The legacy project hard
coded `vector(1536)` in the schema and kept the model id only in an env var, so
after a model swap nobody could tell which rows were stale. Here a row states
what produced it, and a re-embed can target exactly the rows that disagree with
the published config.

`text_hash` is the cost control: it is a SHA-256 over the exact string sent to
the provider (plus model and dim), so a sync that changes nothing meaningful
costs zero tokens. See `embedding_text.py`.

The vector column width is fixed by migration 0002 at `DEFAULT_EMBEDDING_DIM`,
because pgvector needs a literal N to build an HNSW index. Startup refuses to
boot when `config.embedding.dim` disagrees with the live column (see
`src/app/lifespan.py`); changing the width is a migration, never an edit.
"""

from datetime import datetime

from pgvector.sqlalchemy import Vector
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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

# Same reason as in `models.py`: `kb_document.created_by` -> `app_user.id`.
from src.auth import models as auth_models  # noqa: F401
from src.config.defaults import DEFAULT_EMBEDDING_DIM
from src.core.base_model import Base, TimestampMixin, WorkspaceMixin

EMBEDDING_DIM = DEFAULT_EMBEDDING_DIM

KB_SOURCE_TEXT = "text"
KB_SOURCE_FILE = "file"


class ProductEmbedding(Base):
    """One vector per product. Separate table so a re-embed never rewrites the
    catalogue rows the admin list and order history read."""

    __tablename__ = "product_embedding"
    __table_args__ = (UniqueConstraint("product_id", name="uq_product_embedding_product"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("product.id", ondelete="CASCADE"), nullable=False
    )
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    # Kept so an admin can see exactly what was embedded when a search misses.
    source_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    embedded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class KbDocument(Base, TimestampMixin, WorkspaceMixin):
    """FAQ / policy / size-chart material the agent may quote (Phase 04 uploads it)."""

    __tablename__ = "kb_document"
    __table_args__ = (
        CheckConstraint("source_type IN ('text','file')", name="ck_kb_document_source_type"),
        Index("ix_kb_document_ws_active", "workspace_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False, default=KB_SOURCE_TEXT)
    file_name: Mapped[str | None] = mapped_column(String(300))
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )


class KbChunk(Base):
    """A slice of a document plus its vector.

    Chunks are rebuilt wholesale when a document changes — cheaper to reason
    about than diffing slice boundaries, and `text_hash` still stops unchanged
    slices from being re-embedded.
    """

    __tablename__ = "kb_chunk"
    __table_args__ = (
        UniqueConstraint("kb_document_id", "chunk_index", name="uq_kb_chunk_doc_index"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kb_document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kb_document.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Rough char/4 estimate — used for budgeting prompts, never for billing.
    token_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    embedded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
