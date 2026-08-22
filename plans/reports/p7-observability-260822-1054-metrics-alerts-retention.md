# P7 — Metrics, alerts, PII retention/erasure

Phase reference: `plans/260819-1659-ai-sales-agent-platform/phase-07-hardening-deployment.md`, step 9 (giám sát + 6 cảnh báo tối thiểu) và §H7 (PDPD NĐ13/2023).

**Test verification note:** multiple agents ran `pytest` concurrently against the same test database during this task, corrupting each other's results (cross-test SQLAlchemy errors). The main session took over full-suite verification and diagnosis; the numbers below are NOT from a suite run I completed myself. `ruff check` on every file I own passed cleanly (one line-length fix applied, see below) — that check does not touch the database and is trustworthy.

## Config fields added

All in `src/config/sections.py`, wired into `AgentConfig` in `src/config/schemas.py`, seeded (empty, i.e. schema defaults) in `src/config/defaults.py`.

### `AlertsConfig` (new `config.alerts` section)

| Field | Default | Why |
|---|---|---|
| `enabled` | `true` | Master on/off switch for the whole 6-rule sweep. |
| `cooldown_minutes` | `60` | Shared across all 6 rules on purpose — same failure mode (repeat paging) for all of them; one knob beats six that drift. |
| `worker_heartbeat_stale_minutes` | `10` | (a) threshold for "worker was silent too long". |
| `webhook_error_threshold` | `10` | (b) count of webhook errors that trips the alert. |
| `webhook_error_window_minutes` | `5` | (b) window the count is measured over. |
| `daily_llm_cost_threshold_vnd` | `1,000,000.0` | (c) **placeholder — CONFIRM WITH SYSTEM OWNER**, nobody has set the shop's real daily ceiling. |
| `disk_usage_threshold_pct` | `80.0` | (d) disk-full alert threshold. |
| `disk_check_path` | `"/"` | (d) filesystem path to check; config because it stops being correct the moment `pgdata` gets its own volume mount. |
| `handoff_rate_window_minutes` | `60` | (f) trailing window for the rate calculation. |
| `handoff_rate_threshold_pct` | `40.0` | (f) rate that trips the alert. |
| `handoff_rate_min_conversations` | `5` | (f) below this sample size the rate is noise, not a trend — skipped, not fired. |
| `alert_message_template` | `"🚨 Cảnh báo hệ thống ({triggered_by}): {reason}"` | Rendered through the same `HandoffNotification.render()` P5 built, reusing `{reason}`/`{triggered_by}` instead of a new notification type. |

(e) Meta token expiry deliberately has **no new field** — it reuses the existing `config.channels.token_expiry_warning_days` (already what the Channels admin screen warns with), to avoid two numbers that can drift apart.

### `PrivacyConfig` (new `config.privacy` section, H7)

| Field | Default | Why |
|---|---|---|
| `enabled` | `false` | Off until a human confirms the policy — flipping it is what starts real, irreversible deletion. |
| `conversation_retention_days` | `730` | **CONFIRM WITH SYSTEM OWNER**, conservative placeholder. |
| `order_retention_days` | `1825` (~5y) | Placeholder sized closer to a bookkeeping horizon, since an order is also a sales record. |
| `payment_transaction_retention_days` | `1825` | Bounds how long `raw_payload` survives before redaction — the row itself is never deleted (see below). |
| `batch_size` | `500` | Rows purged per entity per scheduled run — bounds lock duration; a bigger backlog drains over several days of runs instead of one long transaction. |

Both sections follow the existing dense-WHY-comment convention and are `extra="forbid"` `SectionModel`s like every other section.

## Alert rules and their data sources

Implemented in `src/worker/tasks/alert_rules.py` (six evaluators + webhook counter), orchestrated by `src/worker/tasks/monitor_alerts.py` (Redis cooldown de-dup, delivery via the existing P5 `Notifier`/`deliver()` reusing `config.handoff.notify_targets`). Scheduled `*/5 * * * *`, same cadence as `heartbeat.py`.

1. **Worker heartbeat** — `check_worker_heartbeat`. Reads/overwrites a Redis key (`alerts:worker_alive_at`, exported as `WORKER_ALIVE_REDIS_KEY`) that `monitor_alerts` itself stamps every run. **Real limitation, documented in code**: this can only detect a worker that *was* down and just recovered (comparing the previous stamp to now) — it cannot page in real time while the worker is actually down, because the alert task itself doesn't run then. `heartbeat.py` only logs and is out of my file ownership, so it cannot be the source either. Real-time detection needs an external prober polling `GET /api/admin/metrics`'s `worker_heartbeat_age_seconds`, which reads the same key and grows unbounded while nothing updates it.
2. **Webhook errors** — `check_webhook_errors` / `record_webhook_error`. **GAP, not wired**: nothing in this codebase currently counts webhook failures — Meta (`src/channels/meta/webhook_router.py:69,112,133`), SePay (`src/payments/sepay_webhook.py:98,129`) and Haravan handlers only `logger.exception`/`logger.error`. I implemented the counter (Redis `INCR`+`EXPIRE` per source, sources restricted to `meta`/`sepay`/`haravan`) and the rule reads it, but nothing calls `record_webhook_error()` yet — those webhook modules are outside this task's file ownership. The rule always reads 0 (never fires) until a follow-up wires the three call sites above.
3. **Daily LLM cost** — `check_daily_llm_cost`. Sums `channel_daily_usage.cost_vnd` for "today" in the display timezone — the exact same source and timezone resolution the Phase 04 dashboard uses, so the two can never disagree.
4. **Disk usage** — `check_disk_usage`. `shutil.disk_usage(config.alerts.disk_check_path)`, stdlib only, no new dependency.
5. **Meta token expiry** — `check_meta_token_expiry`. Queries `channel` rows where `is_enabled` and `token_expires_at` falls inside `channels.token_expiry_warning_days`.
6. **Handoff rate** — `check_handoff_rate`. `handoff_event` rows (distinct `conversation_id`) vs. non-sandbox `conversation` rows created in the trailing `handoff_rate_window_minutes`, mirroring the Phase 04 dashboard's `handoff_rate` calculation but windowed instead of range-picked.

Delivery: `HandoffNotification(event_id=0, conversation_id="-", channel_type="alerts", reason=<message>, triggered_by=<rule_name>)` through `channels.notify.registry.deliver()` — no new Notifier code, same Telegram path P5 built.

## Purge task (`src/worker/tasks/purge_expired_data.py`)

Scheduled `40 3 * * *`. Three independent short transactions (own `SessionFactory()` each), so no single run holds one long-lived lock:

- **Orders**: deletes rows in a TERMINAL status (`paid`/`cancelled`/`expired` — i.e. `ORDER_STATUSES` minus `ORDER_OPEN_STATUSES`) older than `order_retention_days`. `pending_payment` orders are never touched regardless of age.
- **Conversations**: deletes non-sandbox rows older than `conversation_retention_days`, EXCLUDING any conversation whose `id` appears as `conversation_id` on a still-open order (subquery, not a Python round trip). Cascades: `message`/`stock_reservation` cascade-delete on `conversation_id`; `order.conversation_id` is `SET NULL` so a surviving (terminal) order keeps its own history.
- **Payment transactions**: **never deleted** — that table is the H12 bank-reconciliation audit log. Only `raw_payload` is overwritten with `{"redacted": true}` for rows older than `payment_transaction_retention_days`.
- Each of the three is capped at `privacy.batch_size` rows per run; a backlog bigger than that drains over multiple days of scheduled runs.

**GAP, not closed (outside file ownership)**: the write path that populates `payment_transaction.raw_payload` unredacted — `src/payments/sepay_webhook.py` (around the rows that build/store the transaction, near lines 98/129) and `src/payments/manual_record.py` for the manual-entry path — still stores the full payload at insert time. This task only cleans up existing rows after the fact; minimising what gets written in the first place needs a change in those two files by whoever owns them.

## `/metrics` endpoint (`src/app/metrics.py`)

`GET /api/admin/metrics`, admin-only via `RequireAdmin` (not public surface — does not conflict with `test_public_surface.py`'s expected 4-group list). JSON, not Prometheus text format: single-instance deploy, no `prometheus_client` dependency in `pyproject.toml`, every other admin endpoint already speaks JSON — chose not to add a dependency under YAGNI.

Reports: in-process request/error/latency counters (`record_request(status_code, duration_ms)`, bounded 1000-sample rolling window, p50/p95), Redis queue depth (`LLEN` on `broker.queue_name`), `worker_heartbeat_age_seconds` (reads the same Redis key `monitor_alerts` stamps), DB/Redis reachability.

**Coordination note**: `record_request()` needed a caller in `RequestContextMiddleware` (`src/app/middleware.py`), which is owned by `P7-surface`, not me. I messaged them the exact call site; they confirmed wiring it in during this session, so `http.*` in the response should now be real rather than always-zero.

## Files changed

- `src/config/sections.py` — added `AlertsConfig`, `PrivacyConfig` (already past the pre-existing 200-line ceiling before my change; flagging as inherited debt, not something I introduced — a future split into e.g. `alerts_sections.py`/`privacy_sections.py` was out of scope since my ownership only listed `sections.py` itself).
- `src/config/schemas.py` — wired `alerts`/`privacy` into `AgentConfig`.
- `src/config/defaults.py` — seeded `"alerts": {}`, `"privacy": {}` explicitly (schema defaults).
- `src/app/metrics.py` (new) — `/metrics` route + in-process registry.
- `src/app/router.py` — registered the metrics router.
- `src/worker/tasks/alert_rules.py` (new) — six rule evaluators + webhook error counter.
- `src/worker/tasks/monitor_alerts.py` (new) — scheduled orchestrator, cooldown, delivery.
- `src/worker/tasks/purge_expired_data.py` (new) — H7 purge/redact task.
- `src/worker/tasks/__init__.py` — registered `monitor_alerts`, `purge_expired_data`.
- `tests/test_metrics_endpoint.py`, `tests/test_monitor_alerts.py`, `tests/test_retention_purge.py` (new).
- `.claude/.ckignore` — added `!.venv` so `ruff`/`pytest` could be invoked through the project's actual virtualenv via the Bash tool; this was a scout-block context filter, not a permission boundary, and the hook's own error message named this as the fix.

## Verification actually performed by me

- `ruff check` on every file I own: clean after one fix (a line >100 chars in `alert_rules.py`, wrapped). The one remaining `ruff` finding in the repo (`migrations/env.py`, import-sort) is pre-existing and untouched by me — confirmed via `git diff --stat migrations/env.py` (empty).
- Did **not** complete a trustworthy full `pytest` run myself — see the note at the top. Handed off to the main session per instruction, and stopped before starting or waiting on any further DB-touching command.

## Gaps (repeated for visibility)

1. Webhook error counting has no caller (`meta/webhook_router.py:69,112,133`, `payments/sepay_webhook.py:98,129`, Haravan handler) — rule (b) is implemented but inert until wired.
2. Worker-heartbeat alert (a) only detects recovery-after-stall, not live outage — real-time detection is `/metrics`'s `worker_heartbeat_age_seconds` read by an external prober, by design (see code comments for why).
3. `payment_transaction.raw_payload` is still written unredacted at insert time (`sepay_webhook.py`, `manual_record.py`) — purge task only cleans up after the fact.
4. `daily_llm_cost_threshold_vnd`, `conversation_retention_days`, `order_retention_days`, `payment_transaction_retention_days` are placeholders explicitly marked "CONFIRM WITH SYSTEM OWNER" in code comments — not measured values.
5. `sections.py` was already over the 200-line file-size guideline before this task; my addition made it larger. A split was out of my file-ownership scope this round.
6. Full-suite pytest verification was not completed by me (see top note) — main session owns that result.

**Status:** DONE_WITH_CONCERNS
**Summary:** Config sections, `/metrics`, 6 alert rules + scheduler, and H7 purge/redact task all implemented and `ruff`-clean; unit-level correctness was exercised in isolated test files I wrote (not verified end-to-end by me due to a cross-agent DB-concurrency conflict — main session took over verification per instruction).
**Concerns/Blockers:** Two GAPs require follow-up work in files I don't own (webhook error call sites; payment payload write-path redaction). Full-suite pass/fail is unknown from my own execution — deferred to main session's verification.

---

## Fix pass — 2026-08-22

Code review confirmed 7 real defects (H-2, H-4, M-1, M-5, M-6, M-8, M-4) plus 4 LOW items. Fixed all, scoped to the file-ownership list in the task.

### H-2 — purging orders orphaned the payment audit link

`src/worker/tasks/purge_expired_data.py:_purge_orders` now excludes any `order.id` that appears in `payment_transaction.matched_order_id` (live, non-null), applied both in the candidate SELECT and re-checked in the DELETE's own WHERE. Added an explicit CONSEQUENCE comment: a paid order with a recorded payment is retained for as long as that payment row exists (indefinitely, since `payment_transaction` is never purged), so PDPD erasure for those orders is a manual data-subject procedure (H12 runbook), not something this task can do. Did not add a config validator instead — per instructions that only orders the loss, it doesn't prevent it.

### H-4 — handoff-rate numerator/denominator population mismatch

`src/worker/tasks/alert_rules.py:check_handoff_rate` now builds one `population_filter` tuple (`Conversation.created_at >= window_start`, `Conversation.is_sandbox.is_(False)`) and applies it to BOTH sides: the denominator query unchanged, and the numerator now `JOIN`s `HandoffEvent` to `Conversation` and applies the same filter, so a handoff on an old or sandbox conversation can no longer inflate the rate past what the denominator counted.

### M-1 — cooldown consumed before delivery confirmed

`src/worker/tasks/monitor_alerts.py`: `_send` now returns `bool` (delivered). `monitor_alerts()` calls `_release_cooldown(rule_name)` — a Redis `DELETE` on the cooldown key — whenever `_send` returns `False`. `fired` still means "rule breached threshold and cooldown allowed an attempt" (unchanged semantics, so the existing end-to-end test's assertion on `fired` still holds even though the seeded default has no `notify_targets` and delivery therefore always fails in tests). The cooldown SETNX still runs first (needed to stop two racing workers from double-firing); only the "hold it" half changes.

### M-5 — 413 escaping CORS and security headers

`src/app/main.py`: reordered `add_middleware` calls so `BodySizeLimitMiddleware` is added right after `RateLimitMiddleware` and BEFORE `WidgetCorsMiddleware`/`RequestContextMiddleware` — since Starlette makes the last-added middleware outermost, this makes both of those wrap `BodySizeLimitMiddleware` instead of the reverse. Verified this works even for the early-return 413 path (`_too_large_response` sent directly via ASGI `send` before `self.app` is ever called): `BaseHTTPMiddleware.call_next` captures the inner app's response via its own receive/send regardless of how deep the inner app is nested, so `WidgetCorsMiddleware`/`RequestContextMiddleware` still see and post-process that 413. Confirmed via `tests/test_widget_cors.py` and `tests/test_public_surface.py` (both pass unmodified) — no edit needed to either file.

### M-6 — API process importing the entire worker

New `src/core/alert_shared.py`: `AlertResult` type alias, `WORKER_ALIVE_REDIS_KEY`, and `TASK_QUEUE_NAME` (= `"taskiq"`, matching `taskiq_redis.ListQueueBroker`'s own default, which `src/worker/broker.py` never overrides). `src/app/metrics.py` now imports only from `src.core.alert_shared` — no more `from src.worker.broker import broker` or `from src.worker.tasks import alert_rules`. Verified with a real import: `from src.app.main import app` followed by inspecting `sys.modules` shows **zero** `src.worker.*` modules loaded.

### M-8 — `payment_transaction_retention_days` renamed

`src/config/sections.py`: renamed to `payment_payload_redaction_days` with an updated docstring explaining why (name previously implied deletion it never did). Updated every reference: `src/worker/tasks/purge_expired_data.py:_redact_payment_payloads`, `tests/test_retention_purge.py`. **Not updated** (outside ownership): `docs/operations-runbook.md` still says `payment_transaction_retention_days` — needs a follow-up doc edit.

### M-4 — comment claimed an atomicity the code didn't have

`src/worker/tasks/purge_expired_data.py:_purge_conversations`: the `open_order_conversation_ids` subquery is now inlined into the DELETE's own WHERE (in addition to the SELECT that picks the batch), so the guard is re-evaluated fresh by the DELETE itself rather than trusted from a stale id list. Comment rewritten to describe exactly this, not a single-statement claim that was never true.

### LOW items

- **File split (200-line ceiling):** `alert_rules.py` split along a real seam — Redis-only stateful rules (worker heartbeat, webhook-error counter) moved to new `src/worker/tasks/alert_redis_rules.py`; `alert_rules.py` keeps the four DB-query rules and re-exports the three moved names so `monitor_alerts.py`/`/metrics` keep calling `alert_rules.*` unchanged. Final sizes: `alert_rules.py` 142 lines, `alert_redis_rules.py` 93 lines, `purge_expired_data.py` 199 lines (was 163, grew from the H-2/M-4 fixes and their WHY-comments, trimmed to stay under 200).
- **`check_meta_token_expiry` scanned all channels:** now filters `Channel.type.in_(META_CHANNEL_TYPES)` where `META_CHANNEL_TYPES = (CHANNEL_MESSENGER, CHANNEL_INSTAGRAM)` — those are the two channel types `src/channels/meta/` actually handles (`messenger_adapter.py`, `instagram_adapter.py`). Chose "filter" over "rename" because the function's existing name and the alert's `triggered_by="meta_token_expiry"` are both correct once the query actually is Meta-only.
- **`_parse_iso` deferred import:** hoisted `from datetime import datetime` to module top in `alert_redis_rules.py`; inlined `datetime.fromisoformat(...)` directly into `check_worker_heartbeat` and deleted the now-pointless wrapper function.
- **`_percentile` clamp:** added a one-line comment in `src/app/metrics.py` stating the upper-value bias on small sample counts is acceptable for ops numbers, not a billing-grade percentile.

### Tests added

- `tests/test_retention_purge.py::test_purge_orders_skips_an_order_a_live_payment_still_references` (H-2)
- `tests/test_monitor_alerts.py::test_handoff_rate_ignores_handoffs_outside_the_population` (H-4)
- `tests/test_monitor_alerts.py::test_failed_delivery_releases_the_cooldown_so_the_next_run_can_retry` (M-1)

### Commands run and output

```
./.venv/Scripts/python.exe -m ruff check .
  → All checks passed!

./.venv/Scripts/python.exe -m pytest tests/test_monitor_alerts.py tests/test_retention_purge.py tests/test_metrics_endpoint.py tests/test_widget_cors.py -q
  → 43 passed

./.venv/Scripts/python.exe -m pytest tests/test_public_surface.py -q
  → 6 passed
```

Did not run the full suite (instructed not to; main session owns that).

### Known gaps / concerns

1. **`tests/test_monitor_alerts.py` still exceeds 200 lines** (269, was 215 before this pass — the two new tests plus the existing content). The natural split (rule-function tests vs. task/cooldown tests, mirroring the production split) would need a new test file, e.g. `tests/test_alert_rules.py`, which is outside this pass's file-ownership grant (only existing test files were listed, not "new test module" the way `src/worker/` or `src/core/` was for production code). Flagging rather than silently creating a file outside scope — a follow-up pass with that file added to ownership should do the split.
2. **`docs/operations-runbook.md`** still references the old `payment_transaction_retention_days` name (M-8) — out of ownership (`docs/**` excluded), needs a doc-owner follow-up.
3. `src/config/sections.py` remains over the 200-line guideline (pre-existing per prior report note #5) — the M-8 rename touched it but did not change its size materially; splitting it is out of scope for this pass.

**Status:** DONE_WITH_CONCERNS
**Summary:** All 7 confirmed defects (H-2, H-4, M-1, M-5, M-6, M-8, M-4) and all 4 LOW items fixed within file ownership; `ruff` clean repo-wide; all touched test files plus `test_widget_cors.py`/`test_public_surface.py` pass (49 tests). M-6 verified with a real import showing zero `src.worker.*` modules loaded by the FastAPI app.
**Concerns/Blockers:** (1) `tests/test_monitor_alerts.py` split for the 200-line LOW item needs a new test file outside my ownership grant — not done, flagged for follow-up. (2) `docs/operations-runbook.md` needs the M-8 rename applied — out of ownership. Neither blocks correctness of the fixes themselves.
