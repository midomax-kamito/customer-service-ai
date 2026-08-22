# Phase 07 — deployment ops + CI (steps 3, 4, 5, 6, 7, 8, 10, 11)

Scope: docker-compose.prod.yml, docker/Caddyfile, scripts/deploy.sh,
scripts/smoke-test.sh, scripts/backup-db.sh, scripts/restore-check.sh,
loadtest/**, .github/workflows/ci.yml. No files outside this ownership list
were touched (checked with `git status --porcelain` before finishing — the
other modified/untracked files in the working tree, e.g. `src/app/metrics.py`,
`tests/test_public_surface.py`, belong to other agents working the same phase
in parallel).

## What each file does

### `docker-compose.prod.yml`
- Adds a healthcheck to every service that lacked one: `api` (`curl` against
  `/health`, which Dockerfile.api already installs), `worker`/`scheduler`
  (process-liveness read from `/proc/*/cmdline`, since `python:3.12-slim` has
  no `pgrep`/`ps` and Dockerfile.worker is out of this phase's ownership —
  documented inline as a liveness check, distinct from the >10-min
  task-heartbeat alert phase step 9 owns), `caddy` (its own admin API on
  `127.0.0.1:2019`).
- `restart: unless-stopped` was already present on every long-running service
  in the file; unchanged.
- `deploy.resources.limits.{cpus,memory}` added to every service, each an env
  var with a documented default (`API_CPU_LIMIT`, `DB_MEMORY_LIMIT`, etc).
- Pulls `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB` from the server
  `.env` for the `db` service, and rebuilds `DATABASE_URL` for `api`/`worker`/
  `scheduler` from the same variables, so production no longer silently runs
  on the `csai:csai` dev credential baked into `docker-compose.yml`.
  `POSTGRES_PASSWORD` uses Compose's `:?` mandatory-variable syntax, so
  `docker compose up` refuses to start without it.
- `ports: !reset []` for db/redis/api was already there; verified (by reading
  the Compose Specification's merge rules — Docker itself is not installed on
  this machine) that list-valued keys like `ports` CONCATENATE across files by
  default, so `!reset` is what actually removes the dev host-port mapping
  rather than adding to it. Comment added explaining this and naming the
  Compose CLI version requirement (v2.24+).

### `docker/Caddyfile`
- Added `request_body { max_size {$MAX_REQUEST_BODY_SIZE:2MB} }`, configurable
  via the new `MAX_REQUEST_BODY_SIZE` env var wired through
  `docker-compose.prod.yml`'s `caddy.environment`.
- Added an explicit comment on the HTTP→HTTPS behaviour: Caddy's automatic
  redirect only happens because `SITE_ADDRESS` is a bare hostname with no
  scheme/port — noted the DNS/port-80 prerequisite for the ACME challenge.
- Added a comment listing exactly which two paths are the SSE routes
  (`/api/widget/chat`, `/api/internal/chat`) and the rule that any new SSE
  route must be added to both `@stream` matchers.
- Did NOT touch the existing `@stream`/`@compressible`/`flush_interval -1`
  logic — verified it is unchanged (only additions, no edits inside that
  block) so the existing SSE-no-compression behavior is not regressed.
- The security header block (HSTS, `X-Content-Type-Options`, `Referrer-Policy`)
  was already present and complete; confirmed, not modified.

### `scripts/deploy.sh`
Mandatory order per phase-07 §H11: git pull (skippable) → build images →
**backup DB** → **stop worker+scheduler** → `alembic upgrade head` → start
api+worker+scheduler → smoke test. Any step failing prints the exact restore
command (`scripts/restore-check.sh <captured-backup-file>`, plus the
destructive `pg_restore`-over-live-DB command as a documented last resort) and
exits non-zero; nothing after a failed step runs. `--dry-run` echoes every
command without executing. Header comment documents the expand/contract
migration discipline and the rule that `git checkout <tag>` is only safe onto
a schema-compatible tag — matching the plan's H11 rollback amendment. Flags a
known limitation in a comment: `api` itself is not stopped during migration
(only worker/scheduler, per H11's literal wording), so a small window remains
where old `api` code could hit a mid-migration schema; closing that needs an
api-side maintenance-mode toggle outside this phase's file ownership.

### `scripts/smoke-test.sh`
Checks, in order, first failure aborts: `GET /health`, `GET /ready`, admin
login (`POST /api/admin/auth/login`, cookie jar via `curl -c/-b`), `GET
/api/admin/config/active`, open a preview conversation (`POST
/api/admin/preview/conversations`), send one turn to `/api/internal/chat` and
require an `event: done` or `event: error` SSE line within
`SMOKE_CHAT_TIMEOUT` (default 45s), clean up the preview conversation
(non-fatal if it fails), a bogus signed SePay webhook (order code
`DH-SMOKETEST-NONEXISTENT`, amount 0, real HMAC-SHA256 signature computed with
`openssl dgst` over `SEPAY_WEBHOOK_SECRET`) asserting the response is 200 with
a `status` field (fails loudly on 500, distinguishes 401 as "wrong secret or
webhook_auth_mode is not hmac" rather than treating it as a pass), and finally
`GET /widget/widget.js`. Base URL and every credential come from env vars
(`SMOKE_BASE_URL`, `SMOKE_ADMIN_EMAIL`/`ADMIN_EMAIL`, `SMOKE_ADMIN_PASSWORD`/
`ADMIN_PASSWORD`, `SEPAY_WEBHOOK_SECRET`) — nothing hardcoded.

### `scripts/backup-db.sh`
`docker compose exec -T db pg_dump -Fc` (custom format, already compressed),
UTC-stamped filename (`csai-<prefix>-YYYYMMDDTHHMMSSZ.dump.enc`), then ALWAYS
encrypted with `openssl enc -aes-256-cbc -pbkdf2` — chosen over `gpg` because
`openssl` ships in essentially every base Linux image already and this script
should not need to depend on an extra package being installed on the VPS.
Passphrase comes from `BACKUP_ENCRYPTION_PASSPHRASE_FILE` (preferred) or
`BACKUP_ENCRYPTION_PASSPHRASE`; refuses to run (exit 1) if neither is set —
encryption is never skippable. The plaintext dump is a `mktemp` file removed
in a `trap ... EXIT`, so it never survives the process, encrypted or not. The
DB password is exported as `PGPASSWORD` in the script's own shell environment
and forwarded to `docker compose exec` as a bare `-e PGPASSWORD` (no
`=value`) — Docker resolves the value from the calling shell's environment
rather than putting it into argv, so it is never visible in `ps aux` of the
`docker` client process either. Off-box push via `rclone copy` to
`BACKUP_RCLONE_REMOTE` (any rclone remote/S3 target); if unset or the push
fails, prints a clear error and — unless `BACKUP_ALLOW_LOCAL_ONLY=1` is
explicitly set — exits non-zero (chosen deliberately stricter than "just
warn": a backup that only exists on the box it protects against is not a
backup for that box's own failure). Retains the `BACKUP_RETAIN_COUNT`
(default 14) most recent local encrypted files, pruning older ones. Prints
only the final file's absolute path on stdout (everything else on stderr) so
`deploy.sh` can capture it cleanly.

### `scripts/restore-check.sh`
Decrypts the newest (or a given) backup, creates a throwaway database whose
name must contain the literal string `restore_check` (refuses to start
otherwise — the script always drops its target at the end, success or
failure, via a `trap`), restores into it with `pg_restore`, runs `alembic
current` against it and compares to `alembic heads`, counts rows in
`app_user`, `conversation`, `"order"`, `payment_transaction` (verified these
exact table names against `src/orders/models.py`, `src/channels/
conversation_models.py`, `src/auth/models.py`, `src/payments/models.py`
rather than guessing), checks the `pgvector` extension is present and counts
public-schema tables as sanity queries, then prints a markdown-friendly result
block and drops the database. Exits non-zero if the alembic revision does not
match head or pgvector is missing.

### `loadtest/{webhook.js,widget-chat.js,admin-list.js,README.md}`
k6 (not locustfile — the plan says pick one; k6 was chosen for
`constant-arrival-rate` executors, which map directly onto "N req/s for M
minutes" without hand-rolled pacing code).
- `webhook.js`: `constant-arrival-rate`, default 50 req/s for 2m against
  `/api/webhooks/meta`, real HMAC-SHA256 signature via `k6/crypto`, thresholds
  `p(95)<500ms` and `http_req_failed rate==0` (matches Success Criteria
  verbatim).
- `admin-list.js`: `constant-arrival-rate`, default 200 req/s for 1m against
  `GET /api/admin/conversations`, logs in ONCE in `setup()` and hands every VU
  the session cookie value as a header (rather than each VU logging in, which
  would hit the 5/min login throttle immediately). Threshold `p(95)<300ms`.
  README documents that the endpoint sits behind
  `limits.rate_limit_admin_per_minute` (default 300/min = 5 req/s per IP) and
  that the config must be raised via a published draft before running this at
  200 req/s from one load generator IP — the script deliberately does not try
  to route around the limiter.
- `widget-chat.js`: `constant-vus`, default 20 VUs, opens one widget session
  per VU then paces messages at one per 8s (under the default
  `limits.widget_chat_per_minute` = 12/min) so it runs against a stock
  deployment with no config change.
- `README.md` documents run commands, all env-var knobs, the admin-list
  rate-limit prerequisite, and — the part worth flagging — that this
  repository's fake/scripted LLM (`src/agent/llm/gateway.set_model_override`)
  is only ever invoked from inside the pytest/scenario-runner Python process
  and has **no env-var toggle for a deployed `uvicorn` process** (checked
  directly: `grep -rn set_model_override src` outside `tests/` finds only the
  gateway module itself). Documents the practical no-spend workaround instead
  (point at a deliberately invalid `LLM_API_KEY` so every turn fails at the
  provider's own auth check before any billable work happens) and the "one
  small real run" the plan also asks for.

### `.github/workflows/ci.yml`
`postgres` (`pgvector/pgvector:pg16`, same image as `docker-compose.yml`) +
`redis` service containers, `pip install -e ".[dev]"`, `ruff check .`,
`pytest`, then builds both the api and worker Docker images (build only, no
push — verifying `Dockerfile.api`/`Dockerfile.worker` actually build is what
"CI ... build the API docker image" is for). Any failing step fails the job,
which is what makes it a gate; actually BLOCKING merges requires a repo branch
protection rule naming this check, which is a GitHub setting outside a
workflow file's power — noted in a comment.

**Network-block flag**: grepped `tests/conftest.py` and `pyproject.toml` for
`pytest-socket`/`disable_socket`/`socket_enabled`/similar — none exists. Per
the task's own instruction ("if none exists, report it rather than inventing a
flag that nothing reads"), no env var was invented. What CI does instead,
documented at length in the workflow's own comments: leaves every third-party
credential (`LLM_API_KEY`, `EMBEDDING_API_KEY`, `META_APP_SECRET`,
`HARAVAN_ACCESS_TOKEN`, `TELEGRAM_BOT_TOKEN`, `SEPAY_WEBHOOK_SECRET`) unset.
The suite itself already avoids the network through mechanisms verified by
reading the actual test files: Redis is faked in-process (`fakeredis`, see
`tests/conftest.py`'s own docstring), every third-party HTTP call in the tests
goes through `respx` (confirmed across `test_catalog_infrastructure.py`,
`test_handoff_flow.py`, `test_haravan_push.py`, ...), and the chat LLM is
swapped via `set_model_override`/`FunctionModel` wherever the orchestrator
runs. Leaving credentials unset is the backstop for anything NOT rerouted:
it would hit an explicit `LlmNotConfiguredError`-style failure rather than a
real network call. A hard socket-level block (`pytest-socket`) would be a
stronger guarantee and is a reasonable follow-up for whoever owns
`pyproject.toml`/`tests/conftest.py`.

## Validations run, and their actual output

- `bash -n scripts/deploy.sh scripts/backup-db.sh scripts/restore-check.sh
  scripts/smoke-test.sh` — all four: **OK**, no output beyond that.
- `node --check` on all three `loadtest/*.js` files — exit code 0 for all
  three (Node 24.15.0 is present on this machine; k6 itself is not, so this
  only proves JS syntax validity, not that k6's `k6/http`, `k6/crypto`
  modules resolve — those are k6-runtime-only modules and cannot be checked
  without the k6 binary).
- `docker-compose.prod.yml` parsed structurally with a Python `yaml.SafeLoader`
  subclass that tolerates the Compose-specific `!reset` tag (plain `pyyaml`
  fails on it with "could not determine a constructor for the tag '!reset'" —
  expected, since `!reset` is a Compose CLI extension, not standard YAML; this
  was already true of the file before this phase's edits). Result: parsed
  cleanly, all 7 services present, both worker/scheduler healthcheck Python
  snippets extracted from the parsed YAML and separately validated with
  `ast.parse()` — both **valid Python**.
- `.github/workflows/ci.yml` parsed cleanly with plain `yaml.safe_load` (no
  custom tags needed).
- `docker/Caddyfile` — manually verified brace balance and that the pre-existing
  `@stream`/`@compressible`/`flush_interval -1` block is byte-for-byte
  unmodified aside from the new `request_body` block inserted above it.
  **Could not run `caddy validate`** — no Docker on this machine (see below).
- `chmod +x` applied to all four new scripts (git tracks the executable bit
  via `.gitattributes`/mode; confirmed with `ls -la scripts/*.sh`).

## Could not verify (needs a real VPS or a machine with Docker)

- `docker` / `docker compose` are **not installed on this Windows dev
  machine** (`docker --version` → "command not found"). Everything that needs
  the Docker CLI or daemon is therefore unverified beyond static
  syntax/structure checks:
  - `docker compose -f docker-compose.yml -f docker-compose.prod.yml config`
    — would confirm the `!reset` merge actually drops the dev ports and that
    the resource-limit/env overrides land where expected. Reasoned through the
    Compose Specification's documented merge rules instead of running it.
  - `caddy validate --config docker/Caddyfile` inside `caddy:2-alpine`.
  - Actually building `docker/Dockerfile.api` / `Dockerfile.worker` (CI does
    this on every push; not done locally here).
  - Running any of the four shell scripts against a real Postgres/Redis —
    `bash -n` only proves they parse, not that `docker compose exec`, the
    healthcheck one-liners, `pg_dump`/`pg_restore`/`openssl` behave as
    intended at runtime.
  - Running the k6 scripts against a live server (k6 binary not installed
    either).
  - The `.github/workflows/ci.yml` job has not actually been run on GitHub
    Actions from this session (no push performed).
- Branch protection to make CI a real merge gate is a GitHub repo setting,
  not something in the workflow file — needs to be turned on by whoever
  administers the repo.
- The rollback command printed by `deploy.sh` on migration failure
  (`pg_restore ... --clean --if-exists`) has not been exercised end-to-end;
  `restore-check.sh`'s decrypt→restore→verify→drop path is the one actually
  worth running for real once a VPS exists, per the plan's mandatory
  diễn-tập-khôi-phục step.

## Follow-ups worth flagging (not fixed — outside this phase's ownership)

- `backups/` is not in `.gitignore`; `.gitignore` is not in this phase's file
  ownership list so it was left alone, but a fresh encrypted dump landing in
  the repo root is a real risk if someone runs `backup-db.sh` from a checkout
  that gets `git add -A`'d.
- `docker-compose.prod.yml`'s `api` container is not paused during migration
  (only worker/scheduler are, per H11's literal wording) — documented as a
  known limitation in `deploy.sh`'s header comment rather than silently
  accepted.
- True env-toggleable "fake LLM mode" for a deployed process does not exist
  yet (see loadtest/README.md) — would need `src/agent/llm/gateway.py` and/or
  `src/app/lifespan.py`, both outside this phase's ownership.

**Status:** DONE_WITH_CONCERNS
**Summary:** All 9 owned deliverables written (docker-compose.prod.yml healthchecks/limits/creds, Caddyfile body-limit + streaming-path docs, deploy/backup/restore-check/smoke-test scripts, k6 loadtest suite + README, CI workflow), all pass the static checks available on this machine (bash -n, node --check, YAML/AST structural parsing); nothing that needs Docker or a live server was run, honestly listed above.
**Concerns/Blockers:** No CI network-block flag exists in the codebase to wire into — documented rather than invented, per instructions. Docker is absent from this dev machine, so compose-merge behavior, Caddyfile validity, image builds, and actual script execution are all unverified beyond static analysis; needs a Docker-capable machine or the real VPS before the phase's "Success Criteria" (deploy.sh full run <15min, restore diễn tập, GET-through-Caddy SSE check) can be signed off.

## Fix pass — 2026-08-22

Code review found real defects in these scripts. All CONFIRMED findings below
were fixed. Only files in this phase's ownership were touched:
`scripts/deploy.sh`, `scripts/smoke-test.sh`, `scripts/backup-db.sh`,
`scripts/restore-check.sh`, `.github/workflows/ci.yml`, `docker-compose.yml`,
`loadtest/README.md`. (`docker-compose.prod.yml` was in the allowed list but
needed no change for these findings.)

### C-1 — nothing ever loaded `.env`, deploy aborted at step 1
Added a `load_env_file()` helper (identical copy in `deploy.sh`,
`backup-db.sh`, `restore-check.sh` — no shared-lib file exists in this
ownership list, so it is duplicated rather than sourced from a new file) that
reads `.env` line by line and exports each `KEY=VALUE` **only if that key is
not already set** in the environment, so an explicit `FOO=bar
scripts/deploy.sh` override still wins. Chose a hand-rolled parser over
`set -a; . ./.env; set +a` specifically because the requirement was
"only when not already set" — plain sourcing always clobbers. `deploy.sh`
hard-fails with a clear message if `.env` is missing (it documents itself as
requiring `.env` in the same directory); `backup-db.sh`/`restore-check.sh`
load it only if present and otherwise fall through to their existing
`: "${POSTGRES_PASSWORD:?...}"` guards, since both are also meant to run
standalone from cron where credentials may already be in the calling
environment by other means. Comment in `deploy.sh:53-61` explains the
narrow/late/non-clobbering trade-off as requested.

### C-2 — smoke test targeted a port production does not publish
`deploy.sh` step 5 (`scripts/deploy.sh:196-206`) now requires `SITE_ADDRESS`
(already mandatory for Caddy) and defaults `SMOKE_BASE_URL` to
`https://${SITE_ADDRESS}` unless the operator set it explicitly. Separately,
`smoke-test.sh`'s `GET /health` step (`scripts/smoke-test.sh`) now retries up
to `SMOKE_HEALTH_RETRIES` (default 10) times, `SMOKE_HEALTH_RETRY_INTERVAL`
(default 2s) apart, before the first hard failure — `docker compose up -d`
returns before uvicorn is actually serving, so this closes the race
independently of the base-URL bug.

### H-1 — DB password in docker CLI argv in `restore-check.sh`
`scripts/restore-check.sh:112-115` now does
`export DATABASE_URL="${RESTORED_URL}"` then passes the bare `-e DATABASE_URL`
form to `docker compose run`, matching how `PGPASSWORD` is already handled in
the same script and in `backup-db.sh` — Docker reads the value from the
calling shell's environment instead of putting it in argv.

### M-2 — restore safety gate was a substring test (SQL injection point)
`scripts/restore-check.sh` keeps the existing `*restore_check*` substring
check and adds a second, stricter gate:
`[[ ! "${TEMP_DB}" =~ ^[A-Za-z0-9_]+$ ]]` aborts otherwise, since `TEMP_DB` is
interpolated directly into double-quoted `psql -c` identifiers with no
parameter binding.

### M-3 — printed restore command was not runnable
`scripts/deploy.sh`'s `abort_with_restore_hint()` now prints the real
pipeline: `export PGPASSWORD`, `openssl enc -d -aes-256-cbc -pbkdf2 -iter
200000` (exactly matching `backup-db.sh`'s encryption options) with the
actual `${BACKUP_FILE}` path substituted in, piped into
`docker compose ... exec -T -e PGPASSWORD db pg_restore ... --clean
--if-exists` — no shell process substitution, no placeholder.

### M-7 — off-box backups never pruned
`scripts/backup-db.sh` adds a best-effort remote-pruning step after the
existing local prune: lists `BACKUP_RCLONE_REMOTE` via `rclone lsf
--files-only`, sorts lexicographically (backup filenames embed a
`YYYYMMDDTHHMMSSZ` stamp, so lexicographic order is chronological order), and
`rclone deletefile`s everything past `BACKUP_REMOTE_RETAIN_COUNT` (new env
var, defaults to `BACKUP_RETAIN_COUNT`). A failure to prune is logged as a
non-fatal warning — the backup itself already succeeded and is safely
off-box; housekeeping failing should not make the whole run look failed.

### LOW findings
- `scripts/smoke-test.sh`: the SePay response body now goes to
  `SEPAY_BODY_FILE="$(mktemp ...)"`, created once at the top alongside
  `COOKIE_JAR` and cleaned up by the same `trap ... EXIT` — no more
  `/tmp/csai-smoke-sepay-body.$$` (predictable name, no trap, symlink-follow
  risk on a shared box).
- `.github/workflows/ci.yml`: `push.branches` narrowed from `["**"]` to
  `["main"]`. `pull_request` is unchanged, so every PR commit still runs
  exactly once instead of twice.
- `docker-compose.yml:15`: healthcheck changed from hardcoded
  `pg_isready -U csai -d csai` to
  `pg_isready -U ${POSTGRES_USER:-csai} -d ${POSTGRES_DB:-csai}` — this is
  Compose-file-level variable substitution (same source `.env` the
  `environment:` block already reads for `db`), so it now tracks whatever
  user/db the prod overlay configures instead of silently degrading to a
  weaker "server reachable" check whenever those differ from the dev default.
- `loadtest/README.md`: added an explicit sentence in the invalid-key-mode
  bullet requiring any p50/p95 recorded that way to be labelled as timing the
  auth-failure path, not real chat latency.

### Verification
`bash -n` on all four touched shell scripts: clean (`deploy.sh`,
`smoke-test.sh`, `backup-db.sh`, `restore-check.sh`). `python -c
"import yaml; yaml.safe_load(...)"` on `.github/workflows/ci.yml` and
`docker-compose.yml`: clean. `grep -rn "anh yêu"` on every touched
file: no matches.

**Could NOT verify** (no Docker, no VPS, consistent with the rest of this
report): that `load_env_file()` actually populates the environment
`docker compose exec -T -e VARNAME` expects at runtime; that the printed
`pg_restore` pipeline in `deploy.sh` actually restores a real encrypted dump;
that `rclone lsf`/`deletefile` behave as expected against a real remote
(rclone not installed here either); that the `/health` retry loop's timing
holds against a real `uvicorn` cold start; that the CI workflow change
behaves as expected on a real push to `main` vs. a PR branch (no push
performed).

**Status:** DONE
**Summary:** Fixed C-1, C-2, H-1, M-2, M-3, M-7, and all three LOW findings across `scripts/deploy.sh`, `scripts/smoke-test.sh`, `scripts/backup-db.sh`, `scripts/restore-check.sh`, `.github/workflows/ci.yml`, `docker-compose.yml`, `loadtest/README.md`. All touched scripts pass `bash -n`; touched YAML parses clean.
**Concerns/Blockers:** None blocking. Runtime behavior (docker compose, rclone, real VPS) remains unverified per the environment constraint stated in the task — same limitation as the original phase report.
