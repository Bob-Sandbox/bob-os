# bobos

`bobos` is the command line interface of Bob OS. It is a client of a Bob OS server: it holds the server's address and an API token. It creates agents from files, and runs and follows sessions. `bobos local` also runs a Bob OS server on your own machine.

## Install

You need Node 22 or later. For `bobos local` you also need Podman or Docker, with compose (`podman compose` or `docker compose`).

```bash
cd cli
npm install
npm run build   # needs the repository's VERSION file and deploy/ bundle
npm link        # puts `bobos` on your PATH
```

## Quickstart on your machine

```bash
bobos local up                               # pull the images, start Postgres and the server
bobos secrets set BOB_API_KEY                # type your Bob API key (the input is hidden)
bobos apply examples/pr-reviewer             # shows the plan, asks, then creates the agent
bobos sessions start pr-reviewer \
    --repo https://github.com/octocat/Hello-World \
    --message "Review the most recent commit"
bobos sessions connect <session-id>          # follow it; Ctrl-C detaches, the session continues
bobos sessions result <session-id> --patch   # the answer, the usage, and the changes
bobos local down                             # stop Bob OS; the data is kept
```

`bobos local up` runs the deployment bundle (`deploy/compose.yaml`) that the CLI carries for its own version. It pulls the images of that version, starts the stack, waits until the server is healthy, and adds the stack as the server `local`. If no server is current, `local` becomes the current one.

## Connect to a remote server

An operator deploys Bob OS on a server and gives you its URL and an API token.

```bash
bobos login https://bobos.example.com --name prod     # asks for the token (hidden)
printf %s "$TOKEN" | bobos login https://bobos.example.com --name prod --token-stdin
bobos servers list                                    # * marks the current server
bobos servers use local                               # switch
bobos --server prod agents list                       # one command on another server
```

`login` checks the URL and the token before it saves anything. The token is never an argument and is never printed. `login` refuses plain `http` to a host that is not this machine, because the token would cross the network unencrypted. `--insecure` allows it.

## Commands

| Group | Commands |
|---|---|
| Connection | `login <url> [--name] [--token-stdin] [--insecure]`, `logout [name]`, `servers list`, `servers use <name>`, `servers remove <name>` |
| Platform | `status`, `usage [--days <n>] [--agent <a>]`, `sandboxes list`, `sandboxes stop <session-id>`, `environments rebuild <name>`, `console` |
| Local stack | `local up`, `local down [--volumes]`, `local status`, `local logs [-f] [service]`, `local upgrade [--version <v>]`, `local path` |
| Definitions | `apply <path>` with `--dry-run`, `--yes` and `--wait` |
| Agents | `agents list`, `get <id>`, `versions <id>`, `archive <id>` |
| Environments | `environments list`, `get <name>`, `rebuild <name>`, `archive <name>` (alias `envs`) |
| Secrets | `secrets set <NAME>`, `list`, `delete <NAME>` |
| Sessions | `sessions start`, `list`, `get`, `connect`, `send`, `interrupt`, `events`, `result`, `push`, `archive`, `approve`, `deny` |

`bobos up` and `bobos down` are aliases of `bobos local up` and `bobos local down`. Run `bobos <command> --help` for the options.

### Which server a command uses

1. `BOBOS_API_URL` and `BOBOS_API_TOKEN`, if set. They override everything.
2. `--server <name>`, or `BOBOS_SERVER`.
3. `--stack <name>`: the server of that local stack (`local-<name>`).
4. The current server (`bobos servers use`).

### `status` and `usage`

`status` shows the version, the sandbox image and backend, the engine and database checks, and the number of sessions and sandboxes. It exits with code 1 when a check fails. A server older than 0.2 has no `/v1/status`; `status` then shows its `/v1/health`. `usage` shows the sessions, turns and cost, in total, per agent and per day.

### `console`

`bobos console` opens the web console in your browser, signed in with the API token of the current server. The token is in the URL fragment (`#token=...`), which the browser does not send to the server. `--print` prints the URL instead. The URL contains the token: do not share it.

### `apply`

`apply` takes one of these:

- an agent folder, which has an `agent.md`;
- an `agent.md` file (or another manifest file);
- an environment file (`.yaml`);
- a project folder. `apply` takes `environments/*.yaml`, `agents/<name>/agent.md`, and every child folder `<name>/agent.md` (so `bobos apply examples` applies all the examples).

It reads the manifest, resolves the paths in `skills`, `subagents`, `modes` and hook commands relative to the agent folder, and collects those files and `rules/*.md`. Every file must be text and inside the agent folder. The whole agent must be under 700 KB. Then it shows a plan (`+` create, `~` update with the changed parts, `=` unchanged) and asks before it changes anything.

A symbolic link in the agent folder is followed only when its real target is inside the folder too. `apply` refuses a link that points outside, so that an agent folder from someone else cannot copy files such as `~/.bobos/config.json` or SSH keys from your machine into the agent.

An environment with `packages` needs an image. The server builds it after `apply`, and a session can use the environment only when its status is `ready`. `--wait` waits for that, shows the progress on stderr, and fails with the end of the build log when the build fails. Without `--wait`, check the status with `bobos environments get <name>`.

### `secrets set`

The value comes from a hidden prompt, from stdin when it is piped, or from an environment variable with `--from-env <VAR>`. It is never an argument and is never printed:

```bash
bobos secrets set BOB_API_KEY --from-env BOB_API_KEY
printf %s "$TOKEN" | bobos secrets set GIT_TOKEN
```

### `sessions push`

`bobos sessions push <id>` commits the session's pending changes and pushes its branch (`bobos/<session-id-prefix>`) to the session's repository. It needs a git credential in the vault:

```bash
bobos secrets set GIT_TOKEN
```

The vault secret `GIT_TOKEN` is passed to every session that has a repository, not only to `push`: the sandbox uses it to clone and to push. Bob can therefore use it during the session. Store a token with only the access that these sessions need, for example a fine-grained token for the repositories you give to agents.

### `sessions connect`

`connect` replays the event log, then follows the live stream. You see Bob's text as it arrives, tool calls and results on one line each, the plan, state changes and usage.

- When the session is idle, type a message at the `you>` prompt.
- When Bob asks for approval, answer `y` or `n`.
- `/interrupt` stops the turn. `/result` shows the result. `/detach` or Ctrl-C leaves. The session continues on the server.
- If the stream drops, `connect` connects again from the last event that it saw.

Without a terminal, `connect` prints plain lines. It sends each line of stdin as a message when the session is idle, and it returns when the session is idle and stdin has ended.

### `local`

| Command | Does |
|---|---|
| `local up` | Writes the stack folder, pulls the images, runs `compose up -d`, waits for health, and adds the server. The `migrate` service of the bundle prepares the database before the server starts. |
| `local down` | Stops the stack, its sandbox containers and its networks. It keeps the data: the database, the checkpoints, the session volumes (`<stack>-sbx-*`) and the environment images (`<stack>-env-*`). |
| `local down --volumes` | Also deletes that data. It asks first; `--yes` skips the question. |
| `local status` | Shows the services of the stack and the server's health. |
| `local logs [-f] [service]` | Shows the logs of the stack or of one service (`postgres`, `migrate`, `server`). |
| `local upgrade [--version <v>]` | Pulls the new version (default: the CLI's version), runs the migration and restarts the server. The data is kept. |
| `local path` | Prints the stack folder. |

Options of `local up`:

| Option | Effect |
|---|---|
| `--stack <name>` | A second local stack beside the default one (also `BOBOS_STACK`). Its server is `local-<name>`. `--project` is the old name and still works. |
| `--port <port>` | The port on 127.0.0.1 (default: the stack's port, else 7700). |
| `--version <v>` | The image version (default: the stack's version, else the CLI's version). |
| `--dry-run` | Prints the plan, the files it would write and the commands it would run, and changes nothing. Secret values show as `<generated>` or `<kept>`. |
| `--build` | Developer flag: builds the images from a source checkout (`BOBOS_SOURCE`, default the repository of this CLI) with `images/sandbox/build.sh` and `images/server/build.sh`, and tags them locally. Nothing is pulled. |
| `--fake-bob` | Developer flag: sessions run the runtime's fake Bob, which costs no credits. |
| `--backend native\|agno` | Developer flag: the sandbox backend (default `native`). `agno` needs `--build`, because only the native sandbox image is published. |

| `--pull` | Pulls all images again, also those on this machine. A stack built from source goes back to the published images. |

The `.env` names both images: `BOBOS_SERVER_IMAGE` and `BOBOS_SANDBOX_IMAGE`. By default they are the published images of `BOBOS_VERSION`. A mirror that you put there stays. A stack keeps the images it has: after `--build`, later `local up` calls use the local images. Only `local upgrade`, `--pull` or an explicit `--version` change them back to the published images.

`local up` pulls only an image that is not on this machine. `local upgrade` and `--pull` pull every image. The published images are private for now: if the registry refuses them, log in with `podman login ghcr.io` (or `docker login ghcr.io`) and a token that has `read:packages`, or build from source with `--build`.

If `local up` fails, the stack's `.env` stays as it was before the attempt.

`BOBOS_ENGINE=podman|docker` picks the engine. By default `podman compose` is used if it works, else `docker compose`.

### A stack from before 0.2

The old `bobos up` ran plain containers (`<stack>-server`, `<stack>-postgres`) on the volumes `<stack>-pgdata` and `<stack>-checkpoints`. The next `bobos local up` takes such a stack over. The bundle uses the same container, network and volume names. So `local up` removes the two old containers and the old network, and starts the compose stack on the same volumes, with the same token, vault key and database password. The agents, sessions and secrets stay.

## Output and errors

- Lists print as tables without borders: bold headers, one rule, then the rows. Tables fit the width of the terminal (or `COLUMNS`). Long text such as a description wraps onto more lines; ids and names are never cut. A column that does not fit is hidden, and a dim line on stderr names it. `-o wide` shows every column in full.
- States have colors: a session is cyan when running, green when idle, yellow when it waits for an approval, red after an error, and dim when ended. An environment is green when ready, yellow while building, and red when its build failed.
- Under a list, a dim line on stderr names the server: `<server name> · <url>`. It shows only in a terminal.
- `-o table` prints tables and `Label: value` details. `-o json` prints JSON. Without `-o`, the output is a table in a terminal and JSON when it is piped.
- `--json` prints the raw API result, the same as `-o json`. It wins over `-o`.
- `--json <fields>` prints only those fields, as a comma list. For a list it prints a flat array of the rows, for example `bobos sessions list --json id,state`. For a command that changes something it prints the chosen fields of the result. A field that no row has gives a warning on stderr.
- Put `--json` after the command (`bobos agents list --json`). Before the command, `--json` takes the command's name as its field list.
- A command that changes something (`apply`, `archive`, `secrets set`, `sessions start`, `send`, `push`, ...) prints its result object on stdout with JSON output, and a `Success:` line on stderr in a terminal.
- `--no-color` turns colors off. `NO_COLOR=1` does the same. Piped output has no colors.
- Progress messages (for example of `local up` and `local down`) always go to stderr, so stdout holds only the result. `sessions connect` and `sessions events --follow` stream as before: `events --follow` prints one JSON event per line when piped.
- Errors go to stderr. The exit code is 1 for a user or API error, and 2 when Bob OS cannot be reached or has an internal fault.
- The CLI uses only the `/v1` API.

## Configuration

| Item | Where |
|---|---|
| Servers | `~/.bobos/config.json` (mode 0600): `{"servers": [{"name", "url", "token"}], "current"}`. It holds no vault key. |
| Local stacks | `~/.bobos/local/<stack>/`: the compose files of the bundle, and `.env` (mode 0600) with the stack's token, vault key and database password |
| `BOBOS_HOME` | Another folder for all of these files |
| `BOBOS_API_URL`, `BOBOS_API_TOKEN` | Talk to a server that the config does not describe |
| `BOBOS_SERVER`, `BOBOS_STACK` | The same as `--server` and `--stack` |
| `BOBOS_ENGINE` | `podman` or `docker`, for `bobos local` |
| `BOBOS_SOURCE` | The repository to build the images from, for `local up --build` |

The vault key of a local stack is in its `.env` only. Do not delete the `.env` of a stack that has data: the vault key decrypts its secrets, and the database password opens its database.

The first command of this CLI moves a config from before 0.2 into the new form. `config.json` becomes the server `local` and `config.<project>.json` becomes `local-<project>`. Their token, vault key and database password go into the stack's `.env`. Each old file is kept as `<file>.bak`.

## Version

The CLI, the images and the bundle have one version, from the `VERSION` file at the repository root. `npm run build` reads it, and copies `deploy/` into `dist/deploy/`. The build fails if either is missing.

## Develop

```bash
npm run dev -- <command>     # run from source
npm run lint                 # type check
npm test                     # unit tests and CLI tests against a mock API server
```
