"""`SandboxManager`: the containers, volumes and networks of native sandboxes.

The manager drives the engine through its CLI (`podman`, `podman-remote` or
`docker`), like Agno's sandbox and the Bob OS server do. Inside the server
container, where only the engine socket is mounted, the same CLI talks to the
socket: `docker` reads `DOCKER_HOST`, and for `podman` the manager adds
`--remote` and sets `CONTAINER_HOST` from `DOCKER_HOST`. The engine's HTTP API was
not used because a turn needs a bidirectional stdin/stdout stream, which the CLI
gives with `run -i` and the API only gives through a hijacked attach connection.

Resources, all labelled `io.bobos.sandbox=<prefix>` and `io.bobos.session=<session>`:

| Resource | Name | Lifetime |
|---|---|---|
| Volume | `<prefix>-<session>-work`, mounted at `/workspace` | the session (removed by `archive`) |
| Volume | `<prefix>-<session>-home`, mounted at the home folder | the session (removed by `archive`) |
| Network | `<prefix>-<session>-<n>-net` (network mode `isolated`) | one turn |
| Container | `<prefix>-<session>-<n>` | one turn (`--rm`) |

Network isolation (mode `isolated`, the default) gives every turn its own bridge
network, so no two sandboxes share a network:

- Podman: `--opt isolate=strict`. Netavark then drops traffic between this network
  and every other network, isolated or not, so a sandbox cannot reach other
  sandboxes or the server and Postgres on the `bobos` network. Internet access works.
- Docker: Docker already drops traffic between different bridge networks; the
  option `com.docker.network.bridge.enable_icc=false` is set as well.

The host itself stays reachable through the gateway name (`host.containers.internal`
on Podman, `host.docker.internal` on Docker Desktop), including ports the host
publishes on 127.0.0.1. See `README.md` for what was verified.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from bobos_sandbox import protocol

LABEL_SANDBOX = "io.bobos.sandbox"
LABEL_SESSION = "io.bobos.session"
LABEL_TURN = "io.bobos.turn"
LABEL_STARTED = "io.bobos.started"
LABEL_HOST = "io.bobos.host"
WORKSPACE = "/workspace"
DEFAULT_HOME = "/home/bob"
DEFAULT_USER = "1000:1000"
NETWORK_MODES = ("isolated", "none")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Set by the manager for every container; callers cannot override them.
_RESERVED_ENV = ("HOME", "BOBOS_WORKSPACE")


class EngineError(RuntimeError):
    """An engine command failed."""


def detect_engine(binary: Optional[str] = None) -> str:
    """The engine CLI: the argument, `$BOBOS_ENGINE`, then `podman`, `podman-remote`, `docker` on PATH."""
    for candidate in (binary, os.environ.get("BOBOS_ENGINE"), "podman", "podman-remote", "docker"):
        if candidate and shutil.which(candidate):
            return candidate
    raise EngineError("No container engine CLI found: install podman or docker, or set BOBOS_ENGINE")


def safe_name(value: str, limit: int = 40) -> str:
    """A name part for engine resources: the value itself when it is safe, else a cleaned form plus a hash."""
    if _NAME.match(value) and len(value) <= limit:
        return value
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "-", value).strip("-_.")[: limit - 9] or "s"
    return f"{cleaned}-{hashlib.sha256(value.encode()).hexdigest()[:8]}"


@dataclass
class Engine:
    """How to call the engine CLI, with the right environment for local or socket use."""

    binary: str
    podman: bool
    base_args: Tuple[str, ...] = ()
    env: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def detect(cls, binary: Optional[str] = None) -> "Engine":
        found = detect_engine(binary)
        name = os.path.basename(found)
        env = dict(os.environ)
        base: Tuple[str, ...] = ()
        is_podman = "podman" in name
        if is_podman and env.get("DOCKER_HOST") and not env.get("CONTAINER_HOST"):
            # In the server container: talk to the mounted socket.
            env["CONTAINER_HOST"] = env["DOCKER_HOST"]
            if name == "podman":
                base = ("--remote",)
        if not is_podman:
            # `docker` can be a shim for podman, as on the development Mac.
            try:
                out = subprocess.run([found, "version"], capture_output=True, text=True, timeout=30, env=env)
                is_podman = "podman" in (out.stdout + out.stderr).lower()
            except (OSError, subprocess.TimeoutExpired):
                pass
        return cls(binary=found, podman=is_podman, base_args=base, env=env)

    def command(self, *args: str) -> List[str]:
        return [self.binary, *self.base_args, *args]

    async def run(self, *args: str, timeout: float = 60, check: bool = True) -> Tuple[int, str, str]:
        process = await asyncio.create_subprocess_exec(
            *self.command(*args), env=self.env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise EngineError(f"{self.binary} {' '.join(args[:2])} timed out after {timeout:.0f} s") from None
        code = process.returncode or 0
        stdout, stderr = out.decode(errors="replace"), err.decode(errors="replace")
        if check and code != 0:
            raise EngineError(f"{self.binary} {' '.join(args[:2])} failed ({code}): {stderr.strip()[:800]}")
        return code, stdout, stderr


@dataclass
class TurnSpec:
    """Everything that defines one turn's container. `run_args` turns it into CLI arguments."""

    name: str
    image: str
    session: str
    turn: int
    work_volume: str
    home_volume: str
    env_names: List[str]
    labels: Dict[str, str]
    network: Optional[str]
    user: str = DEFAULT_USER
    home: str = DEFAULT_HOME
    cpus: Optional[float] = None
    memory_mb: Optional[int] = None
    pids_limit: Optional[int] = None
    command: Tuple[str, ...] = ("python", "-m", "bobos_sandbox.runner")

    def run_args(self) -> List[str]:
        """`run` arguments. Values of environment variables are not here: `-e NAME` reads them from the CLI's own environment."""
        args = ["run", "-i", "--rm", "--name", self.name, "--user", self.user, "--workdir", WORKSPACE, "--stop-timeout", "5"]
        args += ["--read-only", "--tmpfs", "/tmp:rw,mode=1777", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
        args += ["-v", f"{self.work_volume}:{WORKSPACE}", "-v", f"{self.home_volume}:{self.home}"]
        args += ["--network", self.network or "none"]
        if self.cpus:
            args += ["--cpus", str(self.cpus)]
        if self.memory_mb:
            args += ["--memory", f"{int(self.memory_mb)}m"]
        if self.pids_limit:
            args += ["--pids-limit", str(int(self.pids_limit))]
        for key, value in sorted(self.labels.items()):
            args += ["--label", f"{key}={value}"]
        # Not secret, and must not be set in the CLI's own environment (the CLI uses HOME).
        args += ["-e", f"HOME={self.home}", "-e", f"BOBOS_WORKSPACE={WORKSPACE}"]
        for name in self.env_names:
            args += ["-e", name]
        return [*args, self.image, *self.command]


class TurnProcess:
    """One running turn container: send messages to its runner and read the runner's messages."""

    def __init__(self, manager: "SandboxManager", spec: TurnSpec, process: asyncio.subprocess.Process, started: float) -> None:
        self.manager = manager
        self.spec = spec
        self.process = process
        self.started = started
        self.stderr_tail: List[str] = []
        self._stderr_task = asyncio.create_task(self._read_stderr())
        self._lock = asyncio.Lock()
        self.ready_at: Optional[float] = None

    @property
    def name(self) -> str:
        return self.spec.name

    async def _read_stderr(self) -> None:
        assert self.process.stderr is not None
        while True:
            line = await self.process.stderr.readline()
            if not line:
                return
            self.stderr_tail = (self.stderr_tail + [line.decode(errors="replace").rstrip()])[-60:]

    async def send(self, message: Dict[str, Any]) -> bool:
        """Write one message. False when the runner is gone."""
        stdin = self.process.stdin
        if stdin is None or stdin.is_closing():
            return False
        async with self._lock:
            try:
                stdin.write(protocol.encode(message))
                await stdin.drain()
                return True
            except (BrokenPipeError, ConnectionResetError, RuntimeError):
                return False

    async def receive(self) -> Optional[Dict[str, Any]]:
        """The runner's next message, or None at its end."""
        assert self.process.stdout is not None
        while True:
            line = await self.process.stdout.readline()
            if not line:
                return None
            try:
                message = protocol.decode(line, protocol.RUNNER_TYPES)
            except protocol.ProtocolError:
                # Engine messages (for example pull progress) are not protocol lines.
                self.stderr_tail = (self.stderr_tail + [line.decode(errors="replace").rstrip()])[-60:]
                continue
            if message["type"] == protocol.READY and self.ready_at is None:
                self.ready_at = time.monotonic()
            return message

    def close_stdin(self) -> None:
        if self.process.stdin is not None and not self.process.stdin.is_closing():
            self.process.stdin.close()

    async def wait(self, timeout: float) -> Optional[int]:
        try:
            return await asyncio.wait_for(self.process.wait(), timeout)
        except asyncio.TimeoutError:
            return None

    async def finish(self, timeout: float = 30) -> None:
        """End the container: close stdin, wait for the runner to exit, else remove it by force; then its network."""
        self.close_stdin()
        if await self.wait(timeout) is None:
            await self.manager.remove_container(self.name)
            if self.process.returncode is None:
                self.process.kill()
                await self.process.wait()
        else:
            # `run --rm` removes the container when it exits, but not when the CLI loses its connection.
            await self.manager.remove_container(self.name)
        self._stderr_task.cancel()
        if self.spec.network and self.manager.network_mode == "isolated":
            await self.manager.remove_network(self.spec.network)


class SandboxManager:
    """Volumes per session, one container (and network) per turn, cleanup and sweep.

    Args:
        prefix: First part of every resource name, for example `bobos-sbx`.
        engine: Engine CLI (`podman`, `podman-remote`, `docker`); see `detect_engine`.
        network: `isolated` (a strict network for each turn, the default), `none`
            (no network), or the name of an existing network to join as it is.
        user: The container user; must not be root.
        home: The home folder inside the container, where the home volume is mounted.
        cpus, memory_mb, pids_limit: Container limits.
        host_id: Label value naming this server process, for diagnostics.
    """

    def __init__(
        self,
        prefix: str = "bobos-sbx",
        *,
        engine: Optional[str] = None,
        network: str = "isolated",
        user: str = DEFAULT_USER,
        home: str = DEFAULT_HOME,
        cpus: Optional[float] = 2.0,
        memory_mb: Optional[int] = 2048,
        pids_limit: Optional[int] = 512,
        host_id: Optional[str] = None,
        _engine: Optional[Engine] = None,
    ) -> None:
        if not _NAME.match(prefix) or len(prefix) > 30:
            raise ValueError("prefix must be letters, digits, '-', '_' or '.', start with a letter or digit, at most 30 long")
        if not network or (network not in NETWORK_MODES and not _NAME.match(network)) or network == "host":
            raise ValueError("network must be 'isolated', 'none' or the name of an existing network")
        if user.split(":")[0] in ("0", "root", ""):
            raise ValueError("The sandbox user must not be root")
        self.prefix = prefix
        self._engine_binary = engine
        self._engine = _engine
        self.network_mode = network
        self.user = user
        self.home = home
        self.cpus = cpus
        self.memory_mb = memory_mb
        self.pids_limit = pids_limit
        self.host_id = host_id or f"{os.uname().nodename}:{os.getpid()}"
        self._volumes: set[str] = set()
        self._active: Dict[str, TurnProcess] = {}

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = Engine.detect(self._engine_binary)
        return self._engine

    # -------------------------------------------------------------- names

    def session_part(self, session_id: str) -> str:
        return safe_name(session_id)

    def volume_names(self, session_id: str) -> Tuple[str, str]:
        base = f"{self.prefix}-{self.session_part(session_id)}"
        return f"{base}-work", f"{base}-home"

    def container_name(self, session_id: str, turn: int) -> str:
        return f"{self.prefix}-{self.session_part(session_id)}-{int(turn)}"

    def network_name(self, session_id: str, turn: int) -> Optional[str]:
        if self.network_mode == "none":
            return None
        if self.network_mode == "isolated":
            return f"{self.container_name(session_id, turn)}-net"
        return self.network_mode

    def labels(self, session_id: str, turn: Optional[int] = None) -> Dict[str, str]:
        labels = {LABEL_SANDBOX: self.prefix, LABEL_SESSION: session_id}
        if turn is not None:
            labels.update({LABEL_TURN: str(int(turn)), LABEL_STARTED: str(int(time.time())), LABEL_HOST: self.host_id})
        return labels

    @staticmethod
    def _label_args(labels: Mapping[str, str]) -> List[str]:
        args: List[str] = []
        for key, value in sorted(labels.items()):
            args += ["--label", f"{key}={value}"]
        return args

    def network_create_args(self, name: str, session_id: str) -> List[str]:
        option = "isolate=strict" if self.engine.podman else "com.docker.network.bridge.enable_icc=false"
        return ["network", "create", "--driver", "bridge", "--opt", option, *self._label_args(self.labels(session_id)), name]

    def turn_spec(self, session_id: str, turn: int, image: str, env: Mapping[str, str]) -> TurnSpec:
        work, home = self.volume_names(session_id)
        names = []
        for key in env:
            if not _ENV_NAME.match(key):
                raise ValueError(f"Invalid environment variable name {key!r}")
            if key in _RESERVED_ENV:
                raise ValueError(f"{key} is set by the sandbox and cannot be passed")
            names.append(key)
        return TurnSpec(
            name=self.container_name(session_id, turn), image=image, session=session_id, turn=int(turn),
            work_volume=work, home_volume=home, env_names=sorted(names),
            labels=self.labels(session_id, turn), network=self.network_name(session_id, turn),
            user=self.user, home=self.home, cpus=self.cpus, memory_mb=self.memory_mb, pids_limit=self.pids_limit,
        )

    # ------------------------------------------------------------ volumes

    async def ensure_volumes(self, session_id: str) -> Tuple[str, str]:
        names = self.volume_names(session_id)
        for name in names:
            if name in self._volumes:
                continue
            code, _, err = await self.engine.run("volume", "create", *self._label_args(self.labels(session_id)), name, check=False)
            if code != 0 and "exist" not in err.lower():
                raise EngineError(f"Could not create volume {name}: {err.strip()[:500]}")
            self._volumes.add(name)
        return names

    # --------------------------------------------------------------- turn

    async def start_turn(self, session_id: str, turn: int, image: str, env: Mapping[str, str]) -> TurnProcess:
        """Create the session's volumes if needed, the turn's network, and start the turn's container."""
        spec = self.turn_spec(session_id, turn, image, env)
        started = time.monotonic()
        await self.ensure_volumes(session_id)
        # A container or network left with this name belongs to an earlier, lost attempt of this turn.
        await self.remove_container(spec.name)
        if spec.network and self.network_mode == "isolated":
            await self.remove_network(spec.network)
            await self.engine.run(*self.network_create_args(spec.network, session_id))
        process_env = {**self.engine.env, **{k: str(v) for k, v in env.items()}}
        process = await asyncio.create_subprocess_exec(
            *self.engine.command(*spec.run_args()), env=process_env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=protocol.MAX_LINE_BYTES,
        )
        handle = TurnProcess(self, spec, process, started)
        self._active[spec.name] = handle
        return handle

    def forget(self, handle: TurnProcess) -> None:
        self._active.pop(handle.name, None)

    # ------------------------------------------------------------ cleanup

    async def remove_container(self, name: str) -> None:
        await self.engine.run("rm", "-f", name, check=False, timeout=60)

    async def remove_network(self, name: str) -> None:
        await self.engine.run("network", "rm", name, check=False, timeout=60)

    async def _list(self, kind: str, filters: Iterable[str]) -> List[str]:
        args = ["ps", "-a"] if kind == "container" else [kind, "ls"]
        for item in filters:
            args += ["--filter", item]
        args += ["--format", "{{.Names}}" if kind == "container" else "{{.Name}}"]
        _, out, _ = await self.engine.run(*args, timeout=60)
        return [line.strip() for line in out.splitlines() if line.strip()]

    async def containers(self, session_id: Optional[str] = None) -> List[str]:
        filters = [f"label={LABEL_SANDBOX}={self.prefix}"]
        if session_id is not None:
            filters.append(f"label={LABEL_SESSION}={session_id}")
        return await self._list("container", filters)

    async def volumes(self, session_id: Optional[str] = None) -> List[str]:
        filters = [f"label={LABEL_SANDBOX}={self.prefix}"]
        if session_id is not None:
            filters.append(f"label={LABEL_SESSION}={session_id}")
        return await self._list("volume", filters)

    async def networks(self, session_id: Optional[str] = None) -> List[str]:
        filters = [f"label={LABEL_SANDBOX}={self.prefix}"]
        if session_id is not None:
            filters.append(f"label={LABEL_SESSION}={session_id}")
        return await self._list("network", filters)

    async def archive(self, session_id: str) -> Dict[str, List[str]]:
        """Remove everything of a session: containers, its networks and both volumes. Returns what was removed."""
        containers = await self.containers(session_id)
        for name in containers:
            await self.remove_container(name)
        networks = await self.networks(session_id)
        for name in networks:
            await self.remove_network(name)
        volumes = sorted(set(await self.volumes(session_id)) | set(self.volume_names(session_id)))
        removed = []
        for name in volumes:
            code, _, _ = await self.engine.run("volume", "rm", "-f", name, check=False)
            if code == 0:
                removed.append(name)
            self._volumes.discard(name)
        return {"containers": containers, "networks": networks, "volumes": removed}

    async def sweep(self, keep: Sequence[str] = ()) -> Dict[str, List[str]]:
        """Remove this prefix's turn containers and turn networks that no live turn of this process owns.

        Call it when the server starts (no turn of a dead process is still useful) or on a timer.
        Session volumes are kept: they hold the sessions.
        """
        keep_set = set(keep) | set(self._active)
        removed_containers = []
        for name in await self.containers():
            if name not in keep_set:
                await self.remove_container(name)
                removed_containers.append(name)
        removed_networks = []
        if self.network_mode == "isolated":
            for name in await self.networks():
                if name.removesuffix("-net") not in keep_set:
                    await self.remove_network(name)
                    removed_networks.append(name)
        return {"containers": removed_containers, "networks": removed_networks}
