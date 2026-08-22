"""`POST /api/admin/messages/{id}/correction` — teach the bot a better answer.

One call does the whole "thumbs down and here is what you should have said" step:
it scores the message, stores the rewrite on the message itself, and creates the
`few_shot_example` that can later be armed. Doing it as one request is what makes
the screen honest — a reviewer who types a correction never has to remember a
second button to make it count for anything.

The example is created INACTIVE unless the caller explicitly asks otherwise, and
`rated_by` records who judged it. Between them, a bad correction ("giảm 20% cho
khách nhé") is one person's draft rather than a change to how the bot sells.
"""

import logging

from fastapi import APIRouter
from sqlalchemy import select

from src.auth.dependencies import RequireEditor, SessionDep
from src.catalog.runtime import build_embedding_provider
from src.channels.conversation_models import RATING_DOWN, ROLE_ASSISTANT, Message
from src.config.resolver import get_active_config
from src.core.errors import AppError, NotFoundError
from src.core.time_utils import utc_now
from src.training.few_shot_router import to_out
from src.training.few_shot_service import create_from_correction
from src.training.schemas import CorrectionRequest, FewShotOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/messages", tags=["training"])

DEFAULT_WORKSPACE_ID = 1


@router.post("/{message_id}/correction", response_model=FewShotOut | None)
async def correct_message(
    message_id: int, body: CorrectionRequest, session: SessionDep, actor: RequireEditor
) -> FewShotOut | None:
    """Score a reply down, record the better answer, and learn from it.

    Returns `null` when the reply had no customer question before it (the
    opening greeting): the correction is still stored on the message, but there
    is nothing to retrieve it BY, so no example is created.
    """
    message = await session.scalar(
        select(Message).where(
            Message.id == message_id, Message.workspace_id == DEFAULT_WORKSPACE_ID
        )
    )
    if message is None:
        raise NotFoundError("Không tìm thấy tin nhắn")
    if message.role != ROLE_ASSISTANT:
        raise AppError("rating_not_applicable", "Chỉ sửa được câu trả lời của bot", 422)

    message.corrected_content = body.corrected_content.strip()
    # A correction IS a thumbs-down: rewriting an answer that was fine is not a
    # thing anyone does, and leaving the rating blank would hide the correction
    # from the "what is the bot getting wrong" view.
    message.rating = RATING_DOWN
    if body.note:
        message.rating_note = body.note
    message.rated_by = actor.id
    message.rated_at = utc_now()

    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    provider = await build_embedding_provider(config)
    example = await create_from_correction(
        session,
        provider,
        config,
        message,
        corrected_text=message.corrected_content,
        tags=body.tags,
        created_by=actor.id,
        activate=body.activate,
    )
    await session.commit()

    logger.info(
        "message_corrected",
        extra={
            "message_id": message_id,
            "user_id": actor.id,
            "example_id": example.id if example else None,
        },
    )
    return to_out(example) if example else None
