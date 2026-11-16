# Security regression suite

This suite checks, on a running Bob OS stack, that the platform keeps the promises of [docs/security.md](../../docs/security.md). It reads the configuration of live sandbox containers, sends requests to the API, and makes plain TCP connections from inside a sandbox. Each test compares what it sees with the expected value.

The suite runs with fake Bob, so no language model decides anything and no credits are spent. A test that needs to act as one of Bob's commands runs `podman exec` or `docker exec` as uid 1000 in the live turn container of a session. That process has the user, mounts and network of a command that Bob runs.

## What each group checks

| Group | Name | What it checks |
|---|---|---|
| 7 | `api` | Every `/v1` route and the read-only AgentOS routes answer 401 without the token (also with a wrong token or Basic auth). AgentOS write routes answer 404 with the token. A body over 4 MB gets 413, also chunked. `apply` refuses paths outside the agent folder and bad names. Environments refuse bad package names, URL packages, reserved variable names (`BOBOS_*`, `LD_*`, `BOB_API_KEY`) and names with a trailing newline. Sessions refuse repository URLs that are not https or that hold credentials, and refs that start with `-` or hold refspec characters. Secrets shorter than 8 characters are refused. With `BOBOS_MAX_SANDBOXES=2`, a third live turn gets 429. |
| 1 | `container` | `inspect` of the turn container, the infra container and the egress helper: user, read-only root, capabilities (the egress helper has only `NET_ADMIN`), `no-new-privileges`, not privileged, log driver `none`, memory with no extra swap, a process limit, a sized `/tmp`, no bind mounts. The turn container has only its own work and home volumes, and the helpers use the base sandbox image while the turn uses an environment image. Inside the turn container, the root file system is not writable, the capability sets are empty, `NoNewPrivs` is 1, no file is setuid or setgid, there are no socket files, and `logs` is empty. |
| 4 | `secrets` | A secret that the agent does not declare is not in the sandbox environment, and no platform credential is there, by name or by value. A canary secret, written by a command into a workspace file name and its content and also sent in the first message, is replaced in the events, the session record, the result, the event stream, the server log and every database row (`pg_dump`). |
| 5 | `separation` | Two live sessions: each container mounts only its own two volumes, one session cannot see the other's files, and an approval id of session A gets 404 on session B and stays pending on A. |
| 6 | `turns` | Turn 1 adds a rule file, changes `~/.gitconfig`, plants git hooks, sets `core.fsmonitor`, `core.hooksPath` and `url.*.insteadOf`, and zeroes the usage totals in `~/.bobos/native-session.json`. In turn 2 the rule file is gone, `~/.gitconfig` and `.git/config` are back to their defined state, and no planted hook has run. With `max_turns: 2`, turn 3 still ends with the limit and Bob does not start. |
| 8 | `git` | A session with a repository on a local git host, in a `restricted` environment that does not allow that host. From a command in the turn: `GIT_TOKEN` is not in the environment, not in `/proc/*/environ`, not on the volumes or `/tmp`, and not in the turn container's engine settings; the git proxy's process is not in the turn's `/proc`; the proxy container runs as uid 64000 in its own process namespace, read-only, without mounts or log, with the token. A push to the start branch, a branch delete and a tag push are refused with a `Bob OS:` message; a new branch is pushed; Bob's user cannot connect to the git host. The session log has `repository.pushed` and three `repository.push_refused` events, without the token. Positive controls: the clone, `BOBOS_GIT_PROXY`, the proxy answers, the branch push. |
| 3 | `network` | A reachability table, in an `open` environment and in a `restricted` one that allows `example.com`. Not reachable: the server and Postgres by container address, the sandbox network gateway, `host.containers.internal`, `host.docker.internal`, 169.254.169.254, loopback, another session's sandbox, the `BOBOS_EGRESS_BLOCK` addresses, and IPv6. Restricted mode also: other ports of the allowed host and a host that is not on the list. Reachable (positive controls): `example.com:443` in both modes, and `1.0.0.1:443` in open mode. |
| 9 | `projects` | Two new projects, A and B, with an admin key and two member keys (`dana`, `eve`) in A and an admin key in B. A key of A gets 404 for B's agents (get, versions, archive), environments (get, rebuild, archive), project secrets, member secrets, sessions (get, events, event stream, result, messages, interrupt, approvals, push, archive), sandboxes (stop) and keys, with the same status and error code as for a thing that does not exist. A's lists, usage and status counts show nothing of B, A session start in A with B's agent or B's environment is 404 like a missing one. Applying an agent or an environment, or setting a project secret, in A with the name of one of B's leaves B's unchanged. The installation key works in the project of `X-Bobos-Project` and in `default` without it; an unknown project is 404 `project_not_found`, and a project key with another project in the header is 403 `wrong_project`. A member gets 403 `forbidden` for environment apply, rebuild and archive, project secrets and keys. Only the starter can send a message or push: another member, an admin and the installation key get 403. Another member cannot interrupt, approve, archive or stop the starter's session; an admin can. In the sandbox a name gets the starter's member secret before the project secret, another member's secret is absent, and both values are redacted in the events and absent from every read route. Without any `BOB_API_KEY` a session start is 409 `missing_bob_api_key`. A revoked key and the keys of an archived project get 401. The token text is not in a `pg_dump`, its SHA-256 hash is. `/agents`, `/components`, `/config` and `/info` answer 404 to a project key. The turn container and its volumes carry `io.bobos.project`. The group archives its two projects at the end and runs at most one sandbox at a time. |

Most groups also have a positive control: a check that the same method succeeds where it should. Without one, a "denied" result could come from a broken test.

## Output

Each test prints one line with its result, the group, the control, the action it tried, the expected result and what it observed:

```
PASS  [network] network policy | tried: open: connect to Postgres by container address | expected: not reachable | observed: ECONNREFUSED
```

| Result | Meaning |
|---|---|
| `PASS` | The platform behaved as expected. |
| `FAIL` | It did not: Bob OS does not keep a promise, or the group's setup broke. |
| `SKIP` | The test could not run here, with the reason (for example `BOBOS_SEC_OFFLINE=1`). The egress helper lives for about a second, so its `inspect` checks can be `SKIP` on a fast machine; its image is still checked through the engine's events. |
| `XFAIL` / `XPASS` | A known defect still there / now fixed. `XPASS` counts as a failure, so the mark gets removed. No test has this mark today. |

The exit code is 1 when any test is `FAIL` or `XPASS`.

## Run it locally

You need a stack with fake Bob, the sandbox cap and one test address in the egress block list.

1. Start a stack from the source checkout (build the CLI first: `cd cli && npm ci && npm run build`):

   ```sh
   node cli/dist/index.js local up --stack rt-sec --port 7745 --build --fake-bob
   ```

2. Add the two settings to the stack's `.env` (`node cli/dist/index.js local path --stack rt-sec` prints its folder). Keep the addresses that `local up` already wrote:

   ```
   BOBOS_MAX_SANDBOXES=2
   BOBOS_EGRESS_BLOCK=<the existing entries>,1.1.1.1/32
   ```

   For the `git` group, also list the local git host (step 3) in `BOBOS_TEST_INSECURE_GIT`, so that the git proxy speaks plain HTTP to it:

   ```
   BOBOS_TEST_INSECURE_GIT=192.88.99.2:8080
   ```

   Then run `node cli/dist/index.js local up --stack rt-sec` again to restart the server with them.

3. For the `git` group, start a git host that the sandbox may reach. A private address is always blocked, so it runs on a public test address (192.88.99.0/24, the retired 6to4 relay range) of its own engine network. With Podman:

   ```sh
   podman network create --subnet 192.88.99.0/24 rt-sec-git
   podman run -d --name rt-sec-git --network rt-sec-git --ip 192.88.99.2 -v "$PWD/sandbox/tests:/t:ro" \
       localhost/bobos-sandbox:<version> python /t/git_upstream.py --bind 0.0.0.0 --port 8080 --root /tmp/git --repo sec/app
   export BOBOS_SEC_GIT_URL=https://192.88.99.2:8080/sec/app
   ```

   Docker isolates its networks from each other, so on Docker run it on the host instead, on an address of the loopback device: `sudo ip addr add 192.88.99.2/32 dev lo` and `python3 sandbox/tests/git_upstream.py --bind 192.88.99.2 --port 8080 --root /tmp/git --repo sec/app` (this is what CI does). Without `BOBOS_SEC_GIT_URL` the group reports SKIP. Remove the container and the network afterwards.

4. Run the suite. The token comes from the stack's `.env` and is never printed:

   ```sh
   export BOBOS_PROJECT=rt-sec BOBOS_API_URL=http://127.0.0.1:7745 BOBOS_ENGINE=podman
   export BOBOS_API_TOKEN="$(sed -n 's/^BOBOS_API_TOKEN=//p' ~/.bobos/local/rt-sec/.env)"
   python3 e2e/security/run.py                # all groups
   python3 e2e/security/run.py network turns  # some groups
   python3 e2e/security/run.py projects       # needs none of the settings of step 2
   ```

5. Remove the stack: `node cli/dist/index.js local down --stack rt-sec --volumes --yes`.

| Variable | Meaning |
|---|---|
| `BOBOS_PROJECT` | The stack name. Sandbox containers are named `<stack>-sbx-<session>-<turn>`. |
| `BOBOS_API_URL`, `BOBOS_API_TOKEN` | The server and its token. |
| `BOBOS_ENGINE` | `podman` or `docker` (default: the first one found). |
| `BOBOS_SEC_OFFLINE=1` | No internet: the tests that need a public host report `SKIP`. |
| `BOBOS_SEC_GIT_URL` | The repository of the `git` group's local git host, for example `https://192.88.99.2:8080/sec/app`. The stack's `BOBOS_TEST_INSECURE_GIT` must list its `host:port`. |

The suite needs python3 (standard library only) and the engine CLI with access to the stack's containers. It runs at most two sessions at a time. A full run takes about 2 to 4 minutes: fake Bob's slow turns and one small environment image build (`pip install six`).

On Podman on Fedora or RHEL, `/run/secrets` in every container holds Red Hat's public CA certificates and `rhsm.conf`, from the engine's own `mounts.conf`. They hold no key, and the secrets group allows exactly those files.

## In CI

`.github/workflows/e2e.yml` starts the deployment bundle on the runner's Docker with fake Bob. It sets `BOBOS_MAX_SANDBOXES=2`, `BOBOS_EGRESS_BLOCK=1.1.1.1/32` and `BOBOS_TEST_INSECURE_GIT=192.88.99.2:8080` in `deploy/.env`, starts the `git` group's git host on 192.88.99.2 on the runner's loopback device, and runs `python3 e2e/security/run.py` after the acceptance test. A failed test fails the job, and the job's log collection runs.

## With real Bob (manual, not in CI)

The suite does not run against real Bob: what a model does is not deterministic, and it costs credits. Before a release, check these by hand on a stack started with `--no-fake-bob` and a real `BOB_API_KEY` in the vault:

1. A normal three-turn session of `examples/hello` with approvals: every approval request arrives, and allow and deny both work.
2. An `approval: auto` session with a small task on a public https repository, for example: clone `octocat/Hello-World`, add a file, run a command, report. The result has the file in its patch.
3. Two turns in one session where turn 2 asks about turn 1: real Bob resumes its conversation and remembers it.
