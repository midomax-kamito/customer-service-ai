"""Knowledge base: shop policies, FAQs, size charts.

Chunks are rebuilt wholesale whenever a document's text changes. Diffing chunk
boundaries would save a few embeddings on a rare operation, at the cost of an
index that can silently drift out of sync with its document — a bad trade for
documents that are edited by hand a few times a month.

The same `text_hash` skip as products applies, so re-saving a document without
editing it costs nothing.

Everything retrieved here is untrusted text and reaches the prompt only through
`product_context.format_kb_context` (H6).
"""

import logging

from sqlalchemy import bindparam, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llm.embedding_provider import EmbeddingProvider
from src.catalog.embedding_models import KbChunk, KbDocument
from src.catalog.embedding_text import chunk_text, estimate_tokens, text_hash
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now
from src.usage.service import record_embedding_usage

logger = logging.getLogger(__name__)


async def reindex_document(
    session: AsyncSession,
    provider: EmbeddingProvider,
    config: AgentConfig,
    document: KbDocument,
    *,
    workspace_id: int = 1,
) -> int:
    """Re-chunk and re-embed one document. Returns the number of chunks written.

    Existing chunks whose text and model are unchanged keep their vector, so a
    document edited at the end does not pay to re-embed its beginning.
    """
    pieces = chunk_text(
        document.raw_text, config.rag.kb_chunk_chars, config.rag.kb_chunk_overlap_chars
    )
    model, dim = config.embedding.model, config.embedding.dim

    existing = {
        row.chunk_index: row
        for row in (
            await session.execute(select(KbChunk).where(KbChunk.kb_document_id == document.id))
        )
        .scalars()
        .all()
    }

    # Drop chunks beyond the new end before writing, so a shortened document does
    # not keep answering from text that no longer exists.
    stale_indexes = [index for index in existing if index >= len(pieces)]
    if stale_indexes:
        await session.execute(
            delete(KbChunk).where(
                KbChunk.kb_document_id == document.id, KbChunk.chunk_index.in_(stale_indexes)
            )
        )

    pending: list[tuple[int, str, str]] = []
    for index, content in enumerate(pieces):
        digest = text_hash(content, model, dim)
        row = existing.get(index)
        if row is not None and row.text_hash == digest:
            continue
        pending.append((index, content, digest))

    batch_size = config.embedding.batch_size
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        result = await provider.embed(
            [content for _, content, _ in batch], config.embedding.task_type_document
        )
        for (index, content, digest), vector in zip(batch, result.vectors, strict=True):
            row = existing.get(index)
            if row is None:
                row = KbChunk(kb_document_id=document.id, chunk_index=index)
                session.add(row)
            row.content = content
            row.token_estimate = estimate_tokens(content)
            row.model = model
            row.dim = dim
            row.embedding = vector
            row.text_hash = digest
            row.embedded_at = utc_now()
        await record_embedding_usage(
            session,
            config,
            model=result.model,
            tokens_in=result.tokens_in,
            workspace_id=workspace_id,
        )

    await session.flush()
    logger.info(
        "kb_document_reindexed",
        extra={"document_id": document.id, "chunks": len(pieces), "embedded": len(pending)},
    )
    return len(pieces)


async def search_kb(
    session: AsyncSession,
    provider: EmbeddingProvider,
    config: AgentConfig,
    query: str,
    *,
    top_k: int | None = None,
    workspace_id: int = 1,
    channel_id: int | None = None,
    query_vector: list[float] | None = None,
) -> list[str]:
    """Most relevant chunks of the ACTIVE documents, best first.

    `query_vector` lets a caller that has ALREADY embedded this exact string hand
    the vector over. The agent turn searches products and the knowledge base with
    the same customer sentence, and embedding it twice cost two round trips and
    two ledger rows for one question. Measured 2026-08-21.
    """
    limit = top_k if top_k is not None else config.rag.kb_top_k
    if limit <= 0 or not config.rag.include_kb:
        return []

    if query_vector is None:
        result = await provider.embed([query], config.embedding.task_type_query)
        await record_embedding_usage(
            session,
            config,
            model=result.model,
            tokens_in=result.tokens_in,
            workspace_id=workspace_id,
            channel_id=channel_id,
        )
        query_vector = result.vectors[0]

    distance = KbChunk.embedding.cosine_distance(
        bindparam("kb_query_vector", value=query_vector)
    )
    stmt = (
        select(KbChunk.content)
        .join(KbDocument, KbDocument.id == KbChunk.kb_document_id)
        .where(
            KbDocument.workspace_id == workspace_id,
            KbDocument.is_active.is_(True),
            (1 - distance) >= config.rag.min_similarity,
        )
        .order_by(distance)
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())
