"""Handing a conversation to a human, all the way through.

The property every test here defends is the same one: **a customer must never be
left talking to a bot that has gone permanently silent.** Meta refusing the
transfer, Telegram being down, the takeover app id being wrong — none of them may
turn into a conversation nobody is answering. Each failure has to degrade to
"bot quiet + staff told", and the ones that cannot be delivered at all have to
stay visible to the recovery cron.
"""

import httpx
import pytest
import respx
from sqlalchemy import select

from src.app.settings import get_settings
from src.channels.conversation_models import STATUS_HANDOFF_HUMAN, Conversation
from src.channels.handoff_models import TRIGGER_KEYWORD, HandoffEvent
from src.channels.handoff_service import set_handoff
from src.channels.meta.adapter_base import RESULT_NOTIFY_ONLY, RESULT_TRANSFERRED
from src.channels.meta.instagram_adapter import InstagramAdapter
from src.channels.meta.messenger_adapter import MessengerAdapter
from src.channels.models import CHANNEL_INSTAGRAM, CHANNEL_MESSENGER, Channel
from src.core.crypto import encrypt
from src.worker.tasks.notify_handoff import notify_handoff
from tests.conftest import login
from tests.factories import build_config, make_conversation

PAGE_ID = "111222333"
PSID = "444555666"
GRAPH = "https://graph.facebook.com/v25.0"
TELEGRAM = "https://api.telegram.org"
CHAT_ID = "-1001234567890"
BOT_TOKEN = "123456:test-bot-token"
TAKEOVER_APP_ID = "263902037430900"


@pytest.fixture(autouse=True)
def telegram_token():
    settings = get_settings()
    previous = settings.telegram_bot_token
    settings.telegram_bot_token = BOT_TOKEN
    yield
    settings.telegram_bot_token = previous


async def _meta_channel(session, channel_type: str = CHANNEL_MESSENGER) -> Channel:
    blob, version = encrypt("EAAG-page-token")
    channel = Channel(
        workspace_id=1,
        type=channel_type,
        name=f"Shop {channel_type}",
        external_id=PAGE_ID,
        credentials_encrypted=blob,
        key_version=version,
    )
    session.add(channel)
    await session.flush()
    return channel


async def _conversation(session, channel: Channel) -> Conversation:
    conversation = await make_conversation(session, channel)
    conversation.external_thread_id = PSID
    conversation.external_user_id = PSID
    conversation.customer_name = "Chị Lan"
    await session.flush()
    return conversation


def _telegram_ok():
    return respx.post(f"{TELEGRAM}/bot{BOT_TOKEN}/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )


async def _publish(fake_published_config, **overrides):
    return await fake_published_config(
        **{
            "handoff.notify_targets": [{"type": "telegram", "target": CHAT_ID}],
            **overrides,
        }
    )


# -- adapters ---------------------------------------------------------------


@respx.mock
async def test_messenger_hands_the_thread_to_the_page_inbox(session, seeded):
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    route = respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    adapter = MessengerAdapter(channel, build_config())
    result = await adapter.handoff(session, conversation, reason="khách đòi gặp nhân viên")

    assert result == RESULT_TRANSFERRED
    assert route.called


@respx.mock
async def test_a_refused_transfer_degrades_instead_of_raising(session, seeded):
    """Meta saying no must not leave the customer unattended — the conversation
    is already flagged, and staff answer in Business Suite."""
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(400, json={"error": {"code": 10, "message": "no perm"}})
    )

    adapter = MessengerAdapter(channel, build_config())
    result = await adapter.handoff(session, conversation, reason="lỗi")

    assert result.startswith("transfer_failed")


@respx.mock
async def test_instagram_defaults_to_notify_only_and_calls_no_api(session, seeded):
    """Tier B is the default: Meta retired Handover for new Instagram apps and
    the Conversation Routing scope could not be confirmed (2026-08-21)."""
    channel = await _meta_channel(session, CHANNEL_INSTAGRAM)
    conversation = await _conversation(session, channel)
    route = respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control")

    config = build_config()
    assert config.handoff.instagram_mechanism == "notify_only"
    result = await InstagramAdapter(channel, config).handoff(
        session, conversation, reason="khách khiếu nại"
    )

    assert result == RESULT_NOTIFY_ONLY
    assert not route.called


@respx.mock
async def test_instagram_transfers_when_conversation_routing_is_switched_on(session, seeded):
    """Tier A, reachable by config alone once the scope is granted."""
    channel = await _meta_channel(session, CHANNEL_INSTAGRAM)
    conversation = await _conversation(session, channel)
    route = respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    config = build_config(**{"handoff.instagram_mechanism": "conversation_routing"})
    result = await InstagramAdapter(channel, config).handoff(
        session, conversation, reason="khách khiếu nại"
    )

    assert result == RESULT_TRANSFERRED
    assert route.called


@respx.mock
async def test_the_takeover_app_id_comes_from_config(session, seeded):
    """It is config precisely because Meta's own docs would not confirm it."""
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    config = build_config(**{"handoff.messenger_takeover_app_id": "999888777"})
    await MessengerAdapter(channel, config).handoff(session, conversation, reason="x")

    import json

    assert json.loads(respx.calls.last.request.read())["target_app_id"] == "999888777"


# -- the notify task --------------------------------------------------------


@respx.mock
async def test_notify_transfers_the_thread_and_tells_a_human(
    session, seeded, fake_published_config
):
    await _publish(fake_published_config)
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    telegram = _telegram_ok()

    event = await set_handoff(
        session, conversation, reason="khách gõ từ khoá", triggered_by=TRIGGER_KEYWORD
    )
    await session.commit()

    result = await notify_handoff(event.id)

    assert result["delivered"] is True
    assert telegram.called
    await session.refresh(event)
    await session.refresh(conversation)
    assert event.notified_at is not None
    assert conversation.status == STATUS_HANDOFF_HUMAN
    assert TAKEOVER_APP_ID in str(respx.calls[0].request.read())


@respx.mock
async def test_a_failed_transfer_does_not_stop_the_notification(
    session, seeded, fake_published_config
):
    """The tiering decision, asserted: staff still get told even when Meta refuses."""
    await _publish(fake_published_config)
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(500, json={})
    )
    telegram = _telegram_ok()

    event = await set_handoff(
        session, conversation, reason="lỗi LLM", triggered_by=TRIGGER_KEYWORD
    )
    await session.commit()

    result = await notify_handoff(event.id)

    assert telegram.called
    assert result["delivered"] is True
    assert "transfer_failed" in result["transfer"]


@respx.mock
async def test_an_undelivered_notification_leaves_notified_at_null(
    session, seeded, fake_published_config
):
    """H8: NULL is what the recovery cron looks for. Stamping it optimistically
    would strand the customer forever."""
    await _publish(fake_published_config)
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    respx.post(f"{TELEGRAM}/bot{BOT_TOKEN}/sendMessage").mock(
        return_value=httpx.Response(403, json={"ok": False})
    )

    event = await set_handoff(
        session, conversation, reason="x", triggered_by=TRIGGER_KEYWORD
    )
    await session.commit()

    result = await notify_handoff(event.id)

    assert result["delivered"] is False
    await session.refresh(event)
    assert event.notified_at is None
    assert "http_403" in event.notify_result


@respx.mock
async def test_no_targets_configured_is_recorded_honestly(
    session, seeded, fake_published_config
):
    await fake_published_config(**{"handoff.notify_targets": []})
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    event = await set_handoff(
        session, conversation, reason="x", triggered_by=TRIGGER_KEYWORD
    )
    await session.commit()

    result = await notify_handoff(event.id)

    assert result["delivered"] is False
    await session.refresh(event)
    assert "no_targets_configured" in event.notify_result
    assert event.notified_at is None


@respx.mock
async def test_the_notification_carries_no_customer_message_text(
    session, seeded, fake_published_config
):
    """Notifications cross a third party. The customer's words are not ours to
    hand over — the recipient opens the conversation in the admin instead."""
    await _publish(fake_published_config)
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    respx.post(f"{GRAPH}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    _telegram_ok()

    event = await set_handoff(
        session, conversation, reason="khách gõ từ khoá", triggered_by=TRIGGER_KEYWORD
    )
    await session.commit()
    await notify_handoff(event.id)

    import json

    body = json.loads(respx.calls.last.request.read())
    assert str(conversation.id) in body["text"]
    assert "Chị Lan" in body["text"]
    assert body["chat_id"] == CHAT_ID


async def test_a_missing_event_is_skipped_rather_than_crashing(session, seeded):
    assert await notify_handoff(999_999) == {"skipped": "event_missing"}


# -- resume -----------------------------------------------------------------


@respx.mock
async def test_resuming_takes_the_thread_back_and_resolves_the_event(
    session, seeded, fake_published_config, client
):
    await _publish(fake_published_config)
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    event = await set_handoff(
        session, conversation, reason="x", triggered_by=TRIGGER_KEYWORD
    )
    await session.commit()

    take_back = respx.post(f"{GRAPH}/{PAGE_ID}/take_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    await login(client)
    response = await client.post(
        f"/api/admin/conversations/{conversation.id}/resume"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert take_back.called

    await session.refresh(conversation)
    await session.refresh(event)
    assert conversation.status == "active"
    assert event.resolved_at is not None


@respx.mock
async def test_resuming_still_works_when_the_provider_refuses(
    session, seeded, fake_published_config, client
):
    await _publish(fake_published_config)
    channel = await _meta_channel(session)
    conversation = await _conversation(session, channel)
    await set_handoff(session, conversation, reason="x", triggered_by=TRIGGER_KEYWORD)
    await session.commit()

    respx.post(f"{GRAPH}/{PAGE_ID}/take_thread_control").mock(
        return_value=httpx.Response(500, json={})
    )

    await login(client)
    response = await client.post(
        f"/api/admin/conversations/{conversation.id}/resume"
    )

    assert response.status_code == 200
    assert "take_back_failed" in response.json()["take_back_result"]
    await session.refresh(conversation)
    assert conversation.status == "active"


async def test_every_open_event_is_resolved_not_just_the_newest(
    session, seeded, fake_published_config, client
):
    """Two guards can fire on one conversation. Leaving one open would keep the
    recovery cron pinging staff about a conversation they already finished."""
    await fake_published_config(**{"handoff.notify_targets": []})
    channel = await _meta_channel(session, CHANNEL_INSTAGRAM)
    conversation = await _conversation(session, channel)
    await set_handoff(session, conversation, reason="a", triggered_by=TRIGGER_KEYWORD)
    await set_handoff(session, conversation, reason="b", triggered_by=TRIGGER_KEYWORD)
    await session.commit()

    await login(client)
    await client.post(f"/api/admin/conversations/{conversation.id}/resume")

    open_events = (
        (
            await session.execute(
                select(HandoffEvent).where(HandoffEvent.resolved_at.is_(None))
            )
        )
        .scalars()
        .all()
    )
    assert open_events == []
