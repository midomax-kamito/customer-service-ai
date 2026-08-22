"""`/api/admin/training/few-shots` — review, arm and disarm learned examples.

Examples arrive here INACTIVE (see `few_shot_service`), so this screen is the
gate between "someone typed a better answer" and "the bot says that from now on".
That is why activating is a separate call from creating, and why it is logged.

None of this is reachable without a session. A few-shot example may quote a real
customer message verbatim, so it never appears on any public surface — the widget
API cannot read this router, and it is not part of the config payload.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select

from src.auth.dependencies import RequireEditor, SessionDep
from src.catalog.embedding_models import KB_SOURCE_TEXT, KbDocument
from src.catalog.runtime import build_embedding_provider
from src.config.resolver import get_active_config
from src.core.errors import NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params, paginate
from src.training.few_shot_service import embed_example
from src.training.models import FewShotExample
from src.training.schemas import FewShotOut, FewShotPage, FewShotUpdate, PromoteToKbRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/training/few-shots", tags=["training"])

PageDep = Annotated[PageParams, Depends(page_params)]
DEFAULT_WORKSPACE_ID = 1
SORTABLE = {"id", "created_at", "updated_at", "is_active"}


def to_out(row: FewShotExample) -> FewShotOut:
    return FewShotOut(
        id=row.id,
        source_message_id=row.source_message_id,
        user_text=row.user_text,
        reply_text=row.reply_text,
        tags=list(row.tags or []),
        is_active=row.is_active,
        model=row.model,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _load(session, example_id: int) -> FewShotExample:
    example = await session.get(FewShotExample, example_id)
    if example is None or example.workspace_id != DEFAULT_WORKSPACE_ID:
        raise NotFoundError("Không tìm thấy ví dụ")
    return example


@router.get("", response_model=FewShotPage)
async def list_examples(
    session: SessionDep, params: PageDep, _: RequireEditor, is_active: bool | None = None
) -> FewShotPage:
    stmt = select(FewShotExample).where(FewShotExample.workspace_id == DEFAULT_WORKSPACE_ID)
    if params.q:
        term = f"%{params.q}%"
        stmt = stmt.where(
            FewShotExample.user_text.ilike(term) | FewShotExample.reply_text.ilike(term)
        )
    if is_active is not None:
        stmt = stmt.where(FewShotExample.is_active.is_(is_active))
    stmt = apply_sort(stmt, FewShotExample, params.sort, allowed=SORTABLE, default="-created_at")
    rows, total = await paginate(session, stmt, params)
    return FewShotPage(
        items=[to_out(row) for row in rows], total=total, page=params.page, size=params.size
    )


@router.put("/{example_id}", response_model=FewShotOut)
async def update_example(
    example_id: int, body: FewShotUpdate, session: SessionDep, actor: RequireEditor
) -> FewShotOut:
    """Edit or arm one example.

    Changing `user_text` re-embeds, because the question IS the retrieval key —
    leaving the old vector in place would keep matching the old wording while
    showing the model the new one.
    """
    example = await _load(session, example_id)
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)

    if body.reply_text is not None:
        example.reply_text = body.reply_text.strip()
    if body.tags is not None:
        example.tags = body.tags
    if body.is_active is not None:
        example.is_active = body.is_active
    if body.user_text is not None and body.user_text.strip() != example.user_text:
        example.user_text = body.user_text.strip()
        provider = await build_embedding_provider(config)
        await embed_example(
            session, provider, config, example, workspace_id=DEFAULT_WORKSPACE_ID
        )

    await session.commit()
    logger.info(
        "few_shot_example_updated",
        extra={"example_id": example_id, "active": example.is_active, "user_id": actor.id},
    )
    return to_out(example)


@router.delete("/{example_id}", status_code=204)
async def delete_example(example_id: int, session: SessionDep, _: RequireEditor) -> None:
    example = await _load(session, example_id)
    await session.delete(example)
    await session.commit()
    logger.info("few_shot_example_deleted", extra={"example_id": example_id})


@router.post("/{example_id}/promote-kb", status_code=201)
async def promote_to_kb(
    example_id: int, body: PromoteToKbRequest, session: SessionDep, actor: RequireEditor
) -> dict:
    """Turn one example into a knowledge-base document.

    The two are for different jobs and this is not a move: an example teaches the
    bot HOW to answer, a document gives it a FACT to answer with. A correction
    that says "shipping takes 3-5 days" is worth having as both, and the
    document is what a differently-worded question will retrieve.

    Indexing is enqueued rather than run inline, exactly like every other KB
    write — the embedding call belongs to the worker.
    """
    from src.worker.tasks.reindex_kb import reindex_kb_task

    example = await _load(session, example_id)
    document = KbDocument(
        workspace_id=DEFAULT_WORKSPACE_ID,
        title=body.title.strip(),
        source_type=KB_SOURCE_TEXT,
        raw_text=f"Hỏi: {example.user_text}\nĐáp: {example.reply_text}",
        is_active=True,
        created_by=actor.id,
    )
    session.add(document)
    await session.commit()
    await reindex_kb_task.kiq(document_id=document.id)

    logger.info(
        "few_shot_promoted_to_kb",
        extra={"example_id": example_id, "document_id": document.id, "user_id": actor.id},
    )
    return {"document_id": document.id}
