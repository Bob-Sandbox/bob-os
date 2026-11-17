"""Bob OS tables (schema `bobos`). Agno's own tables live in the schema from Settings.agno_schema."""

from __future__ import annotations

import asyncio
import functools
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar

from sqlalchemy import (
    CHAR,
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    create_engine,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine

SCHEMA = "bobos"
metadata = MetaData(schema=SCHEMA)
# Python None is stored as SQL NULL, not as the JSON value `null`: queries test the nullable JSON
# columns with IS NULL (migration step 6 converted the `null` values that were stored before).
Json = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

# Schema version 11. The shapes of older versions are in migrations.py.
projects = Table(
    "projects",
    metadata,
    Column("name", String(40), primary_key=True),
    Column("description", Text, nullable=False),
    Column("archived", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# The members of a project. The token itself is never stored, only its SHA-256 hash.
api_keys = Table(
    "api_keys",
    metadata,
    Column("id", String(16), primary_key=True),
    Column("project", String(40), nullable=False),
    Column("name", String(40), nullable=False),
    Column("role", String(16), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("prefix", String(12), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("last_used_at", DateTime(timezone=True)),
    Column("revoked_at", DateTime(timezone=True)),
)

# The admins of the installation: each works in any project. Only the token's hash is stored.
admin_keys = Table(
    "admin_keys",
    metadata,
    Column("id", String(16), primary_key=True),
    Column("name", String(40), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("prefix", String(12), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("last_used_at", DateTime(timezone=True)),
    Column("revoked_at", DateTime(timezone=True)),
)

# `owner` is "" for a project secret and the member id for a member secret.
secrets = Table(
    "secrets",
    metadata,
    Column("project", String(40), primary_key=True),
    Column("owner", String(32), primary_key=True),
    Column("name", String(128), primary_key=True),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

environments = Table(
    "environments",
    metadata,
    Column("project", String(40), primary_key=True),
    Column("name", String(64), primary_key=True),
    Column("spec", Json, nullable=False),
    Column("spec_hash", String(64), nullable=False),
    Column("image", Text, nullable=False),
    Column("status", String(16), nullable=False),
    Column("build_log", Text),
    Column("warnings", Json, nullable=False, default=list),
    Column("archived", Boolean, nullable=False, default=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

sessions = Table(
    "sessions",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("project", String(40), nullable=False),
    # The member who started the session: its turns use that member's secrets.
    Column("created_by", String(32), nullable=False),
    Column("created_by_name", String(40), nullable=False),
    Column("title", Text),
    Column("agent", String(64), nullable=False, index=True),
    Column("agent_version", Integer, nullable=False),
    Column("environment", String(64), nullable=False),
    Column("repository", Json),
    Column("state", String(16), nullable=False, index=True),
    Column("reason", String(32)),
    Column("pending_approvals", Json, nullable=False, default=list),
    Column("turns", Integer, nullable=False, default=0),
    Column("usage", Json, nullable=False, default=dict),
    Column("last_seq", BigInteger, nullable=False, default=0),
    # The live turn, if any: its Agno run id, input, kind (message|push) and how many
    # runtime events were already logged (a reattach after a restart skips them).
    Column("run_id", String(64)),
    Column("run_input", Text),
    Column("run_kind", String(16)),
    Column("run_events_seen", Integer, nullable=False, default=0),
    Column("answer", Text),
    Column("workspace", Json),
    # The attached memory stores, fixed for the life of the session:
    # [{"store_id", "store", "access", "instructions"}]. NULL for a session before step 8.
    Column("memory_stores", Json),
    # A fork's source: {"session", "seq", "members": [the starter of every session along the fork
    # chain]}; redaction covers their member secrets too. NULL when not a fork (and before step 9).
    Column("forked_from", Json),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

events = Table(
    "events",
    metadata,
    Column("session_id", String(64), primary_key=True),
    Column("seq", BigInteger, primary_key=True),
    Column("type", String(32), nullable=False),
    Column("data", Json, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


# The usage of deleted sessions, without any of their content: a delete adds it here, so that
# /v1/usage keeps its totals. `sessions` counts on the day a session started, `turns` and `cost`
# on the day each turn completed, as the live usage does.
deleted_usage = Table(
    "deleted_usage",
    metadata,
    Column("project", String(40), primary_key=True),
    Column("agent", String(64), primary_key=True),
    Column("member", String(40), primary_key=True),
    Column("day", Date, primary_key=True),
    Column("sessions", Integer, nullable=False),
    Column("turns", Integer, nullable=False),
    Column("cost", Numeric, nullable=False),
)

# A saved session start plus a cron schedule (`deployments/<name>.md`). `owner` is the member who
# applied it: its sessions start as that member. `state` is active, paused or archived;
# `next_run_at` is set only while active, and only with a `cron` (NULL: only a call runs it).
deployments = Table(
    "deployments",
    metadata,
    Column("project", String(40), primary_key=True),
    Column("name", String(64), primary_key=True),
    Column("description", Text, nullable=False),
    Column("agent", String(64), nullable=False),
    Column("agent_version", Integer, nullable=False),
    Column("environment", String(64), nullable=False),
    Column("repository", Json),
    Column("message", Text, nullable=False),
    Column("context", Json),
    Column("memory_stores", Json),
    Column("cron", String(120)),
    Column("timezone", String(64), nullable=False),
    Column("state", String(16), nullable=False),
    Column("paused_reason", Json),
    Column("owner", String(32), nullable=False),
    Column("owner_name", String(40), nullable=False),
    Column("next_run_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

# One firing of a deployment: the session it started, or the error that stopped it.
# `triggered_by` is the key that called a manual run (NULL for a scheduled run). The idempotency
# key is unique for a deployment and that key; a failed run releases it (NULL). The fingerprint is
# the SHA-256 of the run's input (NULL without input); the input itself is not stored.
deployment_runs = Table(
    "deployment_runs",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("project", String(40), nullable=False),
    Column("deployment", String(64), nullable=False),
    Column("trigger", String(16), nullable=False),
    Column("scheduled_at", DateTime(timezone=True)),
    Column("agent_version", Integer, nullable=False),
    Column("session_id", String(64)),
    Column("error", Json),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("triggered_by", String(32)),
    Column("triggered_by_name", String(40)),
    Column("idempotency_key", String(255)),
    Column("idempotency_fingerprint", CHAR(64)),
)


# Memory stores (CONTRACTS section 6, migration step 8).
memory_stores = Table(
    "memory_stores",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("project", String(40), nullable=False),
    Column("name", String(63), nullable=False),
    Column("description", Text, nullable=False),
    Column("created_by", String(32), nullable=False),
    Column("created_by_name", String(40), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("archived_at", DateTime(timezone=True)),
)

# One row per path of a store; a deleted memory keeps its row (`deleted_at`) and its versions.
# `head_version` is the id of its newest version.
memories = Table(
    "memories",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("store_id", String(40), nullable=False),
    Column("path", String(512), nullable=False),
    Column("content", Text),
    Column("sha256", String(64)),
    Column("size", Integer, nullable=False),
    Column("head_version", String(40), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("deleted_at", DateTime(timezone=True)),
)

memory_versions = Table(
    "memory_versions",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("store_id", String(40), nullable=False),
    Column("memory_id", String(40), nullable=False),
    Column("path", String(512), nullable=False),
    Column("operation", String(8), nullable=False),
    Column("content", Text),
    Column("sha256", String(64)),
    Column("size", Integer, nullable=False),
    Column("session_id", String(64)),
    Column("member", String(40)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("redacted_at", DateTime(timezone=True)),
)

# What a session got of each attached store at its last turn start: {path: sha256}.
session_memory = Table(
    "session_memory",
    metadata,
    Column("session_id", String(64), primary_key=True),
    Column("store_id", String(40), primary_key=True),
    Column("given", Json, nullable=False),
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        value = datetime.fromtimestamp(value, timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def make_engine(url: str, pool: bool = True) -> Engine:
    """An engine only. The schema is made by `bobos-admin migrate` (bobos_server.migrations)."""
    if not pool:
        return create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=0)
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20)


T = TypeVar("T")


async def off_loop(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    return await asyncio.to_thread(functools.partial(func, *args, **kwargs))
