#!/usr/bin/env bash
# Deploy the stack to the VPS. Run FROM THE SERVER'S CHECKOUT of this repo, in
# the same directory as docker-compose.yml / docker-compose.prod.yml / .env.
#
# MANDATORY ORDER (plan phase-07 §H11 — do not reorder):
#   1. backup the database        (scripts/backup-db.sh)
#   2. stop worker + scheduler    (so no old-code process writes through a
#                                   migration window against the new schema)
#   3. alembic upgrade head
#   4. start api + worker + scheduler
#   5. smoke test                 (scripts/smoke-test.sh)
# Any step failing aborts immediately, prints the exact restore command for
# the backup just taken, and exits non-zero. Nothing after a failed step runs.
#
# Expand/contract migration discipline (mandatory for every migration merged
# into this repo, not optional for "small" changes):
#   * A migration must be BACKWARD COMPATIBLE with the code running one release
#     behind it — old code must still run correctly against the new schema.
#     Concretely: add a column nullable (or with a default) before any release
#     that requires it NOT NULL; keep a renamed/dropped column or table around
#     for at least one more release; add new required tables before code that
#     reads them ships, drop old ones only after nothing reads them anymore.
#   * This is exactly why step 2 stops worker+scheduler before step 3 migrates:
#     even with a compatible migration, running OLD code against a NOT-YET
#     migrated schema and NEW code against an ALREADY migrated schema at the
#     same time is the actual danger window this order removes for the worker
#     (the api container is briefly in that window too — see Known limitation
#     below).
#   * ROLLBACK RULE: `git checkout <previous tag>` is only safe when that tag's
#     schema expectation is COMPATIBLE with whatever is currently in the
#     database. Never `git checkout` to a tag older than the last migration
#     that broke compatibility (e.g. one that made a column NOT NULL, dropped
#     something, or renamed something) — that code will crash or, worse,
#     corrupt data against a schema it does not understand. When the migration
#     was NOT backward compatible, the only safe path is: restore from the
#     backup taken in step 1 (scripts/restore-check.sh describes the
#     mechanics) and accept the RPO documented in docs/operations-runbook.md.
#
# Known limitation (documented, not silently accepted): the `api` container is
# NOT stopped during migration, only worker/scheduler are. A schema change that
# breaks the OLD api process mid-migration is therefore still possible for the
# few seconds `alembic upgrade head` runs. This mirrors the phase spec exactly
# (H11 names worker+scheduler, not api) — closing this gap would need a
# maintenance-mode toggle in the api itself, which is out of this phase's file
# ownership. Flagged here so it is not forgotten silently.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

# `docker compose` reads .env itself to substitute into the compose file, but
# that substitution is invisible to THIS shell and to any child process this
# script execs directly (backup-db.sh, smoke-test.sh) — a plain shell inherits
# nothing from a file docker-compose.prod.yml merely references. So load it
# here, narrowly and as late as possible (right before anything needs it, not
# at the very top of the file) to limit how long every secret in .env sits in
# this shell's environment. Only variables NOT already set are populated —
# an operator's explicit `FOO=bar scripts/deploy.sh` override must win over
# whatever is in the file.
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

if [[ ! -f "${REPO_ROOT}/.env" ]]; then
    echo "ERROR: ${REPO_ROOT}/.env not found — deploy.sh must run from the" >&2
    echo "server's checkout, next to .env (see this script's header)." >&2
    exit 1
fi
load_env_file "${REPO_ROOT}/.env"

COMPOSE_FILES=(-f docker-compose.yml -f docker-compose.prod.yml)
COMPOSE=(docker compose "${COMPOSE_FILES[@]}")

DRY_RUN=0
SKIP_PULL=0

usage() {
    cat <<'EOF'
Usage: scripts/deploy.sh [--dry-run] [--skip-pull]

  --dry-run     Print every step that would run, without executing anything.
  --skip-pull   Skip `git pull` (use when the checkout is already at the
                commit you want deployed, e.g. CI already checked it out).

Environment (read from .env in this directory unless noted):
  POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB   passed through to the DB.
  See scripts/backup-db.sh and scripts/smoke-test.sh for the variables each
  of those steps needs.
EOF
}

for arg in "$@"; do
    case "${arg}" in
        --dry-run) DRY_RUN=1 ;;
        --skip-pull) SKIP_PULL=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: ${arg}" >&2; usage >&2; exit 2 ;;
    esac
done

run() {
    # Echoes then, unless --dry-run, executes. Centralised so --dry-run cannot
    # drift from what actually runs.
    echo "+ $*"
    if [[ "${DRY_RUN}" -eq 0 ]]; then
        "$@"
    fi
}

BACKUP_FILE=""

abort_with_restore_hint() {
    local failed_step="$1"
    echo "" >&2
    echo "DEPLOY FAILED at step: ${failed_step}" >&2
    if [[ -n "${BACKUP_FILE}" ]]; then
        echo "" >&2
        echo "A backup was taken before this step. To restore it into a throwaway" >&2
        echo "database and verify it (never restores over the live database):" >&2
        echo "" >&2
        echo "    scripts/restore-check.sh '${BACKUP_FILE}'" >&2
        echo "" >&2
        echo "To restore it OVER the live database (destructive — confirm with" >&2
        echo "whoever owns this deployment first), this is the real, runnable" >&2
        echo "pipeline — same cipher/KDF options backup-db.sh encrypted with," >&2
        echo "piped straight into pg_restore inside the db container (never" >&2
        echo "written to disk decrypted):" >&2
        echo "" >&2
        echo "    export PGPASSWORD=\"\${POSTGRES_PASSWORD}\"" >&2
        echo "    openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \\" >&2
        echo "        -in '${BACKUP_FILE}' \\" >&2
        echo "        -pass file:\"\${BACKUP_ENCRYPTION_PASSPHRASE_FILE}\" | \\" >&2
        echo "    docker compose ${COMPOSE_FILES[*]} exec -T -e PGPASSWORD db \\" >&2
        echo "        pg_restore -U \"\${POSTGRES_USER:-csai}\" -d \"\${POSTGRES_DB:-csai}\" --no-password \\" >&2
        echo "        --clean --if-exists" >&2
        echo "" >&2
        echo "(use -pass env:BACKUP_ENCRYPTION_PASSPHRASE instead of the file form" >&2
        echo "if that is how the passphrase was configured on this host)" >&2
    else
        echo "No backup had been taken yet when this step failed — nothing to restore." >&2
    fi
    echo "" >&2
    echo "See the expand/contract + rollback rules at the top of this script" >&2
    echo "before running 'git checkout <tag>'." >&2
    exit 1
}

echo "== 0. pull code (skip with --skip-pull) =="
if [[ "${SKIP_PULL}" -eq 0 ]]; then
    run git pull --ff-only || abort_with_restore_hint "git pull"
else
    echo "(skipped)"
fi

echo "== 0b. build images =="
run "${COMPOSE[@]}" build api worker || abort_with_restore_hint "docker compose build"

echo "== 1. backup database (mandatory, before touching schema) =="
if [[ "${DRY_RUN}" -eq 0 ]]; then
    # Captured so a failure later can name the exact file to restore.
    if ! BACKUP_FILE="$("${SCRIPT_DIR}/backup-db.sh")"; then
        abort_with_restore_hint "backup-db.sh"
    fi
    BACKUP_FILE="$(echo "${BACKUP_FILE}" | tail -n1)"
    echo "Backup complete: ${BACKUP_FILE}"
else
    echo "+ ${SCRIPT_DIR}/backup-db.sh"
fi

echo "== 2. stop worker + scheduler (before migrating the schema they read) =="
run "${COMPOSE[@]}" stop worker scheduler || abort_with_restore_hint "stop worker+scheduler"

echo "== 3. alembic upgrade head =="
run "${COMPOSE[@]}" run --rm api alembic upgrade head || abort_with_restore_hint "alembic upgrade head"

echo "== 4. start api + worker + scheduler =="
run "${COMPOSE[@]}" up -d api worker scheduler || abort_with_restore_hint "start api+worker+scheduler"

echo "== 5. smoke test =="
# smoke-test.sh's own built-in default (localhost:8000) targets a port
# docker-compose.prod.yml deliberately does NOT publish (api: ports: !reset
# []) — every request would fail even on a perfectly healthy deploy, and the
# script would then print a restore hint for a deploy that actually
# succeeded. SITE_ADDRESS is already required in .env for Caddy, so reuse it
# as the real public origin unless the operator explicitly set SMOKE_BASE_URL.
: "${SITE_ADDRESS:?SITE_ADDRESS must be set in .env (used by Caddy and the smoke test)}"
SMOKE_BASE_URL="${SMOKE_BASE_URL:-https://${SITE_ADDRESS}}"
export SMOKE_BASE_URL
run "${SCRIPT_DIR}/smoke-test.sh" || abort_with_restore_hint "smoke-test.sh"

echo ""
echo "Deploy complete."
