"""API tests against Postgres with the in-process fake runner (no containers)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from bobos_server.runner import FakeRunner
from conftest import make_settings, running_app

AGENT = {
    "manifest": {"name": "pr-reviewer", "description": "Reviews.", "groups": ["read", "execute"],
                 "skills": ["./skills/check"], "limits": {"max_turns": 5}},
    "instructions": "You review code.",
    "files": {"skills/check/SKILL.md": "# check", "rules/style.md": "Be short."},
}


async def wait_idle(client, sid, timeout=10.0, reason=None):
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        s = (await client.get(f"/v1/sessions/{sid}")).json()
        if s["state"] != "running" and (reason is None or s["reason"] == reason):
            return s
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"session still {s['state']}/{s['reason']}")
        await asyncio.sleep(0.05)


async def setup_agent(client):
    assert (await client.post("/v1/agents/apply", json=AGENT)).status_code == 200
    assert (await client.put("/v1/secrets/BOB_API_KEY", json={"value": "bob-key-123456"})).status_code == 200


def types(events):
    return [e["type"] for e in events]


async def test_health_and_auth(database_url):
    async with running_app(make_settings(database_url)) as client:
        health = (await httpx.AsyncClient(transport=client._transport, base_url="http://test").get("/v1/health")).json()
        assert health["status"] == "ok" and health["database"] == "ok" and health["sandbox_image"] == "bobos-sandbox:test"
        anon = httpx.AsyncClient(transport=client._transport, base_url="http://test")
        r = await anon.get("/v1/agents")
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
        assert (await anon.get("/sessions")).status_code == 401  # AgentOS routes too
        assert (await client.get("/agents")).status_code == 200  # read-only AgentOS routes stay
        # AgentOS routes that return Agno's run records, or write around /v1, are not served.
        for path in ("/sessions", "/sessions/x/runs", "/agents/a/runs/r", "/approvals", "/traces", "/memories"):
            assert (await client.get(path)).status_code == 404, path
        assert (await client.post("/agents/a/runs")).status_code == 404
        assert (await client.post("/components", json={})).status_code == 404


async def test_agents_apply_versions_archive(database_url):
    async with running_app(make_settings(database_url)) as client:
        r = (await client.post("/v1/agents/apply?dry_run=true", json=AGENT)).json()
        assert r["action"] == "create" and r["dry_run"] and (await client.get("/v1/agents")).json()["agents"] == []
        r = (await client.post("/v1/agents/apply", json=AGENT)).json()
        assert r["action"] == "create" and r["version"] == 1 and "instructions" in r["changes"]
        r = (await client.post("/v1/agents/apply", json=AGENT)).json()
        assert r == {"id": "pr-reviewer", "version": 1, "action": "unchanged", "changes": [], "warnings": []}
        changed = json.loads(json.dumps(AGENT))
        changed["instructions"] = "You review code carefully."
        changed["files"]["skills/check/SKILL.md"] = "# check v2"
        r = (await client.post("/v1/agents/apply", json=changed)).json()
        assert r["action"] == "update" and r["version"] == 2 and r["changes"] == ["instructions", "skills"]
        versions = (await client.get("/v1/agents/pr-reviewer/versions")).json()["versions"]
        assert [v["version"] for v in versions] == [1, 2]
        got = (await client.get("/v1/agents/pr-reviewer?version=1")).json()
        assert got["version"] == 1 and got["definition"]["instructions"] == "You review code."
        assert got["definition"]["files"]["rules/style.md"] == "Be short."
        listed = (await client.get("/v1/agents")).json()["agents"]
        assert listed[0]["id"] == "pr-reviewer" and listed[0]["version"] == 2 and listed[0]["archived"] is False
        # Stored as an Agno component config of a BobAgent
        row = client.app.state.bobos.agno_db.get_config("pr-reviewer")
        assert row["config"]["sdk"] == "bob-agent-sdk" and row["config"]["approval"] == "ask"
        bad = await client.post("/v1/agents/apply", json={"manifest": {"name": "x", "colour": "red"}, "instructions": "x"})
        assert bad.status_code == 422 and "colour" in bad.json()["error"]["message"]
        assert (await client.post("/v1/agents/pr-reviewer/archive")).json() == {"id": "pr-reviewer", "archived": True}
        assert (await client.get("/v1/agents")).json()["agents"][0]["archived"] is True
        await client.put("/v1/secrets/BOB_API_KEY", json={"value": "k" * 10})
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "agent_archived"
        r = (await client.post("/v1/agents/apply", json=changed)).json()
        assert r["action"] == "update" and r["version"] == 2 and r["changes"] == ["archived"]
        assert (await client.get("/v1/agents")).json()["agents"][0]["archived"] is False
        assert (await client.get("/v1/agents/nope")).status_code == 404


async def test_secrets(database_url):
    async with running_app(make_settings(database_url)) as client:
        r = await client.put("/v1/secrets/GIT_TOKEN", json={"value": "ghp_secretvalue"})
        assert r.status_code == 200 and set(r.json()) == {"name", "updated_at"}
        assert [s["name"] for s in (await client.get("/v1/secrets")).json()["secrets"]] == ["GIT_TOKEN"]
        assert "ghp_secretvalue" not in (await client.get("/v1/secrets")).text
        assert (await client.put("/v1/secrets/bad-name", json={"value": "x"})).status_code == 422
        assert (await client.delete("/v1/secrets/GIT_TOKEN")).status_code == 204
        assert (await client.delete("/v1/secrets/GIT_TOKEN")).status_code == 404
        # encrypted at rest
        with client.app.state.bobos.engine.connect() as conn:
            from sqlalchemy import text
            await client.put("/v1/secrets/X_KEY", json={"value": "plain-value-xyz"})
            raw = conn.execute(text("SELECT ciphertext FROM bobos.secrets")).scalar()
            assert b"plain-value-xyz" not in bytes(raw)


async def test_environments(database_url):
    async with running_app(make_settings(database_url)) as client:
        envs = (await client.get("/v1/environments")).json()["environments"]
        assert [e["name"] for e in envs] == ["default"] and envs[0]["image"] == "bobos-sandbox:test"
        r = (await client.post("/v1/environments/apply", json={
            "name": "py", "env": {"A": "1"}, "secrets": ["GIT_TOKEN"],
            "network": {"mode": "restricted", "allow": ["github.com"]}})).json()
        assert r["action"] == "create" and r["status"] == "ready" and r["image"] == "bobos-sandbox:test"
        assert any("resolved to IP addresses" in w for w in r["warnings"])  # native: enforced, with limits
        bad = await client.post("/v1/environments/apply", json={
            "name": "bad-net", "network": {"mode": "restricted", "allow": ["not a host!"]}})
        assert bad.status_code == 422 and "network" in bad.json()["error"]["message"]
        r = (await client.post("/v1/environments/apply", json={
            "name": "py", "env": {"A": "1"}, "secrets": ["GIT_TOKEN"],
            "network": {"mode": "restricted", "allow": ["github.com"]}})).json()
        assert r["action"] == "unchanged"
        got = (await client.get("/v1/environments/py")).json()
        assert got["network"]["mode"] == "restricted" and got["env"] == {"A": "1"}
        bad = await client.post("/v1/environments/apply", json={"name": "py", "pkgs": {}})
        assert bad.status_code == 422 and "pkgs" in bad.json()["error"]["message"]
        assert (await client.post("/v1/environments/default/archive")).status_code == 409
        assert (await client.post("/v1/environments/py/archive")).json()["archived"] is True
        await setup_agent(client)
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi", "environment": "py"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "environment_archived"


async def test_session_turns_events_result(database_url):
    async with running_app(make_settings(database_url)) as client:
        await client.post("/v1/agents/apply", json=AGENT)
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hello"})
        assert r.status_code == 409 and "bobos secrets set BOB_API_KEY" in r.json()["error"]["message"]
        await client.put("/v1/secrets/BOB_API_KEY", json={"value": "bob-key-123456"})
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hello",
                                                    "repository": {"url": "https://github.com/acme/x", "ref": "main"}})
        s = r.json()
        assert r.status_code == 200 and s["id"].startswith("sesn_") and s["agent_version"] == 1
        assert s["repository"] == {"url": "https://github.com/acme/x", "ref": "main", "push": "branches"}
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "end_turn" and s["turns"] == 1 and s["usage"]["total_cost"] == 0.01
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()
        assert types(events["events"]) == ["user.message", "session.state", "agent.message", "agent.plan",
                                           "agent.tool_call", "agent.tool_result", "agent.message",
                                           "turn.completed", "session.state"]
        assert [e["seq"] for e in events["events"]] == list(range(1, 10)) and events["last_seq"] == 9
        done = events["events"][-2]["data"]
        assert done["stop_reason"] == "end_turn" and done["workspace"]["changed_files"][0]["path"] == "fake-1.txt"
        assert events["events"][-1]["data"] == {"state": "idle", "reason": "end_turn"}
        # paging
        page = (await client.get(f"/v1/sessions/{s['id']}/events?after=3&limit=2")).json()
        assert [e["seq"] for e in page["events"]] == [4, 5]
        # second turn
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "again"})
        assert r.status_code == 200 and r.json()["state"] == "running"
        s = await wait_idle(client, s["id"])
        assert s["turns"] == 2
        result = (await client.get(f"/v1/sessions/{s['id']}/result")).json()
        assert result["answer"] == "Done with turn 2." and "fake-2.txt" in result["workspace"]["patch"]
        assert "patch" not in (await client.get(f"/v1/sessions/{s['id']}/result?patch=false")).json()["workspace"]
        listed = (await client.get("/v1/sessions?agent=pr-reviewer&state=idle")).json()["sessions"]
        assert [x["id"] for x in listed] == [s["id"]]
        # push is a control turn: no user.message, turns unchanged
        r = await client.post(f"/v1/sessions/{s['id']}/push")
        assert r.status_code == 200
        s = await wait_idle(client, s["id"])
        assert s["turns"] == 2
        # archive
        r = (await client.post(f"/v1/sessions/{s['id']}/archive")).json()
        assert r["state"] == "ended" and r["reason"] == "archived"
        assert (await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "x"})).status_code == 409
        for url in ("http://insecure/a.git", "git://insecure/a.git"):  # https only: a session may carry GIT_TOKEN
            assert (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x",
                                                            "repository": {"url": url}})).status_code == 422


async def test_busy_interrupt_and_failure(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW please"})).json()
        await asyncio.sleep(0.2)
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "more"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "session_busy"
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "interrupted"
        evts = types((await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"])
        assert "user.interrupt" in evts and evts[-1] == "session.state"
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "FAIL now"})
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "error"
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert evts[-2]["type"] == "session.error" and "failed" in evts[-2]["data"]["message"]


async def test_approvals(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        for decision in ("allow", "deny"):
            s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
            s = await wait_idle(client, s["id"], reason="awaiting_approval")
            assert s["state"] == "idle" and len(s["pending_approvals"]) == 1
            approval = s["pending_approvals"][0]
            assert approval["tool"] == "execute_command" and "approved" in approval["input"]["command"]
            r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "x"})
            assert r.status_code == 409
            r = await client.post(f"/v1/sessions/{s['id']}/approvals/{approval['id']}", json={"decision": decision})
            assert r.status_code == 200 and r.json()["pending_approvals"] == []
            s = await wait_idle(client, s["id"], reason="end_turn")
            evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
            seq = types(evts)
            assert seq.index("approval.requested") < seq.index("user.approval") < seq.index("turn.completed")
            assert {"state": "idle", "reason": "awaiting_approval"} in [e["data"] for e in evts if e["type"] == "session.state"]
            result = (await client.get(f"/v1/sessions/{s['id']}/result")).json()
            assert ("denied" in result["answer"]) == (decision == "deny")
            assert (await client.post(f"/v1/sessions/{s['id']}/approvals/{approval['id']}",
                                      json={"decision": "allow"})).status_code == 404


async def test_interrupt_while_awaiting_approval(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
        await wait_idle(client, s["id"], reason="awaiting_approval")
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        s = await wait_idle(client, s["id"], reason="interrupted")
        assert s["pending_approvals"] == []


async def test_redaction(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await client.put("/v1/secrets/EXTRA_SECRET", json={"value": "extra-secret-999"})
        agent = json.loads(json.dumps(AGENT))
        agent["manifest"]["secrets"] = ["EXTRA_SECRET"]
        await client.post("/v1/agents/apply", json=agent)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer",
                                                     "message": "ECHO_ENV and bob-key-123456"})).json()
        s = await wait_idle(client, s["id"])
        everything = (await client.get(f"/v1/sessions/{s['id']}/events")).text
        everything += (await client.get(f"/v1/sessions/{s['id']}/result")).text
        assert "bob-key-123456" not in everything and "extra-secret-999" not in everything
        assert "[secret:BOB_API_KEY]" in everything and "[secret:EXTRA_SECRET]" in everything
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x"})
        await client.delete("/v1/secrets/EXTRA_SECRET")
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x"})
        assert r.status_code == 409 and "EXTRA_SECRET" in r.json()["error"]["message"]


async def test_sse_stream_replays_and_follows(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=1)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "first"})).json()
        await wait_idle(client, s["id"])
        seen = []

        async def read():
            async with client.stream("GET", f"/v1/sessions/{s['id']}/events/stream?after=2") as response:
                assert response.headers["content-type"].startswith("text/event-stream")
                block = {}
                async for line in response.aiter_lines():
                    if line.startswith("id: "):
                        block["id"] = int(line[4:])
                    elif line.startswith("event: "):
                        block["event"] = line[7:]
                    elif line.startswith("data: "):
                        block["data"] = json.loads(line[6:])
                    elif line == "" and block:
                        seen.append(block)
                        block = {}
                        if seen[-1]["event"] == "session.state" and seen[-1]["data"]["data"]["state"] == "ended":
                            return

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.3)
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "SLOW second"})
        await wait_idle(client, s["id"], timeout=15)
        await client.post(f"/v1/sessions/{s['id']}/archive")
        await asyncio.wait_for(reader, 10)
        stored = [b["id"] for b in seen if "id" in b]
        assert stored == list(range(3, stored[-1] + 1))  # replay from after=2, then live, no gaps
        assert any(b["event"] == "agent.message_delta" and "id" not in b for b in seen)
        assert seen[-1]["data"]["data"] == {"state": "ended", "reason": "archived"}
        names = [(b["event"], b["data"]["data"].get("text")) for b in seen]
        final = ("agent.message", "Done with turn 2.")
        assert names.index(("agent.message_delta", "Done with turn 2.")) < names.index(final)


async def test_restart_moves_live_turn_to_error(database_url):
    settings = make_settings(database_url)
    async with running_app(settings, runner=FakeRunner(slow_seconds=30)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
    # the server stopped during the turn; the fake runner cannot reattach
    async with running_app(settings, runner=FakeRunner()) as client:
        s = (await client.get(f"/v1/sessions/{s['id']}")).json()
        assert s["state"] == "idle" and s["reason"] == "error"
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert evts[-2]["type"] == "session.error" and "restart" in evts[-2]["data"]["message"]
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "go on"})
        assert r.status_code == 200
        assert (await wait_idle(client, s["id"]))["reason"] == "end_turn"


@pytest.mark.parametrize("body", [{}, {"agent": "pr-reviewer"}, {"agent": "pr-reviewer", "message": "x", "agent_version": 9},
                                  {"agent": "pr-reviewer", "message": "x", "repository": {"url": "https://x/y", "branch": "m"}}])
async def test_session_create_validation(database_url, body):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        r = await client.post("/v1/sessions", json=body)
        assert r.status_code in (404, 422) and "error" in r.json()


async def test_restricted_warning_on_agno_backend(database_url):
    async with running_app(make_settings(database_url, sandbox_backend="agno")) as client:
        r = (await client.post("/v1/environments/apply", json={
            "name": "py", "network": {"mode": "restricted", "allow": ["github.com"]}})).json()
        assert any("not enforced" in w for w in r["warnings"])


async def test_websocket_connections_are_refused():
    from bobos_server.api import BearerAuth

    sent = []

    async def app(scope, receive, send):  # pragma: no cover - must not be reached
        raise AssertionError("the app was reached")

    async def send(message):
        sent.append(message)

    await BearerAuth(app, "t")({"type": "websocket", "path": "/workflows/ws", "headers": []}, None, send)
    assert sent == [{"type": "websocket.close", "code": 1008}]


async def test_health_status_is_ok_with_database_error(database_url):
    async with running_app(make_settings(database_url)) as client:
        state = client.app.state.bobos

        class Broken:
            def connect(self):
                raise RuntimeError("down")

        real, state.engine = state.engine, Broken()
        try:
            health = (await client.get("/v1/health")).json()
        finally:
            state.engine = real
        assert health["status"] == "ok" and health["database"] == "error"


async def test_git_token_goes_to_the_git_proxy_and_never_into_the_sandbox(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        await client.put("/v1/secrets/GIT_TOKEN", json={"value": "ghp_gittokenvalue1"})
        with_repo = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "ECHO_ENV",
                                                             "repository": {"url": "https://github.com/acme/x"}})).json()
        without = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "ECHO_ENV"})).json()
        for s in (with_repo, without):
            await wait_idle(client, s["id"])
        out = lambda sid: [e["data"]["output"] for e in client_events[sid] if e["type"] == "agent.tool_result"][0]
        client_events = {sid: (await client.get(f"/v1/sessions/{sid}/events")).json()["events"]
                         for sid in (with_repo["id"], without["id"])}
        assert "GIT_TOKEN" not in out(with_repo["id"]) and "GIT_TOKEN" not in out(without["id"])
        assert "ghp_gittokenvalue1" not in json.dumps(client_events)
        first, second = runner.requests
        assert "GIT_TOKEN" not in first.env and second.git is None
        assert first.git == {"url": "https://github.com/acme/x", "push": "branches", "token": "ghp_gittokenvalue1",
                             "username": None, "insecure": False}
        assert first.metadata["bobos"]["repository"] == {"url": "https://github.com/acme/x", "push": "branches"}
        # A rotated token applies at the next turn.
        await client.put("/v1/secrets/GIT_TOKEN", json={"value": "ghp_gittokenvalue2"})
        await client.post(f"/v1/sessions/{with_repo['id']}/messages", json={"message": "again"})
        await wait_idle(client, with_repo["id"])
        assert runner.requests[-1].git["token"] == "ghp_gittokenvalue2"


async def test_repository_push_rule(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        start = lambda repo: client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x", "repository": repo})
        bad = await start({"url": "https://github.com/acme/x", "push": "everything"})
        assert bad.status_code == 422 and "branches, session, all, off" in bad.json()["error"]["message"]
        default = (await start({"url": "https://github.com/acme/x"})).json()
        assert default["repository"] == {"url": "https://github.com/acme/x", "push": "branches"}
        read_only = (await start({"url": "https://github.com/acme/x", "ref": "main", "push": "off"})).json()
        assert read_only["repository"] == {"url": "https://github.com/acme/x", "ref": "main", "push": "off"}
        await wait_idle(client, read_only["id"])
        refused = await client.post(f"/v1/sessions/{read_only['id']}/push")
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "push_not_allowed"


async def test_split_secret_never_reaches_the_stream_and_input_is_redacted(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)  # BOB_API_KEY = bob-key-123456
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "first"})).json()
        await wait_idle(client, s["id"])
        deltas = []

        async def read():
            async with client.stream("GET", f"/v1/sessions/{s['id']}/events/stream?after=0") as response:
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        if event["type"] == "agent.message_delta":
                            deltas.append(event["data"]["text"])
                        if event["type"] == "session.state" and event["data"]["state"] == "ended":
                            return

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.3)
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "SPLIT_SECRET and bob-key-123456"})
        await wait_idle(client, s["id"])
        await client.post(f"/v1/sessions/{s['id']}/archive")
        await asyncio.wait_for(reader, 10)
        streamed = "".join(deltas)
        assert "key=[secret:BOB_API_KEY] end." in streamed
        assert "bob-key" not in streamed and "123456" not in streamed
        assert runner.inputs[-1] == "SPLIT_SECRET and [secret:BOB_API_KEY]"  # what Agno stores as run input


async def test_push_and_interrupt_keep_the_session_cost(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one",
                                                     "repository": {"url": "https://github.com/acme/x"}})).json()
        s = await wait_idle(client, s["id"])
        assert s["usage"]["total_cost"] == 0.01
        await client.post(f"/v1/sessions/{s['id']}/push")
        s = await wait_idle(client, s["id"])
        assert s["usage"]["total_cost"] == 0.01
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "SLOW"})
        await asyncio.sleep(0.3)
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "interrupted" and s["usage"]["total_cost"] >= 0.01


async def test_archive_during_a_turn_ends_the_log(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
        r = (await client.post(f"/v1/sessions/{s['id']}/archive")).json()
        assert r["state"] == "ended"
        await asyncio.sleep(0.5)
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert evts[-1]["type"] == "session.state" and evts[-1]["data"] == {"state": "ended", "reason": "archived"}
        assert "turn.completed" in types(evts)
        assert (await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "x"})).status_code == 409


async def test_concurrent_applies_make_one_version(database_url):
    async with running_app(make_settings(database_url)) as client:
        await client.post("/v1/agents/apply", json=AGENT)
        changed = json.loads(json.dumps(AGENT))
        changed["instructions"] = "Changed."
        results = await asyncio.gather(*[client.post("/v1/agents/apply", json=changed) for _ in range(4)])
        versions = sorted(r.json()["version"] for r in results)
        assert versions == [2, 2, 2, 2]
        assert sorted(r.json()["action"] for r in results) == ["unchanged"] * 3 + ["update"]
        assert len((await client.get("/v1/agents/pr-reviewer/versions")).json()["versions"]) == 2


async def test_interrupt_after_the_turn_ended_logs_nothing(database_url):
    from bobos_server.runner import TurnRequest

    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        s = await wait_idle(client, s["id"])
        manager = client.app.state.bobos.sessions
        assert manager._redactors == {} and manager._streams == {}  # released after the turn
        # A stale request, as if the interrupt raced the end of the turn.
        stale = TurnRequest(session_id=s["id"], run_id="old-run", agent_id="pr-reviewer", agent_version=1,
                            definition={}, image="x", env={}, input="", metadata={})
        manager._requests[s["id"]] = stale
        with_db = client.app.state.bobos.sessions.store
        await manager._append(s["id"], [], {"run_id": "other-run"})  # the turn moved on
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        assert "user.interrupt" not in types((await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"])
        del with_db


async def test_environment_build_that_raises_fails_and_a_lost_build_restarts(database_url, monkeypatch):
    from bobos_server import environments as envmod

    async def boom(*args, **kwargs):
        raise OSError("engine socket gone")

    async def missing(*args, **kwargs):
        return False

    monkeypatch.setattr(envmod.eng, "run", boom)
    monkeypatch.setattr(envmod.eng, "image_exists", missing)
    async with running_app(make_settings(database_url)) as client:
        spec = {"name": "pkg", "packages": {"apt": ["jq"]}}
        assert (await client.post("/v1/environments/apply", json=spec)).json()["status"] == "building"
        await client.app.state.bobos.environments.wait_builds()
        got = (await client.get("/v1/environments/pkg")).json()
        assert got["status"] == "failed" and "engine socket gone" in got["build_log"]
        # A row left `building` with no live build (for example after a crash) is built again.
        from sqlalchemy import update
        from bobos_server import db as tables
        with client.app.state.bobos.engine.begin() as conn:
            conn.execute(update(tables.environments).where(tables.environments.c.name == "pkg").values(status="building"))
        r = (await client.post("/v1/environments/apply", json=spec)).json()
        assert r["action"] != "unchanged" and r["status"] == "building"
        await client.app.state.bobos.environments.wait_builds()


async def test_approval_with_a_long_base64_tool_call_id(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL LONG_ID"})).json()
        s = await wait_idle(client, s["id"], reason="awaiting_approval")
        approval = s["pending_approvals"][0]
        assert approval["id"].startswith("apr_") and len(approval["id"]) == 20
        assert "/" in approval["tool_call_id"] and approval["tool_call_id"].endswith("==")
        r = await client.post(f"/v1/sessions/{s['id']}/approvals/{approval['id']}", json={"decision": "allow"})
        assert r.status_code == 200, r.text
        s = await wait_idle(client, s["id"], reason="end_turn")
        evts = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        requested = [e["data"] for e in evts if e["type"] == "approval.requested"][0]
        answered = [e["data"] for e in evts if e["type"] == "user.approval"][0]
        assert requested["approval_id"] == answered["approval_id"] == approval["id"]
        assert requested["tool_call_id"] == answered["tool_call_id"] == approval["tool_call_id"]


async def _joined(client, sid):
    """The `stream.joined` event of a new stream on a session. The session is archived to end
    the stream (closing an ASGI stream from the client side does not end the server generator)."""
    found = []

    async def read():
        async with client.stream("GET", f"/v1/sessions/{sid}/events/stream?after=0") as response:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    if event["type"] == "stream.joined":
                        found.append(event)
                    if event["type"] == "session.state" and event["data"]["state"] == "ended":
                        return

    reader = asyncio.create_task(read())
    for _ in range(100):
        if found:
            break
        await asyncio.sleep(0.05)
    await client.post(f"/v1/sessions/{sid}/archive")
    await asyncio.wait_for(reader, 15)
    assert found, "no stream.joined event"
    return found[0]


async def test_stream_says_when_it_joins_in_the_middle_of_a_message(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=5)) as client:
        await setup_agent(client)
        start = lambda m: client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": m})
        # PAUSE_TEXT: Bob has written the first chunk of a message and waits.
        s = (await start("PAUSE_TEXT")).json()
        await asyncio.sleep(0.5)
        joined = await _joined(client, s["id"])
        assert joined["data"] == {"mid_message": True} and "seq" not in joined
        # SLOW: Bob waits after a tool call, between two messages.
        s = (await start("SLOW")).json()
        await asyncio.sleep(0.5)
        assert (await _joined(client, s["id"]))["data"] == {"mid_message": False}
        # An idle session.
        s = (await start("hello")).json()
        await wait_idle(client, s["id"])
        assert (await _joined(client, s["id"]))["data"] == {"mid_message": False}


# -- delete a session -------------------------------------------------------------------


def _rows(client, sid):
    """(events, sessions) rows of the session, read straight from the database."""
    from sqlalchemy import text

    with client.app.state.bobos.engine.connect() as conn:
        events = conn.execute(text("SELECT count(*) FROM bobos.events WHERE session_id = :s"), {"s": sid}).scalar()
        sessions = conn.execute(text("SELECT count(*) FROM bobos.sessions WHERE id = :s"), {"s": sid}).scalar()
    return events, sessions


async def _gone(client, sid):
    for path in ("", "/events", "/result"):
        assert (await client.get(f"/v1/sessions/{sid}{path}")).status_code == 404
    assert _rows(client, sid) == (0, 0)


async def test_delete_removes_an_idle_a_running_and_an_archived_session(database_url):
    runner = FakeRunner(slow_seconds=20)
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        idle = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, idle["id"])
        archived = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, archived["id"])
        assert (await client.post(f"/v1/sessions/{archived['id']}/archive")).json()["state"] == "ended"
        running = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
        assert (await client.get("/v1/usage")).json()["totals"]["sessions"] == 3

        for s in (idle, archived, running):
            r = await client.delete(f"/v1/sessions/{s['id']}")
            assert r.status_code == 204, r.text
            await _gone(client, s["id"])
            assert (await client.delete(f"/v1/sessions/{s['id']}")).status_code == 404
        assert runner.deleted == [idle["id"], archived["id"], running["id"]]
        assert running["id"] in runner.archived  # the running session was archived first
        manager = client.app.state.bobos.sessions
        assert not any(sid in state for sid in (idle["id"], running["id"])
                       for state in (manager._tasks, manager._requests, manager._redactors))
        # Deleted sessions keep their usage.
        assert (await client.get("/v1/usage")).json()["totals"]["sessions"] == 3


async def test_a_follower_of_a_deleted_session_sees_it_end(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        seen = []

        async def follow():
            async with client.stream("GET", f"/v1/sessions/{s['id']}/events/stream") as r:
                async for line in r.aiter_lines():
                    if line.startswith("event: "):
                        seen.append(line.removeprefix("event: "))

        task = asyncio.create_task(follow())
        await asyncio.sleep(0.5)
        assert (await client.delete(f"/v1/sessions/{s['id']}")).status_code == 204
        await asyncio.wait_for(task, 10)  # the stream closes instead of hanging
        assert seen[-1] == "session.state"


async def test_a_failed_sandbox_cleanup_keeps_the_session_archived(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, s["id"])
        runner.fail_delete = True
        r = await client.delete(f"/v1/sessions/{s['id']}")
        assert r.status_code == 500 and r.json()["error"]["code"] == "delete_failed", r.text
        assert "the engine is not reachable" in r.json()["error"]["message"]
        kept = (await client.get(f"/v1/sessions/{s['id']}")).json()
        assert (kept["state"], kept["reason"]) == ("ended", "archived")
        assert _rows(client, s["id"])[0] > 0
        runner.fail_delete = False
        assert (await client.delete(f"/v1/sessions/{s['id']}")).status_code == 204
        await _gone(client, s["id"])


async def test_delete_removes_the_sessions_agno_data(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, s["id"])
        agno_db = client.app.state.bobos.agno_db
        calls = []
        original = agno_db.delete_session

        def spy(session_id, *args, **kwargs):
            calls.append(session_id)
            return original(session_id, *args, **kwargs)

        agno_db.delete_session = spy
        assert (await client.delete(f"/v1/sessions/{s['id']}")).status_code == 204
        assert calls == [s["id"]]


async def test_a_delete_leaves_the_usage_report_unchanged(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        ids = []
        for message in ("one", "two"):
            s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": message})).json()
            await wait_idle(client, s["id"])
            ids.append(s["id"])
        await client.post(f"/v1/sessions/{ids[0]}/messages", json={"message": "again"})
        await wait_idle(client, ids[0])
        before = (await client.get("/v1/usage")).json()
        assert before["totals"]["sessions"] == 2 and before["totals"]["turns"] == 3 and before["totals"]["cost"] > 0
        for sid in ids:
            assert (await client.delete(f"/v1/sessions/{sid}")).status_code == 204
            assert (await client.get("/v1/usage")).json() == before
        assert (await client.get("/v1/usage?agent=pr-reviewer")).json()["totals"] == before["totals"]
        assert (await client.get("/v1/usage?agent=other")).json()["totals"] == {"sessions": 0, "turns": 0, "cost": 0}
        # Nothing of the content is kept: only counts by project, agent, member and day.
        from sqlalchemy import text

        with client.app.state.bobos.engine.connect() as conn:
            rows = conn.execute(text("SELECT * FROM bobos.deleted_usage")).mappings().all()
        assert {tuple(sorted(r.keys())) for r in rows} == {("agent", "cost", "day", "member", "project", "sessions", "turns")}
        assert sum(r["sessions"] for r in rows) == 2 and sum(r["turns"] for r in rows) == 3


# -- text and events the database refuses (issue #47) ----------------------------------------------


def _refuse(client, event_type):
    """Make the database refuse every new event of one type, as it refuses an event it cannot store."""
    from sqlalchemy import text

    name = "refuse_" + event_type.replace(".", "_")
    with client.app.state.bobos.engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE bobos.events ADD CONSTRAINT {name} CHECK (type <> '{event_type}') NOT VALID"))


async def test_a_nul_in_a_turn_is_stored_and_streamed_as_a_replacement_character(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "first"})).json()
        await wait_idle(client, s["id"])
        streamed = []

        async def read():
            async with client.stream("GET", f"/v1/sessions/{s['id']}/events/stream?after=0") as response:
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        streamed.append(json.loads(line[6:]))
                        if streamed[-1]["type"] == "session.state" and streamed[-1]["data"]["state"] == "ended":
                            return

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.3)
        # NUL: the tool call, its result and the answer hold NUL characters, also in a key.
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "NUL\x00 please"})
        assert r.status_code == 200
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "end_turn" and s["turns"] == 2 and s["usage"]["total_cost"] == 0.02
        await client.post(f"/v1/sessions/{s['id']}/archive")
        await asyncio.wait_for(reader, 10)
        page = await client.get(f"/v1/sessions/{s['id']}/events")
        assert "\\u0000" not in page.text
        events = page.json()["events"]
        second = events[[e["type"] for e in events].index("user.message", 1):]
        data = {e["type"]: e["data"] for e in second}
        assert data["user.message"]["text"] == "NUL\ufffd please"
        assert data["agent.tool_call"]["input"] == {"command": "printf 'a\\0b'", "arg\ufffd": "x\ufffd"}
        assert data["agent.tool_result"]["output"] == "a\ufffdb"
        assert data["agent.message"]["text"] == "Done with turn 2.\ufffd"
        assert (await client.get(f"/v1/sessions/{s['id']}/result")).json()["answer"] == "Done with turn 2.\ufffd"
        # The stream carries what is stored, and its deltas carry the same text.
        stored = {e["seq"]: (e["type"], e["data"]) for e in events}
        live = [(e["seq"], e["type"], e["data"]) for e in streamed if "seq" in e]
        assert live and all(stored[seq] == (kind, d) for seq, kind, d in live)
        deltas = "".join(e["data"]["text"] for e in streamed if e["type"] == "agent.message_delta")
        assert "Done with turn 2.\ufffd" in deltas and "\x00" not in deltas


async def test_an_event_the_database_refuses_is_left_out_and_the_turn_goes_on(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        _refuse(client, "agent.tool_result")
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hello"})).json()
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "end_turn" and s["turns"] == 1 and s["usage"]["total_cost"] == 0.01
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert "agent.tool_result" not in types(events) and "session.error" not in types(events)
        done = [e["data"] for e in events if e["type"] == "turn.completed"][0]
        assert done["stop_reason"] == "end_turn" and done["usage"]["cost"] == 0.01
        assert any("agent.tool_result" in w and "could not store" in w for w in done["warnings"])
        assert (await client.get(f"/v1/sessions/{s['id']}/result")).json()["answer"] == "Done with turn 1."
        # The session takes the next turn.
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "again"})
        assert (await wait_idle(client, s["id"]))["turns"] == 2


async def test_when_the_end_of_a_turn_is_refused_its_usage_and_state_are_still_stored(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        _refuse(client, "turn.completed")
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hello"})).json()
        s = await wait_idle(client, s["id"])
        assert s["state"] == "idle" and s["reason"] == "error"
        assert s["turns"] == 1 and s["usage"]["total_cost"] == 0.01
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert types(events)[-2:] == ["session.error", "session.state"]
        assert "could not store the end of this turn" in events[-2]["data"]["message"]
        assert events[-1]["data"] == {"state": "idle", "reason": "error"}


# -- a stale run after a failure on the server (issue #48) -----------------------------------------


async def test_a_turn_that_fails_on_the_server_ends_its_run_and_the_next_message_works(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        _refuse(client, "approval.requested")  # the turn fails in the server, while the run waits
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "error"
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        assert "IntegrityError" in [e for e in events if e["type"] == "session.error"][-1]["data"]["message"]
        # The run was cancelled and read to its end: the runner holds nothing.
        assert runner.in_flight == {} and runner._live == {}
        r = await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "go on"})
        assert r.status_code == 200
        assert (await wait_idle(client, s["id"]))["reason"] == "end_turn"


async def test_a_new_message_clears_a_stale_run_and_starts_the_turn(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, s["id"])
        runner.in_flight[s["id"]] = "stale-run"  # as a failed turn of an older server leaves it
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "two"})
        s = await wait_idle(client, s["id"])
        assert s["reason"] == "end_turn" and s["turns"] == 2 and runner.in_flight == {}
        assert "session.error" not in types((await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"])


async def test_interrupt_and_sandbox_stop_clear_a_stale_run_of_an_idle_session(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, s["id"])
        r = await client.post(f"/v1/sandboxes/{s['id']}/stop")
        assert r.status_code == 409 and r.json()["error"]["code"] == "no_sandbox"
        runner.in_flight[s["id"]] = "stale-run"
        r = await client.post(f"/v1/sessions/{s['id']}/interrupt")
        assert r.status_code == 200 and r.json()["reason"] == "end_turn" and runner.in_flight == {}
        runner.in_flight[s["id"]] = "stale-run"
        r = await client.post(f"/v1/sandboxes/{s['id']}/stop")
        assert r.status_code == 200 and runner.in_flight == {}
        assert "user.interrupt" not in types((await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"])


async def test_interrupt_and_sandbox_stop_of_an_idle_session_of_an_archived_agent(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, s["id"])
        assert (await client.post("/v1/agents/pr-reviewer/archive")).status_code == 200
        r = await client.post(f"/v1/sessions/{s['id']}/interrupt")
        assert r.status_code == 200 and r.json()["reason"] == "end_turn"
        r = await client.post(f"/v1/sandboxes/{s['id']}/stop")
        assert r.status_code == 409 and r.json()["error"]["code"] == "no_sandbox"
        await client.post(f"/v1/sessions/{s['id']}/archive")
        assert (await client.post(f"/v1/sessions/{s['id']}/interrupt")).status_code == 200


async def test_clear_stale_run_leaves_a_live_turn_alone(database_url):
    runner = FakeRunner(slow_seconds=5)
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
        manager = client.app.state.bobos.sessions
        assert await manager.clear_stale_run(s["id"]) == [] and s["id"] in runner.in_flight
        await client.post(f"/v1/sessions/{s['id']}/interrupt")
        assert (await wait_idle(client, s["id"]))["reason"] == "interrupted"
        assert runner.in_flight == {}


async def test_subagent_events_are_stored_linked_redacted_and_never_the_answer(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SUBAGENT"})).json()
        s = await wait_idle(client, s["id"])
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).json()["events"]
        spawn = next(e for e in events if e["type"] == "agent.tool_call" and e["data"]["tool"] == "spawn_subagent")
        linked = [e for e in events if "subagent" in e["data"]]
        assert [e["type"] for e in linked] == ["agent.tool_call", "agent.tool_result", "agent.message", "subagent.completed"]
        for e in linked:
            assert e["data"]["subagent"]["call_id"] == spawn["data"]["tool_call_id"]
            assert e["data"]["subagent"]["name"] == "helper"
        everything = json.dumps(events) + (await client.get(f"/v1/sessions/{s['id']}/result")).text
        assert "bob-key-123456" not in everything and "[secret:BOB_API_KEY]" in linked[1]["data"]["output"]
        result = (await client.get(f"/v1/sessions/{s['id']}/result")).json()
        assert result["answer"].startswith("Done with turn 1") and "The key is" not in result["answer"]
