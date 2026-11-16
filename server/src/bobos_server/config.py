"""Server settings, read from the environment (docs/DISTRIBUTION.md section 3)."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from typing import Mapping

from bobos_server import __version__

# The published sandbox image of this release (docs/DISTRIBUTION.md section 2).
SANDBOX_REPOSITORY = "ghcr.io/bob-sandbox/bobos-sandbox"


class ConfigError(RuntimeError):
    """A setting is missing or wrong. The message names every problem and how to fix it."""


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _list(value: str | None) -> list[str]:
    """A comma list setting, without empty items."""
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def secret(env: Mapping[str, str], name: str, problems: list[str] | None = None) -> str | None:
    """A secret from `NAME` or from the file named by `NAME_FILE` (not both)."""
    value, path = env.get(name), env.get(f"{name}_FILE")
    if value and path:
        if problems is not None:
            problems.append(f"{name} and {name}_FILE are both set; set only one")
        return None
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                return handle.read().strip() or None
        except OSError as error:
            if problems is not None:
                problems.append(f"{name}_FILE: cannot read {path}: {error.strerror}")
            return None
    return value or None


def database_url(env: Mapping[str, str], problems: list[str]) -> str | None:
    """BOBOS_DATABASE_URL, or a URL made from BOBOS_DB_HOST and the POSTGRES_* settings of the bundle."""
    url = env.get("BOBOS_DATABASE_URL")
    if url:
        # SQLAlchemy needs the driver; accept plain postgres:// URLs too.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+psycopg://" + url[len(prefix):]
        return url
    host = env.get("BOBOS_DB_HOST")
    if not host:
        problems.append("BOBOS_DATABASE_URL (or BOBOS_DB_HOST with POSTGRES_PASSWORD) is not set")
        return None
    password = secret(env, "POSTGRES_PASSWORD", problems)
    if not password:
        problems.append("POSTGRES_PASSWORD (or POSTGRES_PASSWORD_FILE) is not set")
        return None
    from sqlalchemy.engine import URL

    return URL.create("postgresql+psycopg", username=env.get("POSTGRES_USER", "bobos"), password=password,
                      host=host, port=int(env.get("BOBOS_DB_PORT", "5432")),
                      database=env.get("POSTGRES_DB", "bobos")).render_as_string(hide_password=False)


def default_sandbox_image(backend: str) -> str:
    # The agno backend needs the patched image (target `agno`), which is not published.
    return f"bobos-sandbox:{__version__}-agno" if backend == "agno" else f"{SANDBOX_REPOSITORY}:{__version__}"


@dataclass
class Settings:
    database_url: str
    api_token: str
    vault_key: str
    sandbox_image: str
    checkpoint_dir: str
    # The stack name, from which every engine resource the server creates derives (`<project>-sbx...`).
    project: str = "bobos"
    # The container engine CLI the server drives: podman, podman-remote or docker. None: detect.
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
    # Where the API listens.
    bind: str = "127.0.0.1"
    port: int = 7700
    # Allow a sandbox image whose version label differs from the server version.
    allow_version_mismatch: bool = False
    # IPv4 addresses or CIDRs no sandbox may reach, in every network mode (BOBOS_EGRESS_BLOCK).
    egress_block: tuple[str, ...] = ()
    # Size of the /tmp tmpfs of a turn container (BOBOS_SANDBOX_TMP_SIZE).
    sandbox_tmp_size: str = "1g"
    # Registry hosts an environment's `image:` may come from; empty: any (BOBOS_ENV_REGISTRIES).
    env_registries: tuple[str, ...] = ()
    # Allow URL and VCS package forms in an environment's packages (BOBOS_ENV_ALLOW_URL_PACKAGES).
    env_allow_url_packages: bool = False
    # Live sandboxes (running turns) at most; a turn beyond it is refused with HTTP 429.
    max_sandboxes: int = 8
    # Tests only: repository hosts (`host:port`) that the git proxy talks to in plain HTTP
    # (BOBOS_TEST_INSECURE_GIT, comma-separated).
    test_insecure_git: tuple[str, ...] = ()
    # How often the server looks for scheduled deployments that are due (BOBOS_DEPLOYMENT_POLL_SECONDS).
    deployment_poll_seconds: float = 15.0

    @property
    def sandbox_prefix(self) -> str:
        return f"{self.project}-sbx"

    @property
    def env_image_repo(self) -> str:
        return f"{self.project}-env"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, need_secrets: bool = True) -> "Settings":
        """Read and check every setting. Raises ConfigError that lists all problems at once.

        `need_secrets=False` is for `bobos-admin` commands that do not need the token or the vault key.
        """
        env = os.environ if env is None else env
        problems: list[str] = []
        url = database_url(env, problems)
        token = secret(env, "BOBOS_API_TOKEN", problems)
        key = secret(env, "BOBOS_VAULT_KEY", problems)
        if need_secrets:
            if not token:
                problems.append("BOBOS_API_TOKEN (or BOBOS_API_TOKEN_FILE) is not set; create one with "
                                "`bobos-admin token create`")
            if not key:
                problems.append("BOBOS_VAULT_KEY (or BOBOS_VAULT_KEY_FILE) is not set; create one with "
                                "`bobos-admin vault create-key`")
        if key:
            from cryptography.fernet import Fernet

            try:
                Fernet(key.encode())
            except (ValueError, TypeError):
                problems.append("BOBOS_VAULT_KEY is not a valid key (32 url-safe base64 bytes); "
                                "create one with `bobos-admin vault create-key`")
        backend = env.get("BOBOS_SANDBOX_BACKEND") or "native"
        if backend not in ("native", "agno"):
            problems.append(f"BOBOS_SANDBOX_BACKEND must be native or agno, not {backend!r}")
        port_text = env.get("BOBOS_PORT") or "7700"
        port = int(port_text) if port_text.isdigit() and 0 < int(port_text) < 65536 else 0
        if not port:
            problems.append(f"BOBOS_PORT must be a port number, not {port_text!r}")
        project = env.get("BOBOS_PROJECT") or env.get("COMPOSE_PROJECT_NAME") or "bobos"
        block = _list(env.get("BOBOS_EGRESS_BLOCK"))
        for entry in block:
            try:
                if ipaddress.ip_network(entry, strict=False).version != 4:
                    raise ValueError
            except ValueError:
                problems.append(f"BOBOS_EGRESS_BLOCK: {entry!r} is not an IPv4 address or CIDR")
        tmp_size = env.get("BOBOS_SANDBOX_TMP_SIZE") or "1g"
        if not re.fullmatch(r"[0-9]+[kmg]?", tmp_size):
            problems.append(f"BOBOS_SANDBOX_TMP_SIZE must be a size such as 512m or 1g, not {tmp_size!r}")
        sandboxes_text = env.get("BOBOS_MAX_SANDBOXES") or "8"
        max_sandboxes = int(sandboxes_text) if sandboxes_text.isdigit() and int(sandboxes_text) > 0 else 0
        if not max_sandboxes:
            problems.append(f"BOBOS_MAX_SANDBOXES must be a positive number, not {sandboxes_text!r}")
        poll_text = env.get("BOBOS_DEPLOYMENT_POLL_SECONDS") or "15"
        try:
            poll = float(poll_text)
        except ValueError:
            poll = 0.0
        if not 0 < poll <= 3600:
            problems.append(f"BOBOS_DEPLOYMENT_POLL_SECONDS must be a number of seconds from 0 to 3600, not {poll_text!r}")
        if problems:
            raise ConfigError("Bob OS cannot start. Fix these settings:\n" + "\n".join(f"  - {p}" for p in problems))
        return cls(
            database_url=url or "",
            api_token=token or "",
            vault_key=key or "",
            sandbox_image=env.get("BOBOS_SANDBOX_IMAGE") or default_sandbox_image(backend),
            sandbox_backend=backend,
            checkpoint_dir=env.get("BOBOS_CHECKPOINT_DIR", "/var/lib/bobos/checkpoints"),
            project=project,
            engine=env.get("BOBOS_ENGINE") or None,
            runner=env.get("BOBOS_RUNNER", "sandbox"),
            fake_bob=_bool(env.get("BOBOS_FAKE_BOB")),
            console_dir=env.get("BOBOS_CONSOLE_DIR") or None,
            bind=env.get("BOBOS_BIND") or env.get("BOBOS_HOST") or "127.0.0.1",
            port=port,
            allow_version_mismatch=_bool(env.get("BOBOS_ALLOW_VERSION_MISMATCH")),
            egress_block=tuple(block),
            sandbox_tmp_size=tmp_size,
            env_registries=tuple(_list(env.get("BOBOS_ENV_REGISTRIES"))),
            env_allow_url_packages=_bool(env.get("BOBOS_ENV_ALLOW_URL_PACKAGES")),
            max_sandboxes=max_sandboxes,
            test_insecure_git=tuple(_list(env.get("BOBOS_TEST_INSECURE_GIT"))),
            deployment_poll_seconds=poll,
        )
