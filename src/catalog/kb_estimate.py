"""What a re-embed will cost, before anyone presses the button.

Re-embedding the whole knowledge base is the one admin action that spends money
with a single click, so the screen shows a token count and a VND figure first.
The estimate uses the SAME chunker the real pass uses, so it cannot quietly
disagree with the bill.

The number is an estimate and is labelled as one: `estimate_tokens` is a
character heuristic, not the provider's tokeniser. It is right to within the
order of magnitude that makes "this costs 200đ" versus "this costs 200.000đ" a
decision an operator can make.
"""

from dataclasses import dataclass
from decimal import Decimal

from src.catalog.embedding_models import KbDocument
from src.catalog.embedding_text import chunk_text, estimate_tokens
from src.config.schemas import AgentConfig
from src.usage.service import embedding_cost_usd


@dataclass(frozen=True, slots=True)
class ReindexEstimate:
    documents: int
    chunks: int
    tokens: int
    cost_usd: Decimal
    cost_vnd: Decimal


def estimate_reindex(documents: list[KbDocument], config: AgentConfig) -> ReindexEstimate:
    """Cost of re-embedding these documents from scratch.

    Deliberately assumes NOTHING is reused. A `force` re-embed pays for every
    chunk, and quoting the cheaper incremental figure would understate exactly
    the case the confirmation dialog exists for.
    """
    chunks = 0
    tokens = 0
    for document in documents:
        pieces = chunk_text(
            document.raw_text, config.rag.kb_chunk_chars, config.rag.kb_chunk_overlap_chars
        )
        chunks += len(pieces)
        tokens += sum(estimate_tokens(piece) for piece in pieces)

    cost_usd = embedding_cost_usd(tokens, config.pricing.embedding_per_1m_usd)
    return ReindexEstimate(
        documents=len(documents),
        chunks=chunks,
        tokens=tokens,
        cost_usd=cost_usd,
        cost_vnd=cost_usd * Decimal(str(config.pricing.usd_to_vnd)),
    )
