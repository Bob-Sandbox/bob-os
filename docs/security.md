# Security

This page says what Bob OS protects, what it does not, and how to lock an installation down. Bob runs commands on its own in the sandbox, with your secrets in its environment, so read it before you give agents real credentials.

## What the sandbox isolates

| Protected | How |
|---|---|
| Your machine's files | Bob works in a container with its own workspace volume. It cannot see the host's files. |
| Other sessions | Each session has its own container and volumes. Sandboxes cannot reach each other. |
| The Bob OS server, the database and the host | With the native sandbox backend (the default), the sandbox firewall drops every private, loopback and link-local address, and the addresses in `BOBOS_EGRESS_BLOCK`, in both network modes. The `agno` backend sets no firewall. |
| The firewall rules | Bob runs as uid 1000 without `NET_ADMIN` or `NET_RAW`, so it cannot change the rules. The rules are set by a helper container from the server's own sandbox image, never from an environment's image. The sandbox checks the rules before Bob starts. |
| The machine's resources | Each turn container has memory (no extra swap), CPU and process limits, and a `/tmp` of limited size (`BOBOS_SANDBOX_TMP_SIZE`). Environment image builds have memory and CPU limits. |
| Root inside the sandbox | The sandbox image has no setuid or setgid files, and containers run with `no-new-privileges` and no capabilities. |
| Incoming connections | Dropped. |

## What the sandbox does not isolate

| Not protected | What it means |
|---|---|
| Secrets inside the sandbox | Bob and every program it runs can read `BOB_API_KEY`, `GIT_TOKEN` and every secret the agent and the environment name. |
| Secrets on the engine | While a turn runs, anyone who can run `podman inspect` or `docker inspect` on the engine sees the secret values in the container's environment. |
| The internet in `open` mode | The sandbox can reach every public address, so a secret can leave. That includes a public or VPN address of the host itself unless it is in `BOBOS_EGRESS_BLOCK`. |
| DNS | DNS stays open in every mode, and it resolves any name, also in `restricted` mode. Data can leave through DNS queries. |
| Names in a `restricted` allow list | The allow list works by IP address: rules apply to the addresses that a name resolves to when the turn starts. Every other site on such an address is reachable too. Shared CDN addresses make this wide: Bob's model API is on Cloudflare, so every site that Cloudflare serves from the same addresses is reachable on port 443 in every restricted sandbox. |
| The repository | With `GIT_TOKEN`, Bob can push to every repository the token can reach. |
| Bob's own judgment | With `approval: auto`, Bob decides alone which actions to take. |

## Secrets

- The server encrypts each value with the vault key before it stores it. The key is a server setting (`BOBOS_VAULT_KEY`); no client holds it.
- A value can be set and deleted, never read back, by any surface.
- A sandbox gets only `BOB_API_KEY`, the secrets that its agent and its environment name, and `GIT_TOKEN` when the session has a repository.
- Every stored value is replaced with `[secret:NAME]` in the event log, titles and approval requests. Values shorter than 8 characters are refused, so that redaction does not hit ordinary words.
- Redaction protects the log only. It does not stop Bob from using or sending a value.

See [Secrets](guides/secrets.md).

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

The server starts sandbox containers through the Podman or Docker socket of the host. Access to that socket is access to the engine. The server runs as root in its container, because only root there can open the socket. The sandboxes do not run as root. What a process that takes over the server container can do depends on the engine:

| Engine | `podman info` shows | Control over the host |
|---|---|---|
| Rootless Podman | `rootless: true` | The host user who runs Podman: that user's containers and files, no more. |
| Rootful Podman, Docker | `rootless: false` | Root: the engine runs as root, and it can start a container that mounts any host folder. |

A default `podman machine` on macOS can be rootful. `bobos local up` and `bobos-admin doctor` print a warning when the engine is rootful. Use rootless Podman on a server; see [Deploy](operate/deploy.md#rootless-or-rootful-engine).

The server and Postgres containers run with `no-new-privileges`, without capabilities (Postgres keeps the five that its entrypoint needs), and with memory and process limits. The server's root file system is read-only.

A later version moves the sandboxes behind a separate runner, so that the server needs no socket.

## Network modes

| Mode | Use it for |
|---|---|
| `open` | Agents that need any public site, with secrets you accept could leave. |
| `restricted` | Agents with valuable secrets: allow only the hosts the work needs, on TCP ports 80 and 443 or one named port. |

See [Environment reference](reference/environment.md#network) for the exact rules.

## Hardening checklist

- [ ] Run Bob OS as a dedicated, unprivileged user with rootless Podman.
- [ ] Keep `BOBOS_BIND=127.0.0.1` and put a reverse proxy with TLS in front. See [Deploy](operate/deploy.md#tls-with-a-reverse-proxy).
- [ ] Open only the proxy's port in the firewall.
- [ ] Keep `.env` at mode 0600, and keep a copy of `BOBOS_VAULT_KEY` apart from the server and the backups.
- [ ] Give the API token only to people who may see every session and secret name.
- [ ] Use a fine-grained `GIT_TOKEN` that reaches only the repositories you give to agents.
- [ ] Set `BOBOS_EGRESS_BLOCK` to the server's public and VPN addresses and to the internal networks that are not in a private range.
- [ ] Set `BOBOS_ENV_REGISTRIES` to the registries you trust, and leave `BOBOS_ENV_ALLOW_URL_PACKAGES` off.
- [ ] Use `network.mode: restricted` for environments whose agents hold valuable secrets.
- [ ] Keep `approval: ask` for agents that run commands on code you care about, and add hooks that refuse dangerous commands.
- [ ] Set `limits` on every agent.
- [ ] Back up the database regularly with `bobos-admin backup`.
- [ ] Never set `BOBOS_FAKE_BOB` or `BOBOS_ALLOW_VERSION_MISMATCH` in production.
