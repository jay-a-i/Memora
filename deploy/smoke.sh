#!/usr/bin/env bash
# Post-deploy smoke test against the public URLs.
#
#   deploy/smoke.sh https://api.example.com/api/v1 https://app.example.com
#
# Checks: health contract, unauthenticated /auth/me is 401, CORS preflight
# succeeds for the app origin (with credentials) and not for a random
# origin. When TEST_EMAIL / TEST_PASSWORD are set it also logs in and
# verifies the session cookie flags (Secure, HttpOnly, SameSite), then
# opens a real SSE chat stream with that account and requires the first
# frame to arrive inside the timeout (i.e. the proxy is not buffering).
# The test account needs a verified email and a credit balance for the
# SSE step; without test credentials those two checks are skipped, not
# failed. Exits non-zero if any performed check fails.
set -uo pipefail

API_BASE="${1:-}"
APP_ORIGIN="${2:-}"
if [[ -z "${API_BASE}" || -z "${APP_ORIGIN}" ]]; then
  echo "usage: $0 <api-base> <app-origin>" >&2
  echo "  e.g. $0 https://api.example.com/api/v1 https://app.example.com" >&2
  exit 2
fi
API_BASE="${API_BASE%/}"

FAILURES=0
pass() { printf 'PASS %s\n' "$*"; }
fail() { printf 'FAIL %s\n' "$*"; FAILURES=$((FAILURES + 1)); }
skip() { printf 'SKIP %s\n' "$*"; }

WORKDIR="$(mktemp -d)"
trap 'rm -rf "${WORKDIR}"' EXIT

# --- 1. Health contract -----------------------------------------------------
if curl -sS --max-time 15 -o "${WORKDIR}/health.json" -w '%{http_code}' \
    "${API_BASE}/health" > "${WORKDIR}/health.code" 2>/dev/null \
    && [[ "$(cat "${WORKDIR}/health.code")" == "200" ]] \
    && grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"' "${WORKDIR}/health.json"; then
  pass "GET /health -> 200 {\"status\":\"ok\"}"
else
  fail "GET /health did not return 200 {\"status\":\"ok\"} (body: $(cat "${WORKDIR}/health.json" 2>/dev/null))"
fi

# --- 2. Unauthenticated /auth/me is 401 --------------------------------------
code="$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' "${API_BASE}/auth/me" 2>/dev/null || true)"
if [[ "${code}" == "401" ]]; then
  pass "GET /auth/me without a cookie -> 401"
else
  fail "GET /auth/me without a cookie -> ${code} (expected 401)"
fi

# --- 3. CORS preflight: app origin allowed, random origin not ----------------
preflight_headers="${WORKDIR}/preflight-app.txt"
curl -sS --max-time 15 -D "${preflight_headers}" -o /dev/null -X OPTIONS \
  -H "Origin: ${APP_ORIGIN}" \
  -H "Access-Control-Request-Method: GET" \
  "${API_BASE}/documents/" 2>/dev/null || true
# curl -D writes CRLF line endings; strip carriage returns so grep patterns
# anchored at end-of-line match header values exactly.
tr -d '\r' < "${preflight_headers}" > "${preflight_headers}.clean" \
  && mv "${preflight_headers}.clean" "${preflight_headers}"
if grep -qi "^access-control-allow-origin: ${APP_ORIGIN}$" "${preflight_headers}" \
    && grep -qi '^access-control-allow-credentials: true' "${preflight_headers}"; then
  pass "CORS preflight from ${APP_ORIGIN} allowed with credentials"
else
  fail "CORS preflight from ${APP_ORIGIN} not allowed with credentials"
fi

evil_headers="${WORKDIR}/preflight-evil.txt"
curl -sS --max-time 15 -D "${evil_headers}" -o /dev/null -X OPTIONS \
  -H "Origin: https://evil.example.com" \
  -H "Access-Control-Request-Method: GET" \
  "${API_BASE}/documents/" 2>/dev/null || true
tr -d '\r' < "${evil_headers}" > "${evil_headers}.clean" \
  && mv "${evil_headers}.clean" "${evil_headers}"
if grep -qi '^access-control-allow-origin:' "${evil_headers}"; then
  fail "CORS preflight from a random origin unexpectedly allowed"
else
  pass "CORS preflight from a random origin denied"
fi

# --- 4+5. Login cookie flags and an unbuffered SSE stream (need a test user) -
if [[ -z "${TEST_EMAIL:-}" || -z "${TEST_PASSWORD:-}" ]]; then
  skip "login cookie flags (set TEST_EMAIL / TEST_PASSWORD to enable)"
  skip "SSE first-bytes check (set TEST_EMAIL / TEST_PASSWORD to enable)"
else
  JAR="${WORKDIR}/cookies.txt"
  HEADERS="${WORKDIR}/login.headers"
  # Values are interpolated verbatim: keep them free of quotes/backslashes.
  login_code="$(curl -sS --max-time 15 -D "${HEADERS}" -o "${WORKDIR}/login.json" \
    -c "${JAR}" -w '%{http_code}' -H 'Content-Type: application/json' \
    -d "{\"username_or_email\":\"${TEST_EMAIL}\",\"password\":\"${TEST_PASSWORD}\"}" \
    "${API_BASE}/auth/login" 2>/dev/null || true)"
  tr -d '\r' < "${HEADERS}" > "${HEADERS}.clean" \
    && mv "${HEADERS}.clean" "${HEADERS}"
  if [[ "${login_code}" != "200" ]]; then
    fail "POST /auth/login with the test account -> ${login_code} (expected 200)"
    skip "SSE first-bytes check (login failed)"
  else
    cookie_line="$(grep -i '^set-cookie:' "${HEADERS}" | grep -i 'memora_session=' | head -n 1 || true)"
    if [[ -z "${cookie_line}" ]]; then
      fail "login response set no memora_session cookie"
    else
      for flag in Secure HttpOnly SameSite; do
        if grep -qi "${flag}" <<< "${cookie_line}"; then
          pass "session cookie carries ${flag}"
        else
          fail "session cookie is missing ${flag}: ${cookie_line}"
        fi
      done
    fi

    session_body="$(curl -sS --max-time 15 -b "${JAR}" -H 'Content-Type: application/json' \
      -d '{}' "${API_BASE}/chat/sessions" 2>/dev/null || true)"
    session_id="$(printf '%s' "${session_body}" \
      | sed -n 's/.*"id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)"
    if [[ -z "${session_id}" ]]; then
      fail "could not create a chat session for the SSE check (body: ${session_body})"
    else
      turn_id="smoke-$(date +%s)"
      printf '{"session_id":"%s","turn_id":"%s","messages":[{"role":"user","content":"Reply with exactly: smoke ok"}]}' \
        "${session_id}" "${turn_id}" > "${WORKDIR}/payload.json"
      # curl is expected to be cut off by timeout if the model keeps
      # streaming past the window; any first frame inside it proves the
      # proxy flushes instead of buffering the whole response.
      timeout "${SMOKE_STREAM_TIMEOUT:-30}" curl -sN --max-time "${SMOKE_STREAM_TIMEOUT:-30}" \
        -b "${JAR}" -H 'Content-Type: application/json' \
        -d @"${WORKDIR}/payload.json" "${API_BASE}/chat/stream" \
        > "${WORKDIR}/stream.out" 2>/dev/null || true
      if grep -q 'Insufficient credits' "${WORKDIR}/stream.out"; then
        fail "SSE stream returned 402 — grant the test account credits (see deploy/README.md)"
      elif grep -Eq '^(data:|: keep-alive)' "${WORKDIR}/stream.out"; then
        pass "SSE stream delivered its first frame without buffering"
      else
        fail "no SSE frame arrived within ${SMOKE_STREAM_TIMEOUT:-30}s (buffering proxy or dead stream)"
      fi
    fi
  fi
fi

if (( FAILURES > 0 )); then
  echo "smoke: ${FAILURES} check(s) FAILED"
  exit 1
fi
echo "smoke: all performed checks passed"
