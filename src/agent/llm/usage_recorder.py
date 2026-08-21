"""Write one `llm_usage` row per model call, and move the daily counter.

Extends `src.usage.service` (which already covers embeddings) with the chat and
summary side. The rules it enforces come from the red team:

* **H12 — the price sheet is snapshotted.** `unit_price_snapshot` records the
  rates applied to THIS call, so a later price change cannot retro-cost history.
* **H12 — a model with no price fails loudly.** Costing an unpriced model at
  zero produces a dashboard that says the bot is free.
* **M22 — one writer.** `channel_daily_usage` moves here and nowhere else.
* **C2 — sandbox spend is quarantined**, so a preview cannot exhaust the budget
  that keeps the bot answering real customers.

Costs are `Decimal`. A binary float cannot hold 0.75/1e6, and the error compounds
over tens of thousands of turns.
"""

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig
from src.core.time_utils import local_date
from src.usage.models import PURPOSE_CHAT, LlmUsage
from src.usage.service import bump_daily_usage

logger = logging.getLogger(__name__)

PER_MILLION = Decimal(1_000_000)


class MissingPriceError(RuntimeError):
    """H12 fail-fast: a model is in use that nobody costed."""


@dataclass(frozen=True, slots=True)
class TurnUsage:
    """Provider-neutral view of what one call consumed.

    Pydantic AI calls these `input_tokens` / `output_tokens` / `cache_read_tokens`
    (`pydantic_ai.usage.RequestUsage`); the database columns predate it. The
    translation happens once, here, rather than at every call site.
    """

    model: str
    tokens_in: int
    tokens_out: int
    cached_tokens: int = 0

    @classmethod
    def from_run_usage(cls, usage, model: str) -> "TurnUsage":
        return cls(
            model=model,
            tokens_in=int(usage.input_tokens or 0),
            tokens_out=int(usage.output_tokens or 0),
            cached_tokens=int(getattr(usage, "cache_read_tokens", 0) or 0),
        )


def compute_cost(usage: TurnUsage, config: AgentConfig) -> tuple[Decimal, Decimal, dict]:
    """(usd, vnd, snapshot). Raises when the model has no price sheet."""
    price = config.pricing.models.get(usage.model)
    if price is None:
        raise MissingPriceError(
            f"pricing.models thiếu đơn giá cho model '{usage.model}' — "
            "cập nhật config trước khi chạy model này"
        )

    # Cached input is billed at its own (much lower) rate, so it is subtracted
    # from the full-price input rather than counted twice.
    billable_in = max(0, usage.tokens_in - usage.cached_tokens)
    usd = (
        Decimal(billable_in) * Decimal(str(price.input_per_1m_usd))
        + Decimal(usage.cached_tokens) * Decimal(str(price.cached_input_per_1m_usd))
        + Decimal(usage.tokens_out) * Decimal(str(price.output_per_1m_usd))
    ) / PER_MILLION
    vnd = usd * Decimal(str(config.pricing.usd_to_vnd))
    snapshot = {
        "input_per_1m_usd": price.input_per_1m_usd,
        "output_per_1m_usd": price.output_per_1m_usd,
        "cached_input_per_1m_usd": price.cached_input_per_1m_usd,
        "usd_to_vnd": config.pricing.usd_to_vnd,
    }
    return usd, vnd, snapshot


async def record_turn_usage(
    session: AsyncSession,
    config: AgentConfig,
    usage: TurnUsage,
    *,
    purpose: str = PURPOSE_CHAT,
    conversation_id: uuid.UUID | None = None,
    channel_id: int | None = None,
    message_id: int | None = None,
    workspace_id: int = 1,
    count_as_message: bool = True,
) -> LlmUsage:
    usd, vnd, snapshot = compute_cost(usage, config)

    row = LlmUsage(
        workspace_id=workspace_id,
        channel_id=channel_id,
        conversation_id=conversation_id,
        message_id=message_id,
        provider=config.llm.provider,
        model=usage.model,
        purpose=purpose,
        tokens_in=usage.tokens_in,
        tokens_out=usage.tokens_out,
        cached_tokens=usage.cached_tokens,
        unit_price_snapshot=snapshot,
        cost_usd=usd,
        cost_vnd=vnd,
    )
    session.add(row)

    if channel_id is not None:
        await bump_daily_usage(
            session,
            channel_id=channel_id,
            workspace_id=workspace_id,
            tokens_in=usage.tokens_in,
            tokens_out=usage.tokens_out,
            cost_vnd=vnd,
            message_count=1 if count_as_message else 0,
            usage_date=local_date(tz_name=config.general.timezone),
        )
    return row
