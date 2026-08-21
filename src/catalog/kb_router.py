"""`/api/admin/kb` — the knowledge base an operator maintains by hand.

Documents are shop policy, FAQs and size charts. They reach the model through
`product_context.format_kb_context` as clearly-marked untrusted text (H6), which
is why an editor may write them but the retrieval side treats them as data.

Uploads accept plain text only, and the check is on CONTENT, not just on the
declared MIME type: a browser will happily label anything `text/plain`, and the
decode is what actually proves a file is text. Nothing is written to disk — the
text goes straight into the row.

Re-embedding is enqueued, never run inline: the estimate endpoint exists so the
screen can show what a full pass costs before an operator commits to it.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy import select

from src.auth.dependencies import RequireAdmin, RequireEditor, SessionDep
from src.catalog.embedding_models import KB_SOURCE_FILE, KB_SOURCE_TEXT, KbDocument
from src.catalog.kb_estimate import estimate_reindex
from src.catalog.kb_queries import chunk_counts, load_document
from src.catalog.kb_schemas import (
    KbDocumentDetail,
    KbDocumentPage,
    KbDocumentSummary,
    KbDocumentUpsert,
    ReindexEstimateOut,
)
from src.catalog.kb_upload import check_length, read_text_upload
from src.catalog.schemas import TaskAccepted
from src.config.resolver import get_active_config
from src.core.pagination import PageParams, apply_sort, page_params, paginate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/kb", tags=["knowledge-base"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1


@router.get("/documents", response_model=KbDocumentPage)
async def list_documents(
    session: SessionDep, params: PageDep, _: RequireEditor, is_active: bool | None = None
) -> KbDocumentPage:
    stmt = select(KbDocument).where(KbDocument.workspace_id == DEFAULT_WORKSPACE_ID)
    if params.q:
        stmt = stmt.where(KbDocument.title.ilike(f"%{params.q}%"))
    if is_active is not None:
        stmt = stmt.where(KbDocument.is_active.is_(is_active))
    stmt = apply_sort(
        stmt,
        KbDocument,
        params.sort,
        allowed={"id", "title", "created_at", "updated_at", "is_active"},
        default="-updated_at",
    )
    rows, total = await paginate(session, stmt, params)
    counts = await chunk_counts(session, [row.id for row in rows])
    return KbDocumentPage(
        items=[
            KbDocumentSummary(
                id=row.id,
                title=row.title,
                source_type=row.source_type,
                file_name=row.file_name,
                is_active=row.is_active,
                chars=len(row.raw_text or ""),
                chunk_count=counts.get(row.id, 0),
                updated_at=row.updated_at,
            )
            for row in rows
        ],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.get("/documents/{document_id}", response_model=KbDocumentDetail)
async def read_document(
    document_id: int, session: SessionDep, _: RequireEditor
) -> KbDocumentDetail:
    document = await load_document(session, document_id)
    counts = await chunk_counts(session, [document.id])
    return KbDocumentDetail.from_row(document, counts.get(document.id, 0))


@router.post("/documents", response_model=KbDocumentDetail, status_code=201)
async def create_document(
    body: KbDocumentUpsert, session: SessionDep, actor: RequireEditor
) -> KbDocumentDetail:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    document = KbDocument(
        workspace_id=DEFAULT_WORKSPACE_ID,
        title=body.title,
        source_type=KB_SOURCE_TEXT,
        raw_text=check_length(body.raw_text, config.limits.kb_max_document_chars),
        is_active=body.is_active,
        created_by=actor.id,
    )
    session.add(document)
    await session.commit()
    logger.info("kb_document_created", extra={"document_id": document.id})
    return KbDocumentDetail.from_row(document, 0)


@router.post("/documents/upload", response_model=KbDocumentDetail, status_code=201)
async def upload_document(
    session: SessionDep,
    actor: RequireEditor,
    file: Annotated[UploadFile, File()],
    title: str | None = None,
) -> KbDocumentDetail:
    """Create a document from an uploaded text file.

    Validation and decoding live in `kb_upload`; this handler only persists what
    comes back.
    """
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    file_name, text = await read_text_upload(file, config)

    document = KbDocument(
        workspace_id=DEFAULT_WORKSPACE_ID,
        title=(title or file_name)[:300],
        source_type=KB_SOURCE_FILE,
        file_name=file_name,
        raw_text=text,
        created_by=actor.id,
    )
    session.add(document)
    await session.commit()
    logger.info("kb_document_uploaded", extra={"document_id": document.id})
    return KbDocumentDetail.from_row(document, 0)


@router.put("/documents/{document_id}", response_model=KbDocumentDetail)
async def update_document(
    document_id: int, body: KbDocumentUpsert, session: SessionDep, _: RequireEditor
) -> KbDocumentDetail:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    document = await load_document(session, document_id)
    document.title = body.title
    document.raw_text = check_length(body.raw_text, config.limits.kb_max_document_chars)
    document.is_active = body.is_active
    await session.commit()

    counts = await chunk_counts(session, [document.id])
    return KbDocumentDetail.from_row(document, counts.get(document.id, 0))


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: int, session: SessionDep, _: RequireEditor) -> None:
    document = await load_document(session, document_id)
    await session.delete(document)
    await session.commit()
    logger.info("kb_document_deleted", extra={"document_id": document_id})


@router.get("/reindex-estimate", response_model=ReindexEstimateOut)
async def reindex_estimate(
    session: SessionDep, _: RequireEditor, document_id: int | None = None
) -> ReindexEstimateOut:
    """Tokens and VND a full (or single-document) re-embed would cost."""
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    stmt = select(KbDocument).where(
        KbDocument.workspace_id == DEFAULT_WORKSPACE_ID, KbDocument.is_active.is_(True)
    )
    if document_id is not None:
        stmt = stmt.where(KbDocument.id == document_id)

    documents = list((await session.execute(stmt)).scalars().all())
    estimate = estimate_reindex(documents, config)
    return ReindexEstimateOut(
        documents=estimate.documents,
        chunks=estimate.chunks,
        tokens=estimate.tokens,
        cost_vnd=estimate.cost_vnd,
        model=config.embedding.model,
    )


@router.post("/reindex", response_model=TaskAccepted, status_code=status.HTTP_202_ACCEPTED)
async def trigger_reindex(user: RequireAdmin, document_id: int | None = None) -> TaskAccepted:
    """Enqueue a re-embed. `admin` only — this one spends money."""
    from src.worker.tasks.reindex_kb import reindex_kb_task

    task = await reindex_kb_task.kiq(document_id=document_id)
    scope = f"tài liệu #{document_id}" if document_id else "toàn bộ kho kiến thức"
    logger.info("kb_reindex_requested", extra={"document_id": document_id, "user_id": user.id})
    return TaskAccepted(task_id=task.task_id, message=f"Đã xếp hàng embed lại {scope}.")
