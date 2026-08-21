"""HTTP client for Meta's Send API and the thread-control endpoints.

Two rules shape this module:

* **Never log a token, never log message text.** The access token is money — it
  can send as the shop — and message bodies are customer data. Errors log the
  Meta error code, not the payload.
* **Classify before retrying.** Meta answers "your token expired", "you are
  outside the messaging window" and "slow down" with the same HTTP shape. Retrying
  the first two is useless; retrying the third is the correct response. So every
  failure carries `retryable`, and the worker reads it instead of guessing.

Failure classification lives in `send_errors.py`; this module is the calls.

Endpoint verified 2026-08-21: `POST /{page-id}/pass_thread_control` takes
`recipient`, `target_app_id` and `metadata`
(developers.facebook.com/docs/graph-api/reference/page/pass_thread_control/).
"""

import asyncio
import logging
from typing import Any

import httpx

from src.channels.base_adapter import SendFailed
from src.channels.meta.send_errors import classify, json_or_empty
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

MESSAGING_TYPE_RESPONSE = "RESPONSE"
MESSAGING_TYPE_TAG = "MESSAGE_TAG"


class MetaSendApi:
    """One client per send. Owns its httpx client unless one is injected (tests)."""

    def __init__(
        self,
        *,
        config: AgentConfig,
        access_token: str,
        page_id: str,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        channels = config.channels
        self._config = config
        self._token = access_token
        self._page_id = page_id or "me"
        root = (base_url or channels.meta_graph_base).rstrip("/")
        self._root = f"{root}/{channels.meta_api_version}"
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(channels.send_timeout_seconds)
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "MetaSendApi":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def send_text(
        self, recipient_id: str, text: str, *, tag: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "recipient": {"id": recipient_id},
            "message": {"text": text},
            "messaging_type": MESSAGING_TYPE_TAG if tag else MESSAGING_TYPE_RESPONSE,
        }
        if tag:
            body["tag"] = tag
        return await self._post("messages", body)

    async def send_attachment(
        self, recipient_id: str, url: str, *, attachment_type: str = "image"
    ) -> dict[str, Any]:
        """Used for the payment QR, which is a hosted image rather than an upload."""
        return await self._post(
            "messages",
            {
                "recipient": {"id": recipient_id},
                "message": {
                    "attachment": {
                        "type": attachment_type,
                        "payload": {"url": url, "is_reusable": False},
                    }
                },
                "messaging_type": MESSAGING_TYPE_RESPONSE,
            },
        )

    async def sender_action(self, recipient_id: str, action: str) -> dict[str, Any]:
        return await self._post(
            "messages", {"recipient": {"id": recipient_id}, "sender_action": action}
        )

    async def pass_thread_control(
        self, recipient_id: str, target_app_id: str, metadata: str = ""
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"recipient": {"id": recipient_id}}
        if target_app_id:
            body["target_app_id"] = str(target_app_id)
        if metadata:
            body["metadata"] = metadata[:1000]
        return await self._post("pass_thread_control", body)

    async def take_thread_control(
        self, recipient_id: str, metadata: str = ""
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"recipient": {"id": recipient_id}}
        if metadata:
            body["metadata"] = metadata[:1000]
        return await self._post("take_thread_control", body)

    async def secondary_receivers(self) -> dict[str, Any]:
        """Which apps may receive this thread — how an operator finds the real
        Page Inbox app id instead of trusting a number copied off a forum."""
        return await self._get("secondary_receivers", {"fields": "id,name"})

    async def subscribed_apps(self) -> dict[str, Any]:
        return await self._get("subscribed_apps", {})

    async def subscribe_webhook(self, fields: list[str]) -> dict[str, Any]:
        """Install this app on the Page for the given webhook fields.

        Sent as a query parameter rather than a JSON body: `subscribed_fields`
        is a comma-separated list and the Graph API does not accept it any other
        way.
        """
        return await self._request(
            "POST",
            self._url("subscribed_apps"),
            params={
                "access_token": self._token,
                "subscribed_fields": ",".join(fields),
            },
        )

    async def me(self) -> dict[str, Any]:
        """Connection check for the admin screen."""
        return await self._get("", {"fields": "id,name"})

    # -- transport ---------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"{self._root}/{self._page_id}/{path}".rstrip("/")

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "GET", self._url(path), params={**params, "access_token": self._token}
        )

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "POST",
            self._url(path),
            params={"access_token": self._token},
            json=body,
        )

    async def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        attempts = self._config.channels.send_max_attempts
        backoff = self._config.channels.send_retry_backoff_seconds
        last: SendFailed | None = None

        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                last = SendFailed(f"Không gọi được Meta API: {exc}", retryable=True)
            else:
                if response.status_code < 400:
                    return json_or_empty(response)
                last = classify(response)

            if not last.retryable or attempt == attempts:
                raise last
            logger.warning(
                "meta_api_retry",
                extra={"attempt": attempt, "error_code": last.error_code, "method": method},
            )
            await asyncio.sleep(backoff * attempt)

        raise last or SendFailed("Meta API thất bại không rõ lý do", retryable=False)
