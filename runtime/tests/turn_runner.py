"""Run Bob OS turns with `bobos_agent.turn.Turn` directly, inside a sandbox image container.

The paid tests pipe this file to `python -c` in a container and the request on stdin:
`{"definition": {...}, "turns": ["text", ...], "session_id": "..."}`. Each line of
output is `EVENT <json>`, `TURN <json>` (the run output, content and error of a
turn) or `DONE <json>` (session data and files the test checks).
"""

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

from bobos_agent.turn import Definition, Turn


def emit(kind: str, value: object) -> None:
    print(kind, json.dumps(value), flush=True)


async def main() -> None:
    request = json.loads(sys.stdin.readline())
    home = Path(os.environ["HOME"])
    home.mkdir(parents=True, exist_ok=True)
    cwd = Path(request.get("cwd", "/tmp/workspace"))
    data: dict = {}
    definition = Definition.from_dict(request["definition"])
    for text in request["turns"]:
        turn = Turn(definition, text, session_id=request["session_id"], run_id=uuid.uuid4().hex,
                    session_data=data, request=request.get("bobos") or {}, cwd=cwd, home=home)
        content, error = [], None
        try:
            async for event in turn.events():
                emit("EVENT", event)
                if event["type"] == "text":
                    content.append(event["text"])
        except Exception as exc:  # The test reports it.
            error = f"{type(exc).__name__}: {exc}"
        emit("TURN", {"output": turn.output, "content": "".join(content), "error": error})
    marker = home / "hook-ran.json"
    emit("DONE", {"session_data": {k: v for k, v in data.items() if k != "bobos"},
                  "hook_payload": json.loads(marker.read_text()) if marker.exists() else None})


asyncio.run(main())
