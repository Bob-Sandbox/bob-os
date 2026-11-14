"""The Bob OS server: an AgentOS application with the Bob OS router mounted under /v1.

Run: `uvicorn bobos_server.app:create_app --factory` (see server/README.md).
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from agno.db.postgres import PostgresDb
from agno.os import AgentOS, CORSConfig
from agno.os.settings import AgnoAPISettings
from fastapi import FastAPI
from sqlalchemy.engine import Engine

from bobos_server import __version__, api, console, engine as eng, errors
from bobos_server.agents import AgentStore
from bobos_server.config import Settings
from bobos_server.db import make_engine
from bobos_server.environments import EnvironmentStore
from bobos_server.runner import FakeRunner, NativeRunner, SandboxRunner, TurnRunner
from bobos_server.sessions import SessionManager
from bobos_server.vault import Vault

log = logging.getLogger("bobos")


@dataclass
class State:
    settings: Settings
    engine: Engine
    agno_db: PostgresDb
    vault: Vault
    agents: AgentStore
    environments: EnvironmentStore
    runner: TurnRunner
    sessions: SessionManager


def build_state(settings: Settings, runner: TurnRunner | None = None) -> State:
    engine = make_engine(settings.database_url)
    agno_db = PostgresDb(db_url=settings.database_url, db_schema=settings.agno_schema)
    binary = eng.detect(settings.engine)
    vault = Vault(engine, settings.vault_key)
    agents = AgentStore(agno_db)
    environments = EnvironmentStore(engine, settings, binary)
    if runner is None:
        if settings.runner == "fake":
            runner = FakeRunner()
        elif settings.sandbox_backend == "agno":
            runner = SandboxRunner(settings, agno_db, binary)
        else:
            runner = NativeRunner(settings, agno_db, binary)
    sessions = SessionManager(engine, agents, environments, vault, runner)
    extra = dict(settings.extra_sandbox_env)
    if settings.fake_bob:
        extra["BOBOS_FAKE_BOB"] = "1"
    sessions.extra_env = extra
    return State(settings, engine, agno_db, vault, agents, environments, runner, sessions)


def create_app(settings: Settings | None = None, runner: TurnRunner | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = settings or Settings.from_env()
    state = build_state(settings, runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await state.runner.startup()
        state.environments.ensure_default()
        await state.environments.resume_builds()
        await state.sessions.recover()
        log.info("Bob OS server %s ready (runner=%s, project=%s, image=%s)", __version__, state.runner.name,
                 settings.project, settings.sandbox_image)
        try:
            yield
        finally:
            await state.sessions.close()

    base = FastAPI(title="Bob OS", version=__version__)
    base.state.bobos = state
    errors.install(base)
    base.add_middleware(api.BearerAuth, token=settings.api_token)
    base.include_router(api.public)
    base.include_router(api.router)
    console.install(base, settings.console_dir)

    agent_os = AgentOS(
        id="bobos",
        name="Bob OS",
        version=__version__,
        db=state.agno_db,
        base_app=base,
        lifespan=lifespan,
        telemetry=False,
        # BearerAuth on the base app guards the standard AgentOS routes too.
        settings=AgnoAPISettings(docs_enabled=True),
        # The console is same-origin and the CLI is not a browser: no other origin is allowed
        # (the AgentOS default allows agno.com sites and http://localhost:3000).
        cors=CORSConfig(origins=[]),
    )
    app = agent_os.get_app()
    app.state.bobos = state
    errors.install(app)
    return app


def main() -> None:  # pragma: no cover - console entry point
    import os

    import uvicorn

    uvicorn.run("bobos_server.app:create_app", factory=True, host=os.environ.get("BOBOS_HOST", "0.0.0.0"),
                port=int(os.environ.get("BOBOS_PORT", "7700")), log_level="info")


__all__: list[Any] = ["create_app", "build_state", "main"]
