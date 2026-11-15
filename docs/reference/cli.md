# CLI reference

Every command and option of `bobos` 0.2.0. `bobos <command> --help` prints the same options. To install the CLI, see the [Quickstart](../quickstart.md#install-the-cli).

## Global options

Global options go before or after the command, except `--json` (see [Output](#output)).

| Option | Meaning |
|---|---|
| `-V, --cli-version` | Print the CLI version. |
| `--server <name>` | The server for this command. Default: the current server, or `BOBOS_SERVER`. |
| `--stack <name>` | For `local` commands, the local stack (default `bobos`, or `BOBOS_STACK`). For other commands, the server of that stack (`local-<name>`). |
| `--no-color` | No colors. |
| `--json [fields]` | Print the raw API result as JSON. With a comma list, only those fields. |
| `-o, --output <format>` | `table`, `wide` (every column in full) or `json`. Default: `table` in a terminal, `json` when piped. |
| `-h, --help` | Help for the command. |

## Connection

| Command | Options | Does |
|---|---|---|
| `login <url>` | `--name <name>` (default: from the host name), `--token-stdin`, `--insecure` | Checks the URL and the token, saves the server, and makes it current. The token comes from a hidden prompt or from stdin. Plain `http` is refused for a host that is not this machine, unless `--insecure`. |
| `logout [name]` | | Removes the token of a server (default: the current one). The server entry stays. |
| `servers list` | | Lists the servers. `*` marks the current one. Shows whether each is logged in, never the token. |
| `servers use <name>` | | Makes a server the current one. |
| `servers remove <name>` | | Forgets a server. A local stack keeps running; `bobos local up` adds it again. |

## Platform

| Command | Options | Does |
|---|---|---|
| `status` | | Version, sandbox image and backend, stack, engine and database checks, session and sandbox counts. Exit code 1 when a check fails. |
| `usage` | `--days <n>` (1 to 366, default 30), `--agent <agent>` | Sessions, turns and cost: in total, per agent and per day. |
| `sandboxes list` | | The sandboxes of running sessions and the containers left over. |
| `sandboxes stop <session-id>` | | Stops the sandbox of a session. The session becomes idle with the reason `interrupted`. |
| `console` | `--print` | Opens the web console, signed in with the current server's token. `--print` prints the URL; it contains the token. |

## Definitions

| Command | Options | Does |
|---|---|---|
| `apply <path>` | `--dry-run`, `-y, --yes`, `--wait` | Creates or updates agents and environments. `<path>` is an agent folder, an `agent.md`, an environment `.yaml`, or a project folder (`environments/*.yaml`, `agents/<name>/agent.md`, `<name>/agent.md`). Shows the plan (`+` create, `~` update with the changed parts, `=` unchanged) and asks first. Without a terminal it needs `--yes` or `--dry-run`. `--wait` waits until every environment image is built, with progress on stderr. |

## Agents

| Command | Options | Does |
|---|---|---|
| `agents list` | `--all` (include archived agents) | Lists agents with their newest version. |
| `agents get <id>` | `--version <n>` | Shows an agent and its compiled definition. |
| `agents versions <id>` | | Lists the versions. |
| `agents archive <id>` | | Archives an agent. Its sessions stay readable. `apply` brings it back. |

## Environments

`envs` is an alias of `environments`.

| Command | Does |
|---|---|
| `environments list` | Lists environments with status and image. |
| `environments get <name>` | Shows an environment, with the build log after a failed build. |
| `environments rebuild <name>` | Builds the image again without the build cache. |
| `environments archive <name>` | Archives an environment. `default` cannot be archived. |

## Secrets

| Command | Options | Does |
|---|---|---|
| `secrets set <NAME>` | `--from-env <var>` | Stores a secret. The value comes from a hidden prompt, from stdin, or from the environment variable. |
| `secrets list` | | Lists the names and when each was set. |
| `secrets delete <NAME>` | | Deletes a secret. |

## Sessions

| Command | Options | Does |
|---|---|---|
| `sessions start <agent>` | `-m, --message <text>`, `--repo <url>`, `--ref <ref>`, `--push <branches\|session\|all\|off>`, `--read-only`, `--env <environment>`, `--title <title>`, `--agent-version <n>`, `--connect` | Starts a session. See [Run sessions](../guides/run-sessions.md#start-a-session). |
| `sessions list` | `--agent <agent>`, `--state <running\|idle\|ended>`, `--limit <n>` | Lists sessions, newest first. |
| `sessions get <id>` | | Shows a session and its pending approvals. |
| `sessions connect <id>` | | Attaches the terminal: follow, talk, approve. |
| `sessions send <id> <text>` | | Sends a message to an idle session. |
| `sessions interrupt <id>` | | Stops the current turn. |
| `sessions approve <id> <approval-id>` | | Allows an action that waits for approval. |
| `sessions deny <id> <approval-id>` | | Refuses it. |
| `sessions events <id>` | `--after <seq>` (default 0), `-f, --follow` | Prints the event log. With `--follow` and piped output, one JSON event per line. |
| `sessions result <id>` | `--patch` | Shows the answer, the usage, the branch and the changed files; `--patch` adds the diff. |
| `sessions push <id>` | | Commits pending changes and pushes the session branch through the git proxy. Needs `GIT_TOKEN` in the vault; refused for a read-only session. |
| `sessions archive <id>` | | Ends a session for good and deletes its volumes. Its events stay readable. |

## Local stack

`up` and `down` are aliases of `local up` and `local down`. Use `--stack <name>` for a stack other than `bobos`.

| Command | Options | Does |
|---|---|---|
| `local up` | see below | Writes the stack folder, gets the images, starts the stack, waits for health, and adds the server `local` (or `local-<stack>`). It becomes the current server when no server is current. |
| `local down` | `--volumes`, `-y, --yes` | Stops the stack, its sandboxes and networks. Keeps the data. `--volumes` also deletes the database, the checkpoints, the session volumes and the environment images; it asks first, and needs `--yes` without a terminal. |
| `local status` | | The stack's containers and the server's health. Exit code 1 when the server is not healthy. |
| `local logs [service]` | `-f, --follow`, `--tail <lines>` | Logs of the stack or of one service: `postgres`, `migrate`, `server`. |
| `local upgrade` | `--version <v>` (default: the CLI's version), `--timeout <seconds>`, `--dry-run` | Pulls the images of that version, runs the database migration, and restarts the server. Data is kept. |
| `local path` | | Prints the stack folder. |

Options of `local up`:

| Option | Effect |
|---|---|
| `--port <port>` | The port on `127.0.0.1`. Default: the stack's port, else 7700. |
| `--version <version>` | The image version. Default: the stack's version, else the CLI's version. |
| `--build` | Builds the images from a source checkout (`BOBOS_SOURCE`, default the repository of this CLI) instead of pulling them. |
| `--pull` | Pulls the images again, also those on this machine. A stack built from source goes back to the published images. |
| `--fake-bob` | Sessions run a scripted stand-in for Bob, which costs nothing. For tests. |
| `--no-fake-bob` | Switches fake Bob off again: sessions run the real Bob. |
| `--backend <native\|agno>` | The sandbox backend. Default: the stack's backend, else `native`. `agno` needs `--build`. |
| `--timeout <seconds>` | How long to wait for the server. Default 180. |
| `--dry-run` | Prints the plan: the files, the `.env` with secret values hidden, and the commands. Changes nothing. |

Settings that you give to `local up` are kept in the stack's `.env`. A later `local up` or `local upgrade` without a flag keeps the stack's setting: the port, the backend and fake Bob stay as they are. Use `--no-fake-bob` to switch fake Bob off.

Images: `local up` pulls only an image that is not on this machine. After `--build`, later `local up` calls keep the local images. `local upgrade`, `--pull` and an explicit `--version` go back to the published images.

## Output

| Option | Output |
|---|---|
| none | A table in a terminal, JSON when piped. |
| `-o table` | Tables and `Label: value` details. |
| `-o wide` | Tables with every column in full. |
| `-o json` or `--json` | The raw API result. `--json` wins over `-o`. |
| `--json id,state` | Only those fields. For a list, a flat array of rows. |

Put `--json` after the command: `bobos agents list --json`. Before the command, `--json` takes the command's name as its field list.

Lists fit the terminal width (or `COLUMNS`). A column that does not fit is hidden, and a line on stderr names it. Under a list, a dim line on stderr names the server. Progress messages and `Success:` lines go to stderr, so stdout holds only the result.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success. |
| 1 | A user error or an API error, for example a validation error or `session_busy`. Also `status` or `local status` with a failed check. |
| 2 | Bob OS cannot be reached (`Cannot reach Bob OS at <url> ...`), or the server answered with an internal error (HTTP 5xx). |
| 130 | Cancelled with Ctrl-C. |

## Environment variables

| Variable | Meaning |
|---|---|
| `BOBOS_HOME` | The CLI's folder. Default `~/.bobos`. |
| `BOBOS_API_URL`, `BOBOS_API_TOKEN` | Use this server and token. They win over every other setting. `BOBOS_API_TOKEN` alone replaces the token of the chosen server. |
| `BOBOS_SERVER` | The same as `--server`. |
| `BOBOS_STACK` | The same as `--stack`. |
| `BOBOS_ENGINE` | `podman` or `docker`, for `bobos local`. Default: `podman compose` when it works, else `docker compose`. |
| `BOBOS_SOURCE` | The repository to build images from, for `local up --build`. |
| `NO_COLOR` | Any value turns colors off. |
| `COLUMNS` | The table width when it cannot be read from the terminal. |

## Which server a command uses

1. `BOBOS_API_URL` with `BOBOS_API_TOKEN`.
2. `--server <name>`, or `BOBOS_SERVER`.
3. `--stack <name>`: the server `local-<name>`.
4. The current server (`bobos servers use`).

## Files

| Path | Content |
|---|---|
| `~/.bobos/config.json` | Mode 0600. The servers (`name`, `url`, `token`) and the current one. No vault key. |
| `~/.bobos/local/<stack>/` | The stack folder: `compose.yaml`, `compose.sandboxes.yaml`, `stack.json` and `.env`. |
| `~/.bobos/local/<stack>/.env` | Mode 0600. The stack's API token, vault key and database password, and its settings. Do not delete it while the stack has data: the vault key opens the stored secrets. |

The first command of a 0.2 CLI moves a configuration from before 0.2 into this form. It keeps each old file as `<file>.bak`.
