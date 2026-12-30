#!/usr/bin/env bash
# deploy/tests/test_smoke_headers_crlf.sh
#
# Verifies that the header greps used by deploy/smoke.sh tolerate CRLF line
# endings: curl -D writes carriage returns, so smoke.sh strips them with
# tr -d '\r' before grepping. This test runs those exact grep patterns
# against a CRLF fixture, before and after stripping.

set -uo pipefail

failures=0
check() {  # check <description> <command...>
  local desc="$1"
  shift
  if "$@"; then
    echo "PASS: $1"
  else
    echo "FAIL: $1"
    failures=$((failures + 1))
  fi
}

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

fixture="$WORKDIR/crlf-headers.txt"
stripped="$WORKDIR/crlf-headers.clean.txt"
origin="https://app.example.com"

# A curl -D header dump with CRLF line endings.
printf 'HTTP/1.1 204 No Content\r\n' > "$fixture"
printf 'access-control-allow-origin: %s\r\n' "$origin" >> "$fixture"
printf 'access-control-allow-credentials: true\r\n' >> "$fixture"
printf 'access-control-expose-headers: Retry-After\r\n' >> "$fixture"
printf '\r\n' >> "$fixture"

# Stripping carriage returns must succeed.
tr -d '\r' < "$fixture" > "$stripped"
check "tr strips carriage returns" test -s "$stripped"

# End-of-line-anchored greps (as used by smoke.sh) match the stripped text.
check "allow-origin anchor matches" grep -qi "^access-control-allow-origin: ${origin}$" "$stripped"
check "credentials anchor matches" grep -qi '^access-control-allow-credentials: true$' "$stripped"

# Stripping must actually remove the carriage-return bytes (grep on some
# platforms reads text mode and never sees them).
check "tr strips carriage return bytes" test "$(wc -c < "$fixture")" -gt "$(wc -c < "$stripped")"

# Cookie header extraction (smoke.sh) must still work after stripping.
printf 'HTTP/1.1 200 OK\r\n' > "$fixture"
printf 'set-cookie: memora_session=abc123; Secure; HttpOnly; SameSite=Lax\r\n' >> "$fixture"
printf 'content-type: application/json\r\n\r\n' >> "$fixture"
tr -d '\r' < "$fixture" > "$stripped"
check "set-cookie line extracted" grep -qi '^set-cookie:' "$stripped"
check "memora_session present" grep -qi 'memora_session=' "$stripped"
check "cookie flag Secure present" grep -qi 'secure' "$stripped"
check "cookie flag HttpOnly present" grep -qi 'httponly' "$stripped"
check "cookie flag SameSite=Lax present" grep -qi 'samesite=lax' "$stripped"

if (( failures > 0 )); then
  echo "crlf header test: ${failures} check(s) FAILED"
  exit 1
fi
echo "crlf header test: all checks passed"
