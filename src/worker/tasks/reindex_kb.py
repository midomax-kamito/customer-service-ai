"""Re-chunk and re-embed knowledge base documents.

Runs in the worker rather than in the request because a full pass makes one
provider call per batch and an operator pressing "embed lại" should not hold a
browser connection open for it. The admin screen shows the cost estimate first
(`/api/admin/kb/reindex-estimate`) and then polls the document list for chunk
counts.

`kb_service.reindex_document` already skips chunks whose text and model are
unchanged, so re-running this task is cheap and safe — which is the recovery
path for a dropped queue message (H8).
"""

import logging

from sqlalchemy import select

from src.catalog.embedding_models import KbDocument
from src.catalog.kb_service import reindex_document
from src.catalog.runtime import build_embedding_provider
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="reindex_kb")
async def reindex_kb_task(document_id: int | None = None) -> dict:
    """Embed one document, or every active document when no id is given."""
    async with SessionFactory() as session:
        config = await get_active_config(session)
        stmt = select(KbDocument).where(KbDocument.is_active.is_(True))
        if document_id is not None:
            # An explicit id also re-embeds an inactive document: an operator who
            # asked for THIS one meant it.
            stmt = select(KbDocument).where(KbDocument.id == document_id)

        documents = list((await session.execute(stmt)).scalars().all())
        provider = await build_embedding_provider(config)
        chunks = 0
        try:
            for document in documents:
                chunks += await reindex_document(session, provider, config, document)
            await session.commit()
        finally:
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()

    logger.info("kb_reindex_done", extra={"documents": len(documents), "chunks": chunks})
    return {"documents": len(documents), "chunks": chunks}
