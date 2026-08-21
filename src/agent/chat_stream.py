"""The one SSE turn runner, shared by every streaming surface (C3).

`/api/internal/chat` (admin preview) and `/api/widget/chat` (real customers) run
the SAME function here. That is the whole point of C3: a fix to streaming, to
error handling or to session lifetime lands on both surfaces at once, and the
preview screen therefore shows what a customer would actually get.

The only permitted difference between surfaces is `redact`, which trims fields
off the `done` payload. The admin preview wants token counts and cost; a
customer must not be told what their question cost the shop.

Session lifetime is the subtle part: a request-scoped session closes when the
handler RETURNS, which for a streaming response is before the generator has
produced anything. A turn writes messages, orders and usage rows, so it opens
its own session and commits it here.
"""

import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable

from src.agent import orchestrator
from src.config.resolver import get_config_or_default, get_config_version
from src.core.db import SessionFactory

logger = logging.getLogger(__name__)

GENERIC_FAILURE = "Hệ thống gặp lỗi khi xử lý"
NOT_FOUND = "Không tìm thấy cuộc trò chuyện"


def sse(event: str, data: dict) -> dict:
    return {"event": event, "data": json.dumps(data, ensure_ascii=False)}


async def single_error(message: str) -> AsyncIterator[dict]:
    yield sse(orchestrator.EVENT_ERROR, {"message": message})


async def stream_turn(
    conversation_id: uuid.UUID,
    text: str,
    *,
    config_version_id: int | None = None,
    redact: Callable[[str, dict], dict] | None = None,
) -> AsyncIterator[dict]:
    """Run one turn and yield sse-starlette event dicts."""
    async with SessionFactory() as session:
        try:
            if config_version_id is not None:
                config = await get_config_version(session, config_version_id)
            else:
                config = await get_config_or_default(session)

            conversation = await orchestrator.load_conversation(session, conversation_id)
            if conversation is None:
                yield sse(orchestrator.EVENT_ERROR, {"message": NOT_FOUND})
                return

            async for event in orchestrator.handle_incoming_message(
                session, config, conversation, text, config_version_id=config_version_id
            ):
                data = redact(event.event, event.data) if redact else event.data
                yield sse(event.event, data)

            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception(
                "chat_stream_failed", extra={"conversation_id": str(conversation_id)}
            )
            yield sse(orchestrator.EVENT_ERROR, {"message": GENERIC_FAILURE})
