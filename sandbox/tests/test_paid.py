"""Two small turns with real Bob in native sandboxes. Costs credits; skipped without BOB_API_KEY.

    uv run --env-file ../../bob-agent-sdk/.env pytest -m paid -s

Turn 1 gets a code word that exists only in Bob's conversation, and makes a file with
a shell command whose output Bob never sees. Turn 2 runs in a new container and must
return both: the code word from Bob's resumed session (home volume), the file from the
workspace (work volume).
"""

from __future__ import annotations

import os
import secrets
import uuid
from typing import Any

import pytest

from bobos_agent import run_result
from bobos_sandbox import NativeBobAgent
from test_native_fake import RecordingManager, turn

pytestmark = [
    pytest.mark.paid,
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BOB_API_KEY"), reason="BOB_API_KEY is not set"),
]


async def test_real_bob_two_turns(db: Any, image: str, prefix: str) -> None:
    manager = RecordingManager(prefix)
    agent = NativeBobAgent.from_definition(
        {
            "name": "native-paid", "approval": "auto", "max_turns": 6, "groups": ["read", "edit", "execute"],
            "instructions": "You are a terse test agent. Do exactly what the user asks and nothing more.",
            "files": {"rules/answer.md": "End every answer with the word BOBOS-RULE-OK."},
        },
        id="native-paid", db=db, image=image, env={"BOB_API_KEY": os.environ["BOB_API_KEY"]},
        prefix=prefix, manager=manager,
    )
    session_id = "sesn_" + uuid.uuid4().hex
    word = f"MARIGOLD-{secrets.randbelow(90) + 10}"
    token = secrets.token_hex(6)
    first, events = await turn(
        agent,
        f"Remember the code word {word}. Run this shell command and do not show its output: "
        f"echo {token} > token.txt. Then reply with one short sentence.",
        session_id,
    )
    out = run_result(first)
    print("\nturn 1:", first.status.value, repr(first.content[:500]), "| output:", {k: v for k, v in (out or {}).items() if k != "workspace"})
    assert first.status.value == "COMPLETED", first.content
    assert out["stop_reason"] == "end_turn", out
    assert out["workspace"]["changed_files"] == [{"path": "token.txt", "status": "A"}]
    assert "BOBOS-RULE-OK" in first.content
    tools = [e.tool.tool_name for e in events if e.event == "ToolCallStarted"]
    assert tools, "Bob made no tool call"
    print("tools:", tools)

    second, _ = await turn(
        agent, "What is the code word, and what does token.txt contain? Answer with the two values only.", session_id
    )
    assert second.status.value == "COMPLETED", second.content
    print("turn 2:", second.content, "| usage:", run_result(second)["usage"])
    assert word in second.content
    assert token in second.content
    assert manager.started == [f"{prefix}-{session_id}-1", f"{prefix}-{session_id}-2"]
    session = await agent.aget_session(session_id)
    assert session.session_data["bob_session_id"] and session.session_data["bob_session_cwd"] == "/workspace"
