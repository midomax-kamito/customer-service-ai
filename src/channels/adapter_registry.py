"""`channel.type` -> adapter.

One lookup table, so adding Zalo or TikTok later means writing an adapter and
adding a line here — not touching the orchestrator, the worker or the handoff
service.

Channels with no outbound API (the web widget, preview, scenario) resolve to
`None` rather than raising: the widget delivers its reply over SSE and has
nothing to send here, and callers must handle "no adapter" anyway for a channel
that was disabled mid-conversation.
"""

import logging

from src.channels.base_adapter import ChannelAdapter
from src.channels.meta.instagram_adapter import InstagramAdapter
from src.channels.meta.messenger_adapter import MessengerAdapter
from src.channels.models import CHANNEL_INSTAGRAM, CHANNEL_MESSENGER, Channel
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

_ADAPTERS = {
    CHANNEL_MESSENGER: MessengerAdapter,
    CHANNEL_INSTAGRAM: InstagramAdapter,
}


# Channel types the worker can actually send a reply on. Read by the recovery
# sweep, which must not keep requeueing web-widget messages it can never deliver.
OUTBOUND_CHANNEL_TYPES = frozenset(_ADAPTERS)


def supports_outbound(channel_type: str) -> bool:
    return channel_type in _ADAPTERS


def get_adapter(channel: Channel, config: AgentConfig) -> ChannelAdapter | None:
    """Build the adapter for a channel, or `None` if it has no outbound API."""
    factory = _ADAPTERS.get(channel.type)
    if factory is None:
        return None
    return factory(channel, config)
