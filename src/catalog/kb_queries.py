"""Small reads the knowledge base router does more than once."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.embedding_models import KbChunk, KbDocument
from src.core.errors import NotFoundError

DEFAULT_WORKSPACE_ID = 1


async def chunk_counts(session: AsyncSession, document_ids: list[int]) -> dict[int, int]:
    """Chunks per document in ONE query.

    The list page shows this per row, and a per-row query would turn a page of
    fifty documents into fifty round trips.
    """
    if not document_ids:
        return {}
    rows = await session.execute(
        select(KbChunk.kb_document_id, func.count())
        .where(KbChunk.kb_document_id.in_(document_ids))
        .group_by(KbChunk.kb_document_id)
    )
    return {document_id: count for document_id, count in rows.all()}


async def load_document(
    session: AsyncSession, document_id: int, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> KbDocument:
    """Fetch one document, scoped to the workspace.

    A row belonging to another workspace answers 404 rather than 403: telling a
    caller that an id exists but is not theirs is information they did not have.
    """
    document = await session.get(KbDocument, document_id)
    if document is None or document.workspace_id != workspace_id:
        raise NotFoundError("Không tìm thấy tài liệu")
    return document
