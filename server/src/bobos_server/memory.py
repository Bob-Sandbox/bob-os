"""Memory stores (CONTRACTS section 6, SPEC.md "Memory").

A store is a collection of text files (memories) in a project. Every change to a memory writes a
version that names the session or the member that made it. Sessions attach stores; at turn start
the server hands each attached store's files to the sandbox and records what it gave (`given`,
path to sha256); at turn end it saves the changes that the sandbox reports. The server decides
what a store keeps: it checks the path, the size and the access again, removes secret values,
and lets the store win when a memory changed after the session got its copy.

Every write locks the store row, so the limits, a precondition and the write itself are one step.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets as pysecrets
from datetime import timedelta
from typing import Any, Callable

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from bobos_server import db
from bobos_server.errors import ApiError
from bobos_server.projects import Identity

log = logging.getLogger("bobos.memory")

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\Z")
SEGMENT = re.compile(r"[A-Za-z0-9._-]+\Z")
KEYS = ("name", "description")
ATTACH_KEYS = ("store", "access", "instructions")
ACCESS = ("read_write", "read_only")
MAX_MEMORY_BYTES = 102_400
MAX_MEMORIES = 2_000
MAX_STORE_BYTES = 20_971_520
MAX_STORES = 8
MAX_INSTRUCTIONS = 4_096
MAX_DESCRIPTION = 2_000
MAX_PATH = 512
MAX_SEGMENTS = 16
# Versions are kept this long; the last KEEP_LAST of each memory are always kept.
KEEP_FOR = timedelta(days=30)
KEEP_LAST = 10

# The reasons of memory.refused (the runtime uses the same words).
NOT_TEXT = "not UTF-8 text"
TOO_LARGE = "larger than 100 KB"
INVALID_PATH = "invalid path"
READ_ONLY = "read_only"
STORE_FULL = "store_full"


def valid_path(path: Any) -> bool:
    """A memory path: `/` then 1 to 16 segments of [A-Za-z0-9._-], none `.` or `..` or `.bobos*`,
    at most 512 characters."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > MAX_PATH:
        return False
    parts = path[1:].split("/")
    return len(parts) <= MAX_SEGMENTS and all(
        SEGMENT.match(p) and p not in (".", "..") and not p.startswith(".bobos") for p in parts)


def check_path(path: Any) -> str:
    if not valid_path(path):
        raise ApiError(422, "invalid_path",
                       "A memory path starts with / and has at most 16 segments of letters, digits, '.', '_' and "
                       "'-' (no segment '.', '..' or starting with '.bobos'), at most 512 characters")
    return path


def check_prefix(prefix: Any) -> str:
    """A `path_prefix`: `/`, or a valid path that ends with `/`."""
    if prefix == "/" or (isinstance(prefix, str) and prefix.endswith("/") and valid_path(prefix[:-1])):
        return prefix
    raise ApiError(422, "invalid_path", "path_prefix must start and end with / (for example /lessons/)")


def encode(content: Any) -> bytes | str:
    """The UTF-8 bytes of a memory, or the reason it is refused (NOT_TEXT or TOO_LARGE)."""
    if not isinstance(content, str) or "\x00" in content:
        return NOT_TEXT
    try:
        raw = content.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate from JSON
        return NOT_TEXT
    return TOO_LARGE if len(raw) > MAX_MEMORY_BYTES else raw


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def check_attachments(value: Any) -> list[dict[str, Any]]:
    """The `memory_stores` of a session or deployment, checked for shape: [{"store", "access",
    "instructions"}] (access read_write by default, instructions None when not given)."""
    if value is None:
        return []

    def bad(message: str) -> ApiError:
        return ApiError(422, "invalid_memory_stores", message)

    if not isinstance(value, list):
        raise bad("memory_stores must be a list of {\"store\", \"access\"?, \"instructions\"?}")
    if len(value) > MAX_STORES:
        raise bad(f"A session has at most {MAX_STORES} memory stores")
    items, seen = [], set()
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("store"), str):
            raise bad("Each memory store is {\"store\", \"access\"?, \"instructions\"?}")
        unknown = [k for k in item if k not in ATTACH_KEYS]
        if unknown:
            raise bad(f"unknown memory store key: {unknown[0]!r}")
        access = item.get("access") or "read_write"
        if access not in ACCESS:
            raise bad("access must be read_write or read_only")
        instructions = item.get("instructions")
        if instructions is not None and (not isinstance(instructions, str) or len(instructions) > MAX_INSTRUCTIONS):
            raise bad(f"instructions must be text of at most {MAX_INSTRUCTIONS} characters")
        if item["store"] in seen:
            raise bad(f"memory store {item['store']!r} is named twice")
        seen.add(item["store"])
        items.append({"store": item["store"], "access": access, "instructions": instructions or None})
    return items


def store_not_found(name: str) -> ApiError:
    return ApiError(404, "store_not_found", f"Memory store {name!r} not found")


def store_archived(name: str) -> ApiError:
    return ApiError(409, "store_archived", f"Memory store {name!r} is archived: it is read only")


def _memory(row: Any, content: bool = False) -> dict[str, Any]:
    out = {"path": row["path"], "size": row["size"], "sha256": row["sha256"], "version": row["head_version"],
           "updated_at": db.iso(row["updated_at"])}
    if content:
        out = {"path": row["path"], "content": row["content"], **{k: v for k, v in out.items() if k != "path"}}
    return out


def _version(row: Any, content: bool = False) -> dict[str, Any]:
    out = {"id": row["id"], "memory_id": row["memory_id"], "path": row["path"], "operation": row["operation"],
           "sha256": row["sha256"], "size": row["size"], "session_id": row["session_id"], "member": row["member"],
           "created_at": db.iso(row["created_at"]), "redacted_at": db.iso(row["redacted_at"])}
    if content:
        out["content"] = row["content"]
    return out


class MemoryStores:
    """Synchronous database access; the API and the session manager call it off the event loop."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # -- stores -------------------------------------------------------------------

    def _store(self, conn: Connection, project: str, name: str, lock: str | None = None) -> dict[str, Any]:
        """The store `name` of `project`; a store of another project is not found. `lock`: update or share."""
        if not isinstance(name, str) or not NAME.match(name):
            raise store_not_found(str(name))
        s = db.memory_stores
        query = select(s).where(s.c.project == project, s.c.name == name)
        if lock:
            query = query.with_for_update(read=lock == "share")
        row = conn.execute(query).mappings().first()
        if row is None:
            raise store_not_found(name)
        return dict(row)

    def _totals(self, conn: Connection, store_id: str) -> tuple[int, int]:
        m = db.memories
        count, size = conn.execute(select(func.count(), func.coalesce(func.sum(m.c.size), 0)).where(
            m.c.store_id == store_id, m.c.deleted_at.is_(None))).one()
        return int(count), int(size)

    def _public(self, conn: Connection, row: dict[str, Any]) -> dict[str, Any]:
        count, size = self._totals(conn, row["id"]) if row.get("id") else (0, 0)
        return {"id": row.get("id"), "name": row["name"], "description": row["description"], "memories": count,
                "bytes": size, "created_by": row["created_by_name"], "created_at": db.iso(row.get("created_at")),
                "updated_at": db.iso(row.get("updated_at")), "archived_at": db.iso(row.get("archived_at"))}

    def apply(self, who: Identity, body: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
        unknown = [k for k in body if k not in KEYS]
        if unknown:
            raise ApiError(422, "unknown_key", f"unknown memory store key: {unknown[0]!r} (allowed: name, description)")
        name = body.get("name")
        if not isinstance(name, str) or not NAME.match(name):
            raise ApiError(422, "invalid_name", "A memory store name has 1 to 63 lowercase letters, digits and "
                                                "dashes, and starts with a letter or a digit")
        description = body.get("description") or ""
        if not isinstance(description, str) or len(description) > MAX_DESCRIPTION:
            raise ApiError(422, "invalid_request", f"description must be text of at most {MAX_DESCRIPTION} characters")
        s = db.memory_stores
        with self.engine.begin() as conn:
            try:
                row = self._store(conn, who.project, name, lock="update")
            except ApiError:
                row = None
            if row is not None and row["archived_at"] is not None:
                raise store_archived(name)
            if row is not None and row["description"] == description:
                return {"store": self._public(conn, row), "action": "unchanged", **({"dry_run": True} if dry_run else {})}
            stamp = db.now()
            if row is None:
                row = {"id": "memstore_" + pysecrets.token_hex(12), "project": who.project, "name": name,
                       "description": description, "created_by": who.member_id, "created_by_name": who.member_name,
                       "created_at": stamp, "updated_at": stamp, "archived_at": None}
                action = "create"
                if dry_run:
                    return {"store": self._public(conn, {**row, "id": None, "created_at": None, "updated_at": None}),
                            "action": action, "dry_run": True}
                # Two applies of a new name at once: the unique (project, name) lets one in.
                conn.execute(insert(s).values(**row))
            else:
                action = "update"
                row = {**row, "description": description, "updated_at": stamp}
                if dry_run:
                    return {"store": self._public(conn, row), "action": action, "dry_run": True}
                conn.execute(update(s).where(s.c.id == row["id"]).values(description=description, updated_at=stamp))
            return {"store": self._public(conn, row), "action": action}

    def list(self, project: str, include_archived: bool = False) -> list[dict[str, Any]]:
        s = db.memory_stores
        query = select(s).where(s.c.project == project).order_by(s.c.name)
        if not include_archived:
            query = query.where(s.c.archived_at.is_(None))
        with self.engine.connect() as conn:
            return [self._public(conn, dict(r)) for r in conn.execute(query).mappings().all()]

    def get(self, project: str, name: str) -> dict[str, Any]:
        with self.engine.connect() as conn:
            return self._public(conn, self._store(conn, project, name))

    def archive(self, who: Identity, name: str) -> dict[str, Any]:
        s = db.memory_stores
        with self.engine.begin() as conn:
            row = self._store(conn, who.project, name, lock="update")
            if who.role != "admin" and who.member_id != row["created_by"]:
                raise ApiError(403, "forbidden", f"Only {row['created_by_name']}, who created memory store "
                                                 f"{name!r}, or an admin can archive it")
            if row["archived_at"] is None:
                stamp = db.now()
                conn.execute(update(s).where(s.c.id == row["id"]).values(archived_at=stamp, updated_at=stamp))
                row.update(archived_at=stamp, updated_at=stamp)
            return self._public(conn, row)

    def delete(self, project: str, name: str) -> None:
        """Remove the store, its memories and versions. Refused while a session that is not ended has it."""
        s, sm = db.memory_stores, db.session_memory
        with self.engine.begin() as conn:
            row = self._store(conn, project, name, lock="update")
            busy = conn.execute(select(func.count()).select_from(sm.join(db.sessions, db.sessions.c.id == sm.c.session_id))
                                .where(sm.c.store_id == row["id"], db.sessions.c.state != "ended")).scalar_one()
            if busy:
                raise ApiError(409, "store_in_use", f"Memory store {name!r} is attached to {busy} session(s) that "
                                                    "are not ended; archive them first")
            conn.execute(delete(sm).where(sm.c.store_id == row["id"]))
            conn.execute(delete(db.memory_versions).where(db.memory_versions.c.store_id == row["id"]))
            conn.execute(delete(db.memories).where(db.memories.c.store_id == row["id"]))
            conn.execute(delete(s).where(s.c.id == row["id"]))

    # -- memories -----------------------------------------------------------------

    def _live(self, conn: Connection, store_id: str, path: str) -> dict[str, Any] | None:
        m = db.memories
        row = conn.execute(select(m).where(m.c.store_id == store_id, m.c.path == path)).mappings().first()
        return dict(row) if row else None

    def memories(self, project: str, name: str, prefix: str = "/", depth: int = 0) -> list[dict[str, Any]]:
        prefix = check_prefix(prefix)
        if depth not in (0, 1):
            raise ApiError(422, "invalid_request", "depth must be 0 (all) or 1 (children)")
        m = db.memories
        with self.engine.connect() as conn:
            store = self._store(conn, project, name)
            rows = conn.execute(select(m).where(m.c.store_id == store["id"], m.c.deleted_at.is_(None),
                                                m.c.path.startswith(prefix, autoescape=True))
                                .order_by(m.c.path)).mappings().all()
        if depth == 0:
            return [_memory(r) for r in rows]
        items: dict[str, dict[str, Any]] = {}
        for r in rows:
            head, sep, _ = r["path"][len(prefix):].partition("/")
            if sep:
                items.setdefault(prefix + head + "/", {"path": prefix + head + "/", "type": "prefix"})
            else:
                items[r["path"]] = _memory(r)
        return [items[k] for k in sorted(items)]

    def memory(self, project: str, name: str, path: str) -> dict[str, Any]:
        check_path(path)
        with self.engine.connect() as conn:
            store = self._store(conn, project, name)
            row = self._live(conn, store["id"], path)
        if row is None or row["deleted_at"] is not None:
            raise ApiError(404, "not_found", f"Memory {path!r} not found in store {name!r}")
        return _memory(row, content=True)

    def _write(self, conn: Connection, store: dict[str, Any], path: str, content: str | None, *,
               session_id: str | None = None, member: str | None = None,
               current: dict[str, Any] | None | bool = False) -> tuple[str | None, dict[str, Any] | None]:
        """Write one change into a store whose row this transaction holds locked. `content` None
        deletes. Returns (operation, memory row); operation None when nothing changed. Raises
        ApiError store_full when the change breaks a store limit."""
        if current is False:
            current = self._live(conn, store["id"], path)
        live = current is not None and current["deleted_at"] is None
        stamp = db.now()
        version = "memver_" + pysecrets.token_hex(12)
        m, v = db.memories, db.memory_versions
        if content is None:
            if not live:
                return None, current
            values = {"content": None, "sha256": None, "size": 0, "head_version": version, "updated_at": stamp,
                      "deleted_at": stamp}
            operation, digest, size = "delete", None, 0
        else:
            raw = content.encode("utf-8")
            digest, size = sha256(raw), len(raw)
            if live and current["sha256"] == digest:
                return None, current
            count, total = self._totals(conn, store["id"])
            count += 0 if live else 1
            total += size - (current["size"] if live else 0)
            if count > MAX_MEMORIES or total > MAX_STORE_BYTES:
                raise ApiError(409, "store_full", f"Memory store {store['name']!r} would hold {count} memories and "
                                                  f"{total} bytes; the limits are {MAX_MEMORIES} memories and "
                                                  f"{MAX_STORE_BYTES} bytes")
            operation = "update" if live else "create"
            values = {"content": content, "sha256": digest, "size": size, "head_version": version,
                      "updated_at": stamp, "deleted_at": None}
        if current is None:
            current = {"id": "mem_" + pysecrets.token_hex(12), "store_id": store["id"], "path": path,
                       "created_at": stamp, **values}
            conn.execute(insert(m).values(**current))
        else:
            conn.execute(update(m).where(m.c.id == current["id"]).values(**values))
            current = {**current, **values}
        conn.execute(insert(v).values(id=version, store_id=store["id"], memory_id=current["id"], path=path,
                                      operation=operation, content=content, sha256=digest, size=size,
                                      session_id=session_id, member=member, created_at=stamp, redacted_at=None))
        conn.execute(update(db.memory_stores).where(db.memory_stores.c.id == store["id"]).values(updated_at=stamp))
        self._prune(conn, current["id"], stamp)
        return operation, current

    def _prune(self, conn: Connection, memory_id: str, stamp: Any) -> None:
        """Drop versions older than KEEP_FOR, except the last KEEP_LAST of the memory."""
        v = db.memory_versions
        last = (select(v.c.id).where(v.c.memory_id == memory_id)
                .order_by(v.c.created_at.desc(), v.c.id.desc()).limit(KEEP_LAST))
        conn.execute(delete(v).where(v.c.memory_id == memory_id, v.c.created_at < stamp - KEEP_FOR,
                                     v.c.id.notin_(last.scalar_subquery())))

    def put(self, who: Identity, name: str, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Create or replace a memory as the member (stored as given, not redacted). (memory, created)."""
        check_path(path)
        raw = encode(body.get("content"))
        if raw == TOO_LARGE:
            raise ApiError(413, "memory_too_large", f"A memory is at most {MAX_MEMORY_BYTES} bytes of UTF-8 text")
        if raw == NOT_TEXT:
            raise ApiError(422, "invalid_content", "content must be UTF-8 text without NUL characters")
        precondition = body.get("precondition_sha256")
        if precondition is not None and not isinstance(precondition, str):
            raise ApiError(422, "invalid_request", "precondition_sha256 must be a sha256 hex string")
        with self.engine.begin() as conn:
            store = self._store(conn, who.project, name, lock="update")
            if store["archived_at"] is not None:
                raise store_archived(name)
            current = self._live(conn, store["id"], path)
            live = current is not None and current["deleted_at"] is None
            if precondition is not None and (not live or current["sha256"] != precondition):
                raise ApiError(409, "precondition_failed",
                               f"Memory {path!r} changed: its sha256 is not {precondition}")
            operation, row = self._write(conn, store, path, body["content"], member=who.member_name, current=current)
        return _memory(row, content=True), operation == "create"

    def remove(self, who: Identity, name: str, path: str) -> None:
        check_path(path)
        with self.engine.begin() as conn:
            store = self._store(conn, who.project, name, lock="update")
            if store["archived_at"] is not None:
                raise store_archived(name)
            operation, _ = self._write(conn, store, path, None, member=who.member_name)
        if operation is None:
            raise ApiError(404, "not_found", f"Memory {path!r} not found in store {name!r}")

    # -- versions -----------------------------------------------------------------

    def versions(self, project: str, name: str, path: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        v = db.memory_versions
        with self.engine.connect() as conn:
            store = self._store(conn, project, name)
            query = (select(v).where(v.c.store_id == store["id"])
                     .order_by(v.c.created_at.desc(), v.c.id.desc()).limit(limit))
            if path:
                query = query.where(v.c.path == check_path(path if path.startswith("/") else "/" + path))
            return [_version(r) for r in conn.execute(query).mappings().all()]

    def _find_version(self, conn: Connection, store: dict[str, Any], version_id: str) -> dict[str, Any]:
        v = db.memory_versions
        row = conn.execute(select(v).where(v.c.store_id == store["id"], v.c.id == version_id)).mappings().first()
        if row is None:
            raise ApiError(404, "not_found", f"Version {version_id!r} not found in store {store['name']!r}")
        return dict(row)

    def version(self, project: str, name: str, version_id: str) -> dict[str, Any]:
        with self.engine.connect() as conn:
            return _version(self._find_version(conn, self._store(conn, project, name), version_id), content=True)

    def restore(self, who: Identity, name: str, version_id: str) -> dict[str, Any]:
        """Write the content of an old version as a new version (by the member)."""
        with self.engine.begin() as conn:
            store = self._store(conn, who.project, name, lock="update")
            found = self._find_version(conn, store, version_id)
            if found["redacted_at"] is not None:
                raise ApiError(409, "version_redacted", f"Version {version_id} is redacted: it has no content")
            if store["archived_at"] is not None:
                raise store_archived(name)
            if found["content"] is None:
                raise ApiError(409, "version_deleted", f"Version {version_id} is a delete: it has no content")
            _, row = self._write(conn, store, found["path"], found["content"], member=who.member_name)
        return _memory(row, content=True)

    def redact(self, project: str, name: str, version_id: str) -> dict[str, Any]:
        """Remove the content of a version for good (admin). Not the current version of a live memory."""
        v, m = db.memory_versions, db.memories
        with self.engine.begin() as conn:
            store = self._store(conn, project, name, lock="update")
            found = self._find_version(conn, store, version_id)
            memory = conn.execute(select(m).where(m.c.id == found["memory_id"])).mappings().first()
            if memory is not None and memory["deleted_at"] is None and memory["head_version"] == version_id:
                raise ApiError(409, "version_is_head", f"Version {version_id} is the current content of "
                                                       f"{found['path']}; change or delete the memory first")
            if found["redacted_at"] is None:
                stamp = db.now()
                conn.execute(update(v).where(v.c.id == version_id).values(content=None, redacted_at=stamp))
                found.update(content=None, redacted_at=stamp)
        return _version(found, content=True)

    # -- sessions -----------------------------------------------------------------

    def resolve(self, project: str, items: list[dict[str, Any]], conn: Connection | None = None) -> list[dict[str, Any]]:
        """Checked attachments (check_attachments) with their store ids: [{"store_id", "store", "access",
        "instructions"}]. 404 store_not_found, 409 store_archived. With `conn`, each store row stays
        share-locked until that transaction ends, so a delete or archive cannot come between."""
        if not items:
            return []
        if conn is None:
            with self.engine.connect() as own:
                return self.resolve(project, items, own)
        out = []
        for item in items:
            store = self._store(conn, project, item["store"], lock="share")
            if store["archived_at"] is not None:
                raise ApiError(409, "store_archived", f"Memory store {item['store']!r} is archived; it cannot be attached")
            out.append({"store_id": store["id"], **item})
        return out

    def attach(self, conn: Connection, project: str, session_id: str, attachments: list[dict[str, Any]]) -> None:
        """In the transaction that inserts the session: check the stores again and record them."""
        resolved = self.resolve(project, [{k: a[k] for k in ATTACH_KEYS} for a in attachments], conn)
        if [a["store_id"] for a in resolved] != [a["store_id"] for a in attachments]:
            raise ApiError(409, "store_not_found", "A memory store was replaced while the session started")
        if attachments:
            conn.execute(insert(db.session_memory), [
                {"session_id": session_id, "store_id": a["store_id"], "given": {}} for a in attachments])

    def snapshot(self, attachments: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
        """What a turn gets: (TurnRequest.memory, given by store id). An archived store goes read only;
        a store that no longer exists is left out."""
        memory, given = [], {}
        s, m = db.memory_stores, db.memories
        with self.engine.connect() as conn:
            for a in attachments:
                store = conn.execute(select(s).where(s.c.id == a["store_id"])).mappings().first()
                if store is None:
                    continue
                rows = conn.execute(select(m.c.path, m.c.content, m.c.sha256).where(
                    m.c.store_id == store["id"], m.c.deleted_at.is_(None)).order_by(m.c.path)).all()
                memory.append({"store_id": store["id"], "name": store["name"],
                               "access": "read_only" if store["archived_at"] is not None else a["access"],
                               "description": store["description"], "instructions": a.get("instructions") or "",
                               "files": {r.path: r.content for r in rows}})
                given[store["id"]] = {r.path: r.sha256 for r in rows}
        return memory, given

    def record_given(self, session_id: str, given: dict[str, dict[str, str]]) -> None:
        sm = db.session_memory
        with self.engine.begin() as conn:
            for store_id, paths in given.items():
                conn.execute(update(sm).where(sm.c.session_id == session_id, sm.c.store_id == store_id)
                             .values(given=paths))

    def forget_session(self, conn: Connection, session_id: str) -> None:
        conn.execute(delete(db.session_memory).where(db.session_memory.c.session_id == session_id))

    def apply_turn(self, session_id: str, memory: list[dict[str, Any]], given: dict[str, dict[str, str]],
                   report: Any, redact: Callable[[str], str]) -> list[tuple[str, dict[str, Any]]]:
        """Save a turn's memory changes (CONTRACTS section 6, "What the server does with a turn's
        memory"). `memory` is what the turn got (TurnRequest.memory), `given` what it was given
        (updated in place), `report` the runtime's `memory` result. Returns the events."""
        if not isinstance(report, dict):
            return []
        names = {m["store_id"]: m["name"] for m in memory}
        events: list[tuple[str, dict[str, Any]]] = []

        def entries(key: str) -> list[dict[str, Any]]:
            items = report.get(key)
            if not isinstance(items, list):
                return []
            return [i for i in items if isinstance(i, dict) and isinstance(i.get("store_id"), str)
                    and i["store_id"] in names]

        for item in entries("conflicts"):
            if isinstance(item.get("path"), str):
                events.append(("memory.conflict", {"store": names[item["store_id"]], "path": item["path"]}))
        for item in entries("refused"):
            data = {"store": names[item["store_id"]], "reason": str(item.get("reason") or "refused")}
            if isinstance(item.get("path"), str):
                data["path"] = item["path"]
            events.append(("memory.refused", data))
        for item in entries("skipped"):
            events.append(("memory.refused", {"store": names[item["store_id"]],
                                              "reason": str(item.get("reason") or "skipped")}))
        by_store: dict[str, list[dict[str, Any]]] = {}
        for change in entries("changes"):
            by_store.setdefault(change["store_id"], []).append(change)
        for attached in memory:
            changes = by_store.get(attached["store_id"])
            if not changes:
                continue
            try:  # one store's failure does not lose what the others saved
                events += self._apply_store(session_id, attached, given.setdefault(attached["store_id"], {}),
                                            changes, redact)
            except Exception:
                log.exception("saving the memory changes of %s to store %s failed", session_id, attached["name"])
                events.append(("memory.refused", {"store": attached["name"],
                                                  "reason": "the server could not save the changes"}))
        return events

    def _apply_store(self, session_id: str, attached: dict[str, Any], given: dict[str, str],
                     changes: list[dict[str, Any]], redact: Callable[[str], str]) -> list[tuple[str, dict[str, Any]]]:
        name = attached["name"]
        events: list[tuple[str, dict[str, Any]]] = []
        done: dict[str, list[str]] = {"created": [], "updated": [], "deleted": []}
        s, m = db.memory_stores, db.memories

        def refuse(path: Any, reason: str) -> None:
            events.append(("memory.refused", {"store": name, **({"path": path} if isinstance(path, str) else {}),
                                              "reason": reason}))

        with self.engine.begin() as conn:
            store = conn.execute(select(s).where(s.c.id == attached["store_id"]).with_for_update()).mappings().first()
            for change in changes:
                path, content = change.get("path"), change.get("content")
                if store is None or store["archived_at"] is not None or attached["access"] != "read_write":
                    refuse(path, READ_ONLY)
                    continue
                if not valid_path(path):
                    refuse(path, INVALID_PATH)
                    continue
                if content is not None:
                    content = redact(content) if isinstance(content, str) else content
                    raw = encode(content)
                    if isinstance(raw, str):
                        refuse(path, raw)
                        continue
                current = conn.execute(select(m).where(m.c.store_id == store["id"], m.c.path == path)).mappings().first()
                current = dict(current) if current else None
                now_sha = current["sha256"] if current is not None and current["deleted_at"] is None else None
                if now_sha != given.get(path):
                    events.append(("memory.conflict", {"store": name, "path": path}))
                    continue
                try:
                    operation, row = self._write(conn, dict(store), path, content, session_id=session_id,
                                                 current=current)
                except ApiError as error:
                    if error.code != "store_full":
                        raise
                    refuse(path, STORE_FULL)
                    continue
                if operation is None:
                    continue
                done[{"create": "created", "update": "updated", "delete": "deleted"}[operation]].append(path)
                if content is None:
                    given.pop(path, None)
                else:
                    given[path] = row["sha256"]
            conn.execute(update(db.session_memory).where(db.session_memory.c.session_id == session_id,
                                                         db.session_memory.c.store_id == attached["store_id"])
                         .values(given=dict(given)))
        if any(done.values()):
            events.append(("memory.updated", {"store": name, **done}))
        return events
