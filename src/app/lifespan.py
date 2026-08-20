"""Application startup and shutdown.

M20: no config pub/sub subscriber is started here. The single Redis cache tier is
invalidated by DELETE inside the publish transaction, so there is nothing to
subscribe to and no subscriber lifecycle to get wrong.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.app.settings import get_settings
from src.core.db import engine
from src.core.redis_client import close_redis

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info("app_startup", extra={"environment": settings.environment})
    try:
        yield
    finally:
        await close_redis()
        await engine.dispose()
        logger.info("app_shutdown")
