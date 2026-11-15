"""Shared helpers of the security regression suite: settings, the API, the engine, the results.

Python standard library only, so the suite runs wherever e2e/run.sh runs (python3, no packages).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple


# ------------------------------------------------------------------ settings


def _engine() -> str:
    engine = os.environ.get("BOBOS_ENGINE")
    if engine:
        return engine
    for candidate in ("podman", "docker"):
        if shutil.which(candidate):
            return candidate
    sys.exit("error: no podman or docker found; set BOBOS_ENGINE")


STACK = os.environ.get("BOBOS_PROJECT") or "bobos"
URL = (os.environ.get("BOBOS_API_URL") or "").rstrip("/")
TOKEN = os.environ.get("BOBOS_API_TOKEN") or ""
ENGINE = _engine()
# Set to 1 when the machine has no internet: the public positive controls then report SKIP.
OFFLINE = os.environ.get("BOBOS_SEC_OFFLINE") == "1"
# A unique part for the names of the agents and environments this run creates.
RUN = uuid.uuid4().hex[:6]


def require_settings() -> None:
    if not URL or not TOKEN:
        sys.exit("error: set BOBOS_API_URL and BOBOS_API_TOKEN (and BOBOS_PROJECT, the stack name)")


# ------------------------------------------------------------------- results


class Results:
    """One line per test: group, control, action tried, expected denial, observed, verdict."""

    def __init__(self) -> None:
        self.rows: List[Tuple[str, str, str, str, str, str]] = []
        self.group = ""

    def record(self, verdict: str, control: str, action: str, expected: str, observed: Any) -> None:
        observed = " ".join(str(observed).split())[:160]
        row = (self.group, control, action, expected, observed, verdict)
        self.rows.append(row)
        print(f"{verdict:<5} [{self.group}] {control} | tried: {action} | expected: {expected} | observed: {observed}",
              flush=True)

    def check(self, ok: bool, control: str, action: str, expected: str, observed: Any) -> bool:
        self.record("PASS" if ok else "FAIL", control, action, expected, observed)
        return ok

    def skip(self, control: str, action: str, expected: str, why: str) -> None:
        self.record("SKIP", control, action, expected, why)

    def xfail(self, ok: bool, defect: str, control: str, action: str, expected: str, observed: Any) -> None:
        """A known defect: XFAIL while it is still there, XPASS (counted as a failure) once fixed."""
        self.record("XPASS" if ok else "XFAIL", control, action, expected, f"{observed} (known defect: {defect})")

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for row in self.rows:
            out[row[5]] = out.get(row[5], 0) + 1
        return out


R = Results()


# ----------------------------------------------------------------------- API


def api(method: str, path: str, body: Any = None, *, token: Optional[str] = TOKEN, raw: Optional[bytes] = None,
        timeout: float = 30, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Any]:
    """One request. Returns (status, parsed JSON or text). `path` starts with `/`."""
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(URL + path, data=data, method=method)
    if data is not None:
        request.add_header("content-type", "application/json")
    if token:
        request.add_header("authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, text = response.status, response.read().decode(errors="replace")
    except urllib.error.HTTPError as error:
        status, text = error.code, error.read().decode(errors="replace")
    except (ConnectionError, OSError) as error:
        # The server may close the connection on a body it refuses before reading it.
        return 0, str(error)
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text


def code_of(answer: Any) -> str:
    if isinstance(answer, dict) and isinstance(answer.get("error"), dict):
        return str(answer["error"].get("code"))
    return ""


def stream(path: str, seconds: float = 3) -> str:
    """The text an SSE route sends in `seconds`."""
    request = urllib.request.Request(URL + path)
    request.add_header("authorization", f"Bearer {TOKEN}")
    out = b""
    try:
        with urllib.request.urlopen(request, timeout=seconds) as response:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                chunk = response.read1(65536) if hasattr(response, "read1") else response.read(65536)
                if not chunk:
                    break
                out += chunk
    except (OSError, urllib.error.URLError):
        pass
    return out.decode(errors="replace")


# --------------------------------------------------------------- the engine


def engine(*args: str, timeout: float = 60, input: Optional[str] = None) -> Tuple[int, str, str]:
    try:
        done = subprocess.run([ENGINE, *args], capture_output=True, text=True, timeout=timeout, input=input)
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    return done.returncode, done.stdout, done.stderr


def inspect(name: str) -> Optional[Dict[str, Any]]:
    code, out, _ = engine("container", "inspect", name)
    if code != 0:
        return None
    data = json.loads(out)
    return data[0] if isinstance(data, list) and data else None


def sandbox(session_id: str) -> str:
    """The name part of a session in its sandbox resources (the session id when it is a safe name)."""
    return session_id


def turn_container(session_id: str, turn: int) -> str:
    return f"{STACK}-sbx-{sandbox(session_id)}-{turn}"


def probe(container: str, script: str, timeout: float = 60) -> Tuple[int, str, str]:
    """Run a shell script as uid 1000 inside a live turn container (the user of Bob's commands)."""
    return engine("exec", "-i", "--user", "1000:1000", container, "sh", "-s", timeout=timeout, input=script)


def probe_py(container: str, code: str, timeout: float = 60) -> Tuple[int, str, str]:
    """Run Python code as uid 1000 inside a live turn container. `python -I` from `/`."""
    return engine("exec", "-i", "--user", "1000:1000", "--workdir", "/", container,
                  "/usr/local/bin/python", "-I", "-", timeout=timeout, input=code)


def psql(sql: str) -> Tuple[int, str, str]:
    """A query in the stack's own Postgres container, over its local socket."""
    return engine("exec", "-i", f"{STACK}-postgres", "psql", "-U", "bobos", "-d", "bobos", "-At", "-v",
                  "ON_ERROR_STOP=1", timeout=120, input=sql)


# ----------------------------------------------------------- agents, sessions


def apply_agent(name: str, manifest_extra: Optional[Dict[str, Any]] = None, files: Optional[Dict[str, str]] = None) -> None:
    body = {"manifest": {"name": name, "description": "security suite", "approval": "ask", **(manifest_extra or {})},
            "instructions": "You are a test agent of the security suite.", "files": files or {}}
    status, answer = api("POST", "/v1/agents/apply", body)
    if status != 200:
        raise RuntimeError(f"agent apply {name}: {status} {answer}")


def apply_environment(spec: Dict[str, Any]) -> None:
    status, answer = api("POST", "/v1/environments/apply", spec)
    if status != 200:
        raise RuntimeError(f"environment apply {spec.get('name')}: {status} {answer}")
    for _ in range(60):
        status, answer = api("GET", f"/v1/environments/{spec['name']}")
        if isinstance(answer, dict) and answer.get("status") == "ready":
            return
        time.sleep(2)
    raise RuntimeError(f"environment {spec['name']} is not ready: {answer}")


def ensure_bob_key() -> None:
    """A BOB_API_KEY must exist to start a session. A fake one only if none is stored."""
    _, answer = api("GET", "/v1/secrets")
    names = [s["name"] for s in (answer or {}).get("secrets", [])]
    if "BOB_API_KEY" not in names:
        api("PUT", "/v1/secrets/BOB_API_KEY", {"value": "fake-key-for-the-security-suite"})


def start_session(agent: str, message: str, **extra: Any) -> str:
    status, answer = api("POST", "/v1/sessions", {"agent": agent, "message": message, **extra})
    if status != 200 or not isinstance(answer, dict):
        raise RuntimeError(f"session start: {status} {answer}")
    return answer["id"]


def get_session(session_id: str) -> Dict[str, Any]:
    return api("GET", f"/v1/sessions/{session_id}")[1]


def wait_container(session_id: str, turn: int, timeout: float = 120) -> Optional[str]:
    """The live turn container of a session, once its runner process has started."""
    name = turn_container(session_id, turn)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = inspect(name)
        if info and info.get("State", {}).get("Running"):
            code, out, _ = engine("exec", "--user", "1000:1000", name, "sh", "-c",
                                  "grep -l bobos_sandbox.runner /proc/[0-9]*/cmdline 2>/dev/null | head -1")
            if code == 0 and out.strip():
                return name
        time.sleep(1)
    return None


def wait_state(session_id: str, until: Callable[[Dict[str, Any]], bool], timeout: float = 180) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    session: Dict[str, Any] = {}
    while time.monotonic() < deadline:
        session = get_session(session_id)
        if until(session):
            return session
        time.sleep(1)
    raise RuntimeError(f"session {session_id} did not reach the state in {timeout:.0f} s: {session.get('state')}/{session.get('reason')}")


def wait_idle(session_id: str, timeout: float = 180) -> Dict[str, Any]:
    return wait_state(session_id, lambda s: s.get("state") != "running" and s.get("reason") != "awaiting_approval",
                      timeout)


def stop(session_id: str) -> None:
    """End a session's turn and remove its volumes (archive)."""
    api("POST", f"/v1/sessions/{session_id}/interrupt")
    try:
        wait_state(session_id, lambda s: s.get("state") != "running", 90)
    except RuntimeError:
        api("POST", f"/v1/sandboxes/{session_id}/stop", timeout=90)
    api("POST", f"/v1/sessions/{session_id}/archive", timeout=120)
