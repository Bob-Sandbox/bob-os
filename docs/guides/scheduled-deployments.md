# Scheduled deployments

A deployment runs an agent on a schedule. It is a saved session start (the agent, the environment, an optional repository and the first message) plus a cron schedule. Each time the schedule fires, Bob OS starts a new, ordinary session. You follow it, talk to it and get its result like any other session.

This guide schedules the `weekday-hello` example: the `hello` agent summarizes a repository every weekday at 9:00 in Chicago. You apply it, check when it fires, test it, watch its runs, and pause it. Every command and option is in the [CLI reference](../reference/cli.md#deployments).

Use a deployment for a task that repeats on a timetable, such as a nightly triage or a weekly report. For a task you give once, start a session with `bobos sessions start`; see [Run sessions](run-sessions.md).

## What you need

| Item | Check |
|---|---|
| A running Bob OS and the `bobos` CLI, logged in | `bobos status` |
| Your Bob API key stored in Bob OS, as [Secrets](secrets.md) shows. In a [project](projects-and-members.md) with several members, store your own: `bobos secrets set BOB_API_KEY --mine` | `bobos secrets list` shows `BOB_API_KEY` |
| The `hello` agent: `bobos apply examples/hello --yes` | `bobos agents list` shows `hello` |

Run the commands from the root of a checkout of the Bob OS repository (`git clone https://github.com/Bob-Sandbox/bob-os.git`), which holds the examples.

## Write the deployment file

A deployment is a Markdown file of its own, `deployments/<name>.md`, beside your agents and environments. The YAML header holds the fields. The Markdown body is the first message of each session.

This is `examples/scheduled/deployments/weekday-hello.md`:

```markdown
---
name: weekday-hello
description: Asks the hello agent for a short summary of a repository every weekday morning.
agent: hello
environment: default
repository: {url: https://github.com/octocat/Hello-World, push: "off"}
schedule: {cron: "0 9 * * 1-5", timezone: America/Chicago}
---

Read the README of the repository and summarize what the project is in three sentences.
```

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | The deployment's name in the project: 1 to 63 lowercase letters, digits and dashes, starting and ending with a letter or a digit. |
| `description` | no | A line for `deployments get` and the console. |
| `agent` | yes | An agent of the project. |
| `agent_version` | no | The agent version that each session runs. Without it, the deployment uses the version that is current when you apply it. |
| `environment` | no | The environment of each session. Default: `default`. |
| `repository` | no | `{url, ref, push}`, as `--repo`, `--ref` and `--push` of `bobos sessions start`. `url` is an HTTPS git URL without a user name or password. `push` is `branches` (default), `session`, `all` or `off`. A private repository needs a `GIT_TOKEN` secret of the owner or the project. |
| `schedule.cron` | yes, or `schedule: null` | Five fields: minute, hour, day of month, month, day of week. `0 9 * * 1-5` is 9:00 from Monday to Friday. At most 120 characters. `schedule: null` makes a deployment that only a run starts; see [Deployments without a schedule](#deployments-without-a-schedule). |
| `schedule.timezone` | no | An IANA time zone, such as `America/Chicago` or `Europe/Berlin`. Default: `UTC`. |
| `context` | no | Keys and values for each run, such as `{team: web, labels: [bug]}`. Each run adds them to the first message as a JSON block. At most 16 KB. |
| `memory_stores` | no | [Memory stores](memory.md) that each session attaches, at most 8: a list of `{store, access, instructions}`. `access` is `read_write` (default) or `read_only`. `instructions` (at most 4,096 characters) tells Bob how to use that store in these sessions. Each store must exist and not be archived when you apply. |
| The body | yes | The first message: the task. It must not be empty. Do not put a `message` key in the header. |

Any other key is refused. A schedule that never fires, such as `0 0 30 2 *` (30 February), is refused too:

```text
Error: deployment feb-30 (/home/dana/team/deployments/feb-30.md): schedule.cron '0 0 30 2 *' never fires
```

## Apply it

See the plan first. A dry run changes nothing:

```bash
bobos apply examples/scheduled --dry-run
```

```text
+ deployment weekday-hello (create)
```

Apply it:

```bash
bobos apply examples/scheduled --yes
```

```text
+ deployment weekday-hello (create)
Success: Created deployment weekday-hello (agent version 1)
```

The deployment is now `active` and fires at its next time. Without `--yes`, the CLI shows the plan and asks first. `bobos deployments apply <path>` does the same, but applies only deployment files.

The agent must exist before you apply its deployment. The dry run shows a missing agent as a warning, and the real apply fails:

```text
+ deployment nightly (create)
    warning: agent ghost does not exist yet; apply it first or in the same apply
Error: deployment nightly (/home/dana/team/deployments/nightly.md): Agent 'ghost' does not exist; apply it first
```

### Apply the agent and its deployments together

Keep the agent folder and a `deployments` folder side by side in one project folder:

```text
team/
├── hello/
│   └── agent.md
└── deployments/
    └── weekday-hello.md
```

`bobos apply team` applies the agent first, then the deployments. When the agent changes, the deployment moves to the new version in the same apply:

```text
~ agent hello (update: instructions)
~ deployment weekday-hello (update: agent_version)
Success: Updated agent hello version 2
Success: Updated deployment weekday-hello (agent version 2)
```

**A deployment stays on its agent version until you apply the deployment again.** `bobos apply team/hello` alone creates a new agent version, but the deployment keeps running the old one. A deployment with `agent_version` stays on that version, also when the same apply changes its agent.

## Check the next fire times

`deployments get` shows the deployment, its next five fire times and its message:

```bash
bobos deployments get weekday-hello
```

```text
Name:            weekday-hello
Description:     Asks the hello agent for a short summary of a repository every weekday morning.
State:           active
Paused because:
Agent:           hello version 1
Environment:     default
Repository:      https://github.com/octocat/Hello-World (push off)
Schedule:        0 9 * * 1-5 (America/Chicago)
Owner:           dana
Next runs:       2026-11-16T15:00:00Z, 2026-11-17T15:00:00Z, 2026-11-18T15:00:00Z, 2026-11-19T15:00:00Z,
                 2026-11-20T15:00:00Z

message:
Read the README of the repository and summarize what the project is in three sentences.
```

The fire times are in UTC: 15:00 UTC is 9:00 in Chicago in winter. `bobos deployments list` shows every deployment with its next run:

```text
  NAME            STATE    AGENT      SCHEDULE                        NEXT RUN   OWNER
 ──────────────────────────────────────────────────────────────────────────────────────
  weekday-hello   active   hello v1   0 9 * * 1-5 (America/Chicago)   in 8h      dana
```

## Test it with run now

Do not wait for the schedule. Start a session of the deployment at once:

```bash
bobos deployments run weekday-hello
```

```text
Success: Started session sesn_11a9e2d45aa645ee88569eef. Follow it with: bobos sessions connect sesn_11a9e2d45aa645ee88569eef
```

Run now uses the stored message and starts the session as the deployment's owner. It works also while the deployment is paused. When the session cannot start, the command prints the reason and exits with code 1.

## Watch the runs and follow the session

Each firing writes a run. `deployments runs` lists them, newest first:

```bash
bobos deployments runs weekday-hello
```

A day after the test above, the list holds the test and the first scheduled run:

```text
  STARTED   TRIGGER    AGENT   SESSION                         ERROR
 ────────────────────────────────────────────────────────────────────
  2h ago    schedule   v1      sesn_d2c0fdad458049668d9dee4d
  1d ago    manual     v1      sesn_11a9e2d45aa645ee88569eef
```

`TRIGGER` is `schedule` for a firing and `manual` for run now. A run has a session or an error. A run says only whether the session started, not whether the agent did its work well. That is in the session:

```bash
bobos sessions connect sesn_d2c0fdad458049668d9dee4d
bobos sessions result sesn_d2c0fdad458049668d9dee4d
```

The sessions of a deployment are ordinary sessions. They appear in `bobos sessions list`, with the first line of the message as the title and the owner in the column `BY`. See [Run sessions](run-sessions.md) for `connect`, the result and the patch.

## Approvals in scheduled sessions

An agent with `approval: ask` (the default) stops before an action that Bob (the agent) wants approved, and nobody is watching a scheduled session. The session waits `idle` with the reason `awaiting_approval` until the owner or an admin answers. `bobos sessions get <session-id>` shows the waiting approval:

```text
State:        idle (awaiting_approval)
...
approval apr_035333641537a9cb: execute_command {"command":"echo approved"}
```

`bobos status` counts the sessions that await approval, and the console's Home page lists them with **Allow** and **Deny**. Answer as [Run sessions](run-sessions.md#approvals) shows. For a deployment that must finish without a person, give the agent `approval: auto`; see the [agent manifest](../reference/agent-manifest.md).

## Pause, unpause and archive

Pause stops the scheduled runs. A session that is running goes on:

```bash
bobos deployments pause weekday-hello
```

```text
Success: Paused deployment weekday-hello.
```

Unpause starts the schedule again at its next time. **Firings that fell due while the deployment was paused are not made up.**

```bash
bobos deployments unpause weekday-hello
```

```text
Success: Unpaused deployment weekday-hello. The next run is at 2026-11-16T15:00:00Z.
```

Archive stops the deployment for good:

```bash
bobos deployments archive weekday-hello
```

An archived deployment cannot be unpaused, run or applied again (`Deployment 'weekday-hello' is archived`), and its name stays taken. Its runs and their sessions stay readable. `bobos deployments list --all` shows archived deployments too.

## Who owns a deployment

The member who applies a deployment owns it. Each session of the deployment starts as the owner. It uses the owner's secrets (their member secrets first, then the project secrets) and the owner's Bob API key, and its cost counts for the owner in `bobos usage`. See [Secrets](secrets.md#project-secrets-and-member-secrets).

| Who | Can |
|---|---|
| Every member of the project | See the deployment, its runs and its sessions. Apply the file again, which makes them the owner: the plan shows `update: owner`. Check the plan before you apply someone else's deployment. |
| The owner and every admin | Pause, unpause, run now and archive. |
| Only the owner | Send messages to a session of the deployment, because its turns use the owner's Bob API key. |

Another member who tries to pause it gets:

```text
Error: Only the owner of deployment 'weekday-hello' or an admin can pause it
```

## When a run fails

A run fails when its session cannot start. Bob OS sends no notification: check `bobos deployments list` and `bobos deployments runs <name>`. The run shows the error, and `deployments run` prints it:

```text
Error: The run failed: No BOB_API_KEY secret is stored for dana or for project default. Run: bobos secrets set BOB_API_KEY --mine (your own key), or: bobos secrets set BOB_API_KEY (the key of the project) (missing_bob_api_key)
```

What happens next depends on the error:

| Error | Then |
|---|---|
| The agent or the environment is archived or gone (`agent_archived`, `environment_archived`, `not_found`), a memory store in `memory_stores` is archived or deleted (`store_archived`, `store_not_found`), the project is gone (`project_not_found`), or the owner's Bob OS key was revoked with `bobos keys revoke` (`owner_revoked`) | The deployment pauses itself, because the next firing would fail the same way. |
| Every other error, for example a missing `BOB_API_KEY` (`missing_bob_api_key`), an environment that is still building (`environment_not_ready`) or a full server (`too_many_sandboxes`) | Only this run fails. The schedule fires again at its next time. |

A deployment that paused itself shows the reason:

```text
  NAME            STATE                     AGENT      SCHEDULE                        NEXT RUN   OWNER
 ───────────────────────────────────────────────────────────────────────────────────────────────────────
  weekday-hello   paused (agent_archived)   hello v2   0 9 * * 1-5 (America/Chicago)              dana
```

Fix the cause, then unpause it. It stays paused until you do. For an archived agent, apply the agent and the deployment again (`bobos apply team --yes`). For a revoked owner key, a member with a working key applies the deployment again and becomes the owner.

## Time zones and daylight saving time

The schedule follows the wall clock of its time zone, so `0 9 * * 1-5` in `America/Chicago` is always 9:00 in Chicago, in summer and in winter. On the two days a year when the clocks change:

| Day | What happens | Example in `America/Chicago` |
|---|---|---|
| Clocks move forward | A time that does not exist fires at the next valid time. | `30 2 * * *` fires at 03:00. |
| Clocks move back | A time that occurs twice fires twice. | `30 1 * * *` fires at 01:30 CDT and again at 01:30 CST. |

To avoid both, schedule outside 01:00 to 03:00, or use `UTC`.

## Runs missed while the server was down

A firing that fell due while the server was stopped is not made up. When the server starts, the schedule continues at its next time, and the missed firing leaves no run. A firing that fell due while the server was running fires, even if it starts late, for example because the server was busy.

## Deployments without a schedule

A deployment with `schedule: null` never fires by itself. Only run now, or a run from a CI job, a bot or a script, starts it:

```markdown
---
name: hello-on-demand
agent: hello
repository: {url: https://github.com/octocat/Hello-World, push: "off"}
schedule: null
---

Read the README of the repository and summarize what the project is in three sentences.
```

Write `schedule: null` in full: a file without the key `schedule` is refused (`invalid_schedule`). `deployments list` and `deployments get` show `none` as the schedule, and the console shows **No schedule**; its form saves an empty cron as a deployment without a schedule, and keeps its time zone. Pause does not stop such a deployment, because run now works also while a deployment is paused. A new apply can add a cron or remove it.

Every deployment, with or without a schedule, can also take a run with input: a JSON object that Bob OS adds to the first message of that run's session:

```bash
bobos deployments run hello-on-demand --input '{"focus": "the license"}' --idempotency-key hello-test-1
```

[Start work from another system](integrations.md) explains the input, safe retries with an idempotency key, waiting for the outcome, and the bot's key.

## The console

The console's **Deployments** page lists the deployments with an **Enabled** switch that pauses and unpauses them, the schedule, the agent version and the next run. **Create deployment** opens a panel that creates a deployment from a form and shows its next runs as you type. **Edit** opens the same panel for an existing deployment. A deployment's page shows the schedule and the next runs in your browser's time, what each session gets (agent version, environment, repository, and the owner it runs as), the first message, and the runs with a link to each session. **Run now**, **Pause**, **Unpause** and **Archive** do what the commands do; they are turned off for a member who is not the owner or an admin. See [The console](console.md).

## Next steps

- [Run sessions](run-sessions.md): follow a session, answer approvals, get the result.
- [Start work from another system](integrations.md): start a deployment from a CI job, a bot or a script, with input.
- [Projects and members](projects-and-members.md): keys, roles and the cost of each member.
- [CLI reference](../reference/cli.md#deployments): every `deployments` command and option.
