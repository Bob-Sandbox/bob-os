"""Bob OS native sandbox: Bob turns in Bob OS's own containers, with unpatched Agno 3.2.0.

    from bobos_sandbox import NativeBobAgent, SandboxManager

`bobos_sandbox.runner` is the container's process; `bobos_sandbox.protocol` is the
message format between the two (see PROTOCOL.md). Importing `bobos_sandbox.runner`
or `bobos_sandbox.protocol` does not import Agno.
"""

from importlib.metadata import PackageNotFoundError as _NotFound, version as _version
from typing import Any

__all__ = ["NativeBobAgent", "SandboxManager", "SandboxTurnError", "shared_manager"]
try:  # the version comes from VERSION at the repository root, through the package metadata
    __version__ = _version("bobos-sandbox")
except _NotFound:  # pragma: no cover - not installed
    __version__ = "0.0.0"


def __getattr__(name: str) -> Any:
    if name == "SandboxManager":
        from bobos_sandbox.manager import SandboxManager

        return SandboxManager
    if name in ("NativeBobAgent", "SandboxTurnError", "shared_manager"):
        from bobos_sandbox import agent

        return getattr(agent, name)
    raise AttributeError(name)
