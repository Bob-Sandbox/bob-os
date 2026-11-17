"""Sessions: the state machine, the per-session event log, and the background turns.

State machine: `running` (a turn works) / `idle` with a reason / `ended`.
  start, message, push         idle|new -> running
  approval request             running  -> idle (awaiting_approval); the turn stays live
  decision (last pending)      idle (awaiting_approval) -> running
  turn ends                    running  -> idle (end_turn | limit | interrupted | error)
  restart                      idle|running -> idle (restarted); a live turn is interrupted first
  archive                      any      -> ended (archived)
  fork                         a new session, idle, from an idle or archived one with its volumes
The event log is gap-free per session: each append takes the next `seq` under a lock on the
session row, in the same transaction as the event rows.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import re
import time
from collections import defaultdict
from contextlib import aclosing
from typing import Any, AsyncIterator
from urllib.parse import urlsplit
from uuid import uuid4

from agno.exceptions import RunCancelledException, SessionBusyError
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Engine

from bobos_server import db
from bobos_server.agents import AgentStore, component_id
from bobos_server.environments import DEFAULT, EnvironmentStore, sandbox_network
from bobos_server.errors import ApiError, not_found
from bobos_server.eventmap import Out, Outcome, Translator, approval_from_paused
from bobos_server.memory import MemoryStores, check_attachments
from bobos_server.projects import Identity
from bobos_server.runner import TurnRequest, TurnRunner, is_run_output
from bobos_server.vault import Redactor, StreamRedactor, Vault

log = logging.getLogger("bobos.sessions")

PUSH = "/bobos:push"
LIMIT_REASONS = ("max_turns", "max_cost")
REPO_URL = re.compile(r"^https://[^\s/@]+(/[^\s]*)?$")
# A branch, tag or commit name (the runtime checks the same): no leading `-`, no `..`, no control
# or refspec characters.
REPO_REF = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/+-]{0,254}$")
# Live sandboxes (turns) at most, unless the setting says otherwise.
DEFAULT_MAX_SANDBOXES = 8
REATTACH_SECONDS = 90.0
GIT_TOKEN = "GIT_TOKEN"
GIT_USERNAME = "GIT_USERNAME"
# What a session may push through the git proxy (CONTRACTS section 3); `branches` by default.
PUSH_RULES = ("branches", "session", "all", "off")
# How long archive waits for a live turn to stop before it ends the session anyway.
ARCHIVE_WAIT_SECONDS = 60.0
# A quiet event stream sends a keepalive this often.
KEEPALIVE_SECONDS = 15.0
# A wait reads the session again and checks the caller's key at least this often.
WAIT_CHECK_SECONDS = 15.0
# The outcome of each reason of an idle session (docs/API.md section 3.4).
OUTCOMES = {"awaiting_approval": "awaiting_approval", "end_turn": "completed", "error": "failed",
            "limit": "limit", "interrupted": "interrupted", "restarted": "restarted"}
# At most this many warnings about events of one turn that could not be stored.
MAX_LEFT_OUT = 20
# How long a turn that failed on the server waits for its cancelled run to end before it closes it.
END_RUN_SECONDS = 120.0
# What Postgres refuses in text and JSONB: NUL (U+0000), and a lone UTF-16 surrogate.
UNSTORABLE = re.compile("[\x00\ud800-\udfff]")
# The most members whose secrets a fork's redaction covers (the starters along the fork chain).
MAX_FORK_MEMBERS = 64


def storable(value: Any) -> Any:
    """The value with each character Postgres refuses replaced by U+FFFD, in every string and
    every key of its dicts and lists. A tool result can hold a NUL (`/proc/*/cmdline`, a binary file)."""
    if isinstance(value, str):
        return UNSTORABLE.sub("\ufffd", value)
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [storable(v) for v in value]
    return value


def _require_open(conn: Any, project: str) -> None:
    """Refuse a write into an archived project. The shared lock holds off `archive` until the
    transaction ends, so a session cannot start in a project that is being archived."""
    archived = conn.execute(select(db.projects.c.archived).where(db.projects.c.name == project)
                            .with_for_update(read=True)).scalar()
    if archived is not False:
        raise ApiError(404, "project_not_found", f"Project {project!r} not found")


def _event(row: Any) -> dict[str, Any]:
    return {"seq": row["seq"], "session_id": row["session_id"], "type": row["type"],
            "created_at": db.iso(row["created_at"]), "data": row["data"]}


def repository(row: dict[str, Any]) -> dict[str, Any] | None:
    """The session's repository with its push rule (sessions from before the rule have `branches`)."""
    repo = row["repository"]
    return {**repo, "push": repo.get("push") or "branches"} if repo else None


def check_repository(repository: Any) -> dict[str, Any] | None:
    """A session's `repository` as given, checked, with its push rule (`branches` by default)."""
    if repository is None:
        return None
    if not isinstance(repository, dict) or not isinstance(repository.get("url"), str):
        raise ApiError(422, "invalid_request", "repository must be {\"url\", \"ref\"?}")
    bad = [k for k in repository if k not in ("url", "ref", "push")]
    if bad:
        raise ApiError(422, "unknown_key", f"unknown repository key: {bad[0]!r}")
    push = repository.get("push", "branches")
    if push not in PUSH_RULES:
        raise ApiError(422, "invalid_repository", f"repository.push must be one of {', '.join(PUSH_RULES)}")
    if not REPO_URL.fullmatch(repository["url"]):
        raise ApiError(422, "invalid_repository",
                       "repository.url must be an HTTPS git URL without credentials in it")
    ref = repository.get("ref")
    if ref is not None and not (isinstance(ref, str) and REPO_REF.fullmatch(ref) and ".." not in ref
                                and "//" not in ref and not ref.endswith(("/", ".", ".lock"))):
        raise ApiError(422, "invalid_repository", "repository.ref must be a branch, tag or commit name")
    return {"url": repository["url"], **({"ref": ref} if ref else {}), "push": push}


def public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "project": row["project"],
        "created_by": {"id": row["created_by"], "name": row["created_by_name"]},
        "title": row["title"], "agent": row["agent"], "agent_version": row["agent_version"],
        "environment": row["environment"], "repository": repository(row),
        "state": row["state"], "reason": row["reason"],
        "pending_approvals": row["pending_approvals"] or [],
        "turns": row["turns"], "usage": row["usage"] or {},
        "memory_stores": [{"store": a["store"], "access": a["access"], "instructions": a.get("instructions")}
                          for a in row.get("memory_stores") or []],
        "forked_from": ({"session": row["forked_from"]["session"], "seq": row["forked_from"]["seq"]}
                        if row.get("forked_from") else None),
        "created_at": db.iso(row["created_at"]), "updated_at": db.iso(row["updated_at"]),
        "last_seq": row["last_seq"],
    }


def outcome(row: dict[str, Any]) -> str | None:
    """How the session's turn went, in one word (docs/API.md section 3.4): None while it runs. A
    reason that this table does not know is its own outcome."""
    if row["state"] == "running":
        return None
    if row["state"] == "ended":
        return "archived"
    if row["reason"] is None:
        return "idle"  # no turn has ended
    return OUTCOMES.get(row["reason"], row["reason"])


# The usage of one session, by day, added to `deleted_usage`: the same counts as stack._usage_rows.
_KEEP_USAGE = f"""
INSERT INTO {db.SCHEMA}.deleted_usage (project, agent, member, day, sessions, turns, cost)
SELECT project, agent, member, day, sum(sessions), sum(turns), sum(cost) FROM (
    SELECT s.project, s.agent, s.created_by_name AS member, (s.created_at AT TIME ZONE 'UTC')::date AS day,
           1 AS sessions, 0 AS turns, 0::numeric AS cost
      FROM {db.SCHEMA}.sessions s WHERE s.id = :id
    UNION ALL
    SELECT s.project, s.agent, s.created_by_name, (e.created_at AT TIME ZONE 'UTC')::date, 0, 1,
           CASE WHEN jsonb_typeof(e.data->'usage'->'cost') = 'number'
                THEN (e.data->'usage'->>'cost')::numeric ELSE 0 END
      FROM {db.SCHEMA}.events e JOIN {db.SCHEMA}.sessions s ON s.id = e.session_id
     WHERE e.session_id = :id AND e.type = 'turn.completed'
) usage GROUP BY project, agent, member, day
ON CONFLICT (project, agent, member, day) DO UPDATE SET
    sessions = {db.SCHEMA}.deleted_usage.sessions + excluded.sessions,
    turns = {db.SCHEMA}.deleted_usage.turns + excluded.turns,
    cost = {db.SCHEMA}.deleted_usage.cost + excluded.cost
"""

class SessionStore:
    """Synchronous database access; the manager calls it off the event loop."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def insert(self, values: dict[str, Any], then: Any = None) -> None:
        """Insert a session; `then(conn)` runs in the same transaction (its memory stores)."""
        with self.engine.begin() as conn:
            _require_open(conn, values["project"])
            conn.execute(db.sessions.insert().values(**values))
            if then is not None:
                then(conn)

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(db.sessions).where(db.sessions.c.id == session_id)).mappings().first()
            return dict(row) if row else None

    def list(self, project: str, agent: str | None, state: str | None, limit: int,
             member: str | None = None) -> list[dict[str, Any]]:
        query = (select(db.sessions).where(db.sessions.c.project == project)
                 .order_by(db.sessions.c.created_at.desc()).limit(limit))
        if member:
            query = query.where(db.sessions.c.created_by == member)
        if agent:
            query = query.where(db.sessions.c.agent == agent)
        if state:
            query = query.where(db.sessions.c.state == state)
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings()]

    def with_live_turn(self, project: str | None = None) -> list[dict[str, Any]]:
        """Sessions with a live turn: of one project, or of every project (restart recovery)."""
        query = select(db.sessions).where(db.sessions.c.run_id.isnot(None))
        if project is not None:
            query = query.where(db.sessions.c.project == project)
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings()]

    def append(
        self,
        session_id: str,
        items: list[tuple[str, dict[str, Any]]],
        updates: dict[str, Any] | None = None,
        expect_run: str | None = None,
        fn: Any = None,
        open_project: bool = False,
        then: Any = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Append events and update the session in one transaction.

        `fn(row) -> (items, updates)` computes them from the locked row instead, for changes
        that depend on the current state. With `open_project`, the session's project must not be
        archived. `then(conn)` runs in the same transaction, after the update (a deployment run's
        link to the session). Returns the new row and the stored events.
        """
        with self.engine.begin() as conn:
            row = conn.execute(
                select(db.sessions).where(db.sessions.c.id == session_id).with_for_update()
            ).mappings().first()
            if row is None:
                raise not_found("Session", session_id)
            row = dict(row)
            if open_project:
                _require_open(conn, row["project"])
            if expect_run is not None and row["run_id"] != expect_run:
                return row, []
            if fn is not None:
                items, updates = fn(row)
            # The one writer of events: what is stored, and published from `stored`, is storable.
            items = [(kind, storable(data)) for kind, data in items]
            updates = storable(updates or {})
            stamp = db.now()
            seq = row["last_seq"]
            stored = []
            for kind, data in items:
                seq += 1
                stored.append({"session_id": session_id, "seq": seq, "type": kind, "data": data, "created_at": stamp})
            if stored:
                conn.execute(db.events.insert(), stored)
            values = {**updates, "last_seq": seq, "updated_at": stamp}
            conn.execute(update(db.sessions).where(db.sessions.c.id == session_id).values(**values))
            if then is not None:
                then(conn)
            row.update(values)
            return row, [_event(e) for e in stored]

    def events(self, session_id: str, after: int, limit: int) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(db.events).where(db.events.c.session_id == session_id, db.events.c.seq > after)
                .order_by(db.events.c.seq).limit(limit)
            ).mappings()
            return [_event(r) for r in rows]

    def last_error(self, session_id: str) -> str | None:
        """The message of the session's last `session.error` event."""
        e = db.events
        with self.engine.connect() as conn:
            data = conn.execute(select(e.c.data).where(e.c.session_id == session_id, e.c.type == "session.error")
                                .order_by(e.c.seq.desc()).limit(1)).scalar()
        return (data or {}).get("message")

    def pull_requests(self, session_id: str) -> list[dict[str, Any]]:
        """The session's pull requests, oldest first: the data of each `repository.pull_request`
        event, with the event's seq."""
        e = db.events
        with self.engine.connect() as conn:
            rows = conn.execute(select(e.c.seq, e.c.data).where(e.c.session_id == session_id,
                                                                e.c.type == "repository.pull_request")
                                .order_by(e.c.seq))
            return [{**row.data, "seq": row.seq} for row in rows]

    def delete(self, session_id: str) -> None:
        """Remove the session's events and the session, in one transaction. Their usage (the
        session, its turns and their cost) goes to `deleted_usage` first, without any content."""
        with self.engine.begin() as conn:
            locked = conn.execute(
                select(db.sessions.c.id).where(db.sessions.c.id == session_id).with_for_update()).first()
            if locked is None:
                return  # a concurrent delete was first; its usage is counted once
            conn.execute(text(_KEEP_USAGE), {"id": session_id})
            conn.execute(delete(db.events).where(db.events.c.session_id == session_id))
            conn.execute(delete(db.session_memory).where(db.session_memory.c.session_id == session_id))
            conn.execute(delete(db.sessions).where(db.sessions.c.id == session_id))


class Bus:
    """In-process fan-out of new events (stored and deltas) to live streams."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def subscribe(self, session_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=10000)
        self._subscribers[session_id].add(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: asyncio.Queue) -> None:
        self._subscribers[session_id].discard(queue)
        if not self._subscribers[session_id]:
            self._subscribers.pop(session_id, None)

    def publish(self, session_id: str, item: dict[str, Any]) -> None:
        for queue in list(self._subscribers.get(session_id, ())):
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                # A stalled reader re-reads from the database; tell it to resync.
                with_resync = {"type": "_resync"}
                try:
                    queue.get_nowait()
                    queue.put_nowait(with_resync)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass


def _amount(value: Any) -> float:
    """A finite number of 0 or more from a sandbox report, else 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return 0
    return value


def _usage(old: dict[str, Any], turn: dict[str, Any] | None) -> dict[str, Any]:
    """The session's usage after a turn: the server's own totals, the sum of what each turn reported.

    The sandbox's own running total (`total_cost`) is not used: the agent can write to the sandbox.
    """
    usage = dict(old or {})
    if not turn:
        return usage
    for key in ("num_turns", "duration_ms", "num_tool_calls"):
        if key in turn:
            usage[key] = usage.get(key, 0) + _amount(turn.get(key))
    cost = _amount(turn.get("cost"))
    usage["total_cost"] = round(usage.get("total_cost", 0) + cost, 6)
    usage["last_turn_cost"] = cost
    return usage


def budget(definition: dict[str, Any], usage: dict[str, Any]) -> dict[str, Any]:
    """What the session's limits leave for the next turn: `{"max_turns", "max_cost"}`, None for no limit.

    It goes to the runtime as run metadata `bobos.budget`; the runtime then counts nothing itself."""
    left: dict[str, Any] = {"max_turns": None, "max_cost": None}
    if definition.get("max_turns") is not None:
        left["max_turns"] = max(0, int(definition["max_turns"]) - int((usage or {}).get("num_turns", 0)))
    if definition.get("max_cost") is not None:
        left["max_cost"] = max(0.0, round(float(definition["max_cost"]) - float((usage or {}).get("total_cost", 0)), 6))
    return left


def used_up(left: dict[str, Any]) -> str | None:
    """The limit a budget has nothing left of, else None."""
    if left.get("max_turns") is not None and left["max_turns"] <= 0:
        return "max_turns"
    if left.get("max_cost") is not None and left["max_cost"] <= 0:
        return "max_cost"
    return None


class SessionManager:
    def __init__(self, engine: Engine, agents: AgentStore, environments: EnvironmentStore,
                 vault: Vault, runner: TurnRunner, agno_db: Any = None, memory: MemoryStores | None = None) -> None:
        self.store = SessionStore(engine)
        self.memory = memory or MemoryStores(engine)
        self.agents, self.environments, self.vault, self.runner = agents, environments, vault, runner
        # Agno's own tables hold each session's runs and conversation too; a delete removes them.
        self.agno_db = agno_db
        self.bus = Bus()
        self._tasks: dict[str, asyncio.Task] = {}
        self._requests: dict[str, TurnRequest] = {}
        self._redactors: dict[str, Redactor] = {}
        self._streams: dict[str, StreamRedactor] = {}
        # The translator of each live turn: its buffer holds the text of the message Bob is writing.
        self._translators: dict[str, Translator] = {}
        self._archiving: set[str] = set()
        # Sessions whose stale run is being cleared (clear_stale_run): no turn starts meanwhile.
        self._clearing: set[str] = set()
        # Sessions whose volumes are being copied to a fork: no turn starts and no archive runs.
        self._forking: dict[str, int] = defaultdict(int)
        # Sessions being restarted: no other turn starts until the restart has set the session idle.
        self._restarting: set[str] = set()
        # The runner's own tool call id of each pending approval, by session and approval id. It is
        # kept raw, in memory only: stored events and pending_approvals carry the redacted form,
        # which may not match what the runner waits for.
        self._calls: dict[str, dict[str, str]] = {}
        # The run ids of turns a person interrupted: a cancelled turn is `interrupted` only then.
        self._interrupted: set[str] = set()
        # Warnings about events a live turn could not store, by run id; they go to turn.completed.
        self._left_out: dict[str, list[str]] = {}
        self._closing = False

    # -- helpers ------------------------------------------------------------

    async def _append(self, session_id: str, items: list[tuple[str, dict]], updates: dict | None = None,
                      expect_run: str | None = None, fn: Any = None, open_project: bool = False,
                      then: Any = None) -> dict[str, Any]:
        redact = self._redactors.get(session_id)
        if redact is not None and fn is None:
            items = [(kind, redact(data)) for kind, data in items]
        row, stored = await db.off_loop(self.store.append, session_id, items, updates, expect_run, fn, open_project,
                                        then)
        for event in stored:
            self.bus.publish(session_id, event)
        return row

    async def _row(self, session_id: str, project: str | None = None) -> dict[str, Any]:
        """The session; with `project`, a session of another project is not found."""
        row = await db.off_loop(self.store.get, session_id)
        if row is None or (project is not None and row["project"] != project):
            raise not_found("Session", session_id)
        return row

    async def _redactor(self, row: dict[str, Any]) -> Redactor:
        """Every project secret of the session's project and every member secret of its starter. A
        fork also covers the starters of every session it was forked from: the copied workspace
        and conversation can hold their values."""
        members = [row["created_by"], *((row.get("forked_from") or {}).get("members") or [])]
        pairs: list[tuple[str, str]] = []
        for member in dict.fromkeys(members):
            pairs += await db.off_loop(self.vault.pairs, row["project"], member)
        return Redactor(pairs)

    async def _request(self, row: dict[str, Any], text: str, run_id: str, reattach: bool = False) -> TurnRequest:
        project = row["project"]
        _, definition = await db.off_loop(self.agents.resolve, project, row["agent"], row["agent_version"])
        environment = await db.off_loop(self.environments.record, project, row["environment"])
        guard = getattr(self, "guard", None)
        if guard is not None and not reattach:
            await guard.check(environment["image"])  # the same release as the server (versioncheck.py)
        names =["BOB_API_KEY", *(definition.get("secrets") or []), *(environment["spec"].get("secrets") or [])]
        # GIT_TOKEN (and GIT_USERNAME) go to the turn's git proxy only, never into the sandbox's
        # environment, and only for a session with a repository. Both are optional. The vault is
        # read at each turn start, so a new value applies at the next turn. Each name is the member
        # secret of the session's starter if there is one, else the project secret.
        repo = repository(row)
        wanted = names + ([GIT_TOKEN, GIT_USERNAME] if repo else [])
        values = await db.off_loop(self.vault.values, project, row["created_by"], wanted)
        git_values = {name: values[name] for name in (GIT_TOKEN, GIT_USERNAME) if name in values}
        for name in git_values:
            if name not in names:  # in the sandbox only when the agent or environment names it itself
                values.pop(name)
        missing = [n for n in dict.fromkeys(names) if n not in values]
        if "BOB_API_KEY" in missing:
            raise ApiError(409, "missing_bob_api_key",
                           f"No BOB_API_KEY secret is stored for {row['created_by_name']} or for project {project}. "
                           "Run: bobos secrets set BOB_API_KEY --mine (your own key), "
                           "or: bobos secrets set BOB_API_KEY (the key of the project)")
        if missing:
            raise ApiError(409, "missing_secret",
                           f"Secrets not in the vault: {', '.join(missing)}. Run: bobos secrets set {missing[0]}")
        env = {**environment["spec"].get("env", {}), **values, **self._extra_env()}
        # The session's limits are counted here, never in the sandbox: the turn gets what is left.
        metadata: dict[str, Any] = {"bobos": {"budget": budget(definition, row["usage"])}}
        git = None
        if repo:
            metadata["bobos"]["repository"] = repo
            git = {**repo, "token": git_values.get(GIT_TOKEN), "username": git_values.get(GIT_USERNAME),
                   "insecure": urlsplit(repo["url"]).netloc in tuple(getattr(self, "insecure_git", ()))}
        # Each attached store's files, as they are now; a push turn runs no Bob and gets none.
        memory, given = [], {}
        if row.get("memory_stores") and not text.startswith(PUSH):
            memory, given = await db.off_loop(self.memory.snapshot, row["memory_stores"])
        return TurnRequest(
            session_id=row["id"], run_id=run_id, agent_id=component_id(project, row["agent"]),
            agent_version=row["agent_version"], definition=definition, image=environment["image"], env=env,
            input=text, metadata=metadata, reattach=reattach,
            network=sandbox_network(environment["spec"], env), git=git, project=project,
            memory=memory, memory_given=given,
        )

    def _extra_env(self) -> dict[str, str]:
        return dict(getattr(self, "extra_env", {}) or {})

    # -- API operations -------------------------------------------------------

    async def create(self, who: Identity, body: dict[str, Any], *, run_id: str | None = None) -> dict[str, Any]:
        """Start a session in the caller's project; its turns use the caller's secrets.

        `run_id` (a deployment run, never from `body`) is linked to the session in the transaction
        that starts its first turn: a run with a session always started a turn."""
        agent = body.get("agent")
        message = body.get("message")
        if not isinstance(agent, str) or not agent:
            raise ApiError(422, "invalid_request", "agent is required")
        if not isinstance(message, str) or not message.strip():
            raise ApiError(422, "invalid_request", "message is required")
        version = body.get("agent_version")
        if version is not None and (type(version) is not int or version < 1):
            raise ApiError(422, "invalid_request", "agent_version must be a positive integer")
        repository = check_repository(body.get("repository"))
        environment = body.get("environment") or DEFAULT
        title = body.get("title")
        if title is not None and not isinstance(title, str):
            raise ApiError(422, "invalid_request", "title must be a string")
        memory_stores = check_attachments(body.get("memory_stores"))
        if memory_stores and getattr(self, "backend", "native") == "agno":
            raise ApiError(422, "memory_unsupported", "Memory stores need the native sandbox backend "
                                                      "(BOBOS_SANDBOX_BACKEND=native)")
        agent_version, _ = await db.off_loop(self.agents.resolve, who.project, agent, version)
        memory_stores = await db.off_loop(self.memory.resolve, who.project, memory_stores)
        now = db.now()
        row = {
            "id": "sesn_" + uuid4().hex[:24], "project": who.project,
            "created_by": who.member_id, "created_by_name": who.member_name,
            "agent": agent, "agent_version": agent_version, "environment": environment,
            "repository": repository, "state": "idle", "reason": None, "pending_approvals": [],
            "turns": 0, "usage": {}, "last_seq": 0, "run_events_seen": 0, "memory_stores": memory_stores,
            "created_at": now, "updated_at": now,
        }
        row["title"] = (await self._redactor(row))(title or message.strip().splitlines()[0][:80])
        request = await self._request(row, message, str(uuid4()))  # validates environment and secrets first
        # The slot is reserved in the same step as the check (no await between), so two starts
        # cannot both pass, and a 429 leaves no session behind.
        self._check_capacity(row["id"])
        self._requests[row["id"]] = request
        link = None
        if run_id is not None:
            def link(conn: Any) -> None:
                r = db.deployment_runs
                linked = conn.execute(update(r).where(r.c.id == run_id, r.c.session_id.is_(None), r.c.error.is_(None))
                                      .values(session_id=row["id"])).rowcount
                if linked != 1:  # the run was completed as failed meanwhile (a cancelled firing): no turn starts
                    raise ApiError(409, "run_interrupted", "The run was completed before its session started. "
                                                           "No session started.")
        try:
            # The stores are checked again, locked, in the transaction that inserts the session.
            attach = (lambda conn: self.memory.attach(conn, who.project, row["id"], memory_stores)) if memory_stores else None
            await db.off_loop(self.store.insert, row, attach)
            return await self._start_turn(row, request, kind="message", user_text=message, then=link)
        except BaseException:
            # Before the turn launched, the reservation is this call's to release; after, the turn owns it.
            if self._requests.get(row["id"]) is request and row["id"] not in self._tasks:
                self._requests.pop(row["id"], None)
            raise

    async def _start_turn(self, session: dict, request: TurnRequest, kind: str, user_text: str | None,
                          then: Any = None) -> dict:
        """`then(conn)` runs in the transaction that starts the turn."""
        session_id = session["id"]
        def change(row: dict) -> tuple[list, dict]:
            if row["state"] == "ended":
                raise ApiError(409, "session_ended", "The session is archived")
            if row["run_id"] is not None:
                raise ApiError(409, "session_busy", "The session is working on a turn"
                               + (" and waits for an approval" if row["reason"] == "awaiting_approval" else ""))
            items = []
            if user_text is not None:
                items.append(("user.message", {"text": user_text}))
            items.append(("session.state", {"state": "running", "reason": None}))
            return items, {"state": "running", "reason": None, "run_id": request.run_id,
                           "run_input": request.input, "run_kind": kind, "run_events_seen": 0,
                           "pending_approvals": []}

        redact = await self._redactor(session)
        # Agno stores the run input as given; Bob never needs a secret value in a message.
        request.input = redact.text(request.input)
        request.redact = redact.text
        if session_id in self._archiving:
            raise ApiError(409, "session_ended", "The session is being archived")
        if session_id in self._clearing:
            raise ApiError(409, "session_busy", "A stale run of the session is being cleared; send again in a moment")
        if self._forking.get(session_id):
            raise ApiError(409, "session_busy", "The session is being forked; try again in a moment")
        if session_id in self._restarting:
            raise ApiError(409, "session_busy", "The session is being restarted; send again in a moment")
        self._check_capacity(session_id)

        def redacted(row: dict) -> tuple[list, dict]:
            items, updates = change(row)
            return [(k, redact(d)) for k, d in items], updates

        # Known before the commit, so an interrupt that follows at once finds the turn.
        previous = self._requests.get(session_id)
        self._requests[session_id] = request
        self._redactors[session_id] = redact
        try:
            # A turn starts only in an open project: `archive` refuses a project with a live turn.
            row = await self._append(session_id, [], fn=redacted, open_project=True, then=then)
        except BaseException:
            if previous is None:
                self._requests.pop(session_id, None)
            else:
                self._requests[session_id] = previous
            raise
        if request.memory_given:
            try:  # the server's record; the turn compares with the request's own copy
                await db.off_loop(self.memory.record_given, session_id, request.memory_given)
            except Exception as error:
                log.warning("recording the memory given to %s failed: %s", session_id, error)
        self._launch(request, skip=0)
        return public(row)

    def _launch(self, request: TurnRequest, skip: int) -> None:
        self._requests[request.session_id] = request
        task = asyncio.create_task(self._turn(request, skip), name=f"turn-{request.session_id}")
        self._tasks[request.session_id] = task

    async def send(self, session_id: str, text: Any) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise ApiError(422, "invalid_request", "message is required")
        if text.startswith(PUSH):
            raise ApiError(422, "invalid_request", f"Messages that start with {PUSH} are control messages; use push")
        row = await self._row(session_id)
        self._check_free(row)
        request = await self._request(row, text, str(uuid4()))
        return await self._start_turn(row, request, kind="message", user_text=text)

    async def push(self, session_id: str) -> dict[str, Any]:
        row = await self._row(session_id)
        self._check_free(row)
        if not row["repository"]:
            raise ApiError(409, "no_repository", "The session has no repository to push to")
        if repository(row)["push"] == "off":
            raise ApiError(409, "push_not_allowed", "The session is read-only (push rule off), so it cannot push")
        request = await self._request(row, PUSH, str(uuid4()))
        return await self._start_turn(row, request, kind="push", user_text=None)

    async def fork(self, who: Identity, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Start a new session from a copy of this one (CONTRACTS section 3), as the caller: the same
        settings, a copy of the workspace and of Bob's conversation (not with `empty`), a branch of
        its own, usage from zero. The source must have no live turn (idle), or be archived with its
        volumes still present. The source's volumes are copied while no turn can start on it."""
        version = body.get("agent_version")
        if version is not None and version != "latest" and (type(version) is not int or version < 1):
            raise ApiError(422, "invalid_request", 'agent_version must be a positive integer or "latest"')
        environment = body.get("environment")
        if environment is not None and (not isinstance(environment, str) or not environment):
            raise ApiError(422, "invalid_request", "environment must be the name of an environment")
        title = body.get("title")
        if title is not None and not isinstance(title, str):
            raise ApiError(422, "invalid_request", "title must be a string")
        message = body.get("message")
        if message is not None and (not isinstance(message, str) or not message.strip()):
            raise ApiError(422, "invalid_request", "message must be text")
        if message is not None and message.startswith(PUSH):
            raise ApiError(422, "invalid_request", f"Messages that start with {PUSH} are control messages; use push")
        empty = body.get("empty", False)
        if not isinstance(empty, bool):
            raise ApiError(422, "invalid_request", "empty must be true or false")
        self._forking[session_id] += 1  # before any await: no turn starts and no archive runs from here on
        copied: TurnRequest | None = None
        try:
            source = await self._row(session_id, who.project)
            if source["run_id"] is not None or session_id in self._requests:
                raise ApiError(409, "session_busy", "The session is working on a turn"
                               + (" and waits for an approval" if source["reason"] == "awaiting_approval" else "")
                               + "; fork it when it is idle")
            if session_id in self._archiving:
                raise ApiError(409, "session_busy", "The session is being archived")
            # Whose member secrets the fork's redaction covers: every starter along the chain. A
            # longer chain is refused, never cut: no one's secrets may stop being redacted.
            members = list(dict.fromkeys([*((source.get("forked_from") or {}).get("members") or []),
                                          source["created_by"]]))
            if len(dict.fromkeys([who.member_id, *members])) > MAX_FORK_MEMBERS:
                raise ApiError(409, "fork_chain_too_long",
                               f"The session was forked from sessions of more than {MAX_FORK_MEMBERS} members; "
                               "start a new session instead")
            wanted = source["agent_version"] if version is None else None if version == "latest" else version
            agent_version, _ = await db.off_loop(self.agents.resolve, who.project, source["agent"], wanted)
            memory_stores = await db.off_loop(self.memory.resolve, who.project, [
                {"store": a["store"], "access": a["access"], "instructions": a.get("instructions")}
                for a in source.get("memory_stores") or []])
            now = db.now()
            from_seq = source["last_seq"]
            row = {
                "id": "sesn_" + uuid4().hex[:24], "project": who.project,
                "created_by": who.member_id, "created_by_name": who.member_name,
                "agent": source["agent"], "agent_version": agent_version,
                "environment": environment or source["environment"], "repository": source["repository"],
                "state": "idle", "reason": None, "pending_approvals": [], "turns": 0, "usage": {},
                "last_seq": 1, "run_id": None, "run_events_seen": 0, "memory_stores": memory_stores,
                "forked_from": {"session": session_id, "seq": from_seq, "members": members},
                "created_at": now, "updated_at": now,
            }
            row["title"] = (await self._redactor(row))(title or f"{source['title'] or session_id} (fork)")
            # The forking member's vault, the environment and the image are checked before the copy.
            request = await self._request(row, message or "", str(uuid4()))
            if message is not None:
                self._check_capacity(row["id"])
            target = await self._bare_request(row)
            try:
                await self.runner.fork_session(await self._bare_request(source), target, conversation=not empty)
            except ApiError:
                raise
            except Exception as error:  # the runner removed what it copied
                raise ApiError(500, "fork_failed", f"The session's volumes could not be copied: {error}") from error
            copied = target
            forked = {"session_id": row["id"], "seq": 1, "type": "session.forked", "created_at": now,
                      "data": {"from_session": session_id, "from_seq": from_seq}}

            def then(conn: Any) -> None:
                if memory_stores:  # checked again, locked, as for a new session
                    self.memory.attach(conn, who.project, row["id"], memory_stores)
                conn.execute(db.events.insert(), [forked])

            await db.off_loop(self.store.insert, row, then)
        except BaseException:
            if copied is not None:
                try:
                    await self.runner.archive_session(copied)
                except Exception as error:
                    log.warning("removing the copied volumes of fork %s failed: %s", copied.session_id, error)
            raise
        finally:
            self._forking[session_id] -= 1
            if self._forking[session_id] <= 0:
                self._forking.pop(session_id, None)
        # The fork's own first event names the source. An archived source gets no event: `ended`
        # stays its last event.
        if source["state"] != "ended":
            try:
                await self._append(session_id, [("session.forked_to", {"to_session": row["id"], "from_seq": from_seq})])
            except Exception as error:
                log.warning("recording fork %s in session %s failed: %s", row["id"], session_id, error)
        if message is None:
            return public(row)
        return await self._start_turn(row, request, kind="message", user_text=message)

    def _check_capacity(self, session_id: str) -> None:
        """Refuse a new turn when `max_sandboxes` turns are live. `_requests` holds every live turn
        and every reserved slot. A start sets it before its next await after this check (`create`
        right here, `_start_turn` just after its own check), so two starts cannot both pass."""
        limit = getattr(self, "max_sandboxes", DEFAULT_MAX_SANDBOXES)
        live = sum(1 for sid in self._requests if sid != session_id)
        if live >= limit:
            raise ApiError(429, "too_many_sandboxes",
                           f"The server already runs {live} sandboxes, its limit (BOBOS_MAX_SANDBOXES={limit}). "
                           "Wait until a turn ends, or stop one with: bobos sandboxes stop <session>")

    async def restart(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Continue a session in place (CONTRACTS section 3): stop a live turn, clear a stale run in
        the runner (`clear_stale_run`), optionally move the session to another agent version, and
        leave it `idle (restarted)`. With `message`, a turn starts at once. The workspace and Bob's
        conversation are kept."""
        version = body.get("agent_version")
        if version is not None and version != "latest" and (type(version) is not int or version < 1):
            raise ApiError(422, "invalid_request", 'agent_version must be a positive integer or "latest"')
        message = body.get("message")
        if message is not None and (not isinstance(message, str) or not message.strip()):
            raise ApiError(422, "invalid_request", "message must be text")
        if message is not None and message.startswith(PUSH):
            raise ApiError(422, "invalid_request", f"Messages that start with {PUSH} are control messages; use push")
        row = await self._row(session_id)
        if row["state"] == "ended" or session_id in self._archiving:
            raise ApiError(409, "session_ended", "The session is archived and its volumes are gone; "
                                                 "fork it while its volumes exist, or start a new session")
        if session_id in self._restarting:
            raise ApiError(409, "session_busy", "The session is already being restarted")
        self._restarting.add(session_id)  # no other turn starts until the session is idle (restarted)
        try:
            if row["run_id"] is not None:
                await self._stop_turn(row)
            await self.clear_stale_run(session_id)
            row = await self._row(session_id)
            if row["state"] == "ended":
                raise ApiError(409, "session_ended", "The session was archived during the restart")
            if row["run_id"] is not None:
                raise ApiError(409, "session_busy", "The turn did not stop in time; restart the session again")
            new_version = row["agent_version"]
            if version is not None:
                new_version, _ = await db.off_loop(self.agents.resolve, row["project"], row["agent"],
                                                   None if version == "latest" else version)

            def change(current: dict) -> tuple[list, dict]:
                if current["run_id"] is not None or current["state"] == "ended":
                    raise ApiError(409, "session_busy", "The session changed during the restart; restart it again")
                items: list[tuple[str, dict]] = []
                updates: dict[str, Any] = {"state": "idle", "reason": "restarted", "pending_approvals": []}
                if new_version != current["agent_version"]:
                    items.append(("session.agent_version", {"from": current["agent_version"], "to": new_version}))
                    updates["agent_version"] = new_version
                items.append(("session.state", {"state": "idle", "reason": "restarted"}))
                return items, updates

            row = await self._append(session_id, [], fn=change)
        finally:
            self._restarting.discard(session_id)
        if message is None:
            return public(row)
        request = await self._request(row, message, str(uuid4()))
        return await self._start_turn(row, request, kind="message", user_text=message)

    async def _stop_turn(self, row: dict[str, Any]) -> None:
        """Interrupt the session's live turn and wait for it to end. A turn that no task of this
        server runs any more is ended as an error, so its run can be cleared."""
        session_id = row["id"]
        request = self._requests.get(session_id)
        if request is None or request.run_id != row["run_id"]:
            await self._fail_live(row, "The turn was not live on this server; the restart ended it")
            return
        await self.interrupt(session_id)
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), ARCHIVE_WAIT_SECONDS)
            except (asyncio.TimeoutError, Exception):
                pass

    def _check_free(self, row: dict) -> None:
        if row["state"] == "ended" or row["id"] in self._archiving:
            raise ApiError(409, "session_ended", "The session is archived")
        if row["run_id"] is not None:
            raise ApiError(409, "session_busy", "The session is working on a turn"
                           + (" and waits for an approval" if row["reason"] == "awaiting_approval" else ""))

    async def interrupt(self, session_id: str) -> dict[str, Any]:
        row = await self._row(session_id)
        request = self._requests.get(session_id)
        if row["run_id"] is None and request is None:
            await self.clear_stale_run(session_id)  # no turn to stop; a run a failed turn left is cleared
            return public(row)
        if row["run_id"] is None or request is None or request.run_id != row["run_id"]:
            return public(row)
        # Logged only while the turn is still live; a turn that has just ended is not cancelled.
        row = await self._append(session_id, [("user.interrupt", {})], expect_run=request.run_id)
        if row["run_id"] == request.run_id:
            self._interrupted.add(request.run_id)
            await self.runner.cancel(request)
        return public(row)

    async def decide(self, session_id: str, approval_id: str, decision: Any) -> dict[str, Any]:
        if decision not in ("allow", "deny"):
            raise ApiError(422, "invalid_request", "decision must be 'allow' or 'deny'")
        row = await self._row(session_id)
        pending = [a for a in row["pending_approvals"] or [] if a["id"] == approval_id]
        if not pending:
            raise ApiError(404, "not_found", f"Approval {approval_id!r} is not pending on this session")
        request = self._requests.get(session_id)
        if request is None or request.run_id != row["run_id"]:
            raise ApiError(409, "turn_not_live", "The turn that asked for this approval is not live on this server")
        def change(current: dict) -> tuple[list, dict]:
            if current["run_id"] != request.run_id or not any(
                    a["id"] == approval_id for a in current["pending_approvals"] or []):
                raise ApiError(404, "not_found", f"Approval {approval_id!r} is not pending on this session")
            left = [a for a in current["pending_approvals"] or [] if a["id"] != approval_id]
            items = [("user.approval", {"approval_id": approval_id, "decision": decision,
                                        "tool_call_id": pending[0].get("tool_call_id")})]
            updates: dict[str, Any] = {"pending_approvals": left}
            if not left and current["state"] == "idle":
                items.append(("session.state", {"state": "running", "reason": None}))
                updates.update(state="running", reason=None)
            return items, updates

        # Logged before delivery, so the decision precedes everything the turn does after it.
        row = await self._append(session_id, [], fn=change)
        try:
            # The runner answers the model's tool call; the API only ever sees the server's id.
            raw = self._calls.get(session_id, {}).get(approval_id)
            await self.runner.decide(request, raw or pending[0].get("tool_call_id") or approval_id, decision == "allow")
        except (LookupError, ValueError) as error:
            def undo(current: dict) -> tuple[list, dict]:
                if current["run_id"] != request.run_id:
                    return [], {}
                items = [("session.error", {"message": f"The decision was not delivered: {error}"})]
                updates: dict[str, Any] = {"pending_approvals": (current["pending_approvals"] or []) + pending}
                if current["state"] == "running":
                    items.append(("session.state", {"state": "idle", "reason": "awaiting_approval"}))
                    updates.update(state="idle", reason="awaiting_approval")
                return items, updates

            await self._append(session_id, [], fn=undo)
            raise ApiError(409, "approval_not_pending", str(error)) from error
        return public(row)

    async def archive(self, session_id: str) -> dict[str, Any]:
        """End the session. A live turn is stopped first, so `session.state ended` is the last event."""
        row = await self._row(session_id)
        if row["state"] == "ended":
            return public(row)
        if self._forking.get(session_id):
            raise ApiError(409, "session_busy", "The session is being forked; try again in a moment")
        self._archiving.add(session_id)  # no new turn starts from here on
        try:
            request = self._requests.get(session_id)
            task = self._tasks.get(session_id)
            if row["run_id"] is not None and request is not None:
                self._interrupted.add(request.run_id)  # a person ends the session: as an interrupt
                try:
                    await self.runner.cancel(request)
                except Exception as error:  # the session ends either way
                    log.warning("cancel on archive failed for %s: %s", session_id, error)
                if task is not None and not task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(task), ARCHIVE_WAIT_SECONDS)
                    except (asyncio.TimeoutError, Exception):
                        pass

            def end(current: dict) -> tuple[list, dict]:
                # Clearing run_id fences a turn that did not stop in time: its later appends are dropped.
                return ([("session.state", {"state": "ended", "reason": "archived"})],
                        {"state": "ended", "reason": "archived", "pending_approvals": [], "run_id": None,
                         "run_input": None, "run_kind": None, "run_events_seen": 0})

            row = await self._append(session_id, [], fn=end)
            try:
                await self.runner.archive_session(await self._bare_request(row))
            except Exception as error:  # the session is archived either way; the sandbox sweep is the backstop
                log.warning("removing the sandbox resources of %s failed: %s", session_id, error)
            self._redactors.pop(session_id, None)
            return public(row)
        finally:
            self._archiving.discard(session_id)

    async def delete(self, session_id: str) -> None:
        """Remove the session for good: its sandbox resources, Agno's data of it, its events and the
        session itself. A session that is not ended is archived first, so its followers see it end.
        The session row goes last: if a step before it fails, the session stays (archived) and the
        delete can be tried again."""
        row = await self._row(session_id)
        if self._forking.get(session_id):  # an archived session's volumes are still being copied
            raise ApiError(409, "session_busy", "The session is being forked; try again in a moment")
        if row["state"] != "ended":
            await self.archive(session_id)
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            # A turn that did not stop in time could still write events or Agno data after the delete.
            raise ApiError(409, "session_busy", "The session's turn is still stopping; delete it again in a moment")
        row = await self._row(session_id)
        try:
            await self.runner.delete_session(await self._bare_request(row))
        except ApiError:
            raise
        except Exception as error:
            raise ApiError(500, "delete_failed",
                           f"The sandbox resources of the session could not be removed ({error}); "
                           "the session is archived, delete it again") from error
        if self.agno_db is not None:
            await db.off_loop(self.agno_db.delete_session, session_id)
        await db.off_loop(self.store.delete, session_id)
        for state in (self._requests, self._tasks, self._redactors, self._streams, self._translators, self._calls):
            state.pop(session_id, None)

    async def _bare_request(self, row: dict, run_id: str | None = None) -> TurnRequest:
        """A request with the session's agent and no secrets: enough to address its sandbox."""
        project = row["project"]
        _, definition = await db.off_loop(self.agents.resolve, project, row["agent"], row["agent_version"])
        environment = await db.off_loop(self.environments.get, project, row["environment"])
        return TurnRequest(session_id=row["id"], run_id=run_id or row["run_id"] or "none",
                           agent_id=component_id(project, row["agent"]), agent_version=row["agent_version"],
                           definition=definition, image=environment["image"], env={}, input="", metadata={},
                           project=project)

    async def clear_stale_run(self, session_id: str) -> list[str]:
        """Clear a stale in-flight run of a session that has no live turn: what the runner still
        holds after a failed turn (or from an older server), and the session's leftover sandbox
        containers. The workspace and Bob's conversation are kept. Returns the ids of the runs it
        cleared. A session with a live turn is left alone."""
        row = await self._row(session_id)
        if row["run_id"] is not None or session_id in self._requests or session_id in self._clearing:
            return []
        self._clearing.add(session_id)  # no turn starts while the runner is cleared
        try:
            request = await self._bare_request(row)
        except Exception as error:  # for example an archived agent: nothing can be cleared
            log.warning("clearing the stale runs of %s failed: %s", session_id, error)
            self._clearing.discard(session_id)
            return []
        try:
            return await self._clear_runs(request)
        finally:
            self._clearing.discard(session_id)

    async def _clear_runs(self, request: TurnRequest) -> list[str]:
        """`runner.clear` for a session whose runs are all stale; logs what it cleared."""
        try:
            cleared = await self.runner.clear(request)
        except Exception as error:
            log.warning("clearing the stale runs of %s failed: %s", request.session_id, error)
            return []
        if cleared:
            log.warning("cleared the stale run(s) %s of %s", ", ".join(cleared), request.session_id)
        return cleared

    async def get(self, project: str, session_id: str) -> dict[str, Any]:
        return public(await self._row(session_id, project))

    async def row(self, project: str, session_id: str) -> dict[str, Any]:
        """The stored session of the project (the API checks who may act on it)."""
        return await self._row(session_id, project)

    async def list(self, project: str, agent: str | None, state: str | None, limit: int,
                   member: str | None = None) -> list[dict[str, Any]]:
        if state is not None and state not in ("running", "idle", "ended"):
            raise ApiError(422, "invalid_request", "state must be running, idle or ended")
        rows = await db.off_loop(self.store.list, project, agent, state, max(1, min(limit, 500)), member)
        return [public(r) for r in rows]

    async def events(self, project: str, session_id: str, after: int, limit: int) -> dict[str, Any]:
        row = await self._row(session_id, project)
        events = await db.off_loop(self.store.events, session_id, max(after, 0), max(1, min(limit, 1000)))
        return {"events": events, "last_seq": row["last_seq"]}

    async def result(self, project: str, session_id: str, patch: bool) -> dict[str, Any]:
        row = await self._row(session_id, project)
        workspace = dict(row["workspace"] or {})
        if not patch:
            workspace.pop("patch", None)
            workspace.pop("patch_base64", None)
        return {"session": public(row), "answer": row["answer"], "usage": row["usage"] or {},
                "workspace": workspace,
                "pull_requests": await db.off_loop(self.store.pull_requests, session_id)}

    async def wait(self, project: str, session_id: str, timeout: float, allowed: Any) -> dict[str, Any]:
        """The session's outcome (docs/API.md section 3.4): at once when it is not running, else when
        it leaves `running` or `timeout` seconds pass (outcome None). `allowed()` says whether the
        caller's key still works; it is checked every WAIT_CHECK_SECONDS, as for the event stream."""
        queue = self.bus.subscribe(session_id)  # before the read, so no state change falls between
        try:
            row = await self._row(session_id, project)
            now = time.monotonic()
            deadline, check = now + timeout, now + WAIT_CHECK_SECONDS
            while row["state"] == "running" and time.monotonic() < deadline:
                # The deadlines are kept here: deltas can keep the queue busy for the whole wait.
                try:
                    item = await asyncio.wait_for(queue.get(), max(0.0, min(deadline, check) - time.monotonic()))
                    fresh = item.get("type") in ("session.state", "_resync")
                except asyncio.TimeoutError:
                    fresh = False
                now = time.monotonic()
                if now >= check:
                    if not await allowed():
                        raise ApiError(401, "unauthorized", "The key no longer works: it was revoked, "
                                                            "or its project was archived")
                    check = now + WAIT_CHECK_SECONDS
                    fresh = True  # the backstop read
                if fresh or now >= deadline:  # at the deadline: one last read, so the answer is current
                    row = await self._row(session_id, project)
        finally:
            self.bus.unsubscribe(session_id, queue)
        result = outcome(row)
        error = None
        if result == "failed":
            error = {"message": await db.off_loop(self.store.last_error, session_id) or "The turn failed"}
        return {"outcome": result, "error": error, "session": public(row)}

    async def follow(self, session_id: str, after: int) -> AsyncIterator[dict[str, Any]]:
        """Stored events after `after`, then live ones (with deltas) in the order they happened,
        until the session ends. Live items come from the bus; the database fills any gap."""
        queue = self.bus.subscribe(session_id)  # before the replay, so nothing falls between
        # Deltas are not stored. If Bob is writing a message right now, the text before this
        # moment is not in this stream: say so, so that a client can mark the message as partial.
        # Read in the same step as the subscription, so every later delta is in the queue.
        translator = self._translators.get(session_id)
        mid_message = bool(translator is not None and "".join(translator.buffer).strip())
        cursor = max(after, 0)
        try:
            row = await self._row(session_id)

            async def backlog(until: int | None) -> AsyncIterator[dict[str, Any]]:
                nonlocal cursor
                while until is None or cursor < until:
                    batch = await db.off_loop(self.store.events, session_id, cursor, 1000)
                    for event in batch:
                        if until is not None and event["seq"] > until:
                            return
                        cursor = event["seq"]
                        yield event
                    if len(batch) < 1000:
                        return

            async for event in backlog(row["last_seq"]):
                yield event
            if row["state"] == "ended" and cursor >= row["last_seq"]:
                return
            yield {"type": "stream.joined", "session_id": session_id, "created_at": db.iso(db.now()),
                   "data": {"mid_message": mid_message}}
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
                except asyncio.TimeoutError:
                    row = await self._row(session_id)
                    async for event in backlog(row["last_seq"]):
                        yield event
                    if row["state"] == "ended":
                        return
                    yield {"type": "_keepalive"}
                    continue
                if item.get("type") == "_resync":
                    async for event in backlog(None):
                        yield event
                    continue
                if "seq" not in item:
                    yield item  # a delta: not stored, in order with the stored events around it
                    continue
                if item["seq"] <= cursor:
                    continue
                if item["seq"] > cursor + 1:
                    async for event in backlog(item["seq"] - 1):
                        yield event
                cursor = item["seq"]
                yield item
                if item["type"] == "session.state" and item["data"].get("state") == "ended":
                    return
        finally:
            self.bus.unsubscribe(session_id, queue)

    # -- the background turn ------------------------------------------------

    async def _turn(self, request: TurnRequest, skip: int) -> None:
        session_id, run_id = request.session_id, request.run_id
        redact = self._redactors.get(session_id) or await self._redactor(await self._row(session_id))
        self._redactors[session_id] = redact
        request.redact = redact.text
        translator = Translator(redact=redact, run_id=run_id)
        self._translators[session_id] = translator
        self._streams[session_id] = StreamRedactor(redact)
        seen = 0
        final: Any = None
        failure: str | None = None
        started = time.monotonic()
        stream = None
        try:
            limit = (used_up(request.metadata["bobos"]["budget"])
                     if not request.input.startswith(PUSH) and "budget" in request.metadata.get("bobos", {}) else None)
            if limit is not None:
                # The session has used up a limit: no sandbox starts, and the turn ends at once.
                final = self._limit_output(request, limit)
            stream = self._stream(request) if limit is None else _nothing()
            async for item in stream:
                if is_run_output(item):
                    final = item
                    continue
                seen += 1
                outs = translator.feed(item)
                if getattr(item, "event", None) == "RunPaused":
                    raw = approval_from_paused(item, run_id)
                    if raw is not None:
                        self._calls.setdefault(session_id, {})[raw["id"]] = raw["tool_call_id"]
                if seen <= skip:
                    continue  # already logged before the restart
                await self._publish_turn_items(request, outs, item, seen)
        except asyncio.CancelledError:
            if self._closing:
                log.info("turn %s of %s detached for shutdown", run_id, session_id)
                raise
            failure = "The turn was stopped on the server"
            await self._end_run(request, stream)
        except RunCancelledException:
            final = {"status": "CANCELLED", "content": "Run cancelled"}
        except Exception as error:  # the turn failed outside the agent's own error handling
            log.exception("turn %s of %s failed", run_id, session_id)
            failure = f"{type(error).__name__}: {error}"
            await self._end_run(request, stream)
        try:
            await self._finish(request, translator, final, failure, time.monotonic() - started)
        finally:
            if self._tasks.get(session_id) is asyncio.current_task():
                self._tasks.pop(session_id, None)
                self._requests.pop(session_id, None)
                # The redactor holds every secret value in plain text: keep it only while a turn runs.
                self._redactors.pop(session_id, None)
                self._streams.pop(session_id, None)
                self._translators.pop(session_id, None)
                self._calls.pop(session_id, None)

    @staticmethod
    def _limit_output(request: TurnRequest, limit: str) -> RunOutput:
        text = (f"This session reached its limit ({limit}). Bob was not started. "
                "Start a new session to continue.")
        result = {"stop_reason": limit, "workspace": {},
                  "usage": {"cost": 0.0, "total_cost": 0.0, "num_turns": 0, "duration_ms": 0, "num_tool_calls": 0}}
        return RunOutput(run_id=request.run_id, session_id=request.session_id, agent_id=request.agent_id,
                         status=RunStatus.completed, content=text, metadata={"bobos": result})

    async def _end_run(self, request: TurnRequest, stream: Any) -> None:
        """End the run of a turn that failed on the server, before the session becomes idle, so
        that the runner does not keep it in flight. Cancel the run and read its stream to the end
        in this task: the runner then stores the run as cancelled, releases the session and removes
        the turn's container. After END_RUN_SECONDS the stream is closed. Then whatever the runner
        still holds is cleared."""
        try:
            await self.runner.cancel(request)
        except Exception as error:
            log.warning("cancelling the failed turn %s of %s failed: %s", request.run_id, request.session_id, error)
        if stream is not None:
            try:
                async with asyncio.timeout(END_RUN_SECONDS):
                    async for _ in stream:
                        pass
            except Exception as error:  # the time limit too
                log.warning("the failed turn %s of %s did not end cleanly: %r", request.run_id, request.session_id, error)
            finally:
                try:
                    await stream.aclose()
                except Exception as error:
                    log.warning("closing the failed turn %s of %s failed: %r", request.run_id, request.session_id, error)
        await self._clear_runs(request)

    async def _stream(self, request: TurnRequest) -> AsyncIterator[Any]:
        """The runner's stream; a reattach waits while another owner's lease is still alive.

        Each runner stream is closed when this one is, so that closing a turn's stream reaches the
        runner. A new turn of an idle session that meets a stale run in flight clears that run and
        starts again: the session row was idle, so no live turn of this server holds it."""
        if not request.reattach:
            produced = False
            try:
                async with aclosing(self.runner.stream(request)) as items:
                    async for item in items:
                        produced = True
                        yield item
                return
            except SessionBusyError as error:
                if produced:
                    raise
                log.warning("turn %s of %s met the stale run %s", request.run_id, request.session_id, error.run_id)
                await self._clear_runs(request)
            async with aclosing(self.runner.stream(request)) as items:
                async for item in items:
                    yield item
            return
        deadline = time.monotonic() + REATTACH_SECONDS
        while True:
            produced = False
            try:
                async with aclosing(self.runner.stream(request)) as items:
                    async for item in items:
                        produced = True
                        yield item
                return
            except Exception as error:
                busy = type(error).__name__ == "SandboxSessionBusy"
                if produced or not busy or time.monotonic() > deadline:
                    if busy:
                        try:
                            await self.runner.cancel(request)  # retire the orphaned turn's container
                        except Exception:
                            pass
                    raise
            await asyncio.sleep(5)

    async def _publish_turn_items(self, request: TurnRequest, outs: list[Out], item: Any, seen: int) -> None:
        session_id = request.session_id
        redact = self._redactors[session_id]
        for out in outs:
            if not out.stored and out.type == "agent.message_delta":
                self._delta(session_id, self._streams[session_id].feed(out.data.get("text", "")))
        stored = [o for o in outs if o.stored]
        if not stored:
            return
        # The message these deltas belong to is about to be stored: release the held-back tail first.
        self._flush_deltas(session_id)
        approval = (approval_from_paused(item, request.run_id)
                    if getattr(item, "event", None) == "RunPaused" else None)

        def keep_id(kind: str, data: dict) -> dict:
            # The approval id is the server's own (`apr_` + hex): redaction must not change it.
            if kind == "approval.requested" and "approval_id" in data:
                return {**redact(data), "approval_id": data["approval_id"]}
            return redact(data)

        def change(row: dict) -> tuple[list, dict]:
            items = [(o.type, keep_id(o.type, o.data)) for o in stored]
            updates: dict[str, Any] = {"run_events_seen": seen}
            if approval is not None:
                pending = [a for a in row["pending_approvals"] or [] if a["id"] != approval["id"]]
                pending.append({**redact(approval), "id": approval["id"]})
                updates["pending_approvals"] = pending
                if row["state"] == "running":
                    items.append(("session.state", {"state": "idle", "reason": "awaiting_approval"}))
                    updates.update(state="idle", reason="awaiting_approval")
            return items, updates

        try:
            await self._append(session_id, [], expect_run=request.run_id, fn=change)
        except Exception as error:
            if approval is not None:
                raise  # nobody can answer an approval request that is not stored: the turn fails
            # One event the database refuses must not end the turn: leave it out, say so at the end.
            log.exception("storing events of turn %s of %s failed", request.run_id, session_id)
            left = self._left_out.setdefault(request.run_id, [])
            if len(left) < MAX_LEFT_OUT:
                kinds = ", ".join(dict.fromkeys(o.type for o in stored))
                left.append(f"Bob OS could not store an event of this turn and left it out ({kinds}: "
                            f"{type(error).__name__})")

    def _delta(self, session_id: str, text: str) -> None:
        if text:
            # Not stored, but the same text as the stored message it belongs to.
            self.bus.publish(session_id, {"type": "agent.message_delta", "session_id": session_id,
                                          "created_at": db.iso(db.now()), "data": {"text": storable(text)}})

    def _flush_deltas(self, session_id: str) -> None:
        stream = self._streams.get(session_id)
        if stream is not None:
            self._delta(session_id, stream.flush())

    async def _finish(self, request: TurnRequest, translator: Translator, final: Any,
                      failure: str | None, seconds: float) -> None:
        session_id = request.session_id
        redact = self._redactors.get(session_id) or Redactor({})
        self._flush_deltas(session_id)
        if final is not None and failure is None:
            outs, outcome = translator.finish(final)
        else:
            outs, _ = translator.finish({"status": "ERROR", "content": None})
            outcome = Outcome("error", None, "", error=failure or "The turn ended without a result")
        result = redact(outcome.result or {})
        workspace = result.get("workspace") if isinstance(result.get("workspace"), dict) else None
        if workspace and isinstance(workspace.get("patch_base64"), str):
            # The exact bytes of a patch that is not UTF-8: redact them as bytes.
            raw = base64.b64decode(workspace["patch_base64"])
            workspace["patch_base64"] = base64.b64encode(redact.bytes(raw)).decode()
        turn_usage = result.get("usage") if isinstance(result.get("usage"), dict) else None
        stop = outcome.stop_reason
        error = outcome.error
        if outcome.status == "cancelled" or (outcome.status == "completed" and stop == "cancelled"):
            # A person's interrupt; else the sandbox stopped the turn (its watchdog, a lost host).
            if request.run_id in self._interrupted:
                reason = "interrupted"
            else:
                reason = "error"
                warnings = [w for w in result.get("warnings") or [] if isinstance(w, str)]
                error = "The turn was stopped before it finished" + (f": {warnings[-1]}" if warnings else "")
        elif outcome.status == "completed":
            reason = "limit" if stop in LIMIT_REASONS else "end_turn"
        else:
            reason = "error"
        self._interrupted.discard(request.run_id)
        # Memory is saved before the final append, which ends the turn; a failure here loses only
        # the memory changes, never the turn's other results.
        memory_items: list[tuple[str, dict]] = []
        memory_warnings: list[str] = []
        if request.memory and result.get("memory") is not None:
            try:
                memory_items = await db.off_loop(self.memory.apply_turn, session_id, request.memory,
                                                 request.memory_given, result["memory"], redact.text)
            except Exception as failure:
                log.exception("saving the memory changes of turn %s of %s failed", request.run_id, session_id)
                memory_warnings.append(f"The memory changes of this turn were not saved: {type(failure).__name__}")
        left_out = self._left_out.pop(request.run_id, [])
        warnings = result.get("warnings")
        if memory_warnings or left_out:
            warnings = (warnings if isinstance(warnings, list) else []) + memory_warnings + left_out

        def change(row: dict) -> tuple[list, dict]:
            is_push = row["run_kind"] == "push"
            items = [(o.type, redact(o.data)) for o in outs] + memory_items
            if reason == "error":
                items += [("session.error", {"message": w}) for w in memory_warnings + left_out]
                items.append(("session.error", {"message": redact(error or "The turn failed")}))
            else:
                items.append(("turn.completed", {
                    "stop_reason": stop or ("cancelled" if reason == "interrupted" else "end_turn"),
                    "usage": turn_usage or {"duration_ms": int(seconds * 1000)},
                    "workspace": {"branch": (workspace or {}).get("branch"),
                                  "changed_files": (workspace or {}).get("changed_files") or []},
                    # Why the sandbox stopped the turn, or what it did to resume Bob's conversation.
                    **({"warnings": warnings} if warnings else {}),
                }))
            updates: dict[str, Any] = {
                "run_id": None, "run_input": None, "run_kind": None, "run_events_seen": 0,
                "pending_approvals": [],
                # A push turn runs no Bob and does not change the usage.
                "usage": row["usage"] if is_push else _usage(row["usage"], turn_usage),
            }
            if not is_push:
                updates["turns"] = row["turns"] + 1
                if outcome.status == "completed" and outcome.content:
                    updates["answer"] = redact(outcome.content)
            if workspace:
                if is_push and row["workspace"]:
                    updates["workspace"] = {**row["workspace"], **{k: v for k, v in workspace.items() if v}}
                else:
                    updates["workspace"] = workspace
            if row["state"] != "ended":
                items.append(("session.state", {"state": "idle", "reason": reason}))
                updates.update(state="idle", reason=reason)
            return items, updates

        try:
            await self._append(session_id, [], expect_run=request.run_id, fn=change)
        except Exception as refused:
            # The turn's results cannot be stored: still end the turn, with its usage.
            log.exception("storing the end of turn %s of %s failed", request.run_id, session_id)
            message = f"Bob OS could not store the end of this turn ({type(refused).__name__}); its results are lost"

            def bare(row: dict) -> tuple[list, dict]:
                is_push = row["run_kind"] == "push"
                items = [("session.error", {"message": message})]
                updates: dict[str, Any] = {
                    "run_id": None, "run_input": None, "run_kind": None, "run_events_seen": 0,
                    "pending_approvals": [],
                    "usage": row["usage"] if is_push else _usage(row["usage"], turn_usage),
                }
                if not is_push:
                    updates["turns"] = row["turns"] + 1
                if row["state"] != "ended":
                    items.append(("session.state", {"state": "idle", "reason": "error"}))
                    updates.update(state="idle", reason="error")
                return items, updates

            await self._append(session_id, [], expect_run=request.run_id, fn=bare)

    # -- lifecycle ----------------------------------------------------------

    async def recover(self) -> None:
        """After a restart: reattach to each turn that was live, or end it as an error."""
        for row in await db.off_loop(self.store.with_live_turn):
            session_id, run_id = row["id"], row["run_id"]
            if self.runner.can_reattach():
                try:
                    request = await self._request(row, row["run_input"] or "", run_id, reattach=True)
                except ApiError as error:
                    await self._fail_live(row, f"The turn could not be continued after a restart: {error.message}")
                    continue
                log.info("reattaching to turn %s of session %s", run_id, session_id)
                self._redactors[session_id] = await self._redactor(row)
                self._launch(request, skip=row["run_events_seen"] or 0)
            else:
                try:
                    await self.runner.abandon(await self._bare_request(row))
                except Exception as error:
                    log.warning("could not settle the old run %s of %s: %s", run_id, session_id, error)
                await self._fail_live(row, "The server restarted during the turn; send a message to continue")

    async def _fail_live(self, row: dict, message: str) -> None:
        def change(current: dict) -> tuple[list, dict]:
            items = [("session.error", {"message": message})]
            updates: dict[str, Any] = {"run_id": None, "run_input": None, "run_kind": None,
                                       "run_events_seen": 0, "pending_approvals": []}
            if current["state"] != "ended":
                items.append(("session.state", {"state": "idle", "reason": "error"}))
                updates.update(state="idle", reason="error")
            return items, updates

        await self._append(row["id"], [], expect_run=row["run_id"], fn=change)

    async def close(self) -> None:
        """Shutdown: detach from live turns (the sandbox keeps working; the next start reattaches)."""
        self._closing = True
        tasks = [t for t in self._tasks.values() if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=20)

    def live_turns(self, project: str) -> int:
        return sum(1 for sid, t in self._tasks.items()
                   if not t.done() and getattr(self._requests.get(sid), "project", None) == project)


async def _nothing() -> AsyncIterator[Any]:
    return
    yield


def dumps(event: dict[str, Any]) -> str:
    return json.dumps(event, separators=(",", ":"))
