"""Meta webhook stub: the handshake and the signature gate."""

import hashlib
import hmac

import pytest

from src.app.settings import get_settings

VERIFY_TOKEN = "test-verify-token"
APP_SECRET = "test-app-secret"


@pytest.fixture(autouse=True)
def meta_credentials():
    """Settings are cached per process; patch the cached instance in place."""
    settings = get_settings()
    previous = (settings.meta_verify_token, settings.meta_app_secret)
    settings.meta_verify_token = VERIFY_TOKEN
    settings.meta_app_secret = APP_SECRET
    yield
    settings.meta_verify_token, settings.meta_app_secret = previous


def _signature(body: bytes) -> str:
    return "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()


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


async def test_event_with_a_valid_signature_is_accepted(client):
    body = b'{"object":"page","entry":[]}'

    response = await client.post(
        "/api/webhooks/meta",
        content=body,
        headers={"X-Hub-Signature-256": _signature(body), "Content-Type": "application/json"},
    )

    assert response.status_code == 200


async def test_event_with_a_forged_signature_is_rejected(client):
    body = b'{"object":"page","entry":[]}'

    response = await client.post(
        "/api/webhooks/meta",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=00", "Content-Type": "application/json"},
    )

    assert response.status_code == 403


async def test_event_without_a_signature_is_rejected(client):
    response = await client.post("/api/webhooks/meta", content=b"{}")
    assert response.status_code == 403
