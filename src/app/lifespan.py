"""Application startup and shutdown.

M20: no config pub/sub subscriber is started here. The single Redis cache tier is
invalidated by DELETE inside the publish transaction, so there is nothing to
subscribe to and no subscriber lifecycle to get wrong.

Startup does run one hard gate: the configured embedding width must match the
live vector columns. Booting with a mismatch would write wrongly-shaped vectors
and silently break every product search, so it is a refusal, not a warning.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.app.settings import get_settings
from src.catalog.embedding_dim_check import assert_embedding_dim
from src.config.resolver import get_config_or_default
from src.core.db import SessionFactory, engine
from src.core.redis_client import close_redis

logger = logging.getLogger(__name__)


async def _check_embedding_dim() -> None:
    async with SessionFactory() as session:
        config = await get_config_or_default(session)
    async with engine.connect() as conn:
        await assert_embedding_dim(conn, config.embedding.dim)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info("app_startup", extra={"environment": settings.environment})
    await _check_embedding_dim()
    try:
        yield
    finally:
        await close_redis()
        await engine.dispose()
        logger.info("app_shutdown")
