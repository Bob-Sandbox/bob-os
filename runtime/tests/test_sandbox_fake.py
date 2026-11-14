"""Integration tests: the fake Bob in a real sandbox container (no credits).

Needs Podman or Docker and the image (`images/sandbox/build.sh`). Run:
    uv run pytest -m integration
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from bobos_agent import BobAgent, run_result
from bobos_agent.sandbox import build_sandbox
from conftest import ours

pytestmark = pytest.mark.integration


def make_agent(db: Any, sandbox: Any, **definition: Any) -> BobAgent:
    from agno.sandbox._harness import coordinator

    values = {"instructions": "You are a test agent.", "approval": "auto", **definition}
    agent = BobAgent(id="bobos-rt-agent-" + uuid.uuid4().hex[:6], name="rt-agent", db=db, sandbox=sandbox, **values)
    # Destroy the container after every turn, so the next turn must restore the checkpoint.
    coordinator(agent).warm_computer_seconds = 0
    return agent


async def turn(agent: BobAgent, text: str, session_id: str, metadata: Any = None) -> tuple[Any, list[Any]]:
    events, run = [], None
    async for item in agent.arun(
        text, session_id=session_id, stream=True, stream_events=True, yield_run_output=True,
        **({"metadata": metadata} if metadata is not None else {}),
    ):
        if type(item).__name__ == "RunOutput":
            run = item
        else:
            events.append(item)
    assert run is not None
    return run, events


def sandbox_for(image: str, prefix: str, network: str, tmp_path: Path, **env: str) -> Any:
    return build_sandbox(
        image=image, name_prefix=prefix, network=network, checkpoint_dir=tmp_path / "checkpoints",
        env={"BOBOS_FAKE_BOB": "1", **env}, execution_timeout=300,
    )


async def test_two_turns_with_restore(image: str, db: Any, network: str, sandbox_prefix: str, tmp_path: Path) -> None:
    sandbox = sandbox_for(image, sandbox_prefix, network, tmp_path)
    agent = make_agent(db, sandbox, files={"rules/style.md": "Be brief."})
    session_id = "sesn_" + uuid.uuid4().hex

    first, events = await turn(agent, "hello", session_id)
    assert first.status.value == "COMPLETED", first.content
    assert "Fake Bob turn 1" in first.content
    names = [e.event for e in events]
    assert "ToolCallStarted" in names and "ToolCallCompleted" in names and "CustomEvent" in names
    plan = [e for e in events if e.event == "CustomEvent"][0]
    assert plan.name == "bob_plan" and plan.entries[0]["content"] == "Write fake-1.txt"
    out1 = run_result(first)
    assert out1["stop_reason"] == "end_turn"
    assert out1["workspace"]["branch"] == "bobos/" + session_id[5:13]
    assert out1["workspace"]["changed_files"] == [{"path": "fake-1.txt", "status": "A"}]
    assert "+fake turn 1" in out1["workspace"]["patch"]
    assert not ours("container", sandbox_prefix), "the turn's container must be gone"

    second, _ = await turn(agent, "again", session_id)
    assert second.status.value == "COMPLETED", second.content
    # Turn 2 of the same fake Bob session: Bob's own state came back from the checkpoint.
    assert "Fake Bob turn 2" in second.content
    out2 = run_result(second)
    assert [f["path"] for f in out2["workspace"]["changed_files"]] == ["fake-1.txt", "fake-2.txt"]
    assert out2["workspace"]["base_commit"] == out1["workspace"]["base_commit"]
    assert out2["workspace"]["head_commit"] != out1["workspace"]["head_commit"]
    meta = second.metadata["sandbox"]
    assert meta["resumed"] is False and meta["generation"] != first.metadata["sandbox"]["generation"]
    session = await agent.aget_session(session_id)
    native = session.session_data["sandbox"]["native"]
    assert native["bob_session_id"].startswith("fake-")


async def test_approval_pause_and_continue(image: str, db: Any, network: str, sandbox_prefix: str, tmp_path: Path) -> None:
    import asyncio

    sandbox = sandbox_for(image, sandbox_prefix, network, tmp_path)
    agent = make_agent(db, sandbox, approval="ask")
    assert agent._uses_native_hitl
    session_id = "sesn_" + uuid.uuid4().hex
    paused = asyncio.Event()
    seen: dict[str, Any] = {}

    async def consume() -> Any:
        run = None
        async for item in agent.arun("please APPROVAL", session_id=session_id, stream=True, stream_events=True,
                                     yield_run_output=True):
            if type(item).__name__ == "RunOutput":
                run = item
            elif item.event == "RunPaused":
                seen["event"] = item
                paused.set()
        return run

    task = asyncio.create_task(consume())
    await asyncio.wait_for(paused.wait(), 120)
    event = seen["event"]
    tool = [t for t in event.tools if t.requires_confirmation][0]
    assert tool.tool_name == "execute_command" and tool.tool_args == {"command": "echo approved"}
    tool.confirmed = True
    continued = await asyncio.wait_for(
        agent.acontinue_run(run_id=event.run_id, session_id=session_id, updated_tools=[tool]), 120
    )
    run = await asyncio.wait_for(task, 120)
    assert run.status.value == "COMPLETED", run.content
    assert "approved" in run.content and "denied" not in run.content
    assert continued.status.value == "COMPLETED"
    paths = [f["path"] for f in run_result(run)["workspace"]["changed_files"]]
    assert paths == ["approved-1.txt", "fake-1.txt"]


async def test_cancel_a_slow_turn(image: str, db: Any, network: str, sandbox_prefix: str, tmp_path: Path) -> None:
    import asyncio

    sandbox = sandbox_for(image, sandbox_prefix, network, tmp_path)
    agent = make_agent(db, sandbox)
    session_id = "sesn_" + uuid.uuid4().hex
    first, _ = await turn(agent, "one", session_id)
    assert first.status.value == "COMPLETED"
    run_id = str(uuid.uuid4())
    chunks = asyncio.Event()

    async def consume() -> Any:
        async for item in agent.arun("SLOW please", session_id=session_id, run_id=run_id, stream=True,
                                     stream_events=True, yield_run_output=True):
            if type(item).__name__ == "RunOutput":
                return item
            if item.event == "RunContent" and "[slow 2/" in (item.content or ""):
                chunks.set()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(chunks.wait(), 120)
    assert await agent.acancel_run(run_id)
    from agno.exceptions import RunCancelledException

    # A direct (non-AgentOS) stream ends with RunCancelledException; the stored run says CANCELLED.
    with pytest.raises(RunCancelledException):
        await asyncio.wait_for(task, 120)
    stored = await agent.aget_run_output(run_id, session_id)
    assert stored is not None and stored.status.value == "CANCELLED"
    assert not ours("container", sandbox_prefix)
    # The session continues from the last completed turn: the cancelled turn is rolled back.
    third, _ = await turn(agent, "three", session_id)
    assert third.status.value == "COMPLETED", third.content
    assert [f["path"] for f in run_result(third)["workspace"]["changed_files"]] == ["fake-1.txt", "fake-2.txt"]


async def test_session_limit_survives_the_sandbox(image: str, db: Any, network: str, sandbox_prefix: str,
                                                  tmp_path: Path) -> None:
    # max_turns counts the session's model requests across turns, each turn in a new container.
    sandbox = sandbox_for(image, sandbox_prefix, network, tmp_path)
    agent = make_agent(db, sandbox, max_turns=2)
    session_id = "sesn_" + uuid.uuid4().hex
    for _ in range(2):
        run, _ = await turn(agent, "hello", session_id)
        assert run_result(run)["stop_reason"] == "end_turn"
    third, _ = await turn(agent, "hello", session_id)
    assert third.status.value == "COMPLETED", third.content
    assert run_result(third)["stop_reason"] == "max_turns" and "Bob was not started" in third.content
