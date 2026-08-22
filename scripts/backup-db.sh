#!/usr/bin/env bash
# Dump the production database, encrypt it, push it off-box, prune old local
# copies. Prints the ABSOLUTE PATH of the final encrypted file as the only
# line on stdout (everything else goes to stderr) so callers like
# scripts/deploy.sh can capture it with `BACKUP_FILE="$(scripts/backup-db.sh)"`.
#
# Run from the server's checkout, next to docker-compose.yml / .env — it shells
# out to `docker compose exec` because the db container's port is deliberately
# not published to the host (docker-compose.prod.yml).
#
# Encryption is MANDATORY, not optional (plan phase-07 §H7 — a plaintext dump
# plus a leaked storage credential is a full customer-data breach). openssl is
# used rather than gpg because openssl ships in virtually every base Linux
# image already, so this script has no extra package to depend on on the VPS;
# gpg would need its own install step and an agent/trust setup this script
# has no business owning.
#
# The DB password NEVER appears on a command line (not even inside quotes,
# because that is still visible in `ps aux` of the docker CLI's own process).
# It is exported as PGPASSWORD in THIS shell's environment, then forwarded to
# `docker compose exec` with a bare `-e PGPASSWORD` (no `=value`) — Docker
# resolves that from the calling shell's own environment rather than putting
# the value into argv, so it never shows up in a process listing.
#
# Environment variables (all optional except the encryption passphrase source):
#   POSTGRES_USER                        default: csai
#   POSTGRES_PASSWORD                    required (same var docker-compose.prod.yml needs)
#   POSTGRES_DB                          default: csai
#   BACKUP_DIR                           default: ./backups
#   BACKUP_FILE_PREFIX                   default: csai
#   BACKUP_RETAIN_COUNT                  default: 14   (most recent LOCAL copies kept)
#   BACKUP_REMOTE_RETAIN_COUNT           default: same as BACKUP_RETAIN_COUNT (most recent
#                                         copies kept on BACKUP_RCLONE_REMOTE; best-effort,
#                                         requires rclone — see remote pruning step below)
#   BACKUP_ENCRYPTION_PASSPHRASE_FILE    path to a file holding the passphrase (preferred)
#   BACKUP_ENCRYPTION_PASSPHRASE         passphrase directly in an env var (fallback)
#   BACKUP_RCLONE_REMOTE                 e.g. "s3remote:my-bucket/csai-backups" — off-box target
#   BACKUP_ALLOW_LOCAL_ONLY              "1" to permit skipping the off-box push (default: unset = required)
#
# Exit codes: 0 success. 1 configuration error (nothing dumped). 2 pg_dump/encrypt
# failed. 3 off-box push required but not configured/failed and
# BACKUP_ALLOW_LOCAL_ONLY was not set.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

# When invoked from deploy.sh this is a no-op (deploy.sh already loaded
# .env into this process's environment before execing this script). When
# invoked standalone (e.g. from cron for scheduled backups) this script has
# no parent shell to inherit env from, so it must load .env itself — same
# narrow, late, non-clobbering approach as deploy.sh: only variables NOT
# already set are populated, so an explicit override still wins.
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
BACKUP_RETAIN_COUNT="${BACKUP_RETAIN_COUNT:-14}"

log() { echo "[backup-db] $*" >&2; }

mkdir -p "${BACKUP_DIR}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RAW_DUMP="$(mktemp "${TMPDIR:-/tmp}/${BACKUP_FILE_PREFIX}-XXXXXX.dump")"
FINAL_NAME="${BACKUP_FILE_PREFIX}-${STAMP}.dump.enc"
FINAL_PATH="${BACKUP_DIR}/${FINAL_NAME}"

cleanup() {
    # A stray plaintext dump on disk is exactly the leak §H7 exists to prevent.
    rm -f "${RAW_DUMP}"
}
trap cleanup EXIT

log "Dumping ${POSTGRES_DB} (custom format, compressed) via docker compose exec ..."
export PGPASSWORD="${POSTGRES_PASSWORD}"
if ! "${COMPOSE[@]}" exec -T -e PGPASSWORD db \
    pg_dump -Fc --no-password -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" > "${RAW_DUMP}"; then
    log "ERROR: pg_dump failed"
    exit 2
fi

if [[ ! -s "${RAW_DUMP}" ]]; then
    log "ERROR: pg_dump produced an empty file"
    exit 2
fi

log "Encrypting with openssl (AES-256-CBC, PBKDF2) ..."
OPENSSL_PASS_ARG=""
if [[ -n "${BACKUP_ENCRYPTION_PASSPHRASE_FILE:-}" ]]; then
    OPENSSL_PASS_ARG="file:${BACKUP_ENCRYPTION_PASSPHRASE_FILE}"
elif [[ -n "${BACKUP_ENCRYPTION_PASSPHRASE:-}" ]]; then
    OPENSSL_PASS_ARG="env:BACKUP_ENCRYPTION_PASSPHRASE"
else
    log "ERROR: no encryption passphrase configured. Set BACKUP_ENCRYPTION_PASSPHRASE_FILE"
    log "(preferred) or BACKUP_ENCRYPTION_PASSPHRASE. Backups are never written unencrypted."
    exit 1
fi

if ! openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
    -in "${RAW_DUMP}" -out "${FINAL_PATH}" -pass "${OPENSSL_PASS_ARG}"; then
    log "ERROR: openssl encryption failed"
    rm -f "${FINAL_PATH}"
    exit 2
fi
chmod 600 "${FINAL_PATH}"
log "Encrypted backup written: ${FINAL_PATH}"

log "Pushing off-box (BACKUP_RCLONE_REMOTE) ..."
if [[ -n "${BACKUP_RCLONE_REMOTE:-}" ]]; then
    if ! command -v rclone >/dev/null 2>&1; then
        log "ERROR: BACKUP_RCLONE_REMOTE is set but 'rclone' is not installed on this host"
        [[ "${BACKUP_ALLOW_LOCAL_ONLY:-}" == "1" ]] || exit 3
    elif ! rclone copy "${FINAL_PATH}" "${BACKUP_RCLONE_REMOTE}"; then
        log "ERROR: rclone copy to '${BACKUP_RCLONE_REMOTE}' failed — backup exists ONLY locally"
        [[ "${BACKUP_ALLOW_LOCAL_ONLY:-}" == "1" ]] || exit 3
    else
        log "Off-box copy confirmed at ${BACKUP_RCLONE_REMOTE}"
    fi
else
    log "ERROR: BACKUP_RCLONE_REMOTE is not set — backup exists ONLY on this VPS, which is"
    log "not an off-box backup and does not satisfy the RPO/RTO requirement in the runbook."
    if [[ "${BACKUP_ALLOW_LOCAL_ONLY:-}" != "1" ]]; then
        log "Set BACKUP_RCLONE_REMOTE, or explicitly acknowledge the gap with"
        log "BACKUP_ALLOW_LOCAL_ONLY=1 (only appropriate for a dev/staging box)."
        exit 3
    fi
fi

log "Pruning local backups, keeping the ${BACKUP_RETAIN_COUNT} most recent ..."
# List oldest-first, drop everything past the retain count.
mapfile -t existing < <(ls -1t "${BACKUP_DIR}/${BACKUP_FILE_PREFIX}-"*.dump.enc 2>/dev/null)
if [[ "${#existing[@]}" -gt "${BACKUP_RETAIN_COUNT}" ]]; then
    for ((i = BACKUP_RETAIN_COUNT; i < ${#existing[@]}; i++)); do
        log "Removing old local backup: ${existing[$i]}"
        rm -f -- "${existing[$i]}"
    done
fi

# Remote pruning: BACKUP_RCLONE_REMOTE otherwise grows unbounded — local
# retention above says nothing about what has already been pushed off-box.
# `rclone lsf` on a bucket with no lifecycle rule of its own would otherwise
# accumulate every backup ever taken. Filenames are
# "<prefix>-<UTC timestamp>.dump.enc" with a sortable timestamp format
# (YYYYMMDDTHHMMSSZ), so a plain lexicographic sort is also chronological —
# no need to parse dates. Best-effort: a failure here does not fail the
# backup itself (the backup already succeeded and is safely off-box; pruning
# is housekeeping, not data-loss-critical).
if [[ -n "${BACKUP_RCLONE_REMOTE:-}" ]] && command -v rclone >/dev/null 2>&1; then
    BACKUP_REMOTE_RETAIN_COUNT="${BACKUP_REMOTE_RETAIN_COUNT:-${BACKUP_RETAIN_COUNT}}"
    log "Pruning remote backups at ${BACKUP_RCLONE_REMOTE}, keeping the" \
        "${BACKUP_REMOTE_RETAIN_COUNT} most recent ..."
    mapfile -t remote_existing < <(
        rclone lsf --files-only "${BACKUP_RCLONE_REMOTE}" 2>/dev/null \
            | grep -E "^${BACKUP_FILE_PREFIX}-.*\.dump\.enc$" | sort
    )
    if [[ "${#remote_existing[@]}" -gt "${BACKUP_REMOTE_RETAIN_COUNT}" ]]; then
        drop_count=$(( ${#remote_existing[@]} - BACKUP_REMOTE_RETAIN_COUNT ))
        for ((i = 0; i < drop_count; i++)); do
            log "Removing old remote backup: ${remote_existing[$i]}"
            rclone deletefile "${BACKUP_RCLONE_REMOTE}/${remote_existing[$i]}" 2>/dev/null \
                || log "WARNING: failed to remove remote backup ${remote_existing[$i]} (non-fatal)"
        done
    fi
fi

echo "${FINAL_PATH}"
