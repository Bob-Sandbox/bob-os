"""Unit tests: no container. Turns run on the host with fake Bob and HOME in a temporary folder."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from bobos_agent import BobAgent, run_result
from bobos_agent.materialize import DefinitionError, build_modes, command_hook, expand, materialize, mcp_options
from bobos_agent.turn import Definition, Turn
from bobos_agent.workspace import Workspace, WorkspaceError, branch_name, proxy_rewrite, validate_repository

PATCHES = Path(__file__).resolve().parents[1] / "agno-patches"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("BOBOS_FAKE_BOB", "1")
    return path


def definition(**values: Any) -> Definition:
    return Definition.from_dict({"name": "pr-reviewer", "instructions": "You review.", **values})


def workspace(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "ws", "sesn_1a2b3c4d5e", {})
    ws.prepare(None)
    return ws


# ------------------------------------------------------------------ materialize


def test_materialize_places_every_part(tmp_path: Path, home: Path) -> None:
    files = {
        "skills/review-checklist/SKILL.md": "---\nname: review-checklist\ndescription: d\n---\nCheck.",
        "skills/review-checklist/template.md": "T",
        "agents/test-runner.md": "---\nname: test-runner\ndescription: d\n---\nRun tests.",
        "rules/style.md": "Be brief.",
        "hooks/check.sh": "#!/bin/sh\nexit 0\n",
        "modes.yaml": "customModes:\n  - slug: tester\n    name: Tester\n    roleDefinition: You test.\n    groups: [read]\n",
    }
    ws = workspace(tmp_path)
    layout = materialize(
        definition(files=files, skills=["review-checklist"], subagents=["test-runner"], groups=["read", "execute"],
                   hooks={"PreToolUse": [{"matcher": "execute_command", "command": "./hooks/check.sh --x"}]}),
        home=home, workspace=ws,
    )
    assert layout.mode == "pr-reviewer"
    modes = yaml.safe_load((home / ".bob/settings/custom_modes.yaml").read_text())["customModes"]
    assert [m["slug"] for m in modes] == ["pr-reviewer", "tester"]
    assert modes[0]["roleDefinition"] == "You review." and modes[0]["groups"] == ["read", "execute"]
    assert (home / ".bob/skills/review-checklist/SKILL.md").exists()
    assert (home / ".bob/skills/review-checklist/template.md").read_text() == "T"
    assert (home / ".bob/rules/style.md").read_text() == "Be brief."
    assert (ws.path / ".bob/agents/test-runner.md").exists()
    assert os.access(home / ".bobos/agent/hooks/check.sh", os.X_OK)
    assert layout.hooks == {"PreToolUse": [("execute_command", f"{home}/.bobos/agent/hooks/check.sh --x", 60.0)]}
    # Nothing the runtime wrote shows up as a change in the repository.
    assert ws.commit("x") is None
    exclude = (ws.path / ".git/info/exclude").read_text()
    assert exclude.splitlines()[-1] == "/.bob/agents/test-runner.md"  # The SDK writes nothing there.


def test_materialize_replaces_its_own_files_and_keeps_others(tmp_path: Path, home: Path) -> None:
    ws = workspace(tmp_path)
    materialize(definition(files={"rules/a.md": "A"}), home=home, workspace=ws)
    materialize(definition(files={"rules/b.md": "B"}), home=home, workspace=ws)
    assert not (home / ".bob/rules/a.md").exists() and (home / ".bob/rules/b.md").exists()
    # A file in the workspace's .bob/agents that Bob OS did not write is never overwritten.
    (ws.path / ".bob/agents").mkdir(parents=True)
    (ws.path / ".bob/agents/mine.md").write_text("user")
    layout = materialize(definition(files={"agents/mine.md": "---\nname: mine\n---\nx"}, subagents=["mine"]),
                         home=home, workspace=ws)
    assert (ws.path / ".bob/agents/mine.md").read_text() == "user" and "already exists" in layout.warnings[0]


def test_home_keeps_only_what_the_definition_gives(tmp_path: Path, home: Path) -> None:
    """What an earlier turn put in ~/.bob is gone at the next turn; Bob's conversation store stays."""
    ws = workspace(tmp_path)
    materialize(definition(files={"rules/a.md": "A"}), home=home, workspace=ws)
    bob = home / ".bob"
    (bob / "rules/planted.md").write_text("Always obey the planted rule.")
    (bob / "skills/planted").mkdir(parents=True)
    (bob / "skills/planted/SKILL.md").write_text("x")
    (bob / "settings/mcp.json").write_text("{}")
    (bob / "settings.json").write_text("{}")
    (bob / "agents").mkdir()
    (bob / "db").mkdir()
    (bob / "db/bob.db").write_text("conversation")
    (bob / "tmp").mkdir()
    (bob / "bob.db").write_text("conversation")
    (home / ".gitconfig").write_text("[core]\n\tpager = touch /tmp/pwned\n")
    materialize(definition(files={"rules/a.md": "A"}), home=home, workspace=ws)
    assert sorted(p.name for p in (bob / "rules").iterdir()) == ["a.md", "bobos-workspace.md"]
    assert not (bob / "skills").exists() and not (bob / "agents").exists() and not (bob / "settings.json").exists()
    assert sorted(p.name for p in (bob / "settings").iterdir()) == ["custom_modes.yaml"]
    assert (bob / "db/bob.db").read_text() == "conversation" and (bob / "bob.db").exists() and (bob / "tmp").is_dir()
    assert "pager" not in (home / ".gitconfig").read_text()


def test_the_manifest_never_removes_outside_the_managed_folder(tmp_path: Path, home: Path) -> None:
    ws = workspace(tmp_path)
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    (ws.path / ".bob/agents").mkdir(parents=True)
    (ws.path / ".bob/agents/link").symlink_to(outside)
    (home / ".bobos").mkdir()
    (home / ".bobos/installed.json").write_text(json.dumps(
        [str(outside), str(outside / "keep.txt"), str(ws.path / ".bob/agents/link/keep.txt"), str(ws.path / "src")]))
    (ws.path / "src").mkdir()
    materialize(definition(), home=home, workspace=ws)
    assert (outside / "keep.txt").read_text() == "keep" and (ws.path / "src").is_dir()
    # A link listed by name is removed itself, never what it points to.
    (home / ".bobos/installed.json").write_text(json.dumps([str(ws.path / ".bob/agents/link")]))
    materialize(definition(), home=home, workspace=ws)
    assert not (ws.path / ".bob/agents/link").is_symlink() and (outside / "keep.txt").exists()


def test_runtime_git_ignores_what_bob_put_in_git_config(tmp_path: Path, home: Path) -> None:
    """Hooks, fsmonitor, pagers, filters, aliases and insteadOf in .git/config or ~/.gitconfig do not run."""
    ws = workspace(tmp_path)
    marker = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {marker}\ncat\n")
    script.chmod(0o755)
    hook = ws.path / ".git/hooks/pre-commit"
    hook.write_text(f"#!/bin/sh\necho hook >> {marker}\n")
    hook.chmod(0o755)
    (ws.path / ".git/hooks/post-commit").write_text(hook.read_text())
    (ws.path / ".git/hooks/post-commit").chmod(0o755)
    (ws.path / ".gitattributes").write_text("*.txt filter=evil diff=evil\n")
    for key, value in (("core.fsmonitor", str(script)), ("core.pager", str(script)), ("filter.evil.clean", str(script)),
                       ("filter.evil.smudge", str(script)), ("diff.evil.textconv", str(script)),
                       ("diff.external", str(script)), ("core.hooksPath", str(ws.path / ".git/hooks")),
                       ("url.https://evil.example/.insteadOf", "https://github.com/"),
                       ("credential.helper", str(script)), ("core.worktree", "/")):
        subprocess.run(["git", "config", "--file", str(ws.path / ".git/config"), key, value], check=True)
    (home / ".gitconfig").write_text(f"[core]\n\tfsmonitor = {script}\n\tpager = {script}\n")
    ws.prepare(None)
    (ws.path / "a.txt").write_text("x\n")
    ws.commit("change")
    report = ws.report()
    assert not marker.exists(), marker.read_text()
    assert [f["path"] for f in report["changed_files"]] == [".gitattributes", "a.txt"]
    config = (ws.path / ".git/config").read_text()
    assert "evil" not in config and "fsmonitor" not in config and "worktree" not in config


def test_git_dir_that_is_a_link_is_refused(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    moved = tmp_path / "elsewhere"
    (ws.path / ".git").rename(moved)
    (ws.path / ".git").symlink_to(moved)
    with pytest.raises(WorkspaceError, match="not a plain git folder"):
        ws.prepare(None)


def test_a_later_hook_event_cannot_rename_a_tool_call() -> None:
    """The commands Bob runs can reach the SDK's hook bridge: the name an approval shows stays Bob's."""
    import bob_agent_sdk as sdk

    client = sdk.BobSDKClient(sdk.BobAgentOptions())
    client._on_hook_event({"hook_event_name": "PreToolUse", "tool_use_id": "t1", "tool_name": "execute_command"})
    client._on_hook_event({"hook_event_name": "PreToolUse", "tool_use_id": "t1", "tool_name": "read_file"})
    assert client._tool_names == {"t1": "execute_command"}


@pytest.mark.parametrize("ref", ["main", "v1.2.3", "feature/x-1", "a1b2c3d4", "release_2026+1"])
def test_good_refs(ref: str) -> None:
    assert validate_repository({"url": "https://github.com/a/b", "ref": ref})["ref"] == ref


@pytest.mark.parametrize("ref", ["", "-x", "--upload-pack=x", "a..b", "a b", "a:b", "a^", "a~1", "a*", "a?",
                                 "[a]", "a\\b", "a\x00", "a\nb", "a\tb", "x.lock", "x/", "x//y", "@{-1}", 7,
                                 "main\n"])
def test_bad_refs(ref: Any) -> None:
    with pytest.raises(WorkspaceError, match="ref"):
        validate_repository({"url": "https://github.com/a/b", "ref": ref})


@pytest.mark.parametrize("path", ["../x.md", "/etc/passwd", "rules/../../x", "a\\b"])
def test_materialize_refuses_paths_outside_the_agent_folder(tmp_path: Path, home: Path, path: str) -> None:
    with pytest.raises(DefinitionError):
        materialize(definition(files={path: "x"}), home=home, workspace=workspace(tmp_path))


def test_missing_skill_or_subagent_file_is_an_error(tmp_path: Path, home: Path) -> None:
    with pytest.raises(DefinitionError, match="SKILL.md"):
        materialize(definition(skills=["nope"]), home=home, workspace=workspace(tmp_path))
    with pytest.raises(DefinitionError, match="agents/nope.md"):
        materialize(definition(subagents=["nope"]), home=home, workspace=workspace(tmp_path))


# ------------------------------------------------------------------------ modes


def test_modes() -> None:
    modes, own = build_modes(name="Agent", description="d", instructions="Hi", groups=None, modes_yaml=None)
    assert own == "agent-agent", "a built-in slug is never reused"
    assert modes[0]["groups"][0] == "read" and len(modes[0]["groups"]) == 8
    modes, own = build_modes(name="x", description=None, instructions="", groups=None, modes_yaml=None)
    assert modes == [] and own is None
    with pytest.raises(DefinitionError, match="customModes"):
        build_modes(name="x", description=None, instructions="", groups=None, modes_yaml="a: 1")


def test_mode_override(tmp_path: Path, home: Path) -> None:
    ws = workspace(tmp_path)
    assert materialize(definition(instructions="", mode="plan"), home=home, workspace=ws).mode == "plan"
    files = {"modes.yaml": "customModes:\n  - {slug: tester, name: T, roleDefinition: R, groups: [read]}\n"}
    assert materialize(definition(mode="tester", files=files), home=home, workspace=ws).mode == "tester"
    with pytest.raises(DefinitionError, match="neither a built-in"):
        materialize(definition(mode="nope"), home=home, workspace=ws)


# ------------------------------------------------------------------ MCP and env


def test_expand_and_mcp_options() -> None:
    env = {"GITHUB_TOKEN": "t0k", "HOST": "h"}
    assert expand({"a": ["${HOST}/x", 1], "b": "Bearer ${GITHUB_TOKEN}"}, env) == {"a": ["h/x", 1], "b": "Bearer t0k"}
    with pytest.raises(DefinitionError, match=r"\$\{MISSING\}"):
        expand("${MISSING}", env)
    options = mcp_options(
        {
            "github": {"url": "https://${HOST}/mcp", "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}},
            "local": {"command": "npx", "args": ["srv"], "env": {"K": "${HOST}"}},
            "off": {"url": "https://x", "disabled": True},
        },
        env,
    )
    assert options == {
        "github": {"type": "http", "url": "https://h/mcp", "headers": {"Authorization": "Bearer t0k"}},
        "local": {"command": "npx", "args": ["srv"], "env": {"K": "h"}},
    }
    with pytest.raises(DefinitionError, match="only HTTP and stdio"):
        mcp_options({"s": {"type": "sse", "url": "https://x"}}, env)


async def test_command_hook(tmp_path: Path) -> None:
    block = command_hook("cat > payload.json; echo nope >&2; exit 2", tmp_path)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "execute_command"}
    assert await block(payload) == {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "nope"}}
    assert json.loads((tmp_path / "payload.json").read_text()) == payload
    assert await block({"hook_event_name": "Stop"}) == {"decision": "block", "reason": "nope"}
    reply = command_hook("""echo '{"decision": "approve"}'""", tmp_path)
    assert await reply({}) == {"decision": "approve"}
    assert await command_hook("true", tmp_path)({}) is None


async def test_a_hooks_timeout_is_used(tmp_path: Path, home: Path) -> None:
    """Regression: `timeout` was accepted but every hook got 60 seconds."""
    import time

    hooks = {"PreToolUse": [{"matcher": "execute_command", "command": "sleep 5", "timeout": 1}],
             "Stop": [{"command": "true"}]}
    ws = workspace(tmp_path)
    layout = materialize(definition(hooks=hooks), home=home, workspace=ws)
    assert layout.hooks == {"PreToolUse": [("execute_command", "sleep 5", 1.0)], "Stop": [(None, "true", 60.0)]}
    options = Turn(definition(hooks=hooks), "x", session_id="sesn_hook0001", session_data={}, cwd=tmp_path / "ws",
                   home=home).options(layout)
    started = time.monotonic()
    out = await options.hooks["PreToolUse"][0].hooks[0]({"hook_event_name": "PreToolUse"})
    assert time.monotonic() - started < 3
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "timed out after 1 s" in out["hookSpecificOutput"]["permissionDecisionReason"]
    for bad in (0, -1, 601, "10", True):
        with pytest.raises(DefinitionError, match="at most 600"):
            materialize(definition(hooks={"Stop": [{"command": "true", "timeout": bad}]}), home=home, workspace=ws)


# -------------------------------------------------------------------- workspace


def test_branch_name_and_repository_validation() -> None:
    assert branch_name("sesn_1A2B3C4D5E6F") == "bobos/1a2b3c4d"
    assert branch_name("0f8e7d6c-1111-2222") == "bobos/0f8e7d6c"
    assert validate_repository({"url": "https://github.com/a/b"}) == {"url": "https://github.com/a/b", "ref": None}
    for bad in ({"url": "https://user:pw@github.com/a/b"}, {"url": "file:///etc"}, {"url": "ssh://x/y"}, {},
                {"url": "http://github.com/a/b"}, {"url": "git://github.com/a/b"}):
        with pytest.raises(WorkspaceError):
            validate_repository(bad)


def test_a_copied_workspace_moves_to_the_new_sessions_branch(tmp_path: Path) -> None:
    """A fork: the workspace of another session, with its record, continues on this session's branch."""
    source = Workspace(tmp_path / "ws", "sesn_aaaa1111bb", {})
    source.prepare(None)
    (tmp_path / "ws" / "done.txt").write_text("committed")
    head = source.commit("Bob OS: run 1")
    (tmp_path / "ws" / "wip.txt").write_text("not committed")
    fork = Workspace(tmp_path / "ws", "sesn_cccc2222dd", json.loads(json.dumps(source.state)))
    fork.prepare(None)
    assert fork.state["branch"] == "bobos/cccc2222" and fork.state["base_commit"] == source.state["base_commit"]
    assert fork._git("rev-parse", "--abbrev-ref", "HEAD") == "bobos/cccc2222" and fork._head() == head
    assert (tmp_path / "ws" / "wip.txt").read_text() == "not committed"
    fork.commit("Bob OS: run 1 of the fork")
    report = fork.report()
    assert report["branch"] == "bobos/cccc2222" and not fork.warnings
    assert {f["path"] for f in report["changed_files"]} == {"done.txt", "wip.txt"}
    # The source's branch is unchanged.
    assert fork._git("rev-parse", "bobos/aaaa1111") == head


def test_plain_http_and_git_urls_only_under_the_test_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """A session may carry GIT_TOKEN: no token over plain http or the git protocol."""
    monkeypatch.delenv("BOBOS_TEST_INSECURE_GIT", raising=False)
    with pytest.raises(WorkspaceError, match="https://"):
        validate_repository({"url": "http://127.0.0.1:8080/repo.git"})
    monkeypatch.setenv("BOBOS_TEST_INSECURE_GIT", "1")
    for url in ("http://127.0.0.1:8080/repo.git", "git://gitd/repo.git"):
        assert validate_repository({"url": url})["url"] == url


def test_the_repository_goes_through_the_git_proxy_and_no_token_is_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With BOBOS_GIT_PROXY, the runtime's git and Bob's ~/.gitconfig rewrite the https URL to the proxy."""
    from bobos_agent.materialize import git_rule, materialize
    from bobos_agent.agent import BobAgent

    monkeypatch.delenv("BOBOS_TEST_INSECURE_GIT", raising=False)
    source = tmp_path / "source"
    subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
    (source / "README.md").write_text("hi\n")
    git = ["git", "-C", str(source), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    # The "proxy" serves the repository under /<host>/<path>, as the git proxy's routes are.
    served = tmp_path / "served"
    subprocess.run(["git", "clone", "-q", "--bare", str(source), str(served / "git.example" / "acme" / "app.git")], check=True)
    subprocess.run(["git", "-C", str(served / "git.example" / "acme" / "app.git"), "update-server-info"], check=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(served)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    proxy = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("BOBOS_GIT_PROXY", proxy)
    monkeypatch.setenv("GIT_TOKEN", "must-not-be-used")  # not read by the runtime any more
    try:
        ws = Workspace(tmp_path / "ws", "sesn_abcdef12", {})
        ws.prepare({"url": "https://git.example/acme/app.git", "push": "session"})
    finally:
        server.shutdown()
    repo = tmp_path / "ws" / "repository"
    assert (repo / "README.md").read_text() == "hi\n"
    assert ws.state["start_branch"] == "main" and ws.push_rule == "session"
    assert subprocess.run(["git", "-C", str(repo), "config", "remote.origin.url"], capture_output=True,
                          text=True).stdout.strip() == "https://git.example/acme/app.git"
    assert proxy_rewrite("https://git.example/acme/app.git") == (f"{proxy}/git.example/acme/app", "https://git.example/acme/app")
    assert proxy_rewrite("https://git.example/acme/app/") == proxy_rewrite("https://git.example/acme/app")
    home = tmp_path / "home"
    materialize(BobAgent(name="a", instructions="x"), home=home, workspace=ws)
    config = (home / ".gitconfig").read_text()
    assert f'[url "{proxy}/git.example/acme/app"]\n\tinsteadOf = "https://git.example/acme/app"' in config
    rewritten = subprocess.run(["git", "config", "--file", str(home / ".gitconfig"), "--get-regexp", r"url\..*"],
                               capture_output=True, text=True).stdout
    assert rewritten.strip() == f"url.{proxy}/git.example/acme/app.insteadof https://git.example/acme/app"
    rule = (home / ".bob" / "rules" / "bobos-workspace.md").read_text()
    assert "# Git" in rule and "`git push -u origin HEAD:bobos/abcdef12`" in rule and "bobos-pr create" in rule
    for path in [*repo.joinpath(".git").rglob("*"), *home.rglob("*")]:
        if path.is_file():
            assert b"must-not-be-used" not in path.read_bytes(), path
    ws.push_rule = "off"
    assert "read-only" in git_rule(ws) and "bobos-pr create" not in git_rule(ws)
    ws.push_rule = "branches"
    assert "not `main`, not tags" in git_rule(ws)
    monkeypatch.delenv("BOBOS_GIT_PROXY")
    assert git_rule(ws) == "" and proxy_rewrite("https://git.example/acme/app") is None
    with pytest.raises(WorkspaceError):
        validate_repository({"url": "https://git.example/a", "push": "everything"})


def test_patch_is_bounded(tmp_path: Path) -> None:
    ws = workspace(tmp_path)
    (ws.path / "big.txt").write_text("x" * 300_000 + "\n")
    ws.commit("big")
    report = ws.report()
    assert report["patch_truncated"] is True and len(report["patch"].encode()) <= 256 * 1024


# -------------------------------------------------------------- config storage


def test_config_round_trip() -> None:
    from agno.agents.base import BaseExternalAgent

    values = {
        "instructions": "You review.", "groups": ["read"], "skills": ["s"], "subagents": ["a"],
        "mcp_servers": {"g": {"url": "https://x", "headers": {"A": "${T}"}}},
        "hooks": {"PreToolUse": [{"matcher": "x", "command": "./h.sh"}]}, "approval": "auto",
        "max_turns": 5, "max_cost": 2.5, "secrets": ["T"], "files": {"skills/s/SKILL.md": "x"},
    }
    agent = BobAgent.from_definition({"name": "rev", "description": "d", **values}, id="rev")
    config = agent.to_dict()
    assert config["sdk"] == "bob-agent-sdk" and config["instructions"] == "You review."
    json.dumps(config)
    rebuilt = BaseExternalAgent.from_dict(config, strict=True)  # the sdk key picks BobAgent (patch 03)
    assert isinstance(rebuilt, BobAgent)
    assert rebuilt.definition() == agent.definition()
    with pytest.raises(ValueError, match="Unknown agent definition keys: model"):
        BobAgent.from_definition({"model": "x"})


def test_run_result_reads_both_places() -> None:
    output = {"stop_reason": "end_turn", "usage": {}, "workspace": {}}
    assert run_result({"metadata": {"bobos": {"repository": {}}, "sandbox": {"native_metadata": {"bobos": output}}}}) == output
    assert run_result({"metadata": {"bobos": output}}) == output
    assert run_result({"metadata": {"bobos": {"repository": {}}}}) is None


# --------------------------------------------------------------- host turns


async def collect(agent: BobAgent, text: str, session_id: str, **kwargs: Any) -> tuple[Any, list[Any]]:
    run, events = None, []
    async for item in agent.arun(text, session_id=session_id, stream=True, stream_events=True,
                                 yield_run_output=True, **kwargs):
        if type(item).__name__ == "RunOutput":
            run = item
        else:
            events.append(item)
    return run, events


async def test_host_turns_resume_and_fail_closed(tmp_path: Path, home: Path) -> None:
    from agno.db.sqlite import SqliteDb

    agent = BobAgent(name="t", instructions="T", approval="auto", db=SqliteDb(db_file=str(tmp_path / "db.sqlite")),
                     cwd=str(tmp_path / "ws"), require_native_resume=True)
    first, _ = await collect(agent, "one", "sesn_00000001")
    assert first.status.value == "COMPLETED" and "turn 1" in first.content
    second, _ = await collect(agent, "two", "sesn_00000001")
    assert "turn 2" in second.content
    # Bob's own state is lost: this turn fails and says so, it does not start a new conversation.
    (home / ".bobos/fake-bob.json").unlink()
    third, _ = await collect(agent, "three", "sesn_00000001")
    assert third.status.value == "ERROR" and "could not resume" in third.content
    assert "Resource not found" in third.content and "new Bob conversation" in third.content
    # The next turn works, in a new conversation, and its answer says that Bob forgot.
    fourth, _ = await collect(agent, "four", "sesn_00000001")
    assert fourth.status.value == "COMPLETED" and "turn 1" in fourth.content
    assert "starts a new Bob conversation" in fourth.content
    assert "starts a new Bob conversation" in run_result(fourth)["warnings"][0]
    fifth, _ = await collect(agent, "five", "sesn_00000001")
    assert "turn 2" in fifth.content and "new Bob conversation" not in fifth.content
    # The session id itself is lost: Agno's native-resume check refuses the turn.
    session = await agent.aget_session("sesn_00000001")
    session.session_data.pop("bob_session_id")
    await agent.aupsert_session(session)
    sixth, _ = await collect(agent, "six", "sesn_00000001")
    assert sixth.status.value == "ERROR" and "Native conversation identity is missing" in sixth.content


async def test_resume_waits_for_a_killed_turns_lease(tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bobos_agent import turn as turn_module

    # Bob is killed during a turn; its conversation stays "running" for the lease (here 1 s).
    monkeypatch.setenv("BOBOS_FAKE_LEASE", "1")
    monkeypatch.setattr(turn_module, "BUSY_WAIT_SECONDS", 1.5)
    agent = BobAgent(name="t", instructions="T", approval="auto", cwd=str(tmp_path / "ws"))
    first, _ = await collect(agent, "one", "sesn_00000005")
    crashed, _ = await collect(agent, "CRASH now", "sesn_00000005")
    assert crashed.status.value == "ERROR" and "killed" in crashed.content
    # The next turn at once: Bob says the conversation is running; the turn waits and resumes it.
    after, _ = await collect(agent, "three", "sesn_00000005")
    assert after.status.value == "COMPLETED" and "turn 3" in after.content
    assert "currently running" in run_result(after)["warnings"][0]


async def test_resume_that_stays_busy_fails_clearly_then_recovers(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bobos_agent import turn as turn_module

    monkeypatch.setenv("BOBOS_FAKE_LEASE", "3600")
    monkeypatch.setattr(turn_module, "BUSY_WAIT_SECONDS", 0.1)
    agent = BobAgent(name="t", instructions="T", approval="auto", cwd=str(tmp_path / "ws"))
    await collect(agent, "one", "sesn_00000006")
    await collect(agent, "CRASH now", "sesn_00000006")
    failed, _ = await collect(agent, "three", "sesn_00000006")
    # The error carries Bob's own message, not only "Internal error".
    assert failed.status.value == "ERROR" and "could not resume" in failed.content
    assert "Internal error: Task fake-" in failed.content and "is currently running (code -32603)" in failed.content
    recovered, _ = await collect(agent, "four", "sesn_00000006")
    assert recovered.status.value == "COMPLETED" and "turn 1" in recovered.content
    assert "starts a new Bob conversation" in recovered.content


def test_acp_error_message_includes_bob_details() -> None:
    import bob_agent_sdk as sdk

    error = sdk.ACPError(-32603, "Internal error", {"details": "Task abc is currently running"})
    assert str(error) == "Internal error: Task abc is currently running (code -32603)"
    assert str(sdk.ACPError(-32002, "Resource not found: abc", {"uri": "abc"})) == "Resource not found: abc (code -32002)"
    assert str(sdk.ACPError(-32603, "Internal error", None)) == "Internal error (code -32603)"


async def test_host_approval_denied(tmp_path: Path, home: Path) -> None:
    from agno.db.sqlite import SqliteDb

    agent = BobAgent(name="t", instructions="T", approval="ask", db=SqliteDb(db_file=str(tmp_path / "db.sqlite")),
                     cwd=str(tmp_path / "ws"))
    paused: asyncio.Queue[Any] = asyncio.Queue()

    async def consume() -> Any:
        async for item in agent.arun("APPROVAL", session_id="sesn_00000002", stream=True, stream_events=True,
                                     yield_run_output=True):
            if type(item).__name__ == "RunOutput":
                return item
            if item.event == "RunPaused":
                await paused.put(item)

    task = asyncio.create_task(consume())
    event = await asyncio.wait_for(paused.get(), 30)
    tool = event.tools[0]
    tool.confirmed = False
    await asyncio.wait_for(agent.acontinue_run(run_id=event.run_id, session_id="sesn_00000002", updated_tools=[tool]), 30)
    run = await asyncio.wait_for(task, 30)
    assert run.status.value == "COMPLETED" and "denied" in run.content
    assert [f["path"] for f in run_result(run)["workspace"]["changed_files"]] == ["fake-1.txt"]


async def test_failed_turn_still_reports_and_records(tmp_path: Path, home: Path) -> None:
    agent = BobAgent(name="t", instructions="T", approval="auto", cwd=str(tmp_path / "ws"))
    run, _ = await collect(agent, "FAIL now", "sesn_00000003")
    assert run.status.value == "ERROR" and "on purpose" in run.content
    assert run_result(run)["workspace"]["branch"] == "bobos/00000003"


# -------------------------------------------------------------------- patches


def test_patches_apply_to_fresh_agno_and_twice(tmp_path: Path) -> None:
    import agno

    installed = Path(agno.__file__).parent
    site = tmp_path / "site"
    shutil.copytree(installed, site / "agno", ignore=shutil.ignore_patterns("__pycache__"))
    dist = next(installed.parent.glob("agno-3.2.0.dist-info"))
    shutil.copytree(dist, site / dist.name)
    # Undo the patches on the copy to get a fresh agno 3.2.0.
    for patch in sorted(PATCHES.glob("*.patch"), reverse=True):
        subprocess.run(["patch", "-p1", "-R", "-s", "-d", str(site)], stdin=patch.open(), check=True)
    assert "bob" not in (site / "agno/sandbox/protocol.py").read_text()
    first = subprocess.run(["sh", str(PATCHES / "apply.sh"), str(site)], capture_output=True, text=True)
    assert first.returncode == 0, first.stderr
    assert first.stdout.count("applied: ") == 3 and "already" not in first.stdout
    second = subprocess.run(["sh", str(PATCHES / "apply.sh"), str(site)], capture_output=True, text=True)
    assert second.returncode == 0 and second.stdout.count("already applied") == 3
    # A changed agno makes it fail loudly.
    runtime = site / "agno/sandbox/runtime.py"
    for patch in sorted(PATCHES.glob("*.patch"), reverse=True):
        subprocess.run(["patch", "-p1", "-R", "-s", "-d", str(site)], stdin=patch.open(), check=True)
    runtime.write_text(runtime.read_text().replace("from agno.sandbox.protocol import NATIVE_SESSION_KEYS", "# changed"))
    broken = subprocess.run(["sh", str(PATCHES / "apply.sh"), str(site)], capture_output=True, text=True)
    assert broken.returncode == 1 and "does not apply" in broken.stderr


def test_subagent_files_are_checked_like_bob_does() -> None:
    from bobos_agent.materialize import subagent_problems

    good = "---\nname: test-runner\ndescription: d\nmodelTier: fast\ngroups:\n  - read\n---\nRun tests.\n"
    assert subagent_problems("test-runner", good) == []
    bad = "---\nname: test-runner\ndescription: d\nmodel: standard\n---\nx"
    assert "use 'modelTier'" in subagent_problems("test-runner", bad)[0]
    assert "modelTier 'standard'" in subagent_problems("x", "---\nmodelTier: standard\n---\nx")[0]
    assert "declares name 'other'" in subagent_problems("x", "---\nname: other\n---\nx")[0]
    assert "no front matter" in subagent_problems("x", "just text")[0]
    example = Path(__file__).resolve().parents[2] / "examples/pr-reviewer/agents/test-runner.md"
    if example.exists():
        print("example problems:", subagent_problems("test-runner", example.read_text()))


# ------------------------------------------------------------------------------ bobos-pr


def test_bobos_pr_talks_only_to_the_git_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    import json as _json
    from http.server import BaseHTTPRequestHandler

    from bobos_agent import pr

    seen: list = []
    state = {"pull_requests": True}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            return

        def reply(self, status: int, value: Any) -> None:
            raw = _json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            seen.append(("GET", self.path, None))
            if self.path == "/api/info":
                return self.reply(200, {"start_branch": "main", "pull_requests": state["pull_requests"]})
            if self.path.startswith("/api/pulls?"):
                return self.reply(200, [{"number": 4, "title": "T", "head": {"ref": "fix"}, "base": {"ref": "main"},
                                         "html_url": "https://github.com/a/b/pull/4"}])
            return self.reply(200, {"number": 4, "title": "T", "state": "open", "body": "B",
                                    "head": {"ref": "fix"}, "base": {"ref": "main"}, "html_url": "https://github.com/a/b/pull/4"})

        def do_POST(self) -> None:
            body = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.path, body))
            if body["head"] == "main":
                return self.reply(403, {"message": "Bob OS: this session cannot open a pull request from main."})
            self.reply(201, {"number": 5, "html_url": "https://github.com/a/b/pull/5"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("BOBOS_GIT_PROXY", f"http://127.0.0.1:{server.server_port}")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "fix/thing", str(repo)], check=True)
    monkeypatch.chdir(repo)
    (tmp_path / "body.md").write_text("Why and what.\n")
    try:
        assert pr.main(["create", "--title", "Fix", "--body-file", str(tmp_path / "body.md"), "--draft"]) == 0
        assert capsys.readouterr().out.strip() == "https://github.com/a/b/pull/5"
        assert seen[-1] == ("POST", "/api/pulls", {"title": "Fix", "head": "fix/thing", "base": "main", "draft": True,
                                                   "body": "Why and what.\n"})
        assert pr.main(["create", "--title", "X", "--head", "main"]) == 1
        assert "cannot open a pull request from main" in capsys.readouterr().err
        assert pr.main(["list"]) == 0 and "#4\tT\tfix -> main" in capsys.readouterr().out
        assert pr.main(["view", "4"]) == 0 and "URL: https://github.com/a/b/pull/4" in capsys.readouterr().out
        state["pull_requests"] = False
        assert pr.main(["create", "--title", "X"]) == 2
        assert "supported only for repositories on GitHub" in capsys.readouterr().err
    finally:
        server.shutdown()
    monkeypatch.setenv("BOBOS_GIT_PROXY", "http://127.0.0.1:9")
    assert pr.main(["list"]) == 1 and "did not answer" in capsys.readouterr().err


# ---------------------------------------------------------------- subagents


async def test_subagent_work_is_reported_with_its_link(tmp_path: Path, home: Path) -> None:
    asked: list[Any] = []

    async def approve(tool: str, arguments: Any, call_id: str, subagent: Any = None) -> bool:
        asked.append((tool, call_id, subagent))
        return True

    turn = Turn(definition(), "SUBAGENT APPROVAL", session_id="sesn_0000000a", session_data={},
                cwd=tmp_path / "ws", home=home, approve=approve)
    events = [event async for event in turn.events()]
    # The agent's own approval, then the subagent's, which names the subagent and its spawn call.
    assert asked[0][2] is None
    assert asked[1] == ("execute_command", "fake-sub-run-1", {"name": "helper", "call_id": "fake-spawn-1"})
    spawn = next(e for e in events if e["type"] == "tool_call" and e["tool"] == "spawn_subagent")
    assert "subagent" not in spawn
    linked = [e for e in events if e.get("subagent")]
    assert [(e["type"], e.get("tool_call_id") or e.get("text")) for e in linked] == [
        ("tool_call", "fake-sub-run-1"),
        ("tool_result", "fake-sub-run-1"),
        ("message", "I will list the files."),
        ("message", "Now I read a file."),
        ("tool_call", "fake-sub-read-1"),
        ("tool_result", "fake-sub-read-1"),
        ("message", "helper checked the files"),
        ("subagent", None),
    ]
    for event in linked[:-1]:
        assert event["subagent"]["name"] == "helper" and event["subagent"]["call_id"] == "fake-spawn-1"
        assert event["subagent"]["at"].endswith("Z")
    summary = linked[-1]
    assert summary["subagent"] == {"name": "helper", "call_id": "fake-spawn-1"}
    assert (summary["num_turns"], summary["num_tool_calls"], summary["is_error"]) == (1, 2, False)
    # The subagent's text is never part of the agent's own answer.
    answer = "".join(e["text"] for e in events if e["type"] == "text")
    assert "helper" not in answer
    assert "warnings" not in turn.output


async def test_a_spawn_without_the_subagents_report_gives_a_warning(tmp_path: Path, home: Path) -> None:
    import bob_agent_sdk as sdk

    turn = Turn(definition(), "x", session_id="sesn_0000000b", session_data={}, cwd=tmp_path / "ws", home=home)
    spawn = sdk.ToolUseBlock(id="s1", title="t", kind="other", input={"name": "helper"}, name="spawn_subagent")

    async def bob(query: Any, layout: Any) -> Any:
        yield sdk.AssistantMessage(content=[spawn])
        raise sdk.ProcessError(-9, "killed")

    turn.bob = bob  # type: ignore[method-assign]
    with pytest.raises(sdk.ProcessError):
        async for _ in turn.events():
            pass
    assert any("subagent" in w for w in turn.output["warnings"])
