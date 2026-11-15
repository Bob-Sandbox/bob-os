# bobos-sandbox: the native sandbox backend

This package runs Bob OS turns in containers that Bob OS manages itself. It uses Agno 3.2.0 exactly as released: only its external-agent interface (sessions, runs, human approval and cancel). It does not use `agno.sandbox`, and it needs no patch to Agno. The turn logic comes from `bobos_agent.turn.Turn` in `runtime/`, which this package imports and does not copy.

The server selects it with `BOBOS_SANDBOX_BACKEND=native` (CONTRACTS section 5). The orchestrator has made it the default.

## How a turn runs

1. `NativeBobAgent` (an Agno external agent, a subclass of `bobos_agent.BobAgent`) asks `SandboxManager` for the turn's container.
2. The manager makes sure the session's two volumes and the shared network exist. It starts the turn's infra container, which owns the turn's network namespace and has no volumes and no secrets. It sets the firewall in that namespace with a helper container (see "Network"). Only then does it start `podman run -i --rm` (or `docker run`) with `/usr/local/bin/python -I -m bobos_sandbox.runner` from `/`, joined to the infra container's network and process namespaces.
3. If any of this fails, everything is removed and the turn fails before Bob can start.
4. The host sends the turn request on the runner's stdin. The runner first checks the firewall from inside and refuses to run Bob if it is not in place. Then it runs the turn with `Turn`: it writes the agent's files, prepares or clones the workspace, runs Bob (or the fake), commits, and builds the section 2 output.
5. The runner sends events, approval requests and the result as JSON lines on stdout (`PROTOCOL.md`). The host turns them into Agno run events. An approval request pauses the Agno run, and the continuation's decision goes back to the same container, which still waits.
6. The container exits after the result and is removed. The volumes stay.

| Resource | Name | Lifetime |
|---|---|---|
| Volume | `<prefix>-<session>-work`, at `/workspace` | The session. `archive` removes it. |
| Volume | `<prefix>-<session>-home`, at `/home/bob` (`HOME`) | The session. Holds Bob's state (`~/.bob`) and the runner's copy of the session record. |
| Network | `<prefix>-net`, a plain bridge for all sandboxes | Kept. |
| Container | `<prefix>-<session>-<n>-infra` | One turn: owns the firewalled network namespace; exits by itself when the turn's processes are gone. |
| Container | `<prefix>-<session>-<n>-egress` | About 0.45 s: sets the turn's firewall, then exits. |
| Container | `<prefix>-<session>-<n>-git` | One turn, for a session with a repository: the git proxy (`bobos_sandbox.gitproxy`), uid 64000, in the infra network namespace but its own process namespace. It holds the git token; the turn never does. |
| Container | `<prefix>-<session>-<n>` | One turn: the runner and Bob. |

Every resource carries the labels `io.bobos.sandbox=<prefix>` and `io.bobos.session=<session id>`; containers also carry the turn number, start time and host. The container runs as `1000:1000` with a read-only root filesystem, a tmpfs `/tmp`, all capabilities dropped, `no-new-privileges`, 2 CPUs, 2 GB and 512 processes by default, and no host mounts. Variable and secret values go into an env file with mode 0600 in a private temporary folder, removed as soon as the container has started, so they are not on any command line and never enter the engine CLI's own environment. A sandbox variable named `DOCKER_HOST`, `PATH` and so on therefore reaches the container but cannot change how the server drives the engine. The one exception is a value of several lines, which an env file cannot hold: it goes through the CLI's environment as `-e NAME`, and is refused for names the engine reads. The engine binary is resolved to an absolute path once.

## Using it from the server

```python
from bobos_sandbox import NativeBobAgent, shared_manager

agent = NativeBobAgent.from_definition(
    definition,                      # CONTRACTS section 2
    id=agent_id, db=agno_db,         # Agno settings, as for BobAgent
    image="bobos-sandbox-native:0.1.0",
    env={"BOB_API_KEY": ...},
    git={"url": ..., "push": "branches", "token": ...},   # the git proxy's settings; never in env
    prefix="bobos-sbx",              # resource names
    network="isolated",              # or {"mode": "restricted", "allow": [...]}, "none", a network name
    engine="podman-remote",          # optional; default $BOBOS_ENGINE, podman, podman-remote, docker
)
async for item in agent.arun(text, session_id=sid, run_id=rid, stream=True, stream_events=True,
                             yield_run_output=True, metadata={"bobos": {"repository": {...}}}):
    ...
```

- **Result.** `bobos_agent.run_result(run)` reads the section 2 output (it is `run.metadata["bobos"]` on this backend).
- **Approvals.** These work as on the Agno-sandbox track. `agno.agents._hitl.submit_decisions(agent, run_id, session_id, None, tools)`, or `agent.acontinue_run(...)`, delivers the decision. The agent object can be a new one with the same `id` and `db`. The server's current `SandboxRunner.decide` works unchanged.
- **Cancel.** `await agent.acancel_run(run_id)`. The stream then ends with a `RunOutput` whose status is `CANCELLED`, and `stop_reason` is `cancelled`.
- **Archive.** `await agent.aarchive_session(session_id)`, or `await shared_manager(prefix).archive(session_id)`. This removes the session's containers and both volumes.
- **Server start.** `await shared_manager(prefix, engine=...).sweep()` removes turn containers that no live turn of this process owns, and per-turn networks left by the earlier version. Each removal is checked: the manager removes a container again until the engine no longer lists it (at most 30 s), because Docker refuses `rm -f` while its own `--rm` removal is still running. A container that does not go away is reported under `failed`. A turn's own clean-up (`TurnProcess.finish`) removes the turn container, then the `-git` proxy, the `-egress` helper and the `-infra` container, in the same checked way. A run row that the dead process left `running` or `paused` keeps its session busy: call `agent.acancel_run(run_id)` for it. That marks it cancelled, because no live handle exists. Reattaching to a turn after a restart is not possible (`can_reattach` is false), but the next turn resumes the session.
- **Inside the server container.** The manager uses the engine CLI. `docker` reads `DOCKER_HOST`. `podman-remote` reads `CONTAINER_HOST`, which the manager sets from `DOCKER_HOST` when it is missing, and plain `podman` also gets `--remote`. Both `podman-remote` and `docker` worked inside `bobos-server:0.1.0` with the Podman socket mounted (see "Verified"). The engine HTTP API was not used: a turn needs a two-way stdin and stdout stream, which `run -i` gives directly.
- **Redaction.** Pass `redact=` (a `str -> str` function) to `from_definition`. It is applied to every text before Agno gets it: content (chunks are released at whitespace, so a value split across two chunks is still caught), tool names, inputs and outputs, plan entries, approval requests, the whole `bobos` output and error messages (including the container's stderr). Session data and the run input are not passed through it. If `redact` raises, the turn fails instead of storing text that was not redacted.
- **Environment network.** Pass the environment's `network` setting straight through: `{"mode": "open"}` and `{"mode": "restricted", "allow": [...]}` are accepted as they are (see "Network"). `shared_manager` now keeps one manager for each prefix and engine, and each agent passes its own network for each turn.
- **Environment images.** The image must contain the runner. An environment with `packages` must therefore build on `bobos-sandbox-native:<version>`, not on `bobos-sandbox:<version>`, when this backend is used.

## Network

### What went wrong before, and why

The first version gave every turn its own Podman network with `--opt isolate=strict` and relied on netavark's rules to separate it. That failed in 2 of 11 test runs. A stress test (`tests/test_isolation_stress.py`) found the cause:

- **The cause.** With netavark 1.12.1 (iptables driver, as on this Podman 5.2 machine), tearing down any isolated network deletes the global rule `FORWARD -j NETAVARK_ISOLATION_1`. This happens when the network's last container stops, whether the network is `isolate=true` or `isolate=strict`. The chains for the other isolated networks stay, but nothing jumps to them any more, so isolation is off for every network on the machine. The next set-up of an isolated network adds the jump again. Every turn's own teardown therefore switched off isolation for the turns still running, and for other stacks on the machine (ixora and omnara use `isolate=true` networks). The rules were watched with `podman machine ssh sudo iptables -S` before and after one `isolate=true` network went up and down.
- **Why it was rare in the tests.** A probe usually ran right after a network set-up had added the jump again. With unrelated isolated networks created and removed in parallel, it failed every time.

### What the sandbox does now

Isolation no longer depends on the engine's network options. Every turn container gets its own firewall in its own network namespace:

1. All sandboxes join one plain bridge network, `<prefix>-net`. It is never torn down, so it never touches netavark's isolation rules.
2. Before the turn container exists, the manager starts the turn's infra container on that network. It runs as nobody, read-only, with no capabilities, no volumes and no secrets, and only waits. Then the manager runs `python -I -m bobos_sandbox.egress <policy>` in a helper container. The helper joins the infra container's network namespace (`--network container:<name>-infra`) and runs as root with only `NET_ADMIN`, a read-only root and no volumes. It installs an nftables table `inet bobos`, reads it back, and exits. Only then does the turn container start, inside that namespace. No process that can read the session volumes or the secrets exists before the rules do. The runner starts as `python -I` from `/`, so no file on the volumes (a `.pth` file or `usercustomize.py` in `~/.local`, a module in the working folder) is imported. The infra container shares its process namespace with the turn container, reaps orphans as process 1, and exits when the turn's processes are gone.
3. Before the runner starts Bob, it checks from inside the container that the rules are there. It sends one UDP datagram to each of several private addresses and to the default gateway (and in `restricted` mode also to a public address that is not allowed). A drop by the container's own netfilter rules makes `sendto()` fail with EPERM at once, and nothing else causes that error. If any address is not dropped, the turn fails with "The sandbox network isolation could not be verified", and Bob does not start.
4. The turn container has no capabilities at all and runs as uid 1000. Bob therefore cannot change the rules (`nft flush ruleset` fails), and without `NET_RAW` it cannot send raw packets past them.

The rules:

| Traffic | `isolated` (default, also `open`) | `restricted` |
|---|---|---|
| Loopback | allowed | allowed |
| DNS (port 53) to the name servers in `/etc/resolv.conf`, and on Docker to the upstream servers of its embedded resolver (`# ExtServers:` in that file), which forwards a query from the sandbox's own namespace | allowed | allowed |
| Private, shared, link-local, loopback, multicast and reserved IPv4 ranges: other sandboxes, the server and Postgres, the engine gateway, the host | dropped (TCP gets a reset, so it fails at once) | dropped |
| IPv6 | dropped (the sandbox networks are IPv4 only) | dropped |
| Other public addresses | allowed | only the addresses that the `allow` hosts resolve to when the turn starts, and allowed public CIDRs |
| Incoming connections | dropped; replies to the container's own connections pass | dropped |

Two more settings exist. With `none`, the container has no network. With the name of another network, the container joins that network with no firewall; this is for trusted setups and tests, such as the git daemon in `test_clone_patch_and_push`.

### The host

Ports that the host publishes on 127.0.0.1 are no longer reachable from a sandbox. That includes the Bob OS API on 7700. On a Podman machine the host is `host.containers.internal`, which is 192.168.127.254, inside 192.168.0.0/16. On Docker Desktop it is `host.docker.internal` (192.168.65.254), and on Linux the bridge gateway (in 172.16.0.0/12); both are private ranges as well. Postgres is not published at all. What stays reachable: any public address. If the host itself has a public IP address, a service that listens on all interfaces is reachable at that address, as from anywhere on the internet.

### `restricted`: what it does and does not do

The allow list is enforced by IP address. The helper resolves each host name once, when the turn starts, with the sandbox's own DNS. It allows those IPv4 addresses on all ports, plus any public CIDRs in the list. Private addresses are never allowed, even when an allowed name resolves to one; the helper's report (`handle.egress_report["warnings"]`) says so. The report also says what each name resolved to (`resolved`), when (`resolved_at`), through which name servers (`dns`, `dns_upstream`), and whether a name still resolves behind the rules (`dns_after_rules`). Its warnings reach the turn's output (`warnings`).

Limits:

- A host whose addresses change during the turn (large CDNs rotate them) can become unreachable mid-turn.
- Hosts that share an address with an allowed host are reachable too.
- DNS answers any name, so a sandbox can still learn addresses and leak data through DNS queries to the name server.
- The repository host and Bob's own API host must be in the list, or Bob cannot work. The server should add them.

A proxy that filters by host name (SNI) would close the first two gaps. It was not built.

### On Docker

The same design works on Docker without changes: `--network container:`, `NET_ADMIN` on the helper, and nftables inside the container's namespace. The rules use their own table and do not flush the ruleset, so Docker's embedded DNS at 127.0.0.11 (which uses nat rules in the same namespace) keeps working; its traffic goes over loopback. This was **not run on a Docker daemon**; there is none on this machine.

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

# 3b. Isolation stress test (not run by default): 40 rounds, 4 in parallel, with network churn
BOBOS_STRESS=40 BOBOS_STRESS_CHURN=1 uv run pytest tests/test_isolation_stress.py -s
#     the same against the old design (a strict network per turn), to see the failure
BOBOS_STRESS=40 BOBOS_STRESS_CHURN=1 BOBOS_STRESS_MODE=netavark uv run pytest tests/test_isolation_stress.py -s

# 4. Real Bob, two turns (costs credits, about 20 s; skipped without BOB_API_KEY)
uv run --env-file ../../bob-agent-sdk/.env pytest tests/test_paid.py -s
```

`uv run pytest -m "not paid"` runs levels 1 to 3. The tests name every container, volume and network `bobos-nat-<hex>-*` and remove them afterwards. The image is `localhost/bobos-sandbox-native:0.1.0`; set `BOBOS_NATIVE_IMAGE` to test another one.

## Verified (2026-11-14, Apple silicon Mac, Podman client 5.6.2, server 5.2.1, rootful machine)

All by running the tests above, unless the row says otherwise.

| Claim | Evidence |
|---|---|
| Two turns run in two containers, and the volumes carry the workspace and Bob's state | `test_two_turns_in_two_containers`. The containers `…-1` and `…-2`, the fake's turn counter on the home volume says turn 2, and `changed_files` is `fake-1.txt`, `fake-2.txt`. No container is left after each turn; only the shared network stays. |
| Repository clone, session branch, patch, push | `test_clone_patch_and_push`. A clone from a git daemon on a named network (the default firewall blocks private addresses), branch `bobos/<8>`, a cumulative patch, the second turn without `repository` in the metadata, `/bobos:push` to the bare repository, and author `Bob OS <bobos@localhost>`. |
| Approval allow and deny | `test_approval_pause_and_continue[True/False]`. The run is `PAUSED` in Postgres while its container waits. A new agent object continues it. Allow writes `approved-1.txt`, deny does not. |
| Interrupt | `test_interrupt_a_slow_turn`. `acancel_run` during `SLOW` ends the run `CANCELLED` in under 10 s, with `stop_reason: cancelled` and the workspace report. The next turn continues. |
| A failed turn still reports, and the session continues | `test_failed_turn_reports_and_session_continues`. |
| Archive removes the session's volumes only | `test_archive_removes_volumes`. |
| A killed host leaves no running container, and the session resumes | `test_killed_host_leaves_no_container_and_session_resumes`. `SIGKILL` of the host process group during `SLOW`. The container was gone **0.2 to 0.8 s** later, because the end of stdin reached the runner. A new process then ran the next turn, and the fake was at turn 2 of the same session: the session was resumed, not started again. |
| Orphan sweep | `test_sweep_removes_orphans`. |
| Network isolation | `test_network_isolation`, with two real turn containers. From sandbox A's namespace, as uid 1000 with no capabilities: another sandbox (B), a container on a normal network (as the server and Postgres are) and a port published on the host's 127.0.0.1 are blocked, and `pypi.org` is reachable. `nft flush ruleset` fails in the sandbox. |
| Isolation under load | `test_isolation_stress.py`, 40 rounds of 2 sandboxes, 4 in parallel; see the table below. |
| `restricted` | `test_restricted_network`. With `allow: ["pypi.org"]`: `pypi.org` reachable, `example.com` and the host blocked. |
| Planted code does not run before the firewall | `test_code_planted_on_the_volumes_does_not_run_before_the_firewall`. After turn 1, a `.pth` file and `usercustomize.py` in `~/.local/lib/python3.12/site-packages`, plus `bobos_sandbox/__init__.py`, `bobos_agent/__init__.py` and `sitecustomize.py` in `/workspace`, are written to the volumes. Each would record that it ran and try to reach the host. Turn 2 completes, nothing ran, and the host listener saw no request. By hand, the same files did run under the old start (`python -m` from `/workspace`). The unit test `test_start_turn_order_puts_the_firewall_first` checks the order (infra, firewall, turn container) and that the infra container has no volumes or secrets. |
| A removed shared network | `test_turn_after_the_shared_network_was_removed`, and a unit test: the manager creates it again and retries once. |
| Engine variables in a sandbox's env | `test_engine_variables_reach_the_container_but_not_the_cli`: `DOCKER_HOST`, `CONTAINER_HOST`, `PATH`, a value with spaces, `#` and `=`, and a value of two lines reach the container unchanged, and the turn starts normally. |
| Redaction | `test_redact_reaches_everything_agno_gets` (unit): a secret in text split across two chunks, plan entries, tool input and output, the patch, `changed_files` and the container stderr of a failed turn; none reaches Agno's events or run. |
| Oversized messages | `test_runner_send_survives_oversized_and_unencodable_messages` (unit): a 17 MB tool output is cut; a lone surrogate is replaced; a result with 90,000 changed files becomes a small error result, so the host always gets one. The runner caps `changed_files` at 2,000 entries (`changed_files_truncated`, `changed_files_total`), tool outputs at 64 KB, and large tool inputs. |
| Fail closed | `test_no_firewall_fails_closed`. A manager whose firewall step does nothing: the turn fails with "network isolation could not be verified", no content is streamed, and the fake's state file was never written, so Bob never ran. The same check runs as a unit test with the local runner. |
| Inside the server container, through the socket only | Run by hand: `bobos-server:0.1.0` with `/run/podman/podman.sock` mounted at `/var/run/docker.sock`, `--security-opt label=disable`, `DOCKER_HOST` set, and this package on `PYTHONPATH`. Two fake turns, then an archive, with `BOBOS_ENGINE=podman-remote` and again with `BOBOS_ENGINE=docker`. Each turn took 0.75 to 0.95 s. Again with the firewall: one `isolated` and one `restricted` turn with each CLI completed in 1.09 to 1.27 s. A completed turn means the runner's in-container firewall check passed. |
| Real Bob, two turns | `test_real_bob_two_turns`. Turn 1 got a random code word and made `token.txt` with a shell command whose output Bob did not see. Turn 2, in a new container, returned both values. The agent's rule file was active. Before the firewall: cost 0.057 in total, 19.9 s. Behind the firewall (Bob reaches its API as a public host): passed in 16.6 s. One run behind the firewall failed earlier because Bob's turn 1 changed no file although it said it ran the command; the reason was not captured, and it is most likely Bob's own behaviour, not the network (turn 1 completed and returned text). |
| The image has Agno without patches | `build.sh` fails if `agno.sandbox.protocol` names `"bob"`. The image reinstalls the `agno==3.2.0` wheel over the base image's patched copy. |

### Isolation stress test

`tests/test_isolation_stress.py`, 40 rounds each, 4 in parallel. Each round has two sandboxes and probes from one to the other, to a server on a normal network, to a port the host publishes, and to the internet. "Churn" means unrelated plain, `isolate=true` and `isolate=strict` networks with a container were created and removed all the time, as other stacks on the machine do.

| Design | Calm machine | With churn |
|---|---|---|
| Before: one `isolate=strict` network per turn | 0 of 40 leaked to the peer or server (the host was reachable in 40 of 40) | **39 of 40 leaked (97.5 %)**: peer 32, server 39, host 40 |
| After: the in-namespace firewall | 0 of 80 (two runs) | **0 of 40** (58 churn networks); **0 of 80** with 8 in parallel (59 churn networks); with the infra container (current design) **0 of 40** (121 churn networks) |

### Timings

`test_timing.py`: 5 cold turns of one session with fake Bob, through `NativeBobAgent` and Postgres. Each turn starts the infra container, the firewall helper and the turn container, and removes them afterwards.

| Step | Time |
|---|---|
| Start: volumes (cached), infra container, firewall helper, turn container until the runner is `ready` | 1.36 to 1.92 s |
| Inside the runner: firewall check, request to result, fake Bob, git commit and report | 0.02 to 0.03 s |
| Finish: runner exit, `--rm`, infra container removed | 0.60 to 0.73 s |
| **Sandbox overhead of a cold turn** (total minus fake Bob) | **2.04 to 2.67 s, median 2.29 s** |
| Earlier versions: firewall set after the turn container started; no firewall (a network per turn) | median 1.49 s; median 1.35 s |
| Inside the server container (socket, no Mac-to-VM hop), firewall set after start | 1.1 to 1.3 s for a whole turn (run by hand; not measured again with the infra container) |

The proof measured about 4.5 to 5 s of sandbox overhead for each cold turn with Agno's sandbox: create 1.1 s, ready 0.8 s, restore 1.25 s, capture 1.35 s, destroy 0.9 s. Closing the start-up window (finding 1 of the review) costs one more container per turn, about 0.8 s. The first turn of a session is slower, because it creates the volumes (and, the first time, the shared network).

## Does not work, or not verified

- **Docker was not tested.** No Docker daemon was available. The `docker` CLI ran only against Podman's socket. The firewall design does not depend on the engine (see "On Docker"), but it was not run there.
- **A public host address stays reachable** (see "The host"), and `restricted` is enforced by IP address with the limits listed there.
- **Isolated networks of other stacks are still broken by netavark.** The fix keeps Bob OS's sandboxes isolated. It does not repair netavark: whenever any `isolate=true` network on the machine is torn down, those other networks lose their isolation until the next set-up. Bob OS no longer causes this, because it no longer tears down isolated networks. A newer netavark, or the nftables firewall driver, may not have the bug; this was not checked.
- **Secret values are visible to `inspect`.** They are not on a command line, but they are in the container's configuration, and any command Bob runs can read them. This is the same as on the Agno-sandbox track.
- **Not run:** a long Bob session or a large workspace, the AgentOS HTTP routes and the durable queue (the tests call `arun` directly), a stored `NativeBobAgent` component (it is not storable on purpose: `env` holds secrets), MCP servers and hooks with real Bob (they come from `Turn`, which runtime-dev tests), and several server replicas.

## Compared with the Agno-sandbox backend

| | Agno sandbox (`agno`) | Native (`native`) |
|---|---|---|
| Patches to Agno | 3 patch files in private modules (runtime, Podman, stored agent) | None |
| Agno code used | `agno.sandbox` coordinator, leases, checkpoints, `DockerSandbox` | `BaseExternalAgent`, the HITL bridge, cancel |
| Where the session lives between turns | A checkpoint archive (workspace and Bob's state) in a checkpoint store | Two named volumes |
| Cold turn overhead | about 4.5 to 5 s | about 2.3 s, firewall included |
| A cancelled or failed turn | Rolled back to the last checkpoint | Its work is committed and kept |
| Server dies during a turn | Lease and coordinator recovery | The container ends within 1 s (end of stdin) or 30 s (heartbeat), and the next turn resumes from the volumes |
| Network isolation on Podman | Agno's `isolated` mode fails on Podman; a shared `isolate=true` network does not separate sandboxes from each other, and netavark drops isolation when any isolated network is torn down | A firewall in each sandbox's own namespace, checked before Bob starts: sandboxes, the server network and the host are blocked; 0 leaks in the stress test |
| Allow list (`restricted`) | Not available | By IP address, resolved when the turn starts |
| Reattach to a live turn after a restart | Yes | No |
| Several server replicas or hosts | Leases in Postgres; a checkpoint in S3 can move to another host | One host only: the volumes are local, and no lease stops two servers from running the same session |
| Checkpoint history | Each run has a checkpoint; older states can be opened | None: the volume holds only the current state; git history on the session branch is the record of the workspace |
| Durability | The checkpoint store | The engine's volumes. Losing a volume loses Bob's conversation (the database keeps only its id) |

What this backend lacks: checkpoints in object storage, moving a session to another host, leases for several servers, history of Bob's state, and reattach after restart.

What it gains: no patches to Agno's private code, so an Agno upgrade only has to keep its public external-agent interface. Turns are about twice as fast. Sandboxes are isolated from each other, the server and the host, and a sandbox whose isolation cannot be confirmed does not run Bob. A cancelled turn keeps its work. And the code that Bob OS must maintain is small: about 1,700 lines in five modules, with the turn logic itself in `bobos_agent.turn`.
