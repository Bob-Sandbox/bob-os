"""Hardening: the server owns limits and usage, caps live sandboxes and request bodies, and keeps
query strings out of the access log. API tests use Postgres and the in-process fake runner."""

from __future__ import annotations

import asyncio
import logging

import pytest
from sqlalchemy import text

from bobos_server.app import NoQueryString
from bobos_server.projects import installation
from bobos_server.runner import FakeRunner
from bobos_server.sessions import _usage, budget, used_up
from conftest import make_settings, running_app
from test_api import AGENT, setup_agent, wait_idle


class RecordingRunner(FakeRunner):
    """The fake runner, recording the budget each turn gets (run metadata `bobos.budget`)."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.definitions: list[dict] = []

    async def stream(self, request):
        assert request.definition["max_turns"] == 2, "the definition is sent as compiled"
        self.definitions.append(dict(request.metadata["bobos"]["budget"]))
        async for item in super().stream(request):
            yield item


def agent_with(limits: dict) -> dict:
    return {**AGENT, "manifest": {**AGENT["manifest"], "limits": limits}}


# -- usage and limits --------------------------------------------------------------------------


def test_usage_is_the_sum_of_turns_and_ignores_bad_numbers():
    u = _usage({}, {"cost": 0.4, "total_cost": 0.0, "num_turns": 3})
    u = _usage(u, {"cost": 0.1, "total_cost": 99.0, "num_turns": 1})  # the sandbox's own total is not used
    assert u["total_cost"] == 0.5 and u["num_turns"] == 4
    for bad in (float("nan"), float("inf"), -5, True, "1", None):
        v = _usage(u, {"cost": bad, "num_turns": bad})
        assert v["total_cost"] == 0.5 and v["num_turns"] == 4


def test_budget_is_what_the_session_has_left():
    definition = {"name": "a", "max_turns": 5, "max_cost": 2.0}
    left = budget(definition, {"num_turns": 3, "total_cost": 1.5})
    assert left["max_turns"] == 2 and left["max_cost"] == 0.5 and used_up(left) is None
    assert used_up(budget(definition, {"num_turns": 5})) == "max_turns"
    assert used_up(budget(definition, {"total_cost": 2.5})) == "max_cost"
    assert used_up(budget({"name": "a"}, {"num_turns": 99})) is None and definition["max_turns"] == 5


async def test_session_limit_is_counted_on_the_server(database_url):
    runner = RecordingRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        assert (await client.post("/v1/agents/apply", json=agent_with({"max_turns": 2}))).status_code == 200
        assert (await client.put("/v1/secrets/BOB_API_KEY", json={"value": "bob-key-123456"})).status_code == 200
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "end_turn" and s["usage"]["num_turns"] == 1
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "two"})
        s = await wait_idle(client, s["id"])
        assert [d["max_turns"] for d in runner.definitions] == [2, 1], "each turn gets what is left"
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "three"})
        s = await wait_idle(client, s["id"], reason="limit")
        assert len(runner.definitions) == 2, "no sandbox starts once a limit is used up"
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        done = [e for e in evts if e["type"] == "turn.completed"][-1]
        assert done["data"]["stop_reason"] == "max_turns"
        assert "reached its limit" in s_answer(await client.get(f"/v1/sessions/{s['id']}/result"))


def s_answer(response) -> str:
    return response.json()["answer"]


async def test_a_cancel_nobody_asked_for_is_an_error(database_url):
    """A turn stopped by the sandbox (watchdog, lost host) is not `interrupted`; a person's interrupt is."""
    runner = FakeRunner(slow_seconds=20)
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
        request = client.app.state.bobos.sessions._requests[s["id"]]
        await runner.cancel(request)  # as the runner's watchdog would
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "error"
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert evts[-2]["type"] == "session.error" and "stopped before it finished" in evts[-2]["data"]["message"]
        assert s["usage"]["total_cost"] == 0.01, "the stopped turn's usage is counted"


# -- live sandboxes ----------------------------------------------------------------------------


async def test_too_many_sandboxes_is_a_429(database_url):
    async with running_app(make_settings(database_url, max_sandboxes=1), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        first = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "another"})
        assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_sandboxes"
        assert "BOBOS_MAX_SANDBOXES=1" in r.json()["error"]["message"]
        await client.post(f"/v1/sessions/{first['id']}/interrupt")
        await wait_idle(client, first["id"])
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "now"})
        assert r.status_code == 200


def _sessions(client) -> int:
    with client.app.state.bobos.engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM bobos.sessions")).scalar()


async def test_a_429_leaves_no_session(database_url):
    # Before: the slot was reserved only after the session was written, so starts at the same time
    # could all pass the check, and each one refused later left an idle session without events.
    async with running_app(make_settings(database_url, max_sandboxes=1), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        first = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "another"})
        assert r.status_code == 429 and _sessions(client) == 1
        await client.post(f"/v1/sessions/{first['id']}/interrupt")
        await wait_idle(client, first["id"])
        answers = await asyncio.gather(*(client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})
                                         for _ in range(4)))
        assert sorted(a.status_code for a in answers) == [200, 429, 429, 429]
        assert _sessions(client) == 2
        [won] = [a.json() for a in answers if a.status_code == 200]
        await client.post(f"/v1/sessions/{won['id']}/interrupt")
        await wait_idle(client, won["id"])


async def test_a_start_that_fails_releases_its_slot(database_url):
    async with running_app(make_settings(database_url, max_sandboxes=2), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        manager = client.app.state.bobos.sessions
        first = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        insert, append = manager.store.insert, manager.store.append

        def no_insert(*args):
            raise RuntimeError("database gone")

        def no_new_turn(session_id, *args):  # the first session's turn still writes its events
            if session_id != first["id"]:
                raise RuntimeError("database gone")
            return append(session_id, *args)

        # One slot is free. The insert fails, then the start of the first turn: each frees the slot.
        for name, broken in (("insert", no_insert), ("append", no_new_turn)):
            setattr(manager.store, name, broken)
            with pytest.raises(RuntimeError):
                await manager.create(installation("default"), {"agent": "pr-reviewer", "message": "x"})
            setattr(manager.store, name, {"insert": insert, "append": append}[name])
            assert set(manager._requests) == {first["id"]}, name
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "now"})
        assert r.status_code == 200
        await wait_idle(client, r.json()["id"])
        await client.post(f"/v1/sessions/{first['id']}/interrupt")
        await wait_idle(client, first["id"])


def test_max_sandboxes_setting():
    from cryptography.fernet import Fernet

    from bobos_server.config import ConfigError, Settings

    base = {"BOBOS_DATABASE_URL": "postgresql://x/y", "BOBOS_API_TOKEN": "t",
            "BOBOS_VAULT_KEY": Fernet.generate_key().decode()}
    assert Settings.from_env(base).max_sandboxes == 8
    assert Settings.from_env({**base, "BOBOS_MAX_SANDBOXES": "2"}).max_sandboxes == 2
    with pytest.raises(ConfigError, match="BOBOS_MAX_SANDBOXES"):
        Settings.from_env({**base, "BOBOS_MAX_SANDBOXES": "0"})


# -- the API -----------------------------------------------------------------------------------


async def test_a_large_body_is_refused_with_413(database_url):
    async with running_app(make_settings(database_url)) as client:
        big = b'{"value": "' + b"x" * (5 * 1024 * 1024) + b'"}'
        r = await client.put("/v1/secrets/BIG", content=big, headers={"Content-Type": "application/json"})
        assert r.status_code == 413 and r.json()["error"]["code"] == "body_too_large"

        async def chunks():  # no Content-Length: counted while it arrives
            for _ in range(6):
                yield b"x" * (1024 * 1024)

        r = await client.put("/v1/secrets/BIG", content=chunks(), headers={"Content-Type": "application/json"})
        assert r.status_code == 413
        # A legitimate large apply still works: about 650 KB of skill text.
        agent = {**AGENT, "files": {**AGENT["files"], "skills/check/big.md": "y" * 650_000}}
        assert (await client.post("/v1/agents/apply", json=agent)).status_code == 200


@pytest.mark.parametrize("ref", ["a..b", "-x", "a:b", "a b", "a\nb", "x.lock", "@{1}", "a^", "a~1", "main\n"])
async def test_repository_ref_allow_list(database_url, ref):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x",
                                                    "repository": {"url": "https://github.com/a/b", "ref": ref}})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_repository"


def test_a_trailing_newline_does_not_pass_a_pattern():
    from bobos_server.api import allowed
    from bobos_server.errors import ApiError
    from bobos_server.manifest import NAME, SECRET
    from bobos_server.sessions import REPO_URL
    from bobos_server.vault import check_name

    with pytest.raises(ApiError):
        check_name("GIT_TOKEN\n")
    assert not allowed("/health\n", "GET") and allowed("/health", "GET")
    assert REPO_URL.fullmatch("https://github.com/a/b\n") is None
    assert NAME.fullmatch("agent\n") is None and SECRET.fullmatch("TOKEN\n") is None


def test_access_log_drops_the_query_string():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:1", "GET", "/v1/sessions?token=secret-value", "1.1", 200), None)
    assert NoQueryString().filter(record)
    assert "secret-value" not in record.getMessage() and "/v1/sessions" in record.getMessage()
