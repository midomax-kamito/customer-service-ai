"""The one and only way runtime code reads configuration.

No module outside this file may query `agent_config_version` directly — that rule
is what keeps caching, validation and version pinning in a single place.

M20: exactly one cache tier (Redis). There is no process-local cache and no
pub/sub invalidation, because the deployment is a single instance and a `GET` on
Redis costs nothing next to an LLM call. Publishing DELETEs the key inside its
transaction, so the next turn reads fresh — no stale local copy can exist. Adding
replicas later means adding pub/sub *and* a multi-instance test (Phase 07).
"""

import json
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app.settings import get_settings
from src.config.models import STATUS_PUBLISHED, AgentConfigVersion
from src.config.schemas import AgentConfig
from src.core.errors import NotFoundError
from src.core.redis_client import get_redis

logger = logging.getLogger(__name__)


def cache_key(workspace_id: int) -> str:
    return f"config:active:{workspace_id}"


async def _read_cache(workspace_id: int) -> AgentConfig | None:
    try:
        raw = await get_redis().get(cache_key(workspace_id))
    except Exception as exc:
        # Redis down is not a reason to serve no config: fall through to the DB.
        logger.warning("config_cache_read_failed", extra={"error": str(exc)})
        return None
    if not raw:
        return None
    try:
        return AgentConfig.model_validate(json.loads(raw))
    except Exception as exc:
        logger.warning("config_cache_corrupt", extra={"error": str(exc)})
        return None


async def _write_cache(workspace_id: int, config: AgentConfig) -> None:
    try:
        await get_redis().set(
            cache_key(workspace_id),
            config.model_dump_json(),
            ex=get_settings().config_cache_ttl_seconds,
        )
    except Exception as exc:
        logger.warning("config_cache_write_failed", extra={"error": str(exc)})


async def get_active_config(session: AsyncSession, workspace_id: int = 1) -> AgentConfig:
    """Published config for a workspace, cached in Redis."""
    cached = await _read_cache(workspace_id)
    if cached is not None:
        return cached

    stmt = select(AgentConfigVersion).where(
        AgentConfigVersion.workspace_id == workspace_id,
        AgentConfigVersion.status == STATUS_PUBLISHED,
    )
    version = (await session.execute(stmt)).scalar_one_or_none()
    if version is None:
        raise NotFoundError("Chưa có config nào được publish", code="config_not_published")

    config = AgentConfig.model_validate(version.payload)
    await _write_cache(workspace_id, config)
    return config


async def get_active_version(
    session: AsyncSession, workspace_id: int = 1
) -> AgentConfigVersion | None:
    """The published row itself — needed when a message must record which version answered."""
    stmt = select(AgentConfigVersion).where(
        AgentConfigVersion.workspace_id == workspace_id,
        AgentConfigVersion.status == STATUS_PUBLISHED,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_config_version(session: AsyncSession, version_id: int) -> AgentConfig:
    """A specific version, never cached.

    Preview and scenario runs pin an explicit version; caching those would let a
    draft leak into the live cache slot.
    """
    version = await session.get(AgentConfigVersion, version_id)
    if version is None:
        raise NotFoundError("Không tìm thấy config version")
    return AgentConfig.model_validate(version.payload)


async def invalidate(workspace_id: int = 1) -> None:
    """Drop the cached active config. Called from inside the publish transaction."""
    try:
        await get_redis().delete(cache_key(workspace_id))
    except Exception as exc:
        # Worst case the old config lives until the TTL expires; log it loudly.
        logger.error("config_cache_invalidate_failed", extra={"error": str(exc)})


async def get_config_or_default(session: AsyncSession, workspace_id: int = 1) -> AgentConfig:
    """Active config, falling back to schema defaults when nothing is published.

    Used by infrastructure paths (rate limiting, request size checks) that must
    still work on a freshly migrated database, before the seed has run. Business
    logic must use `get_active_config` and fail loudly instead.
    """
    try:
        return await get_active_config(session, workspace_id)
    except NotFoundError:
        return AgentConfig()
