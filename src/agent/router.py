"""`POST /api/internal/chat` — run one turn and stream it back.

C3 — one code path. The widget (`/api/widget/chat`) and this admin preview route
share `agent.chat_stream.stream_turn`, so they cannot drift: same orchestrator,
same event contract, same session lifetime.

Event contract (`token` | `tool` | `done` | `error`):

    event: token   data: {"delta": "Dạ "}
    event: tool    data: {"tool": "create_order"}
    event: done    data: {"message_id": 42, "latency_ms": 1873, "order_code": "DH-...",
                          "tokens_in": 1204, "tokens_out": 88, "cost_vnd": 163.2}
    event: error   data: {"message_id": 43, "handoff": true}

`GZipMiddleware` must never wrap this route: buffering to compress defeats
streaming, and time-to-first-token is the number this phase is measured on.

Auth is admin-only, and the cost figures on `done` are why: the public widget
route redacts them.
"""

import logging
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from src.agent import orchestrator
from src.agent.chat_stream import NOT_FOUND, single_error, stream_turn
from src.auth.dependencies import RequireEditor, SessionDep

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/internal", tags=["agent"])


class ChatRequest(BaseModel):
    conversation_id: uuid.UUID
    # Only the newest message. History is rebuilt server-side from `message`,
    # which is what stops a caller forging what the bot previously said.
    text: str = Field(min_length=1, max_length=4000)
    # Run against an unpublished draft — the preview screen's whole reason for
    # existing.
    config_version_id: int | None = None


@router.post("/chat")
async def chat(data: ChatRequest, session: SessionDep, _user: RequireEditor):
    conversation = await orchestrator.load_conversation(session, data.conversation_id)
    if conversation is None:
        return EventSourceResponse(single_error(NOT_FOUND), media_type="text/event-stream")

    return EventSourceResponse(
        stream_turn(
            data.conversation_id, data.text, config_version_id=data.config_version_id
        ),
        media_type="text/event-stream",
    )
