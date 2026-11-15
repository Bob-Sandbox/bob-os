"""The sandbox factory the Bob OS server uses: Agno's DockerSandbox, set up for Podman or Docker.

    from bobos_agent.sandbox import build_sandbox

    sandbox = build_sandbox(
        image="bobos-sandbox:0.1.0",
        env={"BOB_API_KEY": ...},
        name_prefix="bobos-sbx",
        checkpoint_dir="/var/lib/bobos/checkpoints",
    )

What it hides (all found by the proof, see `proof/README.md`):

- **Names.** Agno names containers and volumes `agno-<hash>`. Here they are
  `<name_prefix>-<hash>` (containers) and `<name_prefix>-<hash>-workspace` /
  `-runtime` (volumes), so the server can find and clean up its own.
- **Network.** Agno's `network="isolated"` creates a bridge with a Docker-only
  option that Podman rejects. The factory creates its own network instead
  (Podman: `--opt isolate=true`, which blocks traffic to other Podman networks
  but not between sandboxes on the same one; Docker: `enable_icc=false`).
- **SELinux and other Podman differences.** Handled by `02-podman-compat.patch`
  (volume `Z` labels, `nocopy`, error texts, archive paths), which must be
  applied to the agno in the calling process.
- **Engine CLI.** Agno runs the engine CLI, not its API. `docker_binary`
  picks it; by default `$BOBOS_ENGINE`, then `podman`, then `docker` on PATH.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Mapping, Optional, Union

from agno.sandbox.checkpoint import FileCheckpointStore
from agno.sandbox.docker import DockerSandbox

__all__ = ["BobSandbox", "build_sandbox", "detect_engine", "ensure_network"]

DEFAULT_EXECUTION_TIMEOUT = 1800.0


def detect_engine(docker_binary: Optional[str] = None) -> str:
    """The engine CLI to run: the argument, `$BOBOS_ENGINE`, `podman`, then `docker`."""
    for candidate in (docker_binary, os.environ.get("BOBOS_ENGINE"), "podman", "podman-remote", "docker"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No container engine CLI found: install podman or docker, or set BOBOS_ENGINE")


def is_podman(binary: str) -> bool:
    """Whether the engine behind the CLI is Podman (the `docker` command can be a podman shim)."""
    result = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=30)
    return "podman" in (result.stdout + result.stderr).lower() or "podman" in Path(binary).name


def ensure_network(binary: str, name: str) -> str:
    """Create the sandbox network if it does not exist. Never changes an existing network."""
    if subprocess.run([binary, "network", "inspect", name], capture_output=True, timeout=30).returncode == 0:
        return name
    option = "isolate=true" if is_podman(binary) else "com.docker.network.bridge.enable_icc=false"
    result = subprocess.run(
        [binary, "network", "create", "--driver", "bridge", "--opt", option, "--label", "io.bobos.network=sandbox", name],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0 and "exists" not in result.stderr:
        raise RuntimeError(f"Could not create the sandbox network {name}: {result.stderr.strip()[:500]}")
    return name


class BobSandbox(DockerSandbox):
    """DockerSandbox whose containers and volumes are named `<name_prefix>-<hash>`."""

    def __init__(self, image: str, *, name_prefix: str, **kwargs: Any) -> None:
        if not name_prefix or not all(c.isalnum() or c in "-_." for c in name_prefix) or name_prefix[0] in "-_.":
            raise ValueError("name_prefix must be letters, digits, '-', '_' or '.', and start with a letter or digit")
        super().__init__(image, **kwargs)
        self.name_prefix = name_prefix

    def _name(self, session_id: str, agent_id: Optional[str], generation: int) -> str:
        identity = json.dumps([self.namespace, agent_id, session_id, generation])
        return f"{self.name_prefix}-{hashlib.sha256(identity.encode()).hexdigest()[:40]}"


def build_sandbox(
    *,
    image: str,
    name_prefix: str,
    checkpoint_dir: Union[str, Path],
    env: Optional[Mapping[str, str]] = None,
    network: Optional[str] = None,
    docker_binary: Optional[str] = None,
    id: Optional[str] = None,
    namespace: Optional[str] = None,
    execution_timeout: float = DEFAULT_EXECUTION_TIMEOUT,
    create_network: bool = True,
    **docker_kwargs: Any,
) -> BobSandbox:
    """Build the sandbox provider for Bob turns.

    Args:
        image: The sandbox image, for example `bobos-sandbox:0.1.0` (or an environment's image built on it).
        name_prefix: Prefix of every container and volume name, for example `bobos-sbx`.
        checkpoint_dir: Directory of the checkpoint store (`FileCheckpointStore`); created if missing.
        env: The sandbox's environment: `BOB_API_KEY`, the agent's and environment's secrets,
            environment variables, and `BOBOS_FAKE_BOB=1` for tests (never `GIT_TOKEN`: this
            backend has no git proxy, so its git has no credentials). Values must not
            contain newlines. They are visible to every command Bob runs and to `inspect`.
        network: The engine network the sandboxes join. Default `<name_prefix>-net`. With
            `create_network`, a missing network is created (see the module docstring); an existing
            one is used as it is.
        docker_binary: Engine CLI (`podman`, `podman-remote`, `docker`). Default: see `detect_engine`.
        id: Sandbox id for Agno's registry; needed when an agent that uses it is stored as a component.
        namespace: Agno's label namespace for the containers. Default: `name_prefix`.
        execution_timeout: Seconds one turn may run, not counting time waiting for approvals.
        create_network: Create the network when it is missing.
        **docker_kwargs: Other `DockerSandbox` settings: `cpus`, `memory_mb`, `pids_limit`,
            `workspace_mb`, `retain_checkpoints`. `runtime_port` is not supported here: the
            runtime is reached with `exec`, so no port is published.
    """
    if "runtime_port" in docker_kwargs:
        raise ValueError("build_sandbox uses the exec transport; runtime_port is not supported")
    binary = detect_engine(docker_binary)
    network = network or f"{name_prefix}-net"
    if network in ("none", "isolated", "host") or network.startswith("container:"):
        raise ValueError(f"network {network!r} is not supported; give a network name")
    if create_network:
        ensure_network(binary, network)
    store = Path(checkpoint_dir)
    store.mkdir(parents=True, exist_ok=True)
    return BobSandbox(
        image,
        name_prefix=name_prefix,
        id=id,
        namespace=namespace or name_prefix,
        network=network,
        docker_binary=binary,
        checkpoints=FileCheckpointStore(store.resolve()),
        env=dict(env or {}),
        execution_timeout=execution_timeout,
        **docker_kwargs,
    )
