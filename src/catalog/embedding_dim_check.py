"""Startup guard: the configured embedding width must match the live columns.

pgvector stores a vector's width in the column type itself, so an app that
believes in 768 while the column is `vector(1536)` does not degrade gracefully —
every write raises, and every read that somehow succeeds compares nonsense.
Worse, the failure surfaces at the first customer question, not at deploy.

So the app refuses to start instead. The message names both numbers and the
remedy, because the operator reading it at 2am is the one who has to decide
between rolling back the config and running a migration.
"""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

# Postgres keeps a vector's declared width in `atttypmod`. pg_catalog has no
# friendlier accessor for extension types, so the raw column is what we read.
_DIM_SQL = text(
    """
    SELECT a.atttypmod AS dim
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema()
      AND c.relname = :table
      AND a.attname = :column
      AND a.attnum > 0
      AND NOT a.attisdropped
    """
)

VECTOR_COLUMNS = (("product_embedding", "embedding"), ("kb_chunk", "embedding"))


class EmbeddingDimMismatch(RuntimeError):
    pass


async def column_vector_dim(conn: AsyncConnection, table: str, column: str) -> int | None:
    """Declared width of a pgvector column, or None when the table is absent."""
    result = await conn.execute(_DIM_SQL, {"table": table, "column": column})
    row = result.first()
    if row is None or row.dim is None or row.dim < 0:
        return None
    return int(row.dim)


async def assert_embedding_dim(conn: AsyncConnection, configured_dim: int) -> None:
    """Raise unless every vector column is exactly `configured_dim` wide.

    A missing table is tolerated: migrations may not have run yet on a fresh
    checkout, and `alembic upgrade head` is the fix for that, not a config edit.
    """
    for table, column in VECTOR_COLUMNS:
        actual = await column_vector_dim(conn, table, column)
        if actual is None:
            logger.warning(
                "embedding_dim_check_skipped",
                extra={"table": table, "reason": "column not found — run alembic upgrade head"},
            )
            continue
        if actual != configured_dim:
            raise EmbeddingDimMismatch(
                f"config.embedding.dim = {configured_dim} nhưng cột {table}.{column} là "
                f"vector({actual}). Ghi vector sai chiều sẽ hỏng toàn bộ tìm kiếm, nên app "
                f"từ chối khởi động. Cách xử lý: đưa config.embedding.dim về {actual}, "
                f"hoặc chạy migration đổi chiều cột rồi re-embed lại toàn bộ."
            )
    logger.info("embedding_dim_check_ok", extra={"dim": configured_dim})
