"""Compose the system prompt and the retrieved-data block for one turn.

H12 — **static first, dynamic last.** The system prompt, the hard rules and the
closing script are byte-identical on every turn of every conversation, so putting
them at the front gives Gemini's implicit cache a stable prefix to hit. Measured
2026-08-21: a repeated 30k-token prefix returned `cache_read_tokens=24546`, at a
tenth of the input price. Interleaving anything conversation-specific into that
region throws the discount away.

H6 — retrieved catalogue and knowledge-base text is UNTRUSTED and never joins the
instructions. It goes into the fenced block built by `catalog.product_context`,
below the rules, introduced as data.

Phase 06 adds a third block: approved few-shot examples. They sit in the DYNAMIC
half despite being "instructions-ish", because the k chosen examples change with
every customer sentence — putting them in `build_instructions` would break the
cache prefix for every turn of every conversation. Inside the dynamic half they
come before the catalogue, and they are the FIRST thing dropped when the two do
not both fit: an example teaches wording, the catalogue is what stops the bot
inventing a product.
"""

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from src.catalog.kb_service import search_kb
from src.catalog.product_context import format_kb_context, format_product_context
from src.catalog.runtime import build_embedding_provider
from src.catalog.search_service import search_similar_products
from src.config.schemas import AgentConfig
from src.training.few_shot_service import fit_examples, format_few_shot_block, select_relevant

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TurnContext:
    instructions: str
    data_block: str
    product_count: int
    few_shot_block: str = ""
    few_shot_count: int = 0


def build_instructions(config: AgentConfig) -> str:
    """The static half. Same bytes every turn — do not interpolate here.

    Anything that varies per conversation (the summary, the customer's name, the
    retrieved products) belongs in the user-facing part of the prompt instead;
    slipping it in here is what silently disables prompt caching.
    """
    persona = config.persona
    sections = [persona.system_prompt.strip()]

    if persona.hard_rules:
        rules = "\n".join(f"{i}. {rule}" for i, rule in enumerate(persona.hard_rules, start=1))
        sections.append(f"## Quy tắc bắt buộc\n{rules}")

    if persona.closing_script:
        steps = "\n".join(persona.closing_script)
        sections.append(f"## Các bước chốt đơn\n{steps}")

    sections.append(
        f"## Giới hạn\n- Tối đa {persona.max_sentences} câu mỗi lượt trả lời."
        + ("" if persona.allow_markdown else "\n- Không dùng markdown.")
    )
    return "\n\n".join(section for section in sections if section)


async def build_data_block(
    session: AsyncSession,
    config: AgentConfig,
    query: str,
    *,
    workspace_id: int = 1,
    channel_id: int | None = None,
    few_shot_out: list | None = None,
) -> tuple[str, int]:
    """Retrieve products (and KB snippets) for what the customer just said.

    Retrieval failure degrades to an empty block rather than failing the turn:
    the model still has its tools and can call `search_products` itself.
    """
    try:
        provider = await build_embedding_provider(config)
        # One embedding, two searches. The product search fills this in; the KB
        # search reuses it. Two calls for one sentence doubled both the latency
        # the customer waits through and the embedding line on the bill.
        query_vector: list = []
        hits = await search_similar_products(
            session,
            provider,
            config,
            query,
            workspace_id=workspace_id,
            channel_id=channel_id,
            vector_out=query_vector,
        )
        product_block = format_product_context(
            hits,
            max_chars=config.rag.max_context_chars,
            description_chars=config.embedding.description_chars,
        )

        kb_block = ""
        if config.rag.include_kb:
            chunks = await search_kb(
                session,
                provider,
                config,
                query,
                workspace_id=workspace_id,
                channel_id=channel_id,
                query_vector=query_vector[0] if query_vector else None,
            )
            kb_block = format_kb_context(chunks, max_chars=config.rag.kb_max_context_chars)

        block = "\n\n".join(part for part in (product_block, kb_block) if part)
    except Exception:  # noqa: BLE001
        logger.exception("rag_context_failed")
        return "", 0

    if few_shot_out is not None and config.training.few_shot_enabled:
        # Its OWN try, deliberately outside the one above. A failure in the
        # example lookup used to discard the catalogue block that had already
        # been built — sacrificing the one block that stops the bot inventing
        # products, to protect the one that only teaches wording.
        try:
            # Same vector, third use. The query was embedded once for the product
            # search; re-embedding it here would be a third round trip and a
            # third ledger row for one customer sentence.
            few_shot_out.extend(
                await select_relevant(
                    session,
                    provider,
                    config,
                    query,
                    workspace_id=workspace_id,
                    query_vector=query_vector[0] if query_vector else None,
                )
            )
        except Exception:  # noqa: BLE001
            logger.exception("few_shot_lookup_failed")
    return block, len(hits)


def build_user_prompt(
    text: str, data_block: str, summary: str | None, few_shot_block: str = ""
) -> str:
    """The dynamic half, in cache-friendliest order: least volatile first.

    Summary changes rarely, the data block changes per turn, the customer's
    sentence changes always — so the customer's sentence goes last. The example
    block sits above the data block so the model reads "answer like this" before
    it reads the untrusted material it must answer about.
    """
    parts = []
    if summary:
        parts.append(f"Tóm tắt cuộc trò chuyện trước đó: {summary}")
    if few_shot_block:
        parts.append(few_shot_block)
    if data_block:
        parts.append(data_block)
    parts.append(f"Khách nhắn: {text}")
    return "\n\n".join(parts)


async def build_turn_context(
    session: AsyncSession,
    config: AgentConfig,
    query: str,
    *,
    workspace_id: int = 1,
    channel_id: int | None = None,
) -> TurnContext:
    examples: list = []
    block, count = await build_data_block(
        session,
        config,
        query,
        workspace_id=workspace_id,
        channel_id=channel_id,
        few_shot_out=examples,
    )
    # What is left of the WHOLE retrieval budget after the data block has taken
    # its share, capped by the examples' own ceiling. Examples yield first, which
    # is the intended order of sacrifice — the catalogue is what stops the bot
    # inventing products.
    #
    # The ceiling is products + KB, not `rag.max_context_chars` alone: those are
    # two separately-capped blocks (6000 + 3000 by default) and subtracting their
    # combined length from the product cap alone made `room` zero on any ordinary
    # turn, silently disabling few-shot in production while the tests — with a
    # three-product catalogue — kept passing.
    retrieval_ceiling = config.rag.max_context_chars + (
        config.rag.kb_max_context_chars if config.rag.include_kb else 0
    )
    room = min(config.training.few_shot_max_chars, max(0, retrieval_ceiling - len(block)))
    chosen = fit_examples(examples, room)
    if examples and not chosen:
        # Otherwise this failure is invisible: the operator armed an example,
        # the bot ignores it, and nothing anywhere says why.
        logger.warning(
            "few_shot_dropped_no_room",
            extra={"selected": len(examples), "room": room, "data_block_chars": len(block)},
        )
    return TurnContext(
        instructions=build_instructions(config),
        data_block=block,
        product_count=count,
        few_shot_block=format_few_shot_block(chosen),
        few_shot_count=len(chosen),
    )
