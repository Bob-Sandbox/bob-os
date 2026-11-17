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
| Secrets inside the sandbox | Bob and every program it runs can read `BOB_API_KEY` and every secret the agent and the environment name. The agent's own shell commands can read the model credential. `GIT_TOKEN` is not in the sandbox (see [The repository](#the-repository)). |
| Secrets on the engine | While a turn runs, anyone who can run `podman inspect` or `docker inspect` on the engine sees the secret values in the container's environment. |
| Approval against a hostile command | Approval `ask` controls what Bob does. It is enforced inside the sandbox, by the Bob OS runner and Bob. A command that you approved, or that `approval: auto` let run, runs with Bob's rights. The sandbox boundary, not approval, contains such a command. See [Approval](#approval). |
| The internet in `open` mode | The sandbox can reach every public address, so a secret can leave. That includes a public or VPN address of the host itself unless it is in `BOBOS_EGRESS_BLOCK`. |
| DNS | DNS stays open in every mode, and it resolves any name, also in `restricted` mode. Data can leave through DNS queries. |
| Names in a `restricted` allow list | The allow list works by IP address: rules apply to the addresses that a name resolves to when the turn starts. Every other site on such an address is reachable too. Shared CDN addresses make this wide: Bob's model API is on Cloudflare, so every site that Cloudflare serves from the same addresses is reachable on port 443 in every restricted sandbox. |
| The repository | Bob can push to the session's repository what its push rule allows (`branches` by default), and open pull requests from those branches. The git proxy uses the whole token: with push rule `all`, Bob can do whatever the token permits in that repository. |
| Bob's own judgment | With `approval: auto`, Bob decides alone which actions to take. |

## The repository

The git token never enters the sandbox. Each turn of a session with a repository has a git proxy: a small helper container, started from the server's own sandbox image, that shares the turn's network namespace but not its process namespace. It runs as its own user (uid 64000), with no capabilities, no volumes, a read-only root and no engine log. Only it gets `GIT_TOKEN` (and `GIT_USERNAME`, default `x-access-token`), in its env file. It listens on `127.0.0.1:7801` in the turn's namespace, and Bob's `~/.gitconfig` sends the repository's URL there, so a plain `git push` works.

| Protected | How |
|---|---|
| The token | Not in the sandbox's environment, in `/proc`, on the volumes or in the turn container's engine settings. The turn cannot see, trace or signal the proxy's process. The proxy never puts the token in a response, an event or a log. |
| Where the token goes | Only to the session repository's host (and `api.github.com` for github.com), over HTTPS with certificate checks, to the addresses the firewall allowed when the turn started. The proxy follows no redirect. |
| What the proxy serves | Only git smart HTTP of the session repository (`info/refs`, `git-upload-pack`, `git-receive-pack`) and, for GitHub and GitHub Enterprise, creating, listing and reading its pull requests. Everything else gets 403. |
| What Bob can push | The session's push rule: `branches` (the default: branches only, no tags, no deletes, never the branch the session started from), `session` (only `bobos/<id>`, no delete), `all` (whatever the token permits) or `off` (nothing, and no pull requests). The proxy reads the ref updates before it forwards a push. A pull request needs a head branch that the rule allows. |
| Who reaches the git host | The firewall lets only the proxy's user reach the git host's addresses, in every network mode, and nothing else. In `restricted` mode Bob's own commands cannot reach the git host unless the environment's `allow` names it. |

Each push, refused push and new pull request is a session event (`repository.pushed`, `repository.push_refused`, `repository.pull_request`). The vault is read at each turn start, so a new `GIT_TOKEN` applies at the next turn. Without a firewall (the `agno` backend) there is no proxy, and the sandbox's git has no credentials.

## Secrets

- The server encrypts each value with the vault key before it stores it. The key is a server setting (`BOBOS_VAULT_KEY`); no client holds it.
- A value can be set and deleted, never read back, by any surface.
- A sandbox gets only `BOB_API_KEY` and the secrets that its agent and its environment name. `GIT_TOKEN` and `GIT_USERNAME` go to the turn's git proxy only (see [The repository](#the-repository)).
- For each name, a session uses the member secret of the member who started it, else the project secret. It never gets the member secrets of another member, or a secret of another project.
- Every stored value is replaced with `[secret:NAME]` in the event log, titles and approval requests. Values shorter than 8 characters are refused, so that redaction does not hit ordinary words.
- Redaction matches the exact value only. A changed form of the value, for example in base64, reversed or split by other text, is not replaced.
- Redaction protects the log only. It does not stop Bob from using or sending a value.
- A fork copies the workspace and Bob's conversation, but no vault value, and none of the rest of Bob's home folder (Bob's own secret store, its logs, files that commands wrote there). Its redaction also covers the member secrets of everyone who started a session along the chain of forks. Bob in a fork can still read a secret value that a command wrote into a copied file or into the copied conversation; redaction only keeps it out of the events and the patch.

See [Secrets](guides/secrets.md).

## Approval

With `approval: ask`, Bob asks before it runs a tool, and the request waits for a person. The runner in the sandbox delivers the person's decision to Bob.

The runner, Bob and the commands Bob runs have the same user (uid 1000) in the sandbox. Bob OS protects the runner and Bob from those commands:

- The runner and Bob are not dumpable. Another process of the same user cannot trace them or open their `/proc` entries, such as the runner's input, where the server delivers decisions, or Bob's environment.
- The hook bridge of bob-agent-sdk does not take decisions. A command that calls it can run the agent's own hooks, but it cannot answer a permission request or change the tool name that a request shows.
- A command that calls the hook bridge while a subagent runs can add a tool call or a result to the log that looks like the subagent's. The log of a subagent's work is a record of what the session reported, not proof of what Bob did.

These protections stop a command from approving later requests or changing Bob. They do not make an approved command safe. That command runs as Bob, with Bob's secrets and network. Only the sandbox and its network rules contain it.

## What carries over between turns

A session keeps its workspace volume and its home volume. Bob can change both. At the start of each turn, Bob OS resets what could change the next turn:

| Item | At turn start |
|---|---|
| `~/.bob` | Cleared, except Bob's conversation store, so that Bob resumes the session's conversation. Rules, skills, modes, settings and MCP files are then only the agent's. |
| `~/.gitconfig` | Written again. |
| `.git/config` of the workspace | Rewritten with only plain keys, also at turn end. Bob OS's own git commands run no hooks, pagers, editors or filters, and read no global config. No git configuration holds a credential. |
| Session limits | Counted by the server, from the usage of each turn. Nothing in the sandbox changes them. |

The repository files and the rest of the home folder carry over: they are the session's work.

## The installation key, admin keys and project keys

Every API call except `GET /v1/health` and the console's static files needs a token. There are three kinds:

| Token | What it can do |
|---|---|
| The installation key (`BOBOS_API_TOKEN`) | Everything an admin key can do. The operator uses it to start, for example to create the first admin. |
| An admin key | Create and archive projects, create and revoke keys, and act as an admin in every project. Read the AgentOS routes (`/agents`, `/components`, `/config`, `/info`), which show the data of every project. |
| A project key | Act in its own project only, as a `member`. See [Projects and members](guides/projects-and-members.md#who-can-do-what). |

- The server compares the installation key in constant time. It stores an admin key and a project key only as a SHA-256 hash. The token is shown once, when the key is made.
- A revoked key, and every project key of an archived project, gets `401` at once.
- The CLI stores the token in `~/.bobos/config.json` with mode 0600. It never takes it as an argument and never prints it, except the new token of `bobos keys create` and `bobos admins create`.
- `bobos login` refuses plain `http` to another host unless you add `--insecure`.
- Rotate the installation key with `bobos-admin token create`; see [bobos-admin](operate/admin.md#rotate-the-installation-key).

## What a project separates

A key of one project cannot read, list, change or start anything of another project: agents, environments, secrets, sessions, events, sandboxes, usage and keys. A thing of another project answers `404`, as if it did not exist.

A project does not separate these:

| Not separated | What it means |
|---|---|
| Members of one project | Members trust each other. Every member sees every session of the project, with its events and result. A member cannot set project secrets, but can use and read every one: an agent that names a project secret gets its value in the sandbox, and every member can apply agents. |
| The host | All projects run their sandboxes on one host and one container engine. Anyone who can run `podman inspect` there sees the secret values of every running turn, of every project. |
| The sandbox limit | `BOBOS_MAX_SANDBOXES` is one limit for the whole installation. One project can use all of it. |
| The operator and the admins | The installation key, every admin key and the vault key open every project. |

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
- [ ] Give the installation key only to the operators. Give each admin their own admin key, and each other person their own key of their team's project. Revoke a key when its person leaves.
- [ ] Put teams that must not see each other's sessions and secrets in separate projects. Give a person the `admin` role only if they may change the project's environments, secrets and keys.
- [ ] Use a fine-grained `GIT_TOKEN` that reaches only the repositories you give to agents, and keep the default push rule `branches` (or `--read-only`) unless a session must push more.
- [ ] Set `BOBOS_EGRESS_BLOCK` to the server's public and VPN addresses and to the internal networks that are not in a private range.
- [ ] Set `BOBOS_ENV_REGISTRIES` to the registries you trust, and leave `BOBOS_ENV_ALLOW_URL_PACKAGES` off.
- [ ] Use `network.mode: restricted` for environments whose agents hold valuable secrets.
- [ ] Keep `approval: ask` for agents that run commands on code you care about, and add hooks that refuse dangerous commands.
- [ ] Set `limits` on every agent.
- [ ] Set `BOBOS_MAX_SANDBOXES` to the number of sandboxes your host can run at once (default 8).
- [ ] Back up the database regularly with `bobos-admin backup`.
- [ ] Never set `BOBOS_FAKE_BOB` or `BOBOS_ALLOW_VERSION_MISMATCH` in production.
