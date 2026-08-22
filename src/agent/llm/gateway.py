"""Turn published config into a chat model the orchestrator can run.

Thin on purpose. Pydantic AI already owns the tool-calling loop, the streaming
and the token accounting (all four verified against the live API on 2026-08-21 —
see `plans/reports/verify-260821-0822-pydantic-ai-llm-pricing.md`), so this
module's whole job is: read `config.llm`, hand back a `Model`, and keep the
construction in ONE place.

M18 — there is deliberately no automatic failover. When the provider is down or
out of quota the orchestrator apologises and hands to a human. Silently retrying
a turn on a second provider would re-run tools that already had side effects
(`reserve_stock` claims stock), and nobody would know which model answered.
Changing provider is a config publish, which is auditable.
"""

import logging

from pydantic_ai.models import Model
from pydantic_ai.models.google import GoogleModel, GoogleModelSettings
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.settings import ModelSettings

from src.app.settings import get_settings
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)

PROVIDER_GEMINI = "gemini"

# Set by tests (and by the scenario runner in Phase 06) to keep the suite off the
# network. Nothing in `src` writes to it.
_model_override: Model | None = None


class LlmNotConfiguredError(RuntimeError):
    """Raised naming the missing setting rather than letting `None` reach the API."""


def set_model_override(model: Model | None) -> None:
    global _model_override
    _model_override = model


def build_chat_model(config: AgentConfig, *, model_id: str | None = None) -> Model:
    """The model named by config, or the test override when one is installed."""
    if _model_override is not None:
        return _model_override

    provider = config.llm.provider
    name = model_id or config.llm.model
    if not name:
        raise LlmNotConfiguredError("llm.model chưa được đặt trong config")
    if provider != PROVIDER_GEMINI:
        raise LlmNotConfiguredError(f"Chưa hỗ trợ provider '{provider}'")

    api_key = get_settings().chat_api_key
    if not api_key:
        raise LlmNotConfiguredError("Thiếu LLM_API_KEY (hoặc EMBEDDING_API_KEY) trong .env")
    return GoogleModel(name, provider=GoogleProvider(api_key=api_key))


def build_model_settings(
    config: AgentConfig,
    *,
    max_output_tokens: int | None = None,
    temperature: float | None = None,
):
    """Per-call knobs.

    `GoogleModelSettings` only when the model is Google's; a `FunctionModel` in a
    test would reject provider-specific keys. The overrides exist for callers
    that are not the customer-facing turn — the Phase 06 simulated customer runs
    colder and shorter than the sales agent does.
    """
    common = {
        "temperature": config.llm.temperature if temperature is None else temperature,
        "max_tokens": max_output_tokens or config.llm.max_output_tokens,
    }
    if _model_override is not None:
        return ModelSettings(**common)
    return GoogleModelSettings(**common)


def summary_model_id(config: AgentConfig) -> str:
    """Which model summarises. Falls back to the chat model rather than to a
    hardcoded name, so a config with only `llm.model` set still works."""
    return config.llm.summary_model or config.llm.model
