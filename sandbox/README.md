# bobos-sandbox: the native sandbox backend

This package runs Bob OS turns in containers that Bob OS manages itself. It uses Agno 3.2.0 exactly as released: only its external-agent interface (sessions, runs, human approval and cancel). It does not use `agno.sandbox`, and it needs no patch to Agno. The turn logic comes from `bobos_agent.turn.Turn` in `runtime/`, which this package imports and does not copy.

The server selects it with `BOBOS_SANDBOX_BACKEND=native` (CONTRACTS section 5). The default stays `agno`.

## How a turn runs

1. `NativeBobAgent` (an Agno external agent, a subclass of `bobos_agent.BobAgent`) asks `SandboxManager` for the turn's container.
2. The manager makes sure the session's two volumes exist, creates a network for this turn, and starts `podman run -i --rm` (or `docker run`) with `python -m bobos_sandbox.runner`.
3. The host sends the turn request on the runner's stdin. The runner runs the turn with `Turn`: it writes the agent's files, prepares or clones the workspace, runs Bob (or the fake), commits, and builds the section 2 output.
4. The runner sends events, approval requests and the result as JSON lines on stdout (`PROTOCOL.md`). The host turns them into Agno run events. An approval request pauses the Agno run, and the continuation's decision goes back to the same container, which still waits.
5. The container exits after the result and is removed. The network is removed. The volumes stay.

| Resource | Name | Lifetime |
|---|---|---|
| Volume | `<prefix>-<session>-work`, at `/workspace` | The session. `archive` removes it. |
| Volume | `<prefix>-<session>-home`, at `/home/bob` (`HOME`) | The session. Holds Bob's state (`~/.bob`) and the runner's copy of the session record. |
| Network | `<prefix>-<session>-<n>-net` | One turn. |
| Container | `<prefix>-<session>-<n>` | One turn. |

Every resource carries the labels `io.bobos.sandbox=<prefix>` and `io.bobos.session=<session id>`; containers also carry the turn number, start time and host. The container runs as `1000:1000` with a read-only root filesystem, a tmpfs `/tmp`, all capabilities dropped, `no-new-privileges`, 2 CPUs, 2 GB and 512 processes by default, and no host mounts. Secret values go to the engine CLI in its own environment and the CLI gets `-e NAME` only, so the values are not on any command line.

## Using it from the server

```python
from bobos_sandbox import NativeBobAgent, shared_manager

agent = NativeBobAgent.from_definition(
    definition,                      # CONTRACTS section 2
    id=agent_id, db=agno_db,         # Agno settings, as for BobAgent
    image="bobos-sandbox-native:0.1.0",
    env={"BOB_API_KEY": ..., "GIT_TOKEN": ...},
    prefix="bobos-sbx",              # resource names
    network="isolated",              # or "none", or an existing network name
    engine="podman-remote",          # optional; default $BOBOS_ENGINE, podman, podman-remote, docker
)
async for item in agent.arun(text, session_id=sid, run_id=rid, stream=True, stream_events=True,
                             yield_run_output=True, metadata={"bobos": {"repository": {...}}}):
    ...
```

- **Result.** `bobos_agent.run_result(run)` reads the section 2 output (it is `run.metadata["bobos"]` on this backend).
- **Approvals.** These work as on the Agno-sandbox track. `agno.agents._hitl.submit_decisions(agent, run_id, session_id, None, tools)`, or `agent.acontinue_run(...)`, delivers the decision. The agent object can be a new one with the same `id` and `db`. The server's current `SandboxRunner.decide` works unchanged.
- **Cancel.** `await agent.acancel_run(run_id)`. The stream then ends with a `RunOutput` whose status is `CANCELLED`, and `stop_reason` is `cancelled`.
- **Archive.** `await agent.aarchive_session(session_id)`, or `await shared_manager(prefix).archive(session_id)`. This removes the containers, the networks and both volumes.
- **Server start.** `await shared_manager(prefix, engine=...).sweep()` removes turn containers and networks that no live turn of this process owns. A run row that the dead process left `running` or `paused` keeps its session busy: call `agent.acancel_run(run_id)` for it. That marks it cancelled, because no live handle exists. Reattaching to a turn after a restart is not possible (`can_reattach` is false), but the next turn resumes the session.
- **Inside the server container.** The manager uses the engine CLI. `docker` reads `DOCKER_HOST`. `podman-remote` reads `CONTAINER_HOST`, which the manager sets from `DOCKER_HOST` when it is missing, and plain `podman` also gets `--remote`. Both `podman-remote` and `docker` worked inside `bobos-server:0.1.0` with the Podman socket mounted (see "Verified"). The engine HTTP API was not used: a turn needs a two-way stdin and stdout stream, which `run -i` gives directly.
- **Environment images.** The image must contain the runner. An environment with `packages` must therefore build on `bobos-sandbox-native:<version>`, not on `bobos-sandbox:<version>`, when this backend is used.

### When the server dies during a turn

The container stops by itself, and the session continues on the next turn:

- When the host process dies, the runner's stdin closes, and the runner stops the turn. If the engine does not pass the end of stdin on, the runner also stops when it gets no `ping` for `heartbeat_timeout` seconds (30 by default). `max_turn_seconds` (2 hours by default) limits every turn. In each case the runner stops Bob, commits the work so far on the session branch, writes the session record to the home volume, and exits. `--rm` then removes the container.
- The next turn starts a new container on the same volumes. The runner merges the host's session record with the copy on the home volume. So Bob's conversation resumes even when the host never received the cut-off turn's result.
- If a new turn starts while the old container still runs, the manager first removes the old container (SIGTERM, which the runner treats as a stop, then SIGKILL after 5 s). Two containers never use the same volumes at the same time.

## Running it

Requirements: Podman (or Docker) with a running machine, `uv`, and the images. Run all commands from this folder.

```bash
uv sync

# Images: the base image from runtime-dev, then this one (about 20 s)
../images/sandbox/build.sh 0.1.0
../images/sandbox-native/build.sh 0.1.0        # BASE_IMAGE=... to use another base

# 1. Unit tests: protocol, command building, the runner as a local process (no engine, about 30 s)
uv run pytest tests/test_unit.py

# 2. Integration tests with fake Bob in real containers (Postgres in a container, about 90 s)
uv run pytest tests/test_native_fake.py -s

# 3. Timing against the proof's numbers (about 15 s)
uv run pytest tests/test_timing.py -s

# 4. Real Bob, two turns (costs credits, about 20 s; skipped without BOB_API_KEY)
uv run --env-file ../../bob-agent-sdk/.env pytest tests/test_paid.py -s
```

`uv run pytest -m "not paid"` runs levels 1 to 3. The tests name every container, volume and network `bobos-nat-<hex>-*` and remove them afterwards. The image is `localhost/bobos-sandbox-native:0.1.0`; set `BOBOS_NATIVE_IMAGE` to test another one.

## Verified (2026-11-14, Apple silicon Mac, Podman client 5.6.2, server 5.2.1, rootful machine)

All by running the tests above, unless the row says otherwise.

| Claim | Evidence |
|---|---|
| Two turns run in two containers, and the volumes carry the workspace and Bob's state | `test_two_turns_in_two_containers`. The containers `…-1` and `…-2`, the fake's turn counter on the home volume says turn 2, and `changed_files` is `fake-1.txt`, `fake-2.txt`. No container or network is left after each turn. |
| Repository clone, session branch, patch, push | `test_clone_patch_and_push`. A clone from a git daemon, branch `bobos/<8>`, a cumulative patch, the second turn without `repository` in the metadata, `/bobos:push` to the bare repository, and author `Bob OS <bobos@localhost>`. |
| Approval allow and deny | `test_approval_pause_and_continue[True/False]`. The run is `PAUSED` in Postgres while its container waits. A new agent object continues it. Allow writes `approved-1.txt`, deny does not. |
| Interrupt | `test_interrupt_a_slow_turn`. `acancel_run` during `SLOW` ends the run `CANCELLED` in under 10 s, with `stop_reason: cancelled` and the workspace report. The next turn continues. |
| A failed turn still reports, and the session continues | `test_failed_turn_reports_and_session_continues`. |
| Archive removes the session's volumes only | `test_archive_removes_volumes`. |
| A killed host leaves no running container, and the session resumes | `test_killed_host_leaves_no_container_and_session_resumes`. `SIGKILL` of the host process group during `SLOW`. The container was gone **0.8 s** later, because the end of stdin reached the runner. A new process then ran the next turn, and the fake was at turn 2 of the same session: the session was resumed, not started again. |
| Orphan sweep | `test_sweep_removes_orphans`. |
| Network isolation | `test_network_isolation`. A sandbox reaches the internet (`pypi.org`), but not a container on a normal network (as the server and Postgres are) and not another sandbox. **This was not reliable, see "Does not work".** |
| Inside the server container, through the socket only | Run by hand: `bobos-server:0.1.0` with `/run/podman/podman.sock` mounted at `/var/run/docker.sock`, `--security-opt label=disable`, `DOCKER_HOST` set, and this package on `PYTHONPATH`. Two fake turns, then an archive, with `BOBOS_ENGINE=podman-remote` and again with `BOBOS_ENGINE=docker`. Each turn took 0.75 to 0.95 s. |
| Real Bob, two turns | `test_real_bob_two_turns`. Turn 1 got a random code word and made `token.txt` with a shell command whose output Bob did not see. Turn 2, in a new container, returned both values. The agent's rule file was active. Cost 0.028 and 0.029 (total 0.057). Bob took 5.4 s and 4.0 s. The whole test took 19.9 s, Postgres start included. |
| The image has Agno without patches | `build.sh` fails if `agno.sandbox.protocol` names `"bob"`. The image reinstalls the `agno==3.2.0` wheel over the base image's patched copy. |

### Timings

`test_timing.py`: 5 cold turns of one session with fake Bob, through `NativeBobAgent` and Postgres. Each turn creates and removes its network and its container.

| Step | Time |
|---|---|
| Start: volumes (cached), network create, `run` until the runner is `ready` | 0.76 to 1.14 s |
| Inside the runner: request to result, fake Bob, git commit and report | 0.02 to 0.03 s |
| Finish: runner exit, `--rm`, network remove | 0.44 to 0.58 s |
| **Sandbox overhead of a cold turn** (total minus fake Bob) | **1.23 to 1.82 s, median 1.35 s** |
| The same, inside the server container (socket, no Mac-to-VM hop) | about 0.75 s for a whole turn (2 turns run by hand) |

The proof measured about 4.5 to 5 s of sandbox overhead for each cold turn with Agno's sandbox: create 1.1 s, ready 0.8 s, restore 1.25 s, capture 1.35 s, destroy 0.9 s. This backend has no restore and no capture, and it makes fewer engine calls. The first turn of a session is about 0.3 s slower, because it creates the volumes.

## Does not work, or not verified

- **Network isolation was flaky on this machine.** `test_network_isolation` failed in 2 of 11 runs; the last 5 full-suite runs in a row passed. In one failure the probe reached both a container on a normal network and another sandbox. In the other it reached only the other sandbox. The same setup by hand, and in loops of 6 to 8 runs, always blocked. The cause is not known. The engine uses netavark 1.12.1 with the iptables firewall driver, and other implementers created and removed networks on the same machine at the same time. A race in netavark's rule handling is a plausible cause, but this was not proved. Until it is explained, treat isolation on Podman as best effort, not as a guarantee.
- **The host stays reachable.** `host.containers.internal` (192.168.127.254 on the Podman machine) reaches ports that the Mac publishes on 127.0.0.1, including the Bob OS API port 7700, which needs the bearer token. Blocking it needs a firewall rule in the engine's VM or host, and the sandbox cannot set one. Postgres is not published in the topology, so it is not reachable this way.
- **Docker was not tested.** No Docker daemon was available. The `docker` CLI ran only against Podman's socket. The Docker network option (`enable_icc=false`, plus Docker's default isolation between bridge networks) is from Docker's documentation and was not run.
- **`network.mode: restricted` (an allow list of hosts) is not enforced.** Only `isolated`, `none` and a named network exist.
- **Secret values are visible to `inspect`.** They are not on a command line, but they are in the container's configuration, and any command Bob runs can read them. This is the same as on the Agno-sandbox track.
- **Not run:** a long Bob session or a large workspace, the AgentOS HTTP routes and the durable queue (the tests call `arun` directly), a stored `NativeBobAgent` component (it is not storable on purpose: `env` holds secrets), MCP servers and hooks with real Bob (they come from `Turn`, which runtime-dev tests), and several server replicas.

## Compared with the Agno-sandbox backend

| | Agno sandbox (`agno`) | Native (`native`) |
|---|---|---|
| Patches to Agno | 3 patch files in private modules (runtime, Podman, stored agent) | None |
| Agno code used | `agno.sandbox` coordinator, leases, checkpoints, `DockerSandbox` | `BaseExternalAgent`, the HITL bridge, cancel |
| Where the session lives between turns | A checkpoint archive (workspace and Bob's state) in a checkpoint store | Two named volumes |
| Cold turn overhead | about 4.5 to 5 s | about 1.35 s (0.75 s inside the server container) |
| A cancelled or failed turn | Rolled back to the last checkpoint | Its work is committed and kept |
| Server dies during a turn | Lease and coordinator recovery | The container ends within 1 s (end of stdin) or 30 s (heartbeat), and the next turn resumes from the volumes |
| Network isolation on Podman | Agno's `isolated` mode fails on Podman; a shared `isolate=true` network does not separate sandboxes from each other | A strict network for each turn; separates sandboxes and the server network, but was flaky here |
| Reattach to a live turn after a restart | Yes | No |
| Several server replicas or hosts | Leases in Postgres; a checkpoint in S3 can move to another host | One host only: the volumes are local, and no lease stops two servers from running the same session |
| Checkpoint history | Each run has a checkpoint; older states can be opened | None: the volume holds only the current state; git history on the session branch is the record of the workspace |
| Durability | The checkpoint store | The engine's volumes. Losing a volume loses Bob's conversation (the database keeps only its id) |

What this backend lacks: checkpoints in object storage, moving a session to another host, leases for several servers, history of Bob's state, reattach after restart, and `restricted` networks.

What it gains: no patches to Agno's private code, so an Agno upgrade only has to keep its public external-agent interface. Turns are about three times faster. Isolation between sandboxes works on Podman, although not yet reliably. A cancelled turn keeps its work. And the code that Bob OS must maintain is small: about 1,200 lines in four modules, with the turn logic itself in `bobos_agent.turn`.
