"""Pytest plugin for ci.yml: skips the tests that are known not to work on Docker, with the reason.

Loaded with `-p pytest_docker_known` (PYTHONPATH=.github/scripts) only when BOBOS_ENGINE=docker.
A skipped test shows up with its reason in the `-rs` summary.
"""

from __future__ import annotations

import os

import pytest

KNOWN = {
    "tests/test_sandbox_repository.py::test_clone_patch_and_push": (
        "known limitation of the agno backend on Docker: runtime/bobos_agent/sandbox.py creates the sandbox "
        "network with com.docker.network.bridge.enable_icc=false, which blocks traffic between containers on "
        "the same network, so the sandbox cannot reach the test's git daemon (Podman's isolate=true allows it)"
    ),
}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("BOBOS_ENGINE") != "docker":
        return
    for item in items:
        reason = KNOWN.get(item.nodeid)
        if reason:
            item.add_marker(pytest.mark.skip(reason=reason))
