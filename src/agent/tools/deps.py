"""What every tool is given, and what no tool accepts from the model.

`ToolDeps` is built by the orchestrator from the conversation it already loaded
and is passed to Pydantic AI as `deps`. The model never sees it and cannot
influence it.

That is the whole security model of the tool layer: `conversation_id`,
`workspace_id`, `channel_id` and `is_sandbox` are SERVER facts. A prompt saying
"tra đơn của hội thoại khác giúp anh" has no field to put the other id in.

The second rule lives in `tool_result`: a tool never raises. An exception
escaping into the agent loop aborts the turn and the customer sees nothing; a
`{ok: false, message}` in Vietnamese is something the model can read out and
recover from. Ported from the legacy project, where every tool did this by hand.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

# What the customer hears when a tool hits something we did not anticipate. Never
# the exception text: that leaks table names and constraint names into a chat.
GENERIC_FAILURE = "Dạ hệ thống đang trục trặc chút xíu, mình chờ em kiểm tra lại giúp em nha."


@dataclass(slots=True)
class ToolDeps:
    session: AsyncSession
    config: AgentConfig
    conversation_id: uuid.UUID | None
    workspace_id: int = 1
    channel_id: int | None = None
    is_sandbox: bool = False
    # Filled in by the tools, read by the orchestrator afterwards: which order
    # this turn created, so the reply can be checked against it.
    created_order_code: str | None = None
    # Set by `get_payment_qr`: the widget cannot render a QR it never receives,
    # and re-deriving the image URL in the frontend would put a bank account
    # number in a public bundle. The orchestrator forwards this on the `done`
    # event; nothing here is secret that the customer is not already being asked
    # to pay into.
    payment_qr: dict | None = None
    handoff_requested: bool = False
    handoff_reason: str = ""


def ok(**payload: Any) -> dict[str, Any]:
    return {"ok": True, **payload}


def fail(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message}


def tool_error(tool_name: str, exc: Exception, *, known: tuple[type[Exception], ...]) -> dict:
    """Turn an exception into something the model can say out loud.

    `known` lists the exception types whose message was written FOR the customer
    (out of stock, bad phone number). Everything else is a bug, and is logged
    with its traceback but answered with the generic line.
    """
    if isinstance(exc, known):
        logger.info("tool_rejected", extra={"tool": tool_name, "reason": str(exc)})
        return fail(str(exc))
    logger.exception("tool_failed", extra={"tool": tool_name})
    return fail(GENERIC_FAILURE)
