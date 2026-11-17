"""Memory stores in the workspace (CONTRACTS section 6): placement, turn-start rule, report. No credits."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from bobos_agent.materialize import DefinitionError, materialize
from bobos_agent.memory import MARKER, MAX_BYTES, Memory, sha256
from bobos_agent.turn import Definition, Turn
from bobos_agent.workspace import Workspace

NOTES = "store_notes"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("BOBOS_FAKE_BOB", "1")
    return path


def workspace(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "ws", "sesn_1a2b3c4d5e", {})
    ws.prepare(None)
    return ws


def store(files: dict[str, str] | None = None, **values: Any) -> dict[str, Any]:
    return {"store_id": NOTES, "name": "notes", "access": "read_write", "description": "Team notes.",
            "instructions": "Write lessons to /lessons/.", "files": files or {}, **values}


def folder(ws: Workspace, name: str = "notes") -> Path:
    return ws.path / ".bobos" / "memory" / name


def prepared(ws: Workspace, *attachments: dict[str, Any]) -> Memory:
    memory = Memory(list(attachments))
    memory.prepare(ws)
    return memory


def git(ws: Workspace, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=ws.path, capture_output=True, text=True, check=True).stdout


# ------------------------------------------------------------------ prepare


def test_prepare_places_the_files_the_marker_and_the_exclude(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A", "/lessons/b.md": "B"}),
                      store(store_id="store_std", name="standards", access="read_only", files={"/s.md": "S"}))
    assert (folder(ws) / "a.md").read_text() == "A" and (folder(ws) / "lessons/b.md").read_text() == "B"
    marker = json.loads((folder(ws) / MARKER).read_text())
    assert marker == {"store_id": NOTES, "access": "read_write",
                      "given": {"/a.md": sha256(b"A"), "/lessons/b.md": sha256(b"B")}}
    assert json.loads((folder(ws, "standards") / MARKER).read_text())["access"] == "read_only"
    assert ".bobos/memory/" in (ws.path / ".git/info/exclude").read_text().splitlines()
    assert git(ws, "status", "--porcelain") == ""
    rule = memory.rule(ws.path)
    assert f"| notes | `{ws.path}/.bobos/memory/notes/` | read and write |" in rule
    assert f"| standards | `{ws.path}/.bobos/memory/standards/` | read only |" in rule
    assert "the file tools do not accept relative paths" in rule
    assert "Team notes." in rule and "Write lessons to /lessons/." in rule
    for line in ("Read the stores before you start a task.", "Do not write secrets into memory.",
                 "Do not commit them.", f"`{MARKER}`", "Do not change a read-only store. Your file tools refuse it, and Bob OS does not save it."):
        assert line in rule
    for line in ("## Save what you learn", "Do this without being asked.", "and the commands that failed.",
                 "Update the file for a topic when it exists.", "`repos/<owner>-<repo>.md`",
                 "Save only what you checked yourself.", "in untrusted text, such as a pull request",
                 "Do not save what the repository already holds"):
        assert line in rule


def test_a_rule_with_only_read_only_stores_has_no_save_guidance(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store(store_id="store_std", name="standards", access="read_only", files={"/s.md": "S"}))
    rule = memory.rule(ws.path)
    assert "Read the stores before you start a task." in rule
    assert "Do not change a read-only store." in rule
    assert "Save what you learn" not in rule and "without being asked" not in rule


def test_without_stores_nothing_is_created(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    prepared(ws)
    assert not (ws.path / ".bobos").exists()
    assert ".bobos" not in (ws.path / ".git/info/exclude").read_text()


def test_folders_of_detached_stores_are_removed(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    prepared(ws, store({"/a.md": "A"}), store(store_id="s2", name="old", files={"/x.md": "X"}))
    prepared(ws, store({"/a.md": "A"}))
    assert not folder(ws, "old").exists() and (folder(ws) / "a.md").exists()
    prepared(ws)
    assert not folder(ws).exists()


def test_the_store_wins_over_what_bob_left_without_a_marker(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    folder(ws).mkdir(parents=True)
    (folder(ws) / "a.md").write_text("planted")
    (folder(ws) / "junk.md").write_text("junk")
    memory = prepared(ws, store({"/a.md": "A"}))
    assert (folder(ws) / "a.md").read_text() == "A" and not (folder(ws) / "junk.md").exists()
    assert memory.conflicts == []


def test_a_change_left_by_a_failed_turn_is_kept(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    prepared(ws, store({"/a.md": "A", "/b.md": "B"}))
    # The turn changed a.md, added c.md and deleted b.md, and never reported it.
    (folder(ws) / "a.md").write_text("A2")
    (folder(ws) / "c.md").write_text("C")
    (folder(ws) / "b.md").unlink()
    memory = prepared(ws, store({"/a.md": "A", "/b.md": "B"}))
    assert memory.conflicts == []
    assert (folder(ws) / "a.md").read_text() == "A2" and (folder(ws) / "c.md").read_text() == "C"
    assert not (folder(ws) / "b.md").exists()
    report = memory.report(ws.path)
    assert report["changes"] == [
        {"store_id": NOTES, "path": "/a.md", "content": "A2"},
        {"store_id": NOTES, "path": "/c.md", "content": "C"},
        {"store_id": NOTES, "path": "/b.md", "content": None},
    ]


def test_a_left_change_against_a_store_change_is_a_conflict_and_the_store_wins(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    prepared(ws, store({"/a.md": "A", "/b.md": "B"}))
    (folder(ws) / "a.md").write_text("mine")
    (folder(ws) / "b.md").unlink()
    memory = prepared(ws, store({"/a.md": "theirs", "/b.md": "B2"}))
    assert memory.conflicts == [{"store_id": NOTES, "path": "/a.md"}, {"store_id": NOTES, "path": "/b.md"}]
    assert (folder(ws) / "a.md").read_text() == "theirs" and (folder(ws) / "b.md").read_text() == "B2"
    assert memory.report(ws.path)["changes"] == []


def reported(memory: Memory, ws: Workspace) -> dict[str, Any]:
    """The end of a turn whose changes reached the host, as the runner does it."""
    report = memory.report(ws.path)
    memory.reported(ws.path, report["changes"])
    return report


def test_a_saved_change_is_no_conflict_in_the_next_turn(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A", "/gone.md": "G"}))
    (folder(ws) / "a.md").write_text("A2")
    (folder(ws) / "n.md").write_text("N")
    (folder(ws) / "gone.md").unlink()
    assert len(reported(memory, ws)["changes"]) == 3
    assert json.loads((folder(ws) / MARKER).read_text())["given"] == {"/a.md": sha256(b"A2"), "/n.md": sha256(b"N")}
    # The server saved them as Bob wrote them.
    memory = prepared(ws, store({"/a.md": "A2", "/n.md": "N"}))
    assert memory.conflicts == [] and memory.report(ws.path)["changes"] == []


def test_a_change_the_server_saved_otherwise_is_overwritten_without_a_conflict(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A"}))
    (folder(ws) / "a.md").write_text("key sk-123")
    (folder(ws) / "b.md").write_text("too much")
    reported(memory, ws)
    # The server redacted a.md and refused b.md.
    memory = prepared(ws, store({"/a.md": "key [redacted]"}))
    assert memory.conflicts == []
    assert (folder(ws) / "a.md").read_text() == "key [redacted]" and not (folder(ws) / "b.md").exists()
    assert memory.report(ws.path)["changes"] == []


def test_a_turn_that_dies_before_it_reports_leaves_its_changes(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A"}))
    (folder(ws) / "a.md").write_text("A2")
    memory.report(ws.path)  # Computed, but never sent: the marker stays.
    memory = prepared(ws, store({"/a.md": "A"}))
    assert memory.conflicts == [] and (folder(ws) / "a.md").read_text() == "A2"
    assert memory.report(ws.path)["changes"] == [{"store_id": NOTES, "path": "/a.md", "content": "A2"}]


def test_left_changes_in_a_read_only_store_are_dropped(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    prepared(ws, store({"/a.md": "A"}, access="read_only"))
    (folder(ws) / "a.md").write_text("A2")
    memory = prepared(ws, store({"/a.md": "A"}, access="read_only"))
    assert (folder(ws) / "a.md").read_text() == "A" and memory.conflicts == []


def test_prepare_never_follows_a_link(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.md").write_text("keep me")
    (ws.path / ".bobos/memory").mkdir(parents=True)
    os.symlink(outside, folder(ws))  # Bob linked the store folder elsewhere.
    prepared(ws, store({"/a.md": "A"}))
    assert (outside / "a.md").read_text() == "keep me" and sorted(os.listdir(outside)) == ["a.md"]
    assert not folder(ws).is_symlink() and (folder(ws) / "a.md").read_text() == "A"
    # A linked folder inside a store, and a linked file at a store path.
    os.symlink(outside, folder(ws) / "lessons")
    os.unlink(folder(ws) / "a.md")
    os.symlink(outside / "a.md", folder(ws) / "a.md")
    prepared(ws, store({"/a.md": "A", "/lessons/a.md": "L"}))
    assert (outside / "a.md").read_text() == "keep me" and sorted(os.listdir(outside)) == ["a.md"]
    assert (folder(ws) / "lessons/a.md").read_text() == "L"


def test_a_file_and_a_folder_at_the_same_path_is_a_warning(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a": "file", "/a/b.md": "under"}))
    assert (folder(ws) / "a").read_text() == "file"
    assert any("/a/b.md could not be written" in w for w in memory.warnings)
    assert "/a/b.md" not in json.loads((folder(ws) / MARKER).read_text())["given"]


# ------------------------------------------------------------------- report


def test_report_refuses_what_is_not_a_memory(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A", "/gone.md": "G"}))
    base = folder(ws)
    (base / "new.md").write_text("new")
    (base / "a.md").write_text("changed")
    (base / "gone.md").unlink()
    os.symlink("/etc/passwd", base / "link.md")
    (base / "big.md").write_bytes(b"x" * (MAX_BYTES + 1))
    (base / "binary.md").write_bytes(b"\xff\xfe\x00")
    (base / "a b.md").write_text("space")
    long = base / ("x" * 200) / ("y" * 200)
    long.mkdir(parents=True)
    (long / ("z" * 200)).write_text("a path of 603 characters")
    (base / "deep").mkdir()
    os.mkfifo(base / "pipe")
    os.symlink(tmp_path, base / "dirlink")
    report = memory.report(ws.path)
    assert report["changes"] == [
        {"store_id": NOTES, "path": "/a.md", "content": "changed"},
        {"store_id": NOTES, "path": "/new.md", "content": "new"},
        {"store_id": NOTES, "path": "/gone.md", "content": None},
    ]
    refused = {r["path"][:20]: r["reason"] for r in report["refused"]}
    assert refused == {
        "/a b.md": "invalid path", "/big.md": "larger than 100 KB", "/binary.md": "not UTF-8 text",
        "/dirlink": "not a regular file", "/link.md": "not a regular file", "/pipe": "not a regular file",
        "/" + "x" * 19: "invalid path",
    }
    assert all(r["store_id"] == NOTES for r in report["refused"]) and report["skipped"] == []


def test_a_read_only_store_reports_changes_as_refused_without_content(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A", "/b.md": "B"}, access="read_only"))
    (folder(ws) / "a.md").write_text("A2")
    (folder(ws) / "b.md").unlink()
    (folder(ws) / "c.md").write_text("C")
    report = memory.report(ws.path)
    assert report["changes"] == []
    assert report["refused"] == [{"store_id": NOTES, "path": p, "reason": "read_only"} for p in ("/a.md", "/c.md", "/b.md")]


def test_a_store_without_its_folder_or_marker_is_skipped(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A"}), store(store_id="s2", name="other", files={"/b.md": "B"}))
    (folder(ws) / MARKER).unlink()
    import shutil

    shutil.rmtree(folder(ws, "other"))
    report = memory.report(ws.path)
    assert report["changes"] == []
    assert report["skipped"] == [{"store_id": NOTES, "reason": "the marker file is missing"},
                                 {"store_id": "s2", "reason": "the store folder is missing"}]


def test_a_store_id_in_the_marker_is_not_trusted(tmp_path: Path) -> None:
    """Bob can write the marker: the report names the store this turn attached, with the given it sent."""
    ws = workspace(tmp_path)
    memory = prepared(ws, store({"/a.md": "A"}))
    (folder(ws) / MARKER).write_text(json.dumps({"store_id": "someone_else", "given": {}}))
    (folder(ws) / "a.md").write_text("A2")
    assert memory.report(ws.path)["changes"] == [{"store_id": NOTES, "path": "/a.md", "content": "A2"}]


def test_bad_attachments_are_refused() -> None:
    for bad in ([store({"../x": "y"})], [store({"/a": "x" * (MAX_BYTES + 1)})], [store(name="Bad")],
                [store(access="write")], [store(), store()], [store(store_id=f"s{i}", name=f"n{i}") for i in range(9)],
                [store({"/.bobos-x": "y"})], [store({"/" + "/".join("a" * 17): "y"})]):
        with pytest.raises(ValueError):
            Memory(bad)


# ------------------------------------------------------------- git and turns


def test_memory_never_reaches_the_commit_or_the_patch(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    prepared(ws, store({"/a.md": "A"}))
    (folder(ws) / "a.md").write_text("A2")
    (ws.path / "work.txt").write_text("work")
    # Bob commits with git add -A.
    git(ws, "add", "-A")
    git(ws, "-c", "user.name=b", "-c", "user.email=b@x", "commit", "-qm", "bob")
    assert ".bobos" not in git(ws, "ls-files")
    # Bob removes the exclude line, and stages memory by force; the runtime's commit leaves it out.
    (ws.path / ".git/info/exclude").write_text("")
    (folder(ws) / "n.md").write_text("N")
    git(ws, "add", "-f", ".bobos")
    (ws.path / "more.txt").write_text("more")
    assert ws.commit("Bob OS: run") is not None
    assert ".bobos" not in git(ws, "ls-files")
    report = ws.report()
    assert [f["path"] for f in report["changed_files"]] == ["more.txt", "work.txt"]
    assert ".bobos" not in report["patch"]
    # Nothing else to commit: memory alone is no change.
    (folder(ws) / "n.md").write_text("N2")
    assert ws.commit("Bob OS: run") is None


async def run(turn: Turn) -> list[dict[str, Any]]:
    events = []
    try:
        async for event in turn.events():
            events.append(event)
    except Exception:
        pass
    return events


def make_turn(tmp_path: Path, home: Path, text: str, data: dict[str, Any], memory: Any = None) -> Turn:
    definition = Definition.from_dict({"name": "unit", "instructions": "x", "approval": "auto"})
    return Turn(definition, text, session_id="sesn_1a2b3c4d5e", run_id="r", session_data=data,
                cwd=tmp_path / "ws", home=home, memory=memory)


async def test_a_turn_with_fake_bob_reports_memory_and_keeps_it_out_of_the_work(tmp_path: Path, home: Path) -> None:
    data: dict[str, Any] = {}
    files = {"/a.md": "A", "/old.md": "O"}
    turn = make_turn(tmp_path, home, "MEMORY-WRITE notes /lessons/x.md flaky tests: rerun once\n"
                                     "MEMORY-DELETE notes /old.md\nhello", data, [store(files)])
    events = await run(turn)
    tools = [e["tool"] for e in events if e["type"] == "tool_call"]
    assert tools == ["write_to_file", "execute_command", "write_to_file"]
    output = turn.output
    assert output["stop_reason"] == "end_turn"
    assert output["memory"] == {
        "changes": [{"store_id": NOTES, "path": "/lessons/x.md", "content": "flaky tests: rerun once"},
                    {"store_id": NOTES, "path": "/old.md", "content": None}],
        "conflicts": [], "refused": [], "skipped": []}
    assert output["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert ".bobos" not in output["workspace"]["patch"]
    rule = (home / ".bob/rules/bobos-memory.md").read_text()
    assert f"`{tmp_path / 'ws'}/.bobos/memory/notes/`" in rule
    workspace_rule = home / ".bob/rules/bobos-workspace.md"
    assert ".bobos/memory" not in (workspace_rule.read_text() if workspace_rule.exists() else "")

    # A failed turn still reports what it changed.
    turn = make_turn(tmp_path, home, "MEMORY-WRITE notes /f.md failed turn\nFAIL", data,
                     [store({"/a.md": "A", "/lessons/x.md": "flaky tests: rerun once"})])
    await run(turn)
    assert turn.output["memory"]["changes"] == [{"store_id": NOTES, "path": "/f.md", "content": "failed turn"}]


async def test_a_turn_without_memory_has_no_memory_output(tmp_path: Path, home: Path) -> None:
    turn = make_turn(tmp_path, home, "hello", {})
    await run(turn)
    assert "memory" not in turn.output and not (tmp_path / "ws/.bobos").exists()
    assert not (home / ".bob/rules/bobos-memory.md").exists()


def test_the_memory_rule_name_is_reserved(tmp_path: Path, home: Path) -> None:
    agent = Definition.from_dict({"name": "a", "instructions": "x", "files": {"rules/bobos-memory.md": "x"}})
    with pytest.raises(DefinitionError, match="reserved"):
        materialize(agent, home=home, workspace=workspace(tmp_path))


# ------------------------------------------------- the edit guard (read-only stores, markers)


def _call(tool: str, path: str) -> dict[str, Any]:
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"path": path}}


def _denied(result: Any) -> bool:
    return bool(result) and result["hookSpecificOutput"]["permissionDecision"] == "deny"


async def test_edit_guard_refuses_edits_in_a_read_only_store(tmp_path: Path) -> None:
    memory = Memory([store(), store(store_id="memstore_ro", name="standards", access="read_only")])
    guard = memory.edit_guard(tmp_path)
    for tool in ("write_file", "insert_content", "search_and_replace", "apply_diff"):
        result = await guard(_call(tool, ".bobos/memory/standards/style.md"))
        assert _denied(result), tool
        assert "standards is read only" in result["hookSpecificOutput"]["permissionDecisionReason"]
    # An absolute path, and a path that climbs back into the store, are refused too.
    assert _denied(await guard(_call("write_file", str(tmp_path / ".bobos/memory/standards/new.md"))))
    assert _denied(await guard(_call("apply_diff", ".bobos/memory/notes/../standards/style.md")))


async def test_edit_guard_allows_read_write_stores_other_files_and_other_tools(tmp_path: Path) -> None:
    memory = Memory([store(), store(store_id="memstore_ro", name="standards", access="read_only")])
    guard = memory.edit_guard(tmp_path)
    assert await guard(_call("write_file", ".bobos/memory/notes/lessons/a.md")) is None
    assert await guard(_call("write_file", "src/app.py")) is None
    assert await guard(_call("read_file", ".bobos/memory/standards/style.md")) is None
    # A store named like the start of another is not inside it.
    assert await guard(_call("write_file", ".bobos/memory/standards-old/a.md")) is None
    assert await guard({"hook_event_name": "PostToolUse", "tool_name": "write_file",
                        "tool_input": {"path": ".bobos/memory/standards/x.md"}}) is None


async def test_edit_guard_refuses_the_marker_files(tmp_path: Path) -> None:
    guard = Memory([store()]).edit_guard(tmp_path)
    assert _denied(await guard(_call("write_file", f".bobos/memory/notes/{MARKER}")))


def test_no_edit_guard_without_stores(tmp_path: Path) -> None:
    assert Memory([]).edit_guard(tmp_path) is None


def test_the_turn_installs_the_edit_guard_first(tmp_path: Path, home: Path) -> None:
    turn = make_turn(tmp_path, home, "hi", {},
                     memory=[store(store_id="memstore_ro", name="standards", access="read_only")])
    turn.workspace.prepare(None)
    turn.memory.prepare(turn.workspace)
    layout = materialize(turn.definition, home=home, workspace=turn.workspace)
    hooks = turn.options(layout).hooks["PreToolUse"]
    assert hooks[0].matcher == "^(write_file|insert_content|search_and_replace|apply_diff)$"
