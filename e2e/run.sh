#!/bin/sh
# The MVP acceptance test (CONTRACTS section 4): the whole user path through the `bobos` CLI.
#
#   bobos up / secrets set / apply / sessions start --repo / connect (leave, come back) /
#   events / result --patch / deployments (fire, pause, run now) / down
#
# Usage: e2e/run.sh
# Environment:
#   BOBOS_API_URL, BOBOS_API_TOKEN  test a server that is already running (for example the
#                  deploy/ bundle started with compose, as e2e.yml does). The script then does not
#                  run `bobos up` or `bobos down`; the server must run with fake Bob unless
#                  BOBOS_E2E_REAL=1. Without them, the script starts and removes its own stack:
#   BOBOS_PROJECT  name of the test stack (default bobos-dev); it must not be running
#   BOBOS_PORT     host port (default 7701)
#   BOBOS_E2E_REAL=1  use real Bob: needs BOB_API_KEY in the environment; costs credits.
#                  Default: the runtime's fake Bob (no credits).
#   BOBOS_E2E_REPO repository to work on (default https://github.com/octocat/Hello-World)
#   BOBOS_E2E_KEEP=1  leave the stack running at the end
#   BOBOS_SANDBOX_BACKEND  passed on to `bobos up` (native by default, or agno)
# Needs: the built CLI (cli/dist/index.js; run `npm run build` in cli/), node, python3.
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
project="${BOBOS_PROJECT:-bobos-dev}"
port="${BOBOS_PORT:-7701}"
repo="${BOBOS_E2E_REPO:-https://github.com/octocat/Hello-World}"
real="${BOBOS_E2E_REAL:-0}"
cli="$root/cli/dist/index.js"
external=0
[ -n "${BOBOS_API_URL:-}" ] && external=1
if [ "$external" = 1 ] && [ -z "${BOBOS_API_TOKEN:-}" ]; then
    echo "error: BOBOS_API_URL is set but BOBOS_API_TOKEN is not" >&2; exit 1
fi
[ -f "$cli" ] || { echo "error: build the CLI first: (cd cli && npm install && npm run build)" >&2; exit 1; }

# The CLI keeps its state in its own folder for this run, so the user's ~/.bobos is not touched.
home="$(mktemp -d)"
export BOBOS_HOME="$home" BOBOS_PROJECT="$project" BOBOS_SOURCE="$root"
work="$(mktemp -d)"
bobos() { node "$cli" "$@"; }
field() { python3 -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {}, {'d': d}))" "$1"; }
pass() { echo "ok   $1"; }
fail() { echo "FAIL $1" >&2; exit 1; }

cleanup() {
    status=$?
    if [ "$external" = 0 ] && [ "${BOBOS_E2E_KEEP:-0}" != 1 ]; then
        bobos down --volumes --yes >/dev/null 2>&1 || echo "warning: bobos down failed" >&2
    fi
    rm -rf "$home" "$work"
    [ $status = 0 ] && echo "e2e: all steps passed" || echo "e2e: FAILED (exit $status)" >&2
}
trap cleanup EXIT

# 1. Install / start Bob OS with one command (or use the running server).
want="${BOBOS_SANDBOX_BACKEND:-native}"
if [ "$external" = 1 ]; then
    health="$(curl -fsS "${BOBOS_API_URL%/}/v1/health")" || fail "server health at $BOBOS_API_URL"
    [ "$(printf "%s" "$health" | field 'd["status"]')" = ok ] || fail "server health: $health"
    got="$(printf "%s" "$health" | field 'd.get("backend")')"
    [ "$got" = "$want" ] || fail "server backend is $got, expected $want"
    pass "server at $BOBOS_API_URL (backend $got)"
elif [ "$real" = 1 ]; then
    [ -n "${BOB_API_KEY:-}" ] || fail "BOBOS_E2E_REAL=1 needs BOB_API_KEY in the environment"
    bobos up --port "$port" > "$work/up.txt"
else
    bobos up --port "$port" --fake-bob > "$work/up.txt"
fi
if [ "$external" = 0 ]; then
    [ "$(bobos status --json | field 'd["health"]["status"]' 2>/dev/null || bobos status --json | field 'd.get("status")')" = ok ] || fail "bobos status"
    got="$(bobos status --json | field '(d.get("health") or {}).get("backend")')"
    [ "$got" = "$want" ] || fail "server backend is $got, expected $want"
    pass "bobos up (backend $got)"
fi

# 2. The Bob API key goes into the vault (from the environment; never on the command line).
if [ "$real" = 1 ]; then
    bobos secrets set BOB_API_KEY --from-env BOB_API_KEY >/dev/null
else
    BOB_API_KEY=fake-key-for-e2e bobos secrets set BOB_API_KEY --from-env BOB_API_KEY >/dev/null
fi
[ "$(bobos secrets list --json | field '[s["name"] for s in d["secrets"]]')" = "['BOB_API_KEY']" ] || fail "secrets list"
pass "secrets set BOB_API_KEY"

# 3. A manifest for a custom agent.
bobos apply "$root/examples/pr-reviewer" --yes >/dev/null
[ "$(bobos agents get pr-reviewer --json | field 'd["definition"]["skills"]')" = "['review-checklist']" ] || fail "agent definition"
pass "apply examples/pr-reviewer"

# 4. A session with a task on a repository.
sid="$(bobos sessions start pr-reviewer --repo "$repo" \
        --message "Review the most recent commit and report at most two findings. Do not change files." --json \
        | field 'd["id"]')"
[ -n "$sid" ] || fail "sessions start"
pass "sessions start: $sid"

# 5. Follow, leave, come back. The first connect leaves after a few seconds; the session continues.
( bobos sessions connect "$sid" < /dev/null > "$work/connect-1.txt" 2>&1 & echo $! > "$work/pid" )
sleep 5
kill "$(cat "$work/pid")" 2>/dev/null || true
pass "connect, then leave"
state=""
for _ in $(seq 1 300); do
    state="$(bobos sessions get "$sid" --json | field 'd["state"] + "/" + str(d["reason"])')"
    case "$state" in running/*) sleep 2 ;; *) break ;; esac
done
# If Bob asks for an approval, allow it, as a person would at the connect prompt.
while [ "${state#idle/}" = awaiting_approval ]; do
    approval="$(bobos sessions get "$sid" --json | field 'd["pending_approvals"][0]["id"]')"
    bobos sessions approve "$sid" "$approval" >/dev/null
    for _ in $(seq 1 300); do
        state="$(bobos sessions get "$sid" --json | field 'd["state"] + "/" + str(d["reason"])')"
        case "$state" in running/*) sleep 2 ;; *) break ;; esac
    done
done
[ "$state" = idle/end_turn ] || fail "the turn ended as $state"
bobos sessions connect "$sid" < /dev/null > "$work/connect-2.txt" 2>&1
[ -s "$work/connect-2.txt" ] || fail "connect after coming back printed nothing"
pass "come back: the session is idle/end_turn and connect replays it"

# 6. See what the agent did.
bobos sessions events "$sid" --json > "$work/events.json"
python3 - "$work/events.json" <<'PY' || fail "events"
import json, sys
text = open(sys.argv[1]).read()
try:
    events = json.loads(text)
    events = events["events"] if isinstance(events, dict) else events
except json.JSONDecodeError:
    events = [json.loads(line) for line in text.splitlines() if line.strip()]
kinds = [e["type"] for e in events]
assert [e["seq"] for e in events] == list(range(1, len(events) + 1)), "gaps in seq"
for needed in ("user.message", "agent.message", "agent.tool_call", "turn.completed", "session.state"):
    assert needed in kinds, f"no {needed} event"
PY
pass "events: the log is complete and ordered"

# 7. The result: the answer and the changes.
bobos sessions result "$sid" --patch --json > "$work/result.json"
python3 - "$work/result.json" "$real" <<'PY' || fail "result"
import json, sys
r = json.load(open(sys.argv[1]))
assert r["answer"], "no answer"
ws = r["workspace"]
assert ws["branch"].startswith("bobos/"), ws
if sys.argv[2] != "1":  # the fake Bob always writes a file
    assert ws["changed_files"] and ws["patch"], "no changes in the result"
assert "patch" in ws
PY
pass "result --patch"

# 8. A deployment on a one-minute schedule fires and links its run to a session; pause stops it
#    (checked past the next fire time and one poll); run-now works while paused. Not with real Bob:
#    it starts more sessions. A new name each time, so the step can run again on the same stack.
#    BOBOS_DEPLOYMENT_POLL_SECONDS: the server's poll interval (default 15), for the waits.
if [ "$real" != 1 ]; then
poll="${BOBOS_DEPLOYMENT_POLL_SECONDS:-15}"
dep="e2e-minute-$(date +%s)"
mkdir -p "$work/deployments"
cat > "$work/deployments/$dep.md" <<MD
---
name: $dep
agent: pr-reviewer
schedule: {cron: "* * * * *", timezone: UTC}
---

Say hello in one sentence. Do not change files.
MD
bobos deployments apply "$work/deployments/$dep.md" --yes >/dev/null
[ "$(bobos deployments get "$dep" --json | field 'len(d["upcoming_runs_at"])')" = 5 ] || fail "deployments get"
run=""
for _ in $(seq 1 $(( (60 + poll + 30) / 2 ))); do
    run="$(bobos deployments runs "$dep" --json | field 'next((r["session_id"] for r in d["runs"] if r["session_id"]), "")')"
    [ -n "$run" ] && break
    sleep 2
done
[ -n "$run" ] || fail "the deployment did not fire within a minute and a poll"
[ "$(bobos sessions get "$run" --json | field 'd["agent"]')" = pr-reviewer ] || fail "the run's session"
pass "deployment fired: session $run"
bobos deployments pause "$dep" >/dev/null
sleep 3  # a firing that was already under way when the pause came is written by now
fired="$(bobos deployments runs "$dep" --json | field 'len(d["runs"])')"
manual="$(bobos deployments run "$dep" --json | field 'd["session_id"]')"
[ -n "$manual" ] || fail "deployments run while paused"
[ "$(bobos deployments runs "$dep" --json | field 'd["runs"][0]["trigger"]')" = manual ] || fail "manual run"
pass "pause, then run now: session $manual"
# Past the next fire time and one poll: a paused deployment must not have fired.
now="$(date +%s)"
sleep $(( 60 - now % 60 + poll + 5 ))
[ "$(bobos deployments runs "$dep" --json | field 'len(d["runs"])')" = "$((fired + 1))" ] || fail "a paused deployment fired"
for sid_ in "$run" "$manual"; do
    for _ in $(seq 1 150); do
        case "$(bobos sessions get "$sid_" --json | field 'd["state"]')" in running) sleep 2 ;; *) break ;; esac
    done
done
[ "$(bobos deployments runs "$dep" --failed --json | field 'len(d["runs"])')" = 0 ] || fail "runs --failed lists runs that started a session"
bobos deployments archive "$dep" >/dev/null
pass "a paused deployment does not fire past its next time; archive"
fi

# 9. Stop (only the stack this script started).
if [ "$external" = 0 ] && [ "${BOBOS_E2E_KEEP:-0}" != 1 ]; then
    bobos down --volumes --yes >/dev/null
    engine="${BOBOS_ENGINE:-$(command -v podman >/dev/null 2>&1 && echo podman || echo docker)}"
    left="$("$engine" ps -a --format '{{.Names}}' | grep -cE "^$project-(server|postgres|sbx-)" || true)"
    [ "$left" = 0 ] || fail "containers left after down: $left"
    left="$( ("$engine" volume ls --format '{{.Name}}'; "$engine" network ls --format '{{.Name}}') | grep -cE "^$project(-pgdata|-checkpoints|-sbx-.*)?$" || true)"
    [ "$left" = 0 ] || fail "volumes or networks left after down: $left"
    pass "bobos down"
fi
