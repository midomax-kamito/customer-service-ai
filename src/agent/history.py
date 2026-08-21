"""Rebuild the conversation from the database, and summarise the old tail.

The client never supplies history. It sends one message; everything the model is
shown comes from the `message` table. That closes the legacy hole where a caller
could POST a fabricated "the bot already agreed to 50% off" and have the model
believe it.

Two cost controls, both configured:

* `token_saving.history_window` — how many recent turns go in verbatim.
* `token_saving.summary_trigger_turns` — when the part BEYOND that window gets
  compressed into `conversation.summary_text` by the cheap summary model, so a
  long conversation stops growing linearly in price.
"""

import logging

from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llm.gateway import build_chat_model, build_model_settings, summary_model_id
from src.agent.llm.usage_recorder import TurnUsage, record_turn_usage
from src.channels.conversation_models import ROLE_ASSISTANT, ROLE_USER, Conversation, Message
from src.config.schemas import AgentConfig
from src.usage.models import PURPOSE_SUMMARY

logger = logging.getLogger(__name__)

SUMMARY_INSTRUCTIONS = (
    "Tóm tắt đoạn hội thoại bán hàng dưới đây trong tối đa 5 câu tiếng Việt. "
    "Giữ lại: khách cần gì, đã chốt sản phẩm nào, tên và số điện thoại nếu có, "
    "mã đơn nếu có. Bỏ hết câu xã giao. Chỉ viết tóm tắt, không thêm lời dẫn."
)


async def load_window(
    session: AsyncSession, conversation: Conversation, config: AgentConfig
) -> list[Message]:
    """The most recent N turns, oldest first.

    Fetched newest-first with a LIMIT and reversed in Python — ordering ascending
    and slicing the tail would read the whole conversation on every message.
    """
    limit = config.token_saving.history_window
    rows = (
        (
            await session.execute(
                select(Message)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.role.in_((ROLE_USER, ROLE_ASSISTANT)),
                )
                .order_by(Message.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return list(reversed(rows))


def to_model_messages(messages: list[Message]) -> list[ModelMessage]:
    """Database rows -> the `message_history` shape verified on 2026-08-21.

    Tool calls are NOT replayed. The transcript keeps them for auditing, but
    feeding a stale tool result back as fact is how a model ends up quoting an
    hour-old stock figure as current.
    """
    history: list[ModelMessage] = []
    for message in messages:
        if not message.content:
            continue
        if message.role == ROLE_USER:
            history.append(ModelRequest(parts=[UserPromptPart(content=message.content)]))
        else:
            history.append(ModelResponse(parts=[TextPart(content=message.content)]))
    return history


async def count_older_than_window(
    session: AsyncSession, conversation: Conversation, config: AgentConfig
) -> int:
    window = await load_window(session, conversation, config)
    oldest_kept = window[0].id if window else None
    stmt = select(Message.id).where(Message.conversation_id == conversation.id)
    if oldest_kept is not None:
        stmt = stmt.where(Message.id < oldest_kept)
    if conversation.summary_upto_message_id:
        stmt = stmt.where(Message.id > conversation.summary_upto_message_id)
    rows = (await session.execute(stmt)).scalars().all()
    return len(rows)


async def maybe_summarise(
    session: AsyncSession, conversation: Conversation, config: AgentConfig
) -> str | None:
    """Fold everything past the window into `summary_text`, if it is worth it.

    Returns the summary text in use (old or new), or None when there is nothing
    to summarise. Costs one call on the cheap summary model, recorded in
    `llm_usage` with `purpose='summary'` so the dashboard shows it separately.
    """
    if not config.token_saving.summary_enabled:
        return conversation.summary_text

    pending = await count_older_than_window(session, conversation, config)
    if pending < config.token_saving.summary_trigger_turns:
        return conversation.summary_text

    window = await load_window(session, conversation, config)
    oldest_kept = window[0].id if window else None
    stmt = (
        select(Message)
        .where(
            Message.conversation_id == conversation.id,
            Message.role.in_((ROLE_USER, ROLE_ASSISTANT)),
        )
        .order_by(Message.id)
    )
    if oldest_kept is not None:
        stmt = stmt.where(Message.id < oldest_kept)
    if conversation.summary_upto_message_id:
        stmt = stmt.where(Message.id > conversation.summary_upto_message_id)

    older = list((await session.execute(stmt)).scalars().all())
    if not older:
        return conversation.summary_text

    transcript_parts = []
    if conversation.summary_text:
        transcript_parts.append(f"[Tóm tắt trước đó] {conversation.summary_text}")
    transcript_parts += [
        f"{'Khách' if m.role == ROLE_USER else 'Shop'}: {m.content}" for m in older if m.content
    ]
    cap = config.token_saving.summary_max_input_chars
    transcript = "\n".join(transcript_parts)[-cap:]

    model_id = summary_model_id(config)
    agent = Agent(
        model=build_chat_model(config, model_id=model_id),
        instructions=SUMMARY_INSTRUCTIONS,
        model_settings=build_model_settings(config, max_output_tokens=512),
    )
    try:
        result = await agent.run(transcript)
    except Exception:  # noqa: BLE001
        # A failed summary must not fail the customer's turn: the window alone is
        # still a usable, if shorter, memory.
        logger.exception("summary_failed", extra={"conversation_id": str(conversation.id)})
        return conversation.summary_text

    conversation.summary_text = (result.output or "").strip() or conversation.summary_text
    conversation.summary_upto_message_id = older[-1].id

    await record_turn_usage(
        session,
        config,
        TurnUsage.from_run_usage(result.usage, model_id),
        purpose=PURPOSE_SUMMARY,
        conversation_id=conversation.id,
        channel_id=conversation.channel_id,
        workspace_id=conversation.workspace_id,
        count_as_message=False,
    )
    logger.info(
        "conversation_summarised",
        extra={"conversation_id": str(conversation.id), "folded": len(older)},
    )
    return conversation.summary_text
