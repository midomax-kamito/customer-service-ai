"""The section models of `AgentConfig`, one class per config area.

Split out of `schemas.py` to keep both modules under the 200-line ceiling; the
root model and its cross-section rules live there. The channel and handoff
sections live in `channel_sections.py` for the same reason.

Hard project rule: if the code needs a number, a threshold, a model id, a price
or a piece of prompt text, it is a field in one of these classes. Nothing
business-facing may be written as a literal in a module. Defaults live in
`defaults.py`.

Secrets are the deliberate exception and stay in the environment: this payload is
readable by every admin user and is dumped into audit diffs.
"""

import logging

from pydantic import Field, field_validator, model_validator

# Re-exported so existing imports of `SectionModel` from this module keep working.
from src.config.section_base import SectionModel

logger = logging.getLogger(__name__)

# Verified 2026-08-21 against qr.sepay.vn/img — the only two templates it honours.
QR_TEMPLATES = frozenset({"compact", "qronly"})
DEFAULT_QR_TEMPLATE = "compact"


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
    # Cap on the text handed to the provider. gemini-embedding-2 accepts 8192
    # tokens; this char budget keeps a pathological description from eating the
    # batch, and is what `build_embedding_text` truncates to.
    max_text_chars: int = Field(4000, ge=200, le=40000)
    # Gemini task types. Indexing and querying use different ones on purpose:
    # asymmetric retrieval scores measurably better than embedding both sides
    # with the same task type.
    task_type_document: str = "RETRIEVAL_DOCUMENT"
    task_type_query: str = "RETRIEVAL_QUERY"
    request_timeout_seconds: int = Field(60, ge=5, le=300)
    max_retries: int = Field(3, ge=0, le=10)
    # Ceiling on batches per worker run so a full re-embed cannot occupy the
    # single worker for an hour; the remainder re-enqueues itself.
    max_batches_per_run: int = Field(20, ge=1, le=1000)
    # H14, measured 2026-08-20 on the real catalogue: retrieval text is dominated
    # by whatever occupies the most characters, and for this shop that was 470
    # characters of SKU codes plus 3.000 characters of near-identical marketing
    # prose. The distinguishing word ("Vợt" vs "Giày" vs "Váy") appeared once.
    # These three knobs exist to keep the signal from being buried.
    #
    # SKU codes carry no meaning a retrieval model can use, and exact SKU lookup
    # is already handled ahead of the vector path by `rag.exact_match_shortcut`.
    include_sku_in_text: bool = False
    # Only the opening of a description says what the product IS; the rest is
    # boilerplate that makes every product look like every other one.
    description_chars: int = Field(600, ge=0, le=20000)
    # Sizes and colours repeat across the catalogue and add little.
    max_options_in_text: int = Field(8, ge=0, le=100)


class RagConfig(SectionModel):
    top_k: int = Field(5, ge=1, le=20)
    max_context_chars: int = Field(6000, ge=500, le=100000)
    # H14 — CALIBRATED, not guessed. Measured 2026-08-20 with gemini-embedding-2
    # over a 34-query Vietnamese golden set on the real catalogue: correct hits
    # scored as low as 0.350, wrong ones as low as 0.411. The two distributions
    # OVERLAP, so this threshold cannot separate good from bad and must not be
    # raised in the hope that it will — its only job is to drop noise when
    # nothing matches. 0.32 sits just under the weakest correct hit.
    # Evidence: plans/reports/phase-02-260820-1442-catalog-sync-rag-completion.md
    min_similarity: float = Field(0.32, ge=0.0, le=1.0)
    include_kb: bool = True
    kb_top_k: int = Field(3, ge=0, le=20)
    # H14: exact SKU / title hits bypass vector search, which Vietnamese
    # diacritic-stripped queries otherwise rank poorly.
    exact_match_shortcut: bool = True
    kb_chunk_chars: int = Field(1200, ge=200, le=8000)
    kb_chunk_overlap_chars: int = Field(150, ge=0, le=2000)
    kb_max_context_chars: int = Field(3000, ge=200, le=100000)
    # How many variants `check_stock` may list back. Enough to answer "còn màu
    # nào" without turning one reply into a catalogue dump.
    max_variants_in_tool_reply: int = Field(12, ge=1, le=100)

    @model_validator(mode="after")
    def _overlap_below_chunk(self) -> "RagConfig":
        if self.kb_chunk_overlap_chars >= self.kb_chunk_chars:
            raise ValueError("rag.kb_chunk_overlap_chars phải nhỏ hơn rag.kb_chunk_chars")
        return self


class TokenSavingConfig(SectionModel):
    max_bot_replies: int = Field(30, ge=1, le=500)
    handoff_keywords: list[str] = Field(default_factory=list)
    smalltalk_enabled: bool = True
    smalltalk_templates: list[str] = Field(default_factory=list)
    history_window: int = Field(12, ge=2, le=100)
    summary_enabled: bool = True
    summary_trigger_turns: int = Field(20, ge=4, le=200)
    # Ceiling on the transcript handed to the summary model. Summarising a
    # summary loses the facts that matter, so the input is capped rather than
    # the work being split.
    summary_max_input_chars: int = Field(12_000, ge=1000, le=200_000)


class BudgetConfig(SectionModel):
    daily_token_budget_default: int = Field(2_000_000, ge=0)
    # What to do once the budget is spent: keep serving, hand to a human, or stop.
    over_budget_action: str = Field("handoff", pattern="^(continue|handoff|block)$")
    # C2: preview and scenario conversations spend against their own ceiling, so
    # a runaway test cannot silence the bot for real customers.
    #
    # Sized for a full Phase 06 sweep: 20 scenarios x ~40k tokens is roughly
    # 800k, and this is a DAILY ceiling shared by every sandbox conversation on
    # a channel. At the old 200k a single sweep exhausted it part-way through and
    # the remaining scenarios were handed off by the budget guard — which the
    # publish screen then read as prompt regressions.
    sandbox_daily_token_budget: int = Field(3_000_000, ge=0)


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
    # Measured 2026-08-21 against qr.sepay.vn/img: only `compact` (19.2 kB, shows
    # the account details) and `qronly` (2.3 kB, bare square) are real templates.
    # Every other value — including the `compact2` this field used to default to —
    # returns the same 5.2 kB default image, so a typo silently changed the QR the
    # customer saw.
    qr_template: str = "compact"
    transfer_content_template: str = "{order_code}"

    @field_validator("qr_template", mode="before")
    @classmethod
    def _known_template(cls, value: object) -> str:
        """Coerce, do not reject.

        A `pattern=` here would be stricter but it would also make every payload
        published before this discovery UNLOADABLE — including the live one,
        which carried `compact2`. Config payloads are stored data, so tightening
        a rule has to keep old rows readable or the app stops booting on deploy.

        Anything unrecognised becomes `compact`: SePay was already ignoring it and
        serving its own default, so this replaces an invisible fallback with an
        explicit choice, and the WARNING tells an admin it happened.
        """
        text = str(value or "").strip().lower()
        if text in QR_TEMPLATES:
            return text
        logger.warning(
            "payment_qr_template_unknown", extra={"value": text, "coerced_to": DEFAULT_QR_TEMPLATE}
        )
        return DEFAULT_QR_TEMPLATE


class SyncConfig(SectionModel):
    haravan_cron: str = "*/15 * * * *"
    # Verified 2026-08-20 against the live store: the API silently clamps `limit`
    # to 50 even though the docs advertise 250. The bound stays at 250 so a
    # config payload published before that discovery still validates; the client
    # clamps to `HARAVAN_MAX_PAGE_SIZE`.
    page_size: int = Field(50, ge=1, le=250)
    full_sync_hour: int = Field(3, ge=0, le=23)
    webhook_enabled: bool = False
    # M19: abort a full sync that would deactivate more than this share of the
    # catalogue — a truncated API page must not wipe the shop.
    mass_deactivation_abort_pct: float = Field(20.0, ge=0.0, le=100.0)
    # Leaky bucket mirroring Haravan's own (80 burst / 4 rps). Deliberately set
    # below 4 so Phase 03's order pushes still have headroom in the same bucket.
    rate_limit_rps: float = Field(3.0, gt=0.0, le=10.0)
    rate_limit_burst: int = Field(80, ge=1, le=500)
    request_timeout_seconds: int = Field(30, ge=5, le=300)
    max_retries: int = Field(5, ge=0, le=10)
    # Overlap window subtracted from the last successful run before asking for
    # `updated_at_min`: clock skew between us and Haravan must not drop edits.
    incremental_overlap_minutes: int = Field(10, ge=0, le=1440)
    # Guard against a runaway pager (a page cursor that never advances).
    max_pages_per_run: int = Field(500, ge=1, le=10000)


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


class TrainingConfig(SectionModel):
    """Phase 06: teaching the bot from corrections, and testing it with scenarios.

    Every number here is a spending decision. Few-shot examples ride along in
    EVERY prompt once enabled, and a scenario run pays a model to play both sides
    of a conversation — so the ceilings are config an operator can lower without
    a deploy, and `few_shot_enabled=false` is the whole rollback plan.
    """

    few_shot_enabled: bool = True
    # Small on purpose: examples are charged on every turn, and past three the
    # model starts imitating the examples instead of answering the question.
    few_shot_top_k: int = Field(3, ge=0, le=20)
    # Same calibration story as `rag.min_similarity`, and the same caveat: this
    # only drops noise, it cannot separate a good example from a bad one.
    few_shot_min_similarity: float = Field(0.32, ge=0.0, le=1.0)
    # Ceiling on the example block. Counted inside `rag.max_context_chars`, and
    # trimmed BEFORE the catalogue block when the two do not both fit — the
    # catalogue is what stops the bot inventing products, so it wins.
    few_shot_max_chars: int = Field(1500, ge=0, le=20000)

    # Empty falls back to `llm.summary_model`, then `llm.model`. The simulated
    # customer says one short sentence at a time and needs no reasoning budget,
    # so the cheapest model in the sheet is the right one.
    scenario_model: str = ""
    # Low, not zero: an identical customer every run hides flakiness rather than
    # removing it, but a chatty one makes assertions unrepeatable.
    scenario_temperature: float = Field(0.2, ge=0.0, le=2.0)
    scenario_max_output_tokens: int = Field(256, ge=32, le=4096)
    scenario_default_max_turns: int = Field(8, ge=1, le=50)
    # Hard ceiling a scenario definition may not exceed, whatever an editor types.
    scenario_turn_limit: int = Field(20, ge=1, le=100)
    # Per-run ceilings (PER SCENARIO, not per batch — a 20-scenario sweep can
    # cost 20x this). BOTH are checked after every turn; whichever is hit first
    # ends the run with `aborted_budget`, which is a result, not an error.
    #
    # SIZED, not guessed: 8 turns x 2 model calls, with a RAG context of a few
    # thousand tokens each, lands around 40k. The previous 200k default was
    # larger than `budget.sandbox_daily_token_budget` itself, so one run could
    # exhaust the whole day's sandbox allowance and every later run in the sweep
    # would be handed off by the budget guard and recorded as a FAILURE — a
    # regression warning on the publish screen that nothing was actually wrong
    # with.
    scenario_budget_tokens: int = Field(50_000, ge=0)
    scenario_budget_vnd: float = Field(5_000.0, ge=0)
    # One worker process, so this is how many scenarios share it. Above ~4 the
    # runs mostly wait on the same provider rate limit.
    scenario_concurrency: int = Field(2, ge=1, le=16)
    # How long a run may sit in each state before the recovery sweep closes it.
    # Two windows, not one: a run that has STARTED (it has a conversation) is
    # stuck if it has not finished within the hour, while a run still QUEUED
    # behind a busy worker is simply waiting, and killing it at the same cutoff
    # cancelled work that had done nothing wrong.
    scenario_stale_run_hours: int = Field(1, ge=1, le=72)
    scenario_queued_run_hours: int = Field(6, ge=1, le=168)
    # `llm_judge` sends a transcript to the provider to be scored on wording. Off
    # by default: it costs money, it is not reproducible, and its verdict is soft.
    llm_judge_enabled: bool = False


class LimitsConfig(SectionModel):
    rate_limit_public_per_minute: int = Field(60, ge=1, le=10000)
    rate_limit_admin_per_minute: int = Field(300, ge=1, le=10000)
    rate_limit_login_per_minute: int = Field(5, ge=1, le=100)
    # Provider webhooks (Meta, SePay, Haravan) deliver from a small pool of IPs,
    # so the public per-IP bucket is exactly the wrong shape for them: a busy
    # Page or a retry storm blows through 60/min and every 429 is a FAILED
    # DELIVERY. An hour of those and Meta unsubscribes the endpoint, taking the
    # shop's Messenger offline. These requests are already authenticated by HMAC,
    # so the limit here is a flood ceiling, not an access control.
    rate_limit_webhook_per_minute: int = Field(6000, ge=1, le=100000)
    max_message_chars: int = Field(2000, ge=50, le=20000)
    # Origins allowed to embed the web widget. EMPTY MEANS SAME-ORIGIN ONLY,
    # which is the safe default: the deployment in `docker/Caddyfile` serves the
    # widget and the API from one host, so a fresh install needs no entry here
    # and an accidental empty list never becomes "allow the whole internet".
    widget_allowed_origins: list[str] = Field(default_factory=list)
    # How long a signed widget session stays valid. Short enough that a stolen
    # token expires, long enough that a customer who wanders off keeps their
    # chat; the widget silently asks for a new session when this lapses.
    widget_session_ttl_minutes: int = Field(720, ge=5, le=43200)
    # Per-IP throttles on the public widget surface. Chat is the expensive one
    # (it spends LLM tokens), session creation is cheap but is what an attacker
    # would loop on to mint conversations.
    widget_chat_per_minute: int = Field(12, ge=1, le=600)
    widget_session_per_minute: int = Field(10, ge=1, le=600)
    # How many past turns the server hands back when a returning customer
    # reopens the widget. The client never supplies history — this is the ONLY
    # source of it.
    widget_history_turns: int = Field(20, ge=0, le=200)
    # C2 housekeeping: preview conversations are deleted after this many days so
    # they cannot pile up behind the dashboard's sandbox filter.
    preview_retention_days: int = Field(7, ge=1, le=365)
    # Knowledge base upload ceilings. A document is stored as text, so these are
    # about keeping one paste from blowing up the embedding bill.
    kb_max_upload_bytes: int = Field(1_000_000, ge=1000, le=50_000_000)
    kb_max_document_chars: int = Field(200_000, ge=500, le=5_000_000)
    # Minimum length for an admin-portal password. Config, not a constant: the
    # shop's own policy changes, and raising a floor should not need a deploy.
    # The upper bound stops someone setting a floor above bcrypt's 72-byte
    # ceiling, which would make every password unsettable.
    admin_password_min_length: int = Field(10, ge=8, le=72)

    @field_validator("widget_allowed_origins", mode="after")
    @classmethod
    def _normalise_origins(cls, value: list[str]) -> list[str]:
        """Origins compare exactly against the browser `Origin` header.

        Trailing slashes and mixed case are the two ways an operator types an
        origin that then silently never matches, so they are normalised here
        rather than debugged later.
        """
        return [origin.strip().rstrip("/").lower() for origin in value if origin.strip()]
