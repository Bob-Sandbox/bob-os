# Bob OS runtime (`bobos-runtime`)

The runtime runs IBM Bob Shell inside a per-session sandbox container. The Bob
OS server and the sandbox image both install it. Its import name is
`bobos_agent`.

| Part | Where |
|---|---|
| `BobAgent`, the Agno external agent (thin layer) | `bobos_agent/agent.py` |
| One turn without Agno: workspace, files, Bob or the fake, run output | `bobos_agent/turn.py`, `workspace.py`, `materialize.py`, `fake.py` |
| The sandbox factory | `bobos_agent/sandbox.py` |
| Agno patches | `agno-patches/` (each hunk is explained in its README) |
| Vendored `bob-agent-sdk` | `vendor/` (source commit in `vendor/VENDORED.md`) |
| The sandbox image | `../images/sandbox/` |

## Set up

```bash
cd runtime
uv sync
sh agno-patches/apply.sh .venv/lib/python3.12/site-packages   # again after every uv sync
../images/sandbox/build.sh                                      # builds bobos-sandbox:0.1.0
```

`build.sh [tag]` uses `$BOBOS_ENGINE`, else `podman`, else `docker`. To install the
runtime in another image: `pip install runtime/vendor/bob-agent-sdk runtime`, with
`agno==3.2.0`, then run `apply.sh` on that site-packages.

## Tests

| Level | Command | Needs |
|---|---|---|
| Unit | `uv run pytest -m "not integration"` | nothing |
| Integration (fake Bob in real sandboxes) | `uv run pytest -m "integration and not paid"` | Podman or Docker, the image |
| Paid (real Bob, two tiny turns) | `uv run --env-file ../../bob-agent-sdk/.env pytest -m paid` | `BOB_API_KEY`; costs credits |

Integration tests start their own Postgres (`bobos-rt-pg`, on a free local
port). They name every container, volume and network `bobos-rt-*` and remove
them when they finish. `BOBOS_TEST_IMAGE` picks another image.

## Using it from the server

```python
from agno.sandbox._harness import coordinator
from bobos_agent import BobAgent, run_result
from bobos_agent.sandbox import build_sandbox

sandbox = build_sandbox(
    image="bobos-sandbox:0.1.0",
    name_prefix="bobos-sbx",                 # containers bobos-sbx-<hash>, volumes ...-workspace / -runtime
    checkpoint_dir="/var/lib/bobos/checkpoints",
    env={"BOB_API_KEY": key},                # plus the agent's and environment's secrets (no git token: no proxy here)
    docker_binary="podman-remote",           # default: $BOBOS_ENGINE, podman, podman-remote, docker
)                                            # network defaults to <name_prefix>-net, created if missing
agent = BobAgent.from_definition(definition, id=definition["name"], db=postgres_db, sandbox=sandbox)
coordinator(agent).warm_computer_seconds = 0   # optional: no warm container between turns

async for item in agent.arun(text, session_id=sid, stream=True, stream_events=True, yield_run_output=True,
                             metadata={"bobos": {"repository": {"url": url, "ref": "main"}}}):
    ...
output = run_result(final_run)   # {"stop_reason", "usage", "workspace", "warnings"?}
```

- **Events.** `RunContent` chunks, `ToolCallStarted` / `ToolCallCompleted`
  (with Bob's tool names, such as `write_file`, `execute_command`), and a
  `CustomEvent` for the plan: `.name == "bob_plan"`, `.entries == [{"content",
  "status"}]`. In stored events only `.metadata` keeps that data
  (`{"name": "bob_plan", "entries": [...]}`).
- **Approvals** (`approval: ask`). The stream yields `RunPaused` with the tool in
  `event.tools` (`requires_confirmation`). Set `tool.confirmed = True` or `False` and call
  `await agent.acontinue_run(run_id=..., session_id=..., updated_tools=[tool])`
  while the original stream is still being consumed. The original stream then
  continues to the end of the turn.
- **Push.** The input `/bobos:push` commits pending changes and pushes the
  session branch to `origin`. The content says what was pushed. Without a
  repository, or when the push fails, the run is an error.
- **Cancel.** `await agent.acancel_run(run_id)` stops the turn. A direct
  `arun` stream then raises `RunCancelledException`. The stored run is
  `CANCELLED`, and the workspace goes back to the last completed turn.
- **Fake Bob.** `BOBOS_FAKE_BOB=1` in the sandbox env. Every turn writes
  `fake-<n>.txt` and says "Fake Bob turn n". `APPROVAL` in the input asks for
  approval first, `SLOW` runs about 30 s, `FAIL` fails the turn, and `MANY` needs
  3 model requests instead of 1. `BOBOS_FAKE_COST` sets the cost of each request
  (default 0). See `bobos_agent/fake.py`.
- **Limits.** `max_turns` (model requests) and `max_cost` (Bobcoins) apply to the
  whole session. The running totals are kept in session data under `bobos_usage`.
  Each turn gets only what is left. When nothing is left, Bob does not start: the turn
  completes with `stop_reason` `max_turns` or `max_cost` and a message that says so.
  A turn that fails or is cancelled on the Agno-sandbox track is rolled back, and so is
  its usage.
- **Patch.** `patch` is always text. When the diff is not valid UTF-8, `patch_base64`
  also carries the exact bytes. `changed_files` paths are the real paths, not git's
  quoted form.

## Where the definition goes in the sandbox

`HOME` is `/runtime/native`, which is checkpointed with the turn.

| Part | Written to |
|---|---|
| Own mode (`instructions` + `groups`) and `modes.yaml` | `$HOME/.bob/settings/custom_modes.yaml`. The own mode's slug is the agent name. |
| Skills | `$HOME/.bob/skills/<name>/` |
| Rules | `$HOME/.bob/rules/<file>.md` |
| Subagents | `<workspace>/.bob/agents/<name>.md`, added to `.git/info/exclude`. Bob reads subagents only from the workspace. |
| The whole agent folder | `$HOME/.bobos/agent/`. Hook commands that start with `./` run from here. |
| MCP servers | ACP session options, after `${NAME}` expansion. They are never written to disk, because their values can hold secrets. |
| Hooks | bob-agent-sdk hook callbacks that run the commands (stdin JSON, exit 2 blocks, JSON stdout is the reply). The SDK registers its hook command in `$HOME/.bob/settings/settings.json` (`hook_scope="global"`), not in the repository. |
| Bob OS's own rule | `$HOME/.bob/rules/bobos-workspace.md`. It names the paths below, so that Bob leaves them out when it describes or reviews the repository. |

Bob works in `/workspace/repository` when the session has a repository, and in `/workspace` when it has none.

### What a session adds to the workspace

bob-agent-sdk keeps its bookkeeping in `$HOME/.bob-agent-sdk/workspaces/` and its hook entries in Bob's global settings, so it writes nothing to the workspace. Two things remain there, because Bob needs or makes them:

| Path | Why it is in the workspace | In git |
|---|---|---|
| `.bob/agents/<name>.md` | Bob 2.1.0 reads subagents only from `<workspace>/.bob/agents/`. Only when the agent has subagents. | Added to `.git/info/exclude` |
| `.bob/plugins/` (empty) | Bob creates it in every workspace it opens. | Git does not track empty folders |

Bob's file tools and shell commands still show these two paths; the rule above tells Bob they are not part of the repository. A `.bobignore` file would not help: Bob reads it only at the workspace root, `list_files` matches it against file names only, and Bob reads its own subagent files through the same filter.
