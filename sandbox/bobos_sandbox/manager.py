"""`SandboxManager`: the containers, volumes and networks of native sandboxes.

The manager drives the engine through its CLI (`podman`, `podman-remote` or
`docker`), like Agno's sandbox and the Bob OS server do. Inside the server
container, where only the engine socket is mounted, the same CLI talks to the
socket: `docker` reads `DOCKER_HOST`, and for `podman` the manager adds
`--remote` and sets `CONTAINER_HOST` from `DOCKER_HOST`. The engine's HTTP API was
not used because a turn needs a bidirectional stdin/stdout stream, which the CLI
gives with `run -i` and the API only gives through a hijacked attach connection.

Resources, all labelled `io.bobos.sandbox=<prefix>`. The containers and volumes of a session
started with `project=` also carry `io.bobos.project=<project>`:

| Resource | Name | Lifetime |
|---|---|---|
| Volume | `<prefix>-<session>-work`, mounted at `/workspace` | the session (removed by `archive`) |
| Volume | `<prefix>-<session>-home`, mounted at the home folder | the session (removed by `archive`) |
| Network | `<prefix>-net`, a plain bridge shared by all sandboxes of the prefix | kept |
| Container | `<prefix>-<session>-<n>-infra` | one turn: holds the turn's firewalled network namespace |
| Container | `<prefix>-<session>-<n>-egress` | seconds: sets the firewall in the infra namespace, then exits |
| Container | `<prefix>-<session>-<n>-git` | one turn: the git proxy (`bobos_sandbox.gitproxy`), in the infra network namespace |
| Container | `<prefix>-<session>-<n>` | one turn (`--rm`): the runner and Bob, in the infra namespace |
| Container | `<prefix>-<session>-fork` | one fork (`--rm`): copies another session's volumes to this session's (`bobos_sandbox.fork`) |

The `network` setting:

| Value | Meaning |
|---|---|
| `isolated` (default; `open` is the same) | The internet, nothing private: not other sandboxes, not the server or Postgres, not the host. |
| `{"mode": "restricted", "allow": [host or public CIDR, ...]}` | Only the allowed hosts (resolved when the turn starts) and DNS. |
| `none` | No network at all. |
| any other name | Join that existing network as it is, with no firewall (trusted setups and tests). |

Isolation is not left to the engine's network options. On Podman (netavark 1.12), tearing
down any isolated network deletes the global `FORWARD -j NETAVARK_ISOLATION_1` jump, which
switches isolation off for every network on the machine. Instead every turn gets its own
network namespace with nftables rules (`bobos_sandbox.egress`), in this order:

1. The infra container starts on the shared network. It has no volumes and no secrets, runs
   as nobody, and only waits; it owns the namespace.
2. The egress helper (`NET_ADMIN`, no volumes, no secrets) joins that namespace and sets the rules.
   Both helpers run from the server's own sandbox image (`helper_image`), never from an
   environment's image, so no environment build step runs with `NET_ADMIN`.
3. For a session with a repository (`start_turn(git=...)`), the git proxy starts in the infra
   network namespace (not its process namespace), as uid 64000, with the git token in its env
   file, and listens on 127.0.0.1:7801 before the turn container exists. The firewall lets only
   that uid reach the git host. The turn container gets `BOBOS_GIT_PROXY` and never the token.
   In network modes `none` and named there is no firewall and no proxy: the runtime's git then
   goes to the git host directly, without credentials (with `none`, not at all).
4. Only then the turn container starts, joining the infra container's network and process
   namespaces. It is born behind the firewall: nothing that reads the session volumes, and
   no secret, exists before the rules do. The runner starts as `python -I` from `/`, so
   nothing on the volumes is imported, and checks the rules again before Bob starts.

The infra container exits by itself when the turn container's processes are gone. See `README.md` for what was verified.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from bobos_sandbox import gitproxy, protocol

LABEL_SANDBOX = "io.bobos.sandbox"
LABEL_SESSION = "io.bobos.session"
LABEL_TURN = "io.bobos.turn"
LABEL_STARTED = "io.bobos.started"
LABEL_HOST = "io.bobos.host"
LABEL_ROLE = "io.bobos.role"
LABEL_PROJECT = "io.bobos.project"
WORKSPACE = "/workspace"
DEFAULT_HOME = "/home/bob"
DEFAULT_USER = "1000:1000"
NETWORK_MODES = ("isolated", "open", "restricted", "none")
FIREWALLED = ("isolated", "restricted")
READY_TIMEOUT = 120.0
# How long `remove_container` tries before it gives up on a container that does not go away.
REMOVE_TIMEOUT = 30.0
REMOVE_RETRY_SECONDS = 0.5
PYTHON = "/usr/local/bin/python"
# The runner: from the image only. -I ignores PYTHON* variables, the user site folder in HOME
# and the current folder, and the working folder is not on a session volume.
RUNNER_COMMAND = (PYTHON, "-I", "-m", "bobos_sandbox.runner")
# Engine CLI settings that a sandbox variable must never change. Variables with these names
# still reach the container, through an env file.
_ENGINE_ENV = re.compile(
    r"^(PATH|HOME|TMPDIR|USER|SHELL|LD_.*|DYLD_.*|XDG_.*|DOCKER_.*|CONTAINER_.*|CONTAINERS_.*|PODMAN_.*|"
    r"BUILDAH_.*|REGISTRY_AUTH_FILE|SSL_CERT_.*|GO.*|[Hh][Tt][Tt][Pp][Ss]?_[Pp][Rr][Oo][Xx][Yy]|[Nn][Oo]_[Pp][Rr][Oo][Xx][Yy]|"
    r"[Aa][Ll][Ll]_[Pp][Rr][Oo][Xx][Yy]|BOBOS_ENGINE)\Z"
)
# The infra container: waits until the turn container's processes have come and gone (it
# shares its process namespace), reaps orphans as process 1, and exits on SIGTERM.
INFRA_SCRIPT = """
import os, signal, sys, time
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
start, seen = time.monotonic(), False
startup, limit = float(sys.argv[1]), float(sys.argv[2])
while time.monotonic() - start < limit:
    try:
        while os.waitpid(-1, os.WNOHANG)[0] > 0:
            pass
    except ChildProcessError:
        pass
    others = [p for p in os.listdir("/proc") if p.isdigit() and int(p) != os.getpid()]
    if others:
        seen = True
    elif seen or time.monotonic() - start > startup:
        break
    time.sleep(0.5)
"""
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
_SIZE = re.compile(r"^[0-9]+[kmg]?\Z")
# Limits of the helper containers (infra and egress): they run Python and nft, nothing else.
HELPER_LIMITS = ("--memory", "64m", "--memory-swap", "64m", "--cpus", "0.5")
# The fork helper copies the volumes of a session with `cp`; a large workspace takes a while.
FORK_LIMITS = ("--memory", "256m", "--memory-swap", "256m", "--cpus", "1", "--pids-limit", "64")
FORK_TIMEOUT = 1800.0
# Set by the manager for every container; callers cannot override them.
_RESERVED_ENV = ("HOME", "BOBOS_WORKSPACE", "BOBOS_GIT_PROXY")
# Where the turn's git goes: the git proxy, in the turn's own network namespace.
GIT_PROXY_URL = f"http://127.0.0.1:{gitproxy.PORT}"
GIT_READY_TIMEOUT = 60.0
# What the git proxy reports on stdout, besides `ready`.
GIT_EVENTS = ("repository.pushed", "repository.push_refused", "repository.pull_request")


class EngineError(RuntimeError):
    """An engine command failed."""


class VolumesMissing(EngineError):
    """A session's volumes are gone (archived), so it cannot be forked."""


def parse_network(value: Any) -> Dict[str, Any]:
    """The network setting as `{"mode", "allow", "name"}`; see the module docstring."""
    from bobos_sandbox.egress import EgressError, check_policy

    if isinstance(value, dict):
        mode = value.get("mode")
        if mode == "open":
            value = {**value, "mode": "isolated"}
        try:
            policy = check_policy(value)
        except EgressError as error:
            raise ValueError(str(error)) from None
        return {**policy, "name": None}
    if value in ("isolated", "open"):
        return {"mode": "isolated", "allow": [], "name": None}
    if value == "none":
        return {"mode": "none", "allow": [], "name": None}
    if value == "restricted":
        raise ValueError("network restricted needs an allow list: {'mode': 'restricted', 'allow': [...]}")
    if not isinstance(value, str) or not _NAME.match(value) or value == "host":
        raise ValueError("network must be 'isolated', 'none', {'mode': 'restricted', 'allow': [...]} or an existing network name")
    return {"mode": "named", "allow": [], "name": value}


def detect_engine(binary: Optional[str] = None) -> str:
    """The engine CLI: the argument, `$BOBOS_ENGINE`, then `podman`, `podman-remote`, `docker` on PATH."""
    for candidate in (binary, os.environ.get("BOBOS_ENGINE"), "podman", "podman-remote", "docker"):
        found = shutil.which(candidate) if candidate else None
        if found:
            # An absolute path: a later change of PATH cannot change the binary.
            return found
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
    command: Tuple[str, ...] = RUNNER_COMMAND
    # `container:<infra>` for a firewalled turn: the turn shares the infra network and process namespaces.
    pid: Optional[str] = None
    env_file: Optional[str] = None
    tmp_size: str = "1g"
    # The turn's git goes through the git proxy (`BOBOS_GIT_PROXY`).
    git_proxy: bool = False

    def run_args(self) -> List[str]:
        """`run` arguments. Variable values are never here: they come from `env_file`, or for
        multi-line values, `-e NAME` reads them from the CLI's own environment.

        `--log-driver none`: the engine keeps no copy of the turn's output (unredacted tool
        output and messages); the manager reads it from the attached stdout and stderr."""
        args = ["run", "-i", "--rm", "--name", self.name, "--user", self.user, "--workdir", "/", "--stop-timeout", "5"]
        args += ["--log-driver", "none", "--read-only", "--tmpfs", f"/tmp:rw,mode=1777,size={self.tmp_size}"]
        args += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
        args += ["-v", f"{self.work_volume}:{WORKSPACE}", "-v", f"{self.home_volume}:{self.home}"]
        args += ["--network", self.network or "none"]
        if self.pid:
            args += ["--pid", self.pid]
        if self.cpus:
            args += ["--cpus", str(self.cpus)]
        if self.memory_mb:
            # No swap beyond the memory limit.
            args += ["--memory", f"{int(self.memory_mb)}m", "--memory-swap", f"{int(self.memory_mb)}m"]
        if self.pids_limit:
            args += ["--pids-limit", str(int(self.pids_limit))]
        for key, value in sorted(self.labels.items()):
            args += ["--label", f"{key}={value}"]
        # Not secret, and must not be set in the CLI's own environment (the CLI uses HOME).
        args += ["-e", f"HOME={self.home}", "-e", f"BOBOS_WORKSPACE={WORKSPACE}"]
        if self.git_proxy:
            args += ["-e", f"BOBOS_GIT_PROXY={GIT_PROXY_URL}"]
        if self.env_file:
            args += ["--env-file", self.env_file]
        for name in self.env_names:
            args += ["-e", name]
        return [*args, self.image, *self.command]


def write_env_file(folder: str, values: Mapping[str, str]) -> str:
    """An env file (one `NAME=value` line each) readable only by this user, in a private folder."""
    path = os.path.join(folder, "env")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")
    return path


def infra_name(container: str) -> str:
    return f"{container}-infra"


def git_name(container: str) -> str:
    return f"{container}-git"


def git_hosts(url: str) -> List[str]:
    """`host:port` of every host the git proxy of this repository talks to (github.com also has its API host)."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    hosts = [f"{parts.hostname}:{parts.port or 443}"]
    if parts.hostname == "github.com":
        hosts.append("api.github.com:443")
    return hosts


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
        # The runner's `ready` message, read by `start_turn`.
        self.ready: Optional[Dict[str, Any]] = None
        # The turn request's `egress` field: what the runner must check before Bob starts.
        self.egress_check: Optional[Dict[str, Any]] = None
        self.egress_report: Optional[Dict[str, Any]] = None
        # The git proxy's `run` process and the events it reported that nobody has taken yet.
        self.git_process: Optional[asyncio.subprocess.Process] = None
        self.git_events: List[Dict[str, Any]] = []
        self._git_task: Optional[asyncio.Task] = None

    def attach_git(self, process: asyncio.subprocess.Process) -> None:
        self.git_process = process
        self._git_task = asyncio.create_task(self._read_git(process))

    async def _read_git(self, process: asyncio.subprocess.Process) -> None:
        assert process.stdout is not None
        while True:
            try:
                line = await process.stdout.readline()
            except ValueError:  # a line over the limit
                continue
            if not line:
                return
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") in GIT_EVENTS:
                self.git_events.append({**event, "turn": self.spec.turn})

    def take_git_events(self) -> List[Dict[str, Any]]:
        events, self.git_events = self.git_events, []
        return events

    async def stop_git(self, timeout: float = 10) -> List[Dict[str, Any]]:
        """Remove the git proxy and return the events it reported that were not taken yet."""
        process, self.git_process = self.git_process, None
        if process is not None:
            await self.manager.remove_container(git_name(self.name))
            if self._git_task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self._git_task), timeout)
                except asyncio.TimeoutError:
                    self._git_task.cancel()
            if process.returncode is None:
                process.kill()
                await process.wait()
        return self.take_git_events()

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
        """End the container: close stdin, wait for the runner to exit, else remove it by force."""
        self.close_stdin()
        if await self.wait(timeout) is None:
            await self.manager.remove_container(self.name)
            if self.process.returncode is None:
                self.process.kill()
                await self.process.wait()
        else:
            # `run --rm` removes the container when it exits, but not when the CLI loses its connection.
            await self.manager.remove_container(self.name)
        # The git proxy after the turn container, before the infra container that holds its namespace.
        await self.stop_git()
        if self.spec.pid:
            # The egress helper is gone long ago (it ran with --rm before the turn started); the
            # check only costs an inspect. Then the infra container, after the turn container.
            await self.manager.remove_container(f"{self.name}-egress")
            await self.manager.remove_container(infra_name(self.name))
        self._stderr_task.cancel()


class SandboxManager:
    """Volumes per session, one firewalled container per turn, cleanup and sweep.

    Args:
        prefix: First part of every resource name, for example `bobos-sbx`.
        engine: Engine CLI (`podman`, `podman-remote`, `docker`); see `detect_engine`.
        network: The default network setting of a turn (see the module docstring);
            `start_turn` can override it for one turn.
        user: The container user; must not be root.
        home: The home folder inside the container, where the home volume is mounted.
        cpus, memory_mb, pids_limit: Container limits.
        host_id: Label value naming this server process, for diagnostics.
        helper_image: The image of the infra and egress helpers: the server's own sandbox
            image, never an environment's image (the egress helper runs as root with
            NET_ADMIN). None: the turn's image (for callers without an environment image).
        tmp_size: Size of the turn container's `/tmp` tmpfs, for example `1g`.
        egress_block: IPv4 addresses or CIDRs that no firewalled sandbox may reach, in
            every mode (the operator's `BOBOS_EGRESS_BLOCK`).
    """

    def __init__(
        self,
        prefix: str = "bobos-sbx",
        *,
        engine: Optional[str] = None,
        network: Any = "isolated",
        user: str = DEFAULT_USER,
        home: str = DEFAULT_HOME,
        cpus: Optional[float] = 2.0,
        memory_mb: Optional[int] = 2048,
        pids_limit: Optional[int] = 512,
        host_id: Optional[str] = None,
        helper_image: Optional[str] = None,
        tmp_size: str = "1g",
        egress_block: Sequence[str] = (),
        _engine: Optional[Engine] = None,
    ) -> None:
        from bobos_sandbox.egress import EgressError, check_block

        if not _NAME.match(prefix) or len(prefix) > 30:
            raise ValueError("prefix must be letters, digits, '-', '_' or '.', start with a letter or digit, at most 30 long")
        if not _SIZE.match(tmp_size):
            raise ValueError("tmp_size must be a size such as 512m or 1g")
        try:
            self.egress_block = check_block(list(egress_block))
        except EgressError as error:
            raise ValueError(str(error)) from None
        self.helper_image = helper_image
        self.tmp_size = tmp_size
        self.network = parse_network(network)
        if user.split(":")[0] in ("0", "root", ""):
            raise ValueError("The sandbox user must not be root")
        self.prefix = prefix
        self._engine_binary = engine
        self._engine = _engine
        self.network_mode = self.network["mode"]
        self._network_ready = False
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

    @property
    def shared_network(self) -> str:
        return f"{self.prefix}-net"

    def network_name(self, session_id: str, turn: int, network: Optional[Dict[str, Any]] = None) -> Optional[str]:
        policy = network or self.network
        if policy["mode"] == "none":
            return None
        if policy["mode"] == "named":
            return policy["name"]
        return self.shared_network

    def labels(self, session_id: str, turn: Optional[int] = None, project: Optional[str] = None) -> Dict[str, str]:
        labels = {LABEL_SANDBOX: self.prefix, LABEL_SESSION: session_id}
        if project:
            labels[LABEL_PROJECT] = project
        if turn is not None:
            labels.update({LABEL_TURN: str(int(turn)), LABEL_STARTED: str(int(time.time())), LABEL_HOST: self.host_id})
        return labels

    @staticmethod
    def _label_args(labels: Mapping[str, str]) -> List[str]:
        args: List[str] = []
        for key, value in sorted(labels.items()):
            args += ["--label", f"{key}={value}"]
        return args

    @staticmethod
    def _owner_labels(spec: "TurnSpec") -> Dict[str, str]:
        """The labels of a helper container: the prefix, the session and its project."""
        return {k: v for k, v in spec.labels.items() if k in (LABEL_SANDBOX, LABEL_SESSION, LABEL_PROJECT)}

    def network_create_args(self, name: str) -> List[str]:
        """A plain bridge. Isolation comes from each container's firewall, not from the network."""
        return ["network", "create", "--driver", "bridge", "--label", f"{LABEL_SANDBOX}={self.prefix}", name]

    def egress_args(self, spec: "TurnSpec", policy: Dict[str, Any], git: Optional[List[str]] = None) -> List[str]:
        """The helper container that sets the firewall in the turn container's network namespace.

        `git`: the `host:port` entries that only the git proxy's user may reach."""
        rules: Dict[str, Any] = {"mode": policy["mode"], "allow": policy["allow"]}
        if self.egress_block:
            rules["block"] = self.egress_block
        if git:
            rules["git"] = {"uid": gitproxy.UID, "hosts": git}
        return [
            "run", "--rm", "--name", f"{spec.name}-egress", "--network", f"container:{infra_name(spec.name)}",
            "--user", "0", "--cap-drop", "ALL", "--cap-add", "NET_ADMIN", "--read-only", "--log-driver", "none",
            "--security-opt", "no-new-privileges", *HELPER_LIMITS, "--pids-limit", "32",
            *self._label_args(self._owner_labels(spec)),
            self.helper_image or spec.image, PYTHON, "-I", "-m", "bobos_sandbox.egress",
            json.dumps(rules, separators=(",", ":")),
        ]

    def gitproxy_args(self, spec: "TurnSpec", config: Dict[str, Any], env_file: str) -> List[str]:
        """The git proxy: the infra network namespace but its own process namespace and user, so the
        turn cannot see, trace or signal it; no volumes, read-only, the token only in its env file."""
        return [
            "run", "--rm", "--name", git_name(spec.name), "--network", f"container:{infra_name(spec.name)}",
            "--user", f"{gitproxy.UID}:{gitproxy.UID}", "--cap-drop", "ALL", "--read-only", "--log-driver", "none",
            "--security-opt", "no-new-privileges", *HELPER_LIMITS, "--pids-limit", "64", "--workdir", "/",
            "--stop-timeout", "2", *self._label_args(self._owner_labels(spec)),
            "--env-file", env_file,
            self.helper_image or spec.image, PYTHON, "-I", "-m", "bobos_sandbox.gitproxy",
            json.dumps(config, separators=(",", ":")),
        ]

    def infra_args(self, spec: "TurnSpec", network: str, max_seconds: float) -> List[str]:
        """The namespace owner: no volumes, no secrets, nobody, read-only, few processes."""
        return [
            "run", "-d", "--rm", "--name", infra_name(spec.name), "--network", network, "--user", "65534:65534",
            "--cap-drop", "ALL", "--read-only", "--security-opt", "no-new-privileges", "--log-driver", "none",
            *HELPER_LIMITS, "--pids-limit", "16",
            "--stop-timeout", "1", "--workdir", "/", *self._label_args({**spec.labels, LABEL_ROLE: "infra"}),
            self.helper_image or spec.image, PYTHON, "-I", "-c", INFRA_SCRIPT, str(READY_TIMEOUT + 60), str(max_seconds),
        ]

    def turn_spec(
        self, session_id: str, turn: int, image: str, env: Mapping[str, str], network: Optional[Dict[str, Any]] = None,
        project: Optional[str] = None,
    ) -> TurnSpec:
        work, home = self.volume_names(session_id)
        names = []
        for key, value in env.items():
            if not _ENV_NAME.match(key):
                raise ValueError(f"Invalid environment variable name {key!r}")
            if key in _RESERVED_ENV:
                raise ValueError(f"{key} is set by the sandbox and cannot be passed")
            if "\n" in str(value) or "\r" in str(value):
                # An env file holds one line per variable; a multi-line value goes through the
                # CLI's environment, which is allowed only for names the engine does not read.
                if _ENGINE_ENV.match(key):
                    raise ValueError(f"{key} cannot hold a multi-line value")
                names.append(key)
        return TurnSpec(
            name=self.container_name(session_id, turn), image=image, session=session_id, turn=int(turn),
            work_volume=work, home_volume=home, env_names=sorted(names),
            labels=self.labels(session_id, turn, project), network=self.network_name(session_id, turn, network),
            pid=None,
            user=self.user, home=self.home, cpus=self.cpus, memory_mb=self.memory_mb, pids_limit=self.pids_limit,
            tmp_size=self.tmp_size,
        )

    # ------------------------------------------------------------ volumes

    async def ensure_volumes(self, session_id: str, project: Optional[str] = None) -> Tuple[str, str]:
        names = self.volume_names(session_id)
        for name in names:
            if name in self._volumes:
                continue
            labels = self._label_args(self.labels(session_id, project=project))
            code, _, err = await self.engine.run("volume", "create", *labels, name, check=False)
            if code != 0 and "exist" not in err.lower():
                raise EngineError(f"Could not create volume {name}: {err.strip()[:500]}")
            self._volumes.add(name)
        return names

    # --------------------------------------------------------------- turn

    async def ensure_network(self, check: bool = False) -> str:
        """Create the shared network if it is missing. An existing network of that name is used as it is.

        The result is cached; `check=True` looks again (after the network was removed outside).
        """
        name = self.shared_network
        if check:
            self._network_ready = False
        if not self._network_ready:
            code, _, _ = await self.engine.run("network", "inspect", name, check=False)
            if code != 0:
                code, _, err = await self.engine.run(*self.network_create_args(name), check=False)
                if code != 0 and "exist" not in err.lower():
                    raise EngineError(f"Could not create network {name}: {err.strip()[:500]}")
            self._network_ready = True
        return name

    async def start_turn(
        self, session_id: str, turn: int, image: str, env: Mapping[str, str], network: Any = None,
        max_seconds: float = 7200.0, git: Optional[Mapping[str, Any]] = None, project: Optional[str] = None,
    ) -> TurnProcess:
        """Start the turn's container behind its firewall.

        Creates the session's volumes and the shared network when needed. For a firewalled
        turn it then starts the infra container, sets the firewall in its namespace, and
        only then starts the turn container in that namespace. It waits for the runner's
        `ready` (kept in `handle.ready`). If any step fails, everything is removed and
        `EngineError` is raised: the turn request is never sent, so Bob never starts.
        `network` overrides the manager's setting for this turn; `max_seconds` bounds the
        infra container's life if nothing else ends it.

        `git` (`{"url", "ref"?, "push", "token"?, "username"?, "insecure"?}`): the session's
        repository. In a firewalled turn the git proxy then starts after the firewall and before
        the turn container, with the token; the turn container never gets it.

        `project`: labels the session's containers and volumes with `io.bobos.project`.
        """
        policy = parse_network(network) if network is not None else self.network
        spec = self.turn_spec(session_id, turn, image, env, policy, project)
        started = time.monotonic()
        await self.ensure_volumes(session_id, project)
        # Containers left with these names belong to an earlier, lost attempt of this turn.
        for name in (spec.name, git_name(spec.name), infra_name(spec.name), f"{spec.name}-egress"):
            await self.remove_container(name)
        firewalled = policy["mode"] in FIREWALLED
        proxied = firewalled and bool(git)
        env_dir = tempfile.mkdtemp(prefix="bobos-env-")
        handle: Optional[TurnProcess] = None
        proxy: Optional[asyncio.subprocess.Process] = None
        try:
            report = None
            if firewalled:
                await self.start_infra(spec, max_seconds)
                report = await self.apply_egress(spec, policy, git_hosts(str(git["url"])) if proxied else None)
                spec.network = spec.pid = f"container:{infra_name(spec.name)}"
            if proxied:
                assert git is not None and report is not None
                proxy = await self.start_gitproxy(spec, git, report.get("git") or {}, os.path.join(env_dir, "git"))
                spec.git_proxy = True
            spec.env_file = write_env_file(env_dir, {k: str(v) for k, v in env.items() if k not in spec.env_names})
            # The CLI's own environment is the engine's; only multi-line values are added, under names the engine ignores.
            process_env = {**self.engine.env, **{k: str(env[k]) for k in spec.env_names}}
            process = await asyncio.create_subprocess_exec(
                *self.engine.command(*spec.run_args()), env=process_env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                limit=protocol.MAX_LINE_BYTES,
            )
            handle = TurnProcess(self, spec, process, started)
            if proxy is not None:
                handle.attach_git(proxy)
            self._active[spec.name] = handle
            ready = await asyncio.wait_for(handle.receive(), READY_TIMEOUT)
            if ready is None or ready["type"] != protocol.READY:
                raise EngineError(f"The sandbox did not start: {' | '.join(handle.stderr_tail[-8:]) or 'no output'}")
            handle.ready = ready
            if firewalled:
                handle.egress_report = report
                handle.egress_check = {"mode": policy["mode"]}
                if self.egress_block:
                    from bobos_sandbox.egress import PROBES, probe_addresses

                    # The runner checks that the operator's blocked addresses are dropped too.
                    handle.egress_check["probes"] = [*PROBES, *probe_addresses(self.egress_block)]
                if report and report.get("warnings"):
                    # The runner adds them to the turn's output, so the user sees them.
                    handle.egress_check["warnings"] = list(report["warnings"])
        except BaseException:
            if handle is not None:
                await handle.finish(5)
                self.forget(handle)
            else:
                if proxy is not None:
                    await self.remove_container(git_name(spec.name))
                    if proxy.returncode is None:
                        proxy.kill()
                        await proxy.wait()
                await self.remove_container(infra_name(spec.name))
            raise
        finally:
            shutil.rmtree(env_dir, ignore_errors=True)
        return handle

    async def start_infra(self, spec: "TurnSpec", max_seconds: float) -> None:
        """Start the namespace owner. If the shared network was removed outside, create it again and retry once."""
        network = await self.ensure_network()
        code, _, err = await self.engine.run(*self.infra_args(spec, network, max_seconds), check=False)
        if code != 0 and "network" in err.lower():
            await self.remove_container(infra_name(spec.name))
            network = await self.ensure_network(check=True)
            code, _, err = await self.engine.run(*self.infra_args(spec, network, max_seconds), check=False)
        if code != 0:
            raise EngineError(f"Could not start the sandbox network holder: {err.strip()[:500]}")

    async def start_gitproxy(self, spec: "TurnSpec", git: Mapping[str, Any], addresses: Dict[str, Any],
                             folder: str) -> asyncio.subprocess.Process:
        """Start the git proxy and wait until it listens. The token goes into its env file only."""
        from bobos_agent.workspace import branch_name

        config = {"url": str(git["url"]), "push": git.get("push") or "branches", "ref": git.get("ref"),
                  "session_branch": branch_name(spec.session), "addresses": addresses}
        values = {k: str(git[v]) for k, v in (("GIT_TOKEN", "token"), ("GIT_USERNAME", "username")) if git.get(v)}
        if any("\n" in v or "\r" in v for v in values.values()):
            raise EngineError("GIT_TOKEN and GIT_USERNAME must be one line each")
        if git.get("insecure"):
            values[gitproxy.INSECURE_ENV] = "1"
        os.mkdir(folder, 0o700)
        process = await asyncio.create_subprocess_exec(
            *self.engine.command(*self.gitproxy_args(spec, config, write_env_file(folder, values))), env=self.engine.env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=protocol.MAX_LINE_BYTES,
        )

        async def ready() -> bool:
            assert process.stdout is not None
            while True:
                line = await process.stdout.readline()
                if not line:
                    return False
                try:
                    if json.loads(line).get("type") == "ready":
                        return True
                except (ValueError, AttributeError):
                    continue

        try:
            listening = await asyncio.wait_for(ready(), GIT_READY_TIMEOUT)
        except asyncio.TimeoutError:
            listening = False
        if not listening:
            await self.remove_container(git_name(spec.name))
            if process.returncode is None:
                process.kill()
            _, err = await process.communicate()
            last = err.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
            raise EngineError(f"The git proxy did not start: {last[0][:300]}")
        # Nobody reads its stderr: keep it from filling the pipe.
        asyncio.create_task(_drain(process.stderr))
        return process

    async def apply_egress(self, spec: "TurnSpec", policy: Dict[str, Any], git: Optional[List[str]] = None) -> Dict[str, Any]:
        code, out, err = await self.engine.run(*self.egress_args(spec, policy, git), check=False, timeout=60)
        try:
            report = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except ValueError:
            report = {}
        if code != 0 or not report.get("ok"):
            reason = report.get("error") or err.strip()[:500] or out.strip()[:500]
            raise EngineError(f"Could not set the sandbox firewall: {reason}")
        return report

    def forget(self, handle: TurnProcess) -> None:
        self._active.pop(handle.name, None)

    # ------------------------------------------------------------ cleanup

    async def container_exists(self, name: str) -> bool:
        code, _, _ = await self.engine.run("container", "inspect", "--format", "{{.Id}}", name, check=False, timeout=60)
        return code == 0

    async def remove_container(self, name: str, timeout: Optional[float] = None) -> bool:
        """Remove a container and check that it is gone; True when it is.

        One `rm -f` is not enough: it fails while the engine still removes the container itself
        (`run --rm` after the process ended), or while a turn container that shares the infra
        container's namespaces is still being removed. Docker answers "removal already in
        progress" and the container stays listed for a moment. So remove, look, and try again.
        """
        deadline = time.monotonic() + (REMOVE_TIMEOUT if timeout is None else timeout)
        while True:
            await self.engine.run("rm", "-f", name, check=False, timeout=60)
            if not await self.container_exists(name):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(REMOVE_RETRY_SECONDS)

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
        containers = sorted(await self.containers(session_id), key=lambda n: n.endswith("-infra"))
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

    def fork_args(self, source: str, target: str, project: Optional[str], conversation: bool) -> List[str]:
        """The helper that copies the source session's volumes to the target's (`bobos_sandbox.fork`):
        the source read-only, the target's labels, no network, no secrets, the sandbox user."""
        if not self.helper_image:
            raise EngineError("A fork needs the helper image (the server's sandbox image)")
        src_work, src_home = self.volume_names(source)
        work, home = self.volume_names(target)
        labels = {**self.labels(target, project=project), LABEL_ROLE: "helper"}
        return [
            "run", "--rm", "--name", f"{self.prefix}-{self.session_part(target)}-fork", "--network", "none",
            "--user", self.user, "--cap-drop", "ALL", "--read-only", "--security-opt", "no-new-privileges",
            "--log-driver", "none", *FORK_LIMITS, "--workdir", "/", *self._label_args(labels),
            "-v", f"{src_work}:/src/work:ro", "-v", f"{src_home}:/src/home:ro",
            "-v", f"{work}:{WORKSPACE}", "-v", f"{home}:{self.home}",
            "-e", f"HOME={self.home}", "-e", f"BOBOS_WORKSPACE={WORKSPACE}",
            self.helper_image, PYTHON, "-I", "-m", "bobos_sandbox.fork", "1" if conversation else "0",
        ]

    async def fork(self, source: str, target: str, *, project: Optional[str] = None, conversation: bool = True,
                   timeout: float = FORK_TIMEOUT) -> Dict[str, Any]:
        """Copy the volumes of session `source` to new volumes of session `target` (labelled as
        `target`'s, so archive and delete find them). Without `conversation`, Bob's conversation
        is not copied. Raises `VolumesMissing` when a source volume is gone, and `EngineError`
        when the copy fails; then the target's volumes are removed. Returns what was copied."""
        present = set(await self.volumes(source))
        missing = [name for name in self.volume_names(source) if name not in present]
        if missing:
            raise VolumesMissing(f"The session's volumes are gone: {', '.join(missing)}")
        args = self.fork_args(source, target, project, conversation)
        name = args[args.index("--name") + 1]
        try:
            await self.ensure_volumes(target, project)
            code, out, err = await self.engine.run(*args, timeout=timeout, check=False)
            if code != 0:
                raise EngineError(f"The volumes could not be copied: {err.strip()[-500:] or code}")
            lines = out.strip().splitlines()
            return json.loads(lines[-1]) if lines else {}
        except BaseException:
            await self.remove_container(name)
            await self.archive(target)
            raise

    async def sweep(self, keep: Sequence[str] = ()) -> Dict[str, List[str]]:
        """Remove this prefix's containers (and old per-turn networks) that no live turn of this process owns.

        Call it when the server starts (no turn of a dead process is still useful) or on a timer.
        Session volumes are kept: they hold the sessions.
        """
        keep_set = set(keep) | set(self._active)
        removed_containers = []
        failed = []
        # Turn containers first: an infra container cannot be removed while a turn container uses its namespaces.
        for name in sorted(await self.containers(), key=lambda n: n.endswith("-infra")):
            if name.removesuffix("-infra").removesuffix("-egress").removesuffix("-git") not in keep_set:
                (removed_containers if await self.remove_container(name) else failed).append(name)
        removed_networks = []
        # Networks of a session are from older versions (one network per turn); the shared one is kept.
        for name in await self._list("network", [f"label={LABEL_SANDBOX}={self.prefix}", f"label={LABEL_SESSION}"]):
            if name.removesuffix("-net") not in keep_set:
                await self.remove_network(name)
                removed_networks.append(name)
        result = {"containers": removed_containers, "networks": removed_networks}
        if failed:
            result["failed"] = failed
        return result


async def _drain(stream: Optional[asyncio.StreamReader]) -> None:
    while stream is not None and await stream.read(65536):
        pass
