"""The platform calls of /v1: status, usage and sandboxes (docs/DISTRIBUTION.md section 5).
Each counts and lists only the project of the call (docs/PROJECTS.md section 7)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from bobos_server import __version__, db, engine as eng
from bobos_server.errors import ApiError
from bobos_server.projects import DEFAULT
from bobos_server.sessions import public

# Labels of the native sandbox (bobos_sandbox.manager).
LABEL_SANDBOX, LABEL_SESSION = "io.bobos.sandbox", "io.bobos.session"
LABEL_TURN, LABEL_ROLE, LABEL_STARTED = "io.bobos.turn", "io.bobos.role", "io.bobos.started"
LABEL_PROJECT = "io.bobos.project"
STOP_WAIT_SECONDS = 60.0


def _counts(engine: Any, project: str) -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT state, reason = 'awaiting_approval' AS waiting, count(*) FROM {db.SCHEMA}.sessions"
            " WHERE state <> 'ended' AND project = :project GROUP BY 1, 2"), {"project": project}).all()
    counts = {"running": 0, "idle": 0, "awaiting_approval": 0}
    for state, waiting, n in rows:
        key = "awaiting_approval" if state == "idle" and waiting else state
        counts[key] = counts.get(key, 0) + n
    return counts


async def _containers(state: Any, project: str) -> list[dict[str, Any]]:
    """The native sandbox containers of this stack and project; none for the other runners.

    A container's project is its label, else the project of its session; a container of no
    known session and without the label counts as `default`'s."""
    if state.runner.name != "native":
        return []
    found = await eng.containers(state.environments.binary, f"{LABEL_SANDBOX}={state.settings.sandbox_prefix}")
    result = []
    for c in found:
        owner = c["labels"].get(LABEL_PROJECT)
        if not owner:
            row = await db.off_loop(state.sessions.store.get, c["labels"].get(LABEL_SESSION) or "")
            owner = row["project"] if row else DEFAULT
        if owner == project:
            result.append(c)
    return result


def _is_turn(container: dict[str, Any]) -> bool:
    labels = container["labels"]
    return LABEL_TURN in labels and LABEL_ROLE not in labels


async def status(state: Any, project: str) -> dict[str, Any]:
    database = "ok"
    sessions = {"running": 0, "idle": 0, "awaiting_approval": 0}
    try:
        sessions = await db.off_loop(_counts, state.engine, project)
    except Exception:
        database = "error"
    engine_state = await state.runner.health()
    if state.runner.name == "native":
        running = len({c["labels"].get(LABEL_SESSION) for c in await _containers(state, project)
                       if _is_turn(c) and c["state"] == "running"})
    else:
        running = state.sessions.live_turns(project)
    s = state.settings
    return {"version": __version__, "sandbox_image": s.sandbox_image, "sandbox_backend": s.sandbox_backend,
            "stack": s.project, "engine": engine_state, "database": database,
            "sessions": sessions, "sandboxes": {"running": running}}


def _usage_rows(engine: Any, project: str, since: datetime, agent: str | None) -> tuple[list, list]:
    where, params = "s.project = :project AND s.created_at >= :since", {"project": project, "since": since}
    turn_where = "s.project = :project AND e.type = 'turn.completed' AND e.created_at >= :since"
    if agent:
        where += " AND s.agent = :agent"
        turn_where += " AND s.agent = :agent"
        params["agent"] = agent
    with engine.connect() as conn:
        sessions = conn.execute(text(
            "SELECT s.agent, (s.created_at AT TIME ZONE 'UTC')::date AS day, s.created_by_name, count(*)"
            f" FROM {db.SCHEMA}.sessions s WHERE {where} GROUP BY 1, 2, 3"), params).all()
        turns = conn.execute(text(
            "SELECT s.agent, (e.created_at AT TIME ZONE 'UTC')::date AS day, s.created_by_name, count(*),"
            " coalesce(sum(CASE WHEN jsonb_typeof(e.data->'usage'->'cost') = 'number'"
            "  THEN (e.data->'usage'->>'cost')::numeric ELSE 0 END), 0)"
            f" FROM {db.SCHEMA}.events e JOIN {db.SCHEMA}.sessions s ON s.id = e.session_id"
            f" WHERE {turn_where} GROUP BY 1, 2, 3"), params).all()
        # Deleted sessions keep their usage (sessions.SessionStore.delete).
        kept_where = "project = :project AND day >= :since_day" + (" AND agent = :agent" if agent else "")
        kept = conn.execute(text(
            f"SELECT agent, day, member, sessions, turns, cost FROM {db.SCHEMA}.deleted_usage WHERE {kept_where}"),
            {**params, "since_day": since.date()}).all()
    sessions = list(sessions) + [(a, d, m, n) for a, d, m, n, _, _ in kept if n]
    turns = list(turns) + [(a, d, m, n, cost) for a, d, m, _, n, cost in kept if n]
    return sessions, turns


async def usage(state: Any, project: str, days: int, agent: str | None) -> dict[str, Any]:
    """Sessions started, turns completed and their cost, over the last `days` days (UTC).
    `by_member` groups by the name of the member who started each session."""
    today = datetime.now(timezone.utc).date()
    first = today - timedelta(days=days - 1)
    since = datetime(first.year, first.month, first.day, tzinfo=timezone.utc)
    sessions, turns = await db.off_loop(_usage_rows, state.engine, project, since, agent)
    by_agent: dict[str, dict[str, Any]] = {}
    by_member: dict[str, dict[str, Any]] = {}
    by_day = {first + timedelta(days=i): {"sessions": 0, "turns": 0, "cost": 0.0} for i in range(days)}

    def bucket(groups: dict, key: str, name: str) -> dict[str, Any]:
        return groups.setdefault(name, {key: name, "sessions": 0, "turns": 0, "cost": 0.0})

    for name, day, member, n in sessions:
        for b in (bucket(by_agent, "agent", name), bucket(by_member, "member", member)):
            b["sessions"] += n
        if day in by_day:
            by_day[day]["sessions"] += n
    for name, day, member, n, cost in turns:
        for b in (bucket(by_agent, "agent", name), bucket(by_member, "member", member)):
            b["turns"] += n
            b["cost"] = round(b["cost"] + float(cost), 6)
        if day in by_day:
            by_day[day]["turns"] += n
            by_day[day]["cost"] = round(by_day[day]["cost"] + float(cost), 6)
    agents = sorted(by_agent.values(), key=lambda a: (-a["cost"], a["agent"]))
    members = sorted(by_member.values(), key=lambda m: (-m["cost"], m["member"]))
    totals = {"sessions": sum(a["sessions"] for a in agents), "turns": sum(a["turns"] for a in agents),
              "cost": round(sum(a["cost"] for a in agents), 6)}
    return {"days": days, "agent": agent, "totals": totals, "by_agent": agents, "by_member": members,
            "by_day": [{"date": d.isoformat(), **v} for d, v in sorted(by_day.items())]}


def _container_view(c: dict[str, Any]) -> dict[str, Any]:
    labels = c["labels"]
    role = labels.get(LABEL_ROLE) or ("turn" if LABEL_TURN in labels else "helper")
    return {"name": c["name"], "state": c["state"], "role": role, "turn": labels.get(LABEL_TURN)}


async def sandboxes(state: Any, project: str) -> dict[str, Any]:
    """Every session with a live turn, and every session that still has sandbox containers."""
    live = await db.off_loop(state.sessions.store.with_live_turn, project)
    rows = {r["id"]: r for r in live}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for c in await _containers(state, project):
        sid = c["labels"].get(LABEL_SESSION)
        if sid:
            grouped.setdefault(sid, []).append(c)
    for sid in grouped:
        if sid not in rows:
            row = await db.off_loop(state.sessions.store.get, sid)
            if row is not None and row["project"] == project:
                rows[sid] = row
    result = []
    for sid in sorted(set(rows) | set(grouped)):
        row, found = rows.get(sid), grouped.get(sid, [])
        if row is None:
            kind = "unknown"
        elif row["run_id"] is None:
            kind = "leftover"  # containers of a turn that has ended
        elif row["reason"] == "awaiting_approval":
            kind = "awaiting_approval"
        else:
            kind = "running"
        stamps = [int(c["labels"][LABEL_STARTED]) for c in found if c["labels"].get(LABEL_STARTED, "").isdigit()]
        started = db.iso(min(stamps)) if stamps else (db.iso(row["updated_at"]) if row else None)
        result.append({"session_id": sid, "agent": row["agent"] if row else None, "state": kind,
                       "started_at": started, "containers": [_container_view(c) for c in found]})
    return {"sandboxes": result}


async def stop(state: Any, project: str, session_id: str) -> dict[str, Any]:
    """Stop the sandbox of a session: interrupt its live turn and remove what is left of it.
    The session becomes idle with reason `interrupted`. On an idle session, a stale run that a
    failed turn left in flight is cleared as well."""
    manager = state.sessions
    row = await manager.row(project, session_id)  # 404 for a session of another project
    leftovers = [c for c in await _containers(state, project) if c["labels"].get(LABEL_SESSION) == session_id]
    if row["run_id"] is None:
        cleared = await manager.clear_stale_run(session_id)
        if not cleared and not leftovers:
            raise ApiError(409, "no_sandbox", f"Session {session_id} has no sandbox")
    else:
        await manager.interrupt(session_id)
        task = manager._tasks.get(session_id)
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), STOP_WAIT_SECONDS)
            except (asyncio.TimeoutError, Exception):
                pass
    # Whatever the turn did not remove itself (for example after a lost server).
    for c in [c for c in await _containers(state, project) if c["labels"].get(LABEL_SESSION) == session_id]:
        await eng.run(state.environments.binary, "rm", "-f", c["name"], timeout=60)
    return public(await manager.row(project, session_id))
