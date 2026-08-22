#!/usr/bin/env bash
# Restore the newest (or a given) encrypted backup into a THROWAWAY database,
# verify it, drop the throwaway database, print a result block suitable for
# pasting straight into docs/operations-runbook.md.
#
# This is the "a backup you have never restored is not a backup" check (plan
# phase-07 §8 — mandatory to run for real at least once during this phase, and
# periodically after per the runbook).
#
# Usage:
#   scripts/restore-check.sh                       # newest file in BACKUP_DIR
#   scripts/restore-check.sh backups/csai-....dump.enc
#
# Safety: refuses to run unless the target database name clearly marks itself
# as a throwaway (must contain "restore_check"). This script always DROPs that
# database at the end (success or failure) — it must never be pointed at
# anything that looks like it could be the real one.
#
# Environment (same POSTGRES_*/BACKUP_ENCRYPTION_* variables as backup-db.sh):
#   POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB    as in backup-db.sh
#   BACKUP_DIR                                       default: ./backups
#   BACKUP_FILE_PREFIX                                default: csai
#   BACKUP_ENCRYPTION_PASSPHRASE_FILE / _PASSPHRASE   as in backup-db.sh
#   RESTORE_CHECK_DB_NAME    override the throwaway DB name; MUST contain
#                             "restore_check" or the script refuses to start.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

# Same rationale as backup-db.sh: this script must also work standalone (run
# by hand, or from cron per the runbook's periodic re-check), so it cannot
# rely on a parent process (deploy.sh) having already loaded .env. Narrow,
# late, non-clobbering: only variables NOT already set are populated.
load_env_file() {
    local env_file="$1" line key value
    while IFS= read -r line || [[ -n "${line}" ]]; do
        [[ -z "${line}" || "${line}" =~ ^[[:space:]]*# ]] && continue
        if [[ "${line}" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
            key="${BASH_REMATCH[1]}"
            value="${BASH_REMATCH[2]}"
            if [[ "${value}" =~ ^\"(.*)\"$ ]]; then
                value="${BASH_REMATCH[1]}"
            elif [[ "${value}" =~ ^\'(.*)\'$ ]]; then
                value="${BASH_REMATCH[1]}"
            fi
            if [[ -z "${!key+x}" ]]; then
                export "${key}=${value}"
            fi
        fi
    done < "${env_file}"
}
[[ -f "${REPO_ROOT}/.env" ]] && load_env_file "${REPO_ROOT}/.env"

COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)

POSTGRES_USER="${POSTGRES_USER:-csai}"
POSTGRES_DB="${POSTGRES_DB:-csai}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD must be set (see server .env)}"

BACKUP_DIR="${BACKUP_DIR:-${REPO_ROOT}/backups}"
BACKUP_FILE_PREFIX="${BACKUP_FILE_PREFIX:-csai}"

TEMP_DB="${RESTORE_CHECK_DB_NAME:-${POSTGRES_DB}_restore_check_$(date -u +%Y%m%dT%H%M%SZ)}"

log() { echo "[restore-check] $*" >&2; }

# --- Safety gate: refuse anything that is not obviously a throwaway name. ---
case "${TEMP_DB}" in
    *restore_check*) ;;
    *)
        log "ERROR: target database name '${TEMP_DB}' does not contain 'restore_check'."
        log "Refusing to run — this script always DROPs its target database, and it must"
        log "never be pointed at anything that could be the real database."
        exit 1
        ;;
esac
# The substring check above is a "does it look throwaway" gate, not an
# identifier sanity check — TEMP_DB is interpolated straight into `psql -c`
# double-quoted identifiers below (CREATE/DROP DATABASE "${TEMP_DB}") without
# any driver-level parameter binding, so a name such as
# restore_check"; DROP DATABASE csai; -- would pass the substring test and
# then run arbitrary SQL. This is the one guard whose entire job is "never
# touch the real database", so require a strict identifier shape in addition.
if [[ ! "${TEMP_DB}" =~ ^[A-Za-z0-9_]+$ ]]; then
    log "ERROR: target database name '${TEMP_DB}' contains characters other than"
    log "letters, digits and underscore. Refusing to run — RESTORE_CHECK_DB_NAME"
    log "must be a plain identifier, not arbitrary SQL."
    exit 1
fi

BACKUP_FILE="${1:-}"
if [[ -z "${BACKUP_FILE}" ]]; then
    BACKUP_FILE="$(ls -1t "${BACKUP_DIR}/${BACKUP_FILE_PREFIX}-"*.dump.enc 2>/dev/null | head -n1 || true)"
    if [[ -z "${BACKUP_FILE}" ]]; then
        log "ERROR: no backup file given and none found in ${BACKUP_DIR}"
        exit 1
    fi
fi
if [[ ! -f "${BACKUP_FILE}" ]]; then
    log "ERROR: backup file not found: ${BACKUP_FILE}"
    exit 1
fi

OPENSSL_PASS_ARG=""
if [[ -n "${BACKUP_ENCRYPTION_PASSPHRASE_FILE:-}" ]]; then
    OPENSSL_PASS_ARG="file:${BACKUP_ENCRYPTION_PASSPHRASE_FILE}"
elif [[ -n "${BACKUP_ENCRYPTION_PASSPHRASE:-}" ]]; then
    OPENSSL_PASS_ARG="env:BACKUP_ENCRYPTION_PASSPHRASE"
else
    log "ERROR: no decryption passphrase configured (BACKUP_ENCRYPTION_PASSPHRASE_FILE or"
    log "BACKUP_ENCRYPTION_PASSPHRASE)."
    exit 1
fi

DECRYPTED="$(mktemp "${TMPDIR:-/tmp}/${BACKUP_FILE_PREFIX}-restore-check-XXXXXX.dump")"
export PGPASSWORD="${POSTGRES_PASSWORD}"

DB_CREATED=0
cleanup() {
    rm -f "${DECRYPTED}"
    if [[ "${DB_CREATED}" -eq 1 ]]; then
        log "Dropping throwaway database ${TEMP_DB} ..."
        "${COMPOSE[@]}" exec -T -e PGPASSWORD db \
            psql -U "${POSTGRES_USER}" -d postgres --no-password \
            -c "DROP DATABASE IF EXISTS \"${TEMP_DB}\";" >&2 || true
    fi
}
trap cleanup EXIT

log "Decrypting ${BACKUP_FILE} ..."
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
    -in "${BACKUP_FILE}" -out "${DECRYPTED}" -pass "${OPENSSL_PASS_ARG}"

log "Creating throwaway database ${TEMP_DB} ..."
"${COMPOSE[@]}" exec -T -e PGPASSWORD db \
    psql -U "${POSTGRES_USER}" -d postgres --no-password \
    -c "CREATE DATABASE \"${TEMP_DB}\";"
DB_CREATED=1

log "Restoring dump into ${TEMP_DB} ..."
"${COMPOSE[@]}" exec -T -e PGPASSWORD db \
    pg_restore -U "${POSTGRES_USER}" -d "${TEMP_DB}" --no-password \
    --no-owner --no-privileges < "${DECRYPTED}"

log "Checking alembic_version against the migrations directory's head ..."
# DATABASE_URL embeds POSTGRES_PASSWORD. Passing "-e DATABASE_URL=${RESTORED_URL}"
# would put the password straight into the docker CLI's argv, visible via
# `ps aux` to any local user and captured in shell history — exactly what
# PGPASSWORD above avoids. Export it in this shell instead and pass the bare
# "-e DATABASE_URL" form, which makes Docker read the value from the calling
# shell's environment rather than from argv, matching how PGPASSWORD is
# already handled throughout this script and backup-db.sh.
RESTORED_URL="postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${TEMP_DB}"
export DATABASE_URL="${RESTORED_URL}"
CURRENT_REV="$("${COMPOSE[@]}" run --rm -e DATABASE_URL api \
    alembic current 2>/dev/null | awk '{print $1}' | head -n1 || true)"
HEAD_REV="$("${COMPOSE[@]}" run --rm api alembic heads 2>/dev/null | awk '{print $1}' | head -n1 || true)"

if [[ -n "${CURRENT_REV}" && "${CURRENT_REV}" == "${HEAD_REV}" ]]; then
    ALEMBIC_STATUS="OK (${CURRENT_REV} == head)"
else
    ALEMBIC_STATUS="MISMATCH (restored=${CURRENT_REV:-<none>}, head=${HEAD_REV:-<unknown>})"
fi

sql() {
    "${COMPOSE[@]}" exec -T -e PGPASSWORD db \
        psql -U "${POSTGRES_USER}" -d "${TEMP_DB}" --no-password -t -A -c "$1"
}

log "Counting rows in key tables ..."
COUNT_APP_USER="$(sql 'SELECT count(*) FROM app_user;' || echo 'ERROR')"
COUNT_CONVERSATION="$(sql 'SELECT count(*) FROM conversation;' || echo 'ERROR')"
COUNT_ORDER="$(sql 'SELECT count(*) FROM "order";' || echo 'ERROR')"
COUNT_PAYMENT_TX="$(sql 'SELECT count(*) FROM payment_transaction;' || echo 'ERROR')"

log "Running sanity queries ..."
PGVECTOR_OK="$(sql "SELECT count(*) FROM pg_extension WHERE extname='vector';" || echo '0')"
PUBLIC_TABLE_COUNT="$(sql "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';" || echo 'ERROR')"

cat <<EOF

=========================== restore-check result ===========================
Backup file:            ${BACKUP_FILE}
Throwaway database:     ${TEMP_DB}   (dropped after this run)
Alembic version:        ${ALEMBIC_STATUS}
pgvector extension:     $( [[ "${PGVECTOR_OK}" == "1" ]] && echo "present" || echo "MISSING" )
Tables in public schema: ${PUBLIC_TABLE_COUNT}

Row counts:
  app_user             ${COUNT_APP_USER}
  conversation          ${COUNT_CONVERSATION}
  order                 ${COUNT_ORDER}
  payment_transaction   ${COUNT_PAYMENT_TX}

Checked at (UTC):        $(date -u +%Y-%m-%dT%H:%M:%SZ)
===============================================================================
EOF

if [[ "${ALEMBIC_STATUS}" == OK* && "${PGVECTOR_OK}" == "1" ]]; then
    log "Restore check PASSED."
    exit 0
else
    log "Restore check FAILED — see the block above."
    exit 1
fi
