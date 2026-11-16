# Runs, failures and ownership

Contents: states, runs, failure codes and self-pausing, missed firings, approvals in scheduled sessions, who can do what, archive.

## States

| State in `bobos deployments list` | Meaning |
|---|---|
| `active` | Fires on the schedule. |
| `paused` | Paused by a person. No scheduled runs; run now still works. |
| `paused (<code>)` | Paused itself after a failed run. `bobos deployments get <name>` shows the reason under `Paused because`. |
| `archived` | Stopped for good. The table shows it only with `--all`. |

As JSON (the default without a terminal), the list always includes archived deployments, with or without `--all`: filter on `state`. The state is `state`, and a self-pause has `paused_reason.type` `error` with `paused_reason.error.code` and `.message`. `next_run_at` is empty when the deployment is not active.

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

`--failed` shows only runs with an error. `--limit <n>` changes the number (default 50). As JSON, each run has `id`, `trigger`, `scheduled_at`, `agent_version`, `session_id`, `error` and `created_at`.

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
| Any other code | Only this run fails. | Read the message. |

A self-paused deployment stays paused until someone runs `bobos deployments unpause <name>`. Unpause continues at the next fire time.

## Missed firings

| Situation | Result |
|---|---|
| Fell due while the deployment was paused | Not made up. No run. |
| Fell due while the server was stopped | Not made up. No run. The schedule continues at its next time. |
| Fell due while the server was running but busy | Fires, possibly late. |

## Approvals in scheduled sessions

With `approval: ask`, a scheduled session that needs an approval waits `idle (awaiting_approval)` until the owner or an admin answers. Nothing reminds anyone. Find these sessions with `bobos status -o wide` (the count) and `bobos sessions list --state idle -o wide`, then `bobos sessions get <session-id>` for the request. Ask the user for each decision. For a deployment that must finish alone, the agent needs `approval: auto`, which lets Bob act without a person.

## Who can do what

| Who | Can |
|---|---|
| Every member of the project | See the deployment, its runs and its sessions. Apply the file again, which makes them the owner. |
| The owner and every admin | Pause, unpause, run now, archive, and edit in the console. |
| Only the owner | Send messages to a session of the deployment, because its turns use the owner's Bob API key. |

A refused action: `Only the owner of deployment '<name>' or an admin can pause it`.

## Archive

`bobos deployments archive <name>` stops the deployment for good. It cannot be unpaused, run or applied again (`Deployment '<name>' is archived`), and its name stays taken. Its runs and their sessions stay readable. There is no prompt: confirm with the user, and offer `bobos deployments pause <name>` instead when they only want a break.
