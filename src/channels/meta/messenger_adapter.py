"""Facebook Messenger.

Verified 2026-08-21: the Handover Protocol is still supported for Messenger, so
this is the channel that can genuinely transfer a thread. `pass_thread_control`
hands ownership to the Page Inbox app, staff answer inside Meta Business Suite,
and `take_thread_control` takes it back when they close the conversation.

The target app id is config (`handoff.messenger_takeover_app_id`) because the
widely-circulated Page Inbox id could not be confirmed in Meta's own reference —
the admin screen reads `GET /me/secondary_receivers` to find the real one.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import Conversation
from src.channels.meta.adapter_base import RESULT_NOTIFY_ONLY, MetaAdapterBase
from src.channels.models import CHANNEL_MESSENGER
from src.config.channel_sections import HANDOFF_HANDOVER_PROTOCOL

logger = logging.getLogger(__name__)


class MessengerAdapter(MetaAdapterBase):
    channel_type = CHANNEL_MESSENGER

    async def handoff(
        self, session: AsyncSession, conversation: Conversation, *, reason: str
    ) -> str:
        if self.config.handoff.messenger_mechanism != HANDOFF_HANDOVER_PROTOCOL:
            return RESULT_NOTIFY_ONLY
        return await self._transfer(
            conversation,
            target_app_id=self.config.handoff.messenger_takeover_app_id,
            reason=reason,
        )

    async def take_back(self, conversation: Conversation) -> str:
        if self.config.handoff.messenger_mechanism != HANDOFF_HANDOVER_PROTOCOL:
            # Nothing was ever passed, so there is nothing to reclaim — saying so
            # is more useful than a no-op that looks like success.
            return RESULT_NOTIFY_ONLY
        return await self._take_back(conversation)
