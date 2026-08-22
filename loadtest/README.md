# Load tests (k6)

Three scripts, one per scenario in `plans/260819-1659-ai-sales-agent-platform/phase-07-hardening-deployment.md`:

| Script | Scenario | Success criteria |
|---|---|---|
| `webhook.js` | Meta webhook, 50 req/s, 2 min | 0 errors, p95 < 500ms |
| `widget-chat.js` | 20 concurrent widget conversations | records p50/p95/error rate (no hard latency gate — see below) |
| `admin-list.js` | 200 req/s on `GET /api/admin/conversations` | p95 < 300ms |

Install k6: <https://k6.io/docs/get-started/installation/>. Nothing else is
required — no npm install, the scripts are plain k6/JS.

## Running

```bash
# (a) webhook
k6 run -e BASE_URL=https://your-domain -e META_APP_SECRET=... loadtest/webhook.js

# (b) widget chat
k6 run -e BASE_URL=https://your-domain loadtest/widget-chat.js

# (c) admin list — raise the rate limit FIRST, see below
k6 run -e BASE_URL=https://your-domain \
       -e ADMIN_EMAIL=admin@shop.vn -e ADMIN_PASSWORD=... \
       loadtest/admin-list.js
```

Every target rate, duration and threshold is an env var with a documented
default matching the plan's numbers — override with `-e NAME=value`. See the
header comment in each script for the full list.

Save k6's own summary (`--out json=result.json` or the default stdout summary)
into `plans/reports/` alongside the write-up required by phase step 10.

## `admin-list.js` needs the rate limit raised first

`GET /api/admin/conversations` sits behind the blanket per-IP admin rate limit
(`limits.rate_limit_admin_per_minute`, default 300/min = 5 req/s). A k6 load
generator is one IP. To measure the endpoint instead of the rate limiter:

1. In the admin UI (or via `POST /api/admin/config/versions` +
   `.../publish`), publish a draft with `limits.rate_limit_admin_per_minute`
   raised well above the target rate (e.g. 20000) for the duration of the run.
2. Run `admin-list.js`.
3. Publish the limit back down afterwards. Do not leave it raised.

The script deliberately does not try to route around the limiter (e.g. by
spoofing `X-Forwarded-For`) — a production deployment never sees a way around
it either, so testing past it would not be honest about what production can
sustain.

## Running with the LLM in "fake mode" — what actually works here

The phase spec asks to run load tests "with the LLM in fake mode" so they do
not spend real provider quota. This repository DOES have a fake/scripted
model (`src/agent/llm/fake_provider.py`, wired through
`src/agent/llm/gateway.py:set_model_override`) — but it is only ever called
from inside the same Python process (pytest and the Phase 06 scenario
runner). There is currently **no environment-variable toggle that makes a
deployed `uvicorn` process call `set_model_override` at boot.** This was
checked directly (`grep -rn set_model_override src` outside `tests/`) rather
than assumed — only the gateway module itself references it. Adding that
toggle would mean touching `src/agent/llm/gateway.py` and/or
`src/app/lifespan.py`, both outside this phase's file ownership; flagging it
here rather than inventing a flag that nothing reads.

Two scenarios do not need the LLM at all and are unaffected: `webhook.js` and
`admin-list.js` never reach the orchestrator.

For `widget-chat.js`, which does call the LLM on every `/api/widget/chat`
turn, two options:

* **Default / recommended for repeated load testing:** point the deployed
  process at a `LLM_API_KEY` that is set but deliberately invalid (e.g.
  `LLM_API_KEY=loadtest-invalid-key`). Every chat turn fails fast at the
  provider's own auth check — Google rejects the request before doing any
  billable work, so this costs nothing — and the orchestrator's M18 failure
  path (apologise, hand off) runs, which still exercises the full
  session/DB/Redis/rate-limit code path this scenario is meant to stress. The
  script's checks only assert an SSE event and a 200 arrived, so this passes.
  **Any p50/p95 recorded in this mode is timing the auth-failure path, not
  real chat latency — label it explicitly as such (e.g. "p95 (invalid-key
  mode, not representative of real LLM latency)") wherever it is written down,
  so it is never mistaken for the real number.**
* **The "one small real run" the plan also asks for:** point at a real
  `LLM_API_KEY` and run `widget-chat.js` with a short duration and a single
  VU (`-e WIDGET_CONCURRENT_CONVERSATIONS=1 -e WIDGET_DURATION=30s`) to get
  one real, representative latency number before switching back to the
  invalid-key mode for anything larger.

`widget-chat.js` paces messages (default: one every 8s per VU) to stay under
the default `limits.widget_chat_per_minute` (12/min) without needing that
limit raised — unlike `admin-list.js`, no config change is required to run it.
