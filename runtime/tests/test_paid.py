"""One small turn with real Bob in a real sandbox. Costs credits; skipped without BOB_API_KEY.

    uv run --env-file ../../bob-agent-sdk/.env pytest -m paid
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pytest

from bobos_agent import run_result
from test_sandbox_fake import make_agent, turn

pytestmark = [
    pytest.mark.paid,
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BOB_API_KEY"), reason="BOB_API_KEY is not set"),
]


async def test_real_bob_turn(image: str, db: Any, network: str, sandbox_prefix: str, tmp_path: Path) -> None:
    from bobos_agent.sandbox import build_sandbox

    sandbox = build_sandbox(
        image=image, name_prefix=sandbox_prefix, network=network, checkpoint_dir=tmp_path / "checkpoints",
        env={"BOB_API_KEY": os.environ["BOB_API_KEY"]}, execution_timeout=300,
    )
    agent = make_agent(
        db, sandbox, approval="auto", max_turns=6, groups=["read", "edit", "execute"],
        instructions="You are a terse test agent. Do exactly what the user asks and nothing more.",
        files={"rules/answer.md": "End every answer with the word BOBOS-RULE-OK."},
    )
    session_id = "sesn_" + uuid.uuid4().hex
    run, events = await turn(
        agent, "Create a file named ok.txt that contains the single line: ok. Then reply with one short sentence.",
        session_id,
    )
    assert run.status.value == "COMPLETED", run.content
    out = run_result(run)
    assert out["stop_reason"] == "end_turn", out
    # Only Bob's file: the SDK's hook bridge in .bob/ is never committed.
    assert out["workspace"]["changed_files"] == [{"path": "ok.txt", "status": "A"}]
    assert out["usage"]["cost"] > 0 and out["usage"]["num_turns"] >= 1
    tools = [e.tool.tool_name for e in events if e.event == "ToolCallStarted"]
    assert tools, "Bob made no tool call"
    # The rule file was active; hooks gave Bob's real tool names.
    assert "BOBOS-RULE-OK" in run.content
    print("tools:", tools, "usage:", out["usage"])

    # Turn 2 in a new container: Bob resumes its own conversation from the checkpoint.
    second, _ = await turn(agent, "What is the name of the file you created? Answer with the file name only.", session_id)
    assert second.status.value == "COMPLETED", second.content
    assert "ok.txt" in second.content
    assert run_result(second)["usage"]["total_cost"] > out["usage"]["total_cost"]
