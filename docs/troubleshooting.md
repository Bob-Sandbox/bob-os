# Troubleshooting

Each entry is titled with the message you see. Search this page for the first words of your error.

## Starting Bob OS

### `The registry refused the images: they are private.`

`bobos local up` or a compose pull got `403 (Forbidden)` from `ghcr.io`. You are not signed in, or your token cannot read the packages. Run `podman login ghcr.io -u <your-github-user>` with a token that has `read:packages` and access to the `Bob-Sandbox` packages. Or build the images: `bobos local up --build`.

### `cannot listen on the TCP port: listen tcp4 :7700: bind: address already in use`

`local up` ends with `Starting the stack failed`. Another program uses the port. Start on another port: `bobos local up --port 7710`. After a successful start, the stack keeps that port.

### `The image <image> of this stack is not on this machine.`

The stack was built from source and the local image was removed. Build it again with `bobos local up --build`, or switch to the published images with `bobos local up --pull`.

### `Found the data of a Bob OS stack "<stack>" (<stack>-pgdata), but not its database password and vault key.`

`local up` found the volumes of a stack from before 0.2, but not the old `~/.bobos/config.json` that holds its secrets. Restore that file and run `bobos local up` again. Without it, the old data cannot be opened.

### `Bob OS cannot start: The database schema is version <n>; this server needs 2. Run bobos-admin migrate.`

The server checks the schema at start and never changes it. The `migrate` step did not run or failed. Look at `podman compose logs migrate`, then run `podman compose run --rm migrate`. `The database has no Bob OS schema yet` has the same fix.

### `Bob OS cannot start. Fix these settings:`

A required value in `.env` is empty or wrong. The message lists each one. Compare `.env` with `.env.example` and fill in the values.

### `The sandbox image <image> has version <x>, but this server is <y>.`

The server and the sandbox image come from different releases. A session gets HTTP 409 `sandbox_version_mismatch`. Set `BOBOS_SANDBOX_IMAGE` to the image of the same release, or rebuild an environment that uses an old custom image.

### `server` shows `(unhealthy)`

The health check (`bobos-admin health`) did not get status `ok` from `/v1/health` six times in a row. Look at the reason with `podman inspect <stack>-server --format '{{json .State.Health}}'` and at `podman compose logs server`. Before 0.2.1 the check always failed with Podman and the `docker-compose` provider (a `SyntaxError` in the health log); `bobos local upgrade` or a new server image fixes that.

## Connecting

### `Cannot reach Bob OS at <url> (ECONNREFUSED). Is it running?`

The CLI exits with code 2. The server is not running, or the URL or port is wrong. Run `bobos local status` for a local stack, then `bobos local up`. For a remote server, check the URL with `bobos servers list`.

### `No Bob OS server is selected.`

The CLI knows no current server. Run `bobos local up`, or `bobos login <url>`, or pick one with `bobos servers use <name>`.

### `You are logged out of server "<name>".`

`bobos logout` removed the token. Log in again: `bobos login <url> --name <name>`. For a local stack, `bobos local up` also restores it.

### `The server at <url> refused the token. Nothing was saved.`

The token is wrong or was rotated. Ask the operator for the current token. On a local stack, the token is `BOBOS_API_TOKEN` in the folder that `bobos local path` prints.

### `Missing or wrong bearer token`

The server does not accept your token. There are three causes:

| Cause | Fix |
|---|---|
| The installation key changed after you logged in. | Run `bobos login <url> --name <name>` with the new token, or `bobos local up` for a local stack. |
| An admin revoked your key. | Ask an admin for a new key, then log in with it. |
| Your project was archived. | Its keys do not work any more. Ask an admin. |

### `Only an admin can <action>; <name> is a member of project <project>`

The error code is `forbidden` (HTTP 403). Your key has the role `member`, and the action needs `admin`: project secrets, keys or projects. Ask an admin. To store a secret for your own sessions, add `--mine`: `bobos secrets set <NAME> --mine`. See [Projects and members](guides/projects-and-members.md#who-can-do-what).

### `Only <name>, who started this session, can send messages to it: a turn uses that member's Bob API key.`

The error code is `forbidden` (HTTP 403). Only the member who started a session can send it messages or push its branch, also when you are an admin. Start your own session. A refused interrupt, approval or archive says `Only <name>, who started this session, or an admin can ...`.

### `A project key is always a member`

The error code is `invalid_request` (HTTP 422). `bobos keys create` makes only member keys. An admin is a key of the whole installation: create one with `bobos admins create <name>`.

### `This key belongs to project '<project>', not '<other>'`

The error code is `wrong_project` (HTTP 403). A project key works only in its own project, and the command named another one with `--project`, `BOBOS_PROJECT_NAME` or the server entry. Leave the project out: the key's own project is used.

### `Project '<name>' not found`

The error code is `project_not_found` (HTTP 404). An admin key or the installation key named a project that does not exist or is archived. `bobos projects list` shows the projects. `bobos projects use <name>` changes the project of the server entry.

## Sessions

### `No BOB_API_KEY secret is stored for <name> or for project <project>.`

Every session needs a Bob API key in the vault: your own member secret, or the project's. Store your own with `bobos secrets set BOB_API_KEY --mine`, then start the session again. An admin can instead store one for the whole project with `bobos secrets set BOB_API_KEY`. Another member's `--mine` key does not count for your sessions.

### `Secrets not in the vault: <NAME>.`

The agent or the environment names a secret that the vault does not have. Run `bobos secrets set <NAME>`.

### `Environment '<name>' is building` or `is failed`

A session can use an environment only when it is `ready`. Wait with `bobos apply <file> --wait`, or read the build log with `bobos environments get <name>`.

### `The image of environment <name> failed to build.`

A package install failed. The message shows the end of the build log, for example `E: Unable to locate package ...`. Fix the package name in the YAML file and apply it again.

### A session is `idle (error)`

The turn failed. `bobos sessions events <session-id>` shows the error line, which starts with `!`. Send a message to try again; the workspace is kept. A real-Bob error such as `Invalid or expired API key` means: set `BOB_API_KEY` again.

### `Bob could not resume this session's conversation (<id>): ...`

Bob OS keeps one Bob conversation per session and resumes it on every turn. This error means Bob cannot continue it. The text after the colon is Bob's own reason:

- `Resource not found: <id>`: Bob's state on the session's home volume no longer has the conversation.
- `Internal error: Task <id> is currently running`: Bob was killed during an earlier turn (for example out of memory, or a removed container), so it still marks the conversation as running. Bob OS already waited 35 seconds for that mark to expire and started Bob again; the mark was still there.

Send the next message. That turn starts a new Bob conversation in the same workspace, and its answer starts with a line that says so. Bob does not remember the earlier turns. The files and the session branch are unchanged.

When Bob was killed less than 30 seconds before the next turn, the turn waits up to 35 seconds before Bob starts. The `turn.completed` event then has a warning that says so. Nothing is lost.

### `Internal error (code -32603)` with no reason

Bob OS 0.2.1 and earlier dropped Bob's reason from this error. Update Bob OS; the error then shows Bob's reason after `Internal error:`. If it says `Task <id> is currently running`, see the entry above.

### A turn ends with stop reason `cancelled`, and nobody interrupted it

The sandbox stopped the turn itself. `bobos sessions events <session-id>` shows the reason as a warning under the `turn.completed` line, for example `No message from the host for 30 s; the turn was stopped`. The server and the sandbox exchange a message every 5 seconds; when the machine is short of memory, the server can stall for longer than that. Run fewer sessions at the same time, or give the machine more memory (`podman machine set --memory`).

### A long command stops with `[TIMED OUT after <n>s]`

Bob Shell ends a command after the `timeout_seconds` that Bob gives the command. The default is 30 seconds and the most is 270 seconds (Bob Shell 2.1.0). Bob sets a longer timeout for a command it expects to be slow, such as `sleep 180` or a test suite, but it can guess too short. For a slow build or test suite, say so in the task or in the agent's instructions, for example: "The test suite takes about 4 minutes; run it with a timeout of 270 seconds". A command that takes longer than 270 seconds must run in the background (Bob's `background` option) with its output written to a file that Bob reads afterwards.

### A tool result or a message shows `�`

The text had a NUL character (U+0000), for example from a binary file, `/proc/<pid>/cmdline` or `find -print0`. The database cannot store a NUL, so Bob OS stores and streams `�` (U+FFFD) in its place. Bob itself saw the original output. Nothing else changes.

### `warning: Bob OS could not store an event of this turn and left it out (<type>: <error>)`

The database refused one event of the turn. The turn went on and ended as usual; only that event is missing from the log. The server log has the full error. If it happens again, report it with that log.

### `Bob OS could not store the end of this turn (<error>); its results are lost`

The database refused the last events of the turn. The session is `idle (error)`. Its usage and turn count include the turn, but the answer and the list of changed files of that turn are not stored. The files in the workspace are kept. Send the next message to continue.

### `The session is working on a turn`

`send` and `push` need an idle session. Wait for the turn, or stop it with `bobos sessions interrupt <session-id>`.

### `SessionBusyError: Session <id> already has run <run-id> in flight`

The session is idle, but every message fails at once with this error. An earlier turn failed on the server, and the server did not end that turn's run (Bob OS 0.5.4 and earlier). The run stays in flight in the server process.

On a server with this fix, send the message again: Bob OS clears the stale run and starts the turn. `bobos sessions interrupt <session-id>` and `bobos sandboxes stop <session-id>` also clear it. The workspace and Bob's conversation are kept.

On an older server, restart the server: for a local stack, `bobos local down` and then `bobos local up` (the data is kept). The restart clears the run. `bobos sandboxes stop` does not help there.

### `Approval <id> is not pending on this session`

Someone already answered it, or the turn ended. `bobos sessions get <session-id>` lists the approvals that still wait.

## Memory stores

### `Memory store '<name>' not found`

The store does not exist in this project. `bobos memory list` lists the stores. Apply its `memory/<name>.yaml` file first. For a deployment, apply the store in the same apply or before it.

### `Memory store '<name>' is archived`

An archived store is read only. It cannot be attached, written or applied again. Attach another store, or create one with a new name. See [Memory stores](guides/memory.md#archive-or-delete-a-store).

### `Memory stores need the native sandbox backend`

The server runs the `agno` sandbox backend, which cannot attach memory stores. Start the session without `--memory`, or ask the operator for a server on the native backend.

### `! memory <store>: refused <path> (<reason>)`

Bob OS did not save that change. `read_only`: the store is attached read only, or was archived. `larger than 100 KB`, `not UTF-8 text`, `not a regular file`, `invalid path`: the file breaks a rule; ask Bob to fix or remove it. `store_full`: the store has 2,000 memories or 20 MB; delete old memories.

### `! memory <store>: conflict on <path>; the store changed first and keeps its version`

Another session or a member changed that memory after this session got its copy. The store kept its version and Bob's change was not saved. Read the current one with `bobos memory cat <store> <path>`.

### `Memory store '<name>' is attached to <n> session(s) that are not ended; archive them first`

`bobos memory delete` needs every session that has the store to be ended. Archive those sessions, or archive the store instead of deleting it.

## Agents and secrets

### `unknown manifest key: 'model'`

The manifest has a key that Bob OS does not know. The main agent has no model setting: Bob selects the model. See the [agent manifest reference](reference/agent-manifest.md).

### `agents/<name>.md uses 'model', which Bob does not accept`

A subagent file uses `model`. Use `modelTier` with `fast`, `premium`, `ultra` or `explorer`, or remove the line.

### `is a symbolic link to <path>, outside the agent folder`

`apply` refuses links that leave the agent folder. Copy the file into the folder instead.

### `Secret value must be at least 8 characters`

Bob OS replaces every stored value in the logs, and a short value would also replace ordinary words. Use a value of 8 characters or more.

### `apply needs confirmation.`

`apply` runs without a terminal and cannot ask. Add `--yes` to apply, or `--dry-run` to only see the plan.

### `unknown command 'list'`

`--json` stood before the command, so it took the command's name as its field list. Put it after the command: `bobos agents list --json`.

## Operating a server

### `Secret <NAME> cannot be decrypted with BOBOS_VAULT_KEY`

HTTP 500 `vault_key_mismatch`. `BOBOS_VAULT_KEY` is not the key that encrypted the secrets. Put the right key back in `.env` and restart the server. `bobos-admin doctor` checks the key.

### `doctor`: `FAIL  engine`

The server cannot reach the container engine. `BOBOS_ENGINE_SOCKET` is wrong, the socket is not running (`systemctl --user status podman.socket`), or SELinux blocks it: check that `label=disable` is in effect for the server.

### Containers do not come back after a reboot

Rootless Podman does not restart containers at boot. Enable linger and the user unit in [Start at boot](operate/deploy.md#start-at-boot).
