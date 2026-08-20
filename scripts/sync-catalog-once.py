"""Run one catalogue sync in-process, without a worker or a broker.

Two uses: measuring a real run (Implementation Step 19), and recovering when the
queue is down but the catalogue must be refreshed now.

    python scripts/sync-catalog-once.py [full|incremental] [--embed]

`--embed` also runs the embedding pass, which costs money and needs
EMBEDDING_API_KEY. Without it the script only syncs, so it is free.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows consoles default to a legacy code page that cannot encode Vietnamese;
# without this the script dies on its first print instead of on a real problem.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.catalog.embedding_service import embed_products  # noqa: E402
from src.catalog.models import SYNC_MODE_FULL, SYNC_MODE_INCREMENTAL, TRIGGER_MANUAL  # noqa: E402
from src.catalog.runtime import build_embedding_provider, build_haravan_client  # noqa: E402
from src.catalog.sync_service import run_sync  # noqa: E402
from src.config.resolver import get_active_config  # noqa: E402
from src.core.db import SessionFactory, engine  # noqa: E402
from src.core.time_utils import utc_now  # noqa: E402


async def main() -> int:
    args = sys.argv[1:]
    mode = SYNC_MODE_FULL if SYNC_MODE_FULL in args else SYNC_MODE_INCREMENTAL
    do_embed = "--embed" in args

    async with SessionFactory() as session:
        config = await get_active_config(session)

    started = utc_now()
    client = build_haravan_client(config)
    try:
        outcome = await run_sync(
            SessionFactory, client, config, mode=mode, triggered_by=TRIGGER_MANUAL
        )
    finally:
        await client.aclose()
    elapsed = (utc_now() - started).total_seconds()

    print(f"mode              : {mode}")
    print(f"status            : {outcome.status}")
    print(f"products          : {outcome.product_count}")
    print(f"variants          : {outcome.variant_count}")
    print(f"deactivated       : {outcome.deactivated_count}")
    print(f"errors            : {outcome.error_count}")
    print(f"api calls         : {client.call_count}")
    print(f"elapsed (seconds) : {elapsed:.2f}")
    if outcome.error_message:
        print(f"note              : {outcome.error_message}")

    if do_embed:
        async with SessionFactory() as session:
            provider = await build_embedding_provider(config)
            embed_started = utc_now()
            result = await embed_products(session, provider, config)
            await session.commit()
        print(f"\nembedded          : {result.embedded}")
        print(f"skipped unchanged : {result.skipped_unchanged}")
        print(f"tokens in         : {result.tokens_in}")
        print(
            "estimated cost    : "
            f"{result.tokens_in * config.pricing.embedding_per_1m_usd / 1e6:.6f} USD"
        )
        print(f"elapsed (seconds) : {(utc_now() - embed_started).total_seconds():.2f}")

    await engine.dispose()
    return 0 if outcome.status in ("success",) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
