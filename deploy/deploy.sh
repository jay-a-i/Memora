#!/usr/bin/env bash
# Update the production stack in place: pull, build, migrate, restart, smoke.
#
#   deploy/deploy.sh
#
# Optional environment overrides:
#   SMOKE_API_BASE   default https://api.<DOMAIN>/api/v1 (DOMAIN from env file)
#   SMOKE_APP_ORIGIN default https://app.<DOMAIN>
#   TEST_EMAIL / TEST_PASSWORD are passed through to smoke.sh when set.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${SCRIPT_DIR}/.env.production}"
COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.prod.yml"

log() { printf '%s [deploy] %s\n' "$(date '+%F %T')" "$*"; }

[[ -f "${ENV_FILE}" ]] || { log "ERROR: env file not found: ${ENV_FILE}"; exit 1; }

# POSTGRES_PASSWORD / REDIS_PASSWORD are interpolated into DATABASE_URL /
# REDIS_URL by Compose, so they must be letters/digits only — any other
# character would corrupt the URL. Fail early with a clear message rather
# than with an opaque connection error after the stack is half-updated.
read_env_value() {
  grep -E "^$1[[:space:]]*=" "${ENV_FILE}" | tail -n 1 | cut -d= -f2- \
    | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' || true
}
for var in POSTGRES_PASSWORD REDIS_PASSWORD; do
  value="$(read_env_value "${var}")"
  if [[ ! "${value}" =~ ^[A-Za-z0-9]+$ ]]; then
    log "ERROR: ${var} in ${ENV_FILE} must contain only letters and digits (it is inserted into a URL); generate one with: openssl rand -hex 24"
    exit 1
  fi
done

compose() {
  docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}" "$@"
}

DOMAIN="$(grep -E '^DOMAIN[[:space:]]*=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2- \
  | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' || true)"
API_BASE="${SMOKE_API_BASE:-https://api.${DOMAIN}/api/v1}"
APP_ORIGIN="${SMOKE_APP_ORIGIN:-https://app.${DOMAIN}}"

log "pulling latest main in ${REPO_ROOT}"
git -C "${REPO_ROOT}" pull --ff-only

log "building images"
compose build

log "applying migrations (one-shot migrate service)"
compose run --rm migrate

log "restarting the stack"
compose up -d

log "smoke testing ${API_BASE} (origin ${APP_ORIGIN})"
"${SCRIPT_DIR}/smoke.sh" "${API_BASE}" "${APP_ORIGIN}"

log "deploy complete"
