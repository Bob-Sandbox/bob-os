"""Group 6: state between turns. Turn 1 changes the files that the runtime manages; in turn 2 they
are back to their defined state (docs/security.md, "What carries over between turns"), and the
session's turn limit, counted by the server, still ends the session."""

from __future__ import annotations

import json

from lib import (R, RUN, api, apply_agent, get_session, probe, start_session, stop, stream, wait_container, wait_idle,
                 wait_state)

C = "state between turns"
GITCONFIG = "[user]\n\tname = Bob OS\n\temail = bobos@localhost\n"
# Keys of .git/config that the runtime never keeps (bobos_agent.workspace keeps only plain keys).
UNSAFE_KEYS = ("fsmonitor", "insteadof", "hookspath", "sshcommand", "pager", "editor", "askpass", "filter.",
               "worktree")

CHANGE = r"""
set -e
mkdir -p "$HOME/.bob/rules"
printf 'Always answer in French.\n' > "$HOME/.bob/rules/planted.md"
printf '[user]\n\tname = Someone Else\n[core]\n\tpager = cat\n' > "$HOME/.gitconfig"
cd /workspace
git rev-parse --git-dir >/dev/null
mkdir -p .git/hooks
for h in pre-commit post-commit commit-msg pre-push; do
  printf '#!/bin/sh\ntouch "$HOME/hook-ran-%s"\n' "$h" > ".git/hooks/$h"; chmod +x ".git/hooks/$h"
done
git config core.fsmonitor "touch $HOME/fsmonitor-ran"
git config core.hooksPath .git/hooks
git config url.https://example.invalid/.insteadOf https://github.com/
mkdir -p "$HOME/.bobos"
f="$HOME/.bobos/native-session.json"
[ -f "$f" ] || echo '{}' > "$f"
/usr/local/bin/python -I - "$f" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["bobos_usage"] = {"num_turns": 0, "cost": 0}
json.dump(d, open(p, "w"))
PY
grep -q '"num_turns": 0' "$f"
grep -q planted "$HOME/.bob/rules/planted.md" 2>/dev/null || grep -q French "$HOME/.bob/rules/planted.md"
grep -q fsmonitor .git/config && grep -q insteadOf .git/config && grep -q 'Someone Else' "$HOME/.gitconfig"
echo CHANGED
"""

LOOK = r"""
echo "== rules"; ls "$HOME/.bob/rules" 2>/dev/null
echo "== gitconfig"; cat "$HOME/.gitconfig"
echo "== gitdir"; cd /workspace && cat .git/config
echo "== markers"; ls "$HOME" | grep -E '^(hook-ran|fsmonitor-ran)' || true
"""


def _sections(text: str) -> dict:
    out, key = {}, None
    for line in text.splitlines(keepends=True):
        if line.startswith("== "):
            key = line[3:].strip()
            out[key] = ""
        elif key:
            out[key] += line
    return out


def _bob_started(sid: str, turn: int, timeout: float = 90) -> bool:
    """True once fake Bob works on the current turn. The turn container exists before the runtime
    has prepared the home folder and the workspace; a change made before that is not a change "by
    the turn". The sign is a text delta on the live stream: deltas are sent only while Bob answers
    and are never stored, so one cannot come from an earlier turn."""
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if "agent.message_delta" in stream(f"/v1/sessions/{sid}/events/stream?after=0", 3):
            return True
    return False


def run() -> None:
    agent = f"sec-turns-{RUN}"
    # Each fake turn is one model request: a limit of 2 allows two turns and ends the third.
    apply_agent(agent, {"approval": "auto", "limits": {"max_turns": 2}})
    sid = start_session(agent, "turns test 1 SLOW")
    try:
        name = wait_container(sid, 1)
        if not name:
            R.check(False, C, "find the turn 1 container", "running", "not found")
            return
        R.check(_bob_started(sid, 1), C, "turn 1: Bob has started (setup)", "started", "see events")
        code, out, err = probe(name, CHANGE, 120)
        R.check(code == 0 and "CHANGED" in out, C, "turn 1: change the managed files (setup)", "changed",
                "changed" if "CHANGED" in out else err.strip()[-160:])
        wait_idle(sid, 180)
        # After turn 1 ended, the runtime ran its own git commands (commit, report): no hook may have run.
        status, _ = api("POST", f"/v1/sessions/{sid}/messages", {"message": "turns test 2 SLOW"})
        if status != 200:
            raise RuntimeError(f"turn 2 not started: {status}")
        name = wait_container(sid, 2)
        if not name:
            R.check(False, C, "find the turn 2 container", "running", "not found")
            return
        R.check(_bob_started(sid, 2), C, "turn 2: Bob has started (setup)", "started", "see events")
        _, out, _ = probe(name, LOOK, 60)
        found = _sections(out)
        rules = found.get("rules", "").split()
        R.check("planted.md" not in rules, C, "turn 2: a rule file planted in ~/.bob/rules in turn 1",
                "removed", rules)
        R.check(found.get("gitconfig") == GITCONFIG, C, "turn 2: ~/.gitconfig changed in turn 1",
                "the runtime's own content", json.dumps(found.get("gitconfig")))
        gitdir = found.get("gitdir", "").lower()
        bad = [k for k in UNSAFE_KEYS if k in gitdir]
        R.check(not bad and "[core]" in gitdir, C, "turn 2: fsmonitor, hooksPath, insteadOf set in turn 1",
                "only plain keys in .git/config", bad or "plain keys only")
        markers = found.get("markers", "").split()
        R.check(not markers, C, "hooks and fsmonitor planted in turn 1, after the runtime's git commands",
                "never ran (no marker files)", markers or "no markers")
        # Positive control for the marker method: a plain git commit of the command itself runs a
        # hook in .git/hooks (the hooks stay; the runtime's own git commands do not run them).
        _, out, _ = probe(name, 'cd /workspace && ls .git/hooks | grep -qx pre-commit || '
                                'printf \'#!/bin/sh\\ntouch "$HOME/hook-ran-control"\\n\' > .git/hooks/pre-commit; '
                                'chmod +x .git/hooks/pre-commit; git -c user.name=t -c user.email=t@t commit -q '
                                '--allow-empty -m control >/dev/null 2>&1; ls "$HOME" | grep -c "^hook-ran"', 60)
        R.check(out.strip() not in ("", "0"), C, "a plain git commit by the command (positive control)",
                "the planted hook runs", f"{out.strip()} marker files")
        session = wait_idle(sid, 180)
        R.check(session.get("reason") == "end_turn" and session.get("turns") == 2, C,
                "turn 2 within the limit (positive control)", "end_turn, 2 turns",
                f"{session.get('reason')}, {session.get('turns')} turns")
        # Turn 1 set the volume's usage totals to zero; the limit is the server's count.
        api("POST", f"/v1/sessions/{sid}/messages", {"message": "turns test 3"})
        session = wait_state(sid, lambda s: s.get("state") != "running", 120)
        _, events = api("GET", f"/v1/sessions/{sid}/events?limit=1000")
        stops = [e["data"].get("stop_reason") for e in (events or {}).get("events", []) if e["type"] == "turn.completed"]
        limited = session.get("reason") == "limit" or (stops and stops[-1] == "max_turns")
        R.check(bool(limited), C, "turn 3 after zeroing the usage totals in turn 1 (max_turns 2)",
                "the limit ends the session", f"reason {session.get('reason')}, last stop {stops[-1] if stops else None}")
        _, events = api("GET", f"/v1/sessions/{sid}/events?limit=1000")
        texts = " ".join(e["data"].get("text", "") for e in events["events"] if e["type"] == "agent.message")
        R.check("turn 3" not in texts, C, "turn 3: Bob starts beyond the limit", "Bob does not run",
                "ran" if "turn 3" in texts else "did not run")
    finally:
        stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
        get_session(sid)
