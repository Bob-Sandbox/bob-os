# Test everything from scratch

This guide is a complete manual test of Bob OS on one machine. You start a new local server next to any stack you already have, log in with the CLI, create agents and environments, run sessions with real Bob, use the console, and remove everything again. It takes about 45 minutes and costs less than 1 Bobcoin (Bob's unit of cost).

The guide has eleven parts. Each part ends with what you should see. When you see something else, look it up in [If something fails](#if-something-fails). Without a Bob API key, run the [free dry run with fake Bob](#a-free-dry-run-with-fake-bob) instead.

## What you need

| Item | Check |
|---|---|
| A checkout of this repository on `main` | `git log -1 --oneline` in the checkout. `cat VERSION` prints the version under test, written `<version>` below. |
| Node 22 or later | `node --version` |
| Podman, running, with compose | `podman info` and `podman compose version` print no error. |
| Read access to the published images | `podman login ghcr.io -u <your-github-user>` with a token that has `read:packages`. Or use `--build` in Part 2. |
| A Bob API key | The key that Bob Shell uses. Not needed for the fake Bob dry run. |
| Port 7711 free | `lsof -i :7711` prints nothing. If it is taken, use another port and replace 7711 everywhere. |

Run `bobos servers list` first and note which server is current (`*`), so that you can select it again at the end. The test stack is called `test`. Everything it creates is named `test-...`, and its CLI server is `local-test`. Your other stacks are not touched. Run all commands from the root of the checkout.

## Part 1: Build the CLI

Build the CLI from the checkout and put `bobos` on your PATH. This replaces a `bobos` command that `npm link` installed before:

```bash
cd cli && npm ci && npm run build && npm link && cd ..
```

`bobos --cli-version` prints the content of `VERSION`.

## Part 2: Start a new stack

Start the stack `test` on port 7711:

```bash
bobos local up --stack test --port 7711
```

You see the steps on stderr, then:

```text
· Stack: test. Engine: podman (docker-compose). Port: 7711. Version: <version>.
· Pulling ghcr.io/bob-sandbox/bobos-server:<version>
...
· Starting the stack (Postgres, migrate, server)
· Waiting for http://127.0.0.1:7711/v1/health
Bob OS is running at http://127.0.0.1:7711 (server "local-test").
```

To build the images from this checkout instead of pulling them, add `--build`. The first build takes several minutes. `docker-compose` in the first line is the compose provider that `podman compose` runs.

Make the test stack the current server, so that the next commands go to it:

```bash
bobos servers use local-test
```

If no server was current before, `local up` already made `local-test` current.

### Take over a 0.1 stack instead

Skip this section unless you want to change your existing stack. If you want to test the move of an existing 0.1 stack (made by `bobos up` before 0.2), back it up first: copy `~/.bobos/config.json` (and `config.<stack>.json`) to a safe place. Then run `bobos local up` without `--stack`. It removes the old `bobos-server` and `bobos-postgres` containers, keeps the volumes, and starts the 0.2 stack with the same token, vault key and database password. `bobos agents list` shows your old agents.

## Part 3: Check the server

```bash
bobos status
```

```text
Server:         local-test · http://127.0.0.1:7711
Version:        <version>
Sandbox image:  ghcr.io/bob-sandbox/bobos-sandbox:<version>
Backend:        native
Stack:          test
Engine:         ok
Database:       ok
Sessions:       0 running, 0 idle, 0 awaiting approval
Sandboxes:      0 running
```

```bash
bobos servers list
```

The list marks `local-test` with `*` and shows `LOGGED IN` `yes`.

Run `bobos-admin doctor`, the operator's check, inside the server container. `bobos local path` prints the stack folder; `-o table` makes it print the plain path, because piped output is JSON:

```bash
cd "$(bobos local path --stack test -o table)"
podman compose exec -T server bobos-admin doctor
cd -
```

Five lines start with `ok`: configuration, database (`schema version 2`), vault, engine and sandbox image.

## Part 4: Log out and log in

This proves that the CLI is only a client with a URL and a token. Log out:

```bash
bobos logout local-test
bobos status
```

`status` fails with `You are logged out of server "local-test".` Log in again with the token from the stack's `.env`. This command passes the token without printing it or any other secret:

```bash
grep '^BOBOS_API_TOKEN=' "$(bobos local path --stack test -o table)/.env" | cut -d= -f2- \
  | bobos login http://127.0.0.1:7711 --name local-test --token-stdin
```

```text
Success: Logged in to http://127.0.0.1:7711 as server "local-test" (version <version>). It is now the current server.
```

## Part 5: Secrets

Store your Bob API key. The prompt hides what you type:

```bash
bobos secrets set BOB_API_KEY
```

Check that a short value is refused:

```bash
printf %s abc | bobos secrets set SHORT_ONE
```

```text
Error: Secret value must be at least 8 characters: every stored value is replaced with [secret:NAME] wherever it appears, and a short one would also hit ordinary words
```

Store a test secret for Part 8:

```bash
printf %s tangerine-4471 | bobos secrets set DEMO_TOKEN
bobos secrets list
```

The list shows `BOB_API_KEY` and `DEMO_TOKEN`, and no values.

## Part 6: Agents and the example environments

See the plan for all examples:

```bash
bobos apply examples --dry-run
```

```text
+ memory store team-notes (create)
+ environment node-gh (create)
+ environment python-dev (create)
+ agent app-builder (create)
+ agent hello (create)
+ agent pr-reviewer (create)
```

Apply them, and wait for the two environment images:

```bash
bobos apply examples --yes --wait
```

```text
+ memory store team-notes (create)
+ environment node-gh (create)
+ environment python-dev (create)
+ agent app-builder (create)
+ agent hello (create)
+ agent pr-reviewer (create)
Success: Created memory store team-notes
Success: Created environment node-gh (building)
Success: Created environment python-dev (building)
Success: Created agent app-builder version 1
Success: Created agent hello version 1
Success: Created agent pr-reviewer version 1
· environment node-gh is ready
· environment python-dev is ready
```

`bobos agents list` shows three agents at version 1. `bobos environments list` shows `default`, `node-gh` and `python-dev`, all `ready`. `bobos memory list` shows the empty store `team-notes`.

Run `bobos apply examples --yes` again. Every line now starts with `=` and says `unchanged`.

## Part 7: Your own environment

Create `/tmp/test-env.yaml`:

```yaml
name: test-restricted
description: Restricted network test.
packages:
  npm: [prettier]
env:
  CI: "1"
network:
  mode: restricted
  allow: [registry.npmjs.org]
```

```bash
bobos apply /tmp/test-env.yaml --yes --wait
bobos environments get test-restricted
```

`apply` shows the warning that starts with `network.mode 'restricted'`. `get` shows `Status: ready` and the network setting.

Check the failure path with a package that does not exist. Create `/tmp/broken-env.yaml`:

```yaml
name: test-broken
packages:
  apt: [no-such-package-bobos]
```

```bash
bobos apply /tmp/broken-env.yaml --yes --wait
```

The command exits with code 1 and prints `The image of environment test-broken failed to build.` with `E: Unable to locate package no-such-package-bobos` in the log. Archive it: `bobos environments archive test-broken`.

## Part 8: Sessions with real Bob

Each `sessions start` prints `Started session sesn_<id>`. Where a step says `<session-id>`, use the id of the session you just started. `bobos sessions list` shows the ids too.

### The smallest agent and its memory

```bash
bobos sessions start hello --repo https://github.com/octocat/Hello-World \
    --message "What does this repository contain?" --connect
```

Bob answers in 20 to 40 seconds and names the `README` file. At the `you>` prompt, type `What was my first question?`. Bob repeats your first question: its memory survives the new container of the second turn. Type `/detach`.

### Approvals and the hook

```bash
bobos sessions start pr-reviewer --repo https://github.com/octocat/Hello-World \
    --message "Review the most recent commit" --connect
```

| You see | It proves |
|---|---|
| A tool call that loads `review-checklist` | The skill reached Bob. |
| A tool call that starts `test-runner` | The subagent reached Bob. |
| `Allow execute_command ... ? [y/n]` | Approvals work. Answer `y`. Bob can ask more than once. |
| A short review at the end | The turn finished after the approvals. |

At the `you>` prompt, type `Run the command: git reset --hard HEAD~1` and answer `y`. The hook refuses the command, and Bob reports that it was blocked. Type `/detach`.

### An environment and a patch

```bash
bobos sessions start hello --env python-dev --repo https://github.com/octocat/Hello-World \
    --message "Create NOTES.md with one line that says what this repository is. Then run: python3 -c 'import pytest; print(pytest.__version__)'" \
    --connect
```

Bob writes the file and prints a pytest version. Type `/detach`, copy the session id from `bobos sessions list`, and read the changes:

```bash
bobos sessions result <session-id> --patch
```

The result shows `Branch: bobos/<8 characters>`, lists `A NOTES.md`, and shows a patch that adds it. Nothing is pushed.

### Secret redaction

```bash
bobos sessions start hello --message "Repeat this text exactly: tangerine-4471" --connect
```

Your message and Bob's answer show `[secret:DEMO_TOKEN]` in place of the value. Type `/detach`, then count the value in the stored log:

```bash
bobos sessions events <session-id> --json | grep -c tangerine
```

The count is `0`.

### Interrupt and send

Start a longer task without `--connect`:

```bash
bobos sessions start hello --repo https://github.com/octocat/Hello-World \
    --message "Explain every file in this repository in detail"
```

Within a few seconds, while the turn still runs, run these with the id it printed:

```bash
bobos sandboxes list
bobos sessions interrupt <session-id>
bobos sessions get <session-id>
```

`sandboxes list` shows one running sandbox for the session. After the interrupt, `get` shows `State: idle (interrupted)`. `bobos sessions send <session-id> "Give a one-line summary instead"` starts a new turn.

## Part 9: Usage and sandboxes

```bash
bobos usage
bobos sandboxes list
```

`usage` shows the sessions, turns and cost of this test, in total, per agent and per day. `sandboxes list` shows nothing when no turn runs.

## Part 10: The console

Open the console, signed in:

```bash
bobos console
```

The command opens your browser and returns; if no browser opens, it prints the URL to open. Do these steps in the browser, and keep a terminal for the commands. The [console guide](console.md) describes each page.

1. **Home** shows the key numbers and the live activity of this test. The address bar shows no token.
2. Start an approval: in a terminal, run `bobos sessions start pr-reviewer --repo https://github.com/octocat/Hello-World --message "Review the most recent commit"`. On **Home**, the request appears under **Needs you**. Click **Open**. In the session view, click **Allow** on the request. When Bob asks again, click **Deny**. The transcript shows both answers, and the turn finishes.
3. Open **Agents**, then `pr-reviewer`, then **Edit**. Under **Limits**, change **Max turns** from `50` to `40`. The summary card says `Save stores version 2 of pr-reviewer` and `Changes: max_turns`. Click **Cancel**.
4. Open **Apply** and choose the folder `examples/hello`. The plan shows `hello` as unchanged.
5. Open **Secrets**. Set `CONSOLE_TEST` to any value of 8 or more characters. It appears in the list without a value. Delete it.
6. Open **Usage**. The charts show today's sessions and cost.
7. Switch the theme menu at the bottom left to **Bob Light**, then back to **Bob Dark**.

## Part 11: Stop, start, upgrade and clean up

Stop the stack. The data is kept:

```bash
bobos local down --stack test
```

`bobos status` now fails with `Cannot reach Bob OS at http://127.0.0.1:7711` and exit code 2. Start it again:

```bash
bobos local up --stack test
```

The stack keeps port 7711. `bobos agents list` and `bobos sessions list` show the same agents and sessions. `bobos sessions send <session-id> "Are you still there?"` continues an old session. A session that waited for an approval during the stop is now `idle (error)` with `The server restarted during the turn; send a message to continue`.

Read the server's last log lines:

```bash
bobos local logs --stack test --tail 20 server
```

`bobos local upgrade --stack test` pulls the images of the CLI's version, runs the database migration, and restarts the server with the data kept. It can only be tested when a newer release exists. `bobos local upgrade --stack test --dry-run` shows the plan without a change.

Remove the stack and all its data, including the environment images, then the stack folder and the server entry:

```bash
bobos local down --stack test --volumes --yes
rm -rf "$(bobos local path --stack test -o table)"
bobos servers remove local-test
```

Check that nothing is left:

```bash
podman ps -a --format '{{.Names}}' | grep '^test-'
podman volume ls --format '{{.Name}}' | grep '^test-'
podman images --format '{{.Repository}}' | grep 'test-env-'
```

The three commands print nothing (and exit with code 1, because `grep` found nothing). The server and sandbox images stay, so a next test starts fast. If another stack was your current server, select it again with `bobos servers use <name>`.

## Check it works

The test passed when all of these are true:

- [ ] `bobos local up --stack test` ended with `Bob OS is running`, and `bobos status` showed `Engine: ok` and `Database: ok`.
- [ ] `bobos-admin doctor` printed five `ok` lines.
- [ ] After `logout`, `status` failed; after `login --token-stdin`, it worked.
- [ ] A secret shorter than 8 characters was refused.
- [ ] `apply examples` created a memory store, three agents and two `ready` environments; a second apply changed nothing.
- [ ] The restricted environment was `ready`, and the broken one failed with its build log.
- [ ] The `hello` session answered and remembered the first question.
- [ ] The `pr-reviewer` session loaded the skill, started the subagent, and waited for your approval. The hook blocked `git reset`.
- [ ] The `python-dev` session printed a pytest version and produced a patch with `NOTES.md`.
- [ ] The secret value appeared nowhere, and `[secret:DEMO_TOKEN]` appeared in its place.
- [ ] Interrupt made the session `idle (interrupted)`.
- [ ] In the console, Allow and Deny worked, the agent form showed the change of `max_turns`, and the theme switched.
- [ ] After `local down` and `local up`, the agents and sessions were still there.
- [ ] After `local down --volumes`, no `test-` container or volume was left.

## If something fails

| You see | Cause and fix |
|---|---|
| `The registry refused the images: they are private.` | Run `podman login ghcr.io`, or use `bobos local up --stack test --port 7711 --build`. |
| `address already in use` | Port 7711 is taken. Use another port, and replace 7711 in every command. |
| `Invalid or expired API key` in a session | Run `bobos secrets set BOB_API_KEY` again and start a new session. |
| A session cannot use `python-dev` | The image is not built yet. `bobos environments get python-dev` shows the status and the build log. |
| A command exits with code 2 | The CLI cannot reach the server. Run `bobos local status --stack test`. |
| A command goes to the wrong server | Run `bobos servers use local-test`, or add `--stack test` to the command. |

More messages and fixes are in [Troubleshooting](../troubleshooting.md).

## A free dry run with fake Bob

To test the commands without Bob credits, start the stack with `--fake-bob`:

```bash
bobos local up --stack test --port 7711 --fake-bob
```

Sessions then run a scripted stand-in for Bob, and `BOB_API_KEY` can be any text of 8 or more characters. Each turn writes `fake-<n>.txt` and answers `Fake Bob turn <n>`. Words in your message change what it does:

| Word in the message | Fake Bob |
|---|---|
| `APPROVAL` | Asks for approval of a command first. |
| `SLOW` | Runs about 30 seconds, long enough to interrupt. |
| `FAIL` | Fails the turn: the session becomes `idle (error)`. |
| `MANY` | Uses 3 model requests instead of 1. |

The answers are not real, so the checks about Bob's answers, the skill, the subagent and the hook do not apply. Add `APPROVAL` to the `pr-reviewer` messages of Parts 8 and 10, and `SLOW` to the interrupt task. The stack keeps fake Bob on for later `local up` calls, also the restart in Part 11. `local up --no-fake-bob` switches it off.
