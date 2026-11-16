"""Restarting a session (POST /v1/sessions/{id}/restart): Postgres and the fake runner (no containers)."""

from __future__ import annotations

import asyncio

from bobos_server.runner import FakeRunner
from conftest import make_settings, running_app
from test_api import AGENT, setup_agent, types, wait_idle
from test_projects import error, make_project


async def started(client, message: str = "hello", **body) -> dict:
    s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": message, **body})).json()
    return await wait_idle(client, s["id"])


async def events(client, sid, after=0) -> list[dict]:
    return (await client.get(f"/v1/sessions/{sid}/events?after={after}")).json()["events"]


async def test_restart_an_idle_session_keeps_it_and_its_conversation(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = await started(client)
        before = s["last_seq"]
        r = (await client.post(f"/v1/sessions/{s['id']}/restart")).json()
        assert (r["id"], r["state"], r["reason"], r["agent_version"], r["turns"]) == (s["id"], "idle", "restarted", 1, 1)
        assert [(e["type"], e["data"]) for e in await events(client, s["id"], before)] == [
            ("session.state", {"state": "idle", "reason": "restarted"})]
        # The conversation goes on: the fake counts on from the first turn.
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "again"})
        await wait_idle(client, s["id"])
        assert (await client.get(f"/v1/sessions/{s['id']}/result")).json()["answer"] == "Done with turn 2."


async def test_restart_moves_the_session_to_another_agent_version(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = await started(client)
        newer = {**AGENT, "instructions": "You review code carefully."}
        assert (await client.post("/v1/agents/apply", json=newer)).json()["version"] == 2
        before = s["last_seq"]
        r = (await client.post(f"/v1/sessions/{s['id']}/restart",
                               json={"agent_version": "latest", "message": "with v2"})).json()
        assert r["agent_version"] == 2 and r["state"] == "running"
        await wait_idle(client, s["id"])
        assert [(e["type"], e["data"]) for e in (await events(client, s["id"], before))[:3]] == [
            ("session.agent_version", {"from": 1, "to": 2}),
            ("session.state", {"state": "idle", "reason": "restarted"}),
            ("user.message", {"text": "with v2"})]
        last = runner.requests[-1]
        assert last.agent_version == 2 and last.definition["instructions"] == "You review code carefully."
        assert (await client.get(f"/v1/sessions/{s['id']}/result")).json()["answer"] == "Done with turn 2."
        # Back to an older version; the same version records no change.
        r = (await client.post(f"/v1/sessions/{s['id']}/restart", json={"agent_version": 1})).json()
        assert r["agent_version"] == 1
        seq = r["last_seq"]
        await client.post(f"/v1/sessions/{s['id']}/restart", json={"agent_version": 1})
        assert types(await events(client, s["id"], seq)) == ["session.state"]
        error(await client.post(f"/v1/sessions/{s['id']}/restart", json={"agent_version": 9}), 404, "not_found")
        for bad in ({"agent_version": 0}, {"agent_version": "new"}, {"message": ""}, {"message": "/bobos:push"}):
            error(await client.post(f"/v1/sessions/{s['id']}/restart", json=bad), 422, "invalid_request")


async def test_restart_interrupts_a_running_turn_and_a_waiting_approval(database_url):
    runner = FakeRunner(slow_seconds=20)
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
        r = (await client.post(f"/v1/sessions/{s['id']}/restart")).json()
        assert (r["state"], r["reason"]) == ("idle", "restarted") and runner.in_flight == {}
        assert types(await events(client, s["id"]))[-4:] == ["user.interrupt", "turn.completed", "session.state", "session.state"]
        a = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
        await wait_idle(client, a["id"], reason="awaiting_approval")
        r = (await client.post(f"/v1/sessions/{a['id']}/restart", json={"message": "go on"})).json()
        assert r["state"] == "running" and r["pending_approvals"] == []
        assert (await wait_idle(client, a["id"]))["reason"] == "end_turn"


async def test_restart_clears_a_stale_run(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = await started(client)
        runner.in_flight[s["id"]] = "stale-run"  # as a failed turn of an older server leaves it (#48)
        r = (await client.post(f"/v1/sessions/{s['id']}/restart")).json()
        assert r["reason"] == "restarted" and runner.in_flight == {}


async def test_who_may_restart_and_what_cannot_be_restarted(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        inst, ada, dana, _, _ = await make_project(client)
        await ada.post("/v1/agents/apply", json=AGENT)
        await ada.put("/v1/secrets/BOB_API_KEY", json={"value": "project-key-111"})
        mine = (await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi"})).json()
        theirs = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi"})).json()
        await wait_idle(ada, mine["id"])
        await wait_idle(dana, theirs["id"])
        # A member restarts only their own sessions; an admin every session, but sends no message
        # in another member's session (it would spend that member's Bob API key).
        assert "who started this session, or an admin" in error(
            await dana.post(f"/v1/sessions/{mine['id']}/restart"), 403, "forbidden")
        assert (await dana.post(f"/v1/sessions/{theirs['id']}/restart")).json()["reason"] == "restarted"
        assert (await ada.post(f"/v1/sessions/{theirs['id']}/restart")).json()["reason"] == "restarted"
        assert "can send messages to it" in error(
            await ada.post(f"/v1/sessions/{theirs['id']}/restart", json={"message": "x"}), 403, "forbidden")
        r = await dana.post(f"/v1/sessions/{theirs['id']}/restart", json={"message": "x"})
        assert r.status_code == 200 and r.json()["state"] == "running"
        await wait_idle(dana, theirs["id"])
        # Another project does not see the session; an archived session cannot be restarted.
        error(await client.post(f"/v1/sessions/{mine['id']}/restart"), 404, "not_found")
        await ada.post(f"/v1/sessions/{mine['id']}/archive")
        assert "fork it" in error(await ada.post(f"/v1/sessions/{mine['id']}/restart"), 409, "session_ended")
