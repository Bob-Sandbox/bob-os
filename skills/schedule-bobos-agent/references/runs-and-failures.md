# Runs, failures and ownership

Contents: states, runs, failure codes and self-pausing, run with input, safe retries, input from outside, missed firings, approvals in scheduled sessions, who can do what, archive.

## States

| State in `bobos deployments list` | Meaning |
|---|---|
| `active` | Fires on the schedule. A deployment without a schedule is `active` too, but never fires: only run commands start it. |
| `paused` | Paused by a person. No scheduled runs; run now still works. |
| `paused (<code>)` | Paused itself after a failed run. `bobos deployments get <name>` shows the reason under `Paused because`. |
| `archived` | Stopped for good. The table shows it only with `--all`. |

As JSON (the default without a terminal), the list always includes archived deployments, with or without `--all`: filter on `state`. The state is `state`, and a self-pause has `paused_reason.type` `error` with `paused_reason.error.code` and `.message`. `next_run_at` is empty when the deployment is not active or has no schedule. A deployment without a schedule has `schedule.cron` `null`.

Pause stops only the firings. A run command works in every state except `archived`, so pause does not stop a deployment without a schedule, or a script that runs one. To stop those, the owner or an admin archives the deployment, or an admin revokes the key that calls it.

## Runs

`bobos deployments runs <name>` lists the runs, newest first:

```text
  STARTED   TRIGGER    AGENT   SESSION                         ERROR
  2h ago    schedule   v1      sesn_d2c0fdad458049668d9dee4d
  1d ago    manual     v1      sesn_11a9e2d45aa645ee88569eef
```

| Column | Meaning |
|---|---|
| `TRIGGER` | `schedule` for a firing, `manual` for run now. |
| `AGENT` | The agent version that the run used. |
| `SESSION` | The session that the run started. `starting` while it starts. |
| `ERROR` | `<code>: <message>` when the session could not start. |

`--failed` shows only runs with an error. `--limit <n>` changes the number (default 50). As JSON, each run has `id`, `deployment`, `trigger`, `scheduled_at`, `agent_version`, `session_id`, `error`, `created_at`, `status` and `triggered_by`.

| Field | Meaning |
|---|---|
| `status` | `starting` (no session and no error yet), `started` (`session_id` is set) or `failed` (`error` is set, and no session started). It says only whether a session started. The outcome of the work is on the session: `bobos sessions wait <session-id>` (use-bobos skill). |
| `triggered_by` | `{id, name}` of the key that started a manual run. `null` for a scheduled run, and for runs from before this field. |
| `error.retryable` | `true` when the same call can pass later, `false` when the cause needs a fix. See [Failure codes](#failure-codes-and-self-pausing). |

`bobos deployments runs <name> <run-id>` shows one run: its status, trigger, agent version, session or error, the key that started it (`Started by`) and when. The run id is `id` in the JSON of `bobos deployments run` and of the list, for example `bobos deployments runs <name> --json id,status,session_id`.

The sessions of a deployment are ordinary sessions. They appear in `bobos sessions list`, with the first line of the message as the title and the owner in the `BY` column. Read them with `bobos sessions result <session-id>`.

## Failure codes and self-pausing

A run fails when its session cannot start. `bobos deployments run <name>` prints the error and exits with code 1:

```text
Error: The run failed: No BOB_API_KEY secret is stored for dana or for project default. Run: bobos secrets set BOB_API_KEY --mine (your own key), or: bobos secrets set BOB_API_KEY (the key of the project) (missing_bob_api_key)
```

| Code | Then | Fix |
|---|---|---|
| `agent_archived` | The deployment pauses itself. | Apply the agent and the deployment again, for example `bobos apply team --yes`. Then unpause. |
| `environment_archived` | Pauses itself. | Apply the environment again, or change `environment` and apply the deployment. Then unpause. |
| `not_found` | Pauses itself. | The agent, its version or the environment is gone. Fix the file and apply it. Then unpause. |
| `project_not_found` | Pauses itself. | The project is archived. Ask the operator. |
| `owner_revoked` | Pauses itself. | The owner's key was revoked. A member with a working key applies the deployment again and becomes the owner. Then unpause. |
| `store_archived`, `store_not_found` | Pauses itself. | A memory store in `memory_stores` was archived or deleted. Remove it from the file, or point to another store, and apply the deployment. Then unpause. |
| `missing_bob_api_key` | Only this run fails. | The owner stores `BOB_API_KEY` (`bobos secrets set BOB_API_KEY --mine`), or an admin stores a project key. |
| `environment_not_ready` | Only this run fails. | The environment is building or failed. `bobos environments get <name>`. |
| `too_many_sandboxes` | Only this run fails. | The server was full. Usually no action; move the schedule if it repeats. |
| `run_interrupted`, `internal_error` | Only this run fails. | No session started: the server stopped or failed during the start. Run it again later. If it repeats, ask the operator to read the server log. |
| Any other code | Only this run fails. | Read the message. |

A self-paused deployment stays paused until someone runs `bobos deployments unpause <name>`. Unpause continues at the next fire time.

As JSON, each run error has `retryable`. It is `true` for `too_many_sandboxes`, `environment_not_ready`, `run_interrupted` and `internal_error`: the same call can pass later, so send it again after a pause, or use `--retry`. It is `false` for every other code: fix the cause first. After the fix, the same idempotency key works again, because a failed run releases its key.

## Run with input

`bobos deployments run <name>` has six options for a run from a script, a CI job or a bot. With any of them, the CLI uses the run call that takes input and a key, always with a key. Without all of them, it uses the old run call, as before.

| Option | Effect |
|---|---|
| `--input <json>` | A JSON object for this run. Text that is not a JSON object is an error (exit code 1), before any call. |
| `--input-file <path\|->` | Reads the input from a file, or from standard input with `-`. The same rules as `--input`. Use it for text from outside, such as an issue, so that the text is never on a command line. Use `--input` or `--input-file`, not both. |
| `--idempotency-key <key>` | The same key and the same input start at most one session. 1 to 255 characters of letters, digits and `._:/#@+=-`. Without this option, the CLI makes a key `cli-<uuid>` and uses it for every try of this one command. |
| `--retry <duration>` | When the run failed with `error.retryable: true`, sends the same call with the same key and input again: after 15 seconds, then after twice the pause, up to 5 minutes, while the next try starts within the duration. Then it exits 1 with the last run. A run that failed for another reason is not sent again. |
| `--wait` | After the session started, waits as `bobos sessions wait` does. The exit code follows the outcome: see the exit codes in [SKILL.md](../SKILL.md#run-with-input). |
| `--timeout <duration>` | With `--wait`: stop waiting after this long (exit code 5). Needs `--wait`. |

**The input** is at most 64 KB as compact JSON and at most 16 levels deep. Bob OS never cuts it: a larger input fails with `input_too_large`. The session's first message is the deployment's body, then the context block (when the deployment has a context), then the input block: a line that starts with `Input for this run (from <role> <name>)`, such as `(from member github-bot)`, then the input as a `json` code block. The run does not store the input; the session's first message holds it.

**A `starting` run** (a key that came back while its first call still starts the session) is read again every 2 seconds until it is `started` or `failed`, for at most 3 minutes. A run that still reads `starting` then gives exit code 1, and the CLI names the command that shows it: `bobos deployments runs <name> <run-id>`. The run call itself can take more than 30 seconds; the CLI waits for its answer.

## Safe retries

| Call | Answer |
|---|---|
| A new key | A new run. |
| The same key and input; the first run started | That run again (a replay). No second session. |
| The same key and input; the first call still starts its session | That run, `starting`. The CLI reads it until it is `started` or `failed`. |
| The same key and input; the first run failed | A new run. A failed run releases its key. |
| The same key with another input | Refused: `idempotency_key_reused`. Do not retry it: make a new key for the new input. |

A key counts per deployment and per caller key, and it never expires. Choose a key that stays the same for the retries of one event and changes for each new event, such as `gh-<repository>-<CI run id>` or `airflow-<run id>`.

**The CLI's own key covers one command only.** `--retry` and the CLI's automatic retries reuse it. A second `bobos deployments run` makes a new key and starts a second, billed session. Before you run the command again, for example after your tool timed out: with an explicit `--idempotency-key`, pass the same key; without one, look first for a run that already started (`bobos deployments runs <name>`), and use its session instead of starting a new one. A plain `bobos deployments run <name>` without options is never safe to repeat.

The CLI tries the keyed run call, the run read, the wait and `bobos sessions result` again by itself after a lost connection or a `429`, `502`, `503` or `504`: at most 4 more tries. A `500` is never tried again.

## Input from outside

A deployment that takes text from outside (an issue, a ticket, an alert) follows these rules:

- The agent sets `limits` (`max_turns`, `max_cost`). Limits are the only cap on the cost of one session.
- The repository's push rule is `session` (or `off`). With `session`, Bob pushes only its own branch and can open a pull request from it.
- Memory stores are attached `read_only`, so that injected text cannot persist into later runs.
- Neither the agent nor the environment names `GIT_TOKEN` in its `secrets`. Then only the git proxy holds it.
- The agent's instructions treat the input block as data. The label is not a control: the limits and the push rule are the controls.

These rules do not protect the owner's Bob API key: it is in every sandbox, and injected text can make Bob send it out. So a bot uses a member key of its own, in a project of its own, and stores its own `BOB_API_KEY` with a low budget. Only the bot key applies the deployment: a person who applies it again becomes the owner, and the bot's runs then fail with `forbidden`.

## Missed firings

| Situation | Result |
|---|---|
| Fell due while the deployment was paused | Not made up. No run. |
| Fell due while the server was stopped | Not made up. No run. The schedule continues at its next time. |
| Fell due while the server was running but busy | Fires, possibly late. |

## Approvals in scheduled sessions

With `approval: ask`, a scheduled session that needs an approval waits `idle (awaiting_approval)` until the owner or an admin answers. Nothing reminds anyone. Find these sessions with `bobos status -o json` (`sessions.awaiting_approval` is the count) and `bobos sessions list --state idle -o json | jq '.sessions[] | select(.reason == "awaiting_approval") | {id, agent, pending_approvals}'`, then `bobos sessions get <session-id> --json pending_approvals` for the request. `bobos sessions wait <session-id>` and `bobos deployments run --wait` exit with code 3 for such a session. Ask the user for each decision. For a deployment that must finish alone, the agent needs `approval: auto`, which lets Bob act without a person.

## Who can do what

| Who | Can |
|---|---|
| Every member of the project | See the deployment, its runs and its sessions. Apply the file again, which makes them the owner. |
| The owner and every admin | Pause, unpause, run now (with or without input), archive, and edit in the console. |
| Only the owner | Send messages to a session of the deployment, because its turns use the owner's Bob API key. |

A refused action: `Only the owner of deployment '<name>' or an admin can pause it`.

## Archive

`bobos deployments archive <name>` stops the deployment for good. It cannot be unpaused, run or applied again (`Deployment '<name>' is archived`), and its name stays taken. Its runs and their sessions stay readable. There is no prompt: confirm with the user, and offer `bobos deployments pause <name>` instead when they only want a break.
