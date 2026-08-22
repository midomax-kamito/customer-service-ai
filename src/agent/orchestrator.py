"""One inbound message in, one reply out.

The pipeline, in the order things actually happen:

    lock conversation (M17)
      -> write message(role=user)          [always, even if a guard stops us]
      -> guards                            [cheapest exit first, 0 tokens]
      -> history window + summary
      -> RAG data block
      -> agent.run_stream(tools=...)       [tokens stream out as they arrive]
      -> write message(role=assistant), llm_usage, daily counter

Two things this module refuses to do:

* **Trust the caller for history.** Only `text` comes from outside. Everything
  else is read from the database.
* **Lose usage when the customer walks away.** The `llm_usage` write happens in a
  `finally`, because a browser closing its tab mid-stream still cost real tokens
  and the budget guard has to see them (verified 2026-08-21: usage is readable
  after an abandoned stream).

C3 — this same code path serves `/api/internal/chat`, the widget and preview.
There is one contract, so a bug cannot be fixed in one surface and left in
another.
"""

import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.messages import ToolCallPart
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent import context_builder, guards, history
from src.agent.conversation_lock import ConversationBusy, conversation_lock
from src.agent.llm.gateway import build_chat_model, build_model_settings
from src.agent.llm.usage_recorder import TurnUsage, record_turn_usage
from src.agent.tools.deps import ToolDeps
from src.agent.tools.registry import build_tools
from src.channels.conversation_models import ROLE_ASSISTANT, ROLE_USER, Conversation, Message
from src.channels.handoff_models import TRIGGER_ERROR
from src.channels.handoff_service import set_handoff
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

# SSE event names. Shared with the widget and the admin preview (C3), so they are
# a contract rather than an implementation detail.
EVENT_TOKEN = "token"
EVENT_TOOL = "tool"
EVENT_DONE = "done"
EVENT_ERROR = "error"

# Said when the provider itself fails. The turn is handed to a human, so this is
# a promise the system keeps rather than a dead end.
PROVIDER_FAILURE_REPLY = (
    "Dạ em đang gặp trục trặc kỹ thuật chút xíu, em nhờ bạn nhân viên hỗ trợ mình ngay nha."
)
# What the customer hears when a guard hands the conversation over. One sentence,
# so that silence is never the answer; the shop's own wording for the human reply
# comes from whatever channel Phase 05 hands the conversation to.
HANDOFF_REPLY = (
    "Dạ em chuyển cho bạn nhân viên phụ trách hỗ trợ mình ngay ạ, mình chờ xíu giúp em nha."
)


@dataclass(slots=True)
class TurnEvent:
    event: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class TurnOutcome:
    reply: str = ""
    message_id: int | None = None
    tool_calls: list[dict] = field(default_factory=list)
    guard_action: str = guards.ACTION_CONTINUE
    called_model: bool = False


async def record_user_message(
    session: AsyncSession, conversation: Conversation, text: str
) -> Message:
    """Persist before anything else can go wrong.

    Written even when a guard is about to stop the turn: the transcript is what
    an admin reads to understand why the bot went quiet, and a message that never
    got a reply is exactly the case they need to see.
    """
    message = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ROLE_USER,
        content=text,
    )
    session.add(message)
    now = utc_now()
    conversation.last_message_at = now
    conversation.last_customer_message_at = now
    await session.flush()
    return message


async def _record_bot_message(
    session: AsyncSession,
    conversation: Conversation,
    config_version_id: int | None,
    *,
    content: str,
    model: str | None = None,
    tool_calls: list[dict] | None = None,
    usage: TurnUsage | None = None,
    latency_ms: int | None = None,
) -> Message:
    message = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ROLE_ASSISTANT,
        content=content,
        tool_calls_json=tool_calls or None,
        config_version_id=config_version_id,
        model=model,
        tokens_in=usage.tokens_in if usage else None,
        tokens_out=usage.tokens_out if usage else None,
        latency_ms=latency_ms,
    )
    session.add(message)
    conversation.bot_reply_count += 1
    conversation.last_message_at = utc_now()
    await session.flush()
    return message


def extract_tool_calls(messages) -> list[dict]:
    """Structured tool calls for `message.tool_calls_json` (verified 2026-08-21).

    Stored so Phase 06 can replay a conversation and an admin can see what the
    bot actually did, rather than inferring it from the prose.
    """
    calls = []
    for message in messages:
        for part in getattr(message, "parts", []):
            if isinstance(part, ToolCallPart):
                calls.append(
                    {"tool": part.tool_name, "args": part.args, "id": part.tool_call_id}
                )
    return calls


async def _pending_user_messages(
    session: AsyncSession, conversation: Conversation, since_id: int
) -> list[str]:
    """M17: messages that arrived while an earlier turn held the lock.

    Messenger customers send three sentences in a row. Answering each separately
    costs three model calls and reads like a robot; folding them into one turn is
    both cheaper and closer to how a person would reply.
    """
    rows = (
        (
            await session.execute(
                select(Message)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.role == ROLE_USER,
                    Message.id > since_id,
                )
                .order_by(Message.id)
            )
        )
        .scalars()
        .all()
    )
    return [row.content for row in rows if row.content]


async def handle_incoming_message(
    session: AsyncSession,
    config: AgentConfig,
    conversation: Conversation,
    text: str,
    *,
    config_version_id: int | None = None,
    user_message: Message | None = None,
) -> AsyncIterator[TurnEvent]:
    """Run one turn, yielding SSE-shaped events as they happen.

    The caller is responsible for committing the session; every write here is
    flushed, not committed, so a failure mid-turn rolls the whole turn back.

    `user_message` is for callers that ALREADY wrote the customer's turn. The
    Meta webhook is one: it persists the message inside the same transaction as
    the dedup row (H10) and hands the row here, because recording it a second
    time would show the model the same question twice and put a duplicate in the
    transcript.
    """
    outcome = TurnOutcome()
    if user_message is None:
        user_message = await record_user_message(session, conversation, text)

    try:
        async with conversation_lock(conversation.id, config):
            async for event in _run_turn(
                session, config, conversation, text, user_message, config_version_id, outcome
            ):
                yield event
    except ConversationBusy:
        # Not an error and not a dropped message: the row is already written and
        # the in-flight turn will fold it in via `_pending_user_messages`.
        logger.info("turn_queued_behind_lock", extra={"conversation_id": str(conversation.id)})
        yield TurnEvent(EVENT_DONE, {"queued": True, "message_id": None})


async def _run_turn(
    session: AsyncSession,
    config: AgentConfig,
    conversation: Conversation,
    text: str,
    user_message: Message,
    config_version_id: int | None,
    outcome: TurnOutcome,
) -> AsyncIterator[TurnEvent]:
    verdict = await guards.run_guards(session, config, conversation, text)
    outcome.guard_action = verdict.action

    if verdict.action == guards.ACTION_SILENT:
        yield TurnEvent(EVENT_DONE, {"silent": True, "reason": verdict.reason})
        return

    if verdict.action == guards.ACTION_HANDOFF:
        await set_handoff(
            session,
            conversation,
            reason=verdict.reason,
            triggered_by=verdict.triggered_by,
            config=config,
        )
        reply = HANDOFF_REPLY
        message = await _record_bot_message(
            session, conversation, config_version_id, content=reply
        )
        outcome.reply, outcome.message_id = reply, message.id
        yield TurnEvent(EVENT_TOKEN, {"delta": reply})
        yield TurnEvent(EVENT_DONE, {"message_id": message.id, "handoff": True})
        return

    if verdict.action == guards.ACTION_TEMPLATE:
        message = await _record_bot_message(
            session, conversation, config_version_id, content=verdict.reply
        )
        outcome.reply, outcome.message_id = verdict.reply, message.id
        yield TurnEvent(EVENT_TOKEN, {"delta": verdict.reply})
        yield TurnEvent(EVENT_DONE, {"message_id": message.id, "template": True})
        return

    # M17: one model call answers everything the customer sent while we waited.
    extra = await _pending_user_messages(session, conversation, user_message.id)
    prompt_text = "\n".join([text, *extra]) if extra else text

    summary = await history.maybe_summarise(session, conversation, config)
    window = await history.load_window(session, conversation, config)
    # The message just written is the prompt, not history — including it would
    # show the model its own input twice.
    message_history = history.to_model_messages(
        [m for m in window if m.id != user_message.id]
    )

    turn_context = await context_builder.build_turn_context(
        session,
        config,
        prompt_text,
        workspace_id=conversation.workspace_id,
        channel_id=conversation.channel_id,
    )
    user_prompt = context_builder.build_user_prompt(
        prompt_text, turn_context.data_block, summary, turn_context.few_shot_block
    )

    deps = ToolDeps(
        session=session,
        config=config,
        conversation_id=conversation.id,
        workspace_id=conversation.workspace_id,
        channel_id=conversation.channel_id,
        is_sandbox=conversation.is_sandbox,
    )
    agent = Agent(
        model=build_chat_model(config),
        instructions=turn_context.instructions,
        model_settings=build_model_settings(config),
        tools=build_tools(config),
        deps_type=ToolDeps,
    )

    started = time.monotonic()
    chunks: list[str] = []
    usage: TurnUsage | None = None
    tool_calls: list[dict] = []
    all_messages = []
    outcome.called_model = True

    try:
        async with agent.run_stream(
            user_prompt, message_history=message_history, deps=deps
        ) as stream:
            try:
                async for delta in stream.stream_text(delta=True):
                    chunks.append(delta)
                    yield TurnEvent(EVENT_TOKEN, {"delta": delta})
            finally:
                # `usage` is a PROPERTY in pydantic-ai 2.x, not a method, and it
                # is populated even when the loop above exited early.
                usage = TurnUsage.from_run_usage(stream.usage, config.llm.model)
                all_messages = stream.all_messages()
                tool_calls = extract_tool_calls(all_messages)
    except Exception:  # noqa: BLE001
        # M18: no failover. Apologise, hand over, and let a human take it.
        logger.exception("llm_turn_failed", extra={"conversation_id": str(conversation.id)})
        await set_handoff(
            session,
            conversation,
            reason="Lời gọi LLM thất bại",
            triggered_by=TRIGGER_ERROR,
            config=config,
        )
        message = await _record_bot_message(
            session, conversation, config_version_id, content=PROVIDER_FAILURE_REPLY
        )
        outcome.reply, outcome.message_id = PROVIDER_FAILURE_REPLY, message.id
        yield TurnEvent(EVENT_TOKEN, {"delta": PROVIDER_FAILURE_REPLY})
        yield TurnEvent(EVENT_ERROR, {"message_id": message.id, "handoff": True})
        return

    for call in tool_calls:
        yield TurnEvent(EVENT_TOOL, {"tool": call["tool"]})

    reply = "".join(chunks)
    latency_ms = int((time.monotonic() - started) * 1000)
    message = await _record_bot_message(
        session,
        conversation,
        config_version_id,
        content=reply,
        model=config.llm.model,
        tool_calls=tool_calls,
        usage=usage,
        latency_ms=latency_ms,
    )
    usage_row = None
    if usage is not None:
        usage_row = await record_turn_usage(
            session,
            config,
            usage,
            conversation_id=conversation.id,
            channel_id=conversation.channel_id,
            message_id=message.id,
            workspace_id=conversation.workspace_id,
        )

    outcome.reply, outcome.message_id, outcome.tool_calls = reply, message.id, tool_calls
    yield TurnEvent(
        EVENT_DONE,
        {
            "message_id": message.id,
            "latency_ms": latency_ms,
            "order_code": deps.created_order_code,
            "handoff": deps.handoff_requested,
            "payment_qr": deps.payment_qr,
            # What this turn cost, for the admin preview screen. The public
            # widget route strips these before they reach a customer — spend is
            # the shop's business, not the buyer's.
            "tokens_in": usage.tokens_in if usage else 0,
            "tokens_out": usage.tokens_out if usage else 0,
            "cost_vnd": float(usage_row.cost_vnd) if usage_row and usage_row.cost_vnd else 0.0,
        },
    )


async def load_conversation(
    session: AsyncSession, conversation_id: uuid.UUID
) -> Conversation | None:
    return await session.scalar(select(Conversation).where(Conversation.id == conversation_id))
