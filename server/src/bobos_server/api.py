"""The Bob OS /v1 API (CONTRACTS section 3)."""

from __future__ import annotations

import hmac
import re
import json
from typing import Any

from fastapi import APIRouter, Body, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from bobos_server import __version__, db, stack
from bobos_server.console import is_console_path
from bobos_server.errors import ApiError, error_body
from bobos_server.vault import check_name


def _state(request: Request) -> Any:
    return request.app.state.bobos


OPEN_PATHS = ("/v1/health",)
# The standard AgentOS routes that stay reachable (with the token). Every other AgentOS route is
# answered with 404: the session, run, approval, trace and memory routes would return Agno's own
# run records, and the write routes would bypass the Bob OS API. The CLI uses only /v1.
AGENTOS_READ_ONLY = re.compile(
    r"^/(health|info|config|agents|agents/[^/]+|components|components/[^/]+|components/[^/]+/configs(/[^/]+)?"
    r"|docs|docs/oauth2-redirect|redoc|openapi\.json)$")


def token_ok(header: str, expected: str) -> bool:
    scheme, _, token = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(token.strip().encode(), expected.encode())


def allowed(path: str, method: str) -> bool:
    if path.startswith("/v1/"):
        return True
    return method in ("GET", "HEAD") and AGENTOS_READ_ONLY.fullmatch(path) is not None


class BearerAuth:
    """Every HTTP route needs the bearer token, except health and the console's static files.
    Only /v1, the console and a few read-only AgentOS routes are served. WebSocket connections are refused: Bob OS has none."""

    def __init__(self, app: Any, token: str) -> None:
        self.app, self.token = app, token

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
                if not token_ok(headers.get("authorization", ""), self.token):
                    response = JSONResponse(error_body("unauthorized", "Missing or wrong bearer token"), status_code=401)
                    await response(scope, receive, send)
                    return
                if not allowed(path, method):
                    response = JSONResponse(error_body("not_found", "Not found"), status_code=404)
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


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


# -- platform -------------------------------------------------------------------


@router.get("/status")
async def status(request: Request) -> dict:
    return await stack.status(_state(request))


@router.get("/usage")
async def usage(request: Request, days: int = Query(30, ge=1, le=366), agent: str | None = None) -> dict:
    return await stack.usage(_state(request), days, agent or None)


@router.get("/sandboxes")
async def sandboxes(request: Request) -> dict:
    return await stack.sandboxes(_state(request))


@router.post("/sandboxes/{session_id}/stop")
async def stop_sandbox(request: Request, session_id: str) -> dict:
    return await stack.stop(_state(request), session_id)


# -- agents ---------------------------------------------------------------------


@router.post("/agents/apply")
async def apply_agent(request: Request, body: Any = Body(...), dry_run: bool = False) -> dict:
    return await db.off_loop(_state(request).agents.apply, _object(body), dry_run)


@router.get("/agents")
async def list_agents(request: Request) -> dict:
    return {"agents": await db.off_loop(_state(request).agents.list)}


@router.get("/agents/{agent_id}")
async def get_agent(request: Request, agent_id: str, version: int | None = Query(None, ge=1)) -> dict:
    return await db.off_loop(_state(request).agents.get, agent_id, version)


@router.get("/agents/{agent_id}/versions")
async def agent_versions(request: Request, agent_id: str) -> dict:
    return {"versions": await db.off_loop(_state(request).agents.versions, agent_id)}


@router.post("/agents/{agent_id}/archive")
async def archive_agent(request: Request, agent_id: str) -> dict:
    return await db.off_loop(_state(request).agents.archive, agent_id)


# -- environments -----------------------------------------------------------------


@router.post("/environments/apply")
async def apply_environment(request: Request, body: Any = Body(...), dry_run: bool = False) -> dict:
    return await _state(request).environments.apply(_object(body), dry_run)


@router.get("/environments")
async def list_environments(request: Request) -> dict:
    return {"environments": await db.off_loop(_state(request).environments.list)}


@router.get("/environments/{name}")
async def get_environment(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).environments.get, name)


@router.post("/environments/{name}/rebuild")
async def rebuild_environment(request: Request, name: str) -> dict:
    return await _state(request).environments.rebuild(name)


@router.post("/environments/{name}/archive")
async def archive_environment(request: Request, name: str) -> dict:
    return await db.off_loop(_state(request).environments.archive, name)


# -- secrets ----------------------------------------------------------------------


@router.put("/secrets/{name}")
async def set_secret(request: Request, name: str, body: Any = Body(...)) -> dict:
    return await db.off_loop(_state(request).vault.set, name, _object(body).get("value"))


@router.get("/secrets")
async def list_secrets(request: Request) -> dict:
    return {"secrets": await db.off_loop(_state(request).vault.list)}


@router.delete("/secrets/{name}", status_code=204)
async def delete_secret(request: Request, name: str) -> Response:
    check_name(name)
    if not await db.off_loop(_state(request).vault.delete, name):
        raise ApiError(404, "not_found", f"Secret {name!r} not found")
    return Response(status_code=204)


# -- sessions ---------------------------------------------------------------------


@router.post("/sessions")
async def create_session(request: Request, body: Any = Body(...)) -> dict:
    return await _state(request).sessions.create(_object(body))


@router.get("/sessions")
async def list_sessions(request: Request, agent: str | None = None, state: str | None = None,
                        limit: int = Query(50, ge=1, le=500)) -> dict:
    return {"sessions": await _state(request).sessions.list(agent, state, limit)}


@router.get("/sessions/{session_id}")
async def get_session(request: Request, session_id: str) -> dict:
    return await _state(request).sessions.get(session_id)


@router.post("/sessions/{session_id}/messages")
async def send_message(request: Request, session_id: str, body: Any = Body(...)) -> dict:
    return await _state(request).sessions.send(session_id, _object(body).get("message"))


@router.post("/sessions/{session_id}/interrupt")
async def interrupt(request: Request, session_id: str) -> dict:
    return await _state(request).sessions.interrupt(session_id)


@router.post("/sessions/{session_id}/approvals/{approval_id}")
async def approve(request: Request, session_id: str, approval_id: str, body: Any = Body(...)) -> dict:
    return await _state(request).sessions.decide(session_id, approval_id, _object(body).get("decision"))


@router.post("/sessions/{session_id}/push")
async def push(request: Request, session_id: str) -> dict:
    return await _state(request).sessions.push(session_id)


@router.post("/sessions/{session_id}/archive")
async def archive_session(request: Request, session_id: str) -> dict:
    return await _state(request).sessions.archive(session_id)


@router.get("/sessions/{session_id}/result")
async def result(request: Request, session_id: str, patch: bool = True) -> dict:
    return await _state(request).sessions.result(session_id, patch)


@router.get("/sessions/{session_id}/events")
async def events(request: Request, session_id: str, after: int = Query(0, ge=0),
                 limit: int = Query(100, ge=1, le=1000)) -> dict:
    return await _state(request).sessions.events(session_id, after, limit)


@router.get("/sessions/{session_id}/events/stream")
async def stream(request: Request, session_id: str, after: int | None = Query(None, ge=0)) -> StreamingResponse:
    manager = _state(request).sessions
    if after is None:
        last = request.headers.get("last-event-id")
        after = int(last) if last and last.isdigit() else 0
    await manager.get(session_id)  # 404 before the stream starts

    async def body():
        async for event in manager.follow(session_id, after):
            if await request.is_disconnected():
                return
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
