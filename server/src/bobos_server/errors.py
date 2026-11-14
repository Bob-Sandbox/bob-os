"""The error shape of the /v1 API: {"error": {"code", "message"}}."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def not_found(kind: str, name: str) -> ApiError:
    return ApiError(404, "not_found", f"{kind} {name!r} not found")


def error_body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message), status_code=exc.status)

    # Only /v1 gets the Bob OS shape; AgentOS routes keep their own error bodies.
    previous_validation = app.exception_handlers.get(RequestValidationError)
    previous_http = app.exception_handlers.get(StarletteHTTPException)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/v1") or previous_validation is None:
            parts = []
            for item in exc.errors():
                loc = ".".join(str(p) for p in item.get("loc", ()) if p != "body")
                parts.append(f"{loc}: {item.get('msg')}" if loc else str(item.get("msg")))
            return JSONResponse(error_body("invalid_request", "; ".join(parts)), status_code=422)
        return await previous_validation(request, exc)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith("/v1") or previous_http is None:
            code = {401: "unauthorized", 404: "not_found", 405: "method_not_allowed",
                    413: "body_too_large"}.get(exc.status_code, "error")
            return JSONResponse(error_body(code, str(exc.detail)), status_code=exc.status_code)
        return await previous_http(request, exc)
