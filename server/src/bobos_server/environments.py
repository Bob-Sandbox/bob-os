"""Environments: the recipe for a session's sandbox (image, variables, secrets, network)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shlex
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from bobos_server import db, engine as eng
from bobos_server.config import Settings
from bobos_server.errors import ApiError, not_found
from bobos_server.projects import DEFAULT as DEFAULT_PROJECT

log = logging.getLogger("bobos.environments")

# Every pattern ends with \Z, not $: `$` also matches before a trailing newline.
NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\Z")
KEYS = ("name", "description", "image", "packages", "env", "secrets", "network")
PACKAGE_KEYS = ("apt", "pip", "npm")
NETWORK_KEYS = ("mode", "allow")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
# Variables that switch the runtime, the sandbox or the dynamic loader; an environment may not set them.
RESERVED_ENV = re.compile(r"^(BOBOS_.*|LD_.*|BOB_API_KEY)\Z")
SECRET = re.compile(r"^[A-Z][A-Z0-9_]*\Z")
# Package names and version specs. Each one is also shell-quoted in the Containerfile, so
# characters such as < > * reach apt, pip and npm as part of the argument.
PACKAGE = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9@._+:/=<>~^!*-]{0,199}\Z")
# An image reference: [registry[:port]/]path[:tag][@digest], no whitespace or control characters.
IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(:[0-9]+)?(/[A-Za-z0-9._-]+)*(:[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?"
                   r"(@sha256:[0-9a-f]{64})?\Z")
# A network.allow entry: a host name or IPv4 CIDR, with an optional TCP port.
ALLOW = re.compile(r"^[A-Za-z0-9._/-]{1,253}(:[0-9]{1,5})?\Z")
# Limits of an environment image build (flags that both podman and docker build accept).
BUILD_LIMITS = ("--memory", "2g", "--cpu-period", "100000", "--cpu-quota", "200000")
RESTRICTED_WARNING = (
    "network.mode 'restricted' is stored but not enforced by the agno sandbox backend: the sandbox can reach any host"
)
RESTRICTED_NATIVE_NOTE = (
    "network.mode 'restricted': allowed hosts are resolved to IP addresses when each turn starts, and DNS "
    "queries stay open; Bob OS adds Bob's own service hosts to the list (only the git proxy reaches the repository host)"
)
# The hosts Bob Shell 2.1.0 needs, added to every restricted allow list. Found by reading the
# @ibm/bob bundle in the sandbox image: the gateway default `https://api.us-east.bob.ibm.com`
# (inference, admin and metrics, overridable with BOB_GATEWAY_URL), the web and login host
# `https://bob.ibm.com` (overridable with BOB_WEB_LOGIN_URL), and the IAM hosts its API-key
# token exchange uses. A paid turn in a restricted environment confirmed they are enough.
BOB_HOSTS = ("api.us-east.bob.ibm.com", "bob.ibm.com", "iam.platform.saas.ibm.com", "iam.cloud.ibm.com")


def sandbox_network(spec: dict[str, Any], env: dict[str, str]) -> Any:
    """The native sandbox network for a session in this environment.

    The repository host is not added: only the turn's git proxy reaches it (bobos_sandbox.egress)."""
    from urllib.parse import urlparse

    network = spec.get("network") or {}
    if network.get("mode") != "restricted":
        return "isolated"
    allow = list(network.get("allow") or [])
    # Bob's hosts: HTTPS only (or the URL's own port).
    extra = [f"{host}:443" for host in BOB_HOSTS]
    for url in (env.get("BOB_GATEWAY_URL"), env.get("BOB_WEB_LOGIN_URL")):
        parsed = urlparse(url) if url else None
        if parsed and parsed.hostname:
            extra.append(f"{parsed.hostname}:{parsed.port or (80 if parsed.scheme == 'http' else 443)}")
    return {"mode": "restricted", "allow": list(dict.fromkeys(allow + extra))}


def url_package(kind: str, item: str) -> bool:
    """Whether a package entry fetches from a URL, a VCS or a path instead of the package index."""
    if "://" in item or item.startswith(("git+", "git:", "file:")):
        return True
    if kind == "pip":
        return ":" in item or "/" in item
    if kind == "npm":
        # `@scope/name[@version]` is a package; `user/repo`, `github:user/repo` and `x@file:..` are not.
        name = item[1:] if item.startswith("@") else item
        return ":" in item or name.count("/") > (1 if item.startswith("@") else 0)
    return False


def registry(image: str) -> str:
    """The registry host of an image reference (docker.io when it names none)."""
    first, sep, _ = image.partition("/")
    return first if sep and ("." in first or ":" in first or first == "localhost") else "docker.io"
DEFAULT = "default"


def _invalid(message: str, code: str = "invalid_environment") -> ApiError:
    return ApiError(422, code, message)


def normalize(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _invalid("The environment must be an object")
    unknown = [k for k in body if k not in KEYS]
    if unknown:
        raise _invalid(f"unknown environment key: {unknown[0]!r}", "unknown_key")
    name = body.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        raise _invalid("name is required: lowercase letters, digits and dashes")
    description = body.get("description") or ""
    if not isinstance(description, str):
        raise _invalid("description must be a string")
    image = body.get("image")
    if image is not None and (not isinstance(image, str) or len(image) > 255 or not IMAGE.match(image)):
        raise _invalid("image must be an image reference such as registry/name:tag")
    if image is not None and name == DEFAULT:
        raise _invalid("The default environment always uses the server's sandbox image")
    packages = body.get("packages") or {}
    if not isinstance(packages, dict):
        raise _invalid("packages must be an object with apt, pip and npm lists")
    bad = [k for k in packages if k not in PACKAGE_KEYS]
    if bad:
        raise _invalid(f"unknown environment key: 'packages.{bad[0]}'", "unknown_key")
    clean_packages: dict[str, list[str]] = {}
    for kind in PACKAGE_KEYS:
        items = packages.get(kind) or []
        if not isinstance(items, list) or not all(isinstance(p, str) and PACKAGE.match(p) for p in items):
            raise _invalid(f"packages.{kind} must be a list of package names")
        if items:
            clean_packages[kind] = list(dict.fromkeys(items))
    env = body.get("env") or {}
    if not isinstance(env, dict) or not all(isinstance(k, str) and ENV_NAME.match(k) and isinstance(v, str) for k, v in env.items()):
        raise _invalid("env must be an object of NAME -> string")
    reserved = [k for k in env if RESERVED_ENV.match(k)]
    if reserved:
        raise _invalid(f"env may not set {reserved[0]}: names that start with BOBOS_ or LD_, and BOB_API_KEY, "
                       "are reserved")
    secrets = body.get("secrets") or []
    if not isinstance(secrets, list) or not all(isinstance(s, str) and SECRET.match(s) for s in secrets):
        raise _invalid("secrets must be a list of names matching [A-Z][A-Z0-9_]*")
    network = body.get("network") or {}
    if not isinstance(network, dict):
        raise _invalid("network must be an object")
    bad = [k for k in network if k not in NETWORK_KEYS]
    if bad:
        raise _invalid(f"unknown environment key: 'network.{bad[0]}'", "unknown_key")
    mode = network.get("mode", "open")
    if mode not in ("open", "restricted"):
        raise _invalid("network.mode must be 'open' or 'restricted'")
    allow = network.get("allow") or []
    if not isinstance(allow, list) or not all(isinstance(h, str) and h for h in allow):
        raise _invalid("network.allow must be a list of host names")
    for entry in allow:
        port = entry.rpartition(":")[2] if ":" in entry else "443"
        if not ALLOW.match(entry) or not 0 < int(port) < 65536:
            raise _invalid(f"network: Invalid allow entry {entry!r}: use host, host:port, a CIDR or cidr:port")
    return {
        "name": name,
        "description": description,
        "image": image,
        "packages": clean_packages,
        "env": dict(sorted(env.items())),
        "secrets": list(dict.fromkeys(secrets)),
        "network": {"mode": mode, "allow": allow},
    }


def containerfile(base: str, packages: dict[str, list[str]]) -> str:
    if not IMAGE.match(base):
        raise ValueError(f"not an image reference: {base!r}")

    def args(items: list[str]) -> str:
        for item in items:
            if not PACKAGE.match(item):
                raise ValueError(f"not a package name: {item!r}")
        return " ".join(shlex.quote(item) for item in items)

    lines = [f"FROM {base}", "USER root"]
    if packages.get("apt"):
        lines.append(
            "RUN apt-get update && apt-get install -y --no-install-recommends "
            + args(packages["apt"]) + " && rm -rf /var/lib/apt/lists/*"
        )
    if packages.get("pip"):
        lines.append("RUN pip install --no-cache-dir " + args(packages["pip"]))
    if packages.get("npm"):
        lines.append("RUN npm install -g " + args(packages["npm"]) + " && npm cache clean --force")
    # A package may bring setuid or setgid files (sudo, for example); the sandbox gets none.
    lines.append("RUN find / -xdev -type f -perm /6000 -exec chmod a-s {} +")
    # Agno's sandbox runs every container as 1000:1000 anyway.
    lines.append("USER 1000:1000")
    return "\n".join(lines) + "\n"


def _hash(spec: dict[str, Any], base: str) -> str:
    return hashlib.sha256(json.dumps({"spec": spec, "base": base}, sort_keys=True).encode()).hexdigest()


class EnvironmentStore:
    def __init__(self, engine: Engine, settings: Settings, engine_binary: str) -> None:
        self.engine = engine
        self.settings = settings
        self.binary = engine_binary
        self._builds: dict[str, asyncio.Task] = {}

    def _row(self, project: str, name: str) -> dict | None:
        e = db.environments
        with self.engine.connect() as conn:
            row = conn.execute(select(e).where(e.c.project == project, e.c.name == name)).mappings().first()
            return dict(row) if row else None

    def _base(self, spec: dict[str, Any]) -> str:
        return spec.get("image") or self.settings.sandbox_image

    def _target_image(self, project: str, spec: dict[str, Any], spec_hash: str) -> str:
        if not spec.get("packages"):
            return self._base(spec)
        name = spec["name"] if project == DEFAULT_PROJECT else f"{project}-{spec['name']}"
        return f"{self.settings.env_image_repo}-{name}:{spec_hash[:12]}"

    def ensure_default(self, project: str, conn: Any = None) -> None:
        """The default environment of a project always exists and follows BOBOS_SANDBOX_IMAGE.
        `conn`: write in that transaction (a new project's)."""
        row = self._row(project, DEFAULT)
        if row is None:
            spec = normalize({"name": DEFAULT, "description": "The base sandbox image, unchanged"})
            self._write(project, spec, _hash(spec, self.settings.sandbox_image), self.settings.sandbox_image,
                        "ready", None, [], conn)
        elif not row["spec"].get("packages") and row["image"] != self.settings.sandbox_image:
            e = db.environments
            with self.engine.begin() as conn:
                conn.execute(update(e).where(e.c.project == project, e.c.name == DEFAULT).values(
                    image=self.settings.sandbox_image, spec_hash=_hash(row["spec"], self.settings.sandbox_image),
                    archived=False, updated_at=db.now()))

    def _write(self, project, spec, spec_hash, image, status, build_log, warnings, conn: Any = None) -> None:
        now = db.now()
        values = dict(project=project, name=spec["name"], spec=spec, spec_hash=spec_hash, image=image, status=status,
                      build_log=build_log, warnings=warnings, archived=False, created_at=now, updated_at=now)
        stmt = insert(db.environments).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["project", "name"],
            set_={k: stmt.excluded[k] for k in values if k not in ("project", "name", "created_at")},
        )
        if conn is not None:
            conn.execute(stmt)
            return
        with self.engine.begin() as conn:
            conn.execute(stmt)

    def _set_status(self, project: str, name: str, spec_hash: str, status: str, build_log: str | None) -> None:
        e = db.environments
        with self.engine.begin() as conn:
            conn.execute(update(e)
                         .where(e.c.project == project, e.c.name == name, e.c.spec_hash == spec_hash)
                         .values(status=status, build_log=build_log, updated_at=db.now()))

    def public(self, row: dict) -> dict[str, Any]:
        spec = row["spec"]
        result = {**spec, "image": row["image"], "base_image": self._base(spec), "status": row["status"],
                  "warnings": row.get("warnings") or [], "archived": row["archived"],
                  "created_at": db.iso(row["created_at"]), "updated_at": db.iso(row["updated_at"])}
        if row["status"] == "failed":
            result["build_log"] = row.get("build_log") or ""
        return result

    def _check_sources(self, spec: dict[str, Any]) -> None:
        """The operator's rules for what an environment may pull: registries and package forms."""
        allowed = self.settings.env_registries
        image = spec.get("image")
        if image and allowed:
            host = registry(image)
            if host not in allowed and host.split(":")[0] not in allowed:
                raise _invalid(f"image: the registry {host} is not allowed here (BOBOS_ENV_REGISTRIES: "
                               f"{', '.join(allowed)})", "registry_not_allowed")
        if not self.settings.env_allow_url_packages:
            for kind, items in spec.get("packages", {}).items():
                for item in items:
                    if url_package(kind, item):
                        raise _invalid(f"packages.{kind}: {item!r} installs from a URL, a repository or a path; "
                                       "only index packages are allowed unless the server sets "
                                       "BOBOS_ENV_ALLOW_URL_PACKAGES=1", "url_package_not_allowed")

    async def apply(self, project: str, body: Any, dry_run: bool = False) -> dict[str, Any]:
        spec = normalize(body)
        self._check_sources(spec)
        base = self._base(spec)
        spec_hash = _hash(spec, base)
        current = await db.off_loop(self._row, project, spec["name"])
        warnings = []
        if spec["network"]["mode"] == "restricted":
            if self.settings.sandbox_backend == "native":
                try:
                    from bobos_sandbox.manager import parse_network  # type: ignore

                    parse_network({"mode": "restricted", "allow": spec["network"]["allow"] or list(BOB_HOSTS)})
                except ValueError as error:
                    raise _invalid(f"network: {error}") from error
                warnings = [RESTRICTED_NATIVE_NOTE]
            else:
                warnings = [RESTRICTED_WARNING]
        image = self._target_image(project, spec, spec_hash)
        build_lost = (current is not None and current["status"] == "building"
                      and not self._build_live(project, spec["name"]))
        if (current is not None and current["spec_hash"] == spec_hash and not current["archived"]
                and current["status"] != "failed" and not build_lost):
            return {"name": spec["name"], "action": "unchanged", "changes": [], "image": current["image"],
                    "status": current["status"], "warnings": warnings}
        before = current["spec"] if current else {}
        changes = [k for k in KEYS if k != "name" and before.get(k) != spec.get(k)] if current else [
            k for k in KEYS if k != "name" and spec.get(k) and spec.get(k) != {"mode": "open", "allow": []}]
        if current is not None and not changes:
            changes = ["archived"] if current["archived"] else ["image"]
        action = "update" if current is not None else "create"
        status = "building" if spec["packages"] else "ready"
        if dry_run:
            return {"name": spec["name"], "action": action, "changes": changes, "image": image,
                    "status": current["status"] if current else status, "warnings": warnings, "dry_run": True}
        if spec["packages"] and await eng.image_exists(self.binary, image):
            status = "ready"
        await db.off_loop(self._write, project, spec, spec_hash, image, status, None, warnings)
        if status == "building":
            self._start_build(project, spec, spec_hash, base, image)
        return {"name": spec["name"], "action": action, "changes": changes, "image": image,
                "status": status, "warnings": warnings}

    def _build_live(self, project: str, name: str) -> bool:
        task = self._builds.get((project, name))
        return task is not None and not task.done()

    def _start_build(self, project, spec, spec_hash, base, image, fresh: bool = False) -> None:
        previous = self._builds.get((project, spec["name"]))
        if previous is not None and not previous.done():
            previous.cancel()
        self._builds[(project, spec["name"])] = asyncio.create_task(
            self._build(project, spec, spec_hash, base, image, fresh))

    async def _build(self, project, spec, spec_hash, base, image, fresh: bool = False) -> None:
        log.info("building environment %s as %s%s", spec["name"], image, " (no cache)" if fresh else "")
        try:
            # The context holds only the generated Containerfile: the build needs the base image
            # (pulled when missing), not the Bob OS sources.
            with tempfile.TemporaryDirectory(prefix="bobos-env-") as context:
                Path(context, "Containerfile").write_text(containerfile(base, spec["packages"]))
                code, output = await eng.run(self.binary, "build", *BUILD_LIMITS, *(["--no-cache"] if fresh else []),
                                             "-t", image,
                                             "-f", str(Path(context, "Containerfile")), context, timeout=1800)
        except asyncio.CancelledError:
            raise  # superseded by a newer apply, which owns the row now
        except Exception as error:  # a build that cannot even run must not stay `building`
            log.exception("environment %s build failed", spec["name"])
            code, output = 1, f"The build could not run: {type(error).__name__}: {error}"
        tail = output[-64 * 1024:]
        status = "ready" if code == 0 else "failed"
        log.info("environment %s build %s", spec["name"], status)
        await db.off_loop(self._set_status, project, spec["name"], spec_hash, status, tail)

    async def rebuild(self, project: str, name: str) -> dict[str, Any]:
        """Build the environment image again without the build cache, so packages are fetched anew."""
        row = await db.off_loop(self._row, project, name)
        if row is None:
            raise not_found("Environment", name)
        if row["archived"]:
            raise ApiError(409, "environment_archived", f"Environment {name!r} is archived")
        spec = row["spec"]
        if not spec.get("packages"):
            raise ApiError(409, "nothing_to_build",
                           f"Environment {name!r} has no packages: it uses the image {row['image']} as it is")
        self._check_sources(spec)
        await db.off_loop(self._set_status, project, name, row["spec_hash"], "building", None)
        self._start_build(project, spec, row["spec_hash"], self._base(spec), row["image"], fresh=True)
        return await db.off_loop(self.get, project, name)

    async def resume_builds(self) -> None:
        """A build that a restart cut off starts again, in every project."""
        with self.engine.connect() as conn:
            rows = conn.execute(select(db.environments).where(db.environments.c.status == "building")).mappings().all()
        for row in rows:
            spec = row["spec"]
            self._start_build(row["project"], spec, row["spec_hash"], self._base(spec), row["image"])

    async def wait_builds(self) -> None:
        for task in list(self._builds.values()):
            if not task.done():
                await asyncio.wait({task}, timeout=1800)

    def list(self, project: str) -> list[dict[str, Any]]:
        e = db.environments
        with self.engine.connect() as conn:
            rows = conn.execute(select(e).where(e.c.project == project).order_by(e.c.name)).mappings().all()
        return [self.public(dict(r)) for r in rows]

    def get(self, project: str, name: str) -> dict[str, Any]:
        row = self._row(project, name)
        if row is None:
            raise not_found("Environment", name)
        return self.public(row)

    def record(self, project: str, name: str) -> dict[str, Any]:
        """The stored environment a new session uses; it must be ready and not archived."""
        row = self._row(project, name)
        if row is None:
            raise not_found("Environment", name)
        if row["archived"]:
            raise ApiError(409, "environment_archived", f"Environment {name!r} is archived")
        if row["status"] != "ready":
            raise ApiError(409, "environment_not_ready", f"Environment {name!r} is {row['status']}")
        return row

    def archive(self, project: str, name: str) -> dict[str, Any]:
        if name == DEFAULT:
            raise ApiError(409, "default_environment", "The default environment cannot be archived")
        if self._row(project, name) is None:
            raise not_found("Environment", name)
        e = db.environments
        with self.engine.begin() as conn:
            conn.execute(update(e).where(e.c.project == project, e.c.name == name)
                         .values(archived=True, updated_at=db.now()))
        return self.get(project, name)
