"""What a session adds to the workspace: nothing from bob-agent-sdk, and a rule that names the rest. No credits."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from bob_agent_sdk._hooks import bridge_group

from bobos_agent import fake
from bobos_agent.materialize import DefinitionError, materialize
from bobos_agent.turn import Definition, Turn
from bobos_agent.workspace import Workspace

RULE = ".bob/rules/bobos-workspace.md"
GLOBAL_SETTINGS = ".bob/settings/settings.json"
SUBAGENT = {"agents/test-runner.md": "---\nname: test-runner\ndescription: d\n---\nRun tests."}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("BOBOS_FAKE_BOB", "1")
    return path


def workspace(tmp_path: Path, files: dict[str, str] | None = None) -> Workspace:
    """A session workspace whose base commit holds `files` (the 'repository')."""
    root = tmp_path / "ws"
    for name, text in (files or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    ws = Workspace(root, "sesn_1a2b3c4d5e", {})
    ws.prepare(None)
    return ws


def untracked(root: Path) -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--ignored", "--untracked-files=all"],
                         cwd=root, capture_output=True, text=True).stdout
    return sorted(line[3:] for line in out.splitlines())


async def run_turns(root: Path, home: Path, count: int, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Run `count` fake turns. Returns, per turn, what the workspace and HOME held while Bob ran."""
    seen: list[dict[str, Any]] = []
    real = fake._turn

    async def turn(prompt: str, options: Any, *args: Any) -> Any:
        settings = home / GLOBAL_SETTINGS
        seen.append({
            "workspace": untracked(root),
            "hooks": json.loads(settings.read_text()).get("hooks", {}) if settings.exists() else {},
        })
        async for message in real(prompt, options, *args):
            yield message

    monkeypatch.setattr(fake, "_turn", turn)
    data: dict[str, Any] = {}
    for n in range(1, count + 1):
        session = Turn(Definition(instructions="T", approval="auto"), f"turn {n}", session_id="sesn_files001",
                       run_id=f"r{n}", session_data=data, cwd=root, home=home)
        async for _ in session.events():
            pass
        changed = [f["path"] for f in session.output["workspace"]["changed_files"]]
        assert changed == [f"fake-{i}.txt" for i in range(1, n + 1)]
    return seen


async def test_the_sdk_writes_nothing_to_the_workspace(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    seen = await run_turns(root, home, 3, monkeypatch)
    for during in seen:
        # Earlier turns' fake files are committed; nothing else is in the workspace.
        assert during["workspace"] == []
        assert during["hooks"]["PreToolUse"] == [bridge_group()]  # The bridge is global.
    assert not (root / ".bob").exists() and untracked(root) == []
    # After the turn the bridge (in a file the SDK created) and the SDK's bookkeeping are gone.
    assert not (home / GLOBAL_SETTINGS).exists()
    assert not list((home / ".bob-agent-sdk" / "workspaces").glob("*/sessions/*.json"))


async def test_a_leftover_from_the_old_in_workspace_sdk_is_cleaned_up(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A turn under the earlier SDK was killed: its bridge and manifest are in the workspace.
    root = tmp_path / "ws"
    ws = Workspace(root, "sesn_files002", {})
    ws.prepare(None)
    ws.exclude("/.bob/.bob-agent-sdk/", "/.bob/settings.json")  # as the runtime did then
    (root / ".bob" / ".bob-agent-sdk" / "sessions").mkdir(parents=True)
    (root / ".bob" / "settings.json").write_text(json.dumps({"hooks": {"Stop": [bridge_group()]}}))
    manifest = {"pid": 1, "dirs": [".bob"],
                "resources": [{"kind": "hooks", "path": ".bob/settings.json", "created_file": True}]}
    (root / ".bob" / ".bob-agent-sdk" / "sessions" / "0123456789abcdef.json").write_text(json.dumps(manifest))
    data: dict[str, Any] = {"bobos": ws.state}
    turn = Turn(Definition(instructions="T", approval="auto"), "hello", session_id="sesn_files002",
                session_data=data, cwd=root, home=home)
    async for _ in turn.events():
        pass
    assert not (root / ".bob").exists()
    assert [f["path"] for f in turn.output["workspace"]["changed_files"]] == ["fake-1.txt"]


def test_rule_names_the_subagent_and_bobs_plugins_folder(tmp_path: Path, home: Path) -> None:
    ws = workspace(tmp_path, {"README": "hi\n"})
    materialize(Definition(instructions="T", files=SUBAGENT, subagents=["test-runner"]), home=home, workspace=ws)
    rule = (home / RULE).read_text()
    assert "- `.bob/agents/test-runner.md`\n" in rule and "- `.bob/plugins/`\n" in rule
    assert "find" in rule and "bob-agent-sdk" not in rule and "settings.json" not in rule


def test_no_rule_when_the_repository_has_its_own_plugins(tmp_path: Path, home: Path) -> None:
    ws = workspace(tmp_path, {".bob/plugins/p/plugin.json": "{}"})
    materialize(Definition(instructions="T"), home=home, workspace=ws)
    assert not (home / RULE).exists()


def test_the_rule_name_is_reserved(tmp_path: Path, home: Path) -> None:
    with pytest.raises(DefinitionError, match="reserved"):
        materialize(Definition(files={"rules/bobos-workspace.md": "x"}), home=home, workspace=workspace(tmp_path))
