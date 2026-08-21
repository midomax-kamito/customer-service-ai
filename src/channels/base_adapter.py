"""The contract every inbound surface implements.

One interface, so the orchestrator never learns whether it is answering
Messenger, Instagram or something added later. Everything provider-shaped —
payload dialects, send endpoints, how a thread is handed to a human — is squeezed
into an adapter and stops there.

`NormalizedMessage` is the boundary object: after `parse`, no Meta vocabulary
(`mid`, `is_echo`, `messaging`) appears anywhere upstream.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import Conversation
from src.channels.models import Channel
from src.config.schemas import AgentConfig

# What kind of thing arrived. Only `message` and `postback` ever reach the agent;
# the rest exist so the parser can name what it dropped instead of silently
# discarding it.
KIND_MESSAGE = "message"
KIND_POSTBACK = "postback"
KIND_ECHO = "echo"
KIND_DELIVERY = "delivery"
KIND_READ = "read"
KIND_UNSUPPORTED = "unsupported"

ACTIONABLE_KINDS = frozenset({KIND_MESSAGE, KIND_POSTBACK})


class SendBlocked(RuntimeError):
    """Refusing to send, on purpose — not a transport failure.

    Raised when the 24h messaging window has closed and no permitted tag covers
    the message. Distinct from `SendFailed` because there is nothing to retry:
    the fix is a human, not a second attempt.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class SendFailed(RuntimeError):
    """The provider rejected or could not take the message.

    `retryable` is what the worker reads: an expired token or a policy refusal
    must not be hammered, a 429 or a 5xx should be.
    """

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        error_code: int | None = None,
        error_subcode: int | None = None,
    ) -> None:
        self.retryable = retryable
        self.error_code = error_code
        self.error_subcode = error_subcode
        super().__init__(message)


@dataclass(slots=True)
class NormalizedMessage:
    """One provider event, in this project's vocabulary."""

    kind: str
    channel_type: str
    # Page id / IG account id the event was addressed to — how the right
    # `channel` row is found. Never trusted for authorisation beyond that.
    recipient_id: str
    # The customer. Becomes `conversation.external_thread_id`.
    sender_id: str
    external_message_id: str = ""
    text: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    timestamp: datetime | None = None
    # Set when `kind == KIND_UNSUPPORTED`: "sticker", "audio", "video"...
    unsupported_type: str = ""

    @property
    def is_actionable(self) -> bool:
        return self.kind in ACTIONABLE_KINDS

    @property
    def dedup_key(self) -> str:
        """What `inbound_event.external_event_id` stores.

        Postbacks carry no `mid`, so they fall back to a composite that is still
        stable across Meta's retries of the same event.
        """
        if self.external_message_id:
            return self.external_message_id
        stamp = int(self.timestamp.timestamp()) if self.timestamp else 0
        return f"{self.kind}:{self.sender_id}:{stamp}"


@dataclass(slots=True)
class SendResult:
    external_message_id: str = ""
    recipient_id: str = ""


class ChannelAdapter(Protocol):
    """What a channel must be able to do.

    A Protocol rather than an ABC: adapters are looked up by channel type and
    constructed per send, so nothing needs a shared base class — only a shared
    shape.
    """

    channel_type: str

    async def send(
        self, conversation: Conversation, text: str, *, tag: str | None = None
    ) -> SendResult:
        """Deliver one text message. Raises `SendBlocked` or `SendFailed`."""
        ...

    async def typing_on(self, conversation: Conversation) -> None:
        """Best-effort presence hint. Never raises — a missing typing bubble is
        not worth failing a turn over."""
        ...

    async def handoff(
        self, session: AsyncSession, conversation: Conversation, *, reason: str
    ) -> str:
        """Transfer the thread to whoever answers humans.

        Returns a short result string recorded in `handoff_event.notify_result`.
        MUST NOT raise: the conversation is already flagged by the time this
        runs, and an API failure has to degrade to "bot stays quiet, staff answer
        in the provider inbox" rather than leaving the customer unattended.
        """
        ...

    async def take_back(self, conversation: Conversation) -> str:
        """Reclaim the thread when staff close the conversation."""
        ...


@dataclass(slots=True)
class AdapterContext:
    """Everything an adapter needs that is not the message itself."""

    channel: Channel
    config: AgentConfig
    access_token: str
