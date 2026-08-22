"""Alembic environment (async).

Every schema change in this project goes through a migration file — there is no
"push the schema" shortcut, because the migration history is what git reviews and
what production replays.

Importing the model modules below is what fills `target_metadata`; a table whose
module is missing here will be silently dropped by autogenerate.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import async_engine_from_config

from src.app.settings import get_settings

# --- model imports: presence here == presence in autogenerate -----------------
from src.auth import models as auth_models  # noqa: F401
from src.catalog import embedding_models as catalog_embedding_models  # noqa: F401
from src.catalog import models as catalog_models  # noqa: F401
from src.channels import conversation_models  # noqa: F401
from src.channels import handoff_models  # noqa: F401
from src.channels import models as channel_models  # noqa: F401
from src.config import models as config_models  # noqa: F401
from src.core.base_model import Base
from src.orders import models as order_models  # noqa: F401
from src.payments import models as payment_models  # noqa: F401
from src.training import models as training_models  # noqa: F401
from src.usage import models as usage_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata

# pgvector's `vector` type is created by an extension, so the reflection layer
# does not know it. Registering it keeps autogenerate from emitting a spurious
# "drop and recreate" for embedding columns added in Phase 02.
postgresql.base.ischema_names.setdefault("vector", postgresql.BYTEA)


# The HNSW indexes on the vector columns are declared in SQL inside migration
# 0002, not in the model metadata, because Alembic cannot express a pgvector
# operator class. Without this filter every future autogenerate would "helpfully"
# emit a DROP for them.
HAND_WRITTEN_INDEXES = {"ix_product_embedding_embedding_hnsw", "ix_kb_chunk_embedding_hnsw"}


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    return not (type_ == "index" and name in HAND_WRITTEN_INDEXES)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
