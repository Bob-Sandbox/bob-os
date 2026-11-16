#!/bin/sh
# Memory stores end to end (CONTRACTS section 6) through the `bobos` CLI, with fake Bob (no credits):
#
#   apply memory/notes.yaml / memory import / a session with --memory notes writes a memory
#   (fake Bob's MEMORY-WRITE line) / memory cat / the session's patch has no .bobos/ path /
#   a session with --memory notes:read_only is refused (memory.refused) / clean up
#
# Usage: e2e/memory.sh
# Environment:
#   BOBOS_API_URL, BOBOS_API_TOKEN  test a server that is already running, with fake Bob and the
#                  native backend. The script then does not run `bobos up` or `bobos down`.
#                  Without them, the script starts and removes its own stack:
#   BOBOS_PROJECT  name of the test stack (default bobos-dev-mem); it must not be running
#   BOBOS_PORT     host port (default 7702)
#   BOBOS_E2E_REPO repository to work on (default https://github.com/octocat/Hello-World)
#   BOBOS_E2E_KEEP=1  leave the stack running at the end
# Needs: the built CLI (cli/dist/index.js; run `npm run build` in cli/), node, python3.
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
project="${BOBOS_PROJECT:-bobos-dev-mem}"
port="${BOBOS_PORT:-7702}"
repo="${BOBOS_E2E_REPO:-https://github.com/octocat/Hello-World}"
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
    [ $status = 0 ] && echo "e2e memory: all steps passed" || echo "e2e memory: FAILED (exit $status)" >&2
}
trap cleanup EXIT

# Wait until the session's turn ends; allow an approval as a person would. Prints state/reason.
wait_turn() {
    state=""
    while :; do
        for _ in $(seq 1 300); do
            state="$(bobos sessions get "$1" --json | field 'd["state"] + "/" + str(d["reason"])')"
            case "$state" in running/*) sleep 2 ;; *) break ;; esac
        done
        [ "${state#idle/}" = awaiting_approval ] || break
        approval="$(bobos sessions get "$1" --json | field 'd["pending_approvals"][0]["id"]')"
        bobos sessions approve "$1" "$approval" >/dev/null
    done
    echo "$state"
}

# The session's events as a JSON list, in a file.
events() {
    bobos sessions events "$1" --json > "$work/events.raw"
    python3 - "$work/events.raw" > "$2" <<'PY'
import json, sys
text = open(sys.argv[1]).read()
try:
    events = json.loads(text)
    events = events["events"] if isinstance(events, dict) else events
except json.JSONDecodeError:
    events = [json.loads(line) for line in text.splitlines() if line.strip()]
print(json.dumps(events))
PY
}

# 1. Start Bob OS (or use the running server), with fake Bob.
if [ "$external" = 1 ]; then
    health="$(curl -fsS "${BOBOS_API_URL%/}/v1/health")" || fail "server health at $BOBOS_API_URL"
    [ "$(printf "%s" "$health" | field 'd.get("backend")')" = native ] || fail "memory stores need the native backend: $health"
    pass "server at $BOBOS_API_URL"
else
    bobos up --port "$port" --fake-bob > "$work/up.txt"
    pass "bobos up"
fi
BOB_API_KEY=fake-key-for-e2e bobos secrets set BOB_API_KEY --from-env BOB_API_KEY >/dev/null
bobos apply "$root/examples/pr-reviewer" --yes >/dev/null
pass "agent pr-reviewer"

# 2. A memory store from a definition file, filled from a folder.
mkdir -p "$work/defs/memory" "$work/seed/lessons"
cat > "$work/defs/memory/notes.yaml" <<'YAML'
name: notes
description: What the e2e test learns.
YAML
bobos apply "$work/defs" --yes >/dev/null
[ "$(bobos memory get notes --json | field 'd["name"]')" = notes ] || fail "apply memory/notes.yaml"
pass "apply memory/notes.yaml"
printf 'Use tabs.\n' > "$work/seed/conventions.md"
printf 'The first lesson.\n' > "$work/seed/lessons/first.md"
printf 'not imported\n' > "$work/seed/.hidden"
bobos memory import notes "$work/seed" >/dev/null
paths="$(bobos memory ls notes --json | field 'sorted(m["path"] for m in d["memories"])')"
case "$paths" in *"'/conventions.md'"*"'/lessons/first.md'"*) ;; *) fail "memory import: $paths" ;; esac
case "$paths" in *hidden*) fail "memory import took a dot file: $paths" ;; esac
[ "$(bobos memory cat notes /conventions.md)" = "Use tabs." ] || fail "memory cat after import"
pass "memory import (2 files)"

# 3. A session with the store writes a memory; it is saved when the turn ends.
# A new text each run, so that a store left by a failed run still sees a change.
stamp="$(date +%s)"
sid="$(bobos sessions start pr-reviewer --repo "$repo" --memory notes \
        --message "MEMORY-WRITE notes /lessons/probe.md probe ok $stamp" --json | field 'd["id"]')"
[ -n "$sid" ] || fail "sessions start --memory notes"
[ "$(bobos sessions get "$sid" --json | field 'd["memory_stores"]')" = "[{'store': 'notes', 'access': 'read_write', 'instructions': None}]" ] \
    || fail "the session's memory_stores"
state="$(wait_turn "$sid")"
[ "$state" = idle/end_turn ] || fail "the writing turn ended as $state"
case "$(bobos memory cat notes /lessons/probe.md)" in *"probe ok $stamp"*) ;; *) fail "memory cat /lessons/probe.md" ;; esac
events "$sid" "$work/events-1.json"
python3 - "$work/events-1.json" <<'PY' || fail "memory.updated event"
import json, sys
events = json.load(open(sys.argv[1]))
updated = [e["data"] for e in events if e["type"] == "memory.updated"]
assert any(u["store"] == "notes" and "/lessons/probe.md" in u["created"] + u["updated"] for u in updated), updated
assert not [e for e in events if e["type"] in ("memory.refused", "memory.conflict")], events
PY
version="$(bobos memory versions notes /lessons/probe.md --json | field 'd["versions"][0]["session_id"]')"
[ "$version" = "$sid" ] || fail "the version names the session: $version"
pass "a session wrote /lessons/probe.md (memory.updated, version by $sid)"

# 4. Memory is not work: no .bobos/ path in the session's changes or patch.
bobos sessions result "$sid" --patch --json > "$work/result.json"
python3 - "$work/result.json" <<'PY' || fail "the result holds a .bobos/ path"
import json, sys
ws = json.load(open(sys.argv[1]))["workspace"]
paths = [f["path"] for f in ws.get("changed_files") or []]
assert not [p for p in paths if ".bobos/" in p or p.startswith(".bobos")], paths
assert ".bobos/" not in (ws.get("patch") or ""), "patch names .bobos/"
PY
pass "result: no .bobos/ path in changed_files or patch"

# 5. A read-only attachment: the change is refused and not saved.
sid2="$(bobos sessions start pr-reviewer --repo "$repo" --memory notes:read_only \
         --message "MEMORY-WRITE notes /x.md nope" --json | field 'd["id"]')"
state="$(wait_turn "$sid2")"
[ "$state" = idle/end_turn ] || fail "the read-only turn ended as $state"
events "$sid2" "$work/events-2.json"
python3 - "$work/events-2.json" <<'PY' || fail "memory.refused event"
import json, sys
events = json.load(open(sys.argv[1]))
refused = [e["data"] for e in events if e["type"] == "memory.refused"]
assert any(r["store"] == "notes" and r.get("path") == "/x.md" for r in refused), refused
assert not [e for e in events if e["type"] == "memory.updated"], events
PY
if bobos memory cat notes /x.md >/dev/null 2>&1; then fail "/x.md was saved from a read-only session"; fi
pass "read only: memory.refused, /x.md not saved"

# 6. Clean up: a store is deleted only when no session that is not ended has it.
if bobos memory delete notes --yes >/dev/null 2>&1; then fail "deleted a store that live sessions have"; fi
bobos sessions archive "$sid" >/dev/null
bobos sessions archive "$sid2" >/dev/null
bobos memory delete notes --yes >/dev/null || fail "memory delete after the sessions ended"
if bobos memory get notes >/dev/null 2>&1; then fail "the store is still there after delete"; fi
pass "memory delete (refused while in use, then done)"
