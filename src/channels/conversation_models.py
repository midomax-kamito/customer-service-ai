"""Conversation, message and webhook dedup tables.

Split out of `models.py` to keep both modules under the 200-line ceiling.

History is server-side from day one: the client never supplies past turns, which
closes the legacy hole where a caller could forge what the bot "already said".
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

# `conversation.channel_id` and `message` -> `conversation` resolve their foreign
# keys by NAME against `Base.metadata`. Importing the owning module here is what
# puts `channel` there, so any caller can import this module on its own without
# hitting "could not find table" at the first flush.
from src.auth import models as auth_models  # noqa: F401
from src.channels import models as channel_models  # noqa: F401
from src.core.base_model import Base, TimestampMixin, WorkspaceMixin
from src.core.time_utils import utc_now

STATUS_ACTIVE = "active"
STATUS_HANDOFF_PENDING = "handoff_pending"
STATUS_HANDOFF_HUMAN = "handoff_human"
STATUS_CLOSED = "closed"

ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"
ROLE_TOOL = "tool"
ROLE_SYSTEM = "system"
ROLE_NOTE = "note"

# The two values `message.rating` accepts.
RATING_UP = 1
RATING_DOWN = -1


class Conversation(Base, TimestampMixin, WorkspaceMixin):
    __tablename__ = "conversation"
    __table_args__ = (
        UniqueConstraint("channel_id", "external_thread_id", name="uq_conversation_thread"),
        CheckConstraint(
            "status IN ('active','handoff_pending','handoff_human','closed')",
            name="ck_conversation_status",
        ),
        Index("ix_conversation_ws_last_message", "workspace_id", "last_message_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    channel_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("channel.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # Denormalised from channel so routing and reporting need no join.
    channel_type: Mapped[str] = mapped_column(String(20), nullable=False)
    external_thread_id: Mapped[str | None] = mapped_column(String(160))
    external_user_id: Mapped[str | None] = mapped_column(String(160))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    customer_phone: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=STATUS_ACTIVE, server_default=STATUS_ACTIVE, index=True
    )
    # C2: preview/scenario conversations are quarantined — their reservations do
    # not consume real stock, their orders never reach Haravan, and their token
    # spend counts against a separate budget.
    is_sandbox: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    handoff_reason: Mapped[str | None] = mapped_column(String(120))
    handoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bot_reply_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    summary_text: Mapped[str | None] = mapped_column(Text)
    summary_upto_message_id: Mapped[int | None] = mapped_column(BigInteger)
    # Which config produced this conversation's behaviour (Phase 06 traceability).
    config_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agent_config_version.id", ondelete="SET NULL")
    )
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Anchor for Meta's 24h messaging window (Phase 05).
    last_customer_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class Message(Base, WorkspaceMixin):
    """One turn, plus the human judgement on it.

    The rating columns arrived in migration 0004, when Phase 04 built the UI that
    writes them; `corrected_content` followed in 0006 with the Phase 06 training
    loop, which is the first thing that reads a rewritten answer.
    """

    __tablename__ = "message"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user','assistant','tool','system','note')", name="ck_message_role"
        ),
        CheckConstraint("rating IN (-1, 1)", name="ck_message_rating"),
        Index("ix_message_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    tool_calls_json: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB)
    external_message_id: Mapped[str | None] = mapped_column(String(160))
    config_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agent_config_version.id", ondelete="SET NULL")
    )
    model: Mapped[str | None] = mapped_column(String(120))
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
    # -1 or 1, never 0. NULL means nobody has looked at this reply yet, and the
    # Phase 06 training loop has to be able to tell that apart from "reviewed and
    # judged neutral" — which is why there is no neutral value.
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    rating_note: Mapped[str | None] = mapped_column(Text)
    # SET NULL: losing a staff account must not erase the judgement they made.
    rated_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
    rated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What a reviewer says the bot SHOULD have said (migration 0006). Written
    # alongside a thumbs-down and turned into a `few_shot_example`; kept on the
    # message so the transcript still shows both versions afterwards.
    corrected_content: Mapped[str | None] = mapped_column(Text)


class InboundEvent(Base):
    """Webhook dedup gate (Phase 05).

    Providers retry aggressively; the unique constraint is what makes handling
    idempotent, so the insert happens before any side effect.
    """

    __tablename__ = "inbound_event"
    __table_args__ = (UniqueConstraint("channel_id", "external_event_id", name="uq_inbound_event"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("channel.id", ondelete="CASCADE"), nullable=False
    )
    external_event_id: Mapped[str] = mapped_column(String(200), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
    payload_hash: Mapped[str | None] = mapped_column(String(64))
    # H10: the dedup row and the `message` it produced are written in ONE
    # transaction, so this is never NULL for an event that was accepted. A NULL
    # here therefore means the ingest died half-way and the provider's retry was
    # swallowed by the unique constraint — which is exactly what the
    # `retry_unanswered` sweep looks for. SET NULL rather than CASCADE: losing
    # the message must not erase the record that the event was seen, or the
    # provider's next retry would be processed a second time.
    message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message.id", ondelete="SET NULL"), index=True
    )
