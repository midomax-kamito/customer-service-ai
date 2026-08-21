"""Record of every time the bot stepped aside for a human.

Its own module rather than an addition to `models.py`, which is already close to
the 200-line ceiling.

Why a table and not just `conversation.status`: Phase 05 needs to know WHY the
handoff fired to pick a notification channel, and Phase 06 reports on which
trigger fires most — a status column answers neither.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from src.channels import conversation_models  # noqa: F401
from src.core.base_model import Base, WorkspaceMixin
from src.core.time_utils import utc_now

TRIGGER_KEYWORD = "keyword"
TRIGGER_MAX_REPLIES = "max_replies"
TRIGGER_BUDGET = "budget"
TRIGGER_TOOL = "tool"
TRIGGER_MANUAL = "manual"
TRIGGER_ERROR = "error"
TRIGGERS = (
    TRIGGER_KEYWORD,
    TRIGGER_MAX_REPLIES,
    TRIGGER_BUDGET,
    TRIGGER_TOOL,
    TRIGGER_MANUAL,
    TRIGGER_ERROR,
)


class HandoffEvent(Base, WorkspaceMixin):
    __tablename__ = "handoff_event"
    __table_args__ = (
        CheckConstraint(
            "triggered_by IN ('keyword','max_replies','budget','tool','manual','error')",
            name="ck_handoff_event_trigger",
        ),
        Index("ix_handoff_event_conversation", "conversation_id"),
        Index("ix_handoff_event_unresolved", "resolved_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    triggered_by: Mapped[str] = mapped_column(String(20), nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notify_result: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
