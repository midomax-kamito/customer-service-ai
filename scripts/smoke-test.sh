#!/usr/bin/env bash
# Post-deploy smoke test. Exits non-zero on the FIRST failing check, printing
# which one failed and why, so scripts/deploy.sh can abort a bad deploy before
# it reaches real traffic.
#
# Base URL and every credential come from the environment — nothing here is
# hardcoded, so the same script runs against a local dev stack, a staging box
# or the real VPS by changing env vars, never by editing the script.
#
# Environment:
#   SMOKE_BASE_URL         default: http://localhost:8000
#   SMOKE_ADMIN_EMAIL       default: reuses ADMIN_EMAIL (scripts/seed.py's account)
#   SMOKE_ADMIN_PASSWORD    default: reuses ADMIN_PASSWORD
#   SEPAY_WEBHOOK_SECRET    required for the SePay webhook check — same secret
#                           the deployed api process was started with.
#   SMOKE_HTTP_TIMEOUT      default: 15 (seconds, per request)
#   SMOKE_CHAT_TIMEOUT      default: 45 (seconds, waiting for the SSE 'done'/'error' event)
#   SMOKE_HEALTH_RETRIES    default: 10 (bounded retries of GET /health before the first
#                           hard assertion — `docker compose up -d` returns before uvicorn
#                           is actually serving, so even a fast machine can race this)
#   SMOKE_HEALTH_RETRY_INTERVAL   default: 2 (seconds between /health retries)

set -euo pipefail

BASE_URL="${SMOKE_BASE_URL:-http://localhost:8000}"
ADMIN_EMAIL="${SMOKE_ADMIN_EMAIL:-${ADMIN_EMAIL:-}}"
ADMIN_PASSWORD="${SMOKE_ADMIN_PASSWORD:-${ADMIN_PASSWORD:-}}"
HTTP_TIMEOUT="${SMOKE_HTTP_TIMEOUT:-15}"
CHAT_TIMEOUT="${SMOKE_CHAT_TIMEOUT:-45}"
HEALTH_RETRIES="${SMOKE_HEALTH_RETRIES:-10}"
HEALTH_RETRY_INTERVAL="${SMOKE_HEALTH_RETRY_INTERVAL:-2}"

COOKIE_JAR="$(mktemp "${TMPDIR:-/tmp}/csai-smoke-cookies-XXXXXX")"
SEPAY_BODY_FILE="$(mktemp "${TMPDIR:-/tmp}/csai-smoke-sepay-body-XXXXXX")"
trap 'rm -f "${COOKIE_JAR}" "${SEPAY_BODY_FILE}"' EXIT

STEP=""
fail() {
    echo "" >&2
    echo "SMOKE TEST FAILED at step: ${STEP}" >&2
    echo "$*" >&2
    exit 1
}

step() {
    STEP="$1"
    echo "== ${STEP} =="
}

curl_json() {
    # $1 method, $2 path, $3 body (optional). Prints response body, exits
    # non-zero (via curl -f) on a non-2xx status.
    local method="$1" path="$2" body="${3:-}"
    if [[ -n "${body}" ]]; then
        curl -sS -f --max-time "${HTTP_TIMEOUT}" -b "${COOKIE_JAR}" -c "${COOKIE_JAR}" \
            -X "${method}" -H "Content-Type: application/json" -d "${body}" \
            "${BASE_URL}${path}"
    else
        curl -sS -f --max-time "${HTTP_TIMEOUT}" -b "${COOKIE_JAR}" -c "${COOKIE_JAR}" \
            -X "${method}" "${BASE_URL}${path}"
    fi
}

# --- 1. Liveness -------------------------------------------------------------
step "GET /health"
# `docker compose up -d` (deploy.sh step 4) returns as soon as the container
# is created, not once uvicorn is actually accepting connections — on a fast
# machine this step can race that startup window. Retry with a bounded wait
# before the first hard assertion instead of failing a deploy that just
# needed another second or two.
health_body=""
health_attempt=0
while (( health_attempt < HEALTH_RETRIES )); do
    health_attempt=$((health_attempt + 1))
    if health_body="$(curl -sS -f --max-time "${HTTP_TIMEOUT}" "${BASE_URL}/health" 2>/dev/null)" \
        && echo "${health_body}" | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"'; then
        break
    fi
    health_body=""
    if (( health_attempt < HEALTH_RETRIES )); then
        sleep "${HEALTH_RETRY_INTERVAL}"
    fi
done
[[ -n "${health_body}" ]] \
    || fail "still not healthy after ${HEALTH_RETRIES} attempts (interval ${HEALTH_RETRY_INTERVAL}s)"

# --- 2. Readiness --------------------------------------------------------------
step "GET /ready"
ready_body="$(curl -sS -f --max-time "${HTTP_TIMEOUT}" "${BASE_URL}/ready")" \
    || fail "request failed (db/redis not ready?)"
echo "${ready_body}" | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"' \
    || fail "not ready: ${ready_body}"

# --- 3. Admin login ------------------------------------------------------------
step "POST /api/admin/auth/login"
[[ -n "${ADMIN_EMAIL}" && -n "${ADMIN_PASSWORD}" ]] \
    || fail "SMOKE_ADMIN_EMAIL/SMOKE_ADMIN_PASSWORD (or ADMIN_EMAIL/ADMIN_PASSWORD) not set"
login_payload="$(printf '{"email":"%s","password":"%s"}' "${ADMIN_EMAIL}" "${ADMIN_PASSWORD}")"
curl_json POST /api/admin/auth/login "${login_payload}" >/dev/null \
    || fail "login rejected — wrong credentials or endpoint down"

# --- 4. Read active config -----------------------------------------------------
step "GET /api/admin/config/active"
config_body="$(curl_json GET /api/admin/config/active)" || fail "request failed"
echo "${config_body}" | grep -q '"llm"' || fail "unexpected body shape: ${config_body:0:200}"

# --- 5. Preview conversation + one chat turn -----------------------------------
step "POST /api/admin/preview/conversations"
preview_body="$(curl_json POST /api/admin/preview/conversations)" || fail "request failed"
conversation_id="$(echo "${preview_body}" | grep -o '"conversation_id"[[:space:]]*:[[:space:]]*"[^"]*"' \
    | head -n1 | sed -E 's/.*:"([^"]*)"/\1/')"
[[ -n "${conversation_id}" ]] || fail "no conversation_id in response: ${preview_body}"

step "POST /api/internal/chat (SSE, waiting for done|error)"
chat_payload="$(printf '{"conversation_id":"%s","text":"Xin chào"}' "${conversation_id}")"
chat_output="$(curl -sS --max-time "${CHAT_TIMEOUT}" -b "${COOKIE_JAR}" -c "${COOKIE_JAR}" \
    -N -H "Content-Type: application/json" -H "Accept: text/event-stream" \
    -X POST -d "${chat_payload}" "${BASE_URL}/api/internal/chat")" \
    || fail "SSE request failed or timed out after ${CHAT_TIMEOUT}s"
echo "${chat_output}" | grep -qE '^event: (done|error)' \
    || fail "no 'done' or 'error' SSE event received: ${chat_output:0:500}"

step "DELETE /api/admin/preview/conversations/{id} (cleanup)"
curl -sS -f --max-time "${HTTP_TIMEOUT}" -b "${COOKIE_JAR}" -c "${COOKIE_JAR}" \
    -X DELETE "${BASE_URL}/api/admin/preview/conversations/${conversation_id}" >/dev/null \
    || echo "  (non-fatal: cleanup delete failed, preview retention will still expire it)" >&2

# --- 6. Bogus SePay webhook: must be handled, not 500 --------------------------
step "POST /api/webhooks/sepay (bogus order, amount 0 -> expect 'unmatched', not 500)"
: "${SEPAY_WEBHOOK_SECRET:?SEPAY_WEBHOOK_SECRET must be set to the deployed api's secret}"
sepay_body="$(printf '{"id":999999999,"gateway":"MBBank","transactionDate":"2026-01-01 00:00:00","accountNumber":"0000000000","subAccount":"","code":"","content":"CHUYEN TIEN DH-SMOKETEST-NONEXISTENT","transferType":"in","description":"","transferAmount":0,"accumulated":0,"referenceCode":"SMOKETEST"}')"
sepay_signature="$(printf '%s' "${sepay_body}" | openssl dgst -sha256 -hmac "${SEPAY_WEBHOOK_SECRET}" | sed 's/^.* //')"
sepay_response="$(curl -sS --max-time "${HTTP_TIMEOUT}" -o "${SEPAY_BODY_FILE}" -w '%{http_code}' \
    -X POST -H "Content-Type: application/json" -H "X-Signature: ${sepay_signature}" \
    -d "${sepay_body}" "${BASE_URL}/api/webhooks/sepay")"
sepay_response_body="$(cat "${SEPAY_BODY_FILE}" 2>/dev/null || true)"
[[ "${sepay_response}" == "500" ]] && fail "webhook returned 500 for a bogus payload: ${sepay_response_body}"
if [[ "${sepay_response}" == "401" ]]; then
    fail "webhook rejected the signature (401) — SEPAY_WEBHOOK_SECRET given to this script" \
         "does not match the deployed api's secret, or payment.webhook_auth_mode is not" \
         "'hmac'. Response: ${sepay_response_body}"
fi
[[ "${sepay_response}" == "200" ]] \
    || fail "unexpected status ${sepay_response}: ${sepay_response_body}"
echo "${sepay_response_body}" | grep -q '"status"' \
    || fail "200 but no status field: ${sepay_response_body}"
echo "${sepay_response_body}" | grep -qi '"status"[[:space:]]*:[[:space:]]*"unmatched"' \
    || echo "  (note: expected status=unmatched, got: ${sepay_response_body})" >&2

# --- 7. Widget bundle loads ------------------------------------------------------
step "GET /widget/widget.js"
curl -sS -f --max-time "${HTTP_TIMEOUT}" -o /dev/null "${BASE_URL}/widget/widget.js" \
    || fail "widget.js did not load"

echo ""
echo "Smoke test PASSED."
