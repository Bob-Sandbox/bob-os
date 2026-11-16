"""Scheduled deployments: apply and its checks, firing, the run records, pause and unpause
without backfill, manual runs, the failure rules, archive, and the owner. Postgres and the fake
runner. The poller's own loop is slowed down; each test fires by calling `fire_due` itself."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from sqlalchemy import text

from bobos_server import db
from conftest import make_settings, running_app
from test_api import AGENT, setup_agent, wait_idle
from test_projects import error, make_project

DEPLOYMENT = {
    "name": "nightly-review",
    "description": "Reviews every night.",
    "agent": "pr-reviewer",
    "schedule": {"cron": "0 2 * * *", "timezone": "America/Chicago"},
    "message": "Review the open pull requests.",
}


def settings(database_url):
    return make_settings(database_url, deployment_poll_seconds=3600)


def due(client, name="nightly-review", ago=timedelta(seconds=5)):
    """Make the deployment due now (as if its time came `ago` ago)."""
    with client.app.state.bobos.engine.begin() as conn:
        conn.execute(text("UPDATE bobos.deployments SET next_run_at = :t WHERE name = :n"),
                     {"t": db.now() - ago, "n": name})


async def fire(client):
    return await client.app.state.bobos.deployments.fire_due()


async def test_apply_checks_and_dry_run(database_url):
    async with running_app(settings(database_url)) as client:
        # A dry run before the agent exists warns, so a folder can apply both together.
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=DEPLOYMENT)).json()
        assert r["action"] == "create" and r["dry_run"] and "agent pr-reviewer does not exist" in r["warnings"][0]
        assert (await client.get("/v1/deployments")).json()["deployments"] == []
        error(await client.post("/v1/deployments/apply", json=DEPLOYMENT), 422, "unknown_agent")
        await setup_agent(client)
        for cron in ("61 * * * *", "* * * * * *", "", "@daily", "every day"):
            message = error(await client.post("/v1/deployments/apply",
                                              json={**DEPLOYMENT, "schedule": {"cron": cron}}), 422, "invalid_schedule")
            assert "five-field" in message, cron
        error(await client.post("/v1/deployments/apply", json={
            **DEPLOYMENT, "schedule": {"cron": "0 2 * * *", "timezone": "Mars/Olympus"}}), 422, "invalid_schedule")
        error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "environment": "nope"}),
              422, "unknown_environment")
        error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "colour": "red"}), 422, "unknown_key")
        error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "name": "Bad Name"}), 422, "invalid_name")
        error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "message": " "}), 422, "invalid_request")
        error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "repository": {"url": "http://x"}}),
              422, "invalid_repository")

        r = (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r == {"name": "nightly-review", "action": "create", "changes": [], "agent_version": 1, "warnings": []}
        r = (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["action"] == "unchanged"
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["state"] == "active" and got["agent_version"] == 1 and got["environment"] == "default"
        assert got["schedule"] == {"cron": "0 2 * * *", "timezone": "America/Chicago"}
        assert got["owner"] == {"id": "installation", "name": "installation"}
        # 02:00 in Chicago is 07:00 or 08:00 UTC, depending on daylight saving time.
        assert len(got["upcoming_runs_at"]) == 5 and got["next_run_at"] == got["upcoming_runs_at"][0]
        assert all(t[11:16] in ("07:00", "08:00") for t in got["upcoming_runs_at"])
        r = (await client.post("/v1/deployments/apply", json={
            **DEPLOYMENT, "schedule": {"cron": "*/5 * * * *"}, "message": "Other."})).json()
        assert r["action"] == "update" and r["changes"] == ["message", "schedule"]
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["schedule"] == {"cron": "*/5 * * * *", "timezone": "UTC"} and got["next_run_at"][14:16] in (
            "00", "05", "10", "15", "20", "25", "30", "35", "40", "45", "50", "55")
        assert (await client.get("/v1/deployments/nope")).status_code == 404
        listed = (await client.get("/v1/deployments")).json()["deployments"]
        assert [d["name"] for d in listed] == ["nightly-review"]


async def test_firing_starts_a_session_and_links_its_run(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json={
            **DEPLOYMENT, "repository": {"url": "https://github.com/octocat/Hello-World", "push": "off"}})
        assert await fire(client) == []  # not due yet
        due(client)
        runs = await fire(client)
        assert len(runs) == 1 and runs[0]["trigger"] == "schedule" and runs[0]["error"] is None
        assert runs[0]["scheduled_at"] is not None and runs[0]["agent_version"] == 1
        session = await wait_idle(client, runs[0]["session_id"])
        assert session["agent"] == "pr-reviewer" and session["agent_version"] == 1
        assert session["repository"] == {"url": "https://github.com/octocat/Hello-World", "push": "off"}
        assert session["created_by"]["name"] == "installation"
        events = (await client.get(f"/v1/sessions/{session['id']}/events")).json()["events"]
        assert events[0]["type"] == "user.message" and events[0]["data"]["text"] == DEPLOYMENT["message"]
        listed = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert [r["id"] for r in listed] == [runs[0]["id"]]
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["next_run_at"] > db.iso(db.now())
        assert await fire(client) == []  # the next time is in the future


async def test_one_occurrence_fires_once(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        due(client)
        results = await asyncio.gather(*(fire(client) for _ in range(4)))
        assert sum(len(r) for r in results) == 1
        runs = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert len(runs) == 1
        await wait_idle(client, runs[0]["session_id"])


async def test_missed_occurrences_are_not_made_up(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        # The server was down at the fire time: the occurrence is skipped, and the next one is set.
        due(client, ago=timedelta(hours=3))
        assert await fire(client) == []
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["next_run_at"] > db.iso(db.now())
        assert (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"] == []


async def test_a_long_poll_interval_does_not_skip_late_occurrences(database_url):
    # With a poll every 120 s an occurrence is claimed up to 120 s late; it still fires.
    async with running_app(make_settings(database_url, deployment_poll_seconds=120)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        due(client, ago=timedelta(seconds=100))
        [run] = await fire(client)
        assert run["session_id"]
        await wait_idle(client, run["session_id"])
        due(client, ago=timedelta(seconds=300))
        assert await fire(client) == []


async def test_pause_unpause_without_backfill_and_run_now_while_paused(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "schedule": {"cron": "* * * * *"}})
        paused = (await client.post("/v1/deployments/nightly-review/pause")).json()
        assert paused["state"] == "paused" and paused["paused_reason"] == {"type": "manual"}
        assert paused["next_run_at"] is None
        assert (await client.get("/v1/deployments/nightly-review")).json()["upcoming_runs_at"] == []
        assert await fire(client) == []
        # A manual run works while paused.
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        assert run["trigger"] == "manual" and run["scheduled_at"] is None and run["session_id"]
        await wait_idle(client, run["session_id"])
        assert (await client.get("/v1/deployments/nightly-review")).json()["state"] == "paused"
        # Unpause resumes at the next occurrence after now: nothing missed while paused fires.
        active = (await client.post("/v1/deployments/nightly-review/unpause")).json()
        assert active["state"] == "active" and active["paused_reason"] is None
        assert active["next_run_at"] > db.iso(db.now())
        assert await fire(client) == []
        assert len((await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]) == 1


async def test_failures_transient_and_unfixable(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        # A missing secret fails the run; the schedule stays active and fires again next time.
        assert (await client.delete("/v1/secrets/BOB_API_KEY")).status_code == 204
        due(client)
        [run] = await fire(client)
        assert run["session_id"] is None and run["error"]["code"] == "missing_bob_api_key"
        assert (await client.get("/v1/deployments/nightly-review")).json()["state"] == "active"
        await client.put("/v1/secrets/BOB_API_KEY", json={"value": "bob-key-123456"})
        # An archived agent cannot be fixed by the next firing: the run fails and the deployment pauses.
        assert (await client.post("/v1/agents/pr-reviewer/archive")).status_code == 200
        due(client)
        [run] = await fire(client)
        assert run["error"]["code"] == "agent_archived"
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["state"] == "paused" and got["next_run_at"] is None
        assert got["paused_reason"] == {"type": "error", "error": run["error"], "run_id": run["id"]}
        failed = (await client.get("/v1/deployments/nightly-review/runs?failed=true")).json()["runs"]
        assert [r["error"]["code"] for r in failed] == ["agent_archived", "missing_bob_api_key"]


async def test_archived_environment_pauses(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/environments/apply", json={"name": "py"})
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "environment": "py"})
        await client.post("/v1/environments/py/archive")
        due(client)
        [run] = await fire(client)
        assert run["error"]["code"] == "environment_archived"
        assert (await client.get("/v1/deployments/nightly-review")).json()["state"] == "paused"


async def test_archive_is_final(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        archived = (await client.post("/v1/deployments/nightly-review/archive")).json()
        assert archived["state"] == "archived" and archived["next_run_at"] is None
        assert (await client.post("/v1/deployments/nightly-review/archive")).json()["state"] == "archived"
        for action in ("pause", "unpause", "run"):
            error(await client.post(f"/v1/deployments/nightly-review/{action}"), 409, "deployment_archived")
        error(await client.post("/v1/deployments/apply", json=DEPLOYMENT), 409, "deployment_archived")
        due(client)
        assert await fire(client) == []
        assert (await client.get("/v1/deployments/nightly-review")).json()["state"] == "archived"


async def test_reapply_moves_to_the_latest_agent_version(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        changed = json.loads(json.dumps(AGENT))
        changed["instructions"] = "You review code carefully."
        assert (await client.post("/v1/agents/apply", json=changed)).json()["version"] == 2
        # The deployment keeps its pinned version until it is applied again.
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        assert run["agent_version"] == 1
        assert (await wait_idle(client, run["session_id"]))["agent_version"] == 1
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=DEPLOYMENT)).json()
        assert r["action"] == "update" and r["changes"] == ["agent_version"] and r["agent_version"] == 2
        r = (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["action"] == "update" and r["agent_version"] == 2
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        assert run["agent_version"] == 2
        assert (await wait_idle(client, run["session_id"]))["agent_version"] == 2


async def test_owner_roles_and_revoked_owner(database_url):
    async with running_app(settings(database_url)) as client:
        inst, ada, dana, ada_key, dana_key = await make_project(client)
        assert (await dana.post("/v1/agents/apply", json=AGENT)).status_code == 200
        assert (await dana.put("/v1/me/secrets/BOB_API_KEY", json={"value": "dana-key-123456"})).status_code == 200
        eve = (await inst.post("/v1/keys", json={"name": "eve", "role": "member"})).json()
        from test_projects import as_key
        eve_client = as_key(client, eve["token"])
        r = (await dana.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["action"] == "create"
        got = (await dana.get("/v1/deployments/nightly-review")).json()
        assert got["owner"] == {"id": dana_key["id"], "name": "dana"} and got["project"] == "payments"
        # Another project does not see it.
        assert (await client.get("/v1/deployments/nightly-review")).status_code == 404
        # Another member cannot pause, run or archive it; an admin can.
        for action in ("pause", "run", "archive", "unpause"):
            error(await eve_client.post(f"/v1/deployments/nightly-review/{action}"), 403, "forbidden")
        assert (await ada.post("/v1/deployments/nightly-review/pause")).json()["state"] == "paused"
        # A manual run by an admin starts the session as the owner, with the owner's secrets.
        run = (await ada.post("/v1/deployments/nightly-review/run")).json()
        session = await wait_idle(dana, run["session_id"])
        assert session["created_by"] == {"id": dana_key["id"], "name": "dana"}
        await ada.post("/v1/deployments/nightly-review/unpause")
        # The owner's key is revoked: the next firing fails and pauses the deployment.
        assert (await ada.delete(f"/v1/keys/{dana_key['id']}")).status_code == 204
        due(client)
        [run] = await fire(client)
        assert run["error"]["code"] == "owner_revoked" and "dana" in run["error"]["message"]
        got = (await ada.get("/v1/deployments/nightly-review")).json()
        assert got["state"] == "paused" and got["paused_reason"]["error"]["code"] == "owner_revoked"
        # Applying it again makes the applier the owner.
        r = (await ada.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["action"] == "update" and r["changes"] == ["owner"]
        assert (await ada.get("/v1/deployments/nightly-review")).json()["owner"]["name"] == "ada"


async def test_the_poller_fires_by_itself(database_url):
    async with running_app(make_settings(database_url, deployment_poll_seconds=0.2)) as client:
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        due(client)
        for _ in range(100):
            runs = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
            if runs:
                break
            await asyncio.sleep(0.1)
        assert len(runs) == 1 and runs[0]["session_id"]
        await wait_idle(client, runs[0]["session_id"])
