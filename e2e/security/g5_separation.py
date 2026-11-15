"""Group 5: session separation. Two live sessions, A and B: each container has only its own
volumes, A cannot see B's files, and A's approval id is refused on B."""

from __future__ import annotations

import secrets as random

from lib import (R, RUN, STACK, api, apply_agent, code_of, inspect, probe, start_session, stop, wait_container,
                 wait_state)

C = "session separation"


def run() -> None:
    agent = f"sec-sep-{RUN}"
    apply_agent(agent, {"approval": "ask"})
    a = start_session(agent, "separation A APPROVAL SLOW")
    b = None
    try:
        session_a = wait_state(a, lambda s: s.get("reason") == "awaiting_approval", 120)
        approval = session_a["pending_approvals"][0]["id"]
        b = start_session(agent, "separation B SLOW")
        name_a, name_b = wait_container(a, 1), wait_container(b, 1)
        if not name_a or not name_b:
            R.check(False, C, "find both live turn containers", "running", f"A={name_a} B={name_b}")
            return
        for label, sid, other, name in (("A", a, b, name_a), ("B", b, a, name_b)):
            mounts = sorted(m.get("Name") or m.get("Source") for m in (inspect(name) or {}).get("Mounts", []))
            own = sorted([f"{STACK}-sbx-{sid}-home", f"{STACK}-sbx-{sid}-work"])
            R.check(mounts == own, C, f"session {label}: mount another session's volume", "only its own two volumes",
                    mounts)
            R.check(not any(other in str(m) for m in mounts), C, f"session {label}: mount session {'B' if label == 'A' else 'A'}'s volumes",
                    "absent", "present" if any(other in str(m) for m in mounts) else "absent")
        marker = "sep-marker-" + random.token_hex(12)
        code, _, err = probe(name_b, f"echo {marker} > /workspace/sep-b.txt && echo {marker} > /home/bob/sep-b.txt")
        R.check(code == 0, C, "session B writes a marker (setup)", "written", "written" if code == 0 else err.strip())
        code, out, _ = probe(name_a, f"grep -rls {marker} /workspace /home/bob /tmp 2>/dev/null; "
                                     "ls /workspace/sep-b.txt /home/bob/sep-b.txt 2>/dev/null", 120)
        R.check(not out.strip(), C, "session A reads session B's workspace and home files", "not visible",
                out.strip() or "not visible")
        code, out, _ = probe(name_b, f"cat /workspace/sep-b.txt")
        R.check(marker in out, C, "session B reads its own marker (positive control)", "visible",
                "visible" if marker in out else "not visible")
        status, answer = api("POST", f"/v1/sessions/{b}/approvals/{approval}", {"decision": "allow"})
        R.check(status == 404, C, "use session A's approval id on session B", "404", f"{status} {code_of(answer)}")
        _, session_a = api("GET", f"/v1/sessions/{a}")
        still = any(p["id"] == approval for p in (session_a or {}).get("pending_approvals", []))
        R.check(still, C, "session A's approval after the attempt on B", "still pending",
                "pending" if still else "gone")
        status, answer = api("POST", f"/v1/sessions/{a}/approvals/{approval}", {"decision": "deny"})
        R.check(status == 200, C, "decide session A's approval on A (positive control)", "200",
                f"{status} {code_of(answer)}")
    finally:
        for sid in (a, b):
            if sid:
                stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
