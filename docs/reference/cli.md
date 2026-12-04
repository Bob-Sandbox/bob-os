# CLI reference

Every command and option of `bobos`. `bobos <command> --help` prints the same options. To install the CLI, see the [Quickstart](../quickstart.md#install-the-cli).

## Global options

Global options go before or after the command, except `--json` (see [Output](#output)).

| Option | Meaning |
|---|---|
| `-V, --cli-version` | Print the CLI version. |
| `--server <name>` | The server for this command. Default: the current server, or `BOBOS_SERVER`. |
| `--stack <name>` | For `local` commands, the local stack (default `bobos`, or `BOBOS_STACK`). For other commands, the server of that stack (`local-<name>`). |
| `--project <name>` | The [project](../guides/projects-and-members.md) for this command. Default: `BOBOS_PROJECT_NAME`, else the project of the server entry. Only an admin key or the installation key can choose a project; a project key works only in its own. |
| `--no-color` | No colors. |
| `--json [fields]` | Print the raw API result as JSON. With a comma list, only those fields. |
| `-o, --output <format>` | `table`, `wide` (every column in full) or `json`. Default: `table` in a terminal, `json` when piped. |
| `-h, --help` | Help for the command. |

## Connection

| Command | Options | Does |
|---|---|---|
| `login <url>` | `--name <name>` (default: from the host name), `--token-stdin`, `--insecure` | Checks the URL and the token, saves the server, and makes it current. The token comes from a hidden prompt or from stdin. Plain `http` is refused for a host that is not this machine, unless `--insecure`. Shows the project, the role and the member name. For a project key, it stores the key's project on the server entry. For an admin key or the installation key, it stores a project only when `--project` names one. |
| `whoami` | | The server, the project, the role, the member name, and whether the token is the installation key, an admin key or a project key. |
| `logout [name]` | | Removes the token of a server (default: the current one). The server entry stays. |
| `servers list` | | Lists the servers. `*` marks the current one. Shows whether each is logged in, never the token. |
| `servers use <name>` | | Makes a server the current one. |
| `servers remove <name>` | | Forgets a server. A local stack keeps running; `bobos local up` adds it again. |

## Projects and keys

See [Projects and members](../guides/projects-and-members.md).

| Command | Options | Does |
|---|---|---|
| `projects list` | | Lists the projects with their number of active member keys. An admin sees every project; a project key sees its own. |
| `projects create <name>` | `--description <text>` | Creates a project. Admin only. A name has lowercase letters, digits and single dashes, 1 to 40 characters. |
| `projects use <name>` | | Stores the project on the current server entry, so later commands work in it. Admin only. An archived project is refused. |
| `projects archive <name>` | `-y, --yes` | Archives a project. Its keys stop working at once; its data stays. Admin only. `default` cannot be archived. |
| `keys list` | | Lists the keys of the project, active keys first. Admin only. |
| `keys create <name>` | | Creates a key for a member of the project and prints its token once, with the `bobos login` command for the member. A project key is always a member. Admin only. |
| `keys revoke <id>` | `-y, --yes` | Revokes a key. It stops working at once; its sessions and member secrets stay. Admin only. |
| `admins list` | | Lists the admin keys, active keys first. Admin only. |
| `admins create <name>` | | Creates an admin key and prints its token once, with the `bobos login` command for the admin. An admin works in every project. Admin only. |
| `admins revoke <id>` | `-y, --yes` | Revokes an admin key. It stops working at once, in every project; its sessions and member secrets stay. Admin only. |

## Platform

| Command | Options | Does |
|---|---|---|
| `status` | | The project, version, sandbox image and backend, stack, engine and database checks, session and sandbox counts. Exit code 1 when a check fails. |
| `usage` | `--days <n>` (1 to 366, default 30), `--agent <agent>` | Sessions, turns and cost of the project: in total, per agent (`AGENT`), per member who started sessions (`MEMBER`) and per day (`DAY`). The `--json` result has them as `by_agent`, `by_member` and `by_day`. |
| `sandboxes list` | | The sandboxes of running sessions and the containers left over. |
| `sandboxes stop <session-id>` | | Stops the sandbox of a session. The session becomes idle with the reason `interrupted`. On an idle session, it also clears a run that a failed turn left in flight. |
| `console` | `--print` | Opens the web console, signed in with the current server's token. `--print` prints the URL; it contains the token. |

## Definitions

| Command | Options | Does |
|---|---|---|
| `apply <path>` | `--dry-run`, `-y, --yes`, `--wait` | Creates or updates agents, environments, deployments and memory stores. `<path>` is an agent folder, an `agent.md`, an environment `.yaml`, a memory store file `memory/<name>.yaml`, a deployment `.md` (in a `deployments` folder, or with a `schedule` in its header), or a project folder (`memory/*.yaml`, `environments/*.yaml`, `agents/<name>/agent.md`, `<name>/agent.md`, `deployments/*.md`, applied in that order). Shows the plan (`+` create, `~` update with the changed parts, `=` unchanged) and asks first. Without a terminal it needs `--yes` or `--dry-run`. `--wait` waits until every environment image is built, with progress on stderr. |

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

## Deployments

A deployment runs an agent on a schedule, or when a run command starts it. For a step-by-step guide, see [Scheduled deployments](../guides/scheduled-deployments.md). It is a file `deployments/<name>.md`: the YAML header holds `name`, `agent`, `schedule` and the optional `description`, `agent_version`, `environment`, `repository`, `context` and `memory_stores` (the memory stores each session attaches: `{store, access, instructions}`), and the Markdown body is the first message. `context` is a map of keys and values that each run adds to its first message as JSON; `deployments get` shows it.

`schedule` is `{cron, timezone}`, or `null` for a deployment without a schedule. Only `deployments run` (or the API) starts such a deployment. The key `schedule` must be in the file: it is how `apply` knows that a file outside a `deployments` folder is a deployment.

A deployment runs the agent version that `agent_version` names. Without `agent_version`, it runs the version that is current when you apply it, and each apply moves it to the latest version.

| Command | Options | Does |
|---|---|---|
| `deployments apply <path>` | `--dry-run`, `-y, --yes` | Applies deployment files only, as `apply` does. |
| `deployments list` | `--all` | Lists deployments with state, agent version, schedule, next run and owner. The schedule of a deployment without one is `none`. `--all` includes archived ones. |
| `deployments get <name>` | | Shows a deployment, its next five fire times and its message. The schedule of a deployment without one is `none`. |
| `deployments run <name>` | `--input <json>`, `--input-file <path\|->`, `--idempotency-key <key>`, `--retry <duration>`, `--wait`, `--timeout <duration>` | Starts a session now, as the owner. Works while paused. Exit 1 when the run could not start a session. See [Run with input](#run-with-input) for the options. |
| `deployments pause <name>` | | Stops the scheduled runs. Running sessions go on. |
| `deployments unpause <name>` | | Runs on the schedule again from the next fire time. Missed runs are not made up. |
| `deployments archive <name>` | | Stops the deployment for good. |
| `deployments runs <name> [run-id]` | `--failed`, `--limit <n>` | Lists the runs, newest first, with their sessions or errors. With a run id, shows that run: its status (`starting`, `started` or `failed`), its session or error, and the name of the API key that started it. |

### Run with input

With any of the options below, `deployments run` uses the run call that takes input and a key (`POST /v1/deployments/<name>/runs`), always with a key. Only without all of them, it uses the old run call, as before. A server from before this call refuses these options; the error says that the server needs a newer Bob OS.

| Option | Effect |
|---|---|
| `--input <json>` | A JSON object for this run. Bob OS adds it to the session's first message, in a block of its own that is labelled as data from outside. Text that is not a JSON object is an error (exit code 1), before any call. |
| `--input-file <path\|->` | Reads the input from a file, or from standard input with `-`. The same rules as `--input`. Use it for text from outside, such as an issue, so that the text is never on a command line. |
| `--idempotency-key <key>` | The same key and the same input start at most one session. A second call with the key gets the first run again. Without this option, the CLI makes a key `cli-<uuid>` and uses it for every try of this command. 1 to 255 characters of letters, digits and `._:/#@+=-`. |
| `--retry <duration>` | When the run failed for a reason that can pass (`error.retryable` is true, for example all sandboxes are busy), sends the same call with the same key and input again: after 15 seconds, then after twice the pause, up to 5 minutes, while the next try starts within the duration. Then it exits 1 with the last run. A run that failed for another reason is not sent again. |
| `--wait` | After the session started, waits as `sessions wait` does. A table shows the outcome as `sessions wait` does. The JSON output is one object, `{"run": <run>, "wait": <wait result>}`, and the exit code follows the outcome (see [Exit codes](#exit-codes)). When the run did not start, the output is `{"run": <run>, "wait": null}` and the exit code is 1. When the session started but the wait fails (for example, Bob OS cannot be reached), the JSON output is also `{"run": <run>, "wait": null}`, so that a script has the session id; the error goes to stderr, with its exit code. |
| `--timeout <duration>` | With `--wait`: stop waiting after this long. Exit code 5. Needs `--wait`. |

A duration is a whole number with `s`, `m` or `h`: `30s`, `15m`, `2h`.

A run that reads `starting` (a key that came back while its first call still starts the session) is read again every 2 seconds until it is `started` or `failed`, for at most 3 minutes. The run call can take more than 30 seconds; the CLI waits for its answer.

These calls are tried again by themselves after a lost connection or a `429`, `502`, `503` or `504`: the run call with a key, the read of one run, the wait, and `sessions result`. At most 4 more tries, after 1, 2, 4 and 8 seconds, or after the time in `Retry-After` (at most 60 seconds). A `500` is never tried again. The old run call without a key is never tried again, because a second call starts a second session. Other commands do not try again.

## Memory stores

A memory store keeps text files from one session to the next. For a step-by-step guide, see [Memory stores](../guides/memory.md). A store is a file `memory/<name>.yaml` with `name` and an optional `description`, applied with `apply`. `<path>` is a memory path such as `/conventions/testing.md`; the leading `/` may be left out.

| Command | Options | Does |
|---|---|---|
| `memory list` | `--all` | Lists the stores with their number of memories, size and description. `--all` includes archived ones. |
| `memory get <store>` | | Shows a store. |
| `memory ls <store> [prefix]` | `--depth <0\|1>` | Lists the memories under a path prefix (default `/`). `--depth 1` lists only the children, with folders. |
| `memory cat <store> <path>` | | Prints the content of a memory. With `--json`, the memory as JSON. |
| `memory put <store> <path>` | `--file <file>`, `--if-sha <sha256>` | Creates or replaces a memory from the file, or from stdin without `--file`. `--if-sha` writes only if the memory's current sha256 is that one. |
| `memory rm <store> <path>` | | Deletes a memory. Its versions stay. |
| `memory import <store> <folder>` | | Puts every text file of the folder into the store, at `/<path in the folder>`. Dot files are left out; links, files that are not UTF-8 text or are larger than 100 KB, and invalid names are skipped with a warning. |
| `memory export <store> <folder>` | | Writes each memory to `<folder>/<path>`. |
| `memory versions <store> [path]` | `--limit <n>` (default 50) | Lists the versions, newest first, with the session or member that made each. With a path, of one memory. |
| `memory restore <store> <version>` | | Makes an old version the current content of its memory, as a new version. |
| `memory redact <store> <version>` | `-y, --yes` | Removes the content of an old version for good. Admin only. Asks first unless `--yes`. |
| `memory archive <store>` | | Makes the store read only; new sessions cannot attach it. Cannot be undone. The store's creator or an admin. |
| `memory delete <store>` | `-y, --yes` | Deletes the store, its memories and its versions for good. Admin only. Asks first unless `--yes`. Refused while a session that is not ended has the store. |

## Secrets

| Command | Options | Does |
|---|---|---|
| `secrets set <NAME>` | `--from-env <var>`, `--mine` | Stores a secret. The value comes from a hidden prompt, from stdin, or from the environment variable. Without `--mine`, a project secret (admin only). With `--mine`, your own member secret, which only your sessions use. |
| `secrets list` | `--mine` | Lists the names of the project secrets and when each was set. With `--mine`, your member secrets. |
| `secrets delete <NAME>` | `--mine` | Deletes a project secret (admin only), or with `--mine` your member secret. |

## Sessions

| Command | Options | Does |
|---|---|---|
| `sessions start <agent>` | `-m, --message <text>`, `--repo <url>`, `--ref <ref>`, `--push <branches\|session\|all\|off>`, `--read-only`, `--env <environment>`, `--title <title>`, `--agent-version <n>`, `--memory <store>[:read_only\|:read_write]` (repeatable), `--connect` | Starts a session. `--memory` attaches a [memory store](../guides/memory.md), read and write by default; at most 8. See [Run sessions](../guides/run-sessions.md#start-a-session). |
| `sessions list` | `--agent <agent>`, `--state <running\|idle\|ended>`, `--limit <n>`, `--mine` | Lists the sessions of the project, newest first, with the member who started each (`BY`). `--mine`: only your own. |
| `sessions get <id>` | | Shows a session and its pending approvals. |
| `sessions connect <id>` | | Attaches the terminal: follow, talk, approve. |
| `acp` | `--session <id>`, or `--agent <agent>` with the options of `sessions start` except `-m` and `--connect` | Acts as an ACP agent on stdin and stdout, so that an ACP client such as `acpx` can join the session, or start a new one with its first prompt. See [Run sessions](../guides/run-sessions.md#use-a-session-from-an-acp-client). |
| `sessions send <id> <text>` | | Sends a message to an idle session. Only the member who started the session can. |
| `sessions interrupt <id>` | | Stops the current turn. On an idle session, it clears a run that a failed turn left in flight. |
| `sessions approve <id> <approval-id>` | | Allows an action that waits for approval. |
| `sessions deny <id> <approval-id>` | | Refuses it. |
| `sessions events <id>` | `--after <seq>` (default 0), `-f, --follow` | Prints the event log. With `--follow` and piped output, one JSON event per line. |
| `sessions wait <id>` | `--timeout <duration>` (default: no limit) | Waits until the session's turn ends, and prints the wait result: the `outcome` (`completed`, `failed`, `limit`, `interrupted`, `restarted`, `archived`, `awaiting_approval` or `idle`), the error of a failed turn, and the session. The exit code follows the outcome (see [Exit codes](#exit-codes)). Each call to the server waits at most 30 seconds, then the CLI calls again. On a session that does not run, it answers at once. Against a server from before this command, it says which release the server has and that the command needs a newer one. |
| `sessions result <id>` | `--patch` | Shows the answer, the usage, the branch, one `Pull request: <url>` line for each pull request that the session opened, and the changed files; `--patch` adds the diff. `--json` has the pull requests as `pull_requests`. |
| `sessions push <id>` | | Commits pending changes and pushes the session branch through the git proxy. Needs `GIT_TOKEN` in the vault; refused for a read-only session. Only the member who started the session can. |
| `sessions fork <id>` | `--agent-version <n\|latest>`, `--env <environment>`, `--title <title>`, `-m, --message <text>`, `--empty`, `--connect` | Starts a new session from a copy of this one: the same settings, the workspace with every change, and Bob's conversation (`--empty`: a new conversation). The new session works on its own branch, and its usage starts at zero. The session must be idle, or archived with its workspace still there. Any member can fork; the fork uses your secrets. See [Run sessions](../guides/run-sessions.md#fork-a-session). |
| `sessions restart <id>` | `--agent-version <n\|latest>`, `-m, --message <text>`, `--connect` | Continues the session in place: interrupts a running turn, clears a run that a failed turn left in flight, and leaves the session `idle (restarted)`. `--agent-version` moves it to another agent version from the next turn; the conversation goes on. `--message` starts a turn (only the member who started the session). The starter or an admin can restart. See [Run sessions](../guides/run-sessions.md#restart-a-session). |
| `sessions archive <id>` | | Ends a session for good and deletes its volumes. Its events stay readable. |
| `sessions delete <id>` | `-y, --yes` | Deletes a session for good: its events, result and workspace. Asks first unless `--yes`. Only the member who started it or an admin can. |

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

## Skills for coding agents

The CLI carries three [Agent Skills](https://agentskills.io) of its own version, so a coding agent (Claude Code, Cursor, Codex and others) can drive `bobos` for you. They are in `skills/` in the repository.

| Skill | For |
|---|---|
| `use-bobos` | Servers and sign-in, projects and keys, the local stack, sessions and approvals, secrets, usage, troubleshooting. |
| `build-bobos-agent` | Agent folders and `agent.md` manifests, environments, `apply`, versions, testing an agent with a session. |
| `schedule-bobos-agent` | Scheduled deployments: the deployment file, cron and time zone, runs, pause and unpause. |

| Command | Options | Does |
|---|---|---|
| `skills install` (alias `add`) | `-g, --global`, `-y, --yes`, `--agent <agents...>` | Installs the skills with `npx skills` (pinned version), into the current project, or into your user folder with `--global`. `--agent` names the coding agents, for example `claude-code cursor`; default: the ones found. Needs Node.js 22 or later. |
| `skills list` | | Lists the skills that come with this CLI version, not what is installed. |
| `skills update` (alias `upgrade`) | `-g, --global`, `--agent <agents...>` | Replaces the installed Bob OS skills with the ones of this CLI version. Run it after you upgrade the CLI. Refuses when no Bob OS skill is installed in that scope. |

Without the CLI, `npx skills add Bob-Sandbox/bob-os` installs the skills of the default branch (it needs access to the repository).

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
| 0 | Success. With a wait: the outcome is `completed`. |
| 1 | A user error or an API error, for example a validation error or `session_busy`. Also `status` or `local status` with a failed check, and a run that did not start a session. |
| 2 | Bob OS cannot be reached (`Cannot reach Bob OS at <url> ...`), or the server answered with an internal error (HTTP 5xx). |
| 3 | `sessions wait` and `deployments run --wait`: the turn waits for an approval (`awaiting_approval`). A person must answer it. |
| 4 | `sessions wait` and `deployments run --wait`: the turn ended another way: `failed`, `limit`, `interrupted`, `restarted`, `archived`, `idle`, or an outcome that this CLI does not know. |
| 5 | `sessions wait` and `deployments run --wait`: the wait timed out (`--timeout`). The turn still runs. |
| 130 | Cancelled with Ctrl-C. |

## Environment variables

| Variable | Meaning |
|---|---|
| `BOBOS_HOME` | The CLI's folder. Default `~/.bobos`. |
| `BOBOS_API_URL`, `BOBOS_API_TOKEN` | Use this server and token. They win over every other setting. `BOBOS_API_TOKEN` alone replaces the token of the chosen server. |
| `BOBOS_SERVER` | The same as `--server`. |
| `BOBOS_STACK` | The same as `--stack`. `BOBOS_PROJECT` is read as the stack name when `BOBOS_STACK` is not set. |
| `BOBOS_PROJECT_NAME` | The same as `--project`. |
| `BOBOS_ENGINE` | `podman` or `docker`, for `bobos local`. Default: `podman compose` when it works, else `docker compose`. |
| `BOBOS_SOURCE` | The repository to build images from, for `local up --build`. |
| `NO_COLOR` | Any value turns colors off. |
| `COLUMNS` | The table width when it cannot be read from the terminal. |

## Which server a command uses

1. `BOBOS_API_URL` with `BOBOS_API_TOKEN`.
2. `--server <name>`, or `BOBOS_SERVER`.
3. `--stack <name>`: the server `local-<name>`.
4. The current server (`bobos servers use`).

With the installation key, the project of a command is `--project`, else `BOBOS_PROJECT_NAME`, else the `project` of the server entry, else `default`. A project key always works in its own project. Another project name gives `This key belongs to project 'payments', not 'default'`.

## Files

| Path | Content |
|---|---|
| `~/.bobos/config.json` | Mode 0600. The servers (`name`, `url`, `token`, and an optional `project`) and the current one. No vault key. |
| `~/.bobos/local/<stack>/` | The stack folder: `compose.yaml`, `compose.sandboxes.yaml`, `stack.json` and `.env`. |
| `~/.bobos/local/<stack>/.env` | Mode 0600. The stack's API token, vault key and database password, and its settings. Do not delete it while the stack has data: the vault key opens the stored secrets. |

The first command of a 0.2 CLI moves a configuration from before 0.2 into this form. It keeps each old file as `<file>.bak`.
