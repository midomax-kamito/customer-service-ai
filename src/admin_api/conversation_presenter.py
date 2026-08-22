"""Row → response shaping for the conversation screens.

Extracted because three endpoints return the same two shapes, and a summary
assembled slightly differently in each of them is how a field quietly goes
missing from one of them.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.admin_api.conversation_schemas import ConversationSummary, MessageOut
from src.channels.conversation_models import Conversation, Message


async def message_counts(
    session: AsyncSession, conversation_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Turns per conversation in ONE query — a per-row count would be N+1."""
    if not conversation_ids:
        return {}
    rows = await session.execute(
        select(Message.conversation_id, func.count())
        .where(Message.conversation_id.in_(conversation_ids))
        .group_by(Message.conversation_id)
    )
    return dict(rows.all())


def to_summary(
    conversation: Conversation, channel_name: str | None, message_count: int
) -> ConversationSummary:
    return ConversationSummary(
        id=conversation.id,
        channel_type=conversation.channel_type,
        channel_name=channel_name,
        status=conversation.status,
        customer_name=conversation.customer_name,
        customer_phone=conversation.customer_phone,
        handoff_reason=conversation.handoff_reason,
        bot_reply_count=conversation.bot_reply_count,
        message_count=message_count,
        is_sandbox=conversation.is_sandbox,
        last_message_at=conversation.last_message_at,
        created_at=conversation.created_at,
    )


def to_message(message: Message) -> MessageOut:
    return MessageOut(
        id=message.id,
        role=message.role,
        content=message.content,
        tool_calls=message.tool_calls_json,
        model=message.model,
        tokens_in=message.tokens_in,
        tokens_out=message.tokens_out,
        latency_ms=message.latency_ms,
        rating=message.rating,
        rating_note=message.rating_note,
        rated_at=message.rated_at,
        corrected_content=message.corrected_content,
        created_at=message.created_at,
    )
