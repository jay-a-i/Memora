#!/usr/bin/env bash
# Nightly PostgreSQL backup for the production stack.
#
# Runs pg_dump (custom format) inside the postgres container and writes a
# dated dump to BACKUP_DIR on the host. Only the newest KEEP dumps are
# retained. Exits non-zero on any failure; the systemd timer surfaces that
# in the journal (see deploy/systemd/).
#
# Configuration (environment variables, all optional):
#   BACKUP_DIR   where dumps are stored          (default /var/backups/app)
#   KEEP         how many dumps to retain        (default 14)
#   ENV_FILE     production env file             (default .env.production
#                                                next to this script)
#
# Dumps are a single database's data, not a VM image: copy them off the VM
# regularly (rsync/scp/rclone to wherever you keep archives) — see
# "Backups and restore" in deploy/README.md. A dump left only on a VM that can
# be suspended or lost (for example when AWS Free plan credits expire) is no
# backup at all.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-${SCRIPT_DIR}/.env.production}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/app}"
KEEP="${KEEP:-14}"
COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.prod.yml"

log() { printf '%s [backup] %s\n' "$(date '+%F %T')" "$*"; }
die() { log "ERROR: $*"; exit 1; }

[[ -f "${ENV_FILE}" ]] || die "env file not found: ${ENV_FILE}"
command -v docker >/dev/null 2>&1 || die "docker is not installed or not on PATH"

# POSTGRES_USER / POSTGRES_DB come from the production env file. They are
# read with grep/sed rather than sourced: the file also holds values (JSON
# lists) that are not valid shell.
read_env() {
  local value
  value="$(grep -E "^$1[[:space:]]*=" "${ENV_FILE}" | tail -n 1 | cut -d= -f2- \
    | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' || true)"
  printf '%s' "${value:-$2}"
}
POSTGRES_USER="$(read_env POSTGRES_USER memora)"
POSTGRES_DB="$(read_env POSTGRES_DB memora)"

mkdir -p "${BACKUP_DIR}" || die "cannot create backup directory ${BACKUP_DIR}"

STAMP="$(date '+%F-%H%M%S')"
FINAL_FILE="${BACKUP_DIR}/memora-${STAMP}.dump"
TMP_FILE="${FINAL_FILE}.tmp"
trap 'rm -f "${TMP_FILE}"' EXIT

log "dumping database ${POSTGRES_DB} as ${POSTGRES_USER} -> ${FINAL_FILE}"
if ! docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" exec -T postgres \
    pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc > "${TMP_FILE}"; then
  die "pg_dump failed; partial file removed, backup aborted"
fi

# A truncated dump that pg_restore cannot list is worse than no dump:
# verify before it counts as the night's backup.
if ! docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" exec -T postgres \
    pg_restore --list < "${TMP_FILE}" > /dev/null; then
  die "backup failed verification (pg_restore --list); aborted"
fi

mv "${TMP_FILE}" "${FINAL_FILE}"
trap - EXIT
log "backup written: ${FINAL_FILE} ($(du -h "${FINAL_FILE}" | cut -f1))"

# Retention: keep the newest KEEP dumps, delete the rest.
mapfile -t dumps < <(ls -t "${BACKUP_DIR}"/memora-*.dump 2>/dev/null || true)
if (( ${#dumps[@]} > KEEP )); then
  for old in "${dumps[@]:KEEP}"; do
    log "retention: removing ${old}"
    rm -f -- "${old}"
  done
fi

log "done; ${#dumps[@]} dump(s) retained (limit ${KEEP})"
