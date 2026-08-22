# Phase 07 — Public surface hardening, rate-limit assertions, body-size ceiling

Scope: plan `plans/260819-1659-ai-sales-agent-platform/phase-07-hardening-deployment.md`,
steps 1, 2, and the body-size-limit part of step 4. File ownership: `tests/test_public_surface.py`
(new), `src/app/main.py`, `src/app/middleware.py`, `tests/test_rate_limit.py` (extended).

## Route inventory (programmatic, from `tests/test_public_surface.py`)

Enumerated live via `app.routes` walked recursively (FastAPI 0.139's `_IncludedRouter`
lazily wraps included routers, so a naive `isinstance(route, APIRoute)` walk over
`app.routes` alone misses everything — the test's `_iter_app_api_routes()` recurses
through `route.original_router.routes` to reach them). Classification checks
whether `get_current_user` (or a `require_role(...)` closure, matched by
`__qualname__.endswith("require_role.<locals>._check")`) appears anywhere in the
route's full dependency tree, not just the top-level dependant.

Reachable **without authentication** (verified against reality, matches the plan's
intended set exactly — no unlisted public route was found, so no route needed auth
added):

| Method | Path | Why public |
|---|---|---|
| GET | `/health` | liveness probe, must answer even when the DB is down |
| GET | `/ready` | readiness probe, orchestrator polls it pre-auth |
| POST | `/api/admin/auth/login` | issues the session; cannot require one |
| POST | `/api/admin/auth/logout` | revokes cookie-if-present; safe with no session |
| POST | `/api/widget/session` | public embeddable widget, no admin cookie exists |
| POST | `/api/widget/chat` | public widget chat, authenticated by its own session token |
| POST | `/api/widget/contact` | public widget handoff form |
| POST | `/api/orders/lookup` | gated by order-code+phone, not a login |
| POST | `/api/webhooks/sepay` | payment provider webhook, HMAC-verified in the handler body |
| GET | `/api/webhooks/meta` | Meta subscription handshake, verify-token gated |
| POST | `/api/webhooks/meta` | Meta webhook delivery, HMAC-verified in the handler body |
| POST | `/api/webhooks/haravan` | Haravan webhook delivery, HMAC-verified in the handler body |

Everything else — all ~70 `/api/admin/*` routes, `/api/internal/chat` — resolves
`src.auth.dependencies._check` (i.e. `RequireEditor`/`RequireAdmin`) or
`get_current_user` in its dependency tree. `GET /api/admin/metrics`, added by a
parallel phase-07 agent (P7-observability) mid-session, is admin-authenticated as
expected and required no changes here.

Excluded from the auth classification by design (documented in the test): the
`/admin` and `/widget` static-file `Mount`s (serve files, not `APIRoute` endpoints —
no dependency graph to classify; the SPA itself calls authenticated `/api/admin/*`
for any real data) and FastAPI's own `/docs`/`/openapi.json`/`/docs/oauth2-redirect`
(already gated structurally — `docs_url`/`openapi_url` are `None` when
`settings.is_production`, per `src/app/main.py`).

Two tests enforce this going forward:
- `test_every_unauthenticated_route_is_an_explicitly_justified_one` — a new public
  route fails with a message telling the developer to add auth or justify the entry.
- `test_every_admin_api_route_requires_authentication` — inverse check scoped to
  `/api/admin/*`, catches a route added to an authenticated router but missing its
  own auth dependency.

No route required an auth fix — the codebase was already correctly gated. Nothing
was found that needed editing outside file ownership.

## What changed

- **`tests/test_public_surface.py`** (new) — route inventory + public-surface tests
  above, plus unit tests for `BodySizeLimitMiddleware` against a small probe
  `FastAPI` app (not the full app, so tests don't need multi-MB payloads): body
  within ceiling accepted, `Content-Length` over ceiling rejected pre-read,
  chunked (no `Content-Length`) body over ceiling rejected via running byte count,
  and an SSE-style `StreamingResponse` proven untouched.
- **`tests/test_rate_limit.py`** (extended) — added `/ready` exemption test, an
  admin-scope 429 test (`limits.rate_limit_admin_per_minute` override via
  `fake_published_config`), and a webhook-scope 429 test (same pattern for
  `limits.rate_limit_webhook_per_minute`). Reused existing `client`/`seeded`/
  `fake_published_config` fixtures; imported `login` from `tests/conftest.py`.
- **`src/app/middleware.py`** — added `BodySizeLimitMiddleware`: a plain ASGI
  middleware (not `BaseHTTPMiddleware`, which gives no seam to intercept `receive`
  byte-by-byte). Rejects via `Content-Length` when present (before any body byte
  is read), and via a running byte count over `http.request` messages otherwise
  (chunked transfer, or an understated `Content-Length`) — raises
  `AppError("payload_too_large", ..., 413)` from inside the wrapped `receive()`,
  which propagates up through the downstream app's own await chain and is caught
  by `ExceptionMiddleware`, so it gets the standard `{"error": {...}}` envelope
  from `register_error_handlers` rather than a bare 500. Only `receive` is
  wrapped, never `send`, so SSE streaming responses are untouched. Ceiling:
  `MAX_BODY_BYTES`, default 5 MiB, overridable via `MAX_REQUEST_BODY_BYTES` env
  var — not wired through the config engine (`LimitsConfig`) because it's an
  infrastructure safety floor with no shop-operator-facing rationale, and adding
  it there would put a DB round trip in front of a check whose entire point is to
  run before any request work happens; documented in-code why this is the one
  exception to "config, not env".
- **`src/app/main.py`** — wired `BodySizeLimitMiddleware` as the outermost
  middleware (added last), so an oversized body is rejected before CORS, rate
  limiting, or request logging spend any work on it.
- **`src/app/middleware.py`** (small addition, outside the original step scope) —
  at P7-observability's request (their `GET /api/admin/metrics` needs real
  counters and `record_request()` can only be called from the one place that sees
  every response), added `record_request(response.status_code, duration_ms)` to
  `RequestContextMiddleware.dispatch`, right after computing `duration_ms`. This
  file is mine to edit; verified no circular import (`src/app/metrics.py` does
  not import `src/app/middleware.py`) and that `from src.app.main import app`
  still imports cleanly.

## Tests

- Targeted run (`tests/test_public_surface.py` + `tests/test_rate_limit.py`, 17
  tests) passed cleanly when run in isolation earlier in this session.
- `ruff check` on all four owned files: clean.
- **Full-suite verification (`python -m pytest -q`) was NOT completed by this
  agent.** Multiple concurrent full-suite runs (mine and at least one other
  agent's) were hitting the same Postgres test database at once, producing
  cross-contaminated `sqlalchemy` errors in unrelated test files
  (`test_sync_service.py`, `test_tools_create_order.py`, `test_widget_flow.py`,
  etc.) that were about DB contention, not this change. The main/coordinating
  session has taken over full-suite verification and diagnosis; per its
  instruction, no further pytest runs or DB-touching commands were executed
  after that point, and no full-suite pass/fail numbers from this agent should
  be treated as authoritative.

## Concerns / findings outside file ownership

None — no route was found that needed an auth dependency added, so nothing had
to be reported as blocked by file ownership.

**Status:** DONE_WITH_CONCERNS
**Summary:** Route inventory confirms the intended public surface exactly (no
unauthenticated route needed fixing); added the programmatic public-surface guard
tests, rate-limit 429 assertions for admin/webhook scopes plus `/ready` exemption,
and a body-size-limit middleware (5 MiB default, env-overridable, 413 via the
standard error envelope, SSE-safe) with its own tests. Targeted tests (17) and
`ruff` pass. Full-suite verification is NOT confirmed by this agent — handed off
to the main session per its explicit instruction after concurrent pytest runs
against the shared test DB were found corrupting each other's results.
**Concerns/Blockers:** Full-suite pass/fail status unknown from this agent's own
runs (contaminated by concurrent DB access); main session is verifying
separately. No blockers on the actual code/tests owned by this task.
