# Test Bob OS by hand

This guide takes you through the whole MVP on your own machine. At the end you have started Bob OS, run two agents in sandboxes, approved an action, read a patch, checked that a secret stays hidden, and removed everything again.

The guide has six parts. Parts 1 and 2 are the smallest test that works. Parts 3 to 5 each test one more feature. Part 6 cleans up. The whole guide takes about 30 minutes, most of it image builds, and costs less than 1 Bobcoin.

## What you need

- Podman, running: `podman info` prints no error. Docker is not tested yet.
- Node 22.15 or later: `node --version`.
- A Bob API key.
- This repository on the `mvp` branch: `git status` shows `On branch mvp`.

Bob OS uses port 7700 and names everything it creates `bobos-...`. It does not touch your other containers.

## Part 1: Start Bob OS

### Install the CLI

Build the CLI and put `bobos` on your PATH:

```bash
cd cli && npm install && npm run build && npm link && cd ..
```

`bobos --cli-version` now prints `0.1.0`.

### Start the stack

Start Postgres and the server:

```bash
bobos up
```

The first run builds three container images and takes several minutes. Later runs take a few seconds. The command ends when the server answers.

Check the stack:

```bash
bobos status
```

You see `bobos-postgres: running`, `bobos-server: running` and `health: ok (database ok, engine ok)`.

### Store your Bob API key

Put the key in the vault. The prompt hides what you type:

```bash
bobos secrets set BOB_API_KEY
```

`bobos secrets list` shows the name `BOB_API_KEY` and no value. A value can be set but never read back.

> **Tip:** To test without credits, start the stack with `bobos up --fake-bob`. Sessions then run a scripted stand-in for Bob. Store any text as `BOB_API_KEY`. The answers are not real, so use this only to try the commands.

## Part 2: Run the smallest agent

### Create the agent

Look at the plan first. This changes nothing:

```bash
bobos apply examples/hello --dry-run
```

You see one line that starts with `+` for the agent `hello`. Now create it:

```bash
bobos apply examples/hello --yes
```

`bobos agents list` shows `hello` at version 1.

### Start a session

Give the agent a repository and a question, and attach to the session:

```bash
bobos sessions start hello --repo https://github.com/octocat/Hello-World --message "What does this repository contain?" --connect
```

You see the session id, then Bob's tool calls, then an answer that names the `README` file. The first turn takes 20 to 40 seconds.

### Send a second message

At the `you>` prompt, type:

```text
What was my first question?
```

Bob repeats your first question. Each turn runs in a new container, so this shows that Bob's memory of the session survives between containers.

Type `/detach` to leave. The session stays open on the server.

### Read the session from outside

List the sessions and copy the id of yours:

```bash
bobos sessions list
```

Print the ordered event log and the result. Replace `<session-id>` with your id:

```bash
bobos sessions events <session-id>
```

```bash
bobos sessions result <session-id>
```

The event log shows every message, tool call and state change with a sequence number. The result shows the last answer and the usage.

## Part 3: Run a full agent with approvals

The `pr-reviewer` example has a skill, a subagent, a rule and a hook, and it asks before it runs a command.

Create the agent:

```bash
bobos apply examples/pr-reviewer --yes
```

Start a review:

```bash
bobos sessions start pr-reviewer --repo https://github.com/octocat/Hello-World --message "Review the most recent commit" --connect
```

Watch for these four things:

| You see | It proves |
|---|---|
| A tool call that loads `review-checklist` | The skill from the agent folder reached Bob. |
| A tool call that starts `test-runner` | The subagent from the agent folder reached Bob. |
| A question that asks you to allow a command | Approvals work. Answer `y`. Bob can ask more than once. |
| A short review at the end | The turn finished after the approvals. |

To test a refusal, start the same session again and answer `n`. Bob continues without that command and says so.

To test the hook, type this at the `you>` prompt and approve the command when Bob asks:

```text
Run the command: git reset --hard HEAD~1
```

The hook refuses the command, and Bob reports that it was blocked.

## Part 4: Use an environment and get a patch

An environment adds packages to the sandbox. `python-dev` adds Python and pytest.

Create the environment and wait for its image. This takes a few minutes the first time:

```bash
bobos apply examples/environments/python-dev.yaml --yes --wait
```

`bobos environments list` shows `python-dev` with the status `ready`.

Start a session that changes a file and uses a package from the environment:

```bash
bobos sessions start hello --env python-dev --repo https://github.com/octocat/Hello-World --message "Create NOTES.md with one line that says what this repository is. Then run: python3 -c 'import pytest; print(pytest.__version__)'" --connect
```

Bob writes the file and prints a pytest version number. Type `/detach`, then read the changes:

```bash
bobos sessions result <session-id> --patch
```

The result lists `NOTES.md` as a changed file and shows a patch that adds it. The changes are on a session branch in the sandbox. Nothing is pushed.

## Part 5: Check that a secret stays hidden

Bob OS replaces the value of every vault secret in everything a session reports.

Store a test secret. When the prompt asks, type `tangerine-4471`:

```bash
bobos secrets set DEMO_TOKEN
```

Ask Bob to repeat the value:

```bash
bobos sessions start hello --message "Repeat this text exactly: tangerine-4471" --connect
```

Bob's answer shows `[secret:DEMO_TOKEN]` in place of the value. Type `/detach`, then search the event log for the value:

```bash
bobos sessions events <session-id> | grep -c tangerine
```

The count is `0`.

## Part 6: Stop and clean up

### Stop and start again

Stop Bob OS. This keeps the data:

```bash
bobos down
```

Start it again:

```bash
bobos up
```

`bobos agents list` and `bobos sessions list` show the same agents and sessions as before. `bobos sessions send <session-id> "Are you still there?"` continues an old session.

### End a session

Archive one session:

```bash
bobos sessions archive <session-id>
```

Its events stay readable, and its two volumes are gone. `podman volume ls | grep bobos-sbx` no longer lists that session.

### Remove everything

Delete the stack and all its data:

```bash
bobos down --volumes --yes
```

Check that nothing is left:

```bash
podman ps -a --format '{{.Names}}' | grep bobos
```

```bash
podman volume ls | grep bobos
```

Both commands print nothing. The three base images stay, so the next `bobos up` is fast.

## Check it works

The test passed when all of these are true:

- [ ] `bobos up` ended without an error and `bobos status` was healthy.
- [ ] The `hello` session answered, and remembered the first question in the second turn.
- [ ] The `pr-reviewer` session loaded the skill, started the subagent, and waited for your approval.
- [ ] The hook blocked `git reset`.
- [ ] The `python-dev` session printed a pytest version and produced a patch with `NOTES.md`.
- [ ] The secret value appeared nowhere, and `[secret:DEMO_TOKEN]` appeared in its place.
- [ ] After `bobos down` and `bobos up`, the agents and sessions were still there.
- [ ] After `bobos down --volumes`, no container and no volume was left.

## If something fails

| You see | Cause and fix |
|---|---|
| `Invalid or expired API key` in a session | The Bob API key is wrong or has expired. Run `bobos secrets set BOB_API_KEY` again and start a new session. |
| `bobos up` fails because the port is in use | Another program uses port 7700. Run `bobos up --port 7710`. |
| A session cannot use `python-dev` | The image is not built yet. `bobos environments get python-dev` shows the status and the end of the build log. |
| `bobos` exits with code 2 | The CLI cannot reach the server. Run `bobos status`, then `bobos up`. |

## Next steps

- `cli/README.md` has every command and option.
- `examples/README.md` explains the files of the `pr-reviewer` agent, and how to add an MCP server.
- `SPEC.md` says what Bob OS is meant to be.
