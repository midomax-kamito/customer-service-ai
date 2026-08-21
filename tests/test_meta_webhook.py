"""The Meta webhook end to end: handshake, signature, dedup, ingest.

Meta's five-second / one-hour rule is what most of these assert. An endpoint that
returns 500 when our own code is broken gets unsubscribed within the hour, and
the shop's Messenger goes dark until a human notices — so "200 even when we are
broken" is a requirement, not a shortcut, and the recovery cron is what makes it
honest.
"""

import hashlib
import hmac
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from src.app.settings import get_settings
from src.channels.conversation_models import (
    ROLE_USER,
    STATUS_ACTIVE,
    STATUS_CLOSED,
    STATUS_HANDOFF_HUMAN,
    Conversation,
    InboundEvent,
    Message,
)
from src.channels.models import CHANNEL_MESSENGER, Channel
from src.core.db import SessionFactory

VERIFY_TOKEN = "test-verify-token"
APP_SECRET = "test-app-secret"
PAGE_ID = "111222333"
SENDER_ID = "444555666"


@pytest.fixture(autouse=True)
def meta_credentials():
    """Settings are cached per process; patch the cached instance in place."""
    settings = get_settings()
    previous = (settings.meta_verify_token, settings.meta_app_secret)
    settings.meta_verify_token = VERIFY_TOKEN
    settings.meta_app_secret = APP_SECRET
    yield
    settings.meta_verify_token, settings.meta_app_secret = previous


@pytest.fixture
async def enqueued():
    """Stand in for the queue hop. The worker is tested separately."""
    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as mock:
        yield mock


@pytest.fixture
async def messenger_channel(session, seeded) -> Channel:
    channel = Channel(
        workspace_id=1, type=CHANNEL_MESSENGER, name="Shop Page", external_id=PAGE_ID
    )
    session.add(channel)
    await session.commit()
    return channel


def _signature(body: bytes) -> str:
    return "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()


def _body(mid: str = "m_abc", text: str = "Giày size 42 còn không shop?", **extra) -> bytes:
    message = {"mid": mid, "text": text, **extra}
    return json.dumps(
        {
            "object": "page",
            "entry": [
                {
                    "id": PAGE_ID,
                    "time": 1_756_000_000_000,
                    "messaging": [
                        {
                            "sender": {"id": SENDER_ID},
                            "recipient": {"id": PAGE_ID},
                            "timestamp": 1_756_000_000_000,
                            "message": message,
                        }
                    ],
                }
            ],
        }
    ).encode()


async def _post(client, body: bytes, signature: str | None = None):
    return await client.post(
        "/api/webhooks/meta",
        content=body,
        headers={
            "X-Hub-Signature-256": signature if signature is not None else _signature(body),
            "Content-Type": "application/json",
        },
    )


# -- handshake and signature ------------------------------------------------


async def test_handshake_echoes_the_challenge(client):
    response = await client.get(
        "/api/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "1158201444",
        },
    )

    assert response.status_code == 200
    assert response.text == "1158201444"


async def test_handshake_rejects_a_wrong_token(client):
    response = await client.get(
        "/api/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "not-the-token",
            "hub.challenge": "1158201444",
        },
    )

    assert response.status_code == 403


async def test_a_forged_signature_is_rejected_and_writes_nothing(
    client, session, messenger_channel
):
    response = await _post(client, _body(), signature="sha256=00")

    assert response.status_code == 403
    assert await session.scalar(select(func.count()).select_from(InboundEvent)) == 0


async def test_a_missing_signature_is_rejected(client):
    response = await client.post("/api/webhooks/meta", content=b"{}")
    assert response.status_code == 403


# -- ingest -----------------------------------------------------------------


async def test_a_customer_message_creates_a_conversation_and_a_message(
    client, session, messenger_channel, enqueued
):
    response = await _post(client, _body())

    assert response.status_code == 200

    conversation = await session.scalar(select(Conversation))
    assert conversation is not None
    assert conversation.channel_type == CHANNEL_MESSENGER
    assert conversation.external_thread_id == SENDER_ID
    assert conversation.is_sandbox is False
    # The anchor for Meta's 24h window.
    assert conversation.last_customer_message_at is not None

    message = await session.scalar(select(Message).where(Message.role == ROLE_USER))
    assert message.content == "Giày size 42 còn không shop?"
    assert message.external_message_id == "m_abc"

    enqueued.assert_awaited_once()


async def test_the_dedup_row_links_the_message_it_produced(
    client, session, messenger_channel, enqueued
):
    """H10: both rows commit together, so `message_id` is never NULL for an
    accepted event. A NULL here is what the recovery sweep hunts for."""
    await _post(client, _body())

    event = await session.scalar(select(InboundEvent))
    message = await session.scalar(select(Message).where(Message.role == ROLE_USER))
    assert event.message_id == message.id


async def test_the_same_mid_twice_produces_one_message_and_one_reply(
    client, session, messenger_channel, enqueued
):
    """Meta retries aggressively. Answering a retry costs a second model call and
    makes the bot look broken to the customer."""
    await _post(client, _body(mid="m_same"))
    second = await _post(client, _body(mid="m_same"))

    assert second.status_code == 200
    assert await session.scalar(select(func.count()).select_from(Message)) == 1
    assert await session.scalar(select(func.count()).select_from(InboundEvent)) == 1
    assert enqueued.await_count == 1


async def test_an_echo_of_our_own_reply_is_ignored(
    client, session, messenger_channel, enqueued
):
    """The infinite-loop case: the bot answering itself, billed both ways."""
    response = await _post(client, _body(mid="m_echo", text="Dạ còn ạ", is_echo=True))

    assert response.status_code == 200
    assert await session.scalar(select(func.count()).select_from(Message)) == 0
    enqueued.assert_not_awaited()


async def test_a_sticker_is_recorded_but_flagged_unsupported(
    client, session, messenger_channel, enqueued
):
    body = json.dumps(
        {
            "object": "page",
            "entry": [
                {
                    "id": PAGE_ID,
                    "messaging": [
                        {
                            "sender": {"id": SENDER_ID},
                            "recipient": {"id": PAGE_ID},
                            "timestamp": 1_756_000_000_000,
                            "message": {"mid": "m_sticker", "sticker_id": 369239263222822},
                        }
                    ],
                }
            ],
        }
    ).encode()

    await _post(client, body)

    message = await session.scalar(select(Message))
    assert "sticker" in (message.content or "")
    # The worker is told not to spend a model call on it.
    assert enqueued.await_args.args[2] is True


async def test_a_second_message_reuses_the_open_conversation(
    client, session, messenger_channel, enqueued
):
    await _post(client, _body(mid="m_1", text="alo shop"))
    await _post(client, _body(mid="m_2", text="còn hàng không"))

    assert await session.scalar(select(func.count()).select_from(Conversation)) == 1
    assert await session.scalar(select(func.count()).select_from(Message)) == 2


async def test_a_closed_conversation_is_reopened_not_duplicated(
    client, session, messenger_channel, enqueued
):
    """`uq_conversation_thread` allows exactly one row per (channel, thread), and
    that is correct for Messenger: the customer sees ONE thread forever. A
    returning customer therefore reopens theirs."""
    await _post(client, _body(mid="m_1"))
    conversation = await session.scalar(select(Conversation))
    conversation.status = STATUS_CLOSED
    await session.commit()

    await _post(client, _body(mid="m_2"))

    assert await session.scalar(select(func.count()).select_from(Conversation)) == 1
    await session.refresh(conversation)
    assert conversation.status == STATUS_ACTIVE
    assert await session.scalar(select(func.count()).select_from(Message)) == 2


async def test_a_conversation_a_human_owns_is_not_handed_back_to_the_bot(
    client, session, messenger_channel, enqueued
):
    """The message is still recorded — staff need to see it — but the status is
    untouched, so guard 1 keeps the bot silent."""
    await _post(client, _body(mid="m_1"))
    conversation = await session.scalar(select(Conversation))
    conversation.status = STATUS_HANDOFF_HUMAN
    await session.commit()

    await _post(client, _body(mid="m_2", text="alo còn ai không"))

    await session.refresh(conversation)
    assert conversation.status == STATUS_HANDOFF_HUMAN
    assert await session.scalar(select(func.count()).select_from(Message)) == 2


async def test_an_unknown_page_is_accepted_but_ignored(client, session, seeded, enqueued):
    """Someone else's Page pointing at our endpoint writes nothing."""
    response = await _post(client, _body())

    assert response.status_code == 200
    assert await session.scalar(select(func.count()).select_from(InboundEvent)) == 0
    enqueued.assert_not_awaited()


async def test_a_disabled_channel_stops_the_bot_without_unsubscribing(
    client, session, messenger_channel, enqueued
):
    """The operator's kill switch: 200 keeps Meta subscribed, nothing is processed."""
    messenger_channel.is_enabled = False
    await session.commit()

    response = await _post(client, _body())

    assert response.status_code == 200
    assert await session.scalar(select(func.count()).select_from(Message)) == 0
    enqueued.assert_not_awaited()


async def test_an_internal_failure_still_returns_200(client, messenger_channel):
    """A 500 here costs the subscription within the hour. The event is recovered
    by `retry_unanswered`, not by making Meta retry."""
    with patch(
        "src.channels.meta.webhook_router.parse_payload", side_effect=RuntimeError("boom")
    ):
        response = await _post(client, _body())

    assert response.status_code == 200


async def test_malformed_json_returns_200(client, messenger_channel):
    response = await _post(client, b"not json at all")
    assert response.status_code == 200


async def test_a_raced_conversation_create_does_not_lose_the_message(
    client, session, messenger_channel, enqueued
):
    """Two deliveries for the same brand-new sender, in flight at once.

    The loser used to violate `uq_conversation_thread`, which rolled back the
    dedup row along with it — and since the webhook still answered 200, Meta's
    retry of that `mid` was the customer's last chance and it had already been
    spent. The message vanished with nothing left to find it by: no `message`
    row and no orphaned `inbound_event` for the recovery sweep to report.

    Reproduced by taking over the thread lookup: the first read returns nothing
    (as it truly would have, a moment earlier) while a competitor commits the row
    underneath us, so our INSERT hits the constraint.
    """
    from src.channels.meta import conversation_upsert

    original = conversation_upsert.find_thread
    reads = 0

    async def lose_the_race(inner_session, channel_id, sender_id):
        nonlocal reads
        reads += 1
        if reads == 1:
            # A second worker process commits the conversation between our read
            # and our insert.
            async with SessionFactory() as competitor:
                competitor.add(
                    Conversation(
                        id=uuid.uuid4(),
                        workspace_id=1,
                        channel_id=channel_id,
                        channel_type=CHANNEL_MESSENGER,
                        external_thread_id=sender_id,
                        external_user_id=sender_id,
                        is_sandbox=False,
                    )
                )
                await competitor.commit()
            return None
        return await original(inner_session, channel_id, sender_id)

    with patch.object(conversation_upsert, "find_thread", lose_the_race):
        response = await _post(client, _body(mid="m_race"))

    assert response.status_code == 200
    assert reads >= 2, "the race did not happen — the test proves nothing"
    # One conversation, and the customer's message is attached to it.
    assert await session.scalar(select(func.count()).select_from(Conversation)) == 1
    message = await session.scalar(select(Message).where(Message.role == ROLE_USER))
    assert message is not None
    # And the dedup row survived, still linked — so the sweep sees a healthy row.
    event_row = await session.scalar(select(InboundEvent))
    assert event_row.message_id == message.id
    enqueued.assert_awaited_once()
