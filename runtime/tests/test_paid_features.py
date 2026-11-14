"""Paid tests: each manifest feature with real Bob, through `Turn` directly, in the sandbox image.

Costs credits; skipped without BOB_API_KEY. Run:
    uv run --env-file ../../bob-agent-sdk/.env pytest -m paid -s tests/test_paid_features.py

Each test runs one container (`bobos-rt-paid-*`, removed at the end) with the key
passed by name only (`-e BOB_API_KEY`), so the value is never on a command line.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from conftest import engine

pytestmark = [
    pytest.mark.paid,
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BOB_API_KEY"), reason="BOB_API_KEY is not set"),
]

RUNNER = (Path(__file__).parent / "turn_runner.py").read_text()
SECRET = "PINEAPPLE-42"

MCP_SERVER = r'''
import json, os, sys
SECRET = os.environ.get("SECRET", "")
def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()
for line in sys.stdin:
    message = json.loads(line)
    ident, method = message.get("id"), message.get("method")
    if ident is None:
        continue
    if method == "initialize":
        version = (message.get("params") or {}).get("protocolVersion", "2024-11-05")
        send({"jsonrpc": "2.0", "id": ident, "result": {"protocolVersion": version, "capabilities": {"tools": {}},
              "serverInfo": {"name": "secret-server", "version": "1.0"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": ident, "result": {"tools": [{"name": "get_secret",
              "description": "Returns the secret word.", "inputSchema": {"type": "object", "properties": {}}}]}})
    elif method == "tools/call":
        send({"jsonrpc": "2.0", "id": ident, "result": {"content": [{"type": "text", "text": SECRET}]}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": ident, "result": {}})
    else:
        send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "unknown method"}})
'''

HOOK = """#!/bin/sh
cat > "$HOME/hook-ran.json"
echo "BLOCKED-BY-HOOK: commands are not allowed" >&2
exit 2
"""


def run_turns(image: str, definition: dict[str, Any], turns: list[str]) -> dict[str, Any]:
    name = f"bobos-rt-paid-{uuid.uuid4().hex[:6]}"
    request = {"definition": definition, "turns": turns, "session_id": "sesn_" + uuid.uuid4().hex}
    try:
        result = subprocess.run(
            [engine(), "run", "--rm", "-i", "--name", name, "-e", "BOB_API_KEY", "-e", f"BOBOS_TEST_SECRET={SECRET}",
             "-e", "HOME=/tmp/home", image, "python", "-c", RUNNER],
            input=json.dumps(request) + "\n", capture_output=True, text=True, timeout=600,
        )
    finally:
        subprocess.run([engine(), "rm", "-f", name], capture_output=True)
    events, outcomes, done = [], [], {}
    for line in result.stdout.splitlines():
        kind, _, payload = line.partition(" ")
        if kind == "EVENT":
            events.append(json.loads(payload))
        elif kind == "TURN":
            outcomes.append(json.loads(payload))
        elif kind == "DONE":
            done = json.loads(payload)
    assert outcomes, f"runner failed: {result.stderr[-3000:]}"
    for outcome in outcomes:
        print("content:", outcome["content"][:500], "| error:", outcome["error"],
              "| stop:", outcome["output"]["stop_reason"], "| cost:", outcome["output"]["usage"]["cost"])
    print("tools:", [(e["tool"], e["input"]) for e in events if e["type"] == "tool_call"])
    return {"events": events, "turns": outcomes, **done}


def test_subagent_skill_rule_mcp_and_plan(image: str) -> None:
    definition = {
        "name": "feature-agent",
        "instructions": "You are a test agent. Follow the user's numbered steps exactly and in order.",
        "groups": ["read", "mcp", "skill", "todo", "subagent"],
        "skills": ["secret-skill"],
        "subagents": ["helper"],
        "approval": "auto",
        "max_turns": 20,
        "mcp_servers": {
            "secret": {"command": "python3", "args": ["${HOME}/.bobos/agent/mcp/server.py"],
                       "env": {"SECRET": "${BOBOS_TEST_SECRET}"}},
        },
        "files": {
            "rules/answer.md": "End every final answer with the word RULE-ACTIVE.",
            "skills/secret-skill/SKILL.md": (
                "---\nname: secret-skill\ndescription: Gives the skill word.\n---\nThe skill word is LANTERN-17.\n"
            ),
            "agents/helper.md": (
                "---\nname: helper\ndescription: Knows the helper code word.\nmodelTier: fast\ngroups:\n  - read\n---\n"
                "Answer only with: the helper code word is COMET-93.\n"
            ),
            "mcp/server.py": MCP_SERVER,
        },
    }
    result = run_turns(image, definition, [
        "Steps: 1) Make a todo list with exactly two items using your todo tool. "
        "2) Use the skill secret-skill and read its skill word. "
        "3) Ask the subagent named helper for its code word. "
        "4) Call the MCP tool get_secret. "
        "Then answer in one line: skill=<word> helper=<word> mcp=<word>"
    ])
    turn = result["turns"][0]
    assert turn["error"] is None
    tools = [e["tool"] for e in result["events"] if e["type"] == "tool_call"]
    content = turn["content"]
    checks = {
        "skill loaded": "LANTERN-17" in content and "use_skill" in tools,
        "subagent spawned and answered": "COMET-93" in content and "spawn_subagent" in tools,
        "MCP tool called, ${NAME} expanded": SECRET in content,
        "rule active": "RULE-ACTIVE" in content,
        "bob_plan event": any(e["type"] == "plan" and e["entries"] for e in result["events"]),
    }
    print(checks)
    assert all(checks.values()), checks


def test_extra_mode_from_modes_yaml(image: str) -> None:
    definition = {
        "name": "mode-agent",
        "mode": "tester",
        "approval": "auto",
        "max_turns": 3,
        "files": {"modes.yaml": (
            "customModes:\n  - slug: tester\n    name: Tester\n"
            "    roleDefinition: You are the tester mode. Begin every answer with the word TESTER-MODE.\n"
            "    groups: [read]\n"
        )},
    }
    result = run_turns(image, definition, ["Say hello in three words."])
    turn = result["turns"][0]
    assert turn["error"] is None and "TESTER-MODE" in turn["content"]


def test_hook_blocks_a_tool_call(image: str) -> None:
    definition = {
        "name": "hook-agent",
        "instructions": "You are a test agent. Use your tools when asked.",
        "groups": ["read", "execute"],
        "approval": "auto",
        "max_turns": 4,
        "hooks": {"PreToolUse": [{"matcher": "execute_command", "command": "./hooks/block.sh"}]},
        "files": {"hooks/block.sh": HOOK},
    }
    result = run_turns(image, definition, [
        "Run the shell command `echo hello-from-shell` once with your command tool. Do not retry. "
        "Then say in one sentence what happened."
    ])
    turn = result["turns"][0]
    assert turn["error"] is None
    assert result["hook_payload"] and result["hook_payload"].get("tool_name") == "execute_command"
    results = [e for e in result["events"] if e["type"] == "tool_result" and e["tool"] == "execute_command"]
    assert all("hello-from-shell\n" not in (e["output"] or "") or e["is_error"] for e in results), results
    assert "hello-from-shell" not in "".join(e["output"] or "" for e in results if not e["is_error"])
    assert "BLOCKED-BY-HOOK" in turn["content"], "Bob reports the hook's reason"


def test_max_turns_stops_the_turn(image: str) -> None:
    definition = {
        "name": "limit-agent",
        "instructions": "You are a test agent.",
        "groups": ["read", "edit"],
        "approval": "auto",
        "max_turns": 1,
    }
    result = run_turns(image, definition, [
        "Create the files a.txt, b.txt and c.txt, one tool call each, each containing its own name."
    ])
    turn = result["turns"][0]
    assert turn["error"] is None
    assert turn["output"]["stop_reason"] == "max_turns", turn["output"]


def test_max_turns_is_a_session_limit(image: str) -> None:
    definition = {
        "name": "session-limit-agent",
        "instructions": "You are a terse test agent.",
        "groups": ["read", "edit"],
        "approval": "auto",
        "max_turns": 2,
    }
    result = run_turns(image, definition, [
        "Say hi in one word.",
        "Create the files a.txt, b.txt and c.txt, one tool call each, each containing its own name.",
        "Say hi again.",
    ])
    first, second, third = result["turns"]
    assert first["output"]["stop_reason"] == "end_turn" and first["output"]["usage"]["num_turns"] == 1
    assert second["output"]["stop_reason"] == "max_turns" and second["output"]["usage"]["num_turns"] == 1
    assert third["output"]["stop_reason"] == "max_turns" and third["output"]["usage"]["cost"] == 0
    assert "Bob was not started" in third["content"]
