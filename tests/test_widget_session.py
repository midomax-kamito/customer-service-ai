"""Widget session tokens: the only thing standing between a stranger and a chat.

The four cases that matter are the four ways a token can be wrong — valid,
expired, tampered, signed with another key — plus what the API does with each.
"""

import base64
import json
import uuid

import pytest

from src.app.settings import get_settings
from src.channels.web import session_token
from src.core.time_utils import utc_now
from tests.conftest import login


def _decode(token: str) -> dict:
    payload, _, _ = token.partition(session_token.SEPARATOR)
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def test_round_trip_carries_conversation_and_channel():
    conversation_id = uuid.uuid4()
    token = session_token.issue(conversation_id, 7, ttl_minutes=60)

    verified = session_token.verify(token)
    assert verified.conversation_id == conversation_id
    assert verified.channel_id == 7
    assert verified.expires_at > int(utc_now().timestamp())


def test_expired_token_is_rejected():
    # A TTL in the past is the same shape as a token issued an hour ago.
    token = session_token.issue(uuid.uuid4(), 1, ttl_minutes=-1)
    with pytest.raises(session_token.InvalidSessionToken):
        session_token.verify(token)


def test_tampered_conversation_id_is_rejected():
    """The attack this design exists to stop: reading someone else's chat."""
    token = session_token.issue(uuid.uuid4(), 1, ttl_minutes=60)
    payload = _decode(token)
    payload["cid"] = str(uuid.uuid4())

    forged_payload = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    ).decode().rstrip("=")
    _, _, signature = token.partition(session_token.SEPARATOR)

    with pytest.raises(session_token.InvalidSessionToken):
        session_token.verify(f"{forged_payload}{session_token.SEPARATOR}{signature}")


def test_wrong_key_is_rejected(monkeypatch):
    token = session_token.issue(uuid.uuid4(), 1, ttl_minutes=60)

    settings = get_settings()
    monkeypatch.setattr(settings, "app_secret_key", "a-completely-different-key")
    with pytest.raises(session_token.InvalidSessionToken):
        session_token.verify(token)


def test_garbage_is_rejected_without_crashing():
    for candidate in ("", "not-a-token", "a.b", "...", "!!!.???"):
        with pytest.raises(session_token.InvalidSessionToken):
            session_token.verify(candidate)


async def test_session_endpoint_mints_and_resumes(client, seeded):
    first = await client.post("/api/widget/session", json={})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["history"] == []
    assert body["max_message_chars"] > 0

    # Same token back -> same conversation, not a new one.
    second = await client.post(
        "/api/widget/session", json={"session_token": body["session_token"]}
    )
    assert second.json()["conversation_id"] == body["conversation_id"]


async def test_forged_token_starts_a_fresh_conversation(client, seeded):
    """A bad token is not an error on `/session` — it is a new chat."""
    first = await client.post("/api/widget/session", json={})
    original = first.json()["conversation_id"]

    forged = first.json()["session_token"][:-4] + "AAAA"
    second = await client.post("/api/widget/session", json={"session_token": forged})

    assert second.status_code == 200
    assert second.json()["conversation_id"] != original


async def test_chat_without_token_is_401(client, seeded):
    response = await client.post("/api/widget/chat", json={"text": "chào shop"})
    assert response.status_code == 401


async def test_disabled_channel_returns_503(client, seeded, session):
    channel = seeded["channel"]
    fetched = await session.get(type(channel), channel.id)
    fetched.is_enabled = False
    await session.commit()

    response = await client.post("/api/widget/session", json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "widget_unavailable"


async def test_contact_requires_a_valid_phone(client, seeded):
    opened = await client.post("/api/widget/session", json={})
    headers = {"X-Widget-Session": opened.json()["session_token"]}

    rejected = await client.post(
        "/api/widget/contact", json={"phone": "12345678"}, headers=headers
    )
    assert rejected.json()["ok"] is False

    accepted = await client.post(
        "/api/widget/contact", json={"phone": "0912345678", "name": "Chị Hà"}, headers=headers
    )
    assert accepted.json()["ok"] is True


async def test_contact_rejects_a_token_for_another_channel(client, seeded):
    """Channel id is part of the signed payload and is checked against the row."""
    opened = await client.post("/api/widget/session", json={})
    conversation_id = uuid.UUID(opened.json()["conversation_id"])
    mismatched = session_token.issue(conversation_id, 99_999, ttl_minutes=60)

    response = await client.post(
        "/api/widget/contact",
        json={"phone": "0912345678"},
        headers={"X-Widget-Session": mismatched},
    )
    assert response.status_code == 401


async def test_admin_endpoints_still_need_a_cookie(client, seeded):
    """The widget's own auth must not have opened a door into the admin API."""
    assert (await client.get("/api/admin/dashboard/summary")).status_code == 401
    await login(client)
    assert (await client.get("/api/admin/dashboard/summary")).status_code == 200
