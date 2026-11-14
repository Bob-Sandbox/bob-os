"""Shared fixtures. API and integration tests need Postgres: BOBOS_TEST_DATABASE_URL
(default: the dev test container on 127.0.0.1:25701, see server/README.md)."""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text

ADMIN_URL = os.environ.get("BOBOS_TEST_DATABASE_URL", "postgresql+psycopg://bobos:bobos@127.0.0.1:25701/bobos")
TOKEN = "test-token"


def _postgres_available() -> bool:
    try:
        create_engine(ADMIN_URL).connect().close()
        return True
    except Exception:
        return False


@pytest.fixture
def database_url():
    """A fresh database for one test, dropped afterwards."""
    if not _postgres_available():
        pytest.skip(f"Postgres is not reachable at {ADMIN_URL}")
    name = "bobos_t_" + uuid.uuid4().hex[:10]
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {name}"))
    base, _, _ = ADMIN_URL.rpartition("/")
    yield f"{base}/{name}"
    with admin.connect() as conn:
        conn.execute(text(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{name}' AND pid <> pg_backend_pid()"))
        conn.execute(text(f"DROP DATABASE IF EXISTS {name}"))
    admin.dispose()


def migrate(url: str) -> None:
    """What `bobos-admin migrate` does; the server only checks the schema."""
    from bobos_server import migrations

    engine = create_engine(url)
    try:
        migrations.migrate(engine)
    finally:
        engine.dispose()


def make_settings(database_url: str, **overrides):
    from bobos_server.config import Settings

    values = dict(database_url=database_url, api_token=TOKEN, vault_key=Fernet.generate_key().decode(),
                  sandbox_image="bobos-sandbox:test", checkpoint_dir="/tmp/bobos-test-checkpoints",
                  project="bobos-dev-test", runner="fake")
    values.update(overrides)
    return Settings(**values)


@asynccontextmanager
async def running_app(settings, runner=None):
    from bobos_server.app import create_app

    migrate(settings.database_url)
    app = create_app(settings, runner=runner)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test",
                                     headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as client:
            client.app = app
            yield client
    app.state.bobos.engine.dispose()
    app.state.bobos.agno_db.db_engine.dispose()
