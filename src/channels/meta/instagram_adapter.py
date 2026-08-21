"""Instagram DM.

Sending is identical to Messenger. Handing a thread to a human is not.

Verified 2026-08-21: Meta retired the Handover Protocol for new Instagram apps
and replaced it with **Conversation Routing**, and the migration is one-way —
an account moved to Routing cannot go back. The extra scope Routing needs could
not be confirmed from Meta's own documentation (their Instagram handover pages
returned 404 and 500), so this adapter ships BOTH acceptance tiers and lets
config pick:

* `notify_only` (default, tier B) — bot goes quiet, conversation is flagged, CSKH
  is notified and answers in Business Suite. No API call, nothing to be refused.
* `conversation_routing` (tier A) — additionally passes thread control.

Tier A failing does not fail the handoff: it degrades to tier B and records why.
That is the difference between "the shop's staff answer a bit less smoothly" and
"the customer is talking to a bot that has gone permanently silent".
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import Conversation
from src.channels.meta.adapter_base import RESULT_NOTIFY_ONLY, MetaAdapterBase
from src.channels.models import CHANNEL_INSTAGRAM
from src.config.channel_sections import HANDOFF_CONVERSATION_ROUTING

logger = logging.getLogger(__name__)


class InstagramAdapter(MetaAdapterBase):
    channel_type = CHANNEL_INSTAGRAM

    @property
    def graph_base(self) -> str:
        """Separate knob: an IG account linked to a Page is served from
        graph.facebook.com, an Instagram-Login app from graph.instagram.com."""
        return self.config.channels.instagram_graph_base

    async def handoff(
        self, session: AsyncSession, conversation: Conversation, *, reason: str
    ) -> str:
        if self.config.handoff.instagram_mechanism != HANDOFF_CONVERSATION_ROUTING:
            return RESULT_NOTIFY_ONLY
        # Routing assigns ownership by connected app, the same primitive the
        # thread-control endpoints expose; the takeover app id is shared config.
        return await self._transfer(
            conversation,
            target_app_id=self.config.handoff.messenger_takeover_app_id,
            reason=reason,
        )

    async def take_back(self, conversation: Conversation) -> str:
        if self.config.handoff.instagram_mechanism != HANDOFF_CONVERSATION_ROUTING:
            return RESULT_NOTIFY_ONLY
        return await self._take_back(conversation)
