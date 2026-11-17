"""The Bob OS /v1 API (CONTRACTS section 3)."""

from __future__ import annotations

import hmac
import re
import json
import time
from typing import Any

from fastapi import APIRouter, Body, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from bobos_server import __version__, db, deployments, sessions, stack
from bobos_server.console import is_console_path
from bobos_server.errors import ApiError, error_body
from bobos_server.projects import DEFAULT, Identity, Projects, installation
from bobos_server.vault import PROJECT_SECRET, check_name


def _state(request: Request) -> Any:
    return request.app.state.bobos


OPEN_PATHS = ("/v1/health",)
# The standard AgentOS routes that stay reachable (with the token). Every other AgentOS route is
# answered with 404: the session, run, approval, trace and memory routes would return Agno's own
# run records, and the write routes would bypass the Bob OS API. The CLI uses only /v1.
AGENTOS_READ_ONLY = re.compile(
    r"^/(health|info|config|agents|agents/[^/]+|components|components/[^/]+|components/[^/]+/configs(/[^/]+)?"
    r"|docs|docs/oauth2-redirect|redoc|openapi\.json)$")
# The read routes above show the data of every project: a project key gets only these.
AGENTOS_ANY_KEY = re.compile(r"^/(health|docs|docs/oauth2-redirect|redoc|openapi\.json)$")


def allowed(path: str, method: str, admin: bool = True) -> bool:
    if path.startswith("/v1/"):
        return True
    pattern = AGENTOS_READ_ONLY if admin else AGENTOS_ANY_KEY
    return method in ("GET", "HEAD") and pattern.fullmatch(path) is not None


class BearerAuth:
    """Every HTTP route needs a token, except health and the console's static files. The token is
    the installation key, an admin key or a project key (docs/PROJECTS.md section 2); the
    identity of the call goes on the request (`request.state.identity`).
    Only /v1, the console and a few read-only AgentOS routes are served. WebSocket connections are refused: Bob OS has none."""

    def __init__(self, app: Any, token: str, keys: Projects | None = None) -> None:
        self.app, self.token, self.keys = app, token, keys

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] == "http" and scope.get("method") != "OPTIONS":
            path, method = scope["path"], scope.get("method", "GET")
            # The console's static files hold no data; its API calls carry the token.
            console_file = is_console_path(path) and method in ("GET", "HEAD")
            if path not in OPEN_PATHS and not console_file:
                headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
                try:
                    who = await self.identify(headers)
                except ApiError as error:
                    await JSONResponse(error_body(error.code, error.message), status_code=error.status)(scope, receive, send)
                    return
                if not allowed(path, method, who.role == "admin"):
                    response = JSONResponse(error_body("not_found", "Not found"), status_code=404)
                    await response(scope, receive, send)
                    return
                scope.setdefault("state", {})["identity"] = who
        await self.app(scope, receive, send)

    async def identify(self, headers: dict[str, str]) -> Identity:
        scheme, _, token = headers.get("authorization", "").partition(" ")
        token = token.strip()
        asked = headers.get("x-bobos-project", "").strip()
        if scheme.lower() != "bearer" or not token:
            raise ApiError(401, "unauthorized", "Missing or wrong bearer token")
        if hmac.compare_digest(token.encode(), self.token.encode()):
            who = installation(DEFAULT)
        else:
            who = await db.off_loop(self.keys.identify, token) if self.keys else None
            if who is None:
                raise ApiError(401, "unauthorized", "Missing or wrong bearer token")
        # The installation key and an admin key work in any project: the header names it.
        if who.role == "admin":
            if not asked or asked == DEFAULT:
                return who
            if not self.keys:
                raise ApiError(404, "project_not_found", f"Project {asked!r} not found")
            return await db.off_loop(self.keys.in_project, who, asked)
        if asked and asked != who.project:
            raise ApiError(403, "wrong_project", f"This key belongs to project {who.project!r}, not {asked!r}")
        return who


# -- who may do what (docs/PROJECTS.md section 3) -------------------------------------


def caller(request: Request) -> Identity:
    return request.state.identity


def admin(request: Request, action: str) -> Identity:
    """The caller, who must be an admin (an admin key or the installation key) to do `action`."""
    who = caller(request)
    if who.role != "admin":
        raise ApiError(403, "forbidden", f"Only an admin can {action}; "
                                         f"{who.member_name} is a member of project {who.project}")
    return who


async def session_of(request: Request, session_id: str, action: str, admins: bool = True) -> Identity:
    """The caller, who may do `action` on the session: the member who started it, or also an admin
    when `admins`. A session of another project is not found, as if it did not exist."""
    who = caller(request)
    row = await _state(request).sessions.row(who.project, session_id)
    if who.member_id == row["created_by"] or (admins and who.role == "admin"):
        return who
    name = row["created_by_name"]
    if not admins:
        raise ApiError(403, "forbidden", f"Only {name}, who started this session, can send messages to it: "
                                         "a turn uses that member's Bob API key.")
    raise ApiError(403, "forbidden", f"Only {name}, who started this session, or an admin can {action}")


# The largest request body. The largest legitimate one is an agent apply: the compiled agent is
# at most 700 KB, and JSON escaping at most doubles its text. Secrets are at most 64 KB.
MAX_BODY_BYTES = 4 * 1024 * 1024


class BodyLimit:
    """Refuse a request body over `limit` bytes with 413, before the app reads it: at once from
    Content-Length, else as soon as the received chunks pass the limit."""

    def __init__(self, app: Any, limit: int) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        length = headers.get("content-length", "")
        if length and (not length.isdigit() or int(length) > self.limit):
            await self._refuse(scope, receive, send)
            return
        received = 0
        started = False

        async def counted() -> Any:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise _TooLarge()
            return message

        async def tracked(message: Any) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except _TooLarge:
            if not started:
                await self._refuse(scope, receive, send)

    async def _refuse(self, scope: Any, receive: Any, send: Any) -> None:
        response = JSONResponse(error_body("body_too_large", f"The request body is larger than {self.limit} bytes"),
                                status_code=413)
        await response(scope, receive, send)


class _TooLarge(StarletteHTTPException):
    """An HTTPException, so that FastAPI's body parsing passes it on as a 413 and not as a 400."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="The request body is too large")


public = APIRouter(prefix="/v1")
router = APIRouter(prefix="/v1")


def _object(body: Any) -> dict:
    if not isinstance(body, dict):
        raise ApiError(422, "invalid_request", "The body must be a JSON object")
    return body


@public.get("/health")
async def health(request: Request) -> dict:
    s = _state(request)
    database = "ok"
    try:
        await db.off_loop(lambda: s.engine.connect().close())
    except Exception:
        database = "error"
    # The contract's shape: status is always ok when the server answers; faults are in engine and database.
    return {"status": "ok", "version": __version__,
            "sandbox_image": s.settings.sandbox_image, "engine": await s.runner.health(),
            "database": database, "runner": s.runner.name, "backend": s.settings.sandbox_backend, "project": s.settings.project}


# -- who, projects and keys ---------------------------------------------------------


@router.get("/me")
async def me(request: Request) -> dict:
    return caller(request).public()


@router.get("/projects")
async def list_projects(request: Request) -> dict:
    who = caller(request)
    only = None if who.role == "admin" else who.project
    return {"projects": await db.off_loop(_state(request).projects.list, only)}


@router.post("/projects")
async def create_project(request: Request, body: Any = Body(...)) -> dict:
    admin(request, "create projects")
    s = _state(request)
    # The project and its default environment in one transaction.
    return await db.off_loop(s.projects.create, _object(body), s.environments.ensure_default)


@router.get("/projects/{name}")
async def get_project(request: Request, name: str) -> dict:
    who = caller(request)
    if who.role != "admin" and name != who.project:
        raise ApiError(404, "project_not_found", f"Project {name!r} not found")
    return await db.off_loop(_state(request).projects.get, name)


@router.post("/projects/{name}/archive")
async def archive_project(request: Request, name: str) -> dict:
    admin(request, "archive projects")
    return await db.off_loop(_state(request).projects.archive, name)


@router.get("/admins")
async def list_admins(request: Request) -> dict:
    admin(request, "list the admins")
    return {"admins": await db.off_loop(_state(request).projects.admins)}


@router.post("/admins")
async def create_admin(request: Request, body: Any = Body(...)) -> dict:
    admin(request, "create admins")
    return await db.off_loop(_state(request).projects.create_admin, _object(body).get("name"))


@router.delete("/admins/{key_id}", status_code=204)
async def revoke_admin(request: Request, key_id: str) -> Response:
    admin(request, "revoke admins")
    if not await db.off_loop(_state(request).projects.revoke_admin, key_id):
        raise ApiError(404, "not_found", f"Admin key {key_id!r} not found")
    return Response(status_code=204)


@router.get("/keys")
async def list_keys(request: Request) -> dict:
    who = admin(request, "list the keys of the project")
    return {"keys": await db.off_loop(_state(request).projects.keys, who.project)}


@router.post("/keys")
async def create_key(request: Request, body: Any = Body(...)) -> dict:
    who = admin(request, "create keys")
    body = _object(body)
    return await db.off_loop(_state(request).projects.create_key, who.project, body.get("name"),
                             body.get("role", "member"))


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(request: Request, key_id: str) -> Response:
    who = admin(request, "revoke keys")
    if not await db.off_loop(_state(request).projects.revoke_key, who.project, key_id):
        raise ApiError(404, "not_found", f"Key {key_id!r} not found")
    return Response(status_code=204)


# -- platform -------------------------------------------------------------------


@router.get("/status")
async def status(request: Request) -> dict:
    return await stack.status(_state(request), caller(request).project)


@router.get("/usage")
async def usage(request: Request, days: int = Query(30, ge=1, le=366), agent: str | None = None) -> dict:
    return await stack.usage(_state(request), caller(request).project, days, agent or None)


@router.get("/sandboxes")
async def sandboxes(request: Request) -> dict:
    return await stack.sandboxes(_state(request), caller(request).project)


@router.post("/sandboxes/{session_id}/stop")
async def stop_sandbox(request: Request, session_id: str) -> dict:
    who = await session_of(request, session_id, "stop its sandbox")
    return await stack.stop(_state(request), who.project, session_id)


# -- agents ---------------------------------------------------------------------


@router.post("/agents/apply")
async def apply_agent(request: Request, body: Any = Body(...), dry_run: bool = False) -> dict:
    return await db.off_loop(_state(request).agents.apply, caller(request).project, _object(body), dry_run)


@router.get("/agents")
async def list_agents(request: Request) -> dict:
    return {"agents": await db.off_loop(_state(request).agents.list, caller(request).project)}


@router.get("/agents/{agent_id}")
async def get_agent(request: Request, agent_id: str, version: int | None = Query(None, ge=1)) -> dict:
    return await db.off_loop(_state(request).agents.get, caller(request).project, agent_id, version)


@router.get("/agents/{agent_id}/versions")
async def agent_versions(request: Request, agent_id: str) -> dict:
    return {"versions": await db.off_loop(_state(request).agents.versions, caller(request).project, agent_id)}


@router.post("/agents/{agent_id}/archive")
async def archive_agent(request: Request, agent_id: str) -> dict:
    return await db.off_loop(_state(request).agents.archive, caller(request).project, agent_id)


# -- environments -----------------------------------------------------------------


@router.post("/environments/apply")
async def apply_environment(request: Request, body: Any = Body(...), dry_run: bool = False) -> dict:
    return await _state(request).environments.apply(caller(request).project, _object(body), dry_run)


@router.get("/environments")
async def list_environments(request: Request) -> dict:
    return {"environments": await db.off_loop(_state(request).environments.list, caller(request).project)}


@router.get("/environments/{name}")
async def get_environment(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).environments.get, caller(request).project, name)


@router.post("/environments/{name}/rebuild")
async def rebuild_environment(request: Request, name: str) -> dict:
    return await _state(request).environments.rebuild(caller(request).project, name)


@router.post("/environments/{name}/archive")
async def archive_environment(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).environments.archive, caller(request).project, name)


# -- secrets ----------------------------------------------------------------------
# Project secrets (owner "") and the caller's own member secrets (owner: the member id).


async def _set_secret(request: Request, owner: str, name: str, body: Any) -> dict:
    project = caller(request).project
    return await db.off_loop(_state(request).vault.set, project, owner, name, _object(body).get("value"))


async def _delete_secret(request: Request, owner: str, name: str) -> Response:
    check_name(name)
    if not await db.off_loop(_state(request).vault.delete, caller(request).project, owner, name):
        raise ApiError(404, "not_found", f"Secret {name!r} not found")
    return Response(status_code=204)


@router.put("/secrets/{name}")
async def set_secret(request: Request, name: str, body: Any = Body(...)) -> dict:
    admin(request, "set project secrets (set your own with --mine)")
    return await _set_secret(request, PROJECT_SECRET, name, body)


@router.get("/secrets")
async def list_secrets(request: Request) -> dict:
    return {"secrets": await db.off_loop(_state(request).vault.list, caller(request).project, PROJECT_SECRET)}


@router.delete("/secrets/{name}", status_code=204)
async def delete_secret(request: Request, name: str) -> Response:
    admin(request, "delete project secrets")
    return await _delete_secret(request, PROJECT_SECRET, name)


@router.put("/me/secrets/{name}")
async def set_my_secret(request: Request, name: str, body: Any = Body(...)) -> dict:
    return await _set_secret(request, caller(request).member_id, name, body)


@router.get("/me/secrets")
async def list_my_secrets(request: Request) -> dict:
    who = caller(request)
    return {"secrets": await db.off_loop(_state(request).vault.list, who.project, who.member_id)}


@router.delete("/me/secrets/{name}", status_code=204)
async def delete_my_secret(request: Request, name: str) -> Response:
    return await _delete_secret(request, caller(request).member_id, name)


# -- sessions ---------------------------------------------------------------------


@router.post("/sessions")
async def create_session(request: Request, body: Any = Body(...)) -> dict:
    return await _state(request).sessions.create(caller(request), _object(body))


@router.get("/sessions")
async def list_sessions(request: Request, agent: str | None = None, state: str | None = None,
                        limit: int = Query(50, ge=1, le=500), mine: bool = False) -> dict:
    who = caller(request)
    member = who.member_id if mine else None
    return {"sessions": await _state(request).sessions.list(who.project, agent, state, limit, member)}


@router.get("/sessions/{session_id}")
async def get_session(request: Request, session_id: str) -> dict:
    return await _state(request).sessions.get(caller(request).project, session_id)


@router.post("/sessions/{session_id}/messages")
async def send_message(request: Request, session_id: str, body: Any = Body(...)) -> dict:
    await session_of(request, session_id, "send messages to it", admins=False)
    return await _state(request).sessions.send(session_id, _object(body).get("message"))


@router.post("/sessions/{session_id}/interrupt")
async def interrupt(request: Request, session_id: str) -> dict:
    await session_of(request, session_id, "interrupt it")
    return await _state(request).sessions.interrupt(session_id)


@router.post("/sessions/{session_id}/approvals/{approval_id}")
async def approve(request: Request, session_id: str, approval_id: str, body: Any = Body(...)) -> dict:
    await session_of(request, session_id, "answer its approvals")
    return await _state(request).sessions.decide(session_id, approval_id, _object(body).get("decision"))


@router.post("/sessions/{session_id}/push")
async def push(request: Request, session_id: str) -> dict:
    await session_of(request, session_id, "push its branch", admins=False)
    return await _state(request).sessions.push(session_id)


# Like starting a session: any member of the project forks, and the fork uses that member's secrets.
@router.post("/sessions/{session_id}/fork")
async def fork_session(request: Request, session_id: str, body: Any = Body(None)) -> dict:
    return await _state(request).sessions.fork(caller(request), session_id, _object(body or {}))


# As interrupt: the starter or an admin. A first message spends the starter's Bob API key, so only
# the starter can send one with the restart.
@router.post("/sessions/{session_id}/restart")
async def restart_session(request: Request, session_id: str, body: Any = Body(None)) -> dict:
    body = _object(body or {})
    if body.get("message") is not None:
        await session_of(request, session_id, "send messages to it", admins=False)
    else:
        await session_of(request, session_id, "restart it")
    return await _state(request).sessions.restart(session_id, body)


@router.post("/sessions/{session_id}/archive")
async def archive_session(request: Request, session_id: str) -> dict:
    await session_of(request, session_id, "archive it")
    return await _state(request).sessions.archive(session_id)


@router.delete("/sessions/{session_id}")
async def delete_session(request: Request, session_id: str) -> Response:
    await session_of(request, session_id, "delete it")
    await _state(request).sessions.delete(session_id)
    return Response(status_code=204)


@router.get("/sessions/{session_id}/result")
async def result(request: Request, session_id: str, patch: bool = True) -> dict:
    return await _state(request).sessions.result(caller(request).project, session_id, patch)


@router.get("/sessions/{session_id}/wait")
async def wait(request: Request, session_id: str, timeout: int = Query(30, ge=0, le=50)) -> dict:
    """The outcome of the session's turn, when it leaves `running` or `timeout` seconds pass
    (docs/API.md section 3.4). Any key of the project; a revoked key ends the wait with a 401."""
    who = caller(request)
    keys = _state(request).projects
    return await _state(request).sessions.wait(who.project, session_id, timeout,
                                               lambda: db.off_loop(keys.allowed, who))


@router.get("/sessions/{session_id}/events")
async def events(request: Request, session_id: str, after: int = Query(0, ge=0),
                 limit: int = Query(100, ge=1, le=1000)) -> dict:
    return await _state(request).sessions.events(caller(request).project, session_id, after, limit)


@router.get("/sessions/{session_id}/events/stream")
async def stream(request: Request, session_id: str, after: int | None = Query(None, ge=0)) -> StreamingResponse:
    manager = _state(request).sessions
    if after is None:
        last = request.headers.get("last-event-id")
        after = int(last) if last and last.isdigit() else 0
    who = caller(request)
    await manager.get(who.project, session_id)  # 404 before the stream starts, also for another project
    keys = _state(request).projects

    async def body():
        checked = time.monotonic()
        async for event in manager.follow(session_id, after):
            if await request.is_disconnected():
                return
            # A revoked key or an archived project ends the stream: checked about once a keepalive.
            if time.monotonic() - checked >= sessions.KEEPALIVE_SECONDS:
                if not await db.off_loop(keys.allowed, who):
                    return
                checked = time.monotonic()
            if event.get("type") == "_keepalive":
                yield ": keepalive\n\n"
                continue
            lines = []
            if "seq" in event:
                lines.append(f"id: {event['seq']}")
            lines.append(f"event: {event['type']}")
            lines.append("data: " + json.dumps(event, separators=(",", ":")))
            yield "\n".join(lines) + "\n\n"

    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# -- deployments ------------------------------------------------------------------
# Any member applies a deployment and becomes its owner: its sessions start as that member. The
# owner and every admin pause, unpause, run and archive it; a run always starts as the owner,
# with the stored message.


async def deployment_of(request: Request, name: str, action: str) -> Identity:
    who = caller(request)
    owner = await db.off_loop(_state(request).deployments.owner_of, who.project, name)
    if who.role != "admin" and who.member_id != owner:
        raise ApiError(403, "forbidden", f"Only the owner of deployment {name!r} or an admin can {action}")
    return who


@router.post("/deployments/apply")
async def apply_deployment(request: Request, body: Any = Body(...), dry_run: bool = False) -> dict:
    return await db.off_loop(_state(request).deployments.apply, caller(request), _object(body), dry_run)


@router.get("/deployments")
async def list_deployments(request: Request) -> dict:
    return {"deployments": await db.off_loop(_state(request).deployments.list, caller(request).project)}


@router.get("/deployments/{name}")
async def get_deployment(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).deployments.get, caller(request).project, name)


@router.get("/deployments/{name}/runs")
async def deployment_runs(request: Request, name: str, failed: bool = False,
                          limit: int = Query(50, ge=1, le=500)) -> dict:
    runs = await db.off_loop(_state(request).deployments.runs, caller(request).project, name, failed, limit)
    return {"runs": runs}


@router.get("/deployments/{name}/runs/{run_id}")
async def deployment_run(request: Request, name: str, run_id: str) -> dict:
    return await db.off_loop(_state(request).deployments.get_run, caller(request).project, name, run_id)


@router.post("/deployments/{name}/pause")
async def pause_deployment(request: Request, name: str) -> dict:
    who = await deployment_of(request, name, "pause it")
    return await db.off_loop(_state(request).deployments.set_state, who.project, name, "paused")


@router.post("/deployments/{name}/unpause")
async def unpause_deployment(request: Request, name: str) -> dict:
    who = await deployment_of(request, name, "unpause it")
    return await db.off_loop(_state(request).deployments.set_state, who.project, name, "active")


@router.post("/deployments/{name}/archive")
async def archive_deployment(request: Request, name: str) -> dict:
    who = await deployment_of(request, name, "archive it")
    return await db.off_loop(_state(request).deployments.set_state, who.project, name, "archived")


@router.post("/deployments/{name}/run")
async def run_deployment(request: Request, name: str) -> dict:
    who = await deployment_of(request, name, "run it")
    run, _ = await _state(request).deployments.run_now(who, name)
    return run


# The value of an Idempotency-Key header (docs/API.md section 3.2).
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._:/#@+=-]{1,255}")


@router.post("/deployments/{name}/runs")
async def start_deployment_run(request: Request, name: str) -> JSONResponse:
    """A run with the caller's input (docs/API.md section 3.2). The rights come first, so that a
    replay never answers a caller who may not run the deployment."""
    who = await deployment_of(request, name, "run it")
    raw = await request.body()
    body: Any = None
    if raw.strip():
        try:  # parsed here, so that JSON too deep for the parser is a 422 as well
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise ApiError(422, "invalid_request", "The body must be JSON, such as {\"input\": {...}}") from None
    body = _object({} if body is None else body)
    extra = [k for k in body if k != "input"]
    if extra:
        raise ApiError(422, "unknown_key", f"unknown run key: {extra[0]!r} (allowed: input)")
    data = deployments.check_input(body["input"]) if "input" in body else None
    given = request.headers.getlist("idempotency-key")
    if given and (len(given) > 1 or not IDEMPOTENCY_KEY.fullmatch(given[0])):
        raise ApiError(422, "invalid_request", "The Idempotency-Key header must be one value of 1 to 255 characters: "
                                               "letters, digits and . _ : / # @ + = -")
    run, replayed = await _state(request).deployments.run_now(who, name, data, given[0] if given else None)
    return JSONResponse(run, headers={"Idempotent-Replayed": "true"} if replayed else None)


# -- memory stores ------------------------------------------------------------------
# Any member of the project reads and writes memories and applies stores. The creator of a store
# or an admin archives it; only an admin deletes a store or redacts a version.


def _memory_path(path: str) -> str:
    """The route carries the path without its leading `/`."""
    return "/" + path


@router.post("/memory_stores/apply")
async def apply_memory_store(request: Request, body: Any = Body(...), dry_run: bool = False) -> dict:
    return await db.off_loop(_state(request).memory.apply, caller(request), _object(body), dry_run)


@router.get("/memory_stores")
async def list_memory_stores(request: Request, include_archived: bool = False) -> dict:
    stores = await db.off_loop(_state(request).memory.list, caller(request).project, include_archived)
    return {"memory_stores": stores}


@router.get("/memory_stores/{name}")
async def get_memory_store(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).memory.get, caller(request).project, name)


@router.post("/memory_stores/{name}/archive")
async def archive_memory_store(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).memory.archive, caller(request), name)


@router.delete("/memory_stores/{name}", status_code=204)
async def delete_memory_store(request: Request, name: str) -> Response:
    who = admin(request, "delete memory stores")
    await db.off_loop(_state(request).memory.delete, who.project, name)
    return Response(status_code=204)


@router.get("/memory_stores/{name}/memories")
async def list_memories(request: Request, name: str, path_prefix: str = "/", depth: int = 0) -> dict:
    found = await db.off_loop(_state(request).memory.memories, caller(request).project, name, path_prefix, depth)
    return {"memories": found}


@router.get("/memory_stores/{name}/memories/{path:path}")
async def get_memory(request: Request, name: str, path: str) -> dict:
    return await db.off_loop(_state(request).memory.memory, caller(request).project, name, _memory_path(path))


@router.put("/memory_stores/{name}/memories/{path:path}")
async def put_memory(request: Request, name: str, path: str, body: Any = Body(...)) -> JSONResponse:
    memory, created = await db.off_loop(_state(request).memory.put, caller(request), name, _memory_path(path),
                                        _object(body))
    return JSONResponse(memory, status_code=201 if created else 200)


@router.delete("/memory_stores/{name}/memories/{path:path}", status_code=204)
async def delete_memory(request: Request, name: str, path: str) -> Response:
    await db.off_loop(_state(request).memory.remove, caller(request), name, _memory_path(path))
    return Response(status_code=204)


@router.get("/memory_stores/{name}/versions")
async def memory_versions(request: Request, name: str, path: str | None = None,
                          limit: int = Query(50, ge=1, le=500)) -> dict:
    found = await db.off_loop(_state(request).memory.versions, caller(request).project, name, path or None, limit)
    return {"versions": found}


@router.get("/memory_stores/{name}/versions/{version_id}")
async def memory_version(request: Request, name: str, version_id: str) -> dict:
    return await db.off_loop(_state(request).memory.version, caller(request).project, name, version_id)


@router.post("/memory_stores/{name}/versions/{version_id}/restore")
async def restore_memory_version(request: Request, name: str, version_id: str) -> dict:
    return await db.off_loop(_state(request).memory.restore, caller(request), name, version_id)


@router.post("/memory_stores/{name}/versions/{version_id}/redact")
async def redact_memory_version(request: Request, name: str, version_id: str) -> dict:
    who = admin(request, "redact memory versions")
    return await db.off_loop(_state(request).memory.redact, who.project, name, version_id)
