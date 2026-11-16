import pytest

from bobos_server.errors import ApiError
from bobos_server.manifest import changes, compile_manifest

FILES = {
    "agent.md": "ignored by the server",
    "skills/review-checklist/SKILL.md": "# checklist",
    "skills/review-checklist/extra.txt": "more",
    "agents/test-runner.md": "---\nname: test-runner\n---\nRun tests",
    "rules/style.md": "Be short.",
    "hooks/check-command.sh": "#!/bin/sh\nexit 0\n",
    "custom.yaml": "customModes:\n  - slug: reviewer\n    name: Reviewer\n",
}
MANIFEST = {
    "name": "pr-reviewer",
    "description": "Reviews pull requests.",
    "groups": ["read", "execute", "mcp", "skill", "subagent"],
    "skills": ["./skills/review-checklist"],
    "subagents": ["./agents/test-runner.md"],
    "modes": "./custom.yaml",
    "mcp_servers": {"github": {"url": "https://mcp.example.com/github",
                               "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}}},
    "hooks": {"PreToolUse": [{"matcher": "execute_command", "command": "./hooks/check-command.sh"}]},
    "approval": "ask",
    "limits": {"max_turns": 50, "max_cost": 20},
    "secrets": ["GITHUB_TOKEN"],
}


def test_compile_matches_contract_shape():
    compiled = compile_manifest(MANIFEST, "You are a reviewer.", FILES)
    d = compiled.definition
    assert list(d) == ["name", "description", "instructions", "groups", "mode", "skills", "subagents",
                       "mcp_servers", "hooks", "approval", "max_turns", "max_cost", "secrets", "files"]
    assert d["skills"] == ["review-checklist"] and d["subagents"] == ["test-runner"]
    assert d["max_turns"] == 50 and d["max_cost"] == 20.0 and d["approval"] == "ask"
    assert d["files"]["modes.yaml"].startswith("customModes")
    assert "custom.yaml" not in d["files"]
    assert {"skills/review-checklist/SKILL.md", "skills/review-checklist/extra.txt", "agents/test-runner.md",
            "rules/style.md", "hooks/check-command.sh"} <= set(d["files"])
    assert compiled.warnings == []


def test_skill_outside_skills_folder_is_rekeyed():
    d = compile_manifest({"name": "a", "skills": ["lib/my-skill"]}, "x", {"lib/my-skill/SKILL.md": "s"}).definition
    assert d["files"] == {"skills/my-skill/SKILL.md": "s"} and d["skills"] == ["my-skill"]


@pytest.mark.parametrize("manifest,key", [
    ({"name": "a", "model": "x"}, "'model'"),
    ({"name": "a", "limits": {"max_tokens": 3}}, "limits.max_tokens"),
    ({"name": "a", "hooks": {"PreToolUse": [{"command": "x", "when": 1}]}}, "hooks.PreToolUse[0].when"),
])
def test_unknown_key_is_422_naming_the_key(manifest, key):
    with pytest.raises(ApiError) as error:
        compile_manifest(manifest, "x", {})
    assert error.value.status == 422 and error.value.code == "unknown_key" and key in error.value.message


@pytest.mark.parametrize("manifest,files,text", [
    ({"name": "Bad_Name"}, {}, "name"),
    ({"name": "a", "groups": ["fly"]}, {}, "fly"),
    ({"name": "a", "skills": ["./skills/x"]}, {}, "SKILL.md"),
    ({"name": "a", "subagents": ["./agents/y.md"]}, {}, "not in files"),
    ({"name": "a", "approval": "never"}, {}, "approval"),
    ({"name": "a", "limits": {"max_turns": 0}}, {}, "max_turns"),
    ({"name": "a", "secrets": ["lower"]}, {}, "secrets"),
    ({"name": "a", "skills": ["../outside"]}, {}, "outside"),
    ({"name": "a", "hooks": {"Stop": [{"command": "x", "timeout": 0}]}}, {}, "hooks.Stop[0].timeout"),
    ({"name": "a", "hooks": {"Stop": [{"command": "x", "timeout": 601}]}}, {}, "at most 600"),
    ({"name": "a", "hooks": {"Stop": [{"command": "x", "timeout": "30"}]}}, {}, "hooks.Stop[0].timeout"),
])
def test_invalid_manifests(manifest, files, text):
    with pytest.raises(ApiError) as error:
        compile_manifest(manifest, "x", files)
    assert error.value.status == 422 and text in error.value.message


@pytest.mark.parametrize("path", ["rules/bobos-workspace.md", "rules/bobos-memory.md", "./rules/bobos-memory.md"])
def test_a_rule_bob_os_writes_itself_is_refused(path):
    with pytest.raises(ApiError) as error:
        compile_manifest({"name": "a"}, "x", {path: "my rule"})
    assert error.value.status == 422 and error.value.code == "invalid_manifest"
    assert path.removeprefix("./") in error.value.message and "Bob OS writes that rule itself" in error.value.message


def test_a_hook_timeout_is_kept_in_the_definition():
    hooks = {"Stop": [{"command": "x", "timeout": 120}]}
    assert compile_manifest({"name": "a", "hooks": hooks}, "x", {}).definition["hooks"] == hooks


def test_empty_instructions_need_a_mode():
    with pytest.raises(ApiError):
        compile_manifest({"name": "a"}, "  ", {})
    assert compile_manifest({"name": "a", "mode": "ask"}, "", {}).definition["mode"] == "ask"


MODES_FILE = {"modes.yaml": "customModes:\n  - slug: reviewer\n    name: Reviewer\n    roleDefinition: R.\n    groups: [read]\n"}


@pytest.mark.parametrize("mode,files,instructions", [
    ("agent", {}, "x"), ("plan", {}, ""), ("ask", {}, ""), ("reviewer", MODES_FILE, ""), ("a", {}, "x"),
])
def test_a_mode_the_runtime_can_start_in_is_accepted(mode, files, instructions):
    manifest = {"name": "a", "mode": mode, **({"modes": "modes.yaml"} if files else {})}
    compiled = compile_manifest(manifest, instructions, files)
    assert compiled.definition["mode"] == mode and compiled.warnings == []


@pytest.mark.parametrize("mode,files", [("code", {}), ("code", MODES_FILE), ("orchestrator", {}), ("advanced", MODES_FILE)])
def test_an_unknown_mode_is_422_that_lists_the_valid_modes(mode, files):
    """Regression: Bob 2.1.0 has no mode code; apply passed it and the turn failed."""
    manifest = {"name": "a", "mode": mode, **({"modes": "modes.yaml"} if files else {})}
    with pytest.raises(ApiError) as error:
        compile_manifest(manifest, "x", files)
    assert error.value.status == 422 and error.value.code == "unknown_mode"
    assert "valid modes: agent, plan, ask" in error.value.message
    assert ("reviewer" in error.value.message) == bool(files)


def test_placeholder_without_secret_warns():
    compiled = compile_manifest({"name": "a", "mcp_servers": {"s": {"url": "u", "headers": {"X": "${TOKEN}"}}}}, "x", {})
    assert any("TOKEN" in w for w in compiled.warnings)


def test_too_large_definition():
    with pytest.raises(ApiError) as error:
        compile_manifest({"name": "a"}, "x", {"rules/big.md": "x" * 800 * 1024})
    assert error.value.status == 413


def test_changes_reports_parts():
    old = compile_manifest(MANIFEST, "You are a reviewer.", FILES).definition
    files = dict(FILES, **{"skills/review-checklist/SKILL.md": "# changed", "rules/style.md": "new"})
    new = compile_manifest(MANIFEST, "You are a better reviewer.", files).definition
    assert changes(old, new) == ["instructions", "rules", "skills"]
    assert changes(old, old) == []
    newer = compile_manifest(dict(MANIFEST, limits={"max_turns": 10}), "You are a reviewer.", FILES).definition
    assert changes(old, newer) == ["max_turns", "max_cost"]


@pytest.mark.parametrize("text,needle", [
    ("---\nname: test-runner\nmodel: gpt\n---\nRun tests", "modelTier"),
    ("Run tests, no front matter", "front matter"),
    ("---\nname: other\n---\nRun tests", "declares name"),
])
def test_subagent_file_bob_would_drop_is_422(text, needle):
    with pytest.raises(ApiError) as error:
        compile_manifest({"name": "a", "subagents": ["./agents/test-runner.md"]}, "x", {"agents/test-runner.md": text})
    assert error.value.status == 422 and error.value.code == "invalid_subagent"
    assert "agents/test-runner.md" in error.value.message and needle in error.value.message
