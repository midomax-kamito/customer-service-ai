"""`/api/admin/conversations` — read what the bot said, and judge it.

This is the screen Phase 06 is built on. Rating a reply here is what produces
the training signal, so the write is deliberately narrow: only an assistant
message can be rated, and the score is -1 or 1 (see `RatingRequest`).

C2 again, from the other side: sandbox conversations are HIDDEN by default but
reachable with `is_sandbox=true`. The dashboard excludes them outright because a
cost figure that mixes in test traffic is simply wrong; a transcript list is
different — an operator debugging a preview chat needs to find it.

Filtering, sorting and paging are SQL, like every other list in this project.
"""

import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from src.admin_api.conversation_presenter import message_counts, to_message, to_summary
from src.admin_api.conversation_schemas import (
    ConversationDetail,
    ConversationPage,
    ConversationSummary,
    HandoffRequest,
    MessageOut,
    RatingRequest,
)
from src.auth.dependencies import RequireEditor, SessionDep
from src.channels.conversation_models import ROLE_ASSISTANT, Conversation, Message
from src.channels.handoff_models import TRIGGER_MANUAL
from src.channels.handoff_service import set_handoff
from src.channels.models import Channel
from src.config.resolver import get_active_config
from src.core.errors import AppError, NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params
from src.core.time_utils import display_tz, utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/conversations", tags=["conversations"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1
SORTABLE = {"created_at", "last_message_at", "status", "bot_reply_count"}


def _local_window(from_date: date | None, to_date: date | None, tz_name: str):
    """Half-open UTC window for a pair of LOCAL calendar days (M23)."""
    zone = display_tz(tz_name)
    start = datetime.combine(from_date, time.min, tzinfo=zone) if from_date else None
    end = datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=zone) if to_date else None
    return start, end



async def _load(session, conversation_id: uuid.UUID) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None or conversation.workspace_id != DEFAULT_WORKSPACE_ID:
        raise NotFoundError("Không tìm thấy hội thoại")
    return conversation


@router.get("", response_model=ConversationPage)
async def list_conversations(
    session: SessionDep,
    params: PageDep,
    _: RequireEditor,
    channel_type: str | None = None,
    status: str | None = None,
    is_sandbox: bool = False,
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
) -> ConversationPage:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    start, end = _local_window(from_date, to_date, config.general.timezone)

    channel = aliased(Channel)
    stmt = (
        select(Conversation, channel.name)
        .outerjoin(channel, channel.id == Conversation.channel_id)
        .where(
            Conversation.workspace_id == DEFAULT_WORKSPACE_ID,
            Conversation.is_sandbox.is_(is_sandbox),
        )
    )
    if channel_type:
        stmt = stmt.where(Conversation.channel_type == channel_type)
    if status:
        stmt = stmt.where(Conversation.status == status)
    if start is not None:
        stmt = stmt.where(Conversation.created_at >= start)
    if end is not None:
        stmt = stmt.where(Conversation.created_at < end)
    if params.q:
        # What an operator actually types: a phone number or a customer name.
        term = f"%{params.q}%"
        stmt = stmt.where(
            Conversation.customer_phone.ilike(term) | Conversation.customer_name.ilike(term)
        )

    stmt = apply_sort(
        stmt, Conversation, params.sort, allowed=SORTABLE, default="-last_message_at"
    )

    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = (await session.execute(count_stmt)).scalar_one()
    rows = (
        await session.execute(stmt.limit(params.size).offset(params.offset))
    ).all()

    counts = await message_counts(session, [row[0].id for row in rows])
    return ConversationPage(
        items=[
            to_summary(conversation, channel_name, counts.get(conversation.id, 0))
            for conversation, channel_name in rows
        ],
        total=int(total),
        page=params.page,
        size=params.size,
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def read_conversation(
    conversation_id: uuid.UUID, session: SessionDep, _: RequireEditor
) -> ConversationDetail:
    """The full transcript, oldest first — the order it happened in."""
    conversation = await _load(session, conversation_id)
    channel = await session.get(Channel, conversation.channel_id)

    messages = (
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at, Message.id)
            )
        )
        .scalars()
        .all()
    )

    summary = to_summary(conversation, channel.name if channel else None, len(messages))
    return ConversationDetail(
        **summary.model_dump(),
        handoff_at=conversation.handoff_at,
        config_version_id=conversation.config_version_id,
        summary_text=conversation.summary_text,
        messages=[to_message(m) for m in messages],
    )


@router.post("/{conversation_id}/messages/{message_id}/rating", response_model=MessageOut)
async def rate_message(
    conversation_id: uuid.UUID,
    message_id: int,
    body: RatingRequest,
    session: SessionDep,
    actor: RequireEditor,
) -> MessageOut:
    """Score one bot reply. Phase 06 turns these into training material."""
    message = await session.get(Message, message_id)
    if message is None or message.conversation_id != conversation_id:
        raise NotFoundError("Không tìm thấy tin nhắn trong hội thoại này")
    if message.role != ROLE_ASSISTANT:
        # Rating a customer's own sentence is meaningless, and Phase 06 would
        # have to filter it back out.
        raise AppError("rating_not_applicable", "Chỉ chấm điểm được câu trả lời của bot", 422)

    message.rating = body.rating
    message.rating_note = body.note
    message.rated_by = actor.id
    message.rated_at = utc_now()
    await session.commit()

    logger.info(
        "message_rated",
        extra={"message_id": message_id, "rating": body.rating, "user_id": actor.id},
    )
    return to_message(message)


@router.post("/{conversation_id}/handoff", response_model=ConversationSummary)
async def hand_over(
    conversation_id: uuid.UUID,
    body: HandoffRequest,
    session: SessionDep,
    actor: RequireEditor,
) -> ConversationSummary:
    """Take a conversation off the bot by hand.

    Goes through the same `set_handoff` the guards use, so the handoff event and
    the notification path are identical whether a human or a rule triggered it.
    """
    conversation = await _load(session, conversation_id)
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)

    await set_handoff(
        session,
        conversation,
        reason=body.reason,
        triggered_by=TRIGGER_MANUAL,
        config=config,
    )
    await session.commit()

    channel = await session.get(Channel, conversation.channel_id)
    counts = await message_counts(session, [conversation.id])
    logger.info(
        "conversation_handed_over_manually",
        extra={"conversation_id": str(conversation_id), "user_id": actor.id},
    )
    return to_summary(
        conversation, channel.name if channel else None, counts.get(conversation.id, 0)
    )
