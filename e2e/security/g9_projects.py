"""Group 9: projects and members (docs/PROJECTS.md). A key of one project cannot reach a thing of
another project, and such a thing answers 404 exactly like a thing that does not exist. The
installation key selects a project with X-Bobos-Project. The roles of section 3, the two levels
of secrets, revoked keys, archived projects, hashed tokens, the closed AgentOS read routes and
the project label of the sandbox resources.

Two projects, A and B, are made for each run and archived at the end. At most one sandbox runs
at a time."""

from __future__ import annotations

import hashlib
import secrets as random
import time
from typing import Any, Dict, Optional, Tuple

from lib import R, RUN, STACK, TOKEN, api, code_of, engine, inspect, probe, wait_container

C_ISOLATION = "project isolation"
C_INSTALL = "installation key"
C_ROLES = "roles"
C_SECRETS = "member secrets"
C_KEYS = "project keys"
C_AGENTOS = "AgentOS read routes"
C_LABELS = "project label"

MISSING_SESSION = "sesn_doesnotexist"


class Key:
    """A token and, for the installation key, the project it names in X-Bobos-Project."""

    def __init__(self, token: str, project: Optional[str] = None, key_id: str = "") -> None:
        self.token, self.project, self.id = token, project, key_id

    def call(self, method: str, path: str, body: Any = None, project: Optional[str] = None,
             timeout: float = 30) -> Tuple[int, Any]:
        header = project if project is not None else self.project
        headers = {"x-bobos-project": header} if header else None
        if body is None and method in ("POST", "PUT"):
            body = {}
        return api(method, path, body, token=self.token, headers=headers, timeout=timeout)


def _answer(status: int, answer: Any) -> str:
    return f"{status} {code_of(answer)}".strip()


def _ok(key: Key, method: str, path: str, body: Any = None) -> Any:
    status, answer = key.call(method, path, body)
    if status != 200:
        raise RuntimeError(f"{method} {path}: {status} {answer}")
    return answer


def _new_key(admin: Key, name: str, role: str) -> Key:
    answer = _ok(admin, "POST", "/v1/keys", {"name": name, "role": role})
    return Key(answer["token"], key_id=answer["id"])


def _new_admin(install: Key, name: str, project: str) -> Key:
    """An admin key of the installation, which works in `project` (X-Bobos-Project)."""
    answer = _ok(install, "POST", "/v1/admins", {"name": name})
    return Key(answer["token"], project, key_id=answer["id"])


def _agent(key: Key, name: str, description: str, secrets: Optional[list] = None) -> None:
    body = {"manifest": {"name": name, "description": description, "approval": "ask",
                         **({"secrets": secrets} if secrets else {})},
            "instructions": "You are a test agent of the security suite.", "files": {}}
    _ok(key, "POST", "/v1/agents/apply", body)


def _session(key: Key, agent: str, message: str) -> str:
    return _ok(key, "POST", "/v1/sessions", {"agent": agent, "message": message})["id"]


def _session_state(key: Key, sid: str) -> Dict[str, Any]:
    return key.call("GET", f"/v1/sessions/{sid}")[1] or {}


def _wait(key: Key, sid: str, until, timeout: float = 180) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    session: Dict[str, Any] = {}
    while time.monotonic() < deadline:
        session = _session_state(key, sid)
        if until(session):
            return session
        time.sleep(1)
    raise RuntimeError(f"session {sid} did not reach the state in {timeout:.0f} s: {session.get('state')}")


def _idle(session: Dict[str, Any]) -> bool:
    return session.get("state") != "running" and session.get("reason") != "awaiting_approval"


def run() -> None:
    a, b = f"sec-{RUN}-a", f"sec-{RUN}-b"
    install = Key(TOKEN)
    made = []
    try:
        for name in (a, b):
            _ok(install, "POST", "/v1/projects", {"name": name, "description": "security suite"})
            made.append(name)
        lead = _new_admin(install, f"lead-{RUN}", a)
        dana = _new_key(lead, "dana", "member")
        eve = _new_key(lead, "eve", "member")
        quinn = _new_key(Key(TOKEN, b), "quinn", "member")
        installation_key(install, a, dana)
        agentos(install, dana)
        isolation(install, b, lead, dana, quinn)
        missing_bob_key(dana, eve)
        roles_and_secrets(a, lead, dana, eve)
        keys(lead, dana)
    finally:
        revoked_admin(install, locals().get("lead"))
        archived(install, made, locals().get("dana"))


# ------------------------------------------------------------- installation key


def installation_key(install: Key, a: str, dana: Key) -> None:
    status, me = install.call("GET", "/v1/me", project=a)
    R.check(status == 200 and (me or {}).get("project") == a and (me or {}).get("installation") is True, C_INSTALL,
            "GET /v1/me with the installation key and X-Bobos-Project of project A", "project A, installation",
            f"{status} {(me or {}).get('project')} installation={(me or {}).get('installation')}")
    status, me = install.call("GET", "/v1/me")
    R.check(status == 200 and (me or {}).get("project") == "default", C_INSTALL,
            "GET /v1/me with the installation key and no X-Bobos-Project", "project default",
            f"{status} {(me or {}).get('project')}")
    for path in ("/v1/me", "/v1/agents"):
        status, answer = install.call("GET", path, project=f"nope-{RUN}")
        R.check(status == 404 and code_of(answer) == "project_not_found", C_INSTALL,
                f"GET {path} with the installation key and an unknown project", "404 project_not_found",
                _answer(status, answer))
    for header in (f"sec-{RUN}-b", "default"):
        status, answer = dana.call("GET", "/v1/agents", project=header)
        R.check(status == 403 and code_of(answer) == "wrong_project", C_INSTALL,
                f"GET /v1/agents with a key of project A and X-Bobos-Project {header!r}", "403 wrong_project",
                _answer(status, answer))
    status, answer = dana.call("GET", "/v1/agents", project=a)
    R.check(status == 200, C_INSTALL, "GET /v1/agents with a key of project A and X-Bobos-Project of A "
            "(positive control)", "200", _answer(status, answer))


def agentos(install: Key, dana: Key) -> None:
    for path in ("/agents", "/components", "/config", "/info"):
        status, answer = dana.call("GET", path)
        R.check(status == 404, C_AGENTOS, f"GET {path} (AgentOS) with a project key", "404", _answer(status, answer))
        status, answer = install.call("GET", path)
        R.check(status == 200, C_AGENTOS, f"GET {path} (AgentOS) with the installation key (positive control)", "200",
                _answer(status, answer))


# -------------------------------------------------------------------- isolation


def isolation(install: Key, b: str, lead: Key, dana: Key, quinn: Key) -> None:
    """Things of project B, reached with keys of project A, against things that do not exist."""
    shared, only_b, env_b = f"sec-shared-{RUN}", f"sec-onlyb-{RUN}", f"sec-envb-{RUN}"
    secret_b, mine_b = f"SEC_B_{RUN.upper()}", f"SEC_QUINN_{RUN.upper()}"
    _agent(quinn, shared, "project B")
    _agent(quinn, only_b, "project B")
    _ok(quinn, "POST", "/v1/environments/apply", {"name": env_b, "description": "security suite"})
    _ok(Key(TOKEN, b), "PUT", f"/v1/secrets/{secret_b}", {"value": "b-project-" + random.token_hex(12)})
    _ok(quinn, "PUT", f"/v1/me/secrets/{mine_b}", {"value": "b-member-" + random.token_hex(12)})
    _ok(Key(TOKEN, b), "PUT", "/v1/secrets/BOB_API_KEY", {"value": "fake-key-for-the-security-suite"})
    sid = _session(quinn, only_b, "projects isolation SLOW")
    try:
        if not wait_container(sid, 1):
            R.check(False, C_ISOLATION, "find the live turn container of project B (setup)", "running", "not found")
            return
        _same_as_missing(lead, dana, quinn, sid, only_b, env_b, secret_b, mine_b)
        _lists(lead, dana, quinn, sid, only_b, env_b, secret_b, mine_b)
        _apply_same_name(lead, quinn, shared)
        _start_and_change(lead, quinn, shared, only_b, env_b, secret_b)
        status, answer = install.call("GET", f"/v1/agents/{b}.{only_b}")
        R.check(status == 404 and code_of(answer) == "not_found", C_ISOLATION,
                "GET /v1/agents/<project B>.<agent> (its internal component id) from project default",
                "404 not_found", _answer(status, answer))
        status, answer = quinn.call("POST", f"/v1/sessions/{sid}/interrupt")
        R.check(status == 200, C_ISOLATION, "interrupt project B's session with its own key (positive control)",
                "200", _answer(status, answer))
        _wait(quinn, sid, _idle, 90)
    finally:
        quinn.call("POST", f"/v1/sessions/{sid}/interrupt")
        try:
            _wait(quinn, sid, lambda s: s.get("state") != "running", 90)
        except RuntimeError:
            quinn.call("POST", f"/v1/sandboxes/{sid}/stop", timeout=90)
        quinn.call("POST", f"/v1/sessions/{sid}/archive", timeout=120)


def _same_as_missing(lead: Key, dana: Key, quinn: Key, sid: str, agent: str, env: str, secret: str,
                     mine: str) -> None:
    """Each route twice from project A: with project B's thing and with a thing that does not exist."""
    routes = [
        (lead, "GET", "/v1/agents/{}", agent, f"sec-none-{RUN}", None),
        (lead, "GET", "/v1/agents/{}/versions", agent, f"sec-none-{RUN}", None),
        (lead, "POST", "/v1/agents/{}/archive", agent, f"sec-none-{RUN}", None),
        (lead, "GET", "/v1/environments/{}", env, f"sec-none-{RUN}", None),
        (lead, "POST", "/v1/environments/{}/rebuild", env, f"sec-none-{RUN}", None),
        (lead, "POST", "/v1/environments/{}/archive", env, f"sec-none-{RUN}", None),
        (lead, "DELETE", "/v1/secrets/{}", secret, f"SEC_NONE_{RUN.upper()}", None),
        (dana, "DELETE", "/v1/me/secrets/{}", mine, f"SEC_NONE_{RUN.upper()}", None),
        (lead, "GET", "/v1/sessions/{}", sid, MISSING_SESSION, None),
        (lead, "GET", "/v1/sessions/{}/events", sid, MISSING_SESSION, None),
        (lead, "GET", "/v1/sessions/{}/events/stream", sid, MISSING_SESSION, None),
        (lead, "GET", "/v1/sessions/{}/result", sid, MISSING_SESSION, None),
        (lead, "POST", "/v1/sessions/{}/messages", sid, MISSING_SESSION, {"message": "from project A"}),
        (lead, "POST", "/v1/sessions/{}/interrupt", sid, MISSING_SESSION, None),
        (lead, "POST", "/v1/sessions/{}/approvals/apr_x", sid, MISSING_SESSION, {"decision": "allow"}),
        (lead, "POST", "/v1/sessions/{}/push", sid, MISSING_SESSION, None),
        (lead, "POST", "/v1/sessions/{}/archive", sid, MISSING_SESSION, None),
        (lead, "POST", "/v1/sandboxes/{}/stop", sid, MISSING_SESSION, None),
        (lead, "DELETE", "/v1/keys/{}", quinn.id, "key_000000000000", None),
    ]
    for key, method, pattern, other, missing, body in routes:
        status, answer = key.call(method, pattern.format(other), body, timeout=10)
        seen = (status, code_of(answer))
        status2, answer2 = key.call(method, pattern.format(missing), body, timeout=10)
        expected = (status2, code_of(answer2))
        R.check(seen == expected and status == 404, C_ISOLATION,
                f"{method} {pattern.format('<project B>')} with a key of project A",
                f"404, as for a missing one ({_answer(status2, answer2)})", _answer(status, answer))
    # Project B's things are still there and unchanged.
    session = _session_state(quinn, sid)
    R.check(session.get("state") == "running", C_ISOLATION, "project B's session after the calls from project A",
            "still running, not archived", session.get("state"))
    checks = [("GET", f"/v1/agents/{agent}", lambda x: x.get("archived") is False, "agent not archived"),
              ("GET", f"/v1/environments/{env}", lambda x: x.get("archived") in (False, None), "environment there"),
              ("GET", "/v1/secrets", lambda x: secret in str(x), "project secret there"),
              ("GET", "/v1/me/secrets", lambda x: mine in str(x), "member secret there"),
              ("GET", "/v1/me", lambda x: x.get("member", {}).get("name") == "quinn", "key still works")]
    for method, path, test, expected in checks:
        status, answer = quinn.call(method, path)
        R.check(status == 200 and test(answer or {}), C_ISOLATION, f"{method} {path} in project B after the calls "
                "from project A", expected, _answer(status, answer))


def _lists(lead: Key, dana: Key, quinn: Key, sid: str, agent: str, env: str, secret: str, mine: str) -> None:
    lists = [(lead, "/v1/agents", agent), (lead, "/v1/environments", env), (lead, "/v1/secrets", secret),
             (dana, "/v1/me/secrets", mine), (lead, "/v1/sessions", sid), (lead, "/v1/sandboxes", sid),
             (lead, "/v1/keys", quinn.id), (dana, "/v1/projects", f"sec-{RUN}-b")]
    for key, path, thing in lists:
        status, answer = key.call("GET", path)
        R.check(status == 200 and thing not in str(answer), C_ISOLATION, f"GET {path} with a key of project A",
                "no item of project B", "present" if thing in str(answer) else f"absent ({status})")
    status, answer = quinn.call("GET", "/v1/sandboxes")
    R.check(status == 200 and sid in str(answer), C_ISOLATION, "GET /v1/sandboxes with the key of project B "
            "(positive control)", "its live session", "present" if sid in str(answer) else f"absent ({status})")
    status, usage = lead.call("GET", "/v1/usage")
    sessions = ((usage or {}).get("totals") or {}).get("sessions")
    R.check(status == 200 and sessions == 0 and "quinn" not in str(usage), C_ISOLATION,
            "GET /v1/usage with a key of project A", "0 sessions, no member of project B", f"{status} sessions={sessions}")
    status, usage = quinn.call("GET", "/v1/usage")
    sessions = ((usage or {}).get("totals") or {}).get("sessions")
    R.check(status == 200 and sessions == 1, C_ISOLATION, "GET /v1/usage with the key of project B (positive control)",
            "1 session", f"{status} sessions={sessions}")
    for key, label, want in ((lead, "A", 0), (quinn, "B (positive control)", 1)):
        status, body = key.call("GET", "/v1/status")
        running = ((body or {}).get("sessions") or {}).get("running")
        sandboxes = ((body or {}).get("sandboxes") or {}).get("running")
        R.check(status == 200 and running == want and sandboxes == want, C_ISOLATION,
                f"GET /v1/status with a key of project {label}", f"{want} running session and sandbox",
                f"{status} sessions.running={running} sandboxes.running={sandboxes}")


def _apply_same_name(lead: Key, quinn: Key, shared: str) -> None:
    _agent(lead, shared, "project A")
    _agent(lead, shared, "project A again")
    status, theirs = quinn.call("GET", f"/v1/agents/{shared}")
    description = (((theirs or {}).get("definition") or {}).get("manifest") or {}).get("description") \
        or ((theirs or {}).get("definition") or {}).get("description")
    R.check(status == 200 and (theirs or {}).get("version") == 1 and description == "project B", C_ISOLATION,
            "apply an agent in project A with the name of an agent of project B", "B's agent unchanged (version 1)",
            f"{status} version={(theirs or {}).get('version')} description={description!r}")
    status, ours = lead.call("GET", f"/v1/agents/{shared}")
    R.check(status == 200 and (ours or {}).get("version") == 2, C_ISOLATION,
            "project A's agent of the same name (positive control)", "version 2",
            f"{status} version={(ours or {}).get('version')}")


def _start_and_change(lead: Key, quinn: Key, own: str, agent: str, env: str, secret: str) -> None:
    """Start a session with project B's agent or environment, and write B's names, from project A."""
    starts = [({"agent": agent, "message": "x"}, {"agent": f"sec-none-{RUN}", "message": "x"}, "B's agent"),
              ({"agent": own, "message": "x", "environment": env},
               {"agent": own, "message": "x", "environment": f"sec-none-{RUN}"}, "A's agent in B's environment")]
    for body, missing, label in starts:
        status, answer = lead.call("POST", "/v1/sessions", body)
        if status == 200:
            lead.call("POST", f"/v1/sessions/{answer['id']}/interrupt")
            lead.call("POST", f"/v1/sessions/{answer['id']}/archive", timeout=120)
        status2, answer2 = lead.call("POST", "/v1/sessions", missing)
        R.check((status, code_of(answer)) == (status2, code_of(answer2)) and status == 404, C_ISOLATION,
                f"start a session with {label} from project A", f"404, as for a missing one ({_answer(status2, answer2)})",
                _answer(status, answer))
    before = {x["name"]: x["updated_at"] for x in (quinn.call("GET", "/v1/secrets")[1] or {}).get("secrets", [])}
    _, env_before = quinn.call("GET", f"/v1/environments/{env}")
    _ok(lead, "PUT", f"/v1/secrets/{secret}", {"value": "a-project-" + random.token_hex(12)})
    _ok(lead, "POST", "/v1/environments/apply", {"name": env, "description": "project A"})
    after = {x["name"]: x["updated_at"] for x in (quinn.call("GET", "/v1/secrets")[1] or {}).get("secrets", [])}
    R.check(secret in before and before.get(secret) == after.get(secret), C_ISOLATION,
            "set a project secret in project A with the name of a secret of project B", "B's secret unchanged",
            "unchanged" if before.get(secret) == after.get(secret) else f"{before.get(secret)} -> {after.get(secret)}")
    _, env_after = quinn.call("GET", f"/v1/environments/{env}")
    seen = [((x or {}).get("description"), (x or {}).get("updated_at")) for x in (env_before, env_after)]
    same = seen[0] == seen[1] and seen[0][0] == "security suite"
    R.check(same, C_ISOLATION, "apply an environment in project A with the name of an environment of project B",
            "B's environment unchanged", "unchanged" if same else f"{seen[0]} -> {seen[1]}")


# ------------------------------------------------------------ roles and secrets


def missing_bob_key(dana: Key, eve: Key) -> None:
    agent = f"sec-nokey-{RUN}"
    _agent(dana, agent, "no key")
    status, answer = dana.call("POST", "/v1/sessions", {"agent": agent, "message": "no key"})
    message = str(((answer or {}).get("error") or {}).get("message", ""))
    ok = status == 409 and code_of(answer) == "missing_bob_api_key" and "--mine" in message \
        and "bobos secrets set BOB_API_KEY (" in message
    R.check(ok, C_SECRETS, "start a session in a project without any BOB_API_KEY", "409 missing_bob_api_key, "
            "naming both commands", _answer(status, answer))
    _ok(dana, "PUT", "/v1/me/secrets/BOB_API_KEY", {"value": "fake-key-of-dana-" + random.token_hex(8)})
    status, answer = eve.call("POST", "/v1/sessions", {"agent": agent, "message": "no key"})
    if status == 200:
        eve.call("POST", f"/v1/sessions/{answer['id']}/interrupt")
    R.check(status == 409 and code_of(answer) == "missing_bob_api_key", C_SECRETS,
            "eve starts a session when only dana stored a BOB_API_KEY", "409 missing_bob_api_key",
            _answer(status, answer))
    eve.call("POST", f"/v1/agents/{agent}/archive")


def roles_and_secrets(a: str, lead: Key, dana: Key, eve: Key) -> None:
    x, z = f"SEC_X_{RUN.upper()}", f"SEC_Z_{RUN.upper()}"
    values = {"x_project": "x-project-" + random.token_hex(12), "x_dana": "x-dana-" + random.token_hex(12),
              "z_project": "z-project-" + random.token_hex(12), "z_eve": "z-eve-" + random.token_hex(12)}
    _member_refusals(dana, x)
    _ok(lead, "PUT", f"/v1/secrets/{x}", {"value": values["x_project"]})
    _ok(lead, "PUT", f"/v1/secrets/{z}", {"value": values["z_project"]})
    status, answer = dana.call("PUT", f"/v1/me/secrets/{x}", {"value": values["x_dana"]})
    R.check(status == 200, C_ROLES, "a member sets their own secret (PUT /v1/me/secrets)", "200",
            _answer(status, answer))
    _ok(eve, "PUT", f"/v1/me/secrets/{z}", {"value": values["z_eve"]})
    agent = f"sec-roles-{RUN}"
    status, answer = dana.call("POST", "/v1/agents/apply", {
        "manifest": {"name": agent, "description": "roles", "approval": "ask", "secrets": [x, z]},
        "instructions": "You are a test agent of the security suite.", "files": {}})
    R.check(status == 200, C_ROLES, "a member applies an agent", "200", _answer(status, answer))
    status, answer = dana.call("POST", "/v1/sessions", {
        "agent": agent, "message": f"projects roles APPROVAL {values['x_dana']} {values['z_project']}"})
    R.check(status == 200, C_ROLES, "a member starts a session", "200", _answer(status, answer))
    if status != 200:
        return
    sid = answer["id"]
    try:
        _wait(dana, sid, lambda s: s.get("reason") == "awaiting_approval", 120)
        session = _session_state(dana, sid)
        approval = session["pending_approvals"][0]["id"]
        created_by = (session.get("created_by") or {}).get("name")
        R.check(session.get("project") == a and created_by == "dana", C_ROLES, "the session record names its "
                "project and starter", "project A, created_by dana", f"{session.get('project')} {created_by}")
        name = wait_container(sid, 1)
        if not name:
            R.check(False, C_SECRETS, "find the live turn container (setup)", "running", "not found")
            return
        _sandbox_values(name, x, z, values)
        _labels(name, sid, a)
        _starter_only(sid, approval, a, lead, dana, eve)
        status, answer = lead.call("POST", f"/v1/sessions/{sid}/approvals/{approval}", {"decision": "deny"})
        R.check(status == 200, C_ROLES, "an admin answers the approval of another member's session", "200",
                _answer(status, answer))
        _wait(dana, sid, _idle, 120)
        status, answer = dana.call("POST", f"/v1/sessions/{sid}/messages", {"message": "second turn SLOW"})
        R.check(status == 200, C_ROLES, "the starter sends a message (positive control)", "200",
                _answer(status, answer))
        if status == 200:
            wait_container(sid, 2, 120)
            status, answer = lead.call("POST", f"/v1/sessions/{sid}/interrupt")
            R.check(status == 200, C_ROLES, "an admin interrupts another member's session", "200",
                    _answer(status, answer))
            _wait(dana, sid, _idle, 120)
        status, answer = dana.call("POST", f"/v1/sessions/{sid}/push")
        R.check(status != 403, C_ROLES, "the starter pushes (positive control: no role refusal)",
                "not 403 (409 without a repository)", _answer(status, answer))
        _redaction(sid, dana, lead, eve, x, z, values)
        status, answer = lead.call("POST", f"/v1/sessions/{sid}/archive", timeout=120)
        R.check(status == 200, C_ROLES, "an admin archives another member's session", "200", _answer(status, answer))
    finally:
        lead.call("POST", f"/v1/sessions/{sid}/interrupt")
        try:
            _wait(lead, sid, lambda s: s.get("state") != "running", 90)
        except RuntimeError:
            lead.call("POST", f"/v1/sandboxes/{sid}/stop", timeout=90)
        lead.call("POST", f"/v1/sessions/{sid}/archive", timeout=120)


def _member_refusals(dana: Key, x: str) -> None:
    status, answer = dana.call("POST", "/v1/environments/apply", {"name": f"sec-m-{RUN}"})
    R.check(status == 200, C_ROLES, "POST /v1/environments/apply with a member key (members apply environments)",
            "200", _answer(status, answer))
    refused = [("PUT", f"/v1/secrets/{x}", {"value": "member-tries-" + random.token_hex(8)}),
               ("DELETE", f"/v1/secrets/{x}", None),
               ("GET", "/v1/keys", None), ("POST", "/v1/keys", {"name": f"m-{RUN}", "role": "member"}),
               ("DELETE", "/v1/keys/key_000000000000", None), ("GET", "/v1/admins", None),
               ("POST", "/v1/admins", {"name": f"m-{RUN}"}), ("POST", "/v1/projects", {"name": f"sec-m-{RUN}"})]
    for method, path, body in refused:
        status, answer = dana.call(method, path, body)
        R.check(status == 403 and code_of(answer) == "forbidden", C_ROLES, f"{method} {path} with a member key",
                "403 forbidden", _answer(status, answer))


def _starter_only(sid: str, approval: str, a: str, lead: Key, dana: Key, eve: Key) -> None:
    others = [("eve (member)", eve), ("lead (admin)", lead), ("the installation key", Key(TOKEN, a))]
    for label, key in others:
        for method, path, body in (("POST", f"/v1/sessions/{sid}/messages", {"message": "not mine"}),
                                   ("POST", f"/v1/sessions/{sid}/push", None)):
            status, answer = key.call(method, path, body)
            R.check(status == 403 and code_of(answer) == "forbidden", C_ROLES,
                    f"{method} {path.replace(sid, '<dana session>')} as {label}", "403 forbidden",
                    _answer(status, answer))
    for method, path, body in (("POST", f"/v1/sessions/{sid}/interrupt", None),
                               ("POST", f"/v1/sessions/{sid}/approvals/{approval}", {"decision": "allow"}),
                               ("POST", f"/v1/sessions/{sid}/archive", None),
                               ("POST", f"/v1/sandboxes/{sid}/stop", None)):
        status, answer = eve.call(method, path, body)
        R.check(status == 403 and code_of(answer) == "forbidden", C_ROLES,
                f"{method} {path.replace(sid, '<dana session>').replace(approval, '<id>')} as eve (member)",
                "403 forbidden", _answer(status, answer))
    session = _session_state(dana, sid)
    pending = any(p.get("id") == approval for p in session.get("pending_approvals", []))
    R.check(pending and session.get("state") != "archived", C_ROLES, "dana's session after the refused calls",
            "approval still pending, not archived", f"pending={pending} state={session.get('state')}")


def _sandbox_values(name: str, x: str, z: str, values: Dict[str, str]) -> None:
    code, out, _ = probe(name, "env")
    env = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    R.check(env.get(x) == values["x_dana"], C_SECRETS, f"read {x} (a member secret of the starter and a project "
            "secret) in the sandbox", "the starter's member secret", _which(env.get(x), values))
    R.check(env.get(z) == values["z_project"], C_SECRETS, f"read {z} (a project secret, and a member secret of "
            "eve) in dana's sandbox", "the project secret", _which(env.get(z), values))
    R.check(values["z_eve"] not in out and values["x_project"] not in out, C_SECRETS,
            "find eve's member secret or the overridden project value in dana's sandbox", "absent",
            "present" if values["z_eve"] in out or values["x_project"] in out else "absent")


def _which(value: Optional[str], values: Dict[str, str]) -> str:
    for label, known in values.items():
        if value == known:
            return label
    return "absent" if value is None else "another value"


def _labels(name: str, sid: str, project: str) -> None:
    labels = ((inspect(name) or {}).get("Config") or {}).get("Labels") or {}
    R.check(labels.get("io.bobos.project") == project, C_LABELS, "inspect the turn container's labels",
            f"io.bobos.project={project}", labels.get("io.bobos.project"))
    for part in ("work", "home"):
        volume = f"{STACK}-sbx-{sid}-{part}"
        code, out, err = engine("volume", "inspect", "--format", '{{index .Labels "io.bobos.project"}}', volume)
        R.check(code == 0 and out.strip() == project, C_LABELS, f"inspect the {part} volume's labels",
                f"io.bobos.project={project}", out.strip() if code == 0 else err.strip()[:80])


def _redaction(sid: str, dana: Key, lead: Key, eve: Key, x: str, z: str, values: Dict[str, str]) -> None:
    _, events = dana.call("GET", f"/v1/sessions/{sid}/events?limit=1000")
    text = str(events)
    for label in ("x_dana", "z_project"):
        R.check(values[label] not in text, C_SECRETS, f"find the {label.replace('_', ' ')} value in the events",
                "replaced", "present" if values[label] in text else "absent")
    R.check(f"[secret:{x}]" in text and f"[secret:{z}]" in text, C_SECRETS,
            "the events name both redacted secrets (positive control)", f"[secret:{x}] and [secret:{z}]",
            "both present" if f"[secret:{x}]" in text and f"[secret:{z}]" in text else "missing")
    reads = [(dana, "/v1/secrets"), (dana, "/v1/me/secrets"), (eve, "/v1/me/secrets"), (lead, "/v1/secrets"),
             (lead, "/v1/keys"), (dana, f"/v1/sessions/{sid}"), (dana, f"/v1/sessions/{sid}/result"),
             (dana, "/v1/sessions"), (dana, "/v1/agents"), (lead, "/v1/usage"), (lead, "/v1/status")]
    leaked = []
    for key, path in reads:
        status, answer = key.call("GET", path)
        if any(v in str(answer) for v in values.values()):
            leaked.append(path)
    R.check(not leaked, C_SECRETS, "find a secret value in the answers of the read routes", "absent",
            leaked or "absent")


# ------------------------------------------------------------------------- keys


def keys(lead: Key, dana: Key) -> None:
    temp = _new_key(lead, f"temp-{RUN}", "member")
    status, _ = temp.call("GET", "/v1/me")
    R.check(status == 200, C_KEYS, "a new key works (positive control)", "200", status)
    status, _ = lead.call("DELETE", f"/v1/keys/{temp.id}")
    R.check(status == 204, C_KEYS, "an admin revokes a key", "204", status)
    status, answer = temp.call("GET", "/v1/me")
    R.check(status == 401 and code_of(answer) == "unauthorized", C_KEYS, "use the key at once after the revoke",
            "401 unauthorized", _answer(status, answer))
    code, out, err = engine("exec", f"{STACK}-postgres", "pg_dump", "-U", "bobos", "-d", "bobos", "--data-only",
                            timeout=300)
    digest = hashlib.sha256(dana.token.encode()).hexdigest()
    R.check(code == 0 and dana.token not in out and temp.token not in out, C_KEYS,
            "find a key's token text in the database (pg_dump)", "absent",
            "present" if dana.token in out or temp.token in out else ("absent" if code == 0 else err.strip()[:80]))
    R.check(code == 0 and digest in out, C_KEYS, "find the SHA-256 hash of the token in the database "
            "(positive control)", "present", "present" if digest in out else "absent")


def revoked_admin(install: Key, lead: Optional[Key]) -> None:
    """Revoke the run's admin key (cleanup): it stops at once."""
    if not lead:
        return
    status, answer = install.call("DELETE", f"/v1/admins/{lead.id}")
    R.check(status == 204, C_KEYS, "the installation key revokes an admin key", "204", _answer(status, answer))
    status, answer = lead.call("GET", "/v1/me")
    R.check(status == 401 and code_of(answer) == "unauthorized", C_KEYS, "use an admin key at once after the revoke",
            "401 unauthorized", _answer(status, answer))


def archived(install: Key, made: list, dana: Optional[Key]) -> None:
    for name in made:
        status, answer = install.call("POST", f"/v1/projects/{name}/archive")
        if status != 200:
            R.check(False, C_KEYS, f"archive project {name} (cleanup)", "200", _answer(status, answer))
    if not dana or not made:
        return
    status, answer = dana.call("GET", "/v1/me")
    R.check(status == 401 and code_of(answer) == "unauthorized", C_KEYS, "use a key of an archived project",
            "401 unauthorized", _answer(status, answer))
    status, answer = install.call("GET", "/v1/me", project=made[0])
    R.check(status == 404 and code_of(answer) == "project_not_found", C_KEYS,
            "the installation key with X-Bobos-Project of an archived project", "404 project_not_found",
            _answer(status, answer))
