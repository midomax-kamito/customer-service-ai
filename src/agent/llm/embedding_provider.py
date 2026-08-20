"""Embedding providers behind one interface.

Lives under `agent/llm` rather than `catalog` because Phase 03 embeds queries
through the same gateway, and two copies of the batching and cost accounting is
exactly how the legacy project ended up with two different token counters.

`FakeEmbeddingProvider` is not a mock bolted on for tests — it is the reason the
suite can run in CI at all. The free-tier quota that blocked end-to-end testing
in the legacy project is designed around here: every test embeds through a
deterministic hash-derived vector, and CI makes zero network calls.
"""

import asyncio
import hashlib
import logging
import math
from dataclasses import dataclass
from typing import Protocol

import httpx

from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
# Free-tier quotas refill per minute, so a blind exponential backoff would either
# give up far too early or sleep far too long. This is the cap when the response
# carries no hint of its own.
MAX_RETRY_SLEEP_SECONDS = 65.0


def retry_delay_seconds(response: httpx.Response, attempt: int) -> float:
    """How long to wait before retrying, preferring the server's own answer.

    Google returns a `RetryInfo` detail with a `retryDelay` like "37s" on quota
    errors. Honouring it is both faster and politer than guessing: guessing short
    wastes the attempt, guessing long stalls a sync for no reason.
    """
    try:
        details = (response.json().get("error") or {}).get("details") or []
        for detail in details:
            raw = detail.get("retryDelay")
            if isinstance(raw, str) and raw.endswith("s"):
                return min(MAX_RETRY_SLEEP_SECONDS, max(1.0, float(raw[:-1]) + 1.0))
    except Exception:
        # A body that is not the expected JSON is not worth failing over.
        pass
    return min(MAX_RETRY_SLEEP_SECONDS, float(2**attempt))


@dataclass(slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    tokens_in: int
    model: str
    dim: int


class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str], task_type: str) -> EmbeddingResult: ...


class EmbeddingProviderError(RuntimeError):
    pass


def _validate(vectors: list[list[float]], expected_count: int, dim: int) -> None:
    """A provider that returns the wrong shape must fail loudly here.

    Storing a short vector raises deep inside pgvector with an opaque message,
    and storing a *reordered* batch is worse: it silently attaches every product
    to the wrong embedding, which no test downstream would catch.
    """
    if len(vectors) != expected_count:
        raise EmbeddingProviderError(
            f"provider trả {len(vectors)} vector cho {expected_count} text — batch bị lệch"
        )
    for index, vector in enumerate(vectors):
        if len(vector) != dim:
            raise EmbeddingProviderError(
                f"vector #{index} có {len(vector)} chiều, cấu hình yêu cầu {dim}"
            )


class GeminiEmbeddingProvider:
    """Google Gemini embeddings.

    Endpoint and field names verified on 2026-08-20 at ai.google.dev/api/embeddings:
    `POST {base}/models/{model}:batchEmbedContents`, key in the `x-goog-api-key`
    header, per-request `embedContentConfig.outputDimensionality` / `.taskType`.
    """

    def __init__(
        self, api_key: str, config: AgentConfig, client: httpx.AsyncClient | None = None
    ) -> None:
        if not api_key:
            raise EmbeddingProviderError(
                "EMBEDDING_API_KEY chưa được cấu hình — không gọi được provider embedding"
            )
        self._api_key = api_key
        self._embedding = config.embedding
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(config.embedding.request_timeout_seconds)
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _item(self, text: str, task_type: str) -> dict:
        return {
            "content": {"parts": [{"text": text}]},
            "embedContentConfig": {
                "outputDimensionality": self._embedding.dim,
                "taskType": task_type,
            },
        }

    async def _post(self, path: str, payload: dict) -> httpx.Response:
        """POST with bounded retries. Returns the last response on give-up."""
        attempts = self._embedding.max_retries + 1
        response = None
        for attempt in range(1, attempts + 1):
            response = await self._client.post(
                f"{GEMINI_API_BASE}/{path}",
                json=payload,
                headers={"x-goog-api-key": self._api_key},
            )
            if response.status_code not in RETRYABLE_STATUSES or attempt == attempts:
                return response
            delay = retry_delay_seconds(response, attempt)
            logger.warning(
                "embedding_retry",
                extra={
                    "attempt": attempt,
                    "status": response.status_code,
                    "sleep_seconds": round(delay, 1),
                },
            )
            # Sleeping is the whole point of retrying a 429. Firing the same
            # request again immediately just spends another attempt against a
            # quota that has not refilled, and burns every retry in a second.
            await asyncio.sleep(delay)
        return response

    async def embed(self, texts: list[str], task_type: str) -> EmbeddingResult:
        """Embed a batch, falling back to one call per text when batching is barred.

        Measured 2026-08-20 on a free-tier key: `:embedContent` answers fine while
        `:batchEmbedContents` returns 429 — the two endpoints have separate, very
        differently sized quotas. The fallback is therefore not a nicety, it is
        the only way the free tier works at all. Same model, same dimensions, same
        cost per token; only the transport differs, so falling back changes the
        result not at all — which is exactly what makes it safe to do silently
        (it is still logged).
        """
        if not texts:
            return EmbeddingResult([], 0, self._embedding.model, self._embedding.dim)

        model_path = f"models/{self._embedding.model}"
        payload = {"requests": [{"model": model_path, **self._item(t, task_type)} for t in texts]}
        response = await self._post(f"{model_path}:batchEmbedContents", payload)

        if response.status_code == 200:
            return self._parse(response.json(), len(texts))

        if response.status_code in RETRYABLE_STATUSES and len(texts) > 1:
            logger.warning(
                "embedding_batch_unavailable_falling_back_to_single",
                extra={"status": response.status_code, "texts": len(texts)},
            )
            return await self._embed_one_by_one(texts, task_type, model_path)

        raise EmbeddingProviderError(
            f"Gemini embedding lỗi HTTP {response.status_code}: {response.text[:300]}"
        )

    async def _embed_one_by_one(
        self, texts: list[str], task_type: str, model_path: str
    ) -> EmbeddingResult:
        vectors: list[list[float]] = []
        tokens = 0
        for index, text in enumerate(texts):
            response = await self._post(f"{model_path}:embedContent", self._item(text, task_type))
            if response.status_code != 200:
                raise EmbeddingProviderError(
                    f"Gemini embedding (đơn lẻ, text #{index}) lỗi HTTP "
                    f"{response.status_code}: {response.text[:300]}"
                )
            data = response.json()
            vectors.append((data.get("embedding") or {}).get("values") or [])
            tokens += int((data.get("usageMetadata") or {}).get("promptTokenCount") or 0)

        _validate(vectors, len(texts), self._embedding.dim)
        return EmbeddingResult(
            vectors=vectors,
            tokens_in=tokens,
            model=self._embedding.model,
            dim=self._embedding.dim,
        )

    def _parse(self, data: dict, expected: int) -> EmbeddingResult:
        vectors = [item.get("values") or [] for item in data.get("embeddings") or []]
        _validate(vectors, expected, self._embedding.dim)
        usage = data.get("usageMetadata") or {}
        return EmbeddingResult(
            vectors=vectors,
            tokens_in=int(usage.get("promptTokenCount") or 0),
            model=self._embedding.model,
            dim=self._embedding.dim,
        )


class FakeEmbeddingProvider:
    """Deterministic vectors derived from the text itself.

    Same text in, same vector out, and similar texts share leading bytes — which
    is enough for the pipeline tests (idempotence, batching, cost accounting) to
    be meaningful. It is NOT a semantic model: retrieval *quality* is measured by
    the golden-query harness against a real provider, never here.
    """

    def __init__(self, dim: int, model: str = "fake-embedding") -> None:
        self.dim = dim
        self.model = model
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str], task_type: str) -> EmbeddingResult:
        self.calls.append(list(texts))
        return EmbeddingResult(
            vectors=[self.vector_for(text) for text in texts],
            # ~4 chars per token, matching the estimator used for budgeting.
            tokens_in=sum(max(1, len(text) // 4) for text in texts),
            model=self.model,
            dim=self.dim,
        )

    def vector_for(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        raw = [(digest[i % len(digest)] / 255.0) - 0.5 for i in range(self.dim)]
        norm = math.sqrt(sum(value * value for value in raw)) or 1.0
        return [value / norm for value in raw]


async def build_provider(config: AgentConfig, api_key: str) -> EmbeddingProvider:
    """Provider chosen by published config; the key still comes from the env."""
    provider = config.embedding.provider.lower()
    if provider == "fake":
        return FakeEmbeddingProvider(dim=config.embedding.dim, model=config.embedding.model)
    if provider == "gemini":
        return GeminiEmbeddingProvider(api_key=api_key, config=config)
    raise EmbeddingProviderError(f"embedding.provider không hỗ trợ: {config.embedding.provider}")
