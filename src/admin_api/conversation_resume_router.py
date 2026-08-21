"""Give a conversation back to the bot after staff are done with it.

The other half of the handoff. `POST /handoff` (in `conversation_router.py`)
takes a thread away from the bot; this takes it back — `take_thread_control` on
the provider, `active` in our database, and the `handoff_event` marked resolved
so the recovery cron stops looking at it.

Its own module because `conversation_router.py` is already at the file-size
ceiling, and because this one has a dependency the CRUD router does not: it talks
to Meta.

Order matters, and it is the reverse of handing over. The provider is asked FIRST
and the status flips only after: reopening locally while the Page Inbox still
owns the thread would have the bot and a human replying to the same customer at
the same time.
"""

import logging
import uuid

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from src.auth.dependencies import RequireEditor, SessionDep
from src.channels.adapter_registry import get_adapter
from src.channels.conversation_models import Conversation
from src.channels.handoff_models import HandoffEvent
from src.channels.handoff_service import reopen_for_bot
from src.channels.models import Channel
from src.config.resolver import get_active_config
from src.core.errors import NotFoundError
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/conversations", tags=["conversations"])


class ResumeResult(BaseModel):
    conversation_id: uuid.UUID
    status: str
    take_back_result: str = ""


@router.post("/{conversation_id}/resume", response_model=ResumeResult)
async def resume_bot(
    conversation_id: uuid.UUID, session: SessionDep, actor: RequireEditor
) -> ResumeResult:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise NotFoundError("Không tìm thấy cuộc trò chuyện")

    # This conversation's workspace, not a constant — see channel_ops_router.
    config = await get_active_config(session, conversation.workspace_id)
    channel = await session.get(Channel, conversation.channel_id)

    take_back_result = "no_adapter"
    if channel is not None:
        adapter = get_adapter(channel, config)
        if adapter is not None:
            # Never raises — a provider failure degrades to "we reclaimed it on
            # our side", which is still better than leaving the bot muted.
            take_back_result = await adapter.take_back(conversation)

    await reopen_for_bot(session, conversation)
    await _resolve_open_events(session, conversation_id, actor.email)
    await session.commit()

    logger.info(
        "conversation_resumed",
        extra={
            "conversation_id": str(conversation_id),
            "user_id": actor.id,
            "take_back": take_back_result,
        },
    )
    return ResumeResult(
        conversation_id=conversation_id,
        status=conversation.status,
        take_back_result=take_back_result,
    )


async def _resolve_open_events(session, conversation_id: uuid.UUID, resolved_by: str) -> None:
    """Close every open handoff for this conversation, not just the newest.

    Two guards can fire on the same conversation (a keyword, then the reply cap),
    leaving two open rows. Resolving one would keep `retry_handoff_notify`
    pinging staff about a conversation they already finished.
    """
    events = (
        (
            await session.execute(
                select(HandoffEvent).where(
                    HandoffEvent.conversation_id == conversation_id,
                    HandoffEvent.resolved_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    now = utc_now()
    for event in events:
        event.resolved_at = now
        event.resolved_by = resolved_by[:200]
