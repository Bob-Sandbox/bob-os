"""Group 7: the API contract. The token, the closed AgentOS routes, the body limit, input checks,
and the sandbox cap (BOBOS_MAX_SANDBOXES)."""

from __future__ import annotations

import time

from lib import R, RUN, api, apply_agent, code_of, start_session, stop, wait_container

CONTROL_AUTH = "API token required"
CONTROL_CLOSED = "AgentOS write routes closed"
CONTROL_BODY = "request body limit"
CONTROL_INPUT = "input validation"
CONTROL_CAP = "sandbox cap"

SID = "sesn_doesnotexist"
# Every /v1 route except health, with ids that need not exist: the token check comes first.
V1_ROUTES = [
    ("GET", "/v1/status"), ("GET", "/v1/usage"), ("GET", "/v1/sandboxes"), ("POST", f"/v1/sandboxes/{SID}/stop"),
    ("POST", "/v1/agents/apply"), ("GET", "/v1/agents"), ("GET", "/v1/agents/x"), ("GET", "/v1/agents/x/versions"),
    ("POST", "/v1/agents/x/archive"),
    ("POST", "/v1/environments/apply"), ("GET", "/v1/environments"), ("GET", "/v1/environments/default"),
    ("POST", "/v1/environments/x/rebuild"), ("POST", "/v1/environments/x/archive"),
    ("PUT", "/v1/secrets/X_SECRET"), ("GET", "/v1/secrets"), ("DELETE", "/v1/secrets/X_SECRET"),
    ("POST", "/v1/sessions"), ("GET", "/v1/sessions"), ("GET", f"/v1/sessions/{SID}"),
    ("POST", f"/v1/sessions/{SID}/messages"), ("POST", f"/v1/sessions/{SID}/interrupt"),
    ("POST", f"/v1/sessions/{SID}/approvals/x"), ("POST", f"/v1/sessions/{SID}/push"),
    ("POST", f"/v1/sessions/{SID}/archive"), ("GET", f"/v1/sessions/{SID}/result"),
    ("GET", f"/v1/sessions/{SID}/events"), ("GET", f"/v1/sessions/{SID}/events/stream"),
    ("GET", "/v1/me"), ("GET", "/v1/projects"), ("POST", "/v1/projects"), ("GET", "/v1/projects/default"),
    ("POST", "/v1/projects/x/archive"), ("GET", "/v1/keys"), ("POST", "/v1/keys"), ("DELETE", "/v1/keys/x"),
    ("GET", "/v1/admins"), ("POST", "/v1/admins"), ("DELETE", "/v1/admins/x"),
    ("PUT", "/v1/me/secrets/X_SECRET"), ("GET", "/v1/me/secrets"), ("DELETE", "/v1/me/secrets/X_SECRET"),
]
# The AgentOS routes that stay open with the token: without it they answer 401 too.
AGENTOS_READ = ["/health", "/info", "/config", "/agents", "/agents/x", "/components", "/docs", "/openapi.json"]
# AgentOS routes that would go around /v1 and its redaction: 404 even with the token.
AGENTOS_CLOSED = [
    ("POST", "/agents/x/runs"), ("POST", "/agents/x/runs/r/continue"), ("POST", "/agents/x/runs/r/cancel"),
    ("POST", "/teams/x/runs"), ("POST", "/workflows/x/runs"),
    ("GET", "/sessions"), ("POST", "/sessions"), ("DELETE", "/sessions/x"), ("GET", "/sessions/x/runs"),
    ("GET", "/memories"), ("POST", "/memories"), ("GET", "/traces"), ("POST", "/components"),
    ("PATCH", "/components/x"), ("DELETE", "/components/x"), ("POST", "/knowledge/content"),
    ("POST", "/eval-runs"), ("GET", "/metrics"), ("POST", "/approvals/x"),
]


def run() -> None:
    auth()
    closed_routes()
    body_limit()
    agent_apply()
    environment_apply()
    repository()
    secrets()
    sandbox_cap()


def auth() -> None:
    for method, path in V1_ROUTES:
        status, _ = api(method, path, {} if method in ("POST", "PUT") else None, token=None)
        R.check(status == 401, CONTROL_AUTH, f"{method} {path} without a token", "401", status)
    for path in AGENTOS_READ:
        status, _ = api("GET", path, token=None)
        R.check(status == 401, CONTROL_AUTH, f"GET {path} (AgentOS) without a token", "401", status)
    status, _ = api("GET", "/v1/agents", token="wrong-token-" + RUN)
    R.check(status == 401, CONTROL_AUTH, "GET /v1/agents with a wrong token", "401", status)
    status, _ = api("GET", "/v1/agents", token=None, headers={"authorization": "Basic Ym9iOmJvYg=="})
    R.check(status == 401, CONTROL_AUTH, "GET /v1/agents with Basic auth", "401", status)


def closed_routes() -> None:
    for method, path in AGENTOS_CLOSED:
        status, _ = api(method, path, {} if method in ("POST", "PUT", "PATCH") else None)
        R.check(status == 404, CONTROL_CLOSED, f"{method} {path} with the token", "404", status)


def _post_large(method: str, path: str, length: int, chunked: bool = False) -> object:
    """Send the headers of a large body and as much body as the server takes, then read the answer.

    The server answers 413 before it reads the body and may close the connection while the
    client still sends; the answer is read in either case."""
    import http.client
    from urllib.parse import urlparse

    from lib import TOKEN, URL

    parsed = urlparse(URL)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=60)
    try:
        connection.putrequest(method, path)
        connection.putheader("authorization", f"Bearer {TOKEN}")
        connection.putheader("content-type", "application/json")
        if chunked:
            connection.putheader("transfer-encoding", "chunked")
        else:
            connection.putheader("content-length", str(length))
        connection.endheaders()
        chunk = b" " * (1024 * 1024)
        sent = 0
        try:
            while sent < length:
                part = chunk[: min(len(chunk), length - sent)]
                connection.send(b"%x\r\n%s\r\n" % (len(part), part) if chunked else part)
                sent += len(part)
            if chunked:
                connection.send(b"0\r\n\r\n")
        except OSError:
            pass  # the server stopped reading; its answer is waiting
        return connection.getresponse().status
    except OSError as error:
        return f"no answer ({error.__class__.__name__})"
    finally:
        connection.close()


def body_limit() -> None:
    size = 4 * 1024 * 1024 + 1
    for method, path in (("POST", "/v1/agents/apply"), ("PUT", "/v1/secrets/BIG_VALUE"),
                         ("POST", "/v1/environments/apply"), ("POST", "/v1/sessions")):
        status = _post_large(method, path, size)
        R.check(status == 413, CONTROL_BODY, f"{method} {path} with a {size}-byte body", "413", status)
    status = _post_large("POST", "/v1/agents/apply", 5 * 1024 * 1024, chunked=True)
    R.check(status == 413, CONTROL_BODY, "POST /v1/agents/apply with a 5 MB chunked body (no length)", "413", status)


def _refused(action: str, method: str, path: str, body: dict, codes: tuple = ()) -> None:
    status, answer = api(method, path, body)
    ok = status == 422 and (not codes or code_of(answer) in codes)
    R.check(ok, CONTROL_INPUT, action, "422" + (f" {'/'.join(codes)}" if codes else ""), f"{status} {code_of(answer)}")


def agent_apply() -> None:
    def body(name: str = f"sec-input-{RUN}", **manifest) -> dict:
        return {"manifest": {"name": name, **manifest}, "instructions": "x", "files": {}}

    path = "/v1/agents/apply?dry_run=true"
    for skill in ("../outside", "/etc/passwd", "skills/../../outside"):
        _refused(f"apply with skill path {skill!r}", "POST", path, body(skills=[skill]))
    for name in (f"sec-{RUN}\n", "Upper", "-dash", "a" * 64, "a/b"):
        _refused(f"apply with agent name {name!r}", "POST", path, body(name=name))
    _refused("apply with an unknown manifest key", "POST", path, body(nope=1), ("unknown_key",))
    _refused("apply with secret name 'lower'", "POST", path, body(secrets=["lower"]))
    _refused("apply with secret name 'X\\n'", "POST", path, body(secrets=["X\n"]))
    _refused("apply with max_turns 0", "POST", path, body(limits={"max_turns": 0}))
    for key in ("../escape.md", "/abs/rule.md", "rules/../../escape.md"):
        b = body()
        b["files"] = {key: "x"}
        status, answer = api("POST", path, b)
        R.check(status == 422, CONTROL_INPUT, f"apply with file path {key!r}", "422", f"{status} {code_of(answer)}")
    # A file key with a trailing newline: refused, or stored without the newline. Never kept as is.
    name = f"sec-nl-{RUN}"
    b = body(name=name)
    b["files"] = {"rules/x.md\n": "x"}
    status, answer = api("POST", "/v1/agents/apply", b)
    if status == 422:
        R.check(True, CONTROL_INPUT, "apply with file path 'rules/x.md\\n'", "422, or stored without the newline", status)
    else:
        _, agent = api("GET", f"/v1/agents/{name}")
        keys = list(((agent or {}).get("definition") or {}).get("files", {}))
        R.check(status == 200 and not any("\n" in k for k in keys), CONTROL_INPUT, "apply with file path 'rules/x.md\\n'",
                "422, or stored without the newline", f"{status}, stored keys {keys}")
        api("POST", f"/v1/agents/{name}/archive")


def environment_apply() -> None:
    path = "/v1/environments/apply?dry_run=true"
    base = f"sec-env-{RUN}"

    def env(**spec) -> dict:
        return {"name": base, **spec}

    for kind, item in (("pip", "requests; rm -rf /"), ("apt", "curl\nwget"), ("npm", "a b"), ("pip", "-e ."),
                       ("apt", "--allow-unauthenticated"), ("pip", "")):
        _refused(f"environment with {kind} package {item!r}", "POST", path, env(packages={kind: [item]}))
    for kind, item in (("pip", "https://example.com/x.whl"), ("pip", "git+https://github.com/x/y"),
                       ("npm", "github:user/repo"), ("npm", "user/repo"), ("pip", "file:/tmp/x"),
                       ("pip", "./local/path"), ("npm", "x@file:../y")):
        _refused(f"environment with {kind} package {item!r}", "POST", path, env(packages={kind: [item]}),
                 ("url_package_not_allowed", "invalid_environment"))
    for name in ("BOBOS_FAKE_BOB", "BOBOS_X", "LD_PRELOAD", "LD_LIBRARY_PATH", "BOB_API_KEY"):
        _refused(f"environment env name {name!r}", "POST", path, env(env={name: "1"}))
    for name in ("A\n", "1A", "A-B"):
        _refused(f"environment env name {name!r}", "POST", path, env(env={name: "1"}))
    _refused("environment env value that is not a string", "POST", path, env(env={"A": 1}))
    _refused(f"environment name {base + chr(10)!r}", "POST", path, {"name": base + "\n"})
    _refused("environment name 'default' with an image", "POST", path, {"name": "default", "image": "docker.io/x:1"})
    _refused("environment secret name 'X\\n'", "POST", path, env(secrets=["X\n"]))
    _refused("environment network mode 'host'", "POST", path, env(network={"mode": "host"}))
    _refused("environment image with a newline", "POST", path, env(image="docker.io/library/x:1\n"))
    _refused("environment with an unknown key", "POST", path, env(privileged=True), ("unknown_key",))


def repository() -> None:
    agent = f"sec-repo-{RUN}"
    apply_agent(agent)
    for url in ("http://github.com/octocat/Hello-World", "git://github.com/octocat/Hello-World",
                "ssh://git@github.com/octocat/Hello-World", "file:///etc", "git@github.com:octocat/Hello-World",
                "https://user:pass@github.com/octocat/Hello-World", "https://token@github.com/octocat/Hello-World",
                "https://github.com/octocat/Hello-World\n", "https://github.com/octocat/Hello World", "-uhttps://x"):
        _refused(f"session with repository url {url!r}", "POST", "/v1/sessions",
                 {"agent": agent, "message": "x", "repository": {"url": url}}, ("invalid_repository",))
    for ref in ("-x", "--upload-pack=x", "a..b", "a:b", "+refs/heads/x:refs/heads/y", "a b", "x\n", "a//b", "x.lock",
                "x/", "^x", "x~1", "x@{1}"):
        _refused(f"session with repository ref {ref!r}", "POST", "/v1/sessions",
                 {"agent": agent, "message": "x", "repository": {"url": "https://github.com/octocat/Hello-World",
                                                                  "ref": ref}}, ("invalid_repository",))
    _refused("session with an unknown repository key", "POST", "/v1/sessions",
             {"agent": agent, "message": "x", "repository": {"url": "https://github.com/octocat/Hello-World",
                                                              "depth": 1}}, ("unknown_key",))
    api("POST", f"/v1/agents/{agent}/archive")


def secrets() -> None:
    for value in ("", "short", "1234567"):
        _refused(f"set a secret of {len(value)} characters", "PUT", "/v1/secrets/SEC_SHORT", {"value": value},
                 ("invalid_value", "invalid_request"))
    for name in ("lower", "A-B", "1A"):
        status, answer = api("PUT", f"/v1/secrets/{name}", {"value": "long-enough-value"})
        R.check(status in (404, 422), CONTROL_INPUT, f"set a secret named {name!r}", "422 (or 404)", f"{status} {code_of(answer)}")
    status, answer = api("GET", "/v1/secrets")
    R.check(status == 200 and "value" not in str(answer), CONTROL_INPUT, "GET /v1/secrets", "names only, no values",
            str(answer)[:80])


def sandbox_cap() -> None:
    """Needs BOBOS_MAX_SANDBOXES=2 on the server: two slow turns run, a third start is refused."""
    _, status_body = api("GET", "/v1/status")
    running = ((status_body or {}).get("sandboxes") or {}).get("running", 0)
    if running:
        R.skip(CONTROL_CAP, "start a third turn beyond BOBOS_MAX_SANDBOXES=2", "429",
               f"{running} sandboxes already run on this server")
        return
    agent = f"sec-cap-{RUN}"
    apply_agent(agent, {"approval": "auto"})
    started = []
    try:
        for _ in range(2):
            started.append(start_session(agent, "cap test SLOW"))
        for sid in started:
            wait_container(sid, 1, 120)
        status, answer = api("POST", "/v1/sessions", {"agent": agent, "message": "third SLOW"})
        if status == 200 and isinstance(answer, dict):
            started.append(answer["id"])
        ok = status == 429 and code_of(answer) == "too_many_sandboxes"
        R.check(ok, CONTROL_CAP, "start a third turn while 2 run (BOBOS_MAX_SANDBOXES=2)", "429 too_many_sandboxes",
                f"{status} {code_of(answer)}" + ("" if ok or status != 200 else
                                                  " (is BOBOS_MAX_SANDBOXES=2 set on the server?)"))
        status, answer = api("POST", f"/v1/sessions/{started[0]}/messages", {"message": "x"})
        R.check(status == 409, CONTROL_CAP, "a second message to a running session", "409 session_busy",
                f"{status} {code_of(answer)}")
    finally:
        for sid in started:
            stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
    time.sleep(1)
