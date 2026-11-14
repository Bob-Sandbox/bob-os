"""The web console: the built single-page app (console/dist), served at /console/.

The files are served without auth: they hold no data. Every API call that the console makes
carries the bearer token. Paths that are not files get index.html, so that the app's own
routes (/console/sessions/<id>) load on a reload. A missing asset is a 404, not index.html.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response

from bobos_server.errors import error_body

PREFIX = "/console"

# The console talks only to this server. Inline styles are React style attributes.
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
        "form-action 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def is_console_path(path: str) -> bool:
    return path == PREFIX or path.startswith(PREFIX + "/")


def install(app: FastAPI, directory: str | None) -> None:
    root = Path(directory).resolve() if directory else None

    def missing() -> Response:
        return JSONResponse(error_body("console_not_built", "This server has no console. Build it with `npm run build` "
                                       "in console/ and set BOBOS_CONSOLE_DIR, or use the server image."),
                            status_code=404)

    # /console and /console/ both serve the app: AgentOS strips trailing slashes, so a redirect
    # from one to the other would loop.
    @app.api_route(PREFIX, methods=["GET", "HEAD"], include_in_schema=False)
    async def console_root() -> Response:
        return await console_file("")

    @app.api_route(PREFIX + "/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def console_file(path: str) -> Response:
        if root is None or not (root / "index.html").is_file():
            return missing()
        target = (root / path).resolve() if path else root
        if path and target.is_file() and target.is_relative_to(root):
            # Built assets have a content hash in their name; they never change.
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(target, headers={**HEADERS, "Cache-Control": cache})
        if path.startswith("assets/") or not target.is_relative_to(root):
            return JSONResponse(error_body("not_found", "Not found"), status_code=404)
        return FileResponse(root / "index.html", media_type="text/html", headers={**HEADERS, "Cache-Control": "no-cache"})
