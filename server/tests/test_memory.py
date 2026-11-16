"""Memory stores (CONTRACTS section 6): the store API, roles and project isolation, limits and
path rules, versions, and what sessions and deployments do with stores. Postgres and the fake
runner, whose `MEMORY-WRITE`/`MEMORY-DELETE` lines report memory changes as the runtime does."""

from __future__ import annotations

import hashlib

from sqlalchemy import text

from bobos_server import db, memory
from bobos_server.runner import FakeRunner
from conftest import make_settings, running_app
from test_api import setup_agent, wait_idle
from test_deployments import DEPLOYMENT, due, fire
from test_deployments import settings as deployment_settings
from test_projects import error, make_project

STORE = "/v1/memory_stores/notes"


def sha(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


async def make_store(client, name="notes", description="Team notes."):
    r = await client.post("/v1/memory_stores/apply", json={"name": name, "description": description})
    assert r.status_code == 200, r.text
    return r.json()["store"]


async def events_of(client, sid, kind=None):
    events = (await client.get(f"/v1/sessions/{sid}/events?limit=1000")).json()["events"]
    return [e for e in events if kind is None or e["type"] == kind]


async def start(client, message, stores, **body):
    r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": message,
                                                "memory_stores": stores, **body})
    assert r.status_code == 200, r.text
    return r.json()


# -- the store API -------------------------------------------------------------------


def test_path_rules():
    good = ["/a.md", "/lessons/probe.md", "/A-b_c.9/x", "/" + "/".join(["s"] * 16), "/" + "a" * 511]
    bad = ["a.md", "/", "/a/", "//a", "/a//b", "/a/./b", "/a/../b", "/.", "/..", "/.bobos", "/x/.bobos-memory-store",
           "/a b", "/a\nb", "/ä", "/" + "/".join(["s"] * 17), "/" + "a" * 512, None, 3]
    assert all(memory.valid_path(p) for p in good)
    assert not any(memory.valid_path(p) for p in bad), [p for p in bad if memory.valid_path(p)]
    assert memory.encode("x" * memory.MAX_MEMORY_BYTES) == b"x" * memory.MAX_MEMORY_BYTES
    assert memory.encode("é" * (memory.MAX_MEMORY_BYTES // 2 + 1)) == memory.TOO_LARGE  # bytes, not characters
    assert memory.encode("a\x00b") == memory.NOT_TEXT and memory.encode("\ud800") == memory.NOT_TEXT
    assert memory.encode(b"x") == memory.NOT_TEXT


async def test_store_apply_list_get_archive(database_url):
    async with running_app(make_settings(database_url)) as client:
        r = (await client.post("/v1/memory_stores/apply?dry_run=true", json={"name": "notes"})).json()
        assert r["action"] == "create" and r["dry_run"] and r["store"]["id"] is None
        assert (await client.get("/v1/memory_stores")).json() == {"memory_stores": []}
        r = (await client.post("/v1/memory_stores/apply", json={"name": "notes", "description": "One."})).json()
        store = r["store"]
        assert r["action"] == "create" and store["id"].startswith("memstore_")
        assert {k: store[k] for k in ("name", "description", "memories", "bytes", "created_by", "archived_at")} == {
            "name": "notes", "description": "One.", "memories": 0, "bytes": 0, "created_by": "installation",
            "archived_at": None}
        r = (await client.post("/v1/memory_stores/apply", json={"name": "notes", "description": "One."})).json()
        assert r["action"] == "unchanged"
        r = (await client.post("/v1/memory_stores/apply?dry_run=true", json={"name": "notes", "description": "Two."})).json()
        assert r["action"] == "update" and (await client.get(STORE)).json()["description"] == "One."
        r = (await client.post("/v1/memory_stores/apply", json={"name": "notes", "description": "Two."})).json()
        assert r["action"] == "update" and r["store"]["id"] == store["id"] and r["store"]["description"] == "Two."
        error(await client.post("/v1/memory_stores/apply", json={"name": "notes", "colour": "red"}), 422, "unknown_key")
        for name in ("Notes", "-x", "a" * 64, "", None, "a_b"):
            error(await client.post("/v1/memory_stores/apply", json={"name": name}), 422, "invalid_name")
        error(await client.post("/v1/memory_stores/apply", json={"name": "x", "description": "d" * 2001}),
              422, "invalid_request")
        error(await client.get("/v1/memory_stores/nope"), 404, "store_not_found")
        r = (await client.post(f"{STORE}/archive")).json()
        assert r["archived_at"] is not None
        assert (await client.get("/v1/memory_stores")).json()["memory_stores"] == []
        listed = (await client.get("/v1/memory_stores?include_archived=true")).json()["memory_stores"]
        assert [s["name"] for s in listed] == ["notes"]
        error(await client.post("/v1/memory_stores/apply", json={"name": "notes"}), 409, "store_archived")
        error(await client.put(f"{STORE}/memories/a.md", json={"content": "x"}), 409, "store_archived")
        assert (await client.get(f"{STORE}/memories")).status_code == 200  # read only, still readable


async def test_memories_put_get_list_delete(database_url):
    async with running_app(make_settings(database_url)) as client:
        await make_store(client)
        r = await client.put(f"{STORE}/memories/lessons/a.md", json={"content": "alpha"})
        assert r.status_code == 201
        a = r.json()
        assert a == {"path": "/lessons/a.md", "content": "alpha", "size": 5, "sha256": sha("alpha"),
                     "version": a["version"], "updated_at": a["updated_at"]}
        assert a["version"].startswith("memver_")
        r = await client.put(f"{STORE}/memories/lessons/a.md", json={"content": "alpha 2"})
        assert r.status_code == 200 and r.json()["version"] != a["version"]
        # The same content again is no change: no new version.
        same = await client.put(f"{STORE}/memories/lessons/a.md", json={"content": "alpha 2"})
        assert same.status_code == 200 and same.json()["version"] == r.json()["version"]
        await client.put(f"{STORE}/memories/lessons/deep/b.md", json={"content": "beta"})
        await client.put(f"{STORE}/memories/top.md", json={"content": "é"})
        got = (await client.get(f"{STORE}/memories/lessons/a.md")).json()
        assert got["content"] == "alpha 2" and got["size"] == 7
        all_ = (await client.get(f"{STORE}/memories")).json()["memories"]
        assert [m["path"] for m in all_] == ["/lessons/a.md", "/lessons/deep/b.md", "/top.md"]
        assert set(all_[0]) == {"path", "size", "sha256", "version", "updated_at"} and all_[2]["size"] == 2
        top = (await client.get(f"{STORE}/memories?depth=1")).json()["memories"]
        assert top[0] == {"path": "/lessons/", "type": "prefix"} and top[1]["path"] == "/top.md"
        lessons = (await client.get(f"{STORE}/memories?path_prefix=/lessons/&depth=1")).json()["memories"]
        assert [m["path"] for m in lessons] == ["/lessons/a.md", "/lessons/deep/"]
        under = (await client.get(f"{STORE}/memories?path_prefix=/lessons/deep/")).json()["memories"]
        assert [m["path"] for m in under] == ["/lessons/deep/b.md"]
        # `_` in a prefix is not a wildcard.
        await client.put(f"{STORE}/memories/a_b/x.md", json={"content": "x"})
        await client.put(f"{STORE}/memories/acb/y.md", json={"content": "y"})
        assert [m["path"] for m in (await client.get(f"{STORE}/memories?path_prefix=/a_b/")).json()["memories"]] == ["/a_b/x.md"]
        error(await client.get(f"{STORE}/memories?path_prefix=/lessons"), 422, "invalid_path")
        error(await client.get(f"{STORE}/memories?depth=2"), 422, "invalid_request")
        store = (await client.get(STORE)).json()
        assert store["memories"] == 5 and store["bytes"] == 7 + 4 + 2 + 1 + 1
        # Path rules on the API.
        for path in ("x/.bobos/y", ".bobos-memory-store", "a%20b", "a/" * 16 + "b"):
            error(await client.put(f"{STORE}/memories/{path}", json={"content": "x"}), 422, "invalid_path")
        error(await client.get(f"{STORE}/memories/nope.md"), 404, "not_found")
        # Content rules.
        error(await client.put(f"{STORE}/memories/big.md", json={"content": "x" * 102_401}), 413, "memory_too_large")
        assert (await client.put(f"{STORE}/memories/max.md", json={"content": "x" * 102_400})).status_code == 201
        error(await client.put(f"{STORE}/memories/nul.md", json={"content": "a\u0000b"}), 422, "invalid_content")
        error(await client.put(f"{STORE}/memories/n.md", json={"content": 3}), 422, "invalid_content")
        # Precondition.
        error(await client.put(f"{STORE}/memories/top.md", json={"content": "z", "precondition_sha256": sha("no")}),
              409, "precondition_failed")
        r = await client.put(f"{STORE}/memories/top.md", json={"content": "z", "precondition_sha256": sha("é")})
        assert r.status_code == 200 and r.json()["content"] == "z"
        error(await client.put(f"{STORE}/memories/new.md", json={"content": "z", "precondition_sha256": sha("z")}),
              409, "precondition_failed")
        # Delete.
        assert (await client.delete(f"{STORE}/memories/top.md")).status_code == 204
        error(await client.delete(f"{STORE}/memories/top.md"), 404, "not_found")
        error(await client.get(f"{STORE}/memories/top.md"), 404, "not_found")
        assert "/top.md" not in [m["path"] for m in (await client.get(f"{STORE}/memories")).json()["memories"]]
        # A deleted path can be written again: a new memory (201).
        assert (await client.put(f"{STORE}/memories/top.md", json={"content": "back"})).status_code == 201


async def test_versions_restore_redact(database_url):
    async with running_app(make_settings(database_url)) as client:
        await make_store(client)
        await client.put(f"{STORE}/memories/a.md", json={"content": "one"})
        await client.put(f"{STORE}/memories/a.md", json={"content": "two"})
        await client.put(f"{STORE}/memories/b.md", json={"content": "bee"})
        assert (await client.delete(f"{STORE}/memories/b.md")).status_code == 204
        versions = (await client.get(f"{STORE}/versions")).json()["versions"]
        assert [(v["path"], v["operation"]) for v in versions] == [
            ("/b.md", "delete"), ("/b.md", "create"), ("/a.md", "update"), ("/a.md", "create")]
        assert versions[0]["sha256"] is None and versions[0]["size"] == 0
        assert set(versions[0]) == {"id", "memory_id", "path", "operation", "sha256", "size", "session_id", "member",
                                    "created_at", "redacted_at"}
        assert all(v["member"] == "installation" and v["session_id"] is None for v in versions)
        only_a = (await client.get(f"{STORE}/versions?path=/a.md")).json()["versions"]
        assert [v["operation"] for v in only_a] == ["update", "create"]
        assert [v["operation"] for v in (await client.get(f"{STORE}/versions?path=a.md&limit=1")).json()["versions"]] == ["update"]
        first = only_a[1]
        got = (await client.get(f"{STORE}/versions/{first['id']}")).json()
        assert got["content"] == "one" and got["sha256"] == sha("one")
        error(await client.get(f"{STORE}/versions/memver_nope"), 404, "not_found")
        # Restore: a new version with the old content.
        r = (await client.post(f"{STORE}/versions/{first['id']}/restore")).json()
        assert r["content"] == "one" and r["version"] not in (first["id"], only_a[0]["id"])
        assert (await client.get(f"{STORE}/versions?path=/a.md")).json()["versions"][0]["operation"] == "update"
        # Restore of a deleted memory brings it back.
        bee = [v for v in versions if v["path"] == "/b.md" and v["operation"] == "create"][0]
        assert (await client.post(f"{STORE}/versions/{bee['id']}/restore")).json()["content"] == "bee"
        error(await client.post(f"{STORE}/versions/{versions[0]['id']}/restore"), 409, "version_deleted")
        # Redact: not the current version of a live memory.
        head = (await client.get(f"{STORE}/memories/a.md")).json()["version"]
        error(await client.post(f"{STORE}/versions/{head}/redact"), 409, "version_is_head")
        r = (await client.post(f"{STORE}/versions/{only_a[0]['id']}/redact")).json()
        assert r["redacted_at"] is not None and r["content"] is None
        assert (await client.get(f"{STORE}/versions/{only_a[0]['id']}")).json()["content"] is None
        error(await client.post(f"{STORE}/versions/{only_a[0]['id']}/restore"), 409, "version_redacted")
        # The head of a deleted memory can be redacted.
        await client.delete(f"{STORE}/memories/b.md")
        dead = (await client.get(f"{STORE}/versions?path=/b.md")).json()["versions"][0]
        assert (await client.post(f"{STORE}/versions/{dead['id']}/redact")).status_code == 200


async def test_version_pruning(database_url):
    async with running_app(make_settings(database_url)) as client:
        await make_store(client)
        for i in range(14):
            await client.put(f"{STORE}/memories/a.md", json={"content": f"v{i}"})
        await client.put(f"{STORE}/memories/b.md", json={"content": "b"})
        engine = client.app.state.bobos.engine
        with engine.begin() as conn:  # all of them 31 days old
            conn.execute(text("UPDATE bobos.memory_versions SET created_at = created_at - interval '31 days'"))
        await client.put(f"{STORE}/memories/a.md", json={"content": "new"})
        a = (await client.get(f"{STORE}/versions?path=/a.md&limit=100")).json()["versions"]
        # The new one and the 9 newest old ones: the last 10 are kept, the older ones pruned.
        assert len(a) == 10 and a[0]["sha256"] == sha("new") and a[-1]["sha256"] == sha("v5")
        # Only the written memory is pruned; versions younger than 30 days stay.
        assert len((await client.get(f"{STORE}/versions?path=/b.md")).json()["versions"]) == 1
        with engine.begin() as conn:
            conn.execute(text("UPDATE bobos.memory_versions SET created_at = now() WHERE path = '/a.md'"))
        for i in range(3):
            await client.put(f"{STORE}/memories/a.md", json={"content": f"w{i}"})
        assert len((await client.get(f"{STORE}/versions?path=/a.md&limit=100")).json()["versions"]) == 13


async def test_store_limits(database_url, monkeypatch):
    monkeypatch.setattr(memory, "MAX_MEMORIES", 2)
    monkeypatch.setattr(memory, "MAX_STORE_BYTES", 10)
    async with running_app(make_settings(database_url)) as client:
        await make_store(client)
        assert (await client.put(f"{STORE}/memories/a.md", json={"content": "12345"})).status_code == 201
        assert (await client.put(f"{STORE}/memories/b.md", json={"content": "123"})).status_code == 201
        error(await client.put(f"{STORE}/memories/c.md", json={"content": "1"}), 409, "store_full")
        error(await client.put(f"{STORE}/memories/a.md", json={"content": "12345678"}), 409, "store_full")
        assert (await client.put(f"{STORE}/memories/a.md", json={"content": "1234567"})).status_code == 200
        await client.delete(f"{STORE}/memories/b.md")  # a deleted memory does not count
        assert (await client.put(f"{STORE}/memories/c.md", json={"content": "123"})).status_code == 201


async def test_roles_and_project_isolation(database_url):
    async with running_app(make_settings(database_url)) as client:
        await make_store(client, "default-notes")
        await client.put("/v1/memory_stores/default-notes/memories/a.md", json={"content": "secret plan"})
        inst, ada, dana, _, _ = await make_project(client)
        # A key of another project sees nothing of the default project.
        for c in (dana, ada, inst):
            assert (await c.get("/v1/memory_stores?include_archived=true")).json() == {"memory_stores": []}
            error(await c.get("/v1/memory_stores/default-notes"), 404, "store_not_found")
            error(await c.get("/v1/memory_stores/default-notes/memories/a.md"), 404, "store_not_found")
            error(await c.put("/v1/memory_stores/default-notes/memories/a.md", json={"content": "x"}),
                  404, "store_not_found")
        # The same name in another project is another store.
        r = (await dana.post("/v1/memory_stores/apply", json={"name": "default-notes"})).json()
        assert r["action"] == "create" and r["store"]["created_by"] == "dana"
        assert (await client.get("/v1/memory_stores/default-notes/memories/a.md")).json()["content"] == "secret plan"
        # A member writes memories; the version names the member.
        await dana.put("/v1/memory_stores/default-notes/memories/x.md", json={"content": "x"})
        assert (await dana.get("/v1/memory_stores/default-notes/versions")).json()["versions"][0]["member"] == "dana"
        # Archive: the creator or an admin.
        await ada.post("/v1/memory_stores/apply", json={"name": "ada-notes"})
        error(await dana.post("/v1/memory_stores/ada-notes/archive"), 403, "forbidden")
        assert (await ada.post("/v1/memory_stores/ada-notes/archive")).status_code == 200
        await dana.post("/v1/memory_stores/apply", json={"name": "dana-notes"})
        assert (await dana.post("/v1/memory_stores/dana-notes/archive")).status_code == 200
        # Delete and redact: admins only.
        error(await dana.delete("/v1/memory_stores/dana-notes"), 403, "forbidden")
        await dana.put("/v1/memory_stores/default-notes/memories/x.md", json={"content": "y"})
        old = (await dana.get("/v1/memory_stores/default-notes/versions")).json()["versions"][-1]["id"]
        error(await dana.post(f"/v1/memory_stores/default-notes/versions/{old}/redact"), 403, "forbidden")
        assert (await ada.post(f"/v1/memory_stores/default-notes/versions/{old}/redact")).status_code == 200
        assert (await ada.delete("/v1/memory_stores/dana-notes")).status_code == 204
        error(await ada.get("/v1/memory_stores/dana-notes"), 404, "store_not_found")
        # The installation key of the default project is not an admin of payments' stores by name.
        assert (await client.get("/v1/memory_stores/default-notes")).json()["created_by"] == "installation"


# -- sessions -----------------------------------------------------------------------


async def test_session_attach_validation(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await make_store(client)
        await make_store(client, "old")
        await client.post("/v1/memory_stores/old/archive")
        body = {"agent": "pr-reviewer", "message": "hi"}
        for stores in ("notes", [{"store": "notes"}, {"store": "notes"}], [{"name": "notes"}],
                       [{"store": "notes", "access": "write"}], [{"store": "notes", "instructions": "x" * 4097}],
                       [{"store": "notes", "colour": "red"}], [{"store": f"s{i}"} for i in range(9)], ["notes"]):
            error(await client.post("/v1/sessions", json={**body, "memory_stores": stores}), 422, "invalid_memory_stores")
        error(await client.post("/v1/sessions", json={**body, "memory_stores": [{"store": "nope"}]}), 404, "store_not_found")
        error(await client.post("/v1/sessions", json={**body, "memory_stores": [{"store": "old"}]}), 409, "store_archived")
        assert (await client.get("/v1/sessions")).json()["sessions"] == []  # nothing was started
        s = await start(client, "hi", [{"store": "notes", "instructions": "Keep it."}])
        assert s["memory_stores"] == [{"store": "notes", "access": "read_write", "instructions": "Keep it."}]
        plain = await start(client, "hi", None)
        assert plain["memory_stores"] == []
        await wait_idle(client, s["id"])
        await wait_idle(client, plain["id"])
        request = client.app.state.bobos.runner.requests[0]
        assert request.memory[0]["instructions"] == "Keep it." and request.memory[0]["description"] == "Team notes."
        assert client.app.state.bobos.runner.requests[1].memory == []


async def test_memory_unsupported_on_agno_backend(database_url):
    async with running_app(make_settings(database_url, sandbox_backend="agno")) as client:
        await setup_agent(client)
        await make_store(client)
        r = await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi",
                                                    "memory_stores": [{"store": "notes"}]})
        error(r, 422, "memory_unsupported")
        r = await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "memory_stores": [{"store": "notes"}]})
        error(r, 422, "memory_unsupported")


async def test_turn_writes_and_next_session_reads(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await make_store(client)
        await client.put(f"{STORE}/memories/old.md", json={"content": "old"})
        s1 = await start(client, "Learn.\nMEMORY-WRITE notes /lessons/a.md use tabs\nMEMORY-DELETE notes /old.md\n"
                                 "MEMORY-WRITE other /x.md not attached", [{"store": "notes"}])
        await wait_idle(client, s1["id"], reason="end_turn")
        updated = await events_of(client, s1["id"], "memory.updated")
        assert [e["data"] for e in updated] == [
            {"store": "notes", "created": ["/lessons/a.md"], "updated": [], "deleted": ["/old.md"]}]
        kinds = [e["type"] for e in await events_of(client, s1["id"])]
        # Memory events come before the turn ends.
        assert kinds.index("memory.updated") < kinds.index("turn.completed") < len(kinds) - 1
        assert (await client.get(f"{STORE}/memories/lessons/a.md")).json()["content"] == "use tabs"
        version = (await client.get(f"{STORE}/versions?path=/lessons/a.md")).json()["versions"][0]
        assert version["session_id"] == s1["id"] and version["member"] is None
        # The session's record of what it has: the new sha, not the deleted path.
        with client.app.state.bobos.engine.connect() as conn:
            given = conn.execute(text("SELECT given FROM bobos.session_memory WHERE session_id = :s"),
                                 {"s": s1["id"]}).scalar_one()
        assert given == {"/lessons/a.md": sha("use tabs")}
        # A second turn of the same session updates it: its own earlier write is no conflict.
        await client.post(f"/v1/sessions/{s1['id']}/messages", json={"message": "MEMORY-WRITE notes /lessons/a.md use spaces"})
        await wait_idle(client, s1["id"], reason="end_turn")
        assert [e["data"]["updated"] for e in await events_of(client, s1["id"], "memory.updated")][-1] == ["/lessons/a.md"]
        # A second session reads it.
        s2 = await start(client, "What did we learn?", [{"store": "notes", "access": "read_only"}])
        await wait_idle(client, s2["id"])
        request = client.app.state.bobos.runner.requests[-1]
        assert request.memory == [{"store_id": request.memory[0]["store_id"], "name": "notes", "access": "read_only",
                                   "description": "Team notes.", "instructions": "",
                                   "files": {"/lessons/a.md": "use spaces"}}]
        assert await events_of(client, s2["id"], "memory.updated") == []


async def test_read_only_and_archived_stores_refuse_changes(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await make_store(client)
        s = await start(client, "MEMORY-WRITE notes /x.md nope", [{"store": "notes", "access": "read_only"}])
        await wait_idle(client, s["id"], reason="end_turn")
        refused = await events_of(client, s["id"], "memory.refused")
        assert [e["data"] for e in refused] == [{"store": "notes", "path": "/x.md", "reason": "read_only"}]
        # A runtime that reports the change anyway: the server refuses it itself.
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "MEMORY-FORCE notes /x.md nope"})
        await wait_idle(client, s["id"], reason="end_turn")
        assert [e["data"]["reason"] for e in await events_of(client, s["id"], "memory.refused")] == ["read_only"] * 2
        error(await client.get(f"{STORE}/memories/x.md"), 404, "not_found")
        # An archived store: the next turn gets it read only, and its changes are refused.
        rw = await start(client, "hi", [{"store": "notes"}])
        await wait_idle(client, rw["id"])
        await client.post(f"{STORE}/archive")
        await client.post(f"/v1/sessions/{rw['id']}/messages", json={"message": "MEMORY-FORCE notes /y.md nope"})
        await wait_idle(client, rw["id"], reason="end_turn")
        assert client.app.state.bobos.runner.requests[-1].memory[0]["access"] == "read_only"
        assert [e["data"] for e in await events_of(client, rw["id"], "memory.refused")] == [
            {"store": "notes", "path": "/y.md", "reason": "read_only"}]
        error(await client.get(f"{STORE}/memories/y.md"), 404, "not_found")


async def test_runtime_reports_and_server_checks(database_url, monkeypatch):
    """Invalid paths and sizes are refused again on the server; the runtime's own conflicts,
    refusals and skipped stores become events; store limits refuse with store_full."""
    monkeypatch.setattr(memory, "MAX_MEMORIES", 1)
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await make_store(client)
        s = await start(client, "MEMORY-FORCE notes /.bobos/x a\nMEMORY-FORCE notes relative.md a\n"
                                "MEMORY-WRITE notes /ok.md fine\nMEMORY-WRITE notes /second.md full",
                        [{"store": "notes"}])
        await wait_idle(client, s["id"], reason="end_turn")
        refused = [e["data"] for e in await events_of(client, s["id"], "memory.refused")]
        assert refused == [{"store": "notes", "path": "/.bobos/x", "reason": "invalid path"},
                           {"store": "notes", "path": "relative.md", "reason": "invalid path"},
                           {"store": "notes", "path": "/second.md", "reason": "store_full"}]
        assert [m["path"] for m in (await client.get(f"{STORE}/memories")).json()["memories"]] == ["/ok.md"]
        # What the runtime reports itself, and a change that is too large after all.
        store_id = (await client.get(STORE)).json()["id"]
        runner = client.app.state.bobos.runner
        original = FakeRunner._memory

        def report(request):
            return {"changes": [{"store_id": store_id, "path": "/ok.md", "content": "x" * 102_401},
                                {"store_id": "memstore_other", "path": "/z.md", "content": "z"},
                                {"store_id": store_id, "path": "/ok.md", "content": 5}],
                    "conflicts": [{"store_id": store_id, "path": "/c.md"}],
                    "refused": [{"store_id": store_id, "path": "/link", "reason": "not a regular file"}],
                    "skipped": [{"store_id": store_id, "reason": "folder missing"}, "garbage"]}

        monkeypatch.setattr(FakeRunner, "_memory", staticmethod(report))
        await client.post(f"/v1/sessions/{s['id']}/messages", json={"message": "go"})
        await wait_idle(client, s["id"], reason="end_turn")
        monkeypatch.setattr(FakeRunner, "_memory", original)
        events = [(e["type"], e["data"]) for e in await events_of(client, s["id"]) if e["type"].startswith("memory.")][4:]
        assert events == [
            ("memory.conflict", {"store": "notes", "path": "/c.md"}),
            ("memory.refused", {"store": "notes", "path": "/link", "reason": "not a regular file"}),
            ("memory.refused", {"store": "notes", "reason": "folder missing"}),
            ("memory.refused", {"store": "notes", "path": "/ok.md", "reason": "larger than 100 KB"}),
            ("memory.refused", {"store": "notes", "path": "/ok.md", "reason": "not UTF-8 text"}),
        ]
        assert runner.turns[s["id"]] == 2
        assert (await client.get(f"{STORE}/memories/ok.md")).json()["content"] == "fine"


async def test_conflict_the_store_wins(database_url):
    async with running_app(make_settings(database_url), runner=FakeRunner(approval_call_id="call_fixed")) as client:
        await setup_agent(client)
        await make_store(client)
        await client.put(f"{STORE}/memories/shared.md", json={"content": "v1"})
        s = await start(client, "APPROVAL\nMEMORY-WRITE notes /shared.md mine\nMEMORY-WRITE notes /new.md mine\n"
                                "MEMORY-WRITE notes /free.md mine", [{"store": "notes"}])
        s = await wait_idle(client, s["id"], reason="awaiting_approval")
        # Between delivery and the end of the turn, someone else writes.
        await client.put(f"{STORE}/memories/shared.md", json={"content": "theirs"})
        await client.put(f"{STORE}/memories/new.md", json={"content": "theirs too"})
        approval = s["pending_approvals"][0]["id"]
        await client.post(f"/v1/sessions/{s['id']}/approvals/{approval}", json={"decision": "allow"})
        await wait_idle(client, s["id"], reason="end_turn")
        conflicts = [e["data"] for e in await events_of(client, s["id"], "memory.conflict")]
        assert conflicts == [{"store": "notes", "path": "/shared.md"}, {"store": "notes", "path": "/new.md"}]
        assert [e["data"]["created"] for e in await events_of(client, s["id"], "memory.updated")] == [["/free.md"]]
        assert (await client.get(f"{STORE}/memories/shared.md")).json()["content"] == "theirs"
        assert (await client.get(f"{STORE}/memories/new.md")).json()["content"] == "theirs too"


async def test_session_writes_are_redacted(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)  # BOB_API_KEY = bob-key-123456
        await make_store(client)
        s = await start(client, "MEMORY-WRITE notes /s.md the key is ${BOB_API_KEY}.", [{"store": "notes"}])
        await wait_idle(client, s["id"], reason="end_turn")
        got = (await client.get(f"{STORE}/memories/s.md")).json()
        assert got["content"] == "the key is [secret:BOB_API_KEY]." and got["sha256"] == sha(got["content"])
        with client.app.state.bobos.engine.connect() as conn:
            stored = conn.execute(text("SELECT string_agg(coalesce(content, ''), '') FROM bobos.memory_versions")).scalar()
        assert "bob-key-123456" not in stored
        # A write through the API is stored as given.
        await client.put(f"{STORE}/memories/api.md", json={"content": "bob-key-123456"})
        assert (await client.get(f"{STORE}/memories/api.md")).json()["content"] == "bob-key-123456"


async def test_memory_failure_keeps_the_turn(database_url, monkeypatch):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await make_store(client)

        def broken(*args, **kwargs):
            raise RuntimeError("database down")

        monkeypatch.setattr(client.app.state.bobos.memory, "apply_turn", broken)
        s = await start(client, "MEMORY-WRITE notes /a.md x", [{"store": "notes"}])
        s = await wait_idle(client, s["id"], reason="end_turn")
        completed = (await events_of(client, s["id"], "turn.completed"))[0]["data"]
        assert completed["warnings"] == ["The memory changes of this turn were not saved: RuntimeError"]
        assert completed["workspace"]["changed_files"] and s["turns"] == 1
        assert (await client.get(f"/v1/sessions/{s['id']}/result")).json()["answer"]


async def test_delete_store_in_use_and_session_delete(database_url):
    async with running_app(make_settings(database_url)) as client:
        await setup_agent(client)
        await make_store(client)
        s = await start(client, "hi", [{"store": "notes"}])
        await wait_idle(client, s["id"])
        error(await client.delete(STORE), 409, "store_in_use")
        await client.post(f"/v1/sessions/{s['id']}/archive")
        assert (await client.delete(STORE)).status_code == 204
        error(await client.get(STORE), 404, "store_not_found")
        # An ended session still shows the store it had.
        assert (await client.get(f"/v1/sessions/{s['id']}")).json()["memory_stores"][0]["store"] == "notes"
        await make_store(client)
        s2 = await start(client, "hi", [{"store": "notes"}])
        await wait_idle(client, s2["id"])
        assert (await client.delete(f"/v1/sessions/{s2['id']}")).status_code == 204
        with client.app.state.bobos.engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM bobos.session_memory")).scalar() == 0
        assert (await client.delete(STORE)).status_code == 204


# -- deployments ----------------------------------------------------------------------


async def test_deployment_memory_stores(database_url):
    async with running_app(deployment_settings(database_url)) as client:
        await setup_agent(client)
        body = {**DEPLOYMENT, "memory_stores": [{"store": "notes", "access": "read_only"}]}
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=body)).json()
        assert "memory store notes does not exist yet" in r["warnings"]
        error(await client.post("/v1/deployments/apply", json=body), 404, "store_not_found")
        error(await client.post("/v1/deployments/apply", json={**body, "memory_stores": [{"store": "notes"}] * 2}),
              422, "invalid_memory_stores")
        await make_store(client)
        r = (await client.post("/v1/deployments/apply", json=body)).json()
        assert r["action"] == "create"
        dep = (await client.get("/v1/deployments/nightly-review")).json()
        assert dep["memory_stores"] == [{"store": "notes", "access": "read_only", "instructions": None}]
        r = (await client.post("/v1/deployments/apply", json={**body, "memory_stores": [{"store": "notes"}]})).json()
        assert r["changes"] == ["memory_stores"]
        assert (await client.post("/v1/deployments/apply", json={**body, "memory_stores": [{"store": "notes"}]})).json()["action"] == "unchanged"
        due(client)
        [run] = await fire(client)
        session = await wait_idle(client, run["session_id"])
        assert session["memory_stores"] == [{"store": "notes", "access": "read_write", "instructions": None}]
        # An archived store fails the run and pauses the deployment.
        await client.post(f"{STORE}/archive")
        due(client)
        [run] = await fire(client)
        assert run["error"]["code"] == "store_archived" and run["session_id"] is None
        dep = (await client.get("/v1/deployments/nightly-review")).json()
        assert dep["state"] == "paused" and dep["paused_reason"]["error"]["code"] == "store_archived"
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=body)).json()
        assert "memory store notes is archived" in r["warnings"]
        error(await client.post("/v1/deployments/apply", json={**body, "description": "x"}), 409, "store_archived")


async def test_deployment_without_memory_is_unchanged(database_url):
    async with running_app(deployment_settings(database_url)) as client:
        await setup_agent(client)
        assert (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()["action"] == "create"
        with client.app.state.bobos.engine.begin() as conn:  # as a deployment applied before step 8
            conn.execute(text("UPDATE bobos.deployments SET memory_stores = NULL"))
        assert (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()["action"] == "unchanged"
        assert (await client.get("/v1/deployments/nightly-review")).json()["memory_stores"] == []


def test_old_sessions_have_no_memory_stores():
    from bobos_server.sessions import public

    row = {"id": "s", "project": "default", "created_by": "i", "created_by_name": "i", "title": None, "agent": "a",
           "agent_version": 1, "environment": "default", "repository": None, "state": "idle", "reason": None,
           "pending_approvals": [], "turns": 0, "usage": {}, "memory_stores": None, "created_at": db.now(),
           "updated_at": db.now(), "last_seq": 0}
    assert public(row)["memory_stores"] == []
