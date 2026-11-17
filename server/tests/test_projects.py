"""Projects, members and admins (docs/PROJECTS.md): who a call is from, the roles, the isolation
of projects on every route, member secrets, and schema versions 3 and 9. Postgres and the fake runner."""

from __future__ import annotations

import asyncio
import hashlib
import json

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text

from bobos_server import db, migrations
from bobos_server.admin import main as admin
from bobos_server.runner import FakeRunner, TurnRequest
from conftest import TOKEN, make_settings, running_app
from test_api import AGENT, setup_agent, wait_idle


def as_key(client, token: str, project: str | None = None) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"}
    if project:
        headers["X-Bobos-Project"] = project
    return httpx.AsyncClient(transport=client._transport, base_url="http://test", headers=headers, timeout=60)


async def make_project(client, name: str = "payments"):
    """A project with a member `dana`, and an admin `ada` (an admin key of the installation) who
    works in it: (installation client, ada, dana, ada key, dana key). The clients of the
    installation key and of ada send `X-Bobos-Project: <name>`."""
    assert (await client.post("/v1/projects", json={"name": name})).status_code == 200
    inst = as_key(client, TOKEN, name)
    ada = (await client.post("/v1/admins", json={"name": "ada"})).json()
    dana = (await inst.post("/v1/keys", json={"name": "dana", "role": "member"})).json()
    return inst, as_key(client, ada["token"], name), as_key(client, dana["token"]), ada, dana


def error(response, status: int, code: str) -> str:
    assert response.status_code == status, (response.status_code, response.text)
    assert response.json()["error"]["code"] == code, response.text
    return response.json()["error"]["message"]


# -- who a call is from ----------------------------------------------------------------


async def test_identity_of_the_installation_key_of_admin_keys_and_of_project_keys(database_url):
    async with running_app(make_settings(database_url)) as client:
        assert (await client.get("/v1/me")).json() == {
            "project": "default", "role": "admin", "member": {"id": "installation", "name": "installation"},
            "installation": True, "scope": "installation"}
        error(await as_key(client, TOKEN, "nope").get("/v1/me"), 404, "project_not_found")
        inst, ada, dana, ada_key, dana_key = await make_project(client)
        assert (await inst.get("/v1/me")).json()["project"] == "payments"
        me = (await dana.get("/v1/me")).json()
        assert me == {"project": "payments", "role": "member", "member": {"id": dana_key["id"], "name": "dana"},
                      "installation": False, "scope": "project"}
        # An admin key: role admin in the project of the header, else in default.
        assert (await ada.get("/v1/me")).json() == {
            "project": "payments", "role": "admin", "member": {"id": ada_key["id"], "name": "ada"},
            "installation": False, "scope": "installation"}
        assert (await as_key(client, ada_key["token"]).get("/v1/me")).json()["project"] == "default"
        error(await as_key(client, ada_key["token"], "nope").get("/v1/me"), 404, "project_not_found")
        assert ada_key["id"].startswith("adm_") and len(ada_key["id"]) == 16 and ada_key["role"] == "admin"
        assert ada_key["token"].startswith("bobos_") and ada_key["prefix"] == ada_key["token"][:12]
        assert dana_key["id"].startswith("key_") and len(dana_key["id"]) == 16
        assert dana_key["token"].startswith("bobos_") and dana_key["prefix"] == dana_key["token"][:12]
        # The header of a project key must name its own project.
        error(await as_key(client, dana_key["token"], "default").get("/v1/me"), 403, "wrong_project")
        assert (await as_key(client, dana_key["token"], "payments").get("/v1/me")).status_code == 200
        error(await as_key(client, "bobos_" + "x" * 43).get("/v1/me"), 401, "unauthorized")
        # Only the hash is stored, and the token is never returned again.
        with client.app.state.bobos.engine.connect() as conn:
            stored = conn.execute(text("SELECT * FROM bobos.api_keys")).mappings().all()
            stored_admins = conn.execute(text("SELECT * FROM bobos.admin_keys")).mappings().all()
        assert dana_key["token"] not in json.dumps([dict(r) for r in stored], default=str)
        assert hashlib.sha256(dana_key["token"].encode()).hexdigest() in [r["token_hash"] for r in stored]
        assert ada_key["token"] not in json.dumps([dict(r) for r in stored_admins], default=str)
        assert hashlib.sha256(ada_key["token"].encode()).hexdigest() in [r["token_hash"] for r in stored_admins]
        listed = (await ada.get("/v1/keys")).text + (await ada.get("/v1/admins")).text
        assert dana_key["token"] not in listed and ada_key["token"] not in listed and '"token"' not in listed
        # A project key is a member, whatever its stored role says.
        with client.app.state.bobos.engine.begin() as conn:
            conn.execute(text("UPDATE bobos.api_keys SET role = 'admin'"))
        assert (await dana.get("/v1/me")).json()["role"] == "member"
        error(await as_key(client, dana_key["token"], "default").get("/v1/me"), 403, "wrong_project")


async def test_last_used_at_is_written_at_most_once_a_minute(database_url):
    async with running_app(make_settings(database_url)) as client:
        inst, ada, dana, _, dana_key = await make_project(client)
        assert [k["last_used_at"] for k in (await inst.get("/v1/keys")).json()["keys"]] == [None]
        assert [k["last_used_at"] for k in (await inst.get("/v1/admins")).json()["admins"]] == [None]
        await ada.get("/v1/me")
        assert (await inst.get("/v1/admins")).json()["admins"][0]["last_used_at"] is not None
        await dana.get("/v1/me")
        first = {k["name"]: k["last_used_at"] for k in (await inst.get("/v1/keys")).json()["keys"]}["dana"]
        assert first is not None
        await dana.get("/v1/me")
        again = {k["name"]: k["last_used_at"] for k in (await inst.get("/v1/keys")).json()["keys"]}["dana"]
        assert again == first


async def test_revoked_keys_and_keys_of_archived_projects_stop_at_once(database_url):
    async with running_app(make_settings(database_url)) as client:
        inst, ada, dana, ada_key, dana_key = await make_project(client)
        assert (await ada.delete(f"/v1/keys/{dana_key['id']}")).status_code == 204
        error(await dana.get("/v1/me"), 401, "unauthorized")
        assert (await ada.delete(f"/v1/keys/{dana_key['id']}")).status_code == 204  # again: still revoked
        error(await ada.delete("/v1/keys/key_000000000000"), 404, "not_found")
        keys = (await ada.get("/v1/keys")).json()["keys"]
        assert [(k["name"], k["revoked_at"] is None) for k in keys] == [("dana", False)]
        # A revoked name can be used again.
        new_dana = (await ada.post("/v1/keys", json={"name": "dana", "role": "member"})).json()
        assert (await client.get("/v1/projects/payments")).json()["members"] == 1
        archived = (await client.post("/v1/projects/payments/archive")).json()
        assert archived["archived"] is True and archived["name"] == "payments"
        assert archived["members"] == 0  # its keys do not work any more
        error(await as_key(client, new_dana["token"]).get("/v1/me"), 401, "unauthorized")
        # An admin works in other projects, but not in an archived one.
        error(await ada.get("/v1/me"), 404, "project_not_found")
        assert (await as_key(client, ada_key["token"]).get("/v1/me")).status_code == 200
        error(await inst.get("/v1/me"), 404, "project_not_found")
        # The data stays.
        with client.app.state.bobos.engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM bobos.api_keys WHERE project = 'payments'")).scalar() == 2


async def test_agentos_routes_are_for_admins_only(database_url):
    async with running_app(make_settings(database_url)) as client:
        _, ada, dana, _, _ = await make_project(client)
        assert (await client.get("/agents")).status_code == 200
        assert (await ada.get("/agents")).status_code == 200
        for path in ("/agents", "/components", "/config", "/info", "/agents/x"):
            assert (await dana.get(path)).status_code == 404, path
        for path in ("/health", "/openapi.json", "/docs"):
            assert (await dana.get(path)).status_code == 200, path


# -- the projects and keys APIs -----------------------------------------------------------------


async def test_projects_api(database_url):
    async with running_app(make_settings(database_url)) as client:
        for bad in ("Bad", "a--b", "-a", "a-", "a" * 41, "a.b", "", 7):
            error(await client.post("/v1/projects", json={"name": bad}), 422, "invalid_name")
        r = (await client.post("/v1/projects", json={"name": "a" * 40, "description": "Long"})).json()
        assert set(r) == {"name", "description", "archived", "created_at", "members"} and r["members"] == 0
        error(await client.post("/v1/projects", json={"name": "a" * 40}), 409, "project_exists")
        inst, ada, dana, _, _ = await make_project(client)
        assert [p["name"] for p in (await client.get("/v1/projects")).json()["projects"]] == [
            "a" * 40, "default", "payments"]
        assert [p["name"] for p in (await dana.get("/v1/projects")).json()["projects"]] == ["payments"]
        assert (await dana.get("/v1/projects/payments")).json()["members"] == 1
        error(await dana.get("/v1/projects/default"), 404, "project_not_found")
        error(await client.get("/v1/projects/nope"), 404, "project_not_found")
        assert error(await dana.post("/v1/projects", json={"name": "x"}), 403, "forbidden") == (
            "Only an admin can create projects; dana is a member of project payments")
        error(await dana.post("/v1/projects/payments/archive"), 403, "forbidden")
        # An admin key manages projects as the installation key does.
        assert (await ada.post("/v1/projects", json={"name": "x"})).status_code == 200
        assert len((await ada.get("/v1/projects")).json()["projects"]) == 4
        assert (await ada.get("/v1/projects/default")).status_code == 200
        assert (await ada.post("/v1/projects/x/archive")).json()["archived"] is True
        error(await client.post("/v1/projects/default/archive"), 409, "default_project")
        error(await client.post("/v1/projects/nope/archive"), 404, "project_not_found")
        # Every project has its default environment.
        assert [e["name"] for e in (await dana.get("/v1/environments")).json()["environments"]] == ["default"]


async def test_a_busy_project_cannot_be_archived(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        inst, ada, dana, _, _ = await make_project(client)
        await setup_agent(inst)
        s = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        error(await client.post("/v1/projects/payments/archive"), 409, "project_busy")
        await ada.post(f"/v1/sessions/{s['id']}/interrupt")
        await wait_idle(dana, s["id"])
        assert (await client.post("/v1/projects/payments/archive")).status_code == 200


async def test_keys_api_rules(database_url):
    async with running_app(make_settings(database_url)) as client:
        inst, ada, dana, _, _ = await make_project(client)
        for name in ("installation", "bobos", "Installation", "", "a b", "x" * 41, "a/b"):
            error(await ada.post("/v1/keys", json={"name": name, "role": "member"}), 422, "invalid_name")
        error(await ada.post("/v1/keys", json={"name": "eve", "role": "owner"}), 422, "invalid_request")
        # A project key is always a member: an admin is a key of the installation.
        for who in (ada, inst):
            message = error(await who.post("/v1/keys", json={"name": "eve", "role": "admin"}), 422, "invalid_request")
            assert "bobos admins create" in message
        error(await ada.post("/v1/keys", json={"name": "dana", "role": "member"}), 409, "key_exists")
        eve = (await ada.post("/v1/keys", json={"name": "eve.2_x-y"})).json()
        assert eve["role"] == "member" and set(eve) == {"id", "name", "role", "prefix", "created_at", "last_used_at",
                                                        "revoked_at", "token"}
        for call in (dana.get("/v1/keys"), dana.post("/v1/keys", json={"name": "z", "role": "member"}),
                     dana.delete(f"/v1/keys/{eve['id']}")):
            message = error(await call, 403, "forbidden")
            assert message.startswith("Only an admin can") and "dana is a member of project payments" in message
        # A default key is not visible or revocable from payments.
        bob = (await client.post("/v1/keys", json={"name": "bob", "role": "member"})).json()
        assert bob["id"] not in (await ada.get("/v1/keys")).text
        error(await ada.delete(f"/v1/keys/{bob['id']}"), 404, "not_found")
        assert [k["name"] for k in (await client.get("/v1/keys")).json()["keys"]] == ["bob"]


async def test_admins_api_rules(database_url):
    async with running_app(make_settings(database_url)) as client:
        inst, ada, dana, ada_key, _ = await make_project(client)
        for name in ("installation", "bobos", "Installation", "", "a b", "x" * 41, "a/b", None):
            error(await ada.post("/v1/admins", json={"name": name}), 422, "invalid_name")
        error(await ada.post("/v1/admins", json={"name": "ada"}), 409, "key_exists")
        # An admin creates and revokes other admins; a member cannot.
        zoe = (await ada.post("/v1/admins", json={"name": "zoe"})).json()
        assert set(zoe) == {"id", "name", "role", "prefix", "created_at", "last_used_at", "revoked_at", "token"}
        for call in (dana.get("/v1/admins"), dana.post("/v1/admins", json={"name": "z"}),
                     dana.delete(f"/v1/admins/{zoe['id']}")):
            message = error(await call, 403, "forbidden")
            assert message.startswith("Only an admin can") and "dana is a member of project payments" in message
        zoe_client = as_key(client, zoe["token"])
        assert (await zoe_client.get("/v1/me")).json()["member"] == {"id": zoe["id"], "name": "zoe"}
        assert (await ada.delete(f"/v1/admins/{zoe['id']}")).status_code == 204
        assert (await ada.delete(f"/v1/admins/{zoe['id']}")).status_code == 204  # again: still revoked
        error(await ada.delete("/v1/admins/adm_000000000000"), 404, "not_found")
        error(await zoe_client.get("/v1/me"), 401, "unauthorized")
        listed = (await client.get("/v1/admins")).json()["admins"]
        assert [(a["name"], a["role"], a["revoked_at"] is None) for a in listed] == [
            ("ada", "admin", True), ("zoe", "admin", False)]
        # A revoked name can be used again; admin keys are not members of a project.
        assert (await client.post("/v1/admins", json={"name": "zoe"})).status_code == 200
        assert ada_key["id"] not in (await inst.get("/v1/keys")).text


async def test_an_admin_key_creates_a_project_and_works_in_two_projects(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        ada_key = (await client.post("/v1/admins", json={"name": "ada"})).json()
        root = as_key(client, ada_key["token"])
        assert (await root.post("/v1/projects", json={"name": "billing"})).status_code == 200
        assert (await root.post("/v1/projects", json={"name": "payments"})).status_code == 200
        sessions = {}
        for project in ("billing", "payments"):
            ada = as_key(client, ada_key["token"], project)
            await setup_agent(ada)
            assert (await ada.post("/v1/environments/apply", json={"name": "py"})).status_code == 200
            member = (await ada.post("/v1/keys", json={"name": f"m-{project}"})).json()
            assert member["role"] == "member"
            s = (await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
            assert s["project"] == project and s["created_by"] == {"id": ada_key["id"], "name": "ada"}
            sessions[project] = (await wait_idle(ada, s["id"]))["id"]
            usage = (await ada.get("/v1/usage")).json()
            assert [(m["member"], m["sessions"]) for m in usage["by_member"]] == [("ada", 1)]
        # Each project sees only its own session and key.
        billing, payments = as_key(client, ada_key["token"], "billing"), as_key(client, ada_key["token"], "payments")
        assert [s["id"] for s in (await billing.get("/v1/sessions")).json()["sessions"]] == [sessions["billing"]]
        error(await billing.get(f"/v1/sessions/{sessions['payments']}"), 404, "not_found")
        assert [k["name"] for k in (await payments.get("/v1/keys")).json()["keys"]] == ["m-payments"]
        # The default project, without the header.
        assert (await root.get("/v1/sessions")).json() == {"sessions": []}


# -- isolation of projects -------------------------------------------------------------------


async def test_nothing_of_another_project_is_visible_or_reachable(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)  # default: pr-reviewer, BOB_API_KEY
        await client.post("/v1/environments/apply", json={"name": "py"})
        await client.put("/v1/secrets/DEFAULT_ONLY", json={"value": "default-secret-1"})
        s0 = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL",
                                                      "repository": {"url": "https://github.com/acme/x"}})).json()
        s0 = await wait_idle(client, s0["id"], reason="awaiting_approval")
        approval = s0["pending_approvals"][0]["id"]
        inst, ada, dana, _, _ = await make_project(client)
        sid = s0["id"]
        for who in (inst, ada, dana):
            assert (await who.get("/v1/agents")).json() == {"agents": []}
            for path in ("/v1/agents/pr-reviewer", "/v1/agents/pr-reviewer/versions", "/v1/environments/py",
                         f"/v1/sessions/{sid}", f"/v1/sessions/{sid}/events", f"/v1/sessions/{sid}/result",
                         f"/v1/sessions/{sid}/events/stream"):
                error(await who.get(path), 404, "not_found")
            for path, body in ((f"/v1/sessions/{sid}/messages", {"message": "x"}), (f"/v1/sessions/{sid}/interrupt", None),
                               (f"/v1/sessions/{sid}/approvals/{approval}", {"decision": "allow"}),
                               (f"/v1/sessions/{sid}/push", None), (f"/v1/sessions/{sid}/archive", None),
                               (f"/v1/sessions/{sid}/fork", {}),
                               (f"/v1/sandboxes/{sid}/stop", None), ("/v1/agents/pr-reviewer/archive", None)):
                error(await who.post(path, json=body), 404, "not_found")
            assert (await who.get("/v1/sessions")).json() == {"sessions": []}
            assert (await who.get("/v1/secrets")).json() == {"secrets": []}
            assert (await who.get("/v1/sandboxes")).json() == {"sandboxes": []}
            status = (await who.get("/v1/status")).json()
            assert status["sessions"] == {"running": 0, "idle": 0, "awaiting_approval": 0}
            usage = (await who.get("/v1/usage")).json()
            assert usage["totals"] == {"sessions": 0, "turns": 0, "cost": 0} and usage["by_member"] == []
        for path in ("/v1/environments/py/rebuild", "/v1/environments/py/archive"):
            error(await ada.post(path), 404, "not_found")
        # The component id of another project is not an agent id.
        error(await client.get("/v1/agents/payments.pr-reviewer"), 404, "not_found")
        # The default project's secrets are not used in payments.
        msg = error(await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x"}), 404, "not_found")
        assert "pr-reviewer" in msg
        await ada.post("/v1/agents/apply", json=AGENT)
        msg = error(await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x"}),
                    409, "missing_bob_api_key")
        assert "bobos secrets set BOB_API_KEY --mine" in msg and "bobos secrets set BOB_API_KEY" in msg
        error(await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "x", "environment": "py"}),
              404, "not_found")
        # The default session is untouched and still waits.
        s0 = (await client.get(f"/v1/sessions/{sid}")).json()
        assert s0["reason"] == "awaiting_approval" and s0["project"] == "default"
        assert s0["created_by"] == {"id": "installation", "name": "installation"}
        assert "user.interrupt" not in (await client.get(f"/v1/sessions/{sid}/events")).text
        await client.post(f"/v1/sessions/{sid}/approvals/{approval}", json={"decision": "allow"})
        await wait_idle(client, sid)


async def test_the_same_agent_name_in_two_projects(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        await setup_agent(client)
        inst, ada, dana, _, _ = await make_project(client)
        other = {**AGENT, "instructions": "You review payments code."}
        r = (await dana.post("/v1/agents/apply", json=other)).json()
        assert (r["id"], r["version"], r["action"]) == ("pr-reviewer", 1, "create")
        listed = (await dana.get("/v1/agents")).json()["agents"]
        assert [(a["id"], a["name"]) for a in listed] == [("pr-reviewer", "pr-reviewer")]
        assert (await client.get("/v1/agents/pr-reviewer")).json()["definition"]["instructions"] == "You review code."
        got = (await dana.get("/v1/agents/pr-reviewer")).json()
        assert got["id"] == "pr-reviewer" and got["definition"]["instructions"] == "You review payments code."
        assert "payments." not in json.dumps(got) + json.dumps(listed)
        agno = client.app.state.bobos.agno_db
        assert agno.get_config("payments.pr-reviewer")["config"]["instructions"] == "You review payments code."
        await ada.put("/v1/secrets/BOB_API_KEY", json={"value": "payments-key-1"})
        s = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi"})).json()
        await wait_idle(dana, s["id"])
        request = runner.requests[-1]
        assert request.definition["instructions"] == "You review payments code."
        assert (request.agent_id, request.project) == ("payments.pr-reviewer", "payments")
        assert (s["agent"], s["project"]) == ("pr-reviewer", "payments")
        # Archiving in one project leaves the other.
        await dana.post("/v1/agents/pr-reviewer/archive")
        assert (await client.get("/v1/agents")).json()["agents"][0]["archived"] is False


# -- roles --------------------------------------------------------------------------------


async def test_what_a_member_may_not_do(database_url):
    async with running_app(make_settings(database_url)) as client:
        inst, ada, dana, _, _ = await make_project(client)
        assert (await dana.post("/v1/agents/apply", json=AGENT)).status_code == 200
        assert (await dana.post("/v1/agents/pr-reviewer/archive")).status_code == 200
        # A member applies, rebuilds and archives environments.
        assert (await dana.post("/v1/environments/apply", json={"name": "py"})).status_code == 200
        error(await dana.post("/v1/environments/py/rebuild"), 409, "nothing_to_build")  # allowed, nothing to do
        assert (await dana.post("/v1/environments/py/archive")).json()["archived"] is True
        assert (await ada.post("/v1/environments/apply", json={"name": "py2"})).status_code == 200
        # A member does not set project secrets or manage keys or projects.
        for call in (dana.put("/v1/secrets/BOB_API_KEY", json={"value": "dana-key-123"}),
                     dana.delete("/v1/secrets/BOB_API_KEY"), dana.post("/v1/keys", json={"name": "z"}),
                     dana.post("/v1/projects", json={"name": "z"})):
            message = error(await call, 403, "forbidden")
            assert message.startswith("Only an admin can") and "dana is a member of project payments" in message
        assert (await dana.get("/v1/environments/py2")).status_code == 200
        assert (await dana.put("/v1/me/secrets/BOB_API_KEY", json={"value": "dana-key-123"})).status_code == 200
        assert [s["name"] for s in (await dana.get("/v1/me/secrets")).json()["secrets"]] == ["BOB_API_KEY"]
        assert (await dana.get("/v1/secrets")).json() == {"secrets": []}
        assert (await ada.get("/v1/me/secrets")).json() == {"secrets": []}
        assert (await ada.put("/v1/secrets/SHARED", json={"value": "shared-value-1"})).status_code == 200
        assert [s["name"] for s in (await dana.get("/v1/secrets")).json()["secrets"]] == ["SHARED"]
        error(await ada.delete("/v1/me/secrets/BOB_API_KEY"), 404, "not_found")  # dana's, not ada's
        assert (await dana.delete("/v1/me/secrets/BOB_API_KEY")).status_code == 204
        assert "dana-key-123" not in (await dana.get("/v1/me/secrets")).text


async def test_who_may_act_on_a_session(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        inst, ada, dana, ada_key, dana_key = await make_project(client)
        await setup_agent(inst)
        mine = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL",
                                                      "repository": {"url": "https://github.com/acme/x"}})).json()
        assert mine["created_by"] == {"id": dana_key["id"], "name": "dana"} and mine["project"] == "payments"
        mine = await wait_idle(dana, mine["id"], reason="awaiting_approval")
        theirs = (await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "APPROVAL"})).json()
        theirs = await wait_idle(ada, theirs["id"], reason="awaiting_approval")
        # Every member sees every session, with its events and result.
        for sid in (mine["id"], theirs["id"]):
            for who in (ada, dana):
                for path in ("", "/events", "/result"):
                    assert (await who.get(f"/v1/sessions/{sid}{path}")).status_code == 200
        assert [s["id"] for s in (await dana.get("/v1/sessions?mine=true")).json()["sessions"]] == [mine["id"]]
        assert len((await dana.get("/v1/sessions")).json()["sessions"]) == 2
        # A member cannot act on another's session.
        for path, body in ((f"/v1/sessions/{theirs['id']}/interrupt", None),
                           (f"/v1/sessions/{theirs['id']}/approvals/{theirs['pending_approvals'][0]['id']}",
                            {"decision": "allow"}),
                           (f"/v1/sessions/{theirs['id']}/archive", None), (f"/v1/sandboxes/{theirs['id']}/stop", None)):
            message = error(await dana.post(path, json=body), 403, "forbidden")
            assert message.startswith("Only ada, who started this session, or an admin can"), message
        # Nobody but the starter sends messages or pushes, not even an admin or the installation key.
        for who in (ada, inst):
            for path, body in ((f"/v1/sessions/{mine['id']}/messages", {"message": "x"}),
                               (f"/v1/sessions/{mine['id']}/push", None)):
                assert error(await who.post(path, json=body), 403, "forbidden") == (
                    "Only dana, who started this session, can send messages to it: "
                    "a turn uses that member's Bob API key.")
        # An admin answers the approval of a member's session and archives it.
        r = await ada.post(f"/v1/sessions/{mine['id']}/approvals/{mine['pending_approvals'][0]['id']}",
                           json={"decision": "allow"})
        assert r.status_code == 200
        await wait_idle(dana, mine["id"], reason="end_turn")
        assert (await dana.post(f"/v1/sessions/{mine['id']}/push")).status_code == 200
        await wait_idle(dana, mine["id"])
        assert (await dana.post(f"/v1/sessions/{mine['id']}/messages", json={"message": "SLOW"})).status_code == 200
        await asyncio.sleep(0.2)
        assert (await ada.post(f"/v1/sandboxes/{mine['id']}/stop")).json()["reason"] == "interrupted"
        assert (await ada.post(f"/v1/sessions/{mine['id']}/archive")).json()["state"] == "ended"
        assert (await ada.post(f"/v1/sessions/{theirs['id']}/interrupt")).status_code == 200
        await wait_idle(ada, theirs["id"])


# -- secrets of a turn ----------------------------------------------------------------------


async def test_a_turn_uses_the_starters_member_secret_then_the_project_secret(database_url):
    runner = FakeRunner()
    async with running_app(make_settings(database_url), runner=runner) as client:
        inst, ada, dana, _, _ = await make_project(client)
        await ada.post("/v1/agents/apply", json=AGENT)
        await ada.put("/v1/secrets/BOB_API_KEY", json={"value": "project-key-111"})
        await ada.put("/v1/secrets/GIT_TOKEN", json={"value": "project-git-111"})
        await dana.put("/v1/me/secrets/BOB_API_KEY", json={"value": "dana-key-22222"})
        await dana.put("/v1/me/secrets/GIT_TOKEN", json={"value": "dana-git-22222"})
        await ada.put("/v1/me/secrets/OTHER", json={"value": "ada-only-33333"})
        repo = {"url": "https://github.com/acme/x"}
        s = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "ECHO_ENV project-key-111",
                                                   "repository": repo})).json()
        await wait_idle(dana, s["id"])
        first = runner.requests[-1]
        assert first.env["BOB_API_KEY"] == "dana-key-22222" and first.git["token"] == "dana-git-22222"
        logged = (await dana.get(f"/v1/sessions/{s['id']}/events")).text + (await dana.get(f"/v1/sessions/{s['id']}/result")).text
        # Both values of BOB_API_KEY are redacted: the starter's and the project's.
        assert "dana-key-22222" not in logged and "project-key-111" not in logged and "[secret:BOB_API_KEY]" in logged
        t = (await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi"})).json()
        await wait_idle(ada, t["id"])
        assert runner.requests[-1].env["BOB_API_KEY"] == "project-key-111"
        # Later turns and push turns of dana's session use dana's secrets, also after the project secret changes.
        await ada.put("/v1/secrets/BOB_API_KEY", json={"value": "project-key-444"})
        await dana.post(f"/v1/sessions/{s['id']}/push")
        await wait_idle(dana, s["id"])
        assert runner.requests[-1].env["BOB_API_KEY"] == "dana-key-22222"
        assert runner.requests[-1].git["token"] == "dana-git-22222"
        await dana.delete("/v1/me/secrets/BOB_API_KEY")
        await dana.post(f"/v1/sessions/{s['id']}/messages", json={"message": "again"})
        await wait_idle(dana, s["id"])
        assert runner.requests[-1].env["BOB_API_KEY"] == "project-key-444"
        # A revoked starter's sessions and member secrets stay.
        with client.app.state.bobos.engine.connect() as conn:
            owners = conn.execute(text("SELECT owner, name FROM bobos.secrets WHERE project = 'payments'"
                                       " ORDER BY name, owner")).all()
        assert [n for _, n in owners] == ["BOB_API_KEY", "GIT_TOKEN", "GIT_TOKEN", "OTHER"]


# -- usage, status and sandboxes ------------------------------------------------------------


async def test_usage_by_member_and_status_per_project(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(slow_seconds=20)) as client:
        await setup_agent(client)
        d = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, d["id"])
        inst, ada, dana, _, _ = await make_project(client)
        await setup_agent(inst)
        for who in (dana, dana, ada):
            s = (await who.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
            await wait_idle(who, s["id"])
        usage = (await dana.get("/v1/usage")).json()
        assert usage["totals"]["sessions"] == 3 and usage["totals"]["turns"] == 3
        assert [(m["member"], m["sessions"], m["turns"]) for m in usage["by_member"]] == [("dana", 2, 2), ("ada", 1, 1)]
        assert usage["by_member"][0]["cost"] == pytest.approx(0.02)
        default = (await client.get("/v1/usage")).json()
        assert default["totals"]["sessions"] == 1 and default["by_member"][0]["member"] == "installation"
        slow = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.2)
        assert (await dana.get("/v1/status")).json()["sessions"]["running"] == 1
        assert (await dana.get("/v1/status")).json()["sandboxes"] == {"running": 1}  # the fake runner: live turns
        assert (await client.get("/v1/status")).json()["sandboxes"] == {"running": 0}
        assert (await client.get("/v1/status")).json()["sessions"] == {"running": 0, "idle": 1, "awaiting_approval": 0}
        assert [s["session_id"] for s in (await ada.get("/v1/sandboxes")).json()["sandboxes"]] == [slow["id"]]
        assert (await client.get("/v1/sandboxes")).json() == {"sandboxes": []}
        await dana.post(f"/v1/sessions/{slow['id']}/interrupt")
        await wait_idle(dana, slow["id"])


async def test_sandbox_containers_are_counted_in_their_project(database_url, monkeypatch):
    """The native runner's containers, by their project label (or their session's project)."""
    from bobos_server import stack

    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(client, s["id"])
        _, ada, _, _, _ = await make_project(client)
        found = [
            {"name": "a", "state": "running", "labels": {"io.bobos.session": "sesn_p", "io.bobos.turn": "1",
                                                          "io.bobos.project": "payments"}},
            {"name": "b", "state": "running", "labels": {"io.bobos.session": s["id"], "io.bobos.turn": "1"}},
            {"name": "c", "state": "exited", "labels": {"io.bobos.session": "sesn_gone"}},
        ]

        async def containers(binary, label):
            return found

        monkeypatch.setattr(stack.eng, "containers", containers)
        client.app.state.bobos.runner.name = "native"
        try:
            assert (await ada.get("/v1/status")).json()["sandboxes"] == {"running": 1}
            assert [(x["session_id"], x["state"]) for x in (await ada.get("/v1/sandboxes")).json()["sandboxes"]] == [
                ("sesn_p", "unknown")]
            assert sorted(x["session_id"] for x in (await client.get("/v1/sandboxes")).json()["sandboxes"]) == sorted(
                [s["id"], "sesn_gone"])
            error(await ada.post(f"/v1/sandboxes/{s['id']}/stop"), 404, "not_found")
        finally:
            client.app.state.bobos.runner.name = "fake"


def test_the_native_runner_labels_the_sandbox_with_the_project():
    from bobos_server.runner import NativeRunner

    settings = make_settings("postgresql://unused/x", runner="sandbox")
    request = TurnRequest(session_id="sesn_x", run_id="r", agent_id="payments.a", agent_version=1,
                          definition={"name": "a"}, image="img:1", env={}, input="", metadata={}, project="payments")
    assert NativeRunner(settings, None, "podman")._agent(request).project == "payments"


# -- environments of a project -----------------------------------------------------------------


async def test_environment_images_of_a_project_and_builds_per_project(database_url, monkeypatch):
    from bobos_server import environments as envmod

    async def fake_run(binary, *args, **kwargs):
        return 0, "built"

    async def missing(*args, **kwargs):
        return False

    monkeypatch.setattr(envmod.eng, "run", fake_run)
    monkeypatch.setattr(envmod.eng, "image_exists", missing)
    async with running_app(make_settings(database_url)) as client:
        _, ada, _, _, _ = await make_project(client)
        spec = {"name": "pkg", "packages": {"pip": ["requests"]}}
        default = (await client.post("/v1/environments/apply", json=spec)).json()
        mine = (await ada.post("/v1/environments/apply", json=spec)).json()
        assert default["image"].startswith("bobos-dev-test-env-pkg:")
        assert mine["image"].startswith("bobos-dev-test-env-payments-pkg:")
        await client.app.state.bobos.environments.wait_builds()
        assert (await ada.get("/v1/environments/pkg")).json()["status"] == "ready"
        assert (await client.get("/v1/environments/pkg")).json()["status"] == "ready"
        assert (await ada.post("/v1/environments/pkg/archive")).json()["archived"] is True
        assert (await client.get("/v1/environments/pkg")).json()["archived"] is False


# -- restart --------------------------------------------------------------------------------


async def test_restart_with_several_projects(database_url):
    settings = make_settings(database_url)
    async with running_app(settings, runner=FakeRunner(slow_seconds=30)) as client:
        inst, ada, dana, _, dana_key = await make_project(client)
        await setup_agent(inst)
        s = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "SLOW"})).json()
        await asyncio.sleep(0.3)
        with client.app.state.bobos.engine.begin() as conn:  # as if the project's default environment were lost
            conn.execute(text("DELETE FROM bobos.environments WHERE project = 'payments' AND name = 'default'"))
    async with running_app(settings, runner=FakeRunner()) as client:
        dana = as_key(client, dana_key["token"])
        got = (await dana.get(f"/v1/sessions/{s['id']}")).json()
        assert (got["state"], got["reason"]) == ("idle", "error")
        assert [e["name"] for e in (await dana.get("/v1/environments")).json()["environments"]] == ["default"]
        assert (await dana.post(f"/v1/sessions/{s['id']}/messages", json={"message": "go on"})).status_code == 200
        assert (await wait_idle(dana, s["id"]))["reason"] == "end_turn"


# -- schema version 3 ---------------------------------------------------------------------------


def _version(monkeypatch, url: str, version: int) -> None:
    """A database as an older `bobos-admin migrate` left it (2: as 0.4 did)."""
    monkeypatch.setattr(migrations, "STEPS", migrations.STEPS[:version])
    monkeypatch.setattr(migrations, "LATEST", version)
    engine = create_engine(url)
    migrations.migrate(engine)
    engine.dispose()
    monkeypatch.undo()


STEPS_3_TO_11 = ["3: projects and members", "4: usage of deleted sessions", "5: scheduled deployments and their runs",
                "6: SQL NULL for empty JSON values", "7: context of a deployment", "8: memory stores",
                "9: source of a forked session", "10: admin keys of the installation",
                "11: deployments without a schedule, and run keys"]


def test_migration_to_version_3_moves_everything_into_default(database_url, monkeypatch):
    _version(monkeypatch, database_url, 2)
    engine = create_engine(database_url)
    now = db.now()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO bobos.secrets VALUES ('KEEP', 'x', :t)"), {"t": now})
        conn.execute(text("INSERT INTO bobos.environments VALUES ('default', '{}', 'h', 'img', 'ready', NULL,"
                          " '[]', false, :t, :t)"), {"t": now})
        conn.execute(text("INSERT INTO bobos.sessions (id, agent, agent_version, environment, state,"
                          " pending_approvals, turns, usage, last_seq, run_events_seen, created_at, updated_at)"
                          " VALUES ('sesn_old', 'a', 1, 'default', 'idle', '[]', 1, '{}', 1, 0, :t, :t)"), {"t": now})
        conn.execute(text("INSERT INTO bobos.events VALUES ('sesn_old', 1, 'user.message', '{}', :t)"), {"t": now})
    assert migrations.status(engine) == 2
    assert migrations.migrate(engine) == STEPS_3_TO_11
    migrations.require_latest(engine)
    with engine.connect() as conn:
        assert conn.execute(select(db.secrets.c.project, db.secrets.c.owner, db.secrets.c.name)).all() == [
            ("default", "", "KEEP")]
        assert conn.execute(select(db.environments.c.project, db.environments.c.name)).all() == [("default", "default")]
        assert conn.execute(select(db.sessions.c.project, db.sessions.c.created_by, db.sessions.c.created_by_name)
                            ).all() == [("default", "installation", "installation")]
        assert conn.execute(text("SELECT count(*) FROM bobos.events")).scalar() == 1
        assert conn.execute(select(db.projects.c.name, db.projects.c.archived)).all() == [("default", False)]
        # The new columns have no default: code that forgets the project fails.
        with pytest.raises(Exception):
            conn.execute(text("INSERT INTO bobos.secrets (name, ciphertext, updated_at, owner)"
                              " VALUES ('X', 'x', now(), '')"))
    # Steps 3 to 9 again on a database that has them: nothing lost, nothing broken.
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM bobos.schema_version WHERE version >= 3"))
    assert migrations.migrate(engine) == STEPS_3_TO_11
    assert migrations.migrate(engine) == []
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM bobos.secrets")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM bobos.projects")).scalar() == 1
    engine.dispose()


def test_a_pre_0_2_database_with_data_is_adopted_and_moved_to_default(database_url):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE SCHEMA bobos"))
    migrations.V1.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO bobos.secrets VALUES ('KEEP', 'x', now())"))
        conn.execute(text("INSERT INTO bobos.sessions (id, agent, agent_version, environment, state,"
                          " pending_approvals, turns, usage, last_seq, run_events_seen, created_at, updated_at)"
                          " VALUES ('sesn_old', 'a', 1, 'default', 'idle', '[]', 1, '{}', 0, 0, now(), now())"))
    done = migrations.migrate(engine)
    assert done[0].startswith("1: adopted") and done[-9:] == STEPS_3_TO_11
    with engine.connect() as conn:
        assert conn.execute(select(db.secrets.c.project, db.secrets.c.name)).all() == [("default", "KEEP")]
        assert conn.execute(select(db.sessions.c.project, db.sessions.c.created_by)).all() == [
            ("default", "installation")]
    engine.dispose()


def test_migration_to_version_10_makes_project_admins_members(database_url, monkeypatch):
    _version(monkeypatch, database_url, 8)
    engine = create_engine(database_url)
    with engine.begin() as conn:  # keys as a 0.5 server made them
        for key_id, name, role in (("key_000000000001", "ada", "admin"), ("key_000000000002", "dana", "member")):
            conn.execute(text("INSERT INTO bobos.api_keys VALUES (:id, 'default', :n, :r, :h, 'bobos_xxxxxx',"
                              " now(), NULL, NULL)"), {"id": key_id, "n": name, "r": role, "h": key_id * 4})
    assert migrations.migrate(engine) == ["9: source of a forked session", "10: admin keys of the installation",
                                          "11: deployments without a schedule, and run keys"]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT name, role FROM bobos.api_keys ORDER BY name")).all() == [
            ("ada", "member"), ("dana", "member")]
        assert conn.execute(text("SELECT count(*) FROM bobos.admin_keys")).scalar() == 0
    engine.dispose()


# -- bobos-admin --------------------------------------------------------------------------------


@pytest.fixture
def admin_env(database_url, monkeypatch):
    for name in ("BOBOS_API_TOKEN_FILE", "BOBOS_VAULT_KEY_FILE", "BOBOS_DB_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BOBOS_DATABASE_URL", database_url)
    monkeypatch.setenv("BOBOS_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("BOBOS_API_TOKEN", "t")
    monkeypatch.setenv("BOBOS_RUNNER", "fake")
    return database_url


def test_admin_create(admin_env, capsys):
    from bobos_server.projects import Projects

    assert admin(["admin", "create", "--name", "ops"]) == 1
    assert "migrate" in capsys.readouterr().err
    assert admin(["migrate"]) == 0
    assert "schema version 11" in capsys.readouterr().out
    assert admin(["admin", "create", "--name", "ops"]) == 0
    out = capsys.readouterr()
    token = out.out.strip()
    assert token.startswith("bobos_") and token not in out.err and "admin key adm_" in out.err
    engine = create_engine(admin_env)
    who = Projects(engine).identify(token)
    assert (who.project, who.role, who.member_name, who.installation) == ("default", "admin", "ops", False)
    engine.dispose()
    assert admin(["admin", "create", "--name", "ops"]) == 1
    assert "active admin key is named 'ops'" in capsys.readouterr().err
    assert admin(["admin", "create", "--name", "bobos"]) == 1
    assert "reserved" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        admin(["key", "create", "--project", "default", "--name", "x", "--role", "member"])
    assert admin(["doctor"]) == 0
    assert "schema version 11, 1 projects, 0 active keys, 1 active admin keys" in capsys.readouterr().out
    assert admin(["version"]) == 0
    assert "schema in database: 11" in capsys.readouterr().out


# -- review fixes ---------------------------------------------------------------------------


async def _stream_ends(who, sid) -> None:
    async with who.stream("GET", f"/v1/sessions/{sid}/events/stream?after=0") as response:
        assert response.status_code == 200
        async for _ in response.aiter_lines():
            pass


async def test_an_open_stream_ends_when_its_key_is_revoked_or_its_project_archived(database_url, monkeypatch):
    from bobos_server import sessions

    monkeypatch.setattr(sessions, "KEEPALIVE_SECONDS", 0.3)
    async with running_app(make_settings(database_url)) as client:
        inst, ada, dana, _, dana_key = await make_project(client)
        await setup_agent(inst)
        s = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(dana, s["id"])
        # A project key, revoked while its stream is open.
        reader = asyncio.create_task(_stream_ends(dana, s["id"]))
        await asyncio.sleep(0.5)
        assert not reader.done()
        await ada.delete(f"/v1/keys/{dana_key['id']}")
        await asyncio.wait_for(reader, 3)
        # An admin key, revoked while its stream is open.
        zoe = (await client.post("/v1/admins", json={"name": "zoe"})).json()
        reader = asyncio.create_task(_stream_ends(as_key(client, zoe["token"], "payments"), s["id"]))
        await asyncio.sleep(0.5)
        assert not reader.done()
        await ada.delete(f"/v1/admins/{zoe['id']}")
        await asyncio.wait_for(reader, 3)
        # An admin key and the installation key, when the project of the call is archived.
        reader_ada = asyncio.create_task(_stream_ends(ada, s["id"]))
        reader = asyncio.create_task(_stream_ends(inst, s["id"]))
        await asyncio.sleep(0.5)
        assert not reader.done()
        await client.post("/v1/projects/payments/archive")
        await asyncio.wait_for(reader, 3)
        await asyncio.wait_for(reader_ada, 3)


async def test_no_session_starts_in_an_archived_project(database_url):
    async with running_app(make_settings(database_url)) as client:
        inst, ada, _, _, _ = await make_project(client)
        await setup_agent(inst)
        s = (await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        await wait_idle(ada, s["id"])
        manager = client.app.state.bobos.sessions
        with client.app.state.bobos.engine.begin() as conn:  # archived after the caller was let in
            conn.execute(text("UPDATE bobos.projects SET archived = true WHERE name = 'payments'"))
        from bobos_server.projects import installation

        with pytest.raises(Exception) as caught:
            await manager.create(installation("payments"), {"agent": "pr-reviewer", "message": "x"})
        assert getattr(caught.value, "code", None) == "project_not_found"
        with pytest.raises(Exception) as caught:
            await manager.send(s["id"], "again")
        assert getattr(caught.value, "code", None) == "project_not_found"
        with client.app.state.bobos.engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM bobos.sessions WHERE project = 'payments'")).scalar() == 1


async def test_a_project_and_its_default_environment_are_made_together(database_url, monkeypatch):
    async with running_app(make_settings(database_url)) as client:
        environments = client.app.state.bobos.environments
        real = environments._write

        def broken(*args, **kwargs):
            raise RuntimeError("the environment write failed")

        monkeypatch.setattr(environments, "_write", broken)
        with pytest.raises(RuntimeError):
            await client.post("/v1/projects", json={"name": "payments"})
        error(await client.get("/v1/projects/payments"), 404, "project_not_found")
        monkeypatch.setattr(environments, "_write", real)
        assert (await client.post("/v1/projects", json={"name": "payments"})).status_code == 200
        envs = (await as_key(client, TOKEN, "payments").get("/v1/environments")).json()["environments"]
        assert [e["name"] for e in envs] == ["default"]


async def test_who_may_delete_a_session(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner()) as client:
        inst, ada, dana, ada_key, dana_key = await make_project(client)
        await setup_agent(inst)
        theirs = (await ada.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        mine = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        other = (await dana.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "one"})).json()
        for s in (theirs, mine, other):
            await wait_idle(ada, s["id"])
        # A member cannot delete another's session; a session of another project is not found.
        message = error(await dana.delete(f"/v1/sessions/{theirs['id']}"), 403, "forbidden")
        assert message == "Only ada, who started this session, or an admin can delete it"
        assert (await client.delete(f"/v1/sessions/{theirs['id']}")).status_code == 404
        # The starter and an admin can.
        assert (await dana.delete(f"/v1/sessions/{mine['id']}")).status_code == 204
        assert (await ada.delete(f"/v1/sessions/{other['id']}")).status_code == 204
        assert [s["id"] for s in (await ada.get("/v1/sessions")).json()["sessions"]] == [theirs["id"]]
