"""Write the LLM spend ledger.

Two rules from the red team, enforced here rather than at each call site:

* **H12 — snapshot the price.** `unit_price_snapshot` stores the rates actually
  applied to this call. Prices change and models get swapped; recomputing cost
  later from today's sheet is how the legacy dashboards ended up lying.
* **M22 — one writer.** `channel_daily_usage` is updated inline by this module
  and by nothing else. There is deliberately no cron rollup recomputing the same
  numbers from the ledger: two writers on one counter is double counting.

Costs are `Decimal`, never float. A binary float cannot represent 0.20/1e6
exactly, and the error compounds across tens of thousands of calls.
"""

import logging
from datetime import date
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig
from src.core.time_utils import local_date
from src.usage.models import ChannelDailyUsage, LlmUsage

logger = logging.getLogger(__name__)

PER_MILLION = Decimal(1_000_000)


def embedding_cost_usd(tokens: int, price_per_1m_usd: float) -> Decimal:
    """Cost of an embedding call. Zero price yields zero, never a guess."""
    if tokens <= 0 or price_per_1m_usd <= 0:
        return Decimal(0)
    return (Decimal(tokens) * Decimal(str(price_per_1m_usd))) / PER_MILLION


async def record_embedding_usage(
    session: AsyncSession,
    config: AgentConfig,
    *,
    model: str,
    tokens_in: int,
    workspace_id: int = 1,
    channel_id: int | None = None,
) -> LlmUsage:
    """Append one `purpose='embedding'` ledger row.

    Embeddings are not attributable to a channel — the catalogue is shared — so
    `channel_daily_usage` is left alone unless a caller names a channel. A query
    embedding issued while answering a customer does name one.
    """
    price = config.pricing.embedding_per_1m_usd
    cost_usd = embedding_cost_usd(tokens_in, price)
    cost_vnd = cost_usd * Decimal(str(config.pricing.usd_to_vnd))

    row = LlmUsage(
        workspace_id=workspace_id,
        channel_id=channel_id,
        provider=config.embedding.provider,
        model=model,
        purpose="embedding",
        tokens_in=tokens_in,
        tokens_out=0,
        unit_price_snapshot={
            "embedding_per_1m_usd": price,
            "usd_to_vnd": config.pricing.usd_to_vnd,
            "dim": config.embedding.dim,
        },
        cost_usd=cost_usd,
        cost_vnd=cost_vnd,
    )
    session.add(row)

    if channel_id is not None:
        await bump_daily_usage(
            session,
            channel_id=channel_id,
            workspace_id=workspace_id,
            tokens_in=tokens_in,
            tokens_out=0,
            cost_vnd=cost_vnd,
            message_count=0,
            usage_date=local_date(tz_name=config.general.timezone),
        )
    return row


async def bump_daily_usage(
    session: AsyncSession,
    *,
    channel_id: int,
    workspace_id: int,
    tokens_in: int,
    tokens_out: int,
    cost_vnd: Decimal,
    message_count: int,
    usage_date: date,
) -> None:
    """Atomic upsert of the per-channel per-day counter.

    Done as ON CONFLICT DO UPDATE rather than read-modify-write: the budget guard
    reads this on every inbound message, and two concurrent messages doing
    read-modify-write would lose one another's tokens.
    """
    stmt = (
        pg_insert(ChannelDailyUsage)
        .values(
            workspace_id=workspace_id,
            channel_id=channel_id,
            usage_date=usage_date,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_vnd=cost_vnd,
            message_count=message_count,
        )
        .on_conflict_do_update(
            constraint="uq_channel_daily_usage",
            set_={
                "tokens_in": ChannelDailyUsage.tokens_in + tokens_in,
                "tokens_out": ChannelDailyUsage.tokens_out + tokens_out,
                "cost_vnd": ChannelDailyUsage.cost_vnd + cost_vnd,
                "message_count": ChannelDailyUsage.message_count + message_count,
            },
        )
    )
    await session.execute(stmt)
