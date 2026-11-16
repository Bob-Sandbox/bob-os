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

from bobos_server import __version__, api, console, engine as eng, errors, migrations
from bobos_server.agents import AgentStore
from bobos_server.config import ConfigError, Settings
from bobos_server.db import make_engine
from bobos_server.deployments import Deployments
from bobos_server.environments import EnvironmentStore
from bobos_server.memory import MemoryStores
from bobos_server.projects import Projects
from bobos_server.runner import FakeRunner, NativeRunner, SandboxRunner, TurnRunner
from bobos_server.sessions import SessionManager
from bobos_server.vault import Vault
from bobos_server.versioncheck import ImageGuard

log = logging.getLogger("bobos")


class NoQueryString(logging.Filter):
    """The access log shows the path without its query string: a client that wrongly sends a
    token as `?token=` must not leave it in the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


def quiet_access_log() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, NoQueryString) for f in access.filters):
        access.addFilter(NoQueryString())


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
    projects: Projects
    deployments: Deployments
    guard: ImageGuard | None = None
    memory: MemoryStores | None = None


def build_state(settings: Settings, runner: TurnRunner | None = None) -> State:
    engine = make_engine(settings.database_url)
    migrations.require_latest(engine)  # the server never changes the schema; `bobos-admin migrate` does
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
    memory = MemoryStores(engine)
    sessions = SessionManager(engine, agents, environments, vault, runner, agno_db, memory)
    sessions.backend = settings.sandbox_backend
    extra = dict(settings.extra_sandbox_env)
    if settings.fake_bob:
        extra["BOBOS_FAKE_BOB"] = "1"
    sessions.extra_env = extra
    sessions.max_sandboxes = settings.max_sandboxes
    sessions.insecure_git = settings.test_insecure_git
    guard = None
    if runner.name != "fake":
        guard = ImageGuard(binary, __version__, settings.allow_version_mismatch)
        sessions.guard = guard
    deployments = Deployments(engine, agents, environments, sessions)
    return State(settings, engine, agno_db, vault, agents, environments, runner, sessions, Projects(engine),
                 deployments, guard, memory)


def create_app(settings: Settings | None = None, runner: TurnRunner | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    quiet_access_log()
    settings = settings or Settings.from_env()
    state = build_state(settings, runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state.guard is not None:
            await state.guard.startup(settings.sandbox_image)
        await state.runner.startup()
        for project in state.projects.names():
            state.environments.ensure_default(project)
        await state.environments.resume_builds()
        await state.sessions.recover()
        state.deployments.start(settings.deployment_poll_seconds)
        log.info("Bob OS server %s ready (runner=%s, project=%s, image=%s)", __version__, state.runner.name,
                 settings.project, settings.sandbox_image)
        try:
            yield
        finally:
            await state.deployments.stop()
            await state.sessions.close()

    base = FastAPI(title="Bob OS", version=__version__)
    base.state.bobos = state
    errors.install(base)
    base.add_middleware(api.BearerAuth, token=settings.api_token, keys=state.projects)
    # Added last, so it runs first: a too-large body is refused before anything reads it.
    base.add_middleware(api.BodyLimit, limit=api.MAX_BODY_BYTES)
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


def preflight() -> Settings:
    """The checks that must pass before the server starts, with a clear message instead of a trace."""
    from sqlalchemy.exc import OperationalError

    try:
        settings = Settings.from_env()
    except ConfigError as error:
        raise SystemExit(str(error)) from None
    engine = make_engine(settings.database_url, pool=False)
    try:
        migrations.require_latest(engine)
    except migrations.SchemaError as error:
        raise SystemExit(f"Bob OS cannot start: {error}") from None
    except OperationalError as error:
        raise SystemExit(f"Bob OS cannot start: the database does not answer: {error.orig}") from None
    finally:
        engine.dispose()
    return settings


def main() -> None:  # pragma: no cover - console entry point
    import uvicorn

    settings = preflight()
    uvicorn.run("bobos_server.app:create_app", factory=True, host=settings.bind, port=settings.port,
                log_level="info")


__all__: list[Any] = ["create_app", "build_state", "main"]
