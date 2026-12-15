#!/usr/bin/env bash
# Restore a backup dump into a FRESH database and prove it with alembic.
#
#   deploy/restore.sh /var/backups/app/memora-2026-01-15-033000.dump
#
# The production database is never touched: the dump goes into a new
# database named memora_restore_<timestamp> inside the same postgres
# container, then `alembic current` runs against it. Drop the scratch
# database afterwards (the script prints the exact command).
#
# Configuration (environment variables, all optional):
#   ENV_FILE     production env file (default .env.production next to
#                this script)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-${SCRIPT_DIR}/.env.production}"
COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.prod.yml"

log() { printf '%s [restore] %s\n' "$(date '+%F %T')" "$*"; }
die() { log "ERROR: $*"; exit 1; }

[[ $# -eq 1 ]] || die "usage: $0 <dump-file>"
DUMP_FILE="$1"
[[ -f "${DUMP_FILE}" ]] || die "dump file not found: ${DUMP_FILE}"
[[ -f "${ENV_FILE}" ]] || die "env file not found: ${ENV_FILE}"
command -v docker >/dev/null 2>&1 || die "docker is not installed or not on PATH"

read_env() {
  local value
  value="$(grep -E "^$1[[:space:]]*=" "${ENV_FILE}" | tail -n 1 | cut -d= -f2- \
    | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' || true)"
  printf '%s' "${value:-$2}"
}
POSTGRES_USER="$(read_env POSTGRES_USER memora)"
POSTGRES_DB="$(read_env POSTGRES_DB memora)"
POSTGRES_PASSWORD="$(read_env POSTGRES_PASSWORD '')"
[[ -n "${POSTGRES_PASSWORD}" ]] || die "POSTGRES_PASSWORD is empty in ${ENV_FILE}"

# psql/pg_restore inside the container authenticate with PGPASSWORD from
# the container environment; pass it through -e so nothing is logged by
# this script itself.
compose_postgres() {
  docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" exec -T \
    -e PGPASSWORD="${POSTGRES_PASSWORD}" postgres "$@"
}

RESTORE_DB="memora_restore_$(date '+%Y%m%d%H%M%S')"
log "restoring ${DUMP_FILE} into fresh database ${RESTORE_DB}"

compose_postgres psql -U "${POSTGRES_USER}" -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS \"${RESTORE_DB}\";" \
  -c "CREATE DATABASE \"${RESTORE_DB}\";" \
  || die "could not create scratch database ${RESTORE_DB}"

if ! compose_postgres pg_restore -U "${POSTGRES_USER}" -d "${RESTORE_DB}" \
    --no-owner --no-privileges < "${DUMP_FILE}"; then
  die "pg_restore failed; scratch database ${RESTORE_DB} left in place for inspection"
fi
log "dump restored into ${RESTORE_DB}"

# Prove the restored schema is at a known migration head. DATABASE_URL is
# overridden for this one-off container only; the running backend still
# points at the production database.
RESTORE_URL="postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${RESTORE_DB}"
log "running alembic current against ${RESTORE_DB}"
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" run --rm \
  -e DATABASE_URL="${RESTORE_URL}" backend alembic current \
  || die "alembic current failed against the restored database"

log "restore verified. Scratch database kept for inspection: ${RESTORE_DB}"
log "drop it with:"
log "  docker compose --env-file ${ENV_FILE} -f ${COMPOSE_FILE} exec postgres \\"
log "    psql -U ${POSTGRES_USER} -d postgres -c \"DROP DATABASE \\\"${RESTORE_DB}\\\";\""
log "production database ${POSTGRES_DB} was not modified."
