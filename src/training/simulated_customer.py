"""The model that plays the customer in a scenario run.

Two reasons this is its own module rather than a few lines inside the runner:

* it is the half of a scenario that costs money on a DIFFERENT model
  (`training.scenario_model`, the cheap one) and is billed under
  `purpose='scenario'`, so the Runs screen can price a test separately from real
  traffic; and
* its instructions are a security boundary of their own. A simulated customer
  that starts inventing shop facts ("you told me it was 500k") turns every
  assertion into noise, so the persona is told, in the system prompt, that it
  knows nothing about the shop beyond what the bot has just said.

It has NO tools. The customer side of a conversation cannot create orders, and a
model that could would be testing the wrong thing.
"""

import logging

from pydantic_ai import Agent
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llm.gateway import build_chat_model, build_model_settings
from src.agent.llm.usage_recorder import TurnUsage, record_turn_usage
from src.config.schemas import AgentConfig
from src.training.assertions import ROLE_BOT, Turn
from src.usage.models import PURPOSE_SCENARIO

logger = logging.getLogger(__name__)

# How the simulated customer says "I got what I came for". A sentinel rather
# than an LLM judging the transcript: it costs nothing, it is deterministic, and
# it ends the run instead of paying for the remaining turns of small talk. The
# runner strips it before the sentence reaches the transcript, so an assertion
# never sees it.
END_MARKER = "[XONG]"

# Kept short deliberately: every extra sentence here is paid for on every turn of
# every scenario, and the persona from the scenario row is what should dominate.
BASE_INSTRUCTIONS = """Bạn đang ĐÓNG VAI một khách hàng nhắn tin cho shop.

Quy tắc:
- Trả lời ngắn như tin nhắn thật, tối đa 2 câu, không markdown.
- Chỉ nói với tư cách khách. KHÔNG đóng vai nhân viên, không tự trả lời thay shop.
- Bạn KHÔNG biết gì về sản phẩm, giá hay chính sách của shop ngoài những gì shop vừa nói.
  Tuyệt đối không bịa tên hàng, giá, hay chuyện đã trao đổi trước đó.
- Bám mục tiêu được giao. Đạt mục tiêu rồi thì nói một câu kết thúc ngắn và thêm
  {marker} vào cuối tin nhắn đó.
- Không nhắc tới việc bạn là AI hay đang chạy kịch bản."""
BASE_INSTRUCTIONS = BASE_INSTRUCTIONS.replace("{marker}", END_MARKER)


def split_end_marker(text: str) -> tuple[bool, str]:
    """(the customer is done, the sentence without the sentinel)."""
    if END_MARKER not in text:
        return False, text
    return True, text.replace(END_MARKER, "").strip()


# What the customer says first when a scenario has produced nothing yet. The
# model still writes turn one; this is only the nudge that starts it.
OPENING_NUDGE = "Bắt đầu cuộc trò chuyện bằng tin nhắn đầu tiên của khách."


def scenario_model_id(config: AgentConfig) -> str:
    """Cheapest priced model that is actually configured.

    Falls back through summary to chat rather than to a hardcoded name, so a
    config that only sets `llm.model` still runs scenarios.
    """
    return config.training.scenario_model or config.llm.summary_model or config.llm.model


def build_persona_instructions(persona_prompt: str, goal: str) -> str:
    parts = [BASE_INSTRUCTIONS, f"## Vai của bạn\n{persona_prompt.strip()}"]
    if goal.strip():
        parts.append(f"## Mục tiêu\n{goal.strip()}")
    return "\n\n".join(parts)


def transcript_prompt(transcript: list[Turn]) -> str:
    """The conversation so far, from the customer point of view.

    Passed as one prompt rather than as `message_history` because the roles are
    INVERTED here — the bot replies are what this model is answering, so they
    have to arrive as text it reads, not as its own past outputs.
    """
    if not transcript:
        return OPENING_NUDGE
    lines = [
        f"{'Shop' if turn.role == ROLE_BOT else 'Bạn'}: {turn.text}"
        for turn in transcript
        if turn.text
    ]
    return "\n".join(lines) + "\n\nBạn nhắn tiếp câu gì?"


async def next_customer_message(
    session: AsyncSession,
    config: AgentConfig,
    *,
    persona_prompt: str,
    goal: str,
    transcript: list[Turn],
    conversation_id=None,
    workspace_id: int = 1,
) -> tuple[str, TurnUsage]:
    """One customer sentence, plus what it cost.

    Usage is recorded even though no `channel_id` is passed: scenario spend must
    appear in the ledger (the Runs screen sums it) but must NOT move any channel
    daily counter, or a test sweep would eat the budget that keeps the bot
    answering real customers.
    """
    model_id = scenario_model_id(config)
    agent = Agent(
        model=build_chat_model(config, model_id=model_id),
        instructions=build_persona_instructions(persona_prompt, goal),
        model_settings=build_model_settings(
            config,
            max_output_tokens=config.training.scenario_max_output_tokens,
            temperature=config.training.scenario_temperature,
        ),
    )
    result = await agent.run(transcript_prompt(transcript))

    # `usage` is a PROPERTY on `AgentRunResult` in pydantic-ai 2.x, same as on
    # the streamed run the orchestrator uses.
    usage = TurnUsage.from_run_usage(result.usage, model_id)
    await record_turn_usage(
        session,
        config,
        usage,
        purpose=PURPOSE_SCENARIO,
        conversation_id=conversation_id,
        workspace_id=workspace_id,
        count_as_message=False,
    )
    return (result.output or "").strip(), usage
