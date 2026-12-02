#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8080}"
COOKIE_JAR="$(mktemp)"
TMP_BODY="$(mktemp)"
trap 'rm -f "$COOKIE_JAR" "$TMP_BODY"' EXIT

pass() { printf '  ✓ %s\n' "$1"; }
fail() { printf '  ✗ %s\n' "$1" >&2; exit 1; }

request() {
  local host="$1"; shift
  curl -sS -H "Host: ${host}" "$@"
}

status() {
  local host="$1" path="$2"
  curl -sS -o /dev/null -w '%{http_code}' -H "Host: ${host}" "${BASE_URL}${path}"
}

echo "Smoke test against ${BASE_URL}"

health="$(request coyoacan.localhost "${BASE_URL}/health")"
echo "$health" | grep -q '"status":"ok"' && pass "health" || fail "health"

request coyoacan.localhost "${BASE_URL}/" | grep -q "Consultorios Coyoacán" \
  && pass "clinic landing" || fail "clinic landing"

request migracion.localhost "${BASE_URL}/" | grep -q "Corredores de Migración" \
  && pass "ngo landing" || fail "ngo landing"

request coyoacan.localhost "${BASE_URL}/terminal" | grep -q "terminal-output" \
  && pass "terminal page" || fail "terminal page"

request coyoacan.localhost "${BASE_URL}/portal" | grep -q "Galería de gráficas" \
  && pass "portal page" || fail "portal page"

request coyoacan.localhost "${BASE_URL}/static/terminal.js" | grep -q "AUTH_OPTIONS" \
  && pass "static assets" || fail "static assets"

first="$(request coyoacan.localhost -c "$COOKIE_JAR" -b "$COOKIE_JAR" \
  -H 'Content-Type: application/json' \
  -d '{"timezone":"America/Mexico_City","screen":"1440x900","language":"es-MX"}' \
  "${BASE_URL}/api/session/init")"
echo "$first" | grep -q '"familiarity_score":0' \
  && pass "first visit is a stranger" || fail "first visit score"

second="$(request coyoacan.localhost -c "$COOKIE_JAR" -b "$COOKIE_JAR" \
  -H 'Content-Type: application/json' \
  -d '{"timezone":"America/Mexico_City","screen":"1440x900","language":"es-MX"}' \
  "${BASE_URL}/api/session/init")"
echo "$second" | grep -q '"predicted_bucket":"Likely Returning"' \
  && pass "returning visitor familiarity" || fail "returning visitor score"

session_id="$(echo "$second" | jq -r '.session_id')"

request coyoacan.localhost -b "$COOKIE_JAR" -H 'Content-Type: application/json' \
  -d '{"session_id":"'"$session_id"'","events":[{"type":"click","x":10,"y":20,"value":"must-be-redacted"}]}' \
  "${BASE_URL}/api/telemetry" | grep -q '"ok":true' \
  && pass "telemetry write" || fail "telemetry write"

request coyoacan.localhost -b "$COOKIE_JAR" -H 'Content-Type: application/json' \
  -d '{"name":"Demo Lead","email":"lead@example.com","phone":"+525500000000","message":"Hola","consent":true,"utm":{"utm_source":"test"}}' \
  "${BASE_URL}/api/leads" | grep -q '"lead_id"' \
  && pass "lead write" || fail "lead write"

request coyoacan.localhost -b "$COOKIE_JAR" -H 'Content-Type: application/json' \
  -d '{"email":"demo@coyoacan.example"}' \
  "${BASE_URL}/api/demo/login" | grep -q '"ok":true' \
  && pass "demo login" || fail "demo login"

request coyoacan.localhost -b "$COOKIE_JAR" "${BASE_URL}/api/tasks" | grep -q '"tasks"' \
  && pass "tasks" || fail "tasks"

request coyoacan.localhost -b "$COOKIE_JAR" "${BASE_URL}/api/charts" | grep -q '"charts"' \
  && pass "charts" || fail "charts"

request migracion.localhost "${BASE_URL}/api/charts" > "$TMP_BODY" || true
grep -q '"detail":"Login required"' "$TMP_BODY" \
  && pass "auth required for charts" || fail "auth required for charts"

test "$(status unknown.localhost /health)" = "200" \
  && pass "health bypasses tenant resolution" || fail "health status"

test "$(status unknown.localhost /)" = "404" \
  && pass "unknown tenant returns 404" || fail "unknown tenant status"

echo "All smoke checks passed."
