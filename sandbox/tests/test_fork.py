"""Forking a session: the helper's copy (`bobos_sandbox.fork`) on local folders, and the manager's
helper container (`SandboxManager.fork`) with a fake engine. No container engine is needed."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List

import pytest

from bobos_sandbox import fork
from bobos_sandbox.manager import Engine, EngineError, SandboxManager, VolumesMissing


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


STATE = {"bob_session_id": "bob-1", "bob_session_cwd": "/workspace/repository", "bob_session_lost": None,
         "bobos": {"branch": "bobos/aaaa1111", "base_commit": "c0", "path": "/workspace/repository"},
         "bobos_usage": {"num_turns": 3, "cost": 1.5}, "other": "dropped"}


def source_home(root: Path) -> Path:
    write(root / ".bobos/native-session.json", json.dumps(STATE))
    write(root / ".bobos/installed.json", "{}")
    write(root / ".bobos/fake-bob.json", "{}")
    write(root / ".bobos/agent/rules/style.md")
    write(root / ".bob/db/bob.db", "conversation")
    write(root / ".bob/bob.db", "conversation")
    write(root / ".bob/tmp/abc/chats/one.json")
    write(root / ".bob/installation_id")
    write(root / ".bob/logs/shell/one.log")
    write(root / ".bob/settings/auth-secrets.json", "token")
    write(root / ".bob/mcp-oauth-tokens-v2.json", "token")
    write(root / ".gitconfig")
    write(root / ".netrc", "machine x password y")
    write(root / ".bob-agent-sdk/workspaces/k/sessions/s.json")
    return root


def files(root: Path) -> List[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() or p.is_symlink())


def test_the_home_folder_is_copied_by_an_allow_list(tmp_path: Path) -> None:
    src, dst = source_home(tmp_path / "src"), tmp_path / "dst"
    copied = fork.copy_home(src, dst, conversation=True)
    assert files(dst) == [".bob/bob.db", ".bob/db/bob.db", ".bob/installation_id", ".bob/tmp/abc/chats/one.json",
                          ".bobos/fake-bob.json", ".bobos/installed.json", ".bobos/native-session.json"]
    assert ".bobos/native-session.json" in copied
    # Bob's own secret store, its logs, settings and stray files never travel.
    state = json.loads((dst / ".bobos/native-session.json").read_text())
    assert state == {k: v for k, v in STATE.items() if k not in ("bobos_usage", "other")}


def test_without_the_conversation_bob_starts_a_new_one(tmp_path: Path) -> None:
    src, dst = source_home(tmp_path / "src"), tmp_path / "dst"
    fork.copy_home(src, dst, conversation=False)
    assert files(dst) == [".bobos/installed.json", ".bobos/native-session.json"]
    assert json.loads((dst / ".bobos/native-session.json").read_text()) == {"bobos": STATE["bobos"]}


def test_links_and_bad_state_are_not_copied(tmp_path: Path) -> None:
    src, dst = tmp_path / "src", tmp_path / "dst"
    secret = write(tmp_path / "outside/secret", "s")
    (src / ".bob").mkdir(parents=True)
    os.symlink(secret, src / ".bob" / "bob.db")
    os.symlink(tmp_path / "outside", src / ".bob" / "db")
    write(src / ".bobos/native-session.json", "[1, 2]")
    os.symlink(secret, src / ".bobos" / "installed.json")
    assert fork.copy_home(src, dst, conversation=True) == []
    assert files(dst) == []
    # A linked .bobos folder is not followed either.
    src2 = tmp_path / "src2"
    src2.mkdir()
    os.symlink(src / ".bobos", src2 / ".bobos")
    assert fork.copy_home(src2, tmp_path / "dst2", conversation=True) == []


def test_the_workspace_is_copied_whole_but_not_dot_entries_beside_the_repository(tmp_path: Path) -> None:
    src, dst = tmp_path / "src", tmp_path / "dst"
    write(src / "repository/.git/HEAD", "ref: refs/heads/bobos/aaaa1111\n")
    write(src / "repository/uncommitted.txt", "work in progress")
    write(src / "repository/.bobos/memory/notes/a.md")
    write(src / ".repository.partial/x")
    write(src / ".netrc")
    write(src / "notes.txt")
    os.symlink("repository/uncommitted.txt", src / "link")
    dst.mkdir()
    assert fork.copy_workspace(src, dst) == ["link", "notes.txt", "repository"]
    assert files(dst) == ["link", "notes.txt", "repository/.bobos/memory/notes/a.md", "repository/.git/HEAD",
                          "repository/uncommitted.txt"]
    assert os.readlink(dst / "link") == "repository/uncommitted.txt"
    # Without a repository, the workspace is the checkout: everything is copied.
    plain, out = tmp_path / "plain", tmp_path / "out"
    write(plain / ".git/HEAD")
    write(plain / ".bob/agents/a.md")
    write(plain / "fake-1.txt")
    out.mkdir()
    fork.copy_workspace(plain, out)
    assert files(out) == [".bob/agents/a.md", ".git/HEAD", "fake-1.txt"]


def test_main_needs_its_argument() -> None:
    assert fork.main([]) == 2 and fork.main(["yes"]) == 2


class Recorder(Engine):
    def __init__(self, volumes: List[str], code: int = 0) -> None:
        super().__init__(binary="podman", podman=True)
        self.calls: List[List[str]] = []
        self.present = volumes
        self.code = code

    async def run(self, *args: str, timeout: float = 60, check: bool = True) -> tuple[int, str, str]:
        self.calls.append(list(args))
        if args[:2] == ("volume", "ls"):
            session = [a.split("=", 2)[2] for a in args if a.startswith("label=io.bobos.session=")]
            return 0, "\n".join(v for v in self.present if not session or f"-{session[0]}-" in v), ""
        if args[:2] == ("container", "inspect"):
            return 1, "", "no such container"
        if args[0] == "run":
            self.timeout = timeout
            return self.code, '{"workspace": ["repository"], "home": []}\n', "cp: failed" if self.code else ""
        return 0, "", ""


async def test_the_manager_copies_with_a_locked_down_helper() -> None:
    engine = Recorder(["bobos-sbx-sesn_src-work", "bobos-sbx-sesn_src-home"])
    m = SandboxManager("bobos-sbx", helper_image="ghcr.io/bob-sandbox/bobos-sandbox:9", _engine=engine)
    assert await m.fork("sesn_src", "sesn_new", project="payments", conversation=False) == {
        "workspace": ["repository"], "home": []}
    run = next(c for c in engine.calls if c[0] == "run")
    pairs = list(zip(run, run[1:]))
    assert ("--network", "none") in pairs and ("--user", "1000:1000") in pairs and ("--cap-drop", "ALL") in pairs
    assert "--read-only" in run and ("--security-opt", "no-new-privileges") in pairs and "--env-file" not in run
    assert ("-v", "bobos-sbx-sesn_src-work:/src/work:ro") in pairs and ("-v", "bobos-sbx-sesn_src-home:/src/home:ro") in pairs
    assert ("-v", "bobos-sbx-sesn_new-work:/workspace") in pairs and ("-v", "bobos-sbx-sesn_new-home:/home/bob") in pairs
    # The new session's labels, so archive and delete of the fork find the copies.
    for label in ("io.bobos.session=sesn_new", "io.bobos.project=payments", "io.bobos.role=helper"):
        assert ("--label", label) in pairs
    assert run[-6:] == ["ghcr.io/bob-sandbox/bobos-sandbox:9", "/usr/local/bin/python", "-I", "-m",
                        "bobos_sandbox.fork", "0"]
    created = [c for c in engine.calls if c[:2] == ["volume", "create"]]
    assert [c[-1] for c in created] == ["bobos-sbx-sesn_new-work", "bobos-sbx-sesn_new-home"]
    assert all("io.bobos.session=sesn_new" in c for c in created) and engine.timeout > 60


async def test_a_failed_copy_removes_the_new_volumes_and_missing_volumes_refuse() -> None:
    engine = Recorder(["bobos-sbx-sesn_src-work", "bobos-sbx-sesn_src-home"], code=1)
    m = SandboxManager("bobos-sbx", helper_image="img:1", _engine=engine)
    with pytest.raises(EngineError, match="could not be copied"):
        await m.fork("sesn_src", "sesn_new")
    removed = [c[-1] for c in engine.calls if c[:2] == ["volume", "rm"]]
    assert removed == ["bobos-sbx-sesn_new-home", "bobos-sbx-sesn_new-work"]
    engine = Recorder(["bobos-sbx-sesn_src-work"])
    m = SandboxManager("bobos-sbx", helper_image="img:1", _engine=engine)
    with pytest.raises(VolumesMissing, match="volumes are gone.*sesn_src-home"):
        await m.fork("sesn_src", "sesn_new")
    assert not [c for c in engine.calls if c[0] == "run"]
    with pytest.raises(EngineError, match="helper image"):
        await SandboxManager("bobos-sbx", _engine=Recorder(["bobos-sbx-sesn_src-work", "bobos-sbx-sesn_src-home"])).fork(
            "sesn_src", "sesn_new")
