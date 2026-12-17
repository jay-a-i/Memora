#!/usr/bin/env bash
# Hourly payment reconciliation for the production stack.
#
# Runs scripts/reconcile_payments.py inside the backend container through
# Compose, so the script uses the same database and payment settings as the
# API. Safe to run repeatedly; exits non-zero on failure for the systemd
# journal (see deploy/systemd/app-reconcile.*).
#
# Any arguments are passed through to the script, e.g.:
#   deploy/reconcile.sh --min-age-minutes 10
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-${SCRIPT_DIR}/.env.production}"
COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.prod.yml"

log() { printf '%s [reconcile] %s\n' "$(date '+%F %T')" "$*"; }
die() { log "ERROR: $*"; exit 1; }

[[ -f "${ENV_FILE}" ]] || die "env file not found: ${ENV_FILE}"
command -v docker >/dev/null 2>&1 || die "docker is not installed or not on PATH"

log "reconciling open payment orders"
docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" exec -T backend \
  python scripts/reconcile_payments.py "$@"
