"""Request/response models for the conversation screens."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.core.pagination import Page


class ConversationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConversationSummary(ConversationModel):
    id: uuid.UUID
    channel_type: str
    channel_name: str | None
    status: str
    customer_name: str | None
    customer_phone: str | None
    handoff_reason: str | None
    bot_reply_count: int
    message_count: int
    # Shown so an operator can tell a preview chat from a customer at a glance;
    # the list defaults to hiding them (C2).
    is_sandbox: bool
    last_message_at: datetime | None
    created_at: datetime


class MessageOut(ConversationModel):
    id: int
    role: str
    content: str | None
    # The tools this turn called, as recorded on the assistant message. Phase 06
    # reads the same field, so the shape is the stored one, not a view.
    tool_calls: list[Any] | dict[str, Any] | None
    model: str | None
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: int | None
    rating: int | None
    rating_note: str | None
    rated_at: datetime | None
    # What a reviewer says the bot SHOULD have said (Phase 06). Shown next to
    # the original so the transcript still tells the truth about what happened.
    corrected_content: str | None
    created_at: datetime


class ConversationDetail(ConversationSummary):
    config_version_id: int | None
    handoff_at: datetime | None
    summary_text: str | None
    messages: list[MessageOut]


class RatingRequest(ConversationModel):
    # `Literal`, not a range: `ge=-1, le=1` would quietly admit 0, and 0 is the
    # one value this column must never hold. "Not rated" is the absence of a
    # value, and Phase 06 has to tell that apart from a considered neutral.
    rating: Literal[-1, 1]
    note: str | None = Field(default=None, max_length=2000)


class HandoffRequest(ConversationModel):
    reason: str = Field(min_length=1, max_length=300)


ConversationPage = Page[ConversationSummary]
