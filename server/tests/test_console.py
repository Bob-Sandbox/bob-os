"""The web console's static files at /console/ (no auth), with the SPA fallback."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from bobos_server import api, console
from conftest import TOKEN, make_settings, running_app


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("outside")
    return tmp_path


def small_app(directory) -> httpx.AsyncClient:
    app = FastAPI()
    app.add_middleware(api.BearerAuth, token=TOKEN)
    app.include_router(api.router)
    console.install(app, str(directory) if directory else None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_files_without_auth_and_spa_fallback(dist):
    async with small_app(dist) as anon:
        r = await anon.get("/console/")
        assert r.status_code == 200 and "id=root" in r.text
        assert r.headers["cache-control"] == "no-cache"
        assert "default-src 'self'" in r.headers["content-security-policy"]
        assert r.headers["referrer-policy"] == "no-referrer"
        r = await anon.get("/console/assets/index-abc.js")
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
        assert (await anon.get("/console/favicon.svg")).text == "<svg/>"
        # The app's own routes load index.html on a reload.
        for path in ("/console/sessions/sesn_1", "/console/agents/pr-reviewer/edit"):
            r = await anon.get(path)
            assert r.status_code == 200 and "id=root" in r.text, path
        r = await anon.get("/console", follow_redirects=False)
        assert r.status_code == 200 and "id=root" in r.text
        assert (await anon.head("/console/")).status_code == 200


async def test_missing_asset_and_paths_outside_are_404(dist):
    async with small_app(dist) as anon:
        assert (await anon.get("/console/assets/gone.js")).status_code == 404
        for path in ("/console/../secret.txt", "/console/%2e%2e/secret.txt", "/console/..%2fsecret.txt"):
            r = await anon.get(path)
            assert "outside" not in r.text, path


async def test_api_still_needs_the_token_and_writes_to_console_are_refused(dist):
    async with small_app(dist) as anon:
        assert (await anon.get("/v1/agents")).status_code == 401
        assert (await anon.post("/console/")).status_code == 401
        assert (await anon.get("/consoleX")).status_code == 401


async def test_no_console_built(tmp_path):
    async with small_app(None) as anon:
        r = await anon.get("/console/")
        assert r.status_code == 404 and r.json()["error"]["code"] == "console_not_built"
    async with small_app(tmp_path) as anon:  # a folder without index.html
        assert (await anon.get("/console/sessions")).json()["error"]["code"] == "console_not_built"


async def test_console_on_the_full_server(database_url, dist):
    async with running_app(make_settings(database_url, console_dir=str(dist))) as client:
        anon = httpx.AsyncClient(transport=client._transport, base_url="http://test")
        for path in ("/console", "/console/", "/console/sessions"):
            r = await anon.get(path, follow_redirects=False)
            assert r.status_code == 200 and "id=root" in r.text, path
        assert (await anon.get("/v1/sessions")).status_code == 401
        assert (await client.get("/v1/sessions")).status_code == 200
