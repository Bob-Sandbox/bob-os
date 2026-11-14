"""Bob OS tables (schema `bobos`). Agno's own tables live in the schema from Settings.agno_schema."""

from __future__ import annotations

import asyncio
import functools
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar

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
    create_engine,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine

SCHEMA = "bobos"
metadata = MetaData(schema=SCHEMA)
Json = JSON().with_variant(JSONB(), "postgresql")

secrets = Table(
    "secrets",
    metadata,
    Column("name", String(128), primary_key=True),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

environments = Table(
    "environments",
    metadata,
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
