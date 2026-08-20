"""LLM spend accounting.

`llm_usage` is the per-call ledger; `channel_daily_usage` is the fast counter the
budget guard reads on every inbound message (a daily SUM over the ledger would
grow into a per-message table scan).

H12: `unit_price_snapshot` stores the price sheet actually used for this call.
Prices change, and a fallback to a pricier model must not be re-costed later at
the primary model's rate.

M22: the realtime upsert into `channel_daily_usage` is the ONLY writer. There is
deliberately no cron rollup recomputing the same numbers — two writers on one
counter is double counting.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

# Importing the mapper modules this table points at is not decoration: SQLAlchemy
# resolves `ForeignKey("conversation.id")` by NAME against `Base.metadata`, so a
# caller that imports only this module gets a "could not find table" error at the
# first flush. Declaring the dependency here makes the module self-sufficient.
from src.channels import conversation_models  # noqa: F401
from src.core.base_model import Base, TimestampMixin, WorkspaceMixin
from src.core.time_utils import utc_now

PURPOSE_CHAT = "chat"
PURPOSE_EMBEDDING = "embedding"
PURPOSE_SUMMARY = "summary"
PURPOSE_SCENARIO = "scenario"


class LlmUsage(Base, WorkspaceMixin):
    __tablename__ = "llm_usage"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('chat','embedding','summary','scenario')", name="ck_llm_usage_purpose"
        ),
        Index("ix_llm_usage_ws_created", "workspace_id", "created_at"),
        Index("ix_llm_usage_conversation", "conversation_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("channel.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation.id", ondelete="SET NULL")
    )
    message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unit_price_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    cost_vnd: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )


class ChannelDailyUsage(Base, TimestampMixin, WorkspaceMixin):
    """Per-channel per-day counter used to enforce `budget.daily_token_budget_*`.

    `usage_date` is a calendar date in the configured display timezone, resolved
    once via `core.time_utils.local_date` — never per tenant (M23).
    """

    __tablename__ = "channel_daily_usage"
    __table_args__ = (UniqueConstraint("channel_id", "usage_date", name="uq_channel_daily_usage"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("channel.id", ondelete="CASCADE"), nullable=False
    )
    usage_date: Mapped[date] = mapped_column(Date, nullable=False)
    tokens_in: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    tokens_out: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    cost_vnd: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=0, server_default="0"
    )
    message_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
