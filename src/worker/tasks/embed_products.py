"""Embed changed products, in bounded slices.

`embed_products` is capped at `embedding.max_batches_per_run` provider calls, so
a full re-embed cannot monopolise the single worker. Whatever is left is
re-enqueued as another task rather than looped over here — a task that yields
lets customer-facing work interleave, a loop does not.

H8: the recovery path for a lost task is the `text_hash` skip. Re-running
`embed_all` is always safe and costs nothing for rows that are already current,
so a dropped queue message is repaired by the next nightly sweep instead of
needing its own status table.
"""

import logging

from src.catalog.embedding_service import embed_products
from src.catalog.runtime import build_embedding_provider
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.worker.broker import broker

logger = logging.getLogger(__name__)


async def _embed(product_ids: list[int] | None, force: bool) -> dict:
    async with SessionFactory() as session:
        config = await get_active_config(session)
        provider = await build_embedding_provider(config)
        try:
            outcome = await embed_products(
                session, provider, config, product_ids=product_ids, force=force
            )
            await session.commit()
        finally:
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()

    if outcome.remaining_product_ids:
        await embed_products_task.kiq(product_ids=outcome.remaining_product_ids, force=force)
        logger.info(
            "embed_products_requeued", extra={"remaining": len(outcome.remaining_product_ids)}
        )

    return {
        "considered": outcome.considered,
        "skipped_unchanged": outcome.skipped_unchanged,
        "embedded": outcome.embedded,
        "tokens_in": outcome.tokens_in,
        "remaining": len(outcome.remaining_product_ids or []),
    }


@broker.task(task_name="embed_products")
async def embed_products_task(product_ids: list[int] | None = None, force: bool = False) -> dict:
    """Embed the named products, or the whole active catalogue when ids are None."""
    return await _embed(product_ids, force)


@broker.task(task_name="embed_products_sweep", schedule=[{"cron": "30 4 * * *"}])
async def embed_products_sweep() -> dict:
    """Nightly safety net: catch anything a dropped queue message left unembedded.

    Costs nothing when everything is current — every product is skipped on its
    hash — so it can run unconditionally.
    """
    return await _embed(None, False)
