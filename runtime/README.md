# Bob OS runtime (`bobos-runtime`)

The runtime runs IBM Bob Shell inside a per-session sandbox container. The
Bob OS server and the sandbox image both install it.

| Part | Where |
|---|---|
| `BobAgent`, the Agno external agent | `bobos_agent/agent.py` |
| One turn without Agno (workspace, files, Bob or the fake, run output) | `bobos_agent/turn.py`, `workspace.py`, `materialize.py`, `fake.py` |
| The sandbox factory | `bobos_agent/sandbox.py` |
| Agno patches | `agno-patches/` (see its README) |
| Vendored `bob-agent-sdk` | `vendor/` (see `vendor/VENDORED.md`) |
| The sandbox image | `../images/sandbox/` |

## Set up

```bash
cd runtime
uv sync
sh agno-patches/apply.sh .venv/lib/python3.12/site-packages   # again after every uv sync
../images/sandbox/build.sh                                      # bobos-sandbox:0.1.0
```

## Tests

| Level | Command | Needs |
|---|---|---|
| Unit | `uv run pytest -m "not integration and not paid"` | nothing |
| Integration (fake Bob in real sandboxes) | `uv run pytest -m integration` | Podman or Docker, the image |
| Paid (real Bob, one tiny turn) | `uv run --env-file ../../bob-agent-sdk/.env pytest -m paid` | `BOB_API_KEY`; costs credits |

Integration tests start their own Postgres (`bobos-rt-pg`, on a free local
port) and name every container, volume and network `bobos-rt-*`. They remove
them when they finish. `BOBOS_TEST_IMAGE` picks another image.
