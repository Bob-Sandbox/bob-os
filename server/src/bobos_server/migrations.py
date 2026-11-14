"""The versioned schema of the Bob OS tables (Postgres schema `bobos`).

`bobos-admin migrate` applies the steps below in one transaction, under an advisory lock, and
records each in `bobos.schema_version`. The server only checks the version at start; it never
changes the schema itself.

A database made by a server before 0.2 has the tables of step 1 but no `schema_version` table.
`migrate` adopts it: it checks that the tables of step 1 are there, records step 1 as applied,
and goes on from there. Agno keeps its own tables (schema `agno`) and creates them itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from bobos_server import db

# Any fixed number: it only has to be the same for every `migrate` process.
LOCK_ID = 0x626F626F73  # "bobos"


class SchemaError(RuntimeError):
    """The database schema does not fit this server. The message says what to run."""


@dataclass(frozen=True)
class Step:
    version: int
    name: str
    apply: Callable[[Connection], None]


def _baseline(conn: Connection) -> None:
    db.metadata.create_all(conn)


def _events_by_type(conn: Connection) -> None:
    # /v1/usage reads turn.completed events by time.
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS events_type_created ON {db.SCHEMA}.events (type, created_at)"))


STEPS: tuple[Step, ...] = (
    Step(1, "tables of Bob OS 0.1", _baseline),
    Step(2, "index on events (type, created_at)", _events_by_type),
)
LATEST = STEPS[-1].version

# The tables and columns of step 1, which a pre-0.2 database must have to be adopted.
BASELINE = {table.name: {c.name for c in table.columns} for table in db.metadata.sorted_tables}


def _has_table(conn: Connection, name: str) -> bool:
    return inspect(conn).has_table(name, schema=db.SCHEMA)


def current(conn: Connection) -> int | None:
    """The schema version, 0 for a pre-0.2 database, None when no Bob OS table exists."""
    if _has_table(conn, "schema_version"):
        return conn.execute(text(f"SELECT coalesce(max(version), 0) FROM {db.SCHEMA}.schema_version")).scalar_one()
    if any(_has_table(conn, name) for name in BASELINE):
        return 0
    return None


def status(engine: Engine) -> int | None:
    with engine.connect() as conn:
        return current(conn)


def _adopt(conn: Connection) -> list[str]:
    """Check a pre-0.2 database against step 1; create a missing table, refuse a missing column."""
    notes, problems = [], []
    found = inspect(conn)
    for name, columns in BASELINE.items():
        if not found.has_table(name, schema=db.SCHEMA):
            notes.append(f"created missing table {name}")
            continue
        have = {c["name"] for c in found.get_columns(name, schema=db.SCHEMA)}
        missing = sorted(columns - have)
        if missing:
            problems.append(f"table {db.SCHEMA}.{name} lacks columns {', '.join(missing)}")
    if problems:
        raise SchemaError("The existing database cannot be adopted: " + "; ".join(problems)
                          + ". It was made by an unknown version of Bob OS.")
    db.metadata.create_all(conn)  # only the missing tables
    return notes


def migrate(engine: Engine) -> list[str]:
    """Bring the schema to LATEST. Safe to run again and from several processes at once.
    Returns what was done, one line per step."""
    done: list[str] = []
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {db.SCHEMA}"))
        version = current(conn)
        conn.execute(text(
            f"CREATE TABLE IF NOT EXISTS {db.SCHEMA}.schema_version ("
            " version integer PRIMARY KEY, name text NOT NULL,"
            " applied_at timestamptz NOT NULL DEFAULT now())"))
        if version == 0:
            notes = _adopt(conn)
            conn.execute(text(f"INSERT INTO {db.SCHEMA}.schema_version (version, name) VALUES (1, :name)"),
                         {"name": STEPS[0].name + " (adopted)"})
            done.append("1: adopted the database of a server before 0.2" + (f" ({'; '.join(notes)})" if notes else ""))
            version = 1
        version = version or 0
        if version > LATEST:
            raise SchemaError(f"The database schema is version {version}, newer than this server knows ({LATEST}). "
                              "Use the server version that made it.")
        for step in STEPS:
            if step.version <= version:
                continue
            step.apply(conn)
            conn.execute(text(f"INSERT INTO {db.SCHEMA}.schema_version (version, name) VALUES (:v, :n)"),
                         {"v": step.version, "n": step.name})
            done.append(f"{step.version}: {step.name}")
    return done


def require_latest(engine: Engine) -> None:
    """Raise SchemaError unless the schema is exactly LATEST (the server's start check)."""
    version = status(engine)
    if version == LATEST:
        return
    if version is None:
        raise SchemaError("The database has no Bob OS schema yet. Run `bobos-admin migrate` first.")
    if version == 0:
        raise SchemaError("The database was made by a Bob OS server before 0.2. "
                          "Run `bobos-admin migrate` to adopt it; the data is kept.")
    if version < LATEST:
        raise SchemaError(f"The database schema is version {version}; this server needs {LATEST}. "
                          "Run `bobos-admin migrate`.")
    raise SchemaError(f"The database schema is version {version}, newer than this server ({LATEST}). "
                      "Use the server version that made it.")
