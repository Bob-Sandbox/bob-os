"""Server settings, read from the environment (CONTRACTS section 1)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    database_url: str
    api_token: str
    vault_key: str
    sandbox_image: str
    checkpoint_dir: str
    # One name from which every engine resource the server creates derives (`<project>-sbx...`).
    project: str = "bobos"
    # The container engine CLI the server drives: podman, podman-remote or docker.
    engine: str | None = None
    # "sandbox" runs turns in real sandboxes; "fake" runs an in-process scripted runner
    # (API tests only, no containers).
    runner: str = "sandbox"
    # Which sandboxes: "native" (bobos_sandbox, unpatched Agno) or "agno" (Agno's sandbox, patched).
    sandbox_backend: str = "native"
    # Passed into every sandbox: makes the runtime run scripted turns without Bob (no credits).
    fake_bob: bool = False
    # The Agno tables live in this Postgres schema; Bob OS tables in `bobos`.
    agno_schema: str = "agno"
    extra_sandbox_env: dict[str, str] = field(default_factory=dict)
    # The built web console (console/dist), served at /console/. None: no console.
    console_dir: str | None = None

    @property
    def sandbox_prefix(self) -> str:
        return f"{self.project}-sbx"

    @property
    def env_image_repo(self) -> str:
        return f"{self.project}-env"

    @classmethod
    def from_env(cls) -> "Settings":
        missing = [
            name
            for name in ("BOBOS_DATABASE_URL", "BOBOS_API_TOKEN", "BOBOS_VAULT_KEY")
            if not os.environ.get(name)
        ]
        if missing:
            raise RuntimeError("Missing required environment variables: " + ", ".join(missing))
        backend = os.environ.get("BOBOS_SANDBOX_BACKEND", "native")
        if backend not in ("native", "agno"):
            raise RuntimeError("BOBOS_SANDBOX_BACKEND must be native or agno")
        url = os.environ["BOBOS_DATABASE_URL"]
        # SQLAlchemy needs the driver; accept plain postgres:// URLs too.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+psycopg://" + url[len(prefix):]
        return cls(
            database_url=url,
            api_token=os.environ["BOBOS_API_TOKEN"],
            vault_key=os.environ["BOBOS_VAULT_KEY"],
            sandbox_image=os.environ.get("BOBOS_SANDBOX_IMAGE") or (
                "bobos-sandbox:0.1.0" if backend == "agno" else "bobos-sandbox-native:0.1.0"),
            sandbox_backend=backend,
            checkpoint_dir=os.environ.get("BOBOS_CHECKPOINT_DIR", "/var/lib/bobos/checkpoints"),
            project=os.environ.get("BOBOS_PROJECT", "bobos"),
            engine=os.environ.get("BOBOS_ENGINE") or None,
            runner=os.environ.get("BOBOS_RUNNER", "sandbox"),
            fake_bob=_bool("BOBOS_FAKE_BOB"),
            console_dir=os.environ.get("BOBOS_CONSOLE_DIR") or None,
        )
