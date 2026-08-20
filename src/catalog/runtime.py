"""Wiring shared by the worker tasks and the admin API.

Kept in one place so the client, the limiter and the provider are constructed
identically no matter who triggers a sync — the legacy project had three
slightly different constructions and only one of them respected the rate limit.
"""

from src.agent.llm.embedding_provider import EmbeddingProvider, build_provider
from src.app.settings import get_settings
from src.catalog.haravan_client import HaravanClient
from src.catalog.haravan_limiter import get_shared_limiter
from src.config.schemas import AgentConfig


def build_haravan_client(config: AgentConfig) -> HaravanClient:
    """A client bound to the process-wide leaky bucket.

    Sharing the bucket is the point: Phase 03's order pushes and this sync draw
    from the same Haravan quota, so they must draw from the same limiter.
    """
    settings = get_settings()
    limiter = get_shared_limiter(
        capacity=config.sync.rate_limit_burst, leak_rate=config.sync.rate_limit_rps
    )
    return HaravanClient(
        base_url=settings.haravan_api_base,
        access_token=settings.haravan_access_token,
        config=config,
        limiter=limiter,
    )


async def build_embedding_provider(config: AgentConfig) -> EmbeddingProvider:
    return await build_provider(config, get_settings().embedding_api_key)
