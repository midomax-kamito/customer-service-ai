"""Read-only HTTP client for the Haravan catalogue.

READ-ONLY BY DESIGN — do not add post/put/delete here. Phase 03 needs to write
orders and will get its own client with its own review; keeping the catalogue
path incapable of writing means a bug in the sync can never mutate the shop.

Behaviour below was verified against the live store on 2026-08-20, not taken
from the docs (see plans/reports/verify-260820-1442-haravan-embedding-baseline.md):

* `GET /products.json?page=&limit=` — 1-based paging, and **`limit` is silently
  clamped to 50** even though the docs advertise 250. Asking for 250 and
  assuming you got it is how a pager quietly skips 80% of a catalogue.
* `GET /products/count.json` supports `updated_at_min`, which is what makes the
  incremental sync possible.
* Rate-limit header is `X-Haravan-Api-Call-Limit: used/capacity`.
"""

import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from src.catalog.haravan_limiter import LeakyBucketLimiter
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

# Verified ceiling. Larger values are accepted by the API and then ignored.
HARAVAN_MAX_PAGE_SIZE = 50
# Log the remaining bucket occasionally rather than per call — one line every
# 20 requests is enough to notice drift without drowning the sync log.
CALL_LIMIT_LOG_EVERY = 20


class HaravanApiError(RuntimeError):
    def __init__(self, status_code: int, body_snippet: str, message: str) -> None:
        self.status_code = status_code
        self.body_snippet = body_snippet
        super().__init__(message)


def _token_hint(token: str) -> str:
    """Never log a token. Four trailing characters are enough to tell keys apart."""
    return f"...{token[-4:]}" if len(token) >= 4 else "(empty)"


class HaravanClient:
    """One client per sync run. Owns nothing global except the shared limiter."""

    def __init__(
        self,
        base_url: str,
        access_token: str,
        config: AgentConfig,
        limiter: LeakyBucketLimiter,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not access_token:
            raise HaravanApiError(401, "", "HARAVAN_ACCESS_TOKEN chưa được cấu hình trong .env")
        self._base_url = base_url.rstrip("/")
        self._token = access_token
        self._sync = config.sync
        self._limiter = limiter
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(config.sync.request_timeout_seconds)
        )
        self.call_count = 0

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "HaravanClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    def _log_call_limit(self, response: httpx.Response) -> None:
        header = response.headers.get("X-Haravan-Api-Call-Limit")
        if header and self.call_count % CALL_LIMIT_LOG_EVERY == 0:
            logger.info("haravan_call_limit", extra={"limit": header, "calls": self.call_count})

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One GET with limiter, 429 handling and bounded 5xx backoff."""
        url = f"{self._base_url}/{path.lstrip('/')}"
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        attempts = self._sync.max_retries + 1

        for attempt in range(1, attempts + 1):
            await self._limiter.acquire()
            self.call_count += 1
            response = await self._client.get(
                url,
                params=clean,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                },
            )
            self._log_call_limit(response)

            if response.status_code == 429 and attempt < attempts:
                await self._limiter.pause(self._retry_after(response, attempt))
                continue
            if response.status_code >= 500 and attempt < attempts:
                await self._limiter.pause(min(2 ** (attempt - 1), 30))
                continue
            if response.status_code >= 400:
                raise HaravanApiError(
                    response.status_code,
                    response.text[:500],
                    f"Haravan GET {path} lỗi HTTP {response.status_code}"
                    + self._hint(response.status_code),
                )
            return response.json()

        raise HaravanApiError(429, "", f"Haravan GET {path} vẫn bị chặn sau {attempts} lần thử")

    @staticmethod
    def _retry_after(response: httpx.Response, attempt: int) -> float:
        try:
            return max(0.5, float(response.headers.get("Retry-After", "")))
        except ValueError:
            # Header absent or unparseable: fall back to exponential backoff
            # rather than hammering once a second forever.
            return float(min(2 ** (attempt - 1), 30))

    def _hint(self, status_code: int) -> str:
        if status_code == 401:
            return (
                f" — kiểm tra HARAVAN_ACCESS_TOKEN ({_token_hint(self._token)})"
                " và scope com.read_products"
            )
        if status_code == 404:
            return " — sai HARAVAN_API_BASE hoặc endpoint không tồn tại"
        return ""

    async def count_products(self, updated_at_min: str | None = None) -> int:
        data = await self.get("/products/count.json", {"updated_at_min": updated_at_min})
        return int(data.get("count", 0))

    async def iter_products(
        self, updated_at_min: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield raw product dicts page by page.

        Stops on a short page — the API has no "next" cursor, and a short page is
        the only end-of-data signal it gives. `max_pages_per_run` is a backstop
        against a page parameter that stops advancing.
        """
        page_size = min(self._sync.page_size, HARAVAN_MAX_PAGE_SIZE)
        for page in range(1, self._sync.max_pages_per_run + 1):
            data = await self.get(
                "/products.json",
                {"page": page, "limit": page_size, "updated_at_min": updated_at_min},
            )
            products = data.get("products") or []
            for product in products:
                yield product
            if len(products) < page_size:
                return
        logger.warning(
            "haravan_pager_stopped_at_cap", extra={"max_pages": self._sync.max_pages_per_run}
        )
