"""The platform calls of /v1: status, usage and sandboxes (docs/DISTRIBUTION.md section 5)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from bobos_server import __version__, db, engine as eng
from bobos_server.errors import ApiError, not_found
from bobos_server.sessions import public

# Labels of the native sandbox (bobos_sandbox.manager).
LABEL_SANDBOX, LABEL_SESSION = "io.bobos.sandbox", "io.bobos.session"
LABEL_TURN, LABEL_ROLE, LABEL_STARTED = "io.bobos.turn", "io.bobos.role", "io.bobos.started"
STOP_WAIT_SECONDS = 60.0


def _counts(engine: Any) -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT state, reason = 'awaiting_approval' AS waiting, count(*) FROM {db.SCHEMA}.sessions"
            " WHERE state <> 'ended' GROUP BY 1, 2")).all()
    counts = {"running": 0, "idle": 0, "awaiting_approval": 0}
    for state, waiting, n in rows:
        key = "awaiting_approval" if state == "idle" and waiting else state
        counts[key] = counts.get(key, 0) + n
    return counts


async def _containers(state: Any) -> list[dict[str, Any]]:
    """The native sandbox containers of this stack; none for the other runners."""
    if state.runner.name != "native":
        return []
    return await eng.containers(state.environments.binary, f"{LABEL_SANDBOX}={state.settings.sandbox_prefix}")


def _is_turn(container: dict[str, Any]) -> bool:
    labels = container["labels"]
    return LABEL_TURN in labels and LABEL_ROLE not in labels


async def status(state: Any) -> dict[str, Any]:
    database = "ok"
    sessions = {"running": 0, "idle": 0, "awaiting_approval": 0}
    try:
        sessions = await db.off_loop(_counts, state.engine)
    except Exception:
        database = "error"
    engine_state = await state.runner.health()
    if state.runner.name == "native":
        running = len({c["labels"].get(LABEL_SESSION) for c in await _containers(state)
                       if _is_turn(c) and c["state"] == "running"})
    else:
        running = state.sessions.live_turns()
    s = state.settings
    return {"version": __version__, "sandbox_image": s.sandbox_image, "sandbox_backend": s.sandbox_backend,
            "stack": s.project, "engine": engine_state, "database": database,
            "sessions": sessions, "sandboxes": {"running": running}}


def _usage_rows(engine: Any, since: datetime, agent: str | None) -> tuple[list, list]:
    where, params = "s.created_at >= :since", {"since": since}
    turn_where = "e.type = 'turn.completed' AND e.created_at >= :since"
    if agent:
        where += " AND s.agent = :agent"
        turn_where += " AND s.agent = :agent"
        params["agent"] = agent
    with engine.connect() as conn:
        sessions = conn.execute(text(
            f"SELECT s.agent, (s.created_at AT TIME ZONE 'UTC')::date AS day, count(*) FROM {db.SCHEMA}.sessions s"
            f" WHERE {where} GROUP BY 1, 2"), params).all()
        turns = conn.execute(text(
            "SELECT s.agent, (e.created_at AT TIME ZONE 'UTC')::date AS day, count(*),"
            " coalesce(sum(CASE WHEN jsonb_typeof(e.data->'usage'->'cost') = 'number'"
            "  THEN (e.data->'usage'->>'cost')::numeric ELSE 0 END), 0)"
            f" FROM {db.SCHEMA}.events e JOIN {db.SCHEMA}.sessions s ON s.id = e.session_id"
            f" WHERE {turn_where} GROUP BY 1, 2"), params).all()
    return sessions, turns


async def usage(state: Any, days: int, agent: str | None) -> dict[str, Any]:
    """Sessions started, turns completed and their cost, over the last `days` days (UTC)."""
    today = datetime.now(timezone.utc).date()
    first = today - timedelta(days=days - 1)
    since = datetime(first.year, first.month, first.day, tzinfo=timezone.utc)
    sessions, turns = await db.off_loop(_usage_rows, state.engine, since, agent)
    by_agent: dict[str, dict[str, Any]] = {}
    by_day = {first + timedelta(days=i): {"sessions": 0, "turns": 0, "cost": 0.0} for i in range(days)}

    def bucket(name: str) -> dict[str, Any]:
        return by_agent.setdefault(name, {"agent": name, "sessions": 0, "turns": 0, "cost": 0.0})

    for name, day, n in sessions:
        bucket(name)["sessions"] += n
        if day in by_day:
            by_day[day]["sessions"] += n
    for name, day, n, cost in turns:
        a = bucket(name)
        a["turns"] += n
        a["cost"] = round(a["cost"] + float(cost), 6)
        if day in by_day:
            by_day[day]["turns"] += n
            by_day[day]["cost"] = round(by_day[day]["cost"] + float(cost), 6)
    agents = sorted(by_agent.values(), key=lambda a: (-a["cost"], a["agent"]))
    totals = {"sessions": sum(a["sessions"] for a in agents), "turns": sum(a["turns"] for a in agents),
              "cost": round(sum(a["cost"] for a in agents), 6)}
    return {"days": days, "agent": agent, "totals": totals, "by_agent": agents,
            "by_day": [{"date": d.isoformat(), **v} for d, v in sorted(by_day.items())]}


def _container_view(c: dict[str, Any]) -> dict[str, Any]:
    labels = c["labels"]
    role = labels.get(LABEL_ROLE) or ("turn" if LABEL_TURN in labels else "helper")
    return {"name": c["name"], "state": c["state"], "role": role, "turn": labels.get(LABEL_TURN)}


async def sandboxes(state: Any) -> dict[str, Any]:
    """Every session with a live turn, and every session that still has sandbox containers."""
    live = await db.off_loop(state.sessions.store.with_live_turn)
    rows = {r["id"]: r for r in live}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for c in await _containers(state):
        sid = c["labels"].get(LABEL_SESSION)
        if sid:
            grouped.setdefault(sid, []).append(c)
    for sid in grouped:
        if sid not in rows:
            row = await db.off_loop(state.sessions.store.get, sid)
            if row is not None:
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


async def stop(state: Any, session_id: str) -> dict[str, Any]:
    """Stop the sandbox of a session: interrupt its live turn and remove what is left of it.
    The session becomes idle with reason `interrupted`."""
    manager = state.sessions
    row = await db.off_loop(manager.store.get, session_id)
    if row is None:
        raise not_found("Session", session_id)
    leftovers = [c for c in await _containers(state) if c["labels"].get(LABEL_SESSION) == session_id]
    if row["run_id"] is None and not leftovers:
        raise ApiError(409, "no_sandbox", f"Session {session_id} has no sandbox")
    if row["run_id"] is not None:
        await manager.interrupt(session_id)
        task = manager._tasks.get(session_id)
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), STOP_WAIT_SECONDS)
            except (asyncio.TimeoutError, Exception):
                pass
    # Whatever the turn did not remove itself (for example after a lost server).
    for c in [c for c in await _containers(state) if c["labels"].get(LABEL_SESSION) == session_id]:
        await eng.run(state.environments.binary, "rm", "-f", c["name"], timeout=60)
    return public(await manager._row(session_id))
