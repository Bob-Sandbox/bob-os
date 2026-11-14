# bobos

`bobos` is the command line interface of Bob OS. It starts Bob OS on your machine, creates agents from files, and runs and follows sessions.

## Install

You need Node 22 or later, and Podman or Docker.

```bash
cd cli
npm install
npm run build
npm link        # puts `bobos` on your PATH
```

## Quickstart

```bash
bobos up                                     # build the images, start Postgres and the server
bobos secrets set BOB_API_KEY                # type your Bob API key (the input is hidden)
bobos apply examples/pr-reviewer             # shows the plan, asks, then creates the agent
bobos sessions start pr-reviewer \
    --repo https://github.com/octocat/Hello-World \
    --message "Review the most recent commit"
bobos sessions connect <session-id>          # follow it; Ctrl-C detaches, the session continues
bobos sessions events <session-id>           # the event log
bobos sessions result <session-id> --patch   # the answer, the usage, and the changes
bobos down                                   # stop Bob OS; the data is kept
```

`bobos up` builds three images from this repository the first time, in this order: `bobos-sandbox` (Bob Shell and the runtime), `bobos-sandbox-native` (the sandbox runner, on top of `bobos-sandbox`) and `bobos-server`. Later runs reuse them. Use `--rebuild` to build them again, or `--no-build` to never build.

## Commands

| Group | Commands |
|---|---|
| Platform | `up`, `down`, `status`, `console` |
| Definitions | `apply <path>` with `--dry-run`, `--yes` and `--wait` |
| Agents | `agents list`, `get <id>`, `versions <id>`, `archive <id>` |
| Environments | `environments list`, `get <name>`, `archive <name>` (alias `envs`) |
| Secrets | `secrets set <NAME>`, `list`, `delete <NAME>` |
| Sessions | `sessions start`, `list`, `get`, `connect`, `send`, `interrupt`, `events`, `result`, `push`, `archive`, `approve`, `deny` |

Run `bobos <command> --help` for the options.

### `console`

`bobos console` opens the web console in your browser, signed in with the stack's API token. The token is in the URL fragment (`#token=...`), which the browser does not send to the server. `--print` prints the URL instead. The URL contains the token: do not share it.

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

### `down`

`bobos down` removes the server, Postgres, the sandbox containers and the networks of the project. It keeps the data: the database and checkpoint volumes, the session volumes (`<project>-sbx-*`) and the environment images (`<project>-env-*`). `bobos up` starts the stack again with its agents, sessions and secrets.

`bobos down --volumes` also deletes that data. It asks first; `--yes` skips the question.

## Output and errors

- Lists print as tables without borders: bold headers, one rule, then the rows. Tables fit the width of the terminal (or `COLUMNS`). Long text such as a description wraps onto more lines; ids and names are never cut. A column that does not fit is hidden, and a dim line on stderr names it. `-o wide` shows every column in full.
- States have colors: a session is cyan when running, green when idle, yellow when it waits for an approval, red after an error, and dim when ended. An environment is green when ready, yellow while building, and red when its build failed.
- Under a list, a dim line on stderr names the stack: `<project> · <api url>`. It shows only in a terminal.
- `-o table` prints tables and `Label: value` details. `-o json` prints JSON. Without `-o`, the output is a table in a terminal and JSON when it is piped.
- `--json` prints the raw API result, the same as `-o json`. It wins over `-o`.
- `--json <fields>` prints only those fields, as a comma list. For a list it prints a flat array of the rows, for example `bobos sessions list --json id,state`. For a command that changes something it prints the chosen fields of the result. A field that no row has gives a warning on stderr.
- Put `--json` after the command (`bobos agents list --json`). Before the command, `--json` takes the command's name as its field list.
- A command that changes something (`apply`, `archive`, `secrets set`, `sessions start`, `send`, `push`, ...) prints its result object on stdout with JSON output, and a `Success:` line on stderr in a terminal.
- `--no-color` turns colors off. `NO_COLOR=1` does the same. Piped output has no colors.
- Progress messages (for example of `up` and `down`) always go to stderr, so stdout holds only the result. `sessions connect` and `sessions events --follow` stream as before: `events --follow` prints one JSON event per line when piped.
- Errors go to stderr. The exit code is 1 for a user or API error, and 2 when Bob OS cannot be reached or has an internal fault.
- The CLI uses only the `/v1` API.

## Several stacks

`--project <name>` (or `BOBOS_PROJECT`) selects a stack. Every container, volume and network of the stack starts with the project name. `bobos up --project test --port 7711` starts a second stack beside the default one.

## Configuration

| Item | Where |
|---|---|
| State of the default stack | `~/.bobos/config.json` (mode 0600): API URL, API token, vault key, engine, version |
| State of another stack | `~/.bobos/config.<project>.json` |
| `BOBOS_HOME` | Another folder for these files |
| `BOBOS_API_URL`, `BOBOS_API_TOKEN` | Talk to a server that the config does not describe |
| `BOBOS_ENGINE` | `podman` or `docker`; by default Podman is used if it answers |
| `BOBOS_SOURCE` | The repository to build the images from; by default the repository that holds this CLI |

`bobos up` creates the API token and the vault key on the first run and keeps them. Do not delete the config file of a stack that has data: the vault key decrypts its secrets.

## Developer flags

| Flag of `bobos up` | Effect |
|---|---|
| `--fake-bob` | Starts the server with `BOBOS_FAKE_BOB=1`. Sessions run the runtime's fake Bob, which costs no credits. |
| `--backend native\|agno` | The sandbox backend of the server (default `native`). `agno` uses Agno's sandbox and the `bobos-sandbox` image. |
| `--tag <version>` | The version tag of all three images (default `BOBOS_IMAGE_TAG`, else the CLI version). Use a throwaway tag to test an image build without replacing the shared images. |

The images are tagged with the CLI version. A test checks that `server/`, `runtime/` and `sandbox/` have the same version in their `pyproject.toml`.

## Develop

```bash
npm run dev -- <command>     # run from source
npm run lint                 # type check
npm test                     # unit tests and CLI tests against a mock API server
```
