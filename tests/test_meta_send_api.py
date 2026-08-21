"""The Send API client, against a mocked Graph API.

What matters here is not "does it POST" — it is whether the client tells the
difference between failures that should be retried and failures that should be
escalated. Retrying an expired token burns the retry budget on a call that can
never succeed; retrying a policy refusal repeats a policy violation.
"""

import json

import httpx
import pytest
import respx

from src.channels.base_adapter import SendFailed
from src.channels.meta.send_api import MetaSendApi
from src.channels.meta.send_errors import CODE_INVALID_TOKEN, is_token_error
from tests.factories import build_config

PAGE_ID = "111222333"
PSID = "444555666"
TOKEN = "EAAG-page-token"
BASE = "https://graph.facebook.com/v25.0"


def _api(**config_overrides) -> MetaSendApi:
    return MetaSendApi(
        config=build_config(**config_overrides), access_token=TOKEN, page_id=PAGE_ID
    )


def _meta_error(code: int, message: str = "boom") -> httpx.Response:
    return httpx.Response(400, json={"error": {"code": code, "message": message}})


@respx.mock
async def test_send_text_posts_the_expected_body():
    route = respx.post(f"{BASE}/{PAGE_ID}/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "m_out", "recipient_id": PSID})
    )

    async with _api() as api:
        result = await api.send_text(PSID, "Dạ còn size 42 ạ")

    assert result["message_id"] == "m_out"
    body = json.loads(respx.calls.last.request.read())
    assert body["recipient"]["id"] == PSID
    assert body["message"]["text"] == "Dạ còn size 42 ạ"
    assert body["messaging_type"] == "RESPONSE"
    assert "tag" not in body
    # The token travels as a query parameter, never in the body.
    assert route.calls.last.request.url.params["access_token"] == TOKEN


@respx.mock
async def test_a_tag_switches_the_messaging_type():
    respx.post(f"{BASE}/{PAGE_ID}/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "m_out"})
    )

    async with _api() as api:
        await api.send_text(PSID, "cập nhật đơn", tag="HUMAN_AGENT")

    body = json.loads(respx.calls.last.request.read())
    assert body["messaging_type"] == "MESSAGE_TAG"
    assert body["tag"] == "HUMAN_AGENT"


@respx.mock
async def test_an_expired_token_is_not_retried():
    route = respx.post(f"{BASE}/{PAGE_ID}/messages").mock(
        return_value=_meta_error(CODE_INVALID_TOKEN, "Error validating access token")
    )

    with pytest.raises(SendFailed) as raised:
        async with _api() as api:
            await api.send_text(PSID, "hi")

    assert not raised.value.retryable
    assert is_token_error(raised.value)
    assert route.call_count == 1


@respx.mock
async def test_a_retired_message_tag_is_not_retried():
    """Error 100 is what ACCOUNT_UPDATE and friends return since 2026-04-27."""
    route = respx.post(f"{BASE}/{PAGE_ID}/messages").mock(return_value=_meta_error(100))

    with pytest.raises(SendFailed) as raised:
        async with _api() as api:
            await api.send_text(PSID, "hi", tag="ACCOUNT_UPDATE")

    assert not raised.value.retryable
    assert route.call_count == 1


@respx.mock
async def test_rate_limiting_is_retried_then_succeeds():
    respx.post(f"{BASE}/{PAGE_ID}/messages").mock(
        side_effect=[
            httpx.Response(429, json={"error": {"code": 613, "message": "calls too low"}}),
            httpx.Response(200, json={"message_id": "m_out"}),
        ]
    )

    async with _api(**{"channels.send_retry_backoff_seconds": 0.01}) as api:
        result = await api.send_text(PSID, "hi")

    assert result["message_id"] == "m_out"
    assert respx.calls.call_count == 2


@respx.mock
async def test_retries_are_bounded():
    route = respx.post(f"{BASE}/{PAGE_ID}/messages").mock(
        return_value=httpx.Response(500, json={})
    )

    with pytest.raises(SendFailed):
        async with _api(
            **{"channels.send_max_attempts": 2, "channels.send_retry_backoff_seconds": 0.01}
        ) as api:
            await api.send_text(PSID, "hi")

    assert route.call_count == 2


@respx.mock
async def test_pass_thread_control_sends_the_documented_parameters():
    """Verified 2026-08-21: recipient + target_app_id + metadata."""
    respx.post(f"{BASE}/{PAGE_ID}/pass_thread_control").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    async with _api() as api:
        await api.pass_thread_control(PSID, "263902037430900", "handoff:khách đòi gặp người")

    body = json.loads(respx.calls.last.request.read())
    assert body["target_app_id"] == "263902037430900"
    assert body["recipient"]["id"] == PSID
    assert body["metadata"] == "handoff:khách đòi gặp người"


@respx.mock
async def test_subscribe_sends_fields_as_a_query_parameter():
    """The Graph API only accepts `subscribed_fields` as a comma-separated query
    parameter — a JSON body is silently ignored."""
    respx.post(f"{BASE}/{PAGE_ID}/subscribed_apps").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    async with _api() as api:
        await api.subscribe_webhook(["messages", "messaging_postbacks"])

    params = respx.calls.last.request.url.params
    assert params["subscribed_fields"] == "messages,messaging_postbacks"


@respx.mock
async def test_the_api_version_comes_from_config():
    respx.post("https://graph.facebook.com/v26.0/111222333/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "m"})
    )

    async with _api(**{"channels.meta_api_version": "v26.0"}) as api:
        await api.send_text(PSID, "hi")

    assert "v26.0" in str(respx.calls.last.request.url)
