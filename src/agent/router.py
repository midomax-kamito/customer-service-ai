"""`POST /api/internal/chat` — run one turn and stream it back.

C3 — one code path. The widget (Phase 04) and the admin preview stream through
this same orchestrator with this same event contract, so a fix here is a fix
everywhere. The `enqueue`-then-`GET stream` design was dropped; a worker only
generates replies for channels that cannot stream at all (Meta, Phase 05).

Event contract (`token` | `tool` | `done` | `error`):

    event: token   data: {"delta": "Dạ "}
    event: tool    data: {"tool": "create_order"}
    event: done    data: {"message_id": 42, "latency_ms": 1873, "order_code": "DH-..."}
    event: error   data: {"message_id": 43, "handoff": true}

`GZipMiddleware` must never wrap this route: buffering to compress defeats
streaming, and time-to-first-token is the number this phase is measured on.

Auth is admin-only. The public widget gets its own signed-session route in
Phase 04 — this endpoint is for testing and for the preview screen.
"""

import json
import logging
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from src.agent import orchestrator
from src.auth.dependencies import RequireEditor, SessionDep
from src.config.resolver import get_config_or_default, get_config_version
from src.core.db import SessionFactory

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/internal", tags=["agent"])


class ChatRequest(BaseModel):
    conversation_id: uuid.UUID
    # Only the newest message. History is rebuilt server-side from `message`,
    # which is what stops a caller forging what the bot previously said.
    text: str = Field(min_length=1, max_length=4000)
    # Run against an unpublished draft — the Phase 04 preview screen's whole
    # reason for existing.
    config_version_id: int | None = None


@router.post("/chat")
async def chat(data: ChatRequest, session: SessionDep, _user: RequireEditor):
    conversation = await orchestrator.load_conversation(session, data.conversation_id)
    if conversation is None:
        return EventSourceResponse(
            _single_error("Không tìm thấy cuộc trò chuyện"), media_type="text/event-stream"
        )

    return EventSourceResponse(_stream(data), media_type="text/event-stream")


async def _single_error(message: str):
    yield {"event": orchestrator.EVENT_ERROR, "data": json.dumps({"message": message})}


async def _stream(data: ChatRequest):
    """Owns its own session.

    The request-scoped session closes when the handler returns, which for a
    streaming response is BEFORE the generator has produced anything. A turn
    writes messages, orders and usage rows, so it needs a session that outlives
    the handler.
    """
    async with SessionFactory() as session:
        try:
            if data.config_version_id is not None:
                config = await get_config_version(session, data.config_version_id)
            else:
                config = await get_config_or_default(session)

            conversation = await orchestrator.load_conversation(session, data.conversation_id)
            if conversation is None:
                yield {
                    "event": orchestrator.EVENT_ERROR,
                    "data": json.dumps({"message": "Không tìm thấy cuộc trò chuyện"}),
                }
                return

            async for event in orchestrator.handle_incoming_message(
                session,
                config,
                conversation,
                data.text,
                config_version_id=data.config_version_id,
            ):
                yield {"event": event.event, "data": json.dumps(event.data, ensure_ascii=False)}

            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception(
                "chat_stream_failed",
                extra={"conversation_id": str(data.conversation_id)},
            )
            yield {
                "event": orchestrator.EVENT_ERROR,
                "data": json.dumps({"message": "Hệ thống gặp lỗi khi xử lý"}),
            }
