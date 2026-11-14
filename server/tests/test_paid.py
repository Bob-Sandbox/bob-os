"""One small turn with real Bob through a real sandbox. Costs credits.

Run: uv run --env-file ../../bob-agent-sdk/.env pytest -m paid
Skipped unless BOB_API_KEY is set. The key goes into the vault through the API from this
process's environment and is never printed.
"""

from __future__ import annotations

import os

import pytest

from conftest import running_app
from test_api import wait_idle
from test_integration import backend, settings  # noqa: F401  (fixtures)

pytestmark = pytest.mark.paid


@pytest.fixture
def real_settings(settings):  # noqa: F811
    if not os.environ.get("BOB_API_KEY"):
        pytest.skip("BOB_API_KEY is not set")
    settings.fake_bob = False
    return settings


async def test_one_real_bob_turn(real_settings):
    key = os.environ["BOB_API_KEY"]
    async with running_app(real_settings) as client:
        await client.post("/v1/agents/apply", json={"manifest": {"name": "paid-agent", "approval": "auto",
                                                                  "limits": {"max_turns": 3}},
                                                     "instructions": "You answer in one word."})
        assert (await client.put("/v1/secrets/BOB_API_KEY", json={"value": key})).status_code == 200
        r = await client.post("/v1/sessions", json={"agent": "paid-agent", "message": "Reply with only the word: pong"})
        assert r.status_code == 200
        s = await wait_idle(client, r.json()["id"], timeout=240)
        events = (await client.get(f"/v1/sessions/{s['id']}/events")).text
        result = (await client.get(f"/v1/sessions/{s['id']}/result")).json()
        assert s["reason"] == "end_turn", events[-2000:]
        assert "pong" in (result["answer"] or "").lower()
        assert result["usage"].get("total_cost", 0) > 0
        assert key not in events and key not in str(result)
