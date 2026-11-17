"""Scheduled deployments: apply and its checks, firing, the run records, pause and unpause
without backfill, manual runs, the failure rules, archive, and the owner. Postgres and the fake
runner. The poller's own loop is slowed down; each test fires by calling `fire_due` itself."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from sqlalchemy import text

from bobos_server import db
from bobos_server.errors import ApiError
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
        # 02:00 in Chicago is 07:00 or 08:00 UTC, depending on daylight saving time.
        assert len(r["upcoming_runs_at"]) == 5 and all(t[11:16] in ("07:00", "08:00") for t in r["upcoming_runs_at"])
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


async def test_late_firings_while_the_server_is_up_are_not_skipped(database_url):
    # Only downtime skips an occurrence: one that fell due while this server polled fires, however late.
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        deps.polling_since = db.now() - timedelta(hours=1)
        due(client, ago=timedelta(minutes=20))
        [run] = await fire(client)
        await wait_idle(client, run["session_id"])
        due(client, ago=timedelta(hours=2))  # before the server started
        assert await fire(client) == []


def slow_sessions(client, started: asyncio.Event, release: asyncio.Event):
    """Make every session start wait until `release` is set."""
    manager = client.app.state.bobos.sessions
    create = manager.create

    async def slow(who, body, **kwargs):
        started.set()
        await release.wait()
        return await create(who, body, **kwargs)

    manager.create = slow


async def test_the_poller_does_not_wait_for_a_firing_and_bounds_them(database_url):
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        deps.max_concurrent = 1
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "name": "second"})
        started, release = asyncio.Event(), asyncio.Event()
        slow_sessions(client, started, release)
        due(client)
        due(client, "second")
        [first] = await asyncio.wait_for(deps.poll(), 5)  # returns while the session start waits
        await asyncio.wait_for(started.wait(), 5)
        # No free slot: the other deployment stays due; it is neither fired nor skipped.
        assert await deps.poll() == []
        waiting = (await client.get("/v1/deployments/second")).json()
        assert waiting["next_run_at"] < db.iso(db.now())
        runs = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert len(runs) == 1 and runs[0]["session_id"] is None and runs[0]["error"] is None  # written first
        release.set()
        run = await first
        assert run["session_id"]
        [later] = await fire(client)
        assert later["deployment"] == "second" and later["session_id"]
        await wait_idle(client, run["session_id"])
        await wait_idle(client, later["session_id"])


async def test_every_claimed_firing_ends_with_a_run(database_url, monkeypatch):
    from bobos_server import deployments

    monkeypatch.setattr(deployments, "RETRY_DELAYS", (0.01, 0.01))
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        # The first write of the result fails: it is written again.
        finish, calls = deps._finish, []

        def flaky(*args):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("database gone for a moment")
            return finish(*args)

        deps._finish = flaky
        due(client)
        [run] = await fire(client)
        assert len(calls) == 2 and run["session_id"]
        stored = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert stored[0]["session_id"] == run["session_id"]
        await wait_idle(client, run["session_id"])
        deps._finish = finish
        # A shutdown during the session start still records the run.
        started, release = asyncio.Event(), asyncio.Event()
        slow_sessions(client, started, release)
        due(client)
        [task] = await deps.poll()
        await asyncio.wait_for(started.wait(), 5)
        await deps.stop()
        assert task.cancelled()
        [interrupted, _] = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert interrupted["session_id"] is None and interrupted["error"]["code"] == "run_interrupted"
        # A run that nothing completes any more (the server stopped hard) is settled as failed.
        with client.app.state.bobos.engine.begin() as conn:
            conn.execute(text("INSERT INTO bobos.deployment_runs VALUES ('drun_stale', 'default', 'nightly-review',"
                              " 'schedule', now(), 1, NULL, NULL, now() - interval '1 hour')"))
        assert await asyncio.to_thread(deps.settle_stale, db.now() - timedelta(minutes=2)) == 1
        runs = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert next(r for r in runs if r["id"] == "drun_stale")["error"]["code"] == "run_interrupted"


async def test_a_run_whose_result_write_fails_reads_its_session(database_url, monkeypatch):
    from bobos_server import deployments

    monkeypatch.setattr(deployments, "RETRY_DELAYS", (0.01, 0.01))
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        finish = deps._finish

        def broken(*args):
            raise RuntimeError("database gone")

        deps._finish = broken
        # The turn's start linked the session to the run: a new read of the run finds it.
        r = await client.post("/v1/deployments/nightly-review/run")
        assert r.status_code == 200, r.text
        run = r.json()
        assert run["session_id"] and run["error"] is None
        [stored] = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert stored["session_id"] == run["session_id"] and stored["error"] is None
        await wait_idle(client, run["session_id"])
        # No session started: the run cannot be read as started, so it is still a 500.
        await client.delete("/v1/secrets/BOB_API_KEY")
        error(await client.post("/v1/deployments/nightly-review/run"), 500, "run_not_recorded")
        deps._finish = finish


async def test_a_run_with_a_session_never_gets_an_error(database_url):
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        manager = deps.sessions
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        create = manager.create
        started, release = asyncio.Event(), asyncio.Event()

        async def then_wait(who, body, **kwargs):
            session = await create(who, body, **kwargs)
            started.set()
            await release.wait()
            return session

        # The firing is cancelled after the turn started: the run keeps its session.
        manager.create = then_wait
        due(client)
        [task] = await deps.poll()
        await asyncio.wait_for(started.wait(), 5)
        await deps.stop()
        assert task.cancelled()
        [run] = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert run["session_id"] and run["error"] is None
        await wait_idle(client, run["session_id"])

        # An error after the turn started is not recorded, and does not pause the deployment.
        async def then_fail(who, body, **kwargs):
            await create(who, body, **kwargs)
            raise ApiError(409, "agent_archived", "after the start")

        manager.create = then_fail
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        assert run["session_id"] and run["error"] is None
        assert (await client.get("/v1/deployments/nightly-review")).json()["state"] == "active"
        manager.create = create
        await wait_idle(client, run["session_id"])


async def test_a_run_completed_as_failed_starts_no_turn(database_url):
    # The firing is cancelled while the write that starts the turn still runs in its thread: the
    # run is completed as failed first, so that write must not link the run and start the turn.
    import threading

    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        manager = deps.sessions
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        append = manager.store.append
        entered, go, finished = threading.Event(), threading.Event(), threading.Event()

        def held(session_id, items, updates, expect_run, fn, open_project, then):
            if then is None:
                return append(session_id, items, updates, expect_run, fn, open_project, then)
            link = then

            def then(conn):  # inside the transaction, before the link
                entered.set()
                go.wait(10)
                link(conn)

            try:
                return append(session_id, items, updates, expect_run, fn, open_project, then)
            finally:
                finished.set()

        manager.store.append = held
        due(client)
        [task] = await deps.poll()
        assert await asyncio.to_thread(entered.wait, 5)
        await deps.stop()
        assert task.cancelled()
        go.set()
        assert await asyncio.to_thread(finished.wait, 5)
        manager.store.append = append
        [run] = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert run["session_id"] is None and run["error"]["code"] == "run_interrupted"
        with client.app.state.bobos.engine.connect() as conn:
            session = conn.execute(text("SELECT state, run_id, last_seq FROM bobos.sessions")).one()
        assert session == ("idle", None, 0)  # written, but no turn started
        assert manager._requests == {}


async def test_the_stale_run_sweep_completes_only_runs_without_a_session(database_url):
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        with client.app.state.bobos.engine.begin() as conn:
            conn.execute(text("INSERT INTO bobos.deployment_runs VALUES"
                              " ('drun_linked', 'default', 'nightly-review', 'schedule', now(), 1, 'sesn_x', NULL,"
                              " now() - interval '1 hour'), ('drun_lost', 'default', 'nightly-review', 'schedule',"
                              " now(), 1, NULL, NULL, now() - interval '1 hour')"))
        assert await asyncio.to_thread(deps.settle_stale, db.now() - timedelta(minutes=2)) == 1
        runs = {r["id"]: r for r in (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]}
        assert runs["drun_linked"]["session_id"] == "sesn_x" and runs["drun_linked"]["error"] is None
        assert runs["drun_lost"]["error"]["code"] == "run_interrupted"
        assert "No session started" in runs["drun_lost"]["error"]["message"]
        # A session body cannot link itself to a run: only a firing passes its run id.
        _, run = await asyncio.to_thread(deps._begin, "default", "nightly-review", "manual", None)
        deps._live_runs.discard(run["id"])
        s = (await client.post("/v1/sessions", json={"agent": "pr-reviewer", "message": "hi", "run_id": run["id"]})).json()
        await wait_idle(client, s["id"])
        runs = {r["id"]: r for r in (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]}
        assert runs[run["id"]]["session_id"] is None


async def test_a_pause_after_the_claim_stops_the_firing(database_url):
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        due(client)
        [claimed] = await asyncio.to_thread(deps.claim_due, db.now(), 10, db.now() - timedelta(hours=1))
        await client.post("/v1/deployments/nightly-review/pause")
        assert await deps.fire(claimed["project"], claimed["name"], "schedule", claimed["scheduled_at"]) is None
        assert (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"] == []


async def test_impossible_and_overlong_schedules_are_refused(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        for path in ("/v1/deployments/apply?dry_run=true", "/v1/deployments/apply"):
            message = error(await client.post(path, json={**DEPLOYMENT, "schedule": {"cron": "0 0 30 2 *"}}),
                            422, "invalid_schedule")
            assert "never fires" in message
            error(await client.post(path, json={**DEPLOYMENT, "schedule": {"cron": "1,2,3,4,5,6,7,8,9,10,11,12,13,14,"
                  "15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45 * * * *"}}),
                  422, "invalid_schedule")
        assert (await client.get("/v1/deployments")).json()["deployments"] == []


async def test_a_deployment_without_a_schedule(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        # A file that forgot its schedule is still an error, and so is a schedule without a cron key.
        missing = {k: v for k, v in DEPLOYMENT.items() if k != "schedule"}
        for body in (missing, {**DEPLOYMENT, "schedule": {"timezone": "UTC"}}, {**DEPLOYMENT, "schedule": "daily"},
                     {**DEPLOYMENT, "schedule": {"cron": None, "timezone": "Mars/Olympus"}}):
            error(await client.post("/v1/deployments/apply", json=body), 422, "invalid_schedule")
        error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "schedule": {"cron": None, "tz": "UTC"}}),
              422, "unknown_key")
        unscheduled = {**DEPLOYMENT, "schedule": None}
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=unscheduled)).json()
        assert r["action"] == "create" and r["upcoming_runs_at"] == []
        assert (await client.post("/v1/deployments/apply", json=unscheduled)).json()["action"] == "create"
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["schedule"] == {"cron": None, "timezone": "UTC"} and got["state"] == "active"
        assert got["next_run_at"] is None and got["upcoming_runs_at"] == []
        listed = (await client.get("/v1/deployments")).json()["deployments"]
        assert listed[0]["schedule"] == {"cron": None, "timezone": "UTC"} and listed[0]["next_run_at"] is None
        # What get shows applies unchanged; a time zone alone is a change.
        r = (await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "schedule": got["schedule"]})).json()
        assert r["action"] == "unchanged"
        r = (await client.post("/v1/deployments/apply", json={
            **DEPLOYMENT, "schedule": {"cron": None, "timezone": "America/Chicago"}})).json()
        assert r["changes"] == ["schedule"]
        # The scheduler never fires it, even with a due time in the row.
        due(client)
        assert await fire(client) == []
        # Pause, unpause, run and archive work; unpause keeps next_run_at null.
        assert (await client.post("/v1/deployments/nightly-review/pause")).json()["state"] == "paused"
        active = (await client.post("/v1/deployments/nightly-review/unpause")).json()
        assert active["state"] == "active" and active["next_run_at"] is None
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        assert run["session_id"] and run["error"] is None
        await wait_idle(client, run["session_id"])
        # From null to a cron, and back.
        r = (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["changes"] == ["schedule"]
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["next_run_at"] is not None and len(got["upcoming_runs_at"]) == 5
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=unscheduled)).json()
        assert r["changes"] == ["schedule"] and r["upcoming_runs_at"] == []
        assert (await client.post("/v1/deployments/apply", json=unscheduled)).json()["changes"] == ["schedule"]
        got = (await client.get("/v1/deployments/nightly-review")).json()
        assert got["next_run_at"] is None and got["upcoming_runs_at"] == []
        # Paused, it changes to a cron: unpause then sets the next time.
        await client.post("/v1/deployments/nightly-review/pause")
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        assert (await client.post("/v1/deployments/nightly-review/unpause")).json()["next_run_at"] is not None
        assert (await client.post("/v1/deployments/apply", json=unscheduled)).json()["changes"] == ["schedule"]
        assert (await client.post("/v1/deployments/nightly-review/archive")).json()["state"] == "archived"


def test_daylight_saving_time():
    from datetime import datetime

    import pytz

    from bobos_server.deployments import next_after, upcoming

    chicago = pytz.timezone("America/Chicago")
    # Spring forward (2027-03-14): 02:30 does not exist; it fires at the next valid time, 03:00 CDT.
    before = chicago.localize(datetime(2027, 3, 13, 12, 0))
    spring = next_after("30 2 * * *", "America/Chicago", before)
    assert spring.astimezone(chicago).strftime("%m-%d %H:%M %Z") == "03-14 03:00 CDT"
    assert next_after("30 2 * * *", "America/Chicago", spring).astimezone(chicago).strftime("%m-%d %H:%M") == "03-15 02:30"
    # Fall back (2027-11-07): 01:30 happens twice, and fires twice.
    times = upcoming("30 1 * * *", "America/Chicago", chicago.localize(datetime(2027, 11, 6, 12, 0)), 3)
    assert [t.astimezone(chicago).strftime("%m-%d %H:%M %Z") for t in times] == [
        "11-07 01:30 CDT", "11-07 01:30 CST", "11-08 01:30 CST"]


async def test_the_message_is_redacted_as_in_sessions(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.put("/v1/secrets/DEPLOY_TOKEN", json={"value": "tok-very-secret-123"})
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "message": "Use tok-very-secret-123 here.",
                                                         "description": "with tok-very-secret-123"})
        got = (await client.get("/v1/deployments/nightly-review")).text
        listed = (await client.get("/v1/deployments")).text
        for body in (got, listed):
            assert "tok-very-secret-123" not in body and "[secret:DEPLOY_TOKEN]" in body
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        session = await wait_idle(client, run["session_id"])
        assert "tok-very-secret-123" not in json.dumps(session)


async def test_the_context_goes_with_each_run(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        context = {"team": "web", "labels": ["bug", "p1"], "limit": 5}
        r = (await client.post("/v1/deployments/apply?dry_run=true", json={**DEPLOYMENT, "context": context})).json()
        assert r["action"] == "create"
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "context": context})
        assert (await client.get("/v1/deployments/nightly-review")).json()["context"] == context
        due(client)
        runs = await fire(client)
        events = (await client.get(f"/v1/sessions/{runs[0]['session_id']}/events")).json()["events"]
        text_ = events[0]["data"]["text"]
        assert text_.startswith(DEPLOYMENT["message"] + "\n\nContext for this run (from deployment nightly-review):\n```json\n")
        assert json.loads(text_.split("```json\n")[1].split("\n```")[0]) == context
        # A manual run sends the same message.
        run = (await client.post("/v1/deployments/nightly-review/run")).json()
        events = (await client.get(f"/v1/sessions/{run['session_id']}/events")).json()["events"]
        assert events[0]["data"]["text"] == text_
        # A re-apply replaces the context, and the dry run names it as a change; none removes it.
        r = (await client.post("/v1/deployments/apply?dry_run=true", json={**DEPLOYMENT, "context": {"team": "api"}})).json()
        assert r["changes"] == ["context"]
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "context": {"team": "api"}})
        assert (await client.get("/v1/deployments/nightly-review")).json()["context"] == {"team": "api"}
        r = (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["changes"] == ["context"]
        assert (await client.get("/v1/deployments/nightly-review")).json()["context"] is None
        # Not an object, or too large, is refused.
        for bad in ([1, 2], "team=web", 3, {"big": "x" * (16 * 1024)}):
            error(await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "context": bad}), 422, "invalid_request")


async def test_the_context_is_redacted(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.put("/v1/secrets/DEPLOY_TOKEN", json={"value": "tok-very-secret-123"})
        await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "context": {
            "token": "tok-very-secret-123", "nested": [{"tok-very-secret-123": "a tok-very-secret-123 b"}]}})
        got = (await client.get("/v1/deployments/nightly-review")).text
        listed = (await client.get("/v1/deployments")).text
        for body in (got, listed):
            assert "tok-very-secret-123" not in body and "[secret:DEPLOY_TOKEN]" in body


async def test_an_edit_keeps_the_hidden_secrets(database_url):
    # The console edits what get shows: secrets as [secret:NAME]. Sent back unchanged, they stay.
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        await client.put("/v1/secrets/DEPLOY_TOKEN", json={"value": "tok-very-secret-123"})
        await client.post("/v1/deployments/apply", json={
            **DEPLOYMENT, "message": "Use tok-very-secret-123 here.", "description": "with tok-very-secret-123",
            "context": {"token": "tok-very-secret-123"}})
        shown = (await client.get("/v1/deployments/nightly-review")).json()
        assert shown["message"] == "Use [secret:DEPLOY_TOKEN] here."
        edit = {key: shown[key] for key in ("name", "description", "agent", "environment", "message", "context")}
        edit["schedule"] = {"cron": "*/5 * * * *", "timezone": "UTC"}
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=edit)).json()
        assert r["changes"] == ["schedule"]
        r = (await client.post("/v1/deployments/apply", json=edit)).json()
        assert r["action"] == "update" and r["changes"] == ["schedule"]
        with client.app.state.bobos.engine.connect() as conn:
            row = conn.execute(text("SELECT message, description, context FROM bobos.deployments")).one()
        assert row == ("Use tok-very-secret-123 here.", "with tok-very-secret-123", {"token": "tok-very-secret-123"})
        # The run starts its session with the real values (the session's own events are redacted).
        sessions, sent = client.app.state.bobos.deployments.sessions, []
        create = sessions.create

        async def spy(who, body, **kwargs):
            sent.append(body["message"])
            return await create(who, body, **kwargs)

        sessions.create = spy
        await client.post("/v1/deployments/nightly-review/run")
        sessions.create = create
        assert sent[0].startswith("Use tok-very-secret-123 here.") and '"token": "tok-very-secret-123"' in sent[0]
        # Text typed around a mark cannot be applied: the mark would replace the secret.
        for key, value in (("message", "Use [secret:DEPLOY_TOKEN] there."), ("description", "x [secret:DEPLOY_TOKEN]"),
                           ("context", {"token": "[secret:DEPLOY_TOKEN]", "more": 1})):
            message = error(await client.post("/v1/deployments/apply", json={**edit, key: value}), 422, "redacted_secret")
            assert f"The {key} contains a hidden secret ([secret:DEPLOY_TOKEN])" in message


async def test_a_context_that_is_not_plain_json_or_has_backticks(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        for number in ("NaN", "Infinity", "-Infinity"):
            body = ('{"name": "x", "agent": "pr-reviewer", "message": "m", "schedule": {"cron": "* * * * *"},'
                    ' "context": {"n": %s}}' % number)
            r = await client.post("/v1/deployments/apply", content=body, headers={"content-type": "application/json"})
            error(r, 422, "invalid_request")
        # 16 KB is measured in UTF-8 bytes of the compact JSON: 6000 "é" are 12000 bytes, not 36000.
        r = await client.post("/v1/deployments/apply", json={**DEPLOYMENT, "context": {"t": "\u00e9" * 6000}})
        assert r.status_code == 200, r.text
    from bobos_server.deployments import first_message
    text_ = first_message("d", "m", {"code": "a ``` b ```` c"})
    assert "\n`````json\n" in text_ and text_.endswith("\n`````")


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
        # The pause records the run's error; `retryable` is added only when a run is read.
        stored = {"code": run["error"]["code"], "message": run["error"]["message"]}
        assert got["paused_reason"] == {"type": "error", "error": stored, "run_id": run["id"]}
        assert run["error"]["retryable"] is False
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


async def test_a_deployment_runs_the_agent_version_it_names(database_url):
    async with running_app(settings(database_url)) as client:
        await setup_agent(client)
        changed = json.loads(json.dumps(AGENT))
        changed["instructions"] = "You review code carefully."
        assert (await client.post("/v1/agents/apply", json=changed)).json()["version"] == 2
        pinned = {**DEPLOYMENT, "agent_version": 1}
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=pinned)).json()
        assert r["action"] == "create" and r["agent_version"] == 1 and r["warnings"] == []
        assert (await client.post("/v1/deployments/apply", json=pinned)).json()["agent_version"] == 1
        assert (await client.post("/v1/deployments/apply", json=pinned)).json()["action"] == "unchanged"
        due(client)
        runs = await fire(client)
        assert len(runs) == 1 and runs[0]["agent_version"] == 1
        assert (await wait_idle(client, runs[0]["session_id"]))["agent_version"] == 1
        # A version that does not exist, or that is not a positive integer, is refused.
        for bad in (3, 0, "1", True):
            body = {**DEPLOYMENT, "agent_version": bad}
            if bad == 3:
                message = error(await client.post("/v1/deployments/apply", json=body), 404, "not_found")
                assert "no version 3" in message
                r = (await client.post("/v1/deployments/apply?dry_run=true", json=body)).json()
                assert r["agent_version"] == 3 and "has no version 3" in r["warnings"][0]
            else:
                error(await client.post("/v1/deployments/apply", json=body), 422, "invalid_request")
        assert (await client.get("/v1/deployments/nightly-review")).json()["agent_version"] == 1
        # Applied again without a version, it moves to the latest version.
        r = (await client.post("/v1/deployments/apply?dry_run=true", json=DEPLOYMENT)).json()
        assert r["changes"] == ["agent_version"] and r["agent_version"] == 2
        r = (await client.post("/v1/deployments/apply", json=DEPLOYMENT)).json()
        assert r["action"] == "update" and r["agent_version"] == 2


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
        assert (await ada.get("/v1/deployments/nightly-review")).json()["owner"] == {"id": ada_key["id"], "name": "ada"}
        # An admin key owns it: the firing starts the session as that admin.
        await ada.put("/v1/me/secrets/BOB_API_KEY", json={"value": "ada-key-1234567"})
        assert (await ada.post("/v1/deployments/nightly-review/unpause")).json()["state"] == "active"
        due(client)
        [run] = await fire(client)
        assert run["error"] is None, run
        session = await wait_idle(ada, run["session_id"])
        assert session["created_by"] == {"id": ada_key["id"], "name": "ada"}
        # The admin key is revoked: the next firing fails.
        assert (await inst.delete(f"/v1/admins/{ada_key['id']}")).status_code == 204
        due(client)
        [run] = await fire(client)
        assert run["error"]["code"] == "owner_revoked" and "ada" in run["error"]["message"]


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


# -- empty JSON values are SQL NULL ----------------------------------------------------------


def test_every_nullable_json_column_stores_none_as_sql_null():
    """A nullable JSON column must store Python None as SQL NULL: the queries test IS NULL."""
    from sqlalchemy import JSON
    from sqlalchemy.dialects import postgresql

    checked = 0
    for table in db.metadata.sorted_tables:
        for column in table.columns:
            if isinstance(column.type, JSON) and column.nullable:
                for kind in (column.type, column.type.dialect_impl(postgresql.dialect())):
                    assert kind.none_as_null, f"{table.name}.{column.name}"
                checked += 1
    assert checked == 9


async def test_failed_runs_and_stale_runs_use_sql_null(database_url):
    # Before: an error of None was stored as JSON null, so `failed=true` listed every run and a
    # run that a hard stop cut off was never settled. The runs here go through the real writes.
    async with running_app(settings(database_url)) as client:
        deps = client.app.state.bobos.deployments
        await setup_agent(client)
        await client.post("/v1/deployments/apply", json=DEPLOYMENT)
        ok = (await client.post("/v1/deployments/nightly-review/run")).json()
        await wait_idle(client, ok["session_id"])
        await client.delete("/v1/secrets/BOB_API_KEY")
        bad = (await client.post("/v1/deployments/nightly-review/run")).json()
        assert bad["error"]["code"] == "missing_bob_api_key"
        failed = (await client.get("/v1/deployments/nightly-review/runs?failed=true")).json()["runs"]
        assert [r["id"] for r in failed] == [bad["id"]]
        with client.app.state.bobos.engine.connect() as conn:
            nulls = conn.execute(text("SELECT count(*) FROM bobos.deployment_runs WHERE error IS NULL")).scalar()
            assert nulls == 1
            assert conn.execute(text("SELECT count(*) FROM bobos.deployments WHERE paused_reason IS NULL"
                                     " AND repository IS NULL")).scalar() == 1
        # A run begun (its row written as the firing writes it) and never completed: settled.
        _, run = await asyncio.to_thread(deps._begin, "default", "nightly-review", "manual", None)
        deps._live_runs.discard(run["id"])
        assert await asyncio.to_thread(deps.settle_stale, db.now() + timedelta(seconds=1)) == 1
        runs = (await client.get("/v1/deployments/nightly-review/runs")).json()["runs"]
        assert next(r for r in runs if r["id"] == run["id"])["error"]["code"] == "run_interrupted"
        assert await asyncio.to_thread(deps.settle_stale, db.now() + timedelta(seconds=1)) == 0


def test_migration_6_turns_json_null_into_sql_null(database_url, monkeypatch):
    from sqlalchemy import create_engine

    from bobos_server import migrations

    engine = create_engine(database_url)
    monkeypatch.setattr(migrations, "STEPS", migrations.STEPS[:5])
    monkeypatch.setattr(migrations, "LATEST", 5)
    migrations.migrate(engine)
    with engine.begin() as conn:  # rows as a 0.5.2 server wrote them
        conn.execute(text("INSERT INTO bobos.deployments VALUES ('default', 'd', '', 'a', 1, 'default', 'null',"
                          " 'm', '* * * * *', 'UTC', 'active', 'null', 'installation', 'installation', now(), now(), now())"))
        conn.execute(text("INSERT INTO bobos.deployment_runs VALUES ('drun_ok', 'default', 'd', 'manual', NULL, 1,"
                          " 'sesn_x', 'null', now()), ('drun_bad', 'default', 'd', 'manual', NULL, 1, NULL,"
                          " '{\"code\": \"x\", \"message\": \"y\"}', now())"))
        conn.execute(text("INSERT INTO bobos.sessions (id, project, created_by, created_by_name, agent, agent_version,"
                          " environment, repository, state, pending_approvals, turns, usage, last_seq, run_events_seen,"
                          " workspace, created_at, updated_at) VALUES ('sesn_x', 'default', 'installation', 'installation',"
                          " 'a', 1, 'default', 'null', 'idle', '[]', 0, '{}', 0, 0, 'null', now(), now())"))
    monkeypatch.undo()
    assert migrations.migrate(engine) == ["6: SQL NULL for empty JSON values", "7: context of a deployment",
                                       "8: memory stores", "9: source of a forked session",
                                       "10: admin keys of the installation",
                                       "11: deployments without a schedule, and run keys"]
    with engine.connect() as conn:
        for table, column in migrations.NULLABLE_JSON:
            assert conn.execute(text(f"SELECT count(*) FROM bobos.{table} WHERE jsonb_typeof({column}) = 'null'")).scalar() == 0
        assert conn.execute(text("SELECT id FROM bobos.deployment_runs WHERE error IS NOT NULL")).scalars().all() == ["drun_bad"]
    engine.dispose()


def test_migration_11_keeps_runs_and_applies_again(database_url, monkeypatch):
    import pytest
    from sqlalchemy import create_engine
    from sqlalchemy.exc import IntegrityError

    from bobos_server import migrations

    engine = create_engine(database_url)
    monkeypatch.setattr(migrations, "STEPS", migrations.STEPS[:10])
    monkeypatch.setattr(migrations, "LATEST", 10)
    migrations.migrate(engine)
    with engine.begin() as conn:  # rows as a 0.5.6 server wrote them
        conn.execute(text("INSERT INTO bobos.deployments VALUES ('default', 'd', '', 'a', 1, 'default', NULL,"
                          " 'm', '* * * * *', 'UTC', 'active', NULL, 'installation', 'installation', now(), now(), now(),"
                          " NULL, NULL)"))
        conn.execute(text("INSERT INTO bobos.deployment_runs VALUES ('drun_old', 'default', 'd', 'manual', NULL, 1,"
                          " 'sesn_x', NULL, now())"))
    monkeypatch.undo()
    step = ["11: deployments without a schedule, and run keys"]
    assert migrations.migrate(engine) == step
    migrations.require_latest(engine)
    # Applied again to a database that has it: nothing lost, nothing broken.
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM bobos.schema_version WHERE version = 11"))
    assert migrations.migrate(engine) == step
    assert migrations.migrate(engine) == []
    with engine.begin() as conn:
        old = conn.execute(text("SELECT session_id, triggered_by, triggered_by_name, idempotency_key,"
                                " idempotency_fingerprint FROM bobos.deployment_runs")).one()
        assert old == ("sesn_x", None, None, None, None)
        conn.execute(text("UPDATE bobos.deployments SET cron = NULL"))
        run = ("INSERT INTO bobos.deployment_runs (id, project, deployment, trigger, agent_version, created_at,"
               " triggered_by, idempotency_key) VALUES (:id, 'default', 'd', 'manual', 1, now(), :by, :key)")
        conn.execute(text(run), {"id": "drun_a", "by": "key_a", "key": "k1"})
        conn.execute(text(run), {"id": "drun_b", "by": "key_b", "key": "k1"})  # another caller
        conn.execute(text(run), {"id": "drun_c", "by": "key_a", "key": None})  # released keys repeat
        conn.execute(text(run), {"id": "drun_d", "by": "key_a", "key": None})
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text(run), {"id": "drun_e", "by": "key_a", "key": "k1"})
    engine.dispose()
