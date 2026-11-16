"""Scheduled deployments: a saved session start plus a cron schedule (SPEC.md, "Deployments").

A deployment names an agent (pinned to the version that was current when it was applied), an
environment, an optional repository and the first message. Each firing starts an ordinary
session through `SessionManager.create`, as the member who applied the deployment (its owner),
and writes a deployment run: the session id, or the error that stopped it.

The poller claims due deployments with `FOR UPDATE SKIP LOCKED` and moves `next_run_at` to the
next occurrence after now in the same transaction, so one occurrence fires once, and missed
occurrences are never made up. An occurrence missed by more than 60 seconds, or two poll
intervals if that is longer (the server was down or stalled), is skipped without a run.

The cron and time zone code is Agno's (`agno.scheduler.cron`); the Agno schedule tables and
executor are not used (the executor records no session id for /v1/sessions, and it signs every
call with one server-wide token).
"""

from __future__ import annotations

import asyncio
import logging
import secrets as pysecrets
from datetime import datetime, timedelta, timezone
from typing import Any

from agno.scheduler.cron import compute_next_run, validate_cron_expr, validate_timezone
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from bobos_server import db, manifest
from bobos_server.agents import AgentStore
from bobos_server.environments import DEFAULT as DEFAULT_ENVIRONMENT, EnvironmentStore
from bobos_server.errors import ApiError, not_found
from bobos_server.projects import INSTALLATION, Identity, installation
from bobos_server.sessions import SessionManager, check_repository

log = logging.getLogger("bobos.deployments")

KEYS = ("name", "description", "agent", "environment", "repository", "schedule", "message")
STATES = ("active", "paused", "archived")
TRIGGERS = ("schedule", "manual")
# Errors that the next firing cannot fix by itself: the run fails and the deployment pauses.
# Every other error (a full server, an environment still building, a missing secret) fails
# the run only, and the schedule fires again at its next time.
UNFIXABLE = ("agent_archived", "environment_archived", "not_found", "project_not_found", "owner_revoked")
# The parts an apply reports as changed, in this order.
CHANGES = ("description", "agent", "agent_version", "environment", "repository", "message", "schedule", "owner")
UPCOMING = 5
# An occurrence older than this (or than two poll intervals, if longer) is skipped, not fired late.
MISSED_AFTER = timedelta(seconds=60)
DEFAULT_POLL_SECONDS = 15.0


def check_cron(expr: Any) -> str:
    """A five-field cron expression (minute resolution)."""
    if not isinstance(expr, str) or len(expr.split()) != 5 or not validate_cron_expr(expr):
        raise ApiError(422, "invalid_schedule",
                       "schedule.cron must be a five-field cron expression, such as \"0 2 * * *\" "
                       "(minute, hour, day of month, month, day of week)")
    return " ".join(expr.split())


def check_timezone(name: Any) -> str:
    if not isinstance(name, str) or not name or not validate_timezone(name):
        raise ApiError(422, "invalid_schedule",
                       "schedule.timezone must be an IANA time zone, such as UTC or America/Chicago")
    return name


def next_after(cron: str, tz: str, after: datetime) -> datetime:
    """The first occurrence after `after`, by the wall clock of `tz`."""
    return datetime.fromtimestamp(compute_next_run(cron, tz, int(after.timestamp())), timezone.utc)


def upcoming(cron: str, tz: str, after: datetime, count: int = UPCOMING) -> list[datetime]:
    times, moment = [], after
    for _ in range(count):
        moment = next_after(cron, tz, moment)
        times.append(moment)
    return times


def public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": row["name"], "project": row["project"], "description": row["description"],
        "agent": row["agent"], "agent_version": row["agent_version"], "environment": row["environment"],
        "repository": row["repository"], "message": row["message"],
        "schedule": {"cron": row["cron"], "timezone": row["timezone"]},
        "state": row["state"], "paused_reason": row["paused_reason"],
        "owner": {"id": row["owner"], "name": row["owner_name"]},
        "next_run_at": db.iso(row["next_run_at"]),
        "created_at": db.iso(row["created_at"]), "updated_at": db.iso(row["updated_at"]),
    }


def public_run(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"], "deployment": row["deployment"], "trigger": row["trigger"],
            "scheduled_at": db.iso(row["scheduled_at"]), "agent_version": row["agent_version"],
            "session_id": row["session_id"], "error": row["error"], "created_at": db.iso(row["created_at"])}


def _check(body: dict[str, Any]) -> dict[str, Any]:
    """The fields of a deployment from an apply body, checked."""
    bad = [k for k in body if k not in KEYS]
    if bad:
        raise ApiError(422, "unknown_key", f"unknown deployment key: {bad[0]!r} (allowed: {', '.join(KEYS)})")
    name = body.get("name")
    if not isinstance(name, str) or not manifest.NAME.fullmatch(name):
        raise ApiError(422, "invalid_name", "A deployment name has 1 to 63 lowercase letters, digits and dashes, "
                                            "and starts and ends with a letter or a digit")
    description = body.get("description") or ""
    if not isinstance(description, str):
        raise ApiError(422, "invalid_request", "description must be a string")
    agent = body.get("agent")
    if not isinstance(agent, str) or not agent:
        raise ApiError(422, "invalid_request", "agent is required: the name of an agent of the project")
    environment = body.get("environment") or DEFAULT_ENVIRONMENT
    if not isinstance(environment, str):
        raise ApiError(422, "invalid_request", "environment must be the name of an environment")
    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        raise ApiError(422, "invalid_request", "message is required: the Markdown body of the deployment file")
    schedule = body.get("schedule")
    if not isinstance(schedule, dict):
        raise ApiError(422, "invalid_schedule", "schedule is required: {cron, timezone}")
    extra = [k for k in schedule if k not in ("cron", "timezone")]
    if extra:
        raise ApiError(422, "unknown_key", f"unknown schedule key: {extra[0]!r} (allowed: cron, timezone)")
    return {"name": name, "description": description, "agent": agent, "environment": environment,
            "repository": check_repository(body.get("repository")), "message": message.strip(),
            "cron": check_cron(schedule.get("cron")), "timezone": check_timezone(schedule.get("timezone") or "UTC")}


class Deployments:
    def __init__(self, engine: Engine, agents: AgentStore, environments: EnvironmentStore,
                 sessions: SessionManager) -> None:
        self.engine, self.agents, self.environments, self.sessions = engine, agents, environments, sessions
        self._task: asyncio.Task | None = None
        self.missed_after = MISSED_AFTER

    # -- store (synchronous; called off the event loop) ---------------------------

    def _row(self, conn: Any, project: str, name: str, lock: bool = False) -> dict[str, Any] | None:
        d = db.deployments
        query = select(d).where(d.c.project == project, d.c.name == name)
        if lock:
            query = query.with_for_update()
        row = conn.execute(query).mappings().first()
        return dict(row) if row else None

    def _found(self, conn: Any, project: str, name: str, lock: bool = False) -> dict[str, Any]:
        row = self._row(conn, project, name, lock) if manifest.NAME.fullmatch(name) else None
        if row is None:
            raise not_found("Deployment", name)
        return row

    def apply(self, who: Identity, body: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
        """Create or update a deployment. It pins the agent's current version, and the applier
        becomes its owner. A dry run reports a missing agent or environment as a warning, so that
        a folder can apply an agent and its deployment together."""
        fields = _check(body)
        project, warnings = who.project, []
        try:
            agent = self.agents.get(project, fields["agent"])
        except ApiError as error:
            if error.status != 404:
                raise
            if not dry_run:
                raise ApiError(422, "unknown_agent", f"Agent {fields['agent']!r} does not exist; apply it first")
            warnings.append(f"agent {fields['agent']} does not exist yet; apply it first or in the same apply")
            agent = None
        if agent is not None and agent["archived"]:
            if not dry_run:
                raise ApiError(409, "agent_archived", f"Agent {fields['agent']!r} is archived; apply it again first")
            warnings.append(f"agent {fields['agent']} is archived")
        try:
            env = self.environments.get(project, fields["environment"])
        except ApiError as error:
            if error.status != 404:
                raise
            if not dry_run:
                raise ApiError(422, "unknown_environment",
                               f"Environment {fields['environment']!r} does not exist; apply it first")
            warnings.append(f"environment {fields['environment']} does not exist yet")
            env = None
        if env is not None and env.get("archived"):
            if not dry_run:
                raise ApiError(409, "environment_archived", f"Environment {fields['environment']!r} is archived")
            warnings.append(f"environment {fields['environment']} is archived")
        version = agent["version"] if agent is not None else None
        values = {**fields, "agent_version": version, "owner": who.member_id, "owner_name": who.member_name}

        with self.engine.begin() as conn:
            current = self._row(conn, project, fields["name"], lock=True)
            if current is not None and current["state"] == "archived":
                raise ApiError(409, "deployment_archived",
                               f"Deployment {fields['name']!r} is archived; an archived deployment cannot change")
            if current is None:
                action, changes = "create", []
            else:
                before = {**current, "schedule": (current["cron"], current["timezone"])}
                after = {**values, "schedule": (values["cron"], values["timezone"])}
                if version is None:  # a dry run before its agent exists
                    after["agent_version"] = current["agent_version"]
                changes = [k for k in CHANGES if after[k] != before[k]]
                action = "update" if changes else "unchanged"
            result = {"name": fields["name"], "action": action, "changes": changes,
                      "agent_version": version, "warnings": warnings}
            if dry_run:
                return {**result, "dry_run": True}
            if action == "unchanged":
                return result
            stamp = db.now()
            if current is None:
                conn.execute(db.deployments.insert().values(
                    project=project, **values, state="active", paused_reason=None,
                    next_run_at=next_after(values["cron"], values["timezone"], stamp),
                    created_at=stamp, updated_at=stamp))
            else:
                updates = {**values, "updated_at": stamp}
                if current["state"] == "active" and "schedule" in changes:
                    updates["next_run_at"] = next_after(values["cron"], values["timezone"], stamp)
                d = db.deployments
                conn.execute(update(d).where(d.c.project == project, d.c.name == fields["name"]).values(**updates))
        return result

    def list(self, project: str) -> list[dict[str, Any]]:
        d = db.deployments
        with self.engine.connect() as conn:
            rows = conn.execute(select(d).where(d.c.project == project).order_by(d.c.name)).mappings().all()
        return [public(dict(r)) for r in rows]

    def get(self, project: str, name: str) -> dict[str, Any]:
        with self.engine.connect() as conn:
            row = self._found(conn, project, name)
        times = upcoming(row["cron"], row["timezone"], db.now()) if row["state"] == "active" else []
        return {**public(row), "upcoming_runs_at": [db.iso(t) for t in times]}

    def owner_of(self, project: str, name: str) -> str:
        with self.engine.connect() as conn:
            return self._found(conn, project, name)["owner"]

    def set_state(self, project: str, name: str, state: str) -> dict[str, Any]:
        """Pause (no more firings; running sessions go on), unpause (from the next occurrence
        after now: nothing missed is made up) or archive (final)."""
        d = db.deployments
        with self.engine.begin() as conn:
            row = self._found(conn, project, name, lock=True)
            if row["state"] == "archived" and state != "archived":
                raise ApiError(409, "deployment_archived", f"Deployment {name!r} is archived")
            if row["state"] != state:
                stamp = db.now()
                values: dict[str, Any] = {"state": state, "updated_at": stamp, "next_run_at": None,
                                          "paused_reason": {"type": "manual"} if state == "paused" else None}
                if state == "active":
                    values["next_run_at"] = next_after(row["cron"], row["timezone"], stamp)
                conn.execute(update(d).where(d.c.project == project, d.c.name == name).values(**values))
                row.update(values)
        return public(row)

    def runs(self, project: str, name: str, failed: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        r = db.deployment_runs
        with self.engine.connect() as conn:
            self._found(conn, project, name)
            query = (select(r).where(r.c.project == project, r.c.deployment == name)
                     .order_by(r.c.created_at.desc(), r.c.id).limit(limit))
            if failed:
                query = query.where(r.c.error.isnot(None))
            return [public_run(dict(x)) for x in conn.execute(query).mappings()]

    def claim_due(self, now: datetime) -> list[dict[str, Any]]:
        """The active deployments that are due, each with its `scheduled_at`. Their `next_run_at`
        moves to the next occurrence after `now` in the same transaction, and a row that another
        poller holds is skipped: one occurrence is claimed once."""
        d, p = db.deployments, db.projects
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(d).join(p, p.c.name == d.c.project)
                .where(d.c.state == "active", d.c.next_run_at <= now, p.c.archived.is_(False))
                .order_by(d.c.next_run_at).limit(100)
                .with_for_update(skip_locked=True, of=d)
            ).mappings().all()
            due = []
            for row in rows:
                row = dict(row)
                conn.execute(update(d).where(d.c.project == row["project"], d.c.name == row["name"])
                             .values(next_run_at=next_after(row["cron"], row["timezone"], now)))
                if now - row["next_run_at"] > self.missed_after:
                    log.info("deployment %s/%s missed its run at %s; not made up", row["project"], row["name"],
                             db.iso(row["next_run_at"]))
                    continue
                due.append({**row, "scheduled_at": row["next_run_at"]})
            return due

    def _owner(self, row: dict[str, Any]) -> Identity:
        """The identity a firing starts its session as: the deployment's owner, if its key still works."""
        if row["owner"] == INSTALLATION:
            return installation(row["project"])
        k = db.api_keys
        with self.engine.connect() as conn:
            key = conn.execute(select(k).where(k.c.id == row["owner"], k.c.project == row["project"])).mappings().first()
        if key is None or key["revoked_at"] is not None:
            raise ApiError(409, "owner_revoked",
                           f"The key of {row['owner_name']}, who owns this deployment, is revoked. "
                           "Apply the deployment again with a working key, then unpause it.")
        return Identity(row["project"], key["role"], key["id"], key["name"], False)

    def _record(self, row: dict[str, Any], trigger: str, scheduled_at: datetime | None,
                session_id: str | None, error: dict[str, Any] | None) -> dict[str, Any]:
        """Write the run; after an error the next firing cannot fix, pause an active deployment."""
        d = db.deployments
        run = {"id": "drun_" + pysecrets.token_hex(12), "project": row["project"], "deployment": row["name"],
               "trigger": trigger, "scheduled_at": scheduled_at, "agent_version": row["agent_version"],
               "session_id": session_id, "error": error, "created_at": db.now()}
        with self.engine.begin() as conn:
            conn.execute(db.deployment_runs.insert().values(**run))
            if error is not None and error["code"] in UNFIXABLE:
                current = self._row(conn, row["project"], row["name"], lock=True)
                if current is not None and current["state"] == "active":
                    conn.execute(update(d).where(d.c.project == row["project"], d.c.name == row["name"]).values(
                        state="paused", next_run_at=None, updated_at=db.now(),
                        paused_reason={"type": "error", "error": error, "run_id": run["id"]}))
        return public_run(run)

    # -- firing --------------------------------------------------------------------

    async def fire(self, row: dict[str, Any], trigger: str, scheduled_at: datetime | None = None) -> dict[str, Any]:
        """Start one session of the deployment as its owner, and record the run."""
        session_id, error = None, None
        try:
            who = await db.off_loop(self._owner, row)
            # A pinned version starts even when the agent is archived; a deployment must not.
            agent = await db.off_loop(self.agents.get, row["project"], row["agent"])
            if agent["archived"]:
                raise ApiError(409, "agent_archived", f"Agent {row['agent']!r} is archived")
            body = {"agent": row["agent"], "agent_version": row["agent_version"],
                    "environment": row["environment"], "message": row["message"]}
            if row["repository"]:
                body["repository"] = row["repository"]
            session_id = (await self.sessions.create(who, body))["id"]
        except ApiError as failure:
            error = {"code": failure.code, "message": failure.message}
        except Exception as failure:  # never stop the poller
            log.warning("deployment %s/%s could not start a session: %s", row["project"], row["name"],
                        type(failure).__name__)
            error = {"code": "internal_error", "message": "The server could not start the session; see its log"}
        run = await db.off_loop(self._record, row, trigger, scheduled_at, session_id, error)
        log.info("deployment %s/%s fired (%s): %s", row["project"], row["name"], trigger,
                 session_id or error["code"])
        return run

    async def run_now(self, project: str, name: str) -> dict[str, Any]:
        """A manual run: works while paused, not once archived."""
        def load() -> dict[str, Any]:
            with self.engine.connect() as conn:
                return self._found(conn, project, name)

        row = await db.off_loop(load)
        if row["state"] == "archived":
            raise ApiError(409, "deployment_archived", f"Deployment {name!r} is archived")
        return await self.fire(row, "manual")

    async def fire_due(self) -> list[dict[str, Any]]:
        runs = []
        for row in await db.off_loop(self.claim_due, db.now()):
            runs.append(await self.fire(row, "schedule", row["scheduled_at"]))
        return runs

    async def _loop(self, interval: float) -> None:
        while True:
            try:
                await self.fire_due()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.warning("deployment poll failed: %s", error)
            await asyncio.sleep(interval)

    def start(self, interval: float = DEFAULT_POLL_SECONDS) -> None:
        self.missed_after = max(MISSED_AFTER, timedelta(seconds=2 * interval))
        self._task = asyncio.create_task(self._loop(interval), name="deployments")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
