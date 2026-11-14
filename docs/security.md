# Security

This page says what Bob OS protects, what it does not, and how to lock an installation down. Bob runs commands on its own in the sandbox, with your secrets in its environment, so read it before you give agents real credentials.

## What the sandbox isolates

| Protected | How |
|---|---|
| Your machine's files | Bob works in a container with its own workspace volume. It cannot see the host's files. |
| Other sessions | Each session has its own container and volumes. Sandboxes cannot reach each other. |
| The Bob OS server, the database and the host | The sandbox firewall drops every private, loopback and link-local address, in every network mode. |
| The firewall rules | Bob runs as uid 1000 without `NET_ADMIN` or `NET_RAW`, so it cannot change the rules. The sandbox checks the rules before Bob starts. |
| Incoming connections | Dropped. |

## What the sandbox does not isolate

| Not protected | What it means |
|---|---|
| Secrets inside the sandbox | Bob and every program it runs can read `BOB_API_KEY`, `GIT_TOKEN` and every secret the agent and the environment name. The agent's own shell commands can read the model credential. |
| Approval against a hostile command | Approval `ask` controls what Bob does. It is enforced inside the sandbox, by the Bob OS runner and Bob. A command that you approved, or that `approval: auto` let run, runs with Bob's rights. The sandbox boundary, not approval, contains such a command. See [Approval](#approval). |
| The internet in `open` mode | The sandbox can reach every public address, so a secret can leave. |
| DNS | DNS stays open in every mode. Data can leave through DNS queries. |
| Names in a `restricted` allow list | Rules apply to addresses resolved when the turn starts. Another site on an allowed address is reachable. |
| The repository | With `GIT_TOKEN`, Bob can push to every repository the token can reach. |
| Bob's own judgment | With `approval: auto`, Bob decides alone which actions to take. |

## Secrets

- The server encrypts each value with the vault key before it stores it. The key is a server setting (`BOBOS_VAULT_KEY`); no client holds it.
- A value can be set and deleted, never read back, by any surface.
- A sandbox gets only `BOB_API_KEY`, the secrets that its agent and its environment name, and `GIT_TOKEN` when the session has a repository.
- Every stored value is replaced with `[secret:NAME]` in the event log, titles and approval requests. Values shorter than 8 characters are refused, so that redaction does not hit ordinary words.
- Redaction matches the exact value only. A changed form of the value, for example in base64, reversed or split by other text, is not replaced.
- Redaction protects the log only. It does not stop Bob from using or sending a value.

See [Secrets](guides/secrets.md).

## Approval

With `approval: ask`, Bob asks before it runs a tool, and the request waits for a person. The runner in the sandbox delivers the person's decision to Bob.

The runner, Bob and the commands Bob runs have the same user (uid 1000) in the sandbox. Bob OS protects the runner and Bob from those commands:

- The runner and Bob are not dumpable. Another process of the same user cannot trace them or open their `/proc` entries, such as the runner's input, where the server delivers decisions, or Bob's environment.
- The hook bridge of bob-agent-sdk does not take decisions. A command that calls it can run the agent's own hooks, but it cannot answer a permission request or change the tool name that a request shows.

These protections stop a command from approving later requests or changing Bob. They do not make an approved command safe. That command runs as Bob, with Bob's secrets and network. Only the sandbox and its network rules contain it.

## What carries over between turns

A session keeps its workspace volume and its home volume. Bob can change both. At the start of each turn, Bob OS resets what could change the next turn:

| Item | At turn start |
|---|---|
| `~/.bob` | Cleared, except Bob's conversation store, so that Bob resumes the session's conversation. Rules, skills, modes, settings and MCP files are then only the agent's. |
| `~/.gitconfig` | Written again. |
| `.git/config` of the workspace | Rewritten with only plain keys, also at turn end. Bob OS's own git commands run no hooks, pagers, editors or filters, read no global config, and send `GIT_TOKEN` only to the session repository's host. |
| Session limits | Counted by the server, from the usage of each turn. Nothing in the sandbox changes them. |

The repository files and the rest of the home folder carry over: they are the session's work.

## The API token

- One token per installation. Every API call except `GET /v1/health` and the console's static files needs it.
- Everyone with the token can do everything: see every session, start sessions, set and delete secrets.
- The CLI stores it in `~/.bobos/config.json` with mode 0600. It never takes it as an argument and never prints it.
- `bobos login` refuses plain `http` to another host unless you add `--insecure`.
- Rotate it with `bobos-admin token create`; see [bobos-admin](operate/admin.md#rotate-the-api-token).

## The console

- The token travels in the URL fragment, which the browser never sends to a server.
- The console keeps the token in the browser tab only, and removes it from the address bar.
- The server allows no other web origin to call the API.
- The console calls only the Bob OS API, with the same token and the same redaction as the CLI.

## The server's access to the container engine

The server starts sandbox containers through the Podman or Docker socket of the host. Access to that socket is access to the host user's containers. On rootless Podman, only root inside the server container can open the user's socket, so the server runs as root in its container. That root has no more rights than the host user who runs Podman. The sandboxes do not run as root.

A later version moves the sandboxes behind a separate runner, so that the server needs no socket.

## Network modes

| Mode | Use it for |
|---|---|
| `open` | Agents that need any public site, with secrets you accept could leave. |
| `restricted` | Agents with valuable secrets: allow only the hosts the work needs. |

See [Environment reference](reference/environment.md#network) for the exact rules.

## Hardening checklist

- [ ] Run Bob OS as a dedicated, unprivileged user with rootless Podman.
- [ ] Keep `BOBOS_BIND=127.0.0.1` and put a reverse proxy with TLS in front. See [Deploy](operate/deploy.md#tls-with-a-reverse-proxy).
- [ ] Open only the proxy's port in the firewall.
- [ ] Keep `.env` at mode 0600, and keep a copy of `BOBOS_VAULT_KEY` apart from the server and the backups.
- [ ] Give the API token only to people who may see every session and secret name.
- [ ] Use a fine-grained `GIT_TOKEN` that reaches only the repositories you give to agents.
- [ ] Use `network.mode: restricted` for environments whose agents hold valuable secrets.
- [ ] Keep `approval: ask` for agents that run commands on code you care about, and add hooks that refuse dangerous commands.
- [ ] Set `limits` on every agent.
- [ ] Set `BOBOS_MAX_SANDBOXES` to the number of sandboxes your host can run at once (default 8).
- [ ] Back up the database regularly with `bobos-admin backup`.
- [ ] Never set `BOBOS_FAKE_BOB` or `BOBOS_ALLOW_VERSION_MISMATCH` in production.
