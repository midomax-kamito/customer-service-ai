"""`POST /api/admin/preview/conversations` — a throwaway chat for trying a draft.

The point of preview is that it is NOT a separate code path. It creates an
ordinary conversation on a `preview` channel and then talks to it through
`/api/internal/chat` with `config_version_id` set to the draft. The orchestrator,
the tools, the guards and the RAG lookup are the production ones; only the config
source differs. That is what makes "what I see is what customers get" true.

C2 is what keeps that safe: the conversation is `is_sandbox=True`, so
`reserve_stock` does not hold real stock, orders are marked `is_test` and never
pushed to Haravan, and the spend counts against `budget.sandbox_daily_token_budget`
on a channel of its own. The dashboard excludes all of it at the first query.

Preview conversations are deleted after `limits.preview_retention_days` by the
worker cron, so they cannot accumulate behind that filter.
"""

import logging
import uuid

from fastapi import APIRouter
from sqlalchemy import delete, select

from src.admin_api.preview_schemas import PreviewConversation
from src.auth.dependencies import RequireEditor, SessionDep
from src.channels.conversation_models import Conversation
from src.channels.models import CHANNEL_PREVIEW, Channel
from src.config.resolver import get_active_config
from src.core.errors import NotFoundError
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/preview", tags=["preview"])

DEFAULT_WORKSPACE_ID = 1
PREVIEW_CHANNEL_NAME = "Preview (nội bộ)"


async def get_or_create_preview_channel(
    session, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> Channel:
    """The synthetic channel every preview conversation hangs off.

    Created on demand rather than seeded by migration: it exists only because
    someone opened the preview screen, and a fresh install should not carry a
    channel nobody has used.
    """
    channel = await session.scalar(
        select(Channel).where(
            Channel.workspace_id == workspace_id, Channel.type == CHANNEL_PREVIEW
        )
    )
    if channel is None:
        channel = Channel(
            workspace_id=workspace_id, type=CHANNEL_PREVIEW, name=PREVIEW_CHANNEL_NAME
        )
        session.add(channel)
        await session.flush()
    return channel


@router.post("/conversations", response_model=PreviewConversation, status_code=201)
async def create_preview_conversation(
    session: SessionDep, _: RequireEditor, config_version_id: int | None = None
) -> PreviewConversation:
    """Open a fresh preview chat, optionally pinned to a draft version."""
    channel = await get_or_create_preview_channel(session)

    conversation = Conversation(
        id=uuid.uuid4(),
        workspace_id=DEFAULT_WORKSPACE_ID,
        channel_id=channel.id,
        channel_type=channel.type,
        # C2. Not a parameter — a preview conversation is sandbox by definition
        # and no caller may say otherwise.
        is_sandbox=True,
        config_version_id=config_version_id,
        last_message_at=utc_now(),
    )
    session.add(conversation)
    await session.commit()

    logger.info(
        "preview_conversation_created",
        extra={"conversation_id": str(conversation.id), "config_version_id": config_version_id},
    )
    return PreviewConversation(
        conversation_id=conversation.id,
        channel_id=channel.id,
        config_version_id=config_version_id,
    )


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_preview_conversation(
    conversation_id: uuid.UUID, session: SessionDep, _: RequireEditor
) -> None:
    """Discard one preview chat. Refuses anything that is not sandbox."""
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.is_sandbox.is_(True)
        )
    )
    if conversation is None:
        # Also the answer for a real conversation: this endpoint must never be
        # usable to delete customer history.
        raise NotFoundError("Không tìm thấy hội thoại preview")

    await session.execute(delete(Conversation).where(Conversation.id == conversation_id))
    await session.commit()


@router.get("/retention", response_model=dict)
async def read_retention(session: SessionDep, _: RequireEditor) -> dict:
    """How long preview chats are kept — shown on the screen so it is not a surprise."""
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    return {"preview_retention_days": config.limits.preview_retention_days}
