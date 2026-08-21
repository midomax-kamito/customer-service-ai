"""Server-side state for the widget: which channel, which conversation, what history.

The rule that shapes this module: **the browser is not a source of truth.** It
holds a signed token and nothing else. Conversation identity, history and the
enabled/disabled state of the channel are all read here, from the database, on
every request.
"""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    STATUS_CLOSED,
    Conversation,
    Message,
)
from src.channels.models import CHANNEL_WEB, Channel
from src.core.errors import AppError
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

DEFAULT_WORKSPACE_ID = 1

# Statuses in which the widget stops sending and shows the handoff notice.
HANDOFF_STATUSES = ("handoff_pending", "handoff_human")


class WidgetUnavailable(AppError):
    """The web channel is missing or switched off.

    A 503 rather than a 404: the operator's own kill switch
    (`channel.is_enabled`) is how an incident is contained without a deploy, and
    the widget shows a polite notice instead of an error.
    """

    def __init__(self, message: str = "Kênh chat web đang tạm ngưng") -> None:
        super().__init__("widget_unavailable", message, 503)


async def get_web_channel(
    session: AsyncSession, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> Channel:
    channel = await session.scalar(
        select(Channel).where(
            Channel.workspace_id == workspace_id, Channel.type == CHANNEL_WEB
        ).order_by(Channel.id)
    )
    if channel is None or not channel.is_enabled:
        raise WidgetUnavailable()
    return channel


async def resume_or_create(
    session: AsyncSession,
    channel: Channel,
    conversation_id: uuid.UUID | None,
) -> tuple[Conversation, bool]:
    """Return (conversation, resumed).

    A token is only honoured when it names a conversation that still exists, is
    still on this channel and is not closed. Anything else quietly starts a new
    conversation — the customer sees a fresh chat, never an error.
    """
    if conversation_id is not None:
        existing = await session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.channel_id == channel.id,
                Conversation.status != STATUS_CLOSED,
            )
        )
        if existing is not None:
            return existing, True

    conversation = Conversation(
        id=uuid.uuid4(),
        workspace_id=channel.workspace_id,
        channel_id=channel.id,
        channel_type=channel.type,
        # A real customer surface: never sandbox, whatever the caller says.
        is_sandbox=False,
        last_message_at=utc_now(),
    )
    session.add(conversation)
    await session.flush()
    return conversation, False


async def load_history(
    session: AsyncSession, conversation: Conversation, turns: int
) -> list[dict]:
    """The last `turns` customer/bot messages, oldest first.

    Tool and system rows are excluded: they are internal reasoning, and a
    customer reading "reserve_stock failed" helps nobody.
    """
    if turns <= 0:
        return []

    rows = (
        (
            await session.execute(
                select(Message)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.role.in_((ROLE_USER, ROLE_ASSISTANT)),
                    Message.content.isnot(None),
                )
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(turns)
            )
        )
        .scalars()
        .all()
    )
    return [
        {"role": row.role, "content": row.content, "created_at": row.created_at.isoformat()}
        for row in reversed(rows)
    ]


def is_handed_off(conversation: Conversation) -> bool:
    return conversation.status in HANDOFF_STATUSES
