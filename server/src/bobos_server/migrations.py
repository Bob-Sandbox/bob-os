"""The versioned schema of the Bob OS tables (Postgres schema `bobos`).

`bobos-admin migrate` applies the steps below in one transaction, under an advisory lock, and
records each in `bobos.schema_version`. The server only checks the version at start; it never
changes the schema itself.

A database made by a server before 0.2 has the tables of step 1 but no `schema_version` table.
`migrate` adopts it: it checks that the tables of step 1 are there, records step 1 as applied,
and goes on from there. Agno keeps its own tables (schema `agno`) and creates them itself.

Each step has its own fixed shape: step 1 creates the tables of 0.1 (`V1` below), not the
current ones of db.py. A step is safe to apply again to a database that already has it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    inspect,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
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


# The tables of Bob OS 0.1: what step 1 creates, and what a pre-0.2 database must have.
V1 = MetaData(schema=db.SCHEMA)
_json = JSON().with_variant(JSONB(), "postgresql")
Table("secrets", V1,
      Column("name", String(128), primary_key=True),
      Column("ciphertext", LargeBinary, nullable=False),
      Column("updated_at", DateTime(timezone=True), nullable=False))
Table("environments", V1,
      Column("name", String(64), primary_key=True),
      Column("spec", _json, nullable=False),
      Column("spec_hash", String(64), nullable=False),
      Column("image", Text, nullable=False),
      Column("status", String(16), nullable=False),
      Column("build_log", Text),
      Column("warnings", _json, nullable=False),
      Column("archived", Boolean, nullable=False),
      Column("created_at", DateTime(timezone=True), nullable=False),
      Column("updated_at", DateTime(timezone=True), nullable=False))
Table("sessions", V1,
      Column("id", String(64), primary_key=True),
      Column("title", Text),
      Column("agent", String(64), nullable=False, index=True),
      Column("agent_version", Integer, nullable=False),
      Column("environment", String(64), nullable=False),
      Column("repository", _json),
      Column("state", String(16), nullable=False, index=True),
      Column("reason", String(32)),
      Column("pending_approvals", _json, nullable=False),
      Column("turns", Integer, nullable=False),
      Column("usage", _json, nullable=False),
      Column("last_seq", BigInteger, nullable=False),
      Column("run_id", String(64)),
      Column("run_input", Text),
      Column("run_kind", String(16)),
      Column("run_events_seen", Integer, nullable=False),
      Column("answer", Text),
      Column("workspace", _json),
      Column("created_at", DateTime(timezone=True), nullable=False),
      Column("updated_at", DateTime(timezone=True), nullable=False))
Table("events", V1,
      Column("session_id", String(64), primary_key=True),
      Column("seq", BigInteger, primary_key=True),
      Column("type", String(32), nullable=False),
      Column("data", _json, nullable=False),
      Column("created_at", DateTime(timezone=True), nullable=False))


def _baseline(conn: Connection) -> None:
    V1.create_all(conn)


def _events_by_type(conn: Connection) -> None:
    # /v1/usage reads turn.completed events by time.
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS events_type_created ON {db.SCHEMA}.events (type, created_at)"))


def _projects(conn: Connection) -> None:
    """Projects and members (docs/PROJECTS.md section 8). Every existing row goes to project `default`."""
    s = db.SCHEMA
    statements = [
        f"CREATE TABLE IF NOT EXISTS {s}.projects (name varchar(40) PRIMARY KEY, description text NOT NULL,"
        " archived boolean NOT NULL, created_at timestamptz NOT NULL)",
        f"INSERT INTO {s}.projects VALUES ('default', '', false, now()) ON CONFLICT (name) DO NOTHING",
        f"CREATE TABLE IF NOT EXISTS {s}.api_keys (id varchar(16) PRIMARY KEY,"
        f" project varchar(40) NOT NULL REFERENCES {s}.projects (name), name varchar(40) NOT NULL,"
        " role varchar(16) NOT NULL, token_hash varchar(64) NOT NULL UNIQUE, prefix varchar(12) NOT NULL,"
        " created_at timestamptz NOT NULL, last_used_at timestamptz, revoked_at timestamptz)",
        # One active key of a name in a project.
        f"CREATE UNIQUE INDEX IF NOT EXISTS api_keys_active_name ON {s}.api_keys (project, name)"
        " WHERE revoked_at IS NULL",
    ]
    # A new column is filled for the existing rows, then loses its default: code that forgets the
    # project must fail, not write into `default`.
    columns = {
        "secrets": [("project", "varchar(40)", "'default'"), ("owner", "varchar(32)", "''")],
        "environments": [("project", "varchar(40)", "'default'")],
        "sessions": [("project", "varchar(40)", "'default'"), ("created_by", "varchar(32)", "'installation'"),
                     ("created_by_name", "varchar(40)", "'installation'")],
    }
    for table, items in columns.items():
        for name, kind, default in items:
            statements.append(f"ALTER TABLE {s}.{table} ADD COLUMN IF NOT EXISTS {name} {kind} NOT NULL DEFAULT {default}")
            statements.append(f"ALTER TABLE {s}.{table} ALTER COLUMN {name} DROP DEFAULT")
        statements.append(f"ALTER TABLE {s}.{table} DROP CONSTRAINT IF EXISTS {table}_project_fkey,"
                          f" ADD CONSTRAINT {table}_project_fkey FOREIGN KEY (project) REFERENCES {s}.projects (name)")
    statements += [
        f"ALTER TABLE {s}.secrets DROP CONSTRAINT IF EXISTS secrets_pkey,"
        " ADD CONSTRAINT secrets_pkey PRIMARY KEY (project, owner, name)",
        f"ALTER TABLE {s}.environments DROP CONSTRAINT IF EXISTS environments_pkey,"
        " ADD CONSTRAINT environments_pkey PRIMARY KEY (project, name)",
        f"CREATE INDEX IF NOT EXISTS sessions_project_created ON {s}.sessions (project, created_at)",
    ]
    for statement in statements:
        conn.execute(text(statement))



def _deleted_usage(conn: Connection) -> None:
    """The usage of deleted sessions, so that a delete leaves /v1/usage unchanged."""
    s = db.SCHEMA
    conn.execute(text(
        f"CREATE TABLE IF NOT EXISTS {s}.deleted_usage ("
        f" project varchar(40) NOT NULL REFERENCES {s}.projects (name), agent varchar(64) NOT NULL,"
        " member varchar(40) NOT NULL, day date NOT NULL, sessions integer NOT NULL, turns integer NOT NULL,"
        " cost numeric NOT NULL, PRIMARY KEY (project, agent, member, day))"))


def _deployments(conn: Connection) -> None:
    """Scheduled deployments and their runs. A run keeps its session id without a foreign key:
    a session can be deleted, and the run stays."""
    s = db.SCHEMA
    statements = [
        f"CREATE TABLE IF NOT EXISTS {s}.deployments ("
        f" project varchar(40) NOT NULL REFERENCES {s}.projects (name), name varchar(64) NOT NULL,"
        " description text NOT NULL, agent varchar(64) NOT NULL, agent_version integer NOT NULL,"
        " environment varchar(64) NOT NULL, repository jsonb, message text NOT NULL,"
        " cron varchar(120) NOT NULL, timezone varchar(64) NOT NULL, state varchar(16) NOT NULL,"
        " paused_reason jsonb, owner varchar(32) NOT NULL, owner_name varchar(40) NOT NULL,"
        " next_run_at timestamptz, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,"
        " PRIMARY KEY (project, name))",
        f"CREATE INDEX IF NOT EXISTS deployments_due ON {s}.deployments (next_run_at) WHERE state = 'active'",
        f"CREATE TABLE IF NOT EXISTS {s}.deployment_runs ("
        " id varchar(32) PRIMARY KEY, project varchar(40) NOT NULL, deployment varchar(64) NOT NULL,"
        " trigger varchar(16) NOT NULL, scheduled_at timestamptz, agent_version integer NOT NULL,"
        " session_id varchar(64), error jsonb, created_at timestamptz NOT NULL,"
        f" FOREIGN KEY (project, deployment) REFERENCES {s}.deployments (project, name))",
        f"CREATE INDEX IF NOT EXISTS deployment_runs_by_deployment"
        f" ON {s}.deployment_runs (project, deployment, created_at)",
    ]
    for statement in statements:
        conn.execute(text(statement))


# The nullable JSON columns: before step 6 the server wrote Python None into them as the JSON
# value `null`, which `IS NULL` does not match.
NULLABLE_JSON = (("sessions", "repository"), ("sessions", "workspace"), ("deployments", "repository"),
                 ("deployments", "paused_reason"), ("deployment_runs", "error"))

def _json_nulls(conn: Connection) -> None:
    """Turn the JSON value `null` into SQL NULL in every nullable JSON column."""
    for table, column in NULLABLE_JSON:
        conn.execute(text(f"UPDATE {db.SCHEMA}.{table} SET {column} = NULL WHERE jsonb_typeof({column}) = 'null'"))


def _deployment_context(conn: Connection) -> None:
    """The key-value context of a deployment, added to the first message of each run."""
    conn.execute(text(f"ALTER TABLE {db.SCHEMA}.deployments ADD COLUMN IF NOT EXISTS context jsonb"))


def _memory_stores(conn: Connection) -> None:
    """Memory stores (CONTRACTS section 6): stores, their memories, each memory's versions, and what
    each session got of each attached store (`given`, path to sha256). A session keeps its list of
    stores in `sessions.memory_stores`; a deployment in `deployments.memory_stores`."""
    s = db.SCHEMA
    statements = [
        f"CREATE TABLE IF NOT EXISTS {s}.memory_stores ("
        " id varchar(40) PRIMARY KEY,"
        f" project varchar(40) NOT NULL REFERENCES {s}.projects (name), name varchar(63) NOT NULL,"
        " description text NOT NULL, created_by varchar(32) NOT NULL, created_by_name varchar(40) NOT NULL,"
        " created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, archived_at timestamptz,"
        " UNIQUE (project, name))",
        # One row per path of a store. A deleted memory keeps its row (deleted_at) and its versions.
        f"CREATE TABLE IF NOT EXISTS {s}.memories ("
        " id varchar(40) PRIMARY KEY,"
        f" store_id varchar(40) NOT NULL REFERENCES {s}.memory_stores (id) ON DELETE CASCADE,"
        " path varchar(512) NOT NULL, content text, sha256 varchar(64), size integer NOT NULL,"
        " head_version varchar(40) NOT NULL, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,"
        " deleted_at timestamptz, UNIQUE (store_id, path))",
        f"CREATE TABLE IF NOT EXISTS {s}.memory_versions ("
        " id varchar(40) PRIMARY KEY,"
        f" store_id varchar(40) NOT NULL REFERENCES {s}.memory_stores (id) ON DELETE CASCADE,"
        f" memory_id varchar(40) NOT NULL REFERENCES {s}.memories (id) ON DELETE CASCADE,"
        " path varchar(512) NOT NULL, operation varchar(8) NOT NULL, content text, sha256 varchar(64),"
        " size integer NOT NULL, session_id varchar(64), member varchar(40),"
        " created_at timestamptz NOT NULL, redacted_at timestamptz)",
        f"CREATE INDEX IF NOT EXISTS memory_versions_by_store ON {s}.memory_versions (store_id, created_at)",
        f"CREATE INDEX IF NOT EXISTS memory_versions_by_memory ON {s}.memory_versions (memory_id, created_at)",
        # No foreign key to the store: a store is deleted only when no session that is not ended
        # has it, and an ended session keeps its rows.
        f"CREATE TABLE IF NOT EXISTS {s}.session_memory ("
        " session_id varchar(64) NOT NULL, store_id varchar(40) NOT NULL, given jsonb NOT NULL,"
        " PRIMARY KEY (session_id, store_id))",
        f"CREATE INDEX IF NOT EXISTS session_memory_by_store ON {s}.session_memory (store_id)",
        f"ALTER TABLE {s}.sessions ADD COLUMN IF NOT EXISTS memory_stores jsonb",
        f"ALTER TABLE {s}.deployments ADD COLUMN IF NOT EXISTS memory_stores jsonb",
    ]
    for statement in statements:
        conn.execute(text(statement))


def _forked_from(conn: Connection) -> None:
    """The source of a forked session, with the starters along its fork chain (redaction)."""
    conn.execute(text(f"ALTER TABLE {db.SCHEMA}.sessions ADD COLUMN IF NOT EXISTS forked_from jsonb"))


def _admin_keys(conn: Connection) -> None:
    """Admin keys of the whole installation (docs/PROJECTS.md section 5). A project key is now
    always a member: an old project admin becomes a member, not an admin of every project."""
    s = db.SCHEMA
    statements = [
        f"CREATE TABLE IF NOT EXISTS {s}.admin_keys (id varchar(16) PRIMARY KEY, name varchar(40) NOT NULL,"
        " token_hash varchar(64) NOT NULL UNIQUE, prefix varchar(12) NOT NULL, created_at timestamptz NOT NULL,"
        " last_used_at timestamptz, revoked_at timestamptz)",
        # One active admin key of a name.
        f"CREATE UNIQUE INDEX IF NOT EXISTS admin_keys_active_name ON {s}.admin_keys (name) WHERE revoked_at IS NULL",
        f"UPDATE {s}.api_keys SET role = 'member' WHERE role = 'admin'",
    ]
    for statement in statements:
        conn.execute(text(statement))


def _run_keys(conn: Connection) -> None:
    """Deployments without a schedule (`cron` NULL), and on each run the key that started it and
    its idempotency key (docs/API.md section 3.10). An idempotency key is unique for a deployment
    and a caller; a failed run releases it (NULL). Older runs keep NULL in the new columns."""
    s = db.SCHEMA
    statements = [
        f"ALTER TABLE {s}.deployments ALTER COLUMN cron DROP NOT NULL",
        f"ALTER TABLE {s}.deployment_runs ADD COLUMN IF NOT EXISTS triggered_by varchar(32)",
        f"ALTER TABLE {s}.deployment_runs ADD COLUMN IF NOT EXISTS triggered_by_name varchar(40)",
        f"ALTER TABLE {s}.deployment_runs ADD COLUMN IF NOT EXISTS idempotency_key varchar(255)",
        f"ALTER TABLE {s}.deployment_runs ADD COLUMN IF NOT EXISTS idempotency_fingerprint char(64)",
        f"CREATE UNIQUE INDEX IF NOT EXISTS deployment_runs_idempotency_key ON {s}.deployment_runs"
        " (project, deployment, triggered_by, idempotency_key) WHERE idempotency_key IS NOT NULL",
    ]
    for statement in statements:
        conn.execute(text(statement))


STEPS: tuple[Step, ...] = (
    Step(1, "tables of Bob OS 0.1", _baseline),
    Step(2, "index on events (type, created_at)", _events_by_type),
    Step(3, "projects and members", _projects),
    Step(4, "usage of deleted sessions", _deleted_usage),
    Step(5, "scheduled deployments and their runs", _deployments),
    Step(6, "SQL NULL for empty JSON values", _json_nulls),
    Step(7, "context of a deployment", _deployment_context),
    Step(8, "memory stores", _memory_stores),
    Step(9, "source of a forked session", _forked_from),
    Step(10, "admin keys of the installation", _admin_keys),
    Step(11, "deployments without a schedule, and run keys", _run_keys),
)
LATEST = STEPS[-1].version

# The tables and columns of step 1, which a pre-0.2 database must have to be adopted.
BASELINE = {table.name: {c.name for c in table.columns} for table in V1.sorted_tables}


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
    V1.create_all(conn)  # only the missing tables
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
