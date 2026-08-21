"""Tool: the model admitting it should stop.

Deliberately available to the model, not only to the keyword guard. The guard
catches "cho gặp nhân viên"; this catches the customer who is angry, or asking
something the shop has to answer, in words nobody put on a list.

Calling it ends the bot's involvement: `conversation.status` leaves `active`, so
the orchestrator's first guard refuses the next turn too.
"""

import logging

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from sqlalchemy import select

from src.agent.tools.deps import ToolDeps, fail, ok, tool_error
from src.channels.conversation_models import Conversation
from src.channels.handoff_models import TRIGGER_TOOL
from src.channels.handoff_service import set_handoff

logger = logging.getLogger(__name__)

# What the customer hears. Editable text belongs in config, but this one sentence
# is the fallback for when nothing is configured — silence would be worse.
DEFAULT_REASSURANCE = (
    "Dạ em chuyển cho bạn nhân viên phụ trách hỗ trợ mình ngay ạ, "
    "mình chờ xíu giúp em nha."
)


class HandoffInput(BaseModel):
    reason: str = Field(description="Vì sao cần người thật, viết ngắn gọn cho nhân viên đọc")


async def handoff_to_human(ctx: RunContext[ToolDeps], data: HandoffInput) -> dict:
    """Chuyển cuộc trò chuyện cho nhân viên khi bot không xử lý được."""
    deps = ctx.deps
    try:
        if deps.conversation_id is None:
            return fail("Không xác định được cuộc trò chuyện")

        conversation = await deps.session.scalar(
            select(Conversation).where(Conversation.id == deps.conversation_id)
        )
        if conversation is None:
            return fail("Không xác định được cuộc trò chuyện")

        await set_handoff(
            deps.session,
            conversation,
            reason=data.reason or "Bot yêu cầu chuyển người",
            triggered_by=TRIGGER_TOOL,
            config=deps.config,
        )
        deps.handoff_requested = True
        deps.handoff_reason = data.reason
        return ok(message=DEFAULT_REASSURANCE)
    except Exception as exc:  # noqa: BLE001
        return tool_error("handoff_to_human", exc, known=())
