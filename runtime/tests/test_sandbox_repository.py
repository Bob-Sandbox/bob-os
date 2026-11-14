"""Integration test: clone a repository on the first turn, report a patch, and push with /bobos:push.

A git daemon container (`bobos-rt-gitd-*`) on the sandbox network serves a bare
repository from a volume, so no outside service is used.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest

from bobos_agent import run_result
from bobos_agent.sandbox import ensure_network
from conftest import engine, run
from test_sandbox_fake import make_agent, sandbox_for, turn

pytestmark = pytest.mark.integration

SETUP = (
    "set -e; git init -q --bare -b main /srv/git/repo.git; git clone -q /srv/git/repo.git /tmp/w; cd /tmp/w; "
    "echo hello > README.md; git add README.md; git -c user.name=t -c user.email=t@t commit -q -m init; "
    "git push -q origin HEAD:main"
)


@pytest.fixture
def git_server(image: str, network: str) -> Iterator[tuple[str, str]]:
    name = f"bobos-rt-gitd-{uuid.uuid4().hex[:6]}"
    volume = f"{name}-data"
    ensure_network(engine(), network)
    run("volume", "create", volume)
    try:
        run("run", "--rm", "-v", f"{volume}:/srv/git", image, "sh", "-c", SETUP)
        run("run", "-d", "--name", name, "--network", network, "-v", f"{volume}:/srv/git", image,
            "git", "daemon", "--reuseaddr", "--base-path=/srv/git", "--export-all", "--enable=receive-pack",
            "--informative-errors", "/srv/git")
        time.sleep(1)
        yield f"git://{name}/repo.git", volume
    finally:
        run("rm", "-f", name, check=False)
        run("volume", "rm", "-f", volume, check=False)


def bare(volume: str, image: str, command: str) -> str:
    return run("run", "--rm", "-v", f"{volume}:/srv/git", image, "sh", "-c",
               f"git config --global --add safe.directory '*'; cd /srv/git/repo.git && {command}").stdout


async def test_clone_patch_and_push(image: str, db: Any, network: str, sandbox_prefix: str, tmp_path: Path,
                                    git_server: tuple[str, str]) -> None:
    url, volume = git_server
    sandbox = sandbox_for(image, sandbox_prefix, network, tmp_path, BOBOS_TEST_INSECURE_GIT="1")
    agent = make_agent(db, sandbox, subagents=["helper"],
                       files={"agents/helper.md": "---\nname: helper\ndescription: Helps.\n---\nHelp.\n"})
    session_id = "sesn_" + uuid.uuid4().hex
    metadata = {"bobos": {"repository": {"url": url, "ref": "main"}}}

    first, _ = await turn(agent, "change something", session_id, metadata)
    assert first.status.value == "COMPLETED", first.content
    out = run_result(first)["workspace"]
    branch = "bobos/" + session_id[5:13]
    assert out["branch"] == branch
    # Only Bob's change: not README.md (the base), not the installed subagent file.
    assert out["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert out["base_commit"] == bare(volume, image, "git rev-parse main").strip()

    pushed, _ = await turn(agent, "/bobos:push", session_id, metadata)
    assert pushed.status.value == "COMPLETED", pushed.content
    assert f"Pushed branch {branch}" in pushed.content
    assert run_result(pushed)["stop_reason"] == "end_turn"
    files = bare(volume, image, f"git ls-tree --name-only {branch}").split()
    assert sorted(files) == ["README.md", "fake-1.txt"]
    assert bare(volume, image, f"git log -1 --format=%an%%%ae {branch}").strip() == "Bob OS%bobos@localhost"
