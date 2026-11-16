#!/usr/bin/env python3
"""The security regression suite: asserts the platform's configuration and API contract on a
running Bob OS stack with fake Bob. See README.md.

Usage: python3 e2e/security/run.py [group ...]     groups: api container secrets separation turns network git projects
Environment: BOBOS_PROJECT (stack name), BOBOS_API_URL, BOBOS_API_TOKEN, BOBOS_ENGINE (podman or
docker), BOBOS_SEC_OFFLINE=1 (no internet: the public positive controls report SKIP), BOBOS_SEC_GIT_URL
(the local git host of the git group).
Exit code 0 when no test failed (FAIL or XPASS), else 1.
"""

from __future__ import annotations

import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lib  # noqa: E402
import g1_container  # noqa: E402
import g3_network  # noqa: E402
import g4_secrets  # noqa: E402
import g5_separation  # noqa: E402
import g6_turns  # noqa: E402
import g7_api  # noqa: E402
import g8_git  # noqa: E402
import g9_projects  # noqa: E402

GROUPS = {
    "api": g7_api.run,
    "container": g1_container.run,
    "secrets": g4_secrets.run,
    "separation": g5_separation.run,
    "turns": g6_turns.run,
    "network": g3_network.run,
    "git": g8_git.run,
    "projects": g9_projects.run,
}


def main(argv: list[str]) -> int:
    lib.require_settings()
    names = argv or list(GROUPS)
    unknown = [n for n in names if n not in GROUPS]
    if unknown:
        print(f"error: unknown group {unknown[0]!r}; groups: {' '.join(GROUPS)}", file=sys.stderr)
        return 2
    status, health = lib.api("GET", "/v1/health", token=None)
    if status != 200 or not isinstance(health, dict) or health.get("status") != "ok":
        print(f"error: the server at {lib.URL} is not healthy: {status} {health}", file=sys.stderr)
        return 2
    print(f"security suite: stack {lib.STACK}, server {lib.URL} (version {health.get('version')}), engine {lib.ENGINE}")
    lib.ensure_bob_key()
    for name in names:
        lib.R.group = name
        try:
            GROUPS[name]()
        except Exception as error:  # a broken setup step fails the group, it does not hide it
            lib.R.record("FAIL", "group setup", f"run group {name}", "the group runs to the end",
                         f"{type(error).__name__}: {error}")
            traceback.print_exc()
    counts = lib.R.counts()
    print("summary: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return 1 if counts.get("FAIL", 0) or counts.get("XPASS", 0) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
