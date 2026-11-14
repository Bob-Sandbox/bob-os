"""Bob OS runtime: IBM Bob Shell as a sandboxed AgentOS (Agno 3.2.0) agent.

    from bobos_agent import BobAgent, run_result          # the Agno adapter (needs agno-patches)
    from bobos_agent.sandbox import build_sandbox         # the Agno sandbox factory
    from bobos_agent.turn import Turn, Definition          # one turn without Agno

Importing `bobos_agent.turn` does not import Agno. The names below load the
Agno adapter on first use.
"""

from importlib.metadata import PackageNotFoundError as _NotFound, version as _version
from typing import Any

__all__ = ["BobAgent", "BobPlanEvent", "run_result"]
try:  # the version comes from VERSION at the repository root, through the package metadata
    __version__ = _version("bobos-runtime")
except _NotFound:  # pragma: no cover - not installed
    __version__ = "0.0.0"


def __getattr__(name: str) -> Any:
    if name in __all__:
        from bobos_agent import agent

        return getattr(agent, name)
    raise AttributeError(name)
