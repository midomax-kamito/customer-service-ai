"""The 24-hour rule, enforced before anything reaches Meta.

Sending outside the standard messaging window without a permitted tag is a
POLICY violation, and the penalty is the app being restricted or disabled — not
an error code you retry. So the check happens here, on our side, and a refusal
is a normal outcome rather than an exception path.

VERIFIED 2026-08-21 (see
`plans/reports/verify-260821-1528-meta-graph-tags-conversation-routing.md`):
`CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE` and `POST_PURCHASE_UPDATE` have
returned error code 100 since 2026-04-27. The only surviving tag is
`HUMAN_AGENT` (7 days), and it covers a HUMAN writing the reply — not a bot.

That is why `channels.allowed_message_tags` defaults to empty: outside the
window the honest answer is "we cannot message this customer", and the work goes
to a person. Anything else would be the bot quietly breaking the shop's terms.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from src.channels.conversation_models import Conversation
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

# Meta's own name for the tag that permits a human agent to reply for 7 days.
TAG_HUMAN_AGENT = "HUMAN_AGENT"


@dataclass(frozen=True, slots=True)
class WindowVerdict:
    can_send: bool
    # The tag to attach, if one is needed and permitted. `None` inside the window.
    tag: str | None = None
    reason: str = ""


def hours_since_customer(conversation: Conversation) -> float | None:
    """Age of the customer's last message, in hours. `None` if they never wrote."""
    last = conversation.last_customer_message_at
    if last is None:
        return None
    return (utc_now() - last).total_seconds() / 3600.0


def can_send(
    conversation: Conversation, config: AgentConfig, *, requested_tag: str | None = None
) -> WindowVerdict:
    """May we send to this conversation right now, and under what tag?

    `requested_tag` lets a caller ask for a specific tag (a human agent replying
    late). It is still checked against `allowed_message_tags` — asking is not
    permission.
    """
    window_hours = config.channels.messaging_window_hours
    age = hours_since_customer(conversation)

    if age is None:
        # No inbound message on record. Everything this project sends is a REPLY,
        # so this means the conversation was created some other way and the
        # window was never opened.
        return WindowVerdict(False, reason="chưa có tin nhắn nào từ khách để mở cửa sổ 24h")

    if age < window_hours:
        return WindowVerdict(True)

    allowed = [t.strip().upper() for t in config.channels.allowed_message_tags if t.strip()]
    if not allowed:
        return WindowVerdict(
            False,
            reason=f"ngoài cửa sổ {window_hours}h ({age:.1f}h) và chưa cấu hình message tag nào",
        )

    tag = (requested_tag or allowed[0]).strip().upper()
    if tag not in allowed:
        return WindowVerdict(
            False,
            reason=f"tag '{tag}' không nằm trong channels.allowed_message_tags",
        )

    if tag == TAG_HUMAN_AGENT and age >= _human_agent_hours():
        return WindowVerdict(
            False, reason=f"quá hạn 7 ngày của tag {TAG_HUMAN_AGENT} ({age:.1f}h)"
        )

    return WindowVerdict(True, tag=tag, reason=f"ngoài cửa sổ, gửi kèm tag {tag}")


def _human_agent_hours() -> float:
    """7 days, expressed once.

    Not config: this is Meta's published limit for the tag, not the shop's
    choice. Loosening it would not make Meta accept the message — it would only
    make us send one we know will be rejected.
    """
    return timedelta(days=7).total_seconds() / 3600.0
