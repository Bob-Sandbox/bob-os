"""Timing: sandbox overhead of a cold turn, against the proof's numbers.

The proof (Agno's sandbox, `proof/README.md`) measured about 4.5 to 5 s of sandbox
overhead for each cold turn, and 4.3 to 5.6 s for a whole turn with its echo fixture.
Here every turn is cold too: a new container, removed afterwards, plus the helper
container that sets its firewall.

Run with `-s` to see the table.
"""

from __future__ import annotations

import statistics
import time
import uuid
from typing import Any, Dict, List

import pytest

from bobos_agent import run_result
from bobos_sandbox import SandboxManager
from conftest import names
from test_native_fake import make_agent, turn

pytestmark = pytest.mark.integration

TURNS = 5
PROOF_OVERHEAD_SECONDS = 4.5


class TimedManager(SandboxManager):
    """Records the start (volumes, container until `ready`), the firewall step and the finish of each turn."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.timings: List[Dict[str, float]] = []

    async def start_turn(self, session_id: str, turn: int, image: str, env: Any, **kwargs: Any) -> Any:
        record: Dict[str, float] = {"t0": time.monotonic()}
        self.timings.append(record)
        handle = await super().start_turn(session_id, turn, image, env, **kwargs)
        # `ready_at`: the runner said ready; now: the firewall is set too.
        record["ready"], record["firewalled"] = handle.ready_at, time.monotonic()
        original_receive, original_finish = handle.receive, handle.finish

        async def receive() -> Any:
            message = await original_receive()
            if message and message["type"] == "result":
                record["result"] = time.monotonic()
            return message

        async def finish(timeout: float = 30) -> None:
            started = time.monotonic()
            await original_finish(timeout)
            record["finish"] = time.monotonic() - started

        handle.receive, handle.finish = receive, finish
        return handle


async def test_cold_turn_overhead(db: Any, image: str, prefix: str) -> None:
    manager = TimedManager(prefix)
    agent = make_agent(db, image, prefix, manager)
    session_id = "sesn_" + uuid.uuid4().hex
    rows = []
    for n in range(1, TURNS + 1):
        started = time.monotonic()
        result, _ = await turn(agent, f"turn {n}", session_id)
        total = time.monotonic() - started
        assert result.status.value == "COMPLETED", result.content
        bob_ms = run_result(result)["usage"]["duration_ms"]
        t = manager.timings[-1]
        rows.append({
            "start": t["ready"] - t["t0"],
            "firewall": t["firewalled"] - t["ready"],
            "turn": t["result"] - t["firewalled"],
            "finish": t["finish"],
            "total": total,
            "bob": bob_ms / 1000,
            "overhead": total - bob_ms / 1000,
        })
    assert not names("container", prefix)
    print("\nturn  start(s)  firewall(s)  in-runner(s)  finish(s)  total(s)  fake-bob(s)  overhead(s)")
    for i, r in enumerate(rows, 1):
        print(f"{i:>4}  {r['start']:8.2f}  {r['firewall']:11.2f}  {r['turn']:12.2f}  {r['finish']:9.2f}  {r['total']:8.2f}  "
              f"{r['bob']:11.2f}  {r['overhead']:11.2f}")
    overhead = [r["overhead"] for r in rows]
    print(f"overhead median {statistics.median(overhead):.2f} s, max {max(overhead):.2f} s "
          f"(proof, Agno sandbox: about 4.5 to 5 s)")
    assert statistics.median(overhead) < PROOF_OVERHEAD_SECONDS
