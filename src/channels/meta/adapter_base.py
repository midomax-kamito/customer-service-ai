"""Everything Messenger and Instagram do the same way.

The two channels share a webhook, a payload shape and the Send API. What they do
NOT share is how a thread reaches a human — Messenger still has the Handover
Protocol, Instagram needs Conversation Routing — so `handoff()` and `take_back()`
are left abstract and the subclasses answer them.

The credential blob in `channel.credentials_encrypted` is the page/IG access
token, stored as a single opaque string. One secret, one column: adding a JSON
envelope would buy nothing today and would need a migration to change later
anyway.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.base_adapter import SendBlocked, SendFailed, SendResult
from src.channels.conversation_models import Conversation
from src.channels.meta import messaging_window
from src.channels.meta.send_api import MetaSendApi
from src.channels.models import Channel
from src.config.schemas import AgentConfig
from src.core.crypto import decrypt

logger = logging.getLogger(__name__)

SENDER_ACTION_TYPING_ON = "typing_on"

# What `handoff()` reports back into `handoff_event.notify_result`.
RESULT_NOTIFY_ONLY = "notify_only"
RESULT_TRANSFERRED = "thread_transferred"


class MetaAdapterBase:
    """Shared Send API behaviour. Subclasses pick the host and the handoff call."""

    channel_type = ""

    def __init__(self, channel: Channel, config: AgentConfig) -> None:
        self.channel = channel
        self.config = config

    # -- overridable ------------------------------------------------------

    @property
    def graph_base(self) -> str:
        return self.config.channels.meta_graph_base

    async def handoff(
        self, session: AsyncSession, conversation: Conversation, *, reason: str
    ) -> str:
        raise NotImplementedError

    async def take_back(self, conversation: Conversation) -> str:
        raise NotImplementedError

    # -- shared -----------------------------------------------------------

    def _access_token(self) -> str:
        if not self.channel.credentials_encrypted:
            raise SendFailed(
                f"Kênh '{self.channel.name}' chưa có access token", retryable=False
            )
        return decrypt(self.channel.credentials_encrypted)

    def api(self) -> MetaSendApi:
        return MetaSendApi(
            config=self.config,
            access_token=self._access_token(),
            page_id=self.channel.external_id or "me",
            base_url=self.graph_base,
        )

    @staticmethod
    def _thread_id(conversation: Conversation) -> str:
        thread = conversation.external_thread_id
        if not thread:
            raise SendFailed("Hội thoại không có external_thread_id", retryable=False)
        return thread

    async def send(
        self, conversation: Conversation, text: str, *, tag: str | None = None
    ) -> SendResult:
        """Deliver one reply, after checking we are allowed to."""
        verdict = messaging_window.can_send(conversation, self.config, requested_tag=tag)
        if not verdict.can_send:
            # Not an error in the logs: this is the guard doing its job.
            logger.warning(
                "meta_send_blocked",
                extra={
                    "conversation_id": str(conversation.id),
                    "channel_type": self.channel_type,
                    "reason": verdict.reason,
                },
            )
            raise SendBlocked(verdict.reason)

        recipient = self._thread_id(conversation)
        async with self.api() as api:
            response = await api.send_text(recipient, text, tag=verdict.tag)
        return SendResult(
            external_message_id=str(response.get("message_id") or ""),
            recipient_id=str(response.get("recipient_id") or recipient),
        )

    async def typing_on(self, conversation: Conversation) -> None:
        """Best effort. A missing typing bubble is never worth failing a turn."""
        if not self.config.channels.typing_indicator_enabled:
            return
        # `sender_action` goes through the same `/messages` endpoint and is
        # subject to the same 24h rule. Skipping it outside the window is not
        # just tidiness: it is one fewer refused call against an account whose
        # standing with Meta is the thing this module exists to protect.
        if not messaging_window.can_send(conversation, self.config).can_send:
            return
        try:
            async with self.api() as api:
                await api.sender_action(
                    self._thread_id(conversation), SENDER_ACTION_TYPING_ON
                )
        except Exception as exc:  # noqa: BLE001
            logger.info("meta_typing_failed", extra={"error": str(exc)})

    async def _transfer(
        self, conversation: Conversation, *, target_app_id: str, reason: str
    ) -> str:
        """`pass_thread_control`, wrapped so a failure degrades instead of raising.

        The conversation is ALREADY flagged `handoff_human` by the time this
        runs. If Meta refuses, the correct outcome is tier B — bot stays quiet,
        staff answer in Business Suite — not an exception that leaves the
        customer waiting on a bot that will never speak again.
        """
        metadata = self.config.handoff.takeover_metadata_template.format(reason=reason)[:1000]
        try:
            async with self.api() as api:
                await api.pass_thread_control(
                    self._thread_id(conversation), target_app_id, metadata
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "meta_handoff_transfer_failed",
                extra={
                    "conversation_id": str(conversation.id),
                    "channel_type": self.channel_type,
                    "error": str(exc),
                },
            )
            return f"transfer_failed:{type(exc).__name__}"
        return RESULT_TRANSFERRED

    async def _take_back(self, conversation: Conversation) -> str:
        try:
            async with self.api() as api:
                await api.take_thread_control(self._thread_id(conversation))
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "meta_take_back_failed",
                extra={"conversation_id": str(conversation.id), "error": str(exc)},
            )
            return f"take_back_failed:{type(exc).__name__}"
        return "thread_reclaimed"
