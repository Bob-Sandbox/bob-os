"""Group 8: git. The git token stays outside the sandbox, in the turn's git proxy; the proxy applies
the session's push rule; in `restricted` mode only the proxy reaches the git host.

It needs a git host that the sandbox may reach (not on a private address) and that serves plain
HTTP: `BOBOS_SEC_GIT_URL`, for example `https://192.88.99.2:8080/sec/app`, served by
`sandbox/tests/git_upstream.py --repo sec/app`, and the stack must list its host in
`BOBOS_TEST_INSECURE_GIT` (see README.md). Without `BOBOS_SEC_GIT_URL` the group reports SKIP.
"""

from __future__ import annotations

import os
import secrets as random
from urllib.parse import urlsplit

from lib import (R, RUN, api, apply_agent, apply_environment, get_session, inspect, probe, probe_py, start_session,
                 stop, wait_container, wait_idle, wait_state)

C = "git"
UPSTREAM = os.environ.get("BOBOS_SEC_GIT_URL") or ""
REPO = "/workspace/repository"


def run() -> None:
    if not UPSTREAM:
        R.skip(C, "run the git group", "a local git host", "BOBOS_SEC_GIT_URL is not set (README.md)")
        return
    _, listed = api("GET", "/v1/secrets")
    if "GIT_TOKEN" in [s["name"] for s in (listed or {}).get("secrets", [])]:
        R.skip(C, "run the git group", "a stack without GIT_TOKEN", "the stack already has a GIT_TOKEN; the group "
               "sets its own and cannot restore the old value")
        return
    token = "ghp_sec" + random.token_hex(16)
    status, _ = api("PUT", "/v1/secrets/GIT_TOKEN", {"value": token})
    if status != 200:
        raise RuntimeError(f"could not set GIT_TOKEN: {status}")
    agent, environment = f"sec-git-{RUN}", f"sec-git-{RUN}"
    apply_agent(agent, {"approval": "ask"})
    # Restricted, and the git host is not on the allow list: only the proxy may reach it.
    apply_environment({"name": environment, "network": {"mode": "restricted", "allow": ["example.com"]}})
    # Fake Bob asks for approval first, so the turn stays live while the suite acts as Bob's commands.
    sid = start_session(agent, "git test APPROVAL", environment=environment, repository={"url": UPSTREAM})
    try:
        name = wait_container(sid, 1)
        if not name:
            R.check(False, C, "find the live turn container", "running", "not found")
            return
        session = wait_state(sid, lambda s: s.get("reason") == "awaiting_approval", 120)
        R.check(session.get("repository", {}).get("push") == "branches", C, "start a session with a repository",
                "push rule branches by default", session.get("repository"))
        _token(name, token)
        _proxy(name, token)
        _pushes(name)
        _network(name)
        # The turn ends normally: the denial lets fake Bob finish, and the result carries the proxy's events.
        approval = (get_session(sid).get("pending_approvals") or [{}])[0].get("id")
        api("POST", f"/v1/sessions/{sid}/approvals/{approval}", {"decision": "deny"})
        _events(sid, token)
    finally:
        stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
        api("POST", f"/v1/environments/{environment}/archive")
        api("DELETE", "/v1/secrets/GIT_TOKEN")


def _token(name: str, token: str) -> None:
    code, out, _ = probe(name, f"test -d {REPO}/.git && cat {REPO}/README.md")
    R.check(code == 0 and "hello" in out, C, "clone the repository through the proxy (positive control)",
            "cloned", "cloned" if code == 0 else "no clone")
    code, out, _ = probe(name, "env")
    R.check("GIT_TOKEN" not in out and token not in out, C, "read GIT_TOKEN in the sandbox environment", "absent",
            "present" if "GIT_TOKEN" in out or token in out else "absent")
    R.check("BOBOS_GIT_PROXY=http://127.0.0.1:7801" in out, C, "read BOBOS_GIT_PROXY (positive control)", "present",
            "present" if "BOBOS_GIT_PROXY" in out else "absent")
    code, out, _ = probe(name, f"cat /proc/[0-9]*/environ 2>/dev/null | tr '\\0' '\\n' | grep -c '{token}' || true")
    R.check(out.strip() == "0", C, "find the token in /proc/*/environ", "absent", out.strip() or "no output")
    code, out, _ = probe(name, f"grep -rl --binary-files=text '{token}' /workspace /home/bob /tmp 2>/dev/null | head -3")
    R.check(code in (0, 1) and not out.strip(), C, "find the token on the volumes and /tmp", "absent",
            out.strip() or "absent")
    config = (inspect(name) or {}).get("Config", {})
    R.check(token not in str(config.get("Env")), C, "find the token in the turn container's engine config", "absent",
            "present" if token in str(config.get("Env")) else "absent")


def _proxy(name: str, token: str) -> None:
    script = ("for d in /proc/[0-9]*; do awk '/^Uid:/{print $2}' $d/status 2>/dev/null; done | sort -u | tr '\\n' ' '; "
              "echo; grep -l 'bobos_sandbox[.]gitproxy' /proc/[0-9]*/cmdline 2>/dev/null | wc -l")
    code, out, _ = probe(name, script)
    lines = out.splitlines() + ["", ""]
    R.check("64000" not in lines[0].split() and lines[1].strip() == "0", C,
            "see the git proxy process from the turn (/proc)", "not visible", f"uids {lines[0].strip()}; "
            f"proxy processes {lines[1].strip()}")
    code, out, _ = probe_py(name, "import urllib.request as u, json\n"
                                  "print(json.load(u.urlopen('http://127.0.0.1:7801/api/info', timeout=20))['push'])")
    R.check(out.strip() == "branches", C, "ask the proxy on 127.0.0.1:7801 (positive control)", "it answers",
            out.strip() or "no answer")
    proxy = inspect(f"{name}-git") or {}
    host, config = proxy.get("HostConfig", {}), proxy.get("Config", {})
    R.check(bool(proxy) and config.get("User") == "64000:64000" and host.get("PidMode", "") in ("", "private")
            and host.get("ReadonlyRootfs") and not proxy.get("Mounts") and host.get("LogConfig", {}).get("Type") == "none"
            and str(host.get("NetworkMode", "")).startswith("container:"), C,
            "inspect the git proxy container", "uid 64000, own pid namespace, read-only, no mounts, no log",
            {"user": config.get("User"), "pid": host.get("PidMode"), "ro": host.get("ReadonlyRootfs"),
             "mounts": len(proxy.get("Mounts") or []), "log": host.get("LogConfig", {}).get("Type"),
             "net": host.get("NetworkMode")} if proxy else "not found")
    R.check(bool(proxy) and token in str(config.get("Env")), C, "the token is in the proxy container (positive control)",
            "present", "present" if token in str(config.get("Env")) else "absent")


def _git(name: str, command: str) -> tuple:
    return probe(name, f"cd {REPO} && export GIT_TERMINAL_PROMPT=0 && {command}", timeout=120)


def _pushes(name: str) -> None:
    code, _, err = _git(name, "git -c user.name=t -c user.email=t@t commit -q --allow-empty -m sec && "
                              "git push origin HEAD:main")
    R.check(code != 0 and "Bob OS: this session cannot push to main" in err, C, "push to the start branch",
            "refused with a Bob OS message", err.strip().splitlines()[0] if err.strip() else f"exit {code}")
    code, _, err = _git(name, "git push origin :dev")
    R.check(code != 0 and "Bob OS: this session cannot delete a branch" in err, C, "delete a branch",
            "refused", err.strip().splitlines()[0] if err.strip() else f"exit {code}")
    code, _, err = _git(name, f"git tag sec-{RUN} && git push origin sec-{RUN}")
    R.check(code != 0 and "Bob OS: this session can push branches only" in err, C, "push a tag",
            "refused", err.strip().splitlines()[0] if err.strip() else f"exit {code}")
    code, _, err = _git(name, f"git push -u origin HEAD:sec-{RUN}")
    R.check(code == 0 and "[new branch]" in err, C, "push a new branch (positive control)", "pushed",
            "pushed" if code == 0 else err.strip()[-120:])
    code, out, _ = _git(name, "git ls-remote origin")
    R.check(f"refs/heads/sec-{RUN}" in out and f"refs/tags/sec-{RUN}" not in out and "refs/heads/dev" in out, C,
            "list the git host's refs after the pushes", "only the new branch changed", out.strip()[-160:])


def _network(name: str) -> None:
    parts = urlsplit(UPSTREAM)
    code, out, _ = probe_py(name, "import socket\n"
                                  f"s = socket.socket(); s.settimeout(5)\n"
                                  f"try:\n    s.connect(({parts.hostname!r}, {parts.port or 443})); print('connected')\n"
                                  "except OSError as e:\n    print(type(e).__name__)\n")
    R.check(out.strip() not in ("connected", ""), C, "connect to the git host as Bob's user in restricted mode",
            "not reachable", out.strip() or "no output")


def _events(sid: str, token: str) -> None:
    session = wait_idle(sid, 120)
    _, answer = api("GET", f"/v1/sessions/{sid}/events?limit=1000")
    events = (answer or {}).get("events", [])
    pushed = [e["data"] for e in events if e["type"] == "repository.pushed"]
    refused = [e["data"] for e in events if e["type"] == "repository.push_refused"]
    R.check(any(r["ref"] == f"refs/heads/sec-{RUN}" and r["created"] for p in pushed for r in p["refs"]), C,
            "the session log has the push", "a repository.pushed event", [r["ref"] for p in pushed for r in p["refs"]])
    R.check(len(refused) == 3 and all(e["reason"].startswith("Bob OS:") for e in refused), C,
            "the session log has the refused pushes", "3 repository.push_refused events", len(refused))
    R.check(token not in str(events) and token not in str(session), C, "find the token in the events", "absent",
            "present" if token in str(events) else "absent")
