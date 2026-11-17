---
name: schedule-bobos-agent
description: Runs Bob OS agents with deployments, on a schedule or on demand. Covers the deployments/<name>.md file (agent, agent_version, environment, repository, cron schedule and time zone or no schedule, context, memory_stores, and the Markdown body as the first message), bobos apply and the bobos deployments commands (apply, list, get, run with JSON input, an idempotency key, --retry and --wait, pause, unpause, archive, runs), upcoming fire times, the pinned agent version, the owner whose secrets each run uses, missed runs that are not made up, deployments that pause themselves after errors, [secret:NAME] marks, and the console's create and edit panel. Use it when the user mentions a Bob OS deployment, a schedule, a cron expression, a nightly, daily or weekly agent run, run now, a CI job or bot that starts a run, or a failed or paused run. Writing or changing the agent itself belongs to the build-bobos-agent skill. Following, approving and reading the sessions that a run starts belongs to the use-bobos skill.
license: MIT
compatibility: Requires the bobos CLI (Node.js 22 or later) and a Bob OS server that supports deployments.
metadata:
  author: Bob-Sandbox
allowed-tools: Bash(bobos:*) Bash(jq:*) Read Write Edit
---

# Schedule a Bob OS agent

A deployment is a saved session start (an agent version, an environment, an optional repository and a first message) plus a cron schedule, or no schedule. Each time the schedule fires, or a run command starts it, Bob OS starts a new, ordinary session. The session is followed, approved and read like any other session (use-bobos skill). The agent must already exist (build-bobos-agent skill).

## The model

- **One file per deployment:** `deployments/<name>.md`. The YAML header holds the fields; the Markdown body is the first message of each session.
- **A pinned agent version.** Without `agent_version`, the deployment takes the agent's current version at apply time, and moves only when the deployment is applied again. A new agent version alone does not change a deployment.
- **An owner.** The member who applies the deployment owns it. Each session starts as the owner, with the owner's Bob API key and secrets (member secrets first, then project secrets), and its cost counts for the owner. Applying someone else's deployment makes you the owner: the plan shows `update: owner`.
- **A run** is one firing (`trigger` `schedule`) or one run now (`trigger` `manual`). A run has a session or an error. Its `status` is `starting`, `started` or `failed`: it says only whether the session started, not whether the agent did the task well. A `failed` run started no turn and cost no Bob credits. `triggered_by` names the key that started a manual run.
- **Input.** A run can carry a JSON object as input. Bob OS adds it to the session's first message, after the body and the context, in a block that is labelled as data from outside. The body and the context stay the owner's text. See [Run with input](#run-with-input).
- **No catch-up.** Firings that fell due while the deployment was paused or the server was down are not made up.
- **Self-pausing.** A run that fails for a reason that the next firing would repeat pauses the deployment. Other failures fail only that run. See [references/runs-and-failures.md](references/runs-and-failures.md).
- **No notifications.** Nobody is told when a run fails or a session waits for approval. Check with `bobos deployments list` and `bobos deployments runs <name> --failed`.

## The file

```markdown
---
name: weekday-hello
description: Asks the hello agent for a short summary of a repository every weekday morning.
agent: hello
environment: default
repository: {url: https://github.com/octocat/Hello-World, push: "off"}
schedule: {cron: "0 9 * * 1-5", timezone: America/Chicago}
context: {audience: new contributors, sentences: 3}
---

Read the README of the repository and summarize what the project is in three sentences.
```

Start from [assets/deployment.md](assets/deployment.md). Every field and rule is in [references/deployment-file.md](references/deployment-file.md). The rules that are easy to get wrong:

- Required: `name`, `agent`, `schedule`, and a non-empty body. Do not put a `message` key in the header.
- `schedule` is `{cron, timezone}`, or `null` for a deployment without a schedule. Such a deployment never fires; only `bobos deployments run` (or the API) starts it. Write `schedule: null` in full: a file without the key `schedule` is refused (`invalid_schedule`).
- `schedule.cron` has five fields (minute, hour, day of month, month, day of week). `schedule.timezone` is an IANA name; the default is `UTC`. The schedule follows the wall clock of that zone.
- Quote the cron expression and `push: "off"`.
- `context` is a mapping that each run adds to the first message as a JSON block.
- `memory_stores` attaches memory stores to each session: a list of `{store, access, instructions}`. Each store must exist and not be archived when you apply. An archived or deleted store fails the run and pauses the deployment.
- The file must be in a folder named `deployments`, or have `schedule` in its header. Otherwise `bobos apply` reads it as an agent manifest.
- Write no secret values in the file. `bobos deployments get` shows any stored secret value as `[secret:NAME]`. Never copy that output back into a file: apply refuses text with a `[secret:NAME]` mark (`redacted_secret`).

## Workflow: create or change a deployment

**Output.** Read every `bobos` result as JSON: add `-o json`, or `--json <fields>` for top-level fields, and parse nested values with `jq`. Never read results with `-o wide` or `-o table`. Show the user a readable view, not JSON: a Markdown table for a list, a short key-value list for one object. The use-bobos skill has the full rules (see "Show results to the user").

Copy this checklist and track it:

```text
- [ ] 1. The agent exists and is not archived: bobos agents list
- [ ] 2. The owner's BOB_API_KEY (and GIT_TOKEN for a private repository) is in the vault
- [ ] 3. Write deployments/<name>.md
- [ ] 4. Dry run: bobos apply <path> --dry-run -o json; fix errors, read warnings
- [ ] 5. Show the plan to the user; apply: bobos apply <path> --yes
- [ ] 6. Check the fire times (none without a schedule): bobos deployments get <name> -o json
- [ ] 7. Test now (with the user's consent): bobos deployments run <name>
- [ ] 8. Wait for the session and read its result (use-bobos skill)
- [ ] 9. Check the runs: bobos deployments runs <name> -o json
```

**Dry run.** It changes nothing. A missing agent or environment is only a warning in the dry run, but the real apply then fails. Treat such a warning as an error unless the same apply creates that agent.

```bash
bobos apply deployments/weekday-hello.md --dry-run -o json | jq -c '.plan[] | {kind, name, action, warnings}'
```

```json
{"kind":"deployment","name":"weekday-hello","action":"create","warnings":[]}
```

**Apply.** `bobos apply` takes a single file, a `deployments` folder, or a project folder with the agent and its deployments; it applies memory stores, environments and agents before deployments. `bobos deployments apply <path>` applies only the deployment files at the path, with the same `--dry-run` and `--yes`.

```bash
bobos apply deployments/weekday-hello.md --yes
```

```text
Success: Created deployment weekday-hello (agent version 1)
```

**Fire times.** `bobos deployments get <name>` shows the state, the agent version, the schedule, the owner, the next five fire times and the message. The fire times are in UTC: `2026-11-16T15:00:00Z` is 9:00 in Chicago in winter. Convert them for the user. `bobos deployments list` shows `NEXT RUN` as a relative time.

**Run now.** `bobos deployments run <name>` starts a session at once with the stored message, as the owner. It works while the deployment is paused. It prints the session id, or the error and exit code 1. It starts a real session that costs Bob credits and may change the repository, so ask the user first.

## Run with input

`bobos deployments run <name>` can send a JSON object as input for one run, for example the issue that a bot works on, and wait for the outcome:

```bash
bobos deployments run implement-issue --input-file issue.json \
    --idempotency-key gh-acme/shop-9876543210 --retry 30m --wait --timeout 2h
```

| Option | Effect |
|---|---|
| `--input <json>`, `--input-file <path\|->` | The input: a JSON object, at most 64 KB. `-` reads standard input. Text that is not a JSON object is an error (exit code 1), before any call. |
| `--idempotency-key <key>` | The same key and the same input start at most one session. A second call gets the first run again. |
| `--retry <duration>` | When the run failed with `error.retryable: true` (for example `too_many_sandboxes`), sends the same call with the same key again, until the duration ends. |
| `--wait` | After the session started, waits until its turn ends, as `bobos sessions wait` does. |
| `--timeout <duration>` | With `--wait`: stop waiting after this long. |

A duration is a whole number with `s`, `m` or `h`: `30s`, `15m`, `2h`. A server from before run input refuses these options; the error says that the server needs a newer Bob OS. Without a terminal, the output is the run as JSON. With `--wait`, it is `{"run": <run>, "wait": <wait result>}`, or `{"run": <run>, "wait": null}` when the run did not start or the wait failed (the run still names the session).

| Exit code | Meaning |
|---|---|
| 0 | The session started. With `--wait`: the outcome is `completed`. |
| 1 | An error, or the run did not start a session. |
| 2 | Bob OS cannot be reached, or it answered with an HTTP 5xx error. |
| 3 | With `--wait`: the turn waits for an approval (`awaiting_approval`). A person must answer it. |
| 4 | With `--wait`: the turn ended another way: `failed`, `limit`, `interrupted`, `restarted`, `archived`, `idle`, or an outcome that the CLI does not know. |
| 5 | With `--wait`: the wait timed out. The turn still runs. |

The input rules, the replay cases, `--retry` and the rules for input from outside are in [references/runs-and-failures.md](references/runs-and-failures.md#run-with-input).

## Day-to-day commands

| Command | Does |
|---|---|
| `bobos deployments list` | Name, state, agent and version, schedule, next run, owner. `--all` includes archived ones. The schedule of a deployment without one is `none`. |
| `bobos deployments get <name>` | Details, next five fire times, message and context. |
| `bobos deployments runs <name>` | Runs, newest first, with session or error. `--failed` shows only runs that could not start a session. `--limit <n>` (default 50). |
| `bobos deployments runs <name> <run-id>` | One run: its status, its session or error, and the key that started it. |
| `bobos deployments run <name>` | Run now. With input, a key, retries and a wait: see [Run with input](#run-with-input). |
| `bobos deployments pause <name>` | Stops the scheduled runs. Running sessions go on. Run commands still work. |
| `bobos deployments unpause <name>` | Runs again from the next fire time. Missed firings are not made up. |
| `bobos deployments archive <name>` | Stops it for good. It cannot be unpaused, run or applied again, and its name stays taken. |

Pause, unpause, run now and archive need the owner or an admin. Only the owner can send messages to a deployment's sessions. Read the output as JSON: `-o json`, or `--json name,state,next_run_at` for some fields.

## When a run fails or a session waits

1. `bobos deployments list -o json | jq '.deployments[] | select(.paused_reason) | {name, state, paused_reason}'`: a deployment that paused itself has `paused_reason.type` `error`, with the code in `paused_reason.error.code`.
2. `bobos deployments runs <name> --failed -o json | jq '.runs[] | {id, scheduled_at, error}'`: each failed run has `error.code` and `error.message`. `error.retryable: true` marks an error that can pass by itself, such as a full server: the same run can be started again later.
3. Fix the cause (see [references/runs-and-failures.md](references/runs-and-failures.md)), then ask the user before `bobos deployments unpause <name>`. A self-paused deployment stays paused until then.
4. For a run that started, read its session: `bobos sessions result <session-id> -o json`.

An agent with `approval: ask` stops before actions that need approval, and nobody watches a scheduled session. The session waits `idle (awaiting_approval)` until the owner or an admin answers. `bobos status -o json | jq '.sessions.awaiting_approval'` counts the sessions that await approval. For a deployment that must finish alone, the agent needs `approval: auto` (build-bobos-agent skill); tell the user what that means.

## The console

The console's **Deployments** page lists deployments with an **Enabled** switch (pause and unpause), the schedule with its time zone offset, the agent version, the next run and the last change. A deployment without a schedule shows **No schedule**, and the panel saves an empty cron as a deployment without a schedule. **Create deployment** opens a panel: name, cron expression or a preset, agent, environment, first message, optional context (a JSON object), memory stores with their access, description and time zone. It shows the next three runs, or the server's reason why the deployment cannot apply. **Advanced configuration** holds the agent version (default: the latest), the repository, its branch and the push rule. **Edit** opens the same panel for the owner and admins; the name cannot change. Before saving, the panel lists the changes, and says when the person saving becomes the owner. **Create** and **Save** do what `bobos apply` does with the file. A console change does not update the user's file: tell them to copy it back if the file is in git.

## Safety rules

- Run a dry run and show the plan before every apply. Apply with `--yes` only after the user agrees. Look for `update: owner` in the plan: applying makes you the owner, and the runs then spend your Bob credits and use your secrets.
- Ask before `bobos deployments run <name>`: it starts a real, billed session at once.
- A `bobos deployments run` without `--idempotency-key` is not safe to repeat: each command starts a new session. The key that the CLI makes by itself covers only the retries inside one command. Give a run that you, a script or a CI job may send again an explicit `--idempotency-key`, and use the same key when you run the command again, for example after your tool timed out.
- Never put text from outside, such as an issue body, on a command line. Write it to a file and pass it with `--input-file`.
- A deployment that takes input from outside follows the rules in [references/runs-and-failures.md](references/runs-and-failures.md#input-from-outside): limits, push rule `session` or `off`, read-only memory stores, and no `GIT_TOKEN` in the agent's or the environment's `secrets`.
- Ask before `bobos deployments archive <name>`: it cannot be undone. Prefer `bobos deployments pause <name>` when the user only wants to stop it for a while. These commands run without a prompt.
- Never write a token or secret value into a deployment file. Never copy `[secret:NAME]` marks from `bobos deployments get` into a file.
- Never answer an approval of a scheduled session for the user.
