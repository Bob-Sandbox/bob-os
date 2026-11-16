"""Forking a session (POST /v1/sessions/{id}/fork): Postgres and the fake runner (no containers)."""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from bobos_server.runner import FakeRunner
from conftest import make_settings, running_app
from test_api import AGENT, setup_agent, types, wait_idle
from test_projects import error, make_project

REPO = {"url": "https://github.com/acme/x", "ref": "main", "push": "session"}


async def started(client, message: str = "hello", **body) -> dict:
    s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": message, **body})).json()
    return await wait_idle(client, s["id"])


async def test_fork_copies_the_settings_and_continues_the_conversation(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        source = await started(client, repository=REPO, title="Review 42")
        await client.post(f"/v1/sessions/{source['id']}/messages", json={"message": "again"})
        source = await wait_idle(client, source["id"])
        before = source["last_seq"]

        r = await client.post(f"/v1/sessions/{source['id']}/fork", json={"message": "go on"})
        assert r.status_code == 200, r.text
        fork = r.json()
        assert fork["id"] != source["id"] and fork["state"] == "running"
        assert fork["title"] == "Review 42 (fork)" and fork["forked_from"] == {"session": source["id"], "seq": before}
        assert (fork["agent"], fork["agent_version"], fork["environment"], fork["repository"]) == (
            source["agent"], source["agent_version"], source["environment"], source["repository"])
        assert fork["turns"] == 0 and fork["usage"] == {}
        assert runner.forks == [(source["id"], fork["id"], True)]
        fork = await wait_idle(client, fork["id"])
        events = (await client.get(f"/v1/sessions/{fork['id']}/events")).json()["events"]
        assert events[0] == {**events[0], "seq": 1, "type": "session.forked",
                             "data": {"from_session": source["id"], "from_seq": before}}
        assert types(events)[1:3] == ["user.message", "session.state"]
        # Bob's conversation was copied: the fake counts on from the source's two turns.
        assert (await client.get(f"/v1/sessions/{fork['id']}/result")).json()["answer"] == "Done with turn 3."
        # Usage and limits start at zero for the fork.
        assert fork["turns"] == 1 and fork["usage"]["total_cost"] == 0.01
        assert runner.requests[-1].metadata["bobos"]["budget"]["max_turns"] == 5

        # The source is unchanged, with one event that names the fork.
        after = (await client.get(f"/v1/sessions/{source['id']}/events?after={before}")).json()["events"]
        assert after == [{**after[0], "type": "session.forked_to", "data": {"to_session": fork["id"], "from_seq": before}}]
        src = (await client.get(f"/v1/sessions/{source['id']}")).json()
        assert src["turns"] == 2 and src["forked_from"] is None and src["state"] == "idle"


async def test_fork_without_a_message_and_empty(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        source = await started(client)
        fork = (await client.post(f"/v1/sessions/{source['id']}/fork",
                                  json={"empty": True, "title": "Fresh"})).json()
        assert fork["state"] == "idle" and fork["reason"] is None and fork["title"] == "Fresh"
        assert fork["last_seq"] == 1 and runner.forks[-1] == (source["id"], fork["id"], False)
        assert types((await client.get(f"/v1/sessions/{fork['id']}/events")).json()["events"]) == ["session.forked"]
        await client.post(f"/v1/sessions/{fork['id']}/messages", json={"message": "start"})
        await wait_idle(client, fork["id"])
        # A new conversation: the fake starts at turn 1.
        assert (await client.get(f"/v1/sessions/{fork['id']}/result")).json()["answer"] == "Done with turn 1."
        # No body at all is a fork without a message.
        assert (await client.post(f"/v1/sessions/{source['id']}/fork")).json()["state"] == "idle"


async def test_fork_agent_version_and_environment(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        source = await started(client)
        newer = {**AGENT, "instructions": "You review code carefully."}
        assert (await client.post("/v1/agents/apply", json=newer)).json()["version"] == 2
        fork = lambda body: client.post(f"/v1/sessions/{source['id']}/fork", json=body)  # noqa: E731
        assert (await fork({})).json()["agent_version"] == 1
        assert (await fork({"agent_version": "latest"})).json()["agent_version"] == 2
        assert (await fork({"agent_version": 2})).json()["agent_version"] == 2
        error(await fork({"agent_version": 9}), 404, "not_found")
        for bad in ({"agent_version": 0}, {"agent_version": "new"}, {"empty": "yes"}, {"message": ""},
                    {"message": "/bobos:push"}, {"title": 3}, {"environment": ""}):
            error(await fork(bad), 422, "invalid_request")
        error(await fork({"environment": "nope"}), 404, "not_found")
        error(await client.post("/v1/sessions/sesn_nope/fork", json={}), 404, "not_found")


async def test_fork_needs_an_idle_source_with_volumes(database_url):
    runner = FakeRunner(slow_seconds=20)
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.2)
        assert "fork it when it is idle" in error(await client.post(f"/v1/sessions/{s['id']}/fork"), 409, "session_busy")
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        await wait_idle(client, s["id"])
        a = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
        await wait_idle(client, a["id"], reason="awaiting_approval")
        assert "approval" in error(await client.post(f"/v1/sessions/{a['id']}/fork"), 409, "session_busy")
        # An archived session forks while its volumes are there.
        await client.post(f"/v1/sessions/{s['id']}/archive")
        ended = (await client.get(f"/v1/sessions/{s['id']}")).json()["last_seq"]
        fork = (await client.post(f"/v1/sessions/{s['id']}/fork")).json()
        assert fork["forked_from"] == {"session": s["id"], "seq": ended}
        # `ended` stays the archived source's last event.
        assert (await client.get(f"/v1/sessions/{s['id']}/events?after={ended - 1}")).json()["events"][-1]["data"] == {
            "state": "ended", "reason": "archived"}
        runner.no_volumes = {s["id"]}
        error(await client.post(f"/v1/sessions/{s['id']}/fork"), 409, "no_volumes")
        # A failed copy leaves no session behind.
        count = len((await client.get("/v1/sessions")).json()["sessions"])
        runner.fail_fork = True
        b = await started(client)
        error(await client.post(f"/v1/sessions/{b['id']}/fork"), 500, "fork_failed")
        assert len((await client.get("/v1/sessions")).json()["sessions"]) == count + 1


async def test_no_turn_or_archive_while_the_volumes_are_copied(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        source = await started(client)
        runner.fork_gate = asyncio.Event()
        forking = asyncio.create_task(client.post(f"/v1/sessions/{source['id']}/fork", json={"message": "x"}))
        await asyncio.sleep(0.3)
        assert "being forked" in error(await client.post(f"/v1/sessions/{source['id']}/messages",
                                                         json={"message": "y"}), 409, "session_busy")
        error(await client.post(f"/v1/sessions/{source['id']}/push"), 409, "no_repository")
        error(await client.post(f"/v1/sessions/{source['id']}/archive"), 409, "session_busy")
        error(await client.delete(f"/v1/sessions/{source['id']}"), 409, "session_busy")
        runner.fork_gate.set()
        assert (await forking).status_code == 200
        assert (await client.post(f"/v1/sessions/{source['id']}/messages", json={"message": "y"})).status_code == 200


async def test_a_member_forks_and_the_starters_secrets_stay_redacted(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        inst, ada, dana, ada_key, dana_key = await make_project(client)
        await ada.post("/v1/agents/apply", json=AGENT)
        await ada.put("/v1/secrets/BOB_API_KEY", json={"value": "project-key-111"})
        await dana.put("/v1/me/secrets/BOB_API_KEY", json={"value": "dana-key-22222"})
        # Bob saw dana's own key in her session: her events show it redacted, her conversation holds it.
        s = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "ECHO_ENV"})).json()
        await wait_idle(dana, s["id"])
        assert any("dana-key-22222" in said for said in runner.said[s["id"]])
        # Any member may fork; ada's fork runs with the project key, not dana's.
        fork = (await ada.post(f"/v1/sessions/{s['id']}/fork", json={"message": "RECALL"})).json()
        assert fork["created_by"]["name"] == "ada"
        fork = await wait_idle(ada, fork["id"])
        assert runner.requests[-1].env["BOB_API_KEY"] == "project-key-111"
        # Bob in the fork repeats the copied conversation: dana's key is still redacted.
        assert "dana-key-22222" in runner.said[fork["id"]][-1]
        logged = ((await ada.get(f"/v1/sessions/{fork['id']}/events")).text
                  + (await ada.get(f"/v1/sessions/{fork['id']}/result")).text)
        assert "dana-key-22222" not in logged and "[secret:BOB_API_KEY]" in logged and "Earlier:" in logged
        # The chain is kept: a fork of the fork redacts dana's secrets too, also after dana's session is gone.
        assert (await dana.delete(f"/v1/sessions/{s['id']}")).status_code == 204
        again = (await ada.post(f"/v1/sessions/{fork['id']}/fork", json={"message": "RECALL"})).json()
        await wait_idle(ada, again["id"])
        logged = (await ada.get(f"/v1/sessions/{again['id']}/events")).text
        assert "dana-key-22222" in runner.said[again["id"]][-1] and "dana-key-22222" not in logged
        with client.app.state.bobos.engine.connect() as conn:
            chain = conn.execute(text("SELECT forked_from FROM bobos.sessions WHERE id = :id"),
                                 {"id": again["id"]}).scalar()
        assert chain["members"] == [dana_key["id"], ada_key["id"]]


async def test_memory_stores_are_attached_to_the_fork_not_copied(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        for name in ("notes", "docs"):
            assert (await client.post("/v1/memory_stores/apply", json={"name": name})).status_code == 200
        stores = [{"store": "notes"}, {"store": "docs", "access": "read_only", "instructions": "Read me."}]
        source = await started(client, "MEMORY-WRITE notes /a.md one", memory_stores=stores)
        fork = (await client.post(f"/v1/sessions/{source['id']}/fork", json={"message": "MEMORY-WRITE notes /b.md two"})).json()
        assert fork["memory_stores"] == source["memory_stores"] == [
            {"store": "notes", "access": "read_write", "instructions": None},
            {"store": "docs", "access": "read_only", "instructions": "Read me."}]
        await wait_idle(client, fork["id"])
        # Both sessions wrote to the same store.
        listed = (await client.get("/v1/memory_stores/notes/memories")).json()["memories"]
        assert [m["path"] for m in listed] == ["/a.md", "/b.md"]
        assert (await client.post("/v1/memory_stores/docs/archive")).status_code == 200
        error(await client.post(f"/v1/sessions/{source['id']}/fork"), 409, "store_archived")


async def test_a_fork_chain_of_too_many_members_is_refused(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        source = await started(client)
        members = [f"key_{i:012d}" for i in range(63)]
        with client.app.state.bobos.engine.begin() as conn:
            conn.execute(text("UPDATE bobos.sessions SET forked_from = CAST(:f AS jsonb) WHERE id = :id"),
                         {"f": f'{{"session": "sesn_x", "seq": 1, "members": {members!r}}}'.replace("'", '"'),
                          "id": source["id"]})
        # 63 earlier starters + the source's starter (installation) = 64: the limit, allowed.
        assert (await client.post(f"/v1/sessions/{source['id']}/fork")).status_code == 200
        with client.app.state.bobos.engine.begin() as conn:
            conn.execute(text("UPDATE bobos.sessions SET forked_from = jsonb_set(forked_from, '{members}', "
                              "forked_from->'members' || '\"key_extra\"') WHERE id = :id"), {"id": source["id"]})
        error(await client.post(f"/v1/sessions/{source['id']}/fork"), 409, "fork_chain_too_long")
