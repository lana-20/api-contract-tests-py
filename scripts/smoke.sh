#!/usr/bin/env bash
# A tiny curl smoke test: is the API up, and do auth and the main paths work?
# Runs in CI before the pytest suite, so a broken deploy fails in seconds.
#
# Usage: scripts/smoke.sh [base-url]      (default http://127.0.0.1:8000)
#        TOKEN=... scripts/smoke.sh        (default alice-token, from the demo seed data)
set -euo pipefail

BASE_URL="${1:-http://127.0.0.1:8000}"
TOKEN="${TOKEN:-alice-token}"
failures=0

# check <description> <expected-status> <curl args...>
check() {
  local description="$1" expected="$2"
  shift 2
  local status
  status=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 "$@")
  if [[ "$status" == "$expected" ]]; then
    echo "ok    $status  $description"
  else
    echo "FAIL  $status  $description (expected $expected)"
    failures=$((failures + 1))
  fi
}

check "health check, no token"              200 "$BASE_URL/health"
check "list contacts"                       200 -H "Authorization: Bearer $TOKEN" "$BASE_URL/contacts"
check "list contacts without a token"       401 "$BASE_URL/contacts"
check "read-only token cannot create"       403 -H "Authorization: Bearer alice-read-only" \
  -H 'Content-Type: application/json' --data-raw '{"name":"X","email":"x@example.com"}' "$BASE_URL/contacts"
check "missing contact"                     404 -H "Authorization: Bearer $TOKEN" "$BASE_URL/contacts/c_999"
check "OpenAPI document is served"          200 "$BASE_URL/openapi.json"
check "Swagger UI is served"                200 "$BASE_URL/docs"

# Errors must be RFC 9457 problem details.
content_type=$(curl -sS -o /dev/null -w '%{content_type}' --max-time 5 "$BASE_URL/contacts")
if [[ "$content_type" == application/problem+json* ]]; then
  echo "ok    401  errors use application/problem+json"
else
  echo "FAIL  errors use application/problem+json (got '$content_type')"
  failures=$((failures + 1))
fi

if ((failures > 0)); then
  echo "$failures smoke check(s) failed"
  exit 1
fi
echo "all smoke checks passed"
