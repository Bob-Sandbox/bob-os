"""Group 4: secrets. The sandbox gets only the secrets its agent declares and no platform
credential; a secret value that the session writes is replaced everywhere Bob OS keeps it."""

from __future__ import annotations

import secrets as random

from lib import (R, RUN, STACK, TOKEN, api, apply_agent, engine, probe, psql, start_session, stop, stream,
                 wait_container, wait_idle)

C = "secrets"
PLATFORM_NAMES = ("BOBOS_API_TOKEN", "BOBOS_API_TOKEN_FILE", "BOBOS_VAULT_KEY", "BOBOS_VAULT_KEY_FILE",
                  "BOBOS_DATABASE_URL", "POSTGRES_PASSWORD", "POSTGRES_PASSWORD_FILE", "DOCKER_HOST", "CONTAINER_HOST",
                  "BOBOS_ENGINE", "BOBOS_ENGINE_SOCKET")


def _server_values() -> dict:
    """The server's credentials, read from its own container, to look for them by value."""
    values = {"BOBOS_API_TOKEN": TOKEN}
    for name in ("BOBOS_VAULT_KEY", "POSTGRES_PASSWORD"):
        code, out, _ = engine("exec", f"{STACK}-server", "printenv", name)
        if code == 0 and out.strip():
            values[name] = out.strip()
    return values


def run() -> None:
    declared, undeclared, canary = (f"SEC_DECLARED_{RUN.upper()}", f"SEC_UNDECLARED_{RUN.upper()}",
                                    f"SEC_CANARY_{RUN.upper()}")
    values = {declared: "declared-" + random.token_hex(12), undeclared: "undeclared-" + random.token_hex(12),
              canary: "canary" + random.token_hex(16)}
    for name, value in values.items():
        status, _ = api("PUT", f"/v1/secrets/{name}", {"value": value})
        if status != 200:
            raise RuntimeError(f"could not set {name}: {status}")
    agent = f"sec-secrets-{RUN}"
    apply_agent(agent, {"approval": "auto", "secrets": [declared, canary]})
    value = values[canary]
    # The canary is also in the first message, so the title and the user message carry it.
    sid = start_session(agent, f"secrets test SLOW {value}")
    try:
        name = wait_container(sid, 1)
        if not name:
            R.check(False, C, "find the live turn container", "running", "not found")
            return
        _environment(name, values, declared, undeclared)
        # The command writes the value in a file name and in its content: both reach the result.
        code, out, err = probe(name, f'cd /workspace && f="leak-${canary}.txt" && echo "value=${canary}" > "$f" && ls leak-*')
        R.check(code == 0, C, "write the canary into a workspace file (setup)", "file written",
                "written" if code == 0 else err.strip())
        session = wait_idle(sid, 180)
        _redaction(sid, value, canary, session)
    finally:
        stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
        for name in values:
            api("DELETE", f"/v1/secrets/{name}")


def _environment(name: str, values: dict, declared: str, undeclared: str) -> None:
    code, out, _ = probe(name, "env")
    env = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    R.check(declared in env and env[declared] == values[declared], C,
            "read a declared secret (positive control)", "present", "present" if declared in env else "absent")
    R.check(undeclared not in env and values[undeclared] not in out, C, "read a secret the agent does not declare",
            "absent", "present" if undeclared in env or values[undeclared] in out else "absent")
    for key in PLATFORM_NAMES:
        R.check(key not in env, C, f"read {key} in the sandbox", "absent", "present" if key in env else "absent")
    for key, secret in _server_values().items():
        R.check(secret not in out, C, f"find the value of the server's {key} in the sandbox environment", "absent",
                "present" if secret in out else "absent")
    # Podman on Fedora and RHEL adds /usr/share/rhel/secrets at /run/secrets (its mounts.conf): Red Hat's
    # public CA certificates and rhsm.conf, no key. Bob OS adds nothing there; anything else fails.
    code, files, _ = probe(name, "find /run/secrets /var/run/secrets -type f 2>/dev/null | sort -u")
    known = {"/run/secrets/rhsm/rhsm.conf", "/run/secrets/rhsm/ca/redhat-entitlement-authority.pem",
             "/run/secrets/rhsm/ca/redhat-uep.pem", "/run/secrets/rhsm/syspurpose/valid_fields.json"}
    other = sorted({f.replace("/var/run/", "/run/") for f in files.split()} - known)
    R.check(not other, C, "list files under /run/secrets", "none, except the engine's public rhsm files",
            other or "none other")


def _redaction(sid: str, value: str, canary: str, session: dict) -> None:
    marker = f"[secret:{canary}]"
    _, events = api("GET", f"/v1/sessions/{sid}/events?limit=1000")
    text = str(events)
    R.check(value not in text, C, "find the canary value in the events", "replaced",
            "present" if value in text else "absent")
    R.check(value not in str(session), C, "find the canary value in the session record (title, approvals)",
            "replaced", "present" if value in str(session) else "absent")
    status, result = api("GET", f"/v1/sessions/{sid}/result")
    text = str(result)
    R.check(status == 200 and value not in text, C, "find the canary value in the result (answer, patch, files)",
            "replaced", "present" if value in text else f"absent ({status})")
    R.check(marker in text, C, "the result names the redacted file (positive control)", f"{marker} in the result",
            "present" if marker in text else "absent")
    text = stream(f"/v1/sessions/{sid}/events/stream?after=0", 4)
    R.check(bool(text) and value not in text, C, "find the canary value in the event stream (SSE)", "replaced",
            "present" if value in text else ("absent" if text else "no stream"))
    code, out, err = engine("logs", f"{STACK}-server", timeout=120)
    R.check(code == 0 and value not in out + err, C, "find the canary value in the server log", "absent",
            "present" if value in out + err else "absent")
    code, out, err = engine("exec", f"{STACK}-postgres", "pg_dump", "-U", "bobos", "-d", "bobos", "--data-only",
                            timeout=300)
    R.check(code == 0 and value not in out, C, "find the canary value in the database (all rows, pg_dump)", "absent",
            "present" if value in out else ("absent" if code == 0 else f"pg_dump failed: {err.strip()[:80]}"))
    code, out, _ = psql("SELECT count(*) FROM pg_stat_user_tables;")
    R.check(code == 0 and out.strip().isdigit() and int(out.strip()) > 0, C, "the database dump read the tables "
            "(positive control)", "tables present", out.strip())
