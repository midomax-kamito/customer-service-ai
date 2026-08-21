"""The 24-hour messaging window.

This is the highest-consequence check in Phase 05. Getting it wrong does not
produce a bug report — it produces a restricted or disabled Meta app, and the
shop loses Messenger entirely. So the tests below are about REFUSING to send, and
the default they assert is "no tag is permitted", which follows from the
2026-04-27 retirement of every tag this project could otherwise have used.
"""

from datetime import timedelta

from src.channels.conversation_models import Conversation
from src.channels.meta.messaging_window import TAG_HUMAN_AGENT, can_send
from src.core.time_utils import utc_now
from tests.factories import build_config


def _conversation(hours_ago: float | None) -> Conversation:
    conversation = Conversation(channel_id=1, channel_type="messenger", workspace_id=1)
    conversation.last_customer_message_at = (
        None if hours_ago is None else utc_now() - timedelta(hours=hours_ago)
    )
    return conversation


def test_inside_the_window_sends_without_a_tag():
    verdict = can_send(_conversation(2), build_config())

    assert verdict.can_send
    assert verdict.tag is None


def test_just_inside_the_boundary_still_sends():
    verdict = can_send(_conversation(23.9), build_config())
    assert verdict.can_send


def test_just_outside_the_boundary_refuses():
    verdict = can_send(_conversation(24.1), build_config())

    assert not verdict.can_send
    assert "24" in verdict.reason


def test_outside_the_window_refuses_by_default():
    """No tag configured is the DEFAULT, and the default must be a refusal.

    Verified 2026-08-21: ACCOUNT_UPDATE / POST_PURCHASE_UPDATE /
    CONFIRMED_EVENT_UPDATE all return error 100 since 2026-04-27, so there is no
    tag this project can use for a bot-written message.
    """
    config = build_config()
    assert config.channels.allowed_message_tags == []

    verdict = can_send(_conversation(48), config)

    assert not verdict.can_send
    assert "message tag" in verdict.reason


def test_a_configured_tag_is_used_outside_the_window():
    config = build_config(**{"channels.allowed_message_tags": [TAG_HUMAN_AGENT]})

    verdict = can_send(_conversation(30), config)

    assert verdict.can_send
    assert verdict.tag == TAG_HUMAN_AGENT


def test_a_tag_that_is_not_configured_is_refused_even_when_asked_for():
    """Asking for a tag is not permission to use it."""
    config = build_config(**{"channels.allowed_message_tags": [TAG_HUMAN_AGENT]})

    verdict = can_send(_conversation(30), config, requested_tag="POST_PURCHASE_UPDATE")

    assert not verdict.can_send
    assert "POST_PURCHASE_UPDATE" in verdict.reason


def test_human_agent_tag_expires_after_seven_days():
    config = build_config(**{"channels.allowed_message_tags": [TAG_HUMAN_AGENT]})

    assert can_send(_conversation(24 * 6), config).can_send
    assert not can_send(_conversation(24 * 8), config).can_send


def test_a_conversation_with_no_inbound_message_cannot_be_messaged():
    """Everything this project sends is a reply; nothing opens a window itself."""
    verdict = can_send(_conversation(None), build_config())

    assert not verdict.can_send
    assert "chưa có tin nhắn" in verdict.reason


def test_the_window_length_is_configurable():
    config = build_config(**{"channels.messaging_window_hours": 48})

    assert can_send(_conversation(30), config).can_send
