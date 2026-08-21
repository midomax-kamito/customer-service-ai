"""Answer one message that arrived over a provider channel.

The webhook already did the fast, must-not-fail part: it wrote the message and
returned 200 to Meta. Everything expensive happens here, off the request path —
the model call, the tools, the send.

Three behaviours worth naming:

* **Unsupported media never reaches the model.** A sticker or a voice note gets a
  template line from config. Paying an LLM to be told "I cannot read this" is
  pure waste, and it is the kind of waste that scales with traffic.
* **The user message is NOT rewritten.** It was persisted inside the ingest
  transaction, and the row is handed to the orchestrator so the transcript keeps
  one copy and the model sees the question once.
* **A blocked send is a handoff, not a retry.** Outside the 24h window there is
  nothing to retry — the fix is a person. See `messaging_window`.
* **Nothing is sent on a conversation a human owns.** The orchestrator enforces
  that through guard 1, but the template and typing paths do not go through the
  orchestrator, so the check is repeated here. Getting this wrong means the bot
  replying on top of a staff member in the same Business Suite thread.
"""

import logging
import uuid

from src.agent import orchestrator
from src.channels.adapter_registry import get_adapter
from src.channels.conversation_models import (
    ROLE_ASSISTANT,
    STATUS_ACTIVE,
    Conversation,
    Message,
)
from src.channels.models import Channel
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.worker.broker import broker
from src.worker.tasks.outbound_delivery import send_reply

logger = logging.getLogger(__name__)


@broker.task(task_name="process_inbound_message")
async def process_inbound_message(
    conversation_id: str, message_id: int, is_unsupported: bool = False
) -> dict:
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, uuid.UUID(conversation_id))
        if conversation is None:
            return {"skipped": "conversation_missing"}

        user_message = await session.get(Message, message_id)
        if user_message is None:
            return {"skipped": "message_missing"}

        config = await get_active_config(session, conversation.workspace_id)
        channel = await session.get(Channel, conversation.channel_id)
        if channel is None or not channel.is_enabled:
            return {"skipped": "channel_unavailable"}

        adapter = get_adapter(channel, config)
        if adapter is None:
            return {"skipped": "no_adapter"}

        # Guard 1, repeated. The paths below either skip the orchestrator
        # entirely (template replies) or run before it (typing), so neither is
        # covered by `run_guards`. A sticker arriving while CSKH is answering
        # must not produce a bot reply over the top of them.
        if conversation.status != STATUS_ACTIVE:
            logger.info(
                "inbound_skipped_not_active",
                extra={"conversation_id": conversation_id, "status": conversation.status},
            )
            return {"skipped": "conversation_not_active"}

        # Plan step 15. Two shapes of "do not spend a model call on this":
        # media we cannot read, and a message so long it would blow the prompt
        # budget on one turn. Both answer from config.
        template = _template_reply(config, user_message, is_unsupported)
        if template:
            reply = template
            await _record_reply(session, conversation, reply)
            await session.commit()
            sent = await send_reply(session, adapter, conversation, reply, config)
            return {"conversation_id": conversation_id, "template": True, "sent": sent}

        await adapter.typing_on(conversation)
        reply = await _run_turn(session, config, conversation, user_message)
        await session.commit()

        if not reply:
            # A guard chose silence (a human already owns this chat, or the
            # budget ran out and the policy is `block`). Nothing to deliver.
            return {"conversation_id": conversation_id, "silent": True}

        sent = await send_reply(session, adapter, conversation, reply, config)

    return {"conversation_id": conversation_id, "sent": sent}


def _template_reply(config, user_message: Message, is_unsupported: bool) -> str:
    """The canned answer for this message, or "" to let the model handle it."""
    if is_unsupported:
        return config.channels.unsupported_message_reply
    if len(user_message.content or "") > config.limits.max_message_chars:
        # Truncating and answering anyway would answer a question the customer
        # did not finish asking; asking them to split it is honest and free.
        return config.channels.too_long_message_reply
    return ""


async def _run_turn(session, config, conversation, user_message) -> str:
    """Drive the orchestrator to completion and collect the reply text.

    C3: the same `handle_incoming_message` the widget and the admin preview use.
    A channel does not get its own agent behaviour — only its own transport.
    """
    chunks: list[str] = []
    async for event in orchestrator.handle_incoming_message(
        session,
        config,
        conversation,
        user_message.content or "",
        user_message=user_message,
    ):
        if event.event == orchestrator.EVENT_TOKEN:
            chunks.append(str(event.data.get("delta") or ""))
    return "".join(chunks).strip()


async def _record_reply(session, conversation, text: str) -> Message:
    """Template replies still belong in the transcript."""
    message = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ROLE_ASSISTANT,
        content=text,
    )
    session.add(message)
    conversation.bot_reply_count += 1
    conversation.last_message_at = utc_now()
    await session.flush()
    return message
