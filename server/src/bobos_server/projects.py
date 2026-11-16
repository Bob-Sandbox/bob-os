"""Projects, their members (API keys), and who a call is from (docs/PROJECTS.md sections 1 to 5).

A project key is stored only as the SHA-256 hash of its token, and found by that hash. The
token is returned once, when the key is made.
"""

from __future__ import annotations

import hashlib
import re
import secrets as pysecrets
import time
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from bobos_server import db
from bobos_server.errors import ApiError

DEFAULT = "default"
INSTALLATION = "installation"
ROLES = ("admin", "member")
# Lowercase letters, digits and single dashes, 1 to 40 characters, a letter or digit at each end.
PROJECT_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*\Z")
KEY_NAME = re.compile(r"[A-Za-z0-9._-]{1,40}\Z")
RESERVED_KEY_NAMES = ("installation", "bobos")
TOKEN_PREFIX = "bobos_"
# A key's last_used_at is written at most this often, not on every call.
TOUCH_SECONDS = 60.0


@dataclass(frozen=True)
class Identity:
    """Who a call is from: the project of the call, the role, and the member."""

    project: str
    role: str
    member_id: str
    member_name: str
    installation: bool

    def public(self) -> dict[str, Any]:
        return {"project": self.project, "role": self.role,
                "member": {"id": self.member_id, "name": self.member_name}, "installation": self.installation}


def installation(project: str) -> Identity:
    return Identity(project, "admin", INSTALLATION, INSTALLATION, True)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + pysecrets.token_urlsafe(32)


def check_project_name(name: Any) -> str:
    if not isinstance(name, str) or len(name) > 40 or not PROJECT_NAME.match(name):
        raise ApiError(422, "invalid_name", "A project name has 1 to 40 lowercase letters, digits and single dashes, "
                                            "and starts and ends with a letter or a digit")
    return name


def _key(row: Any) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "role": row["role"], "prefix": row["prefix"],
            "created_at": db.iso(row["created_at"]), "last_used_at": db.iso(row["last_used_at"]),
            "revoked_at": db.iso(row["revoked_at"])}


class Projects:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._touched: dict[str, float] = {}

    # -- who a call is from ----------------------------------------------------

    def is_open(self, name: str) -> bool:
        """Whether the project exists and is not archived."""
        with self.engine.connect() as conn:
            archived = conn.execute(select(db.projects.c.archived).where(db.projects.c.name == name)).scalar()
        return archived is False

    def identify(self, token: str) -> Identity | None:
        """The identity of a project key; None for an unknown or revoked key, or a key of an archived project."""
        k, p = db.api_keys, db.projects
        with self.engine.connect() as conn:
            row = conn.execute(
                select(k.c.id, k.c.name, k.c.role, k.c.project, k.c.revoked_at, p.c.archived)
                .join(p, p.c.name == k.c.project).where(k.c.token_hash == token_hash(token))
            ).mappings().first()
        if row is None or row["revoked_at"] is not None or row["archived"]:
            return None
        self._touch(row["id"])
        return Identity(row["project"], row["role"], row["id"], row["name"], False)

    def active(self, key_id: str) -> bool:
        """Whether a key still works: not revoked, and its project not archived."""
        k, p = db.api_keys, db.projects
        with self.engine.connect() as conn:
            row = conn.execute(select(k.c.revoked_at, p.c.archived).join(p, p.c.name == k.c.project)
                               .where(k.c.id == key_id)).first()
        return row is not None and row.revoked_at is None and not row.archived

    def allowed(self, who: Identity) -> bool:
        """Whether the identity of a call still holds (for a long call such as an event stream)."""
        if who.installation:
            return who.project == DEFAULT or self.is_open(who.project)
        return self.active(who.member_id)

    def _touch(self, key_id: str) -> None:
        moment = time.monotonic()
        if moment - self._touched.get(key_id, -TOUCH_SECONDS) < TOUCH_SECONDS:
            return
        self._touched[key_id] = moment
        with self.engine.begin() as conn:
            conn.execute(update(db.api_keys).where(db.api_keys.c.id == key_id).values(last_used_at=db.now()))

    # -- projects ----------------------------------------------------------------

    def _public(self, conn: Any, row: Any) -> dict[str, Any]:
        k = db.api_keys
        # The keys of an archived project do not work, so it has no members.
        members = 0 if row["archived"] else conn.execute(select(func.count()).select_from(k).where(
            k.c.project == row["name"], k.c.revoked_at.is_(None))).scalar_one()
        return {"name": row["name"], "description": row["description"], "archived": row["archived"],
                "created_at": db.iso(row["created_at"]), "members": members}

    def create(self, body: dict[str, Any], then: Callable[[str, Any], None] | None = None) -> dict[str, Any]:
        """Create a project. `then(name, conn)` runs in the same transaction (its default environment)."""
        name = check_project_name(body.get("name"))
        description = body.get("description") or ""
        if not isinstance(description, str):
            raise ApiError(422, "invalid_request", "description must be a string")
        with self.engine.begin() as conn:
            stmt = insert(db.projects).values(name=name, description=description, archived=False,
                                              created_at=db.now()).on_conflict_do_nothing()
            if conn.execute(stmt.returning(db.projects.c.name)).first() is None:
                raise ApiError(409, "project_exists", f"Project {name!r} exists")
            if then is not None:
                then(name, conn)
        return self.get(name)

    def list(self, only: str | None = None) -> list[dict[str, Any]]:
        query = select(db.projects).order_by(db.projects.c.name)
        if only is not None:
            query = query.where(db.projects.c.name == only)
        with self.engine.connect() as conn:
            return [self._public(conn, r) for r in conn.execute(query).mappings().all()]

    def names(self) -> list[str]:
        """Every project that is not archived."""
        with self.engine.connect() as conn:
            return list(conn.execute(select(db.projects.c.name).where(db.projects.c.archived.is_(False))
                                     .order_by(db.projects.c.name)).scalars())

    def get(self, name: str) -> dict[str, Any]:
        found = self.list(only=name)
        if not found:
            raise ApiError(404, "project_not_found", f"Project {name!r} not found")
        return found[0]

    def archive(self, name: str) -> dict[str, Any]:
        if name == DEFAULT:
            raise ApiError(409, "default_project", "The default project cannot be archived")
        with self.engine.begin() as conn:
            row = conn.execute(select(db.projects).where(db.projects.c.name == name).with_for_update()).first()
            if row is None:
                raise ApiError(404, "project_not_found", f"Project {name!r} not found")
            s = db.sessions
            busy = conn.execute(select(func.count()).select_from(s).where(
                s.c.project == name, s.c.run_id.isnot(None))).scalar_one()
            if busy:
                raise ApiError(409, "project_busy", f"Project {name!r} has {busy} running sessions; "
                                                    "wait until they end, or stop them first")
            conn.execute(update(db.projects).where(db.projects.c.name == name).values(archived=True))
        return self.get(name)

    # -- keys ----------------------------------------------------------------------

    def keys(self, project: str) -> list[dict[str, Any]]:
        k = db.api_keys
        with self.engine.connect() as conn:
            rows = conn.execute(select(k).where(k.c.project == project).order_by(
                k.c.revoked_at.isnot(None), k.c.created_at, k.c.name)).mappings().all()
        return [_key(r) for r in rows]

    def create_key(self, project: str, name: Any, role: Any) -> dict[str, Any]:
        """A new key of the project, with its token. The token is in this result only."""
        if not isinstance(name, str) or not KEY_NAME.match(name):
            raise ApiError(422, "invalid_name", "A key name has 1 to 40 letters, digits, dots, dashes and underscores")
        if name.lower() in RESERVED_KEY_NAMES:
            raise ApiError(422, "invalid_name", f"The key name {name!r} is reserved")
        if role not in ROLES:
            raise ApiError(422, "invalid_request", "role must be 'admin' or 'member'")
        token = new_token()
        values = {"id": "key_" + pysecrets.token_hex(6), "project": project, "name": name, "role": role,
                  "token_hash": token_hash(token), "prefix": token[:12], "created_at": db.now(),
                  "last_used_at": None, "revoked_at": None}
        # The unique index on active names decides a race between two creates.
        stmt = insert(db.api_keys).values(**values).on_conflict_do_nothing(
            index_elements=["project", "name"], index_where=db.api_keys.c.revoked_at.is_(None))
        with self.engine.begin() as conn:
            if conn.execute(stmt.returning(db.api_keys.c.id)).first() is None:
                raise ApiError(409, "key_exists", f"Project {project!r} has an active key named {name!r}")
        return {**_key(values), "token": token}

    def revoke_key(self, project: str, key_id: str) -> bool:
        k = db.api_keys
        with self.engine.begin() as conn:
            row = conn.execute(select(k.c.revoked_at).where(k.c.id == key_id, k.c.project == project)).first()
            if row is None:
                return False
            if row.revoked_at is None:
                conn.execute(update(k).where(k.c.id == key_id).values(revoked_at=db.now()))
        return True
