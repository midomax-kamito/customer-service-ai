"""The section models of `AgentConfig`, one class per config area.

Split out of `schemas.py` to keep both modules under the 200-line ceiling; the
root model and its cross-section rules live there.

Hard project rule: if the code needs a number, a threshold, a model id, a price
or a piece of prompt text, it is a field in one of these classes. Nothing
business-facing may be written as a literal in a module. Defaults live in
`defaults.py`.

Secrets are the deliberate exception and stay in the environment: this payload is
readable by every admin user and is dumped into audit diffs.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SectionModel(BaseModel):
    # Reject unknown keys so a typo in a draft fails at publish, not at runtime.
    model_config = ConfigDict(extra="forbid")


class GeneralConfig(SectionModel):
    # M23: one global display timezone, not per workspace.
    timezone: str = "Asia/Ho_Chi_Minh"


class PersonaConfig(SectionModel):
    system_prompt: str = ""
    closing_script: list[str] = Field(default_factory=list)
    hard_rules: list[str] = Field(default_factory=list)
    max_sentences: int = Field(4, ge=1, le=20)
    allow_markdown: bool = False


class LlmConfig(SectionModel):
    """M18: no auto-failover. Switching provider or model is a config publish,
    which keeps the change auditable and the cost model honest."""

    provider: str = "gemini"
    model: str = ""
    temperature: float = Field(0.3, ge=0.0, le=2.0)
    max_output_tokens: int = Field(1024, ge=64, le=32768)
    summary_model: str = ""
    prompt_caching_enabled: bool = False


class ModelPrice(SectionModel):
    input_per_1m_usd: float = Field(0.0, ge=0)
    output_per_1m_usd: float = Field(0.0, ge=0)
    cached_input_per_1m_usd: float = Field(0.0, ge=0)


class PricingConfig(SectionModel):
    """H12: a map keyed by model id, so chat / summary / embedding can each be
    costed at their own rate instead of everything inheriting one flat sheet."""

    models: dict[str, ModelPrice] = Field(default_factory=dict)
    embedding_per_1m_usd: float = Field(0.0, ge=0)
    usd_to_vnd: float = Field(25000.0, gt=0)


class EmbeddingConfig(SectionModel):
    provider: str = "gemini"
    model: str = ""
    dim: int = Field(768, ge=64, le=4096)
    batch_size: int = Field(64, ge=1, le=512)


class RagConfig(SectionModel):
    top_k: int = Field(5, ge=1, le=20)
    max_context_chars: int = Field(6000, ge=500, le=100000)
    min_similarity: float = Field(0.35, ge=0.0, le=1.0)
    include_kb: bool = True
    kb_top_k: int = Field(3, ge=0, le=20)
    # H14: exact SKU / title hits bypass vector search, which Vietnamese
    # diacritic-stripped queries otherwise rank poorly.
    exact_match_shortcut: bool = True


class TokenSavingConfig(SectionModel):
    max_bot_replies: int = Field(30, ge=1, le=500)
    handoff_keywords: list[str] = Field(default_factory=list)
    smalltalk_enabled: bool = True
    smalltalk_templates: list[str] = Field(default_factory=list)
    history_window: int = Field(12, ge=2, le=100)
    summary_enabled: bool = True
    summary_trigger_turns: int = Field(20, ge=4, le=200)


class BudgetConfig(SectionModel):
    daily_token_budget_default: int = Field(2_000_000, ge=0)
    # What to do once the budget is spent: keep serving, hand to a human, or stop.
    over_budget_action: str = Field("handoff", pattern="^(continue|handoff|block)$")


class OrdersConfig(SectionModel):
    reservation_ttl_minutes: int = Field(15, ge=1, le=1440)
    max_qty_per_item: int = Field(10, ge=1, le=1000)
    max_items_per_order: int = Field(20, ge=1, le=200)
    order_code_prefix: str = "DH-"
    # M16: 10 random base32 chars — the legacy sequential number was enumerable.
    order_code_length: int = Field(10, ge=6, le=32)
    push_to_haravan: bool = False
    haravan_push_trigger: str = Field("on_paid", pattern="^(on_create|on_paid|manual)$")
    # H9: 24h matches Vietnamese bank-transfer habits; must exceed the reservation TTL.
    payment_timeout_minutes: int = Field(1440, ge=5, le=20160)
    # M16: per-order lookup throttle, counted in the database so it survives a Redis outage.
    lookup_max_attempts: int = Field(5, ge=1, le=100)
    lookup_lockout_minutes: int = Field(30, ge=1, le=1440)
    # H9: alert on orders stuck awaiting payment after SePay exhausted its retries.
    pending_payment_alert_hours: int = Field(6, ge=1, le=720)

    @model_validator(mode="after")
    def _timeout_exceeds_reservation(self) -> "OrdersConfig":
        if self.payment_timeout_minutes <= self.reservation_ttl_minutes:
            raise ValueError(
                "orders.payment_timeout_minutes phải lớn hơn orders.reservation_ttl_minutes"
            )
        return self


class PaymentConfig(SectionModel):
    provider: str = "sepay"
    bank_code: str = ""
    account_number: str = ""
    sub_account: str = ""
    # C5: HMAC-only by default. An API-key mode alone lets a forged callback flip
    # an order to paid, so it is opt-in and admin-gated.
    webhook_auth_mode: str = Field("hmac", pattern="^(hmac|api_key|both)$")
    qr_template: str = "compact2"
    transfer_content_template: str = "{order_code}"


class HandoffConfig(SectionModel):
    enabled: bool = True
    # M21: Messenger takeover fields land in the Phase 05 migration, after the
    # Conversation Routing behaviour is verified against the live API.
    notify_targets: list[str] = Field(default_factory=list)
    web_widget_ask_phone: bool = True


class SyncConfig(SectionModel):
    haravan_cron: str = "*/15 * * * *"
    page_size: int = Field(250, ge=1, le=250)
    full_sync_hour: int = Field(3, ge=0, le=23)
    webhook_enabled: bool = False
    # M19: abort a full sync that would deactivate more than this share of the
    # catalogue — a truncated API page must not wipe the shop.
    mass_deactivation_abort_pct: float = Field(20.0, ge=0.0, le=100.0)


class RuntimeConfig(SectionModel):
    # M17: the lock must outlive the slowest turn, and be renewed during it.
    conversation_lock_ttl_seconds: int = Field(90, ge=10, le=600)
    conversation_lock_renew_seconds: int = Field(30, ge=5, le=300)
    # H8: the queue is at-most-once, so retries are bounded and failures are
    # recorded in Postgres rather than retried forever.
    task_max_retries: int = Field(3, ge=0, le=20)
    task_retry_backoff_seconds: int = Field(30, ge=1, le=3600)

    @model_validator(mode="after")
    def _renew_before_expiry(self) -> "RuntimeConfig":
        if self.conversation_lock_renew_seconds >= self.conversation_lock_ttl_seconds:
            raise ValueError(
                "runtime.conversation_lock_renew_seconds phải nhỏ hơn conversation_lock_ttl_seconds"
            )
        return self


class LimitsConfig(SectionModel):
    rate_limit_public_per_minute: int = Field(60, ge=1, le=10000)
    rate_limit_admin_per_minute: int = Field(300, ge=1, le=10000)
    rate_limit_login_per_minute: int = Field(5, ge=1, le=100)
    max_message_chars: int = Field(2000, ge=50, le=20000)
