#!/bin/sh
# Drive the /v1 API with curl against a running stack with fake Bob.
# Checks: health, agent apply (create, unchanged, unknown key), secrets, a session with two turns
# in two sandboxes, an approval, events with no gaps, the stream, the result, archive.
#
# Usage: e2e/api-smoke.sh
# Environment:
#   BOBOS_API_URL, BOBOS_API_TOKEN  the server to test, for example a stack started from deploy/
#                  with compose (e2e.yml does this). Without them, the stack of e2e/dev-up.sh:
#                  BOBOS_PROJECT, BOBOS_PORT and BOBOS_STATE as for dev-up.sh.
#   BOBOS_PROJECT  the stack name; sandbox containers are named <stack>-sbx-* (default bobos)
#   BOBOS_ENGINE   podman or docker, to check that no sandbox container is left (skipped if neither)
# Needs curl and python3.
# It stores a fake BOB_API_KEY only if none is stored: with a real key and a server without
# fake Bob the turns are real Bob turns and cost credits.
set -eu

project="${BOBOS_PROJECT:-bobos}"
if [ -n "${BOBOS_API_URL:-}" ]; then
    [ -n "${BOBOS_API_TOKEN:-}" ] || { echo "error: BOBOS_API_URL is set but BOBOS_API_TOKEN is not" >&2; exit 1; }
    base="${BOBOS_API_URL%/}/v1"
else
    port="${BOBOS_PORT:-7700}"
    state="${BOBOS_STATE:-$HOME/.bobos-dev}/$project.env"
    # shellcheck source=/dev/null
    . "$state"
    base="http://127.0.0.1:$port/v1"
fi
engine="${BOBOS_ENGINE:-$(command -v podman >/dev/null 2>&1 && echo podman || { command -v docker >/dev/null 2>&1 && echo docker; } || true)}"

auth="Authorization: Bearer $BOBOS_API_TOKEN"
api() { method="$1"; path="$2"; shift 2; curl -sS -X "$method" -H "$auth" -H 'content-type: application/json' "$@" "$base$path"; }
field() { python3 -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {}, {'d': d}))" "$1"; }
pass() { echo "ok   $1"; }
fail() { echo "FAIL $1" >&2; exit 1; }
check() { [ "$2" = "$3" ] && pass "$1" || fail "$1: expected '$3', got '$2'"; }
wait_idle() {
    for _ in $(seq 1 120); do
        s="$(api GET "/sessions/$1")"
        [ "$(printf "%s" "$s" | field 'd["state"]')" != running ] && { printf "%s" "$s"; return; }
        sleep 1
    done
    fail "session $1 still running after 120 s"
}

check "health" "$(curl -sS "$base/health" | field 'd["status"], d["engine"], d["database"]')" "('ok', 'ok', 'ok')"
check "auth required" "$(curl -s -o /dev/null -w '%{http_code}' "$base/agents")" "401"

agent='{"manifest":{"name":"smoke-agent","description":"API smoke test","approval":"ask","skills":["./skills/hello"]},
        "instructions":"You are a smoke test.","files":{"skills/hello/SKILL.md":"# Hello"}}'
r="$(api POST /agents/apply -d "$agent")"
action="$(printf "%s" "$r" | field 'd["action"]')"
[ "$action" = create ] || [ "$action" = unchanged ] || fail "agent apply: $r"; pass "agent apply ($action)"
check "agent apply again" "$(api POST /agents/apply -d "$agent" | field 'd["action"]')" "unchanged"
check "unknown manifest key" "$(api POST /agents/apply -d '{"manifest":{"name":"x","nope":1},"instructions":"x"}' -o /dev/null -w '%{http_code}')" "422"
check "agent listed" "$(api GET /agents | field '"smoke-agent" in [a["id"] for a in d["agents"]]')" "True"

if [ "$(api GET /secrets | field '"BOB_API_KEY" in [s["name"] for s in d["secrets"]]')" != True ]; then
    api PUT /secrets/BOB_API_KEY -d '{"value":"fake-key-for-the-smoke-test"}' >/dev/null
fi
check "secret values never returned" "$(api GET /secrets | grep -c 'value' || true)" "0"
check "default environment" "$(api GET /environments/default | field 'd["status"]')" "ready"

sid="$(api POST /sessions -d '{"agent":"smoke-agent","message":"first turn"}' | field 'd["id"]')"
pass "session started: $sid"
check "turn 1" "$(wait_idle "$sid" | field 'd["reason"], d["turns"]')" "('end_turn', 1)"
if [ -n "$engine" ]; then
    check "no sandbox left after turn 1" "$("$engine" ps -aq --filter "name=^$project-sbx-" | wc -l | tr -d ' ')" "0"
else
    echo "skip no sandbox left after turn 1 (no engine CLI)"
fi

api POST "/sessions/$sid/messages" -d '{"message":"second turn APPROVAL"}' >/dev/null
for _ in $(seq 1 120); do
    s="$(api GET "/sessions/$sid")"
    [ "$(printf "%s" "$s" | field 'd["reason"]')" = awaiting_approval ] && break
    sleep 1
done
approval="$(printf "%s" "$s" | field 'd["pending_approvals"][0]["id"]')"
pass "approval requested: $approval"
check "busy while waiting" "$(api POST "/sessions/$sid/messages" -d '{"message":"x"}' -o /dev/null -w '%{http_code}')" "409"
api POST "/sessions/$sid/approvals/$approval" -d '{"decision":"allow"}' >/dev/null
check "turn 2" "$(wait_idle "$sid" | field 'd["reason"], d["turns"]')" "('end_turn', 2)"

events="$(api GET "/sessions/$sid/events?limit=1000")"
check "events have no gaps" "$(printf "%s" "$events" | field '[e["seq"] for e in d["events"]] == list(range(1, d["last_seq"] + 1))')" "True"
check "turn 2 resumed turn 1" "$(printf "%s" "$events" | field '"turn 2" in " ".join(e["data"].get("text", "") for e in d["events"])')" "True"
stream="$(curl -sS -N --max-time 3 2>/dev/null -H "$auth" "$base/sessions/$sid/events/stream?after=0" || true)"
check "stream replays" "$(printf "%s" "$stream" | grep -c '^id: ' | tr -d ' ')" "$(printf "%s" "$events" | field 'd["last_seq"]')"

result="$(api GET "/sessions/$sid/result")"
check "result has both files" "$(printf "%s" "$result" | field 'sorted(f["path"] for f in d["workspace"]["changed_files"])')" "['approved-2.txt', 'fake-1.txt', 'fake-2.txt']"
check "result patch" "$(printf "%s" "$result" | field '"fake-2.txt" in d["workspace"]["patch"]')" "True"
check "archive" "$(api POST "/sessions/$sid/archive" | field 'd["state"], d["reason"]')" "('ended', 'archived')"
echo "api smoke: all checks passed"
