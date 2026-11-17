# The deployment file

Contents: where the file goes, fields, memory stores, cron expressions, time zones and daylight saving time, deployments without a schedule, context, the agent version, how apply finds deployments, errors.

## Where the file goes

A deployment is `deployments/<name>.md`, beside the agents and environments of a project folder:

```text
team/
├── hello/
│   └── agent.md
├── environments/
│   └── python-dev.yaml
└── deployments/
    └── weekday-hello.md
```

`bobos apply team` applies memory stores and environments first, then agents, then deployments. When the same apply changes an agent, each deployment of that agent without `agent_version` moves to the new version in the same apply:

```text
~ agent hello (update: instructions)
~ deployment weekday-hello (update: agent_version)
Success: Updated agent hello version 2
Success: Updated deployment weekday-hello (agent version 2)
```

## Fields

The YAML header holds the fields. Any other key is refused (`unknown deployment key`).

| Field | Required | Rules |
|---|---|---|
| `name` | yes | 1 to 63 lowercase letters, digits and dashes, starting and ending with a letter or digit. Unique in the project, also after archive. |
| `description` | no | A line for `bobos deployments get` and the console. |
| `agent` | yes | An agent of the project. It must exist and not be archived when you apply. |
| `agent_version` | no | A positive integer. Without it, the current version at apply time. |
| `environment` | no | Default `default`. It must exist when you apply, and be `ready` when a run starts. |
| `repository` | no | `{url, ref, push}`, as `--repo`, `--ref` and `--push` of `bobos sessions start`. `url` is an HTTPS git URL without a user name or password. `push` is `branches` (default), `session`, `all` or `off`. A private repository needs a `GIT_TOKEN` of the owner or the project. |
| `schedule.cron` | yes, or `schedule: null` | Five fields. At most 120 characters. `schedule: null` makes a deployment that only a run starts. See [Deployments without a schedule](#deployments-without-a-schedule). |
| `schedule.timezone` | no | An IANA time zone such as `America/Chicago` or `Europe/Berlin`. Default `UTC`. |
| `context` | no | A mapping, at most 16 KB as JSON. |
| `memory_stores` | no | A list of memory stores that each session attaches: `{store, access, instructions}`. See [Memory stores](#memory-stores). |
| The body | yes | The first message of each session. Not empty. |

There is no `message` key: the CLI refuses a header with one. Both flow style and block style YAML work:

```yaml
schedule:
  cron: "30 6 * * 1"
  timezone: Europe/Berlin
repository:
  url: https://github.com/octocat/Hello-World
  ref: main
  push: session
```

## Memory stores

`memory_stores` attaches memory stores to each session that the deployment starts, as `--memory` does for `bobos sessions start` (use-bobos skill, `references/memory.md`).

```yaml
memory_stores:
  - store: team-notes
    instructions: Read /repos/ first. Add one file per repository with its build and test commands.
  - store: style-guide
    access: read_only
```

| Key | Required | Rules |
|---|---|---|
| `store` | yes | The name of a memory store of the project. Each store at most once. |
| `access` | no | `read_write` (default) or `read_only`. |
| `instructions` | no | Text for Bob about this store in these sessions, at most 4,096 characters. Bob gets it in a rule, after the store's description. |

At most 8 stores. Any other key is refused. At apply time, each store must exist and not be archived. The dry run shows a missing or archived store only as a warning (`memory store <name> does not exist yet`, `memory store <name> is archived`), and the real apply fails, unless the same apply creates the store from `memory/<name>.yaml`. A changed list shows as `update: memory_stores` in the plan. A server with the `agno` sandbox backend refuses the key (`memory_unsupported`).

## Cron expressions

Five fields: minute, hour, day of month, month, day of week (0 or 7 is Sunday). Minute resolution.

| Expression | Fires |
|---|---|
| `0 9 * * 1-5` | 9:00, Monday to Friday |
| `0 2 * * *` | 2:00 every day |
| `30 6 * * 1` | 6:30 every Monday |
| `0 */4 * * *` | Every 4 hours, on the hour |
| `0 8 1 * *` | 8:00 on the first day of each month |

An expression that never fires, such as `0 0 30 2 *` (30 February), is refused: `schedule.cron '0 0 30 2 *' never fires`. Check every new expression with `bobos deployments get <name>` after apply: the next five fire times must match what the user wants.

## Time zones and daylight saving time

The schedule follows the wall clock of its time zone: `0 9 * * 1-5` in `America/Chicago` is 9:00 in Chicago in summer and in winter. `bobos deployments get` shows the fire times in UTC.

| Day | What happens | Example in `America/Chicago` |
|---|---|---|
| Clocks move forward | A time that does not exist fires at the next valid time. | `30 2 * * *` fires at 03:00. |
| Clocks move back | A time that occurs twice fires twice. | `30 1 * * *` fires at 01:30 CDT and again at 01:30 CST. |

To avoid both, schedule outside 01:00 to 03:00, or use `UTC`.

## Deployments without a schedule

A deployment with `schedule: null` never fires by itself. Only `bobos deployments run`, the console's **Run now**, or a call from a script, a CI job or a bot starts it:

```markdown
---
name: hello-on-demand
agent: hello
repository: {url: https://github.com/octocat/Hello-World, push: "off"}
schedule: null
---

Read the README of the repository and summarize what the project is in three sentences.
```

- Write `schedule: null` in full. A file without the key `schedule` is refused (`invalid_schedule`), and `bobos apply` needs the key to know that a file outside a `deployments` folder is a deployment.
- `bobos deployments list` and `bobos deployments get` show `none` as the schedule. As JSON, `schedule` is `{"cron": null, "timezone": "UTC"}` (or the time zone that the file gave), `next_run_at` is `null` and `upcoming_runs_at` is empty.
- A new apply can add a cron or remove it. The plan shows `update: schedule`.
- Pause, unpause, run and archive work as for any deployment. Pause does not stop it: a run works also while a deployment is paused.

## Context

`context` is a set of keys and values for each run, such as `{team: web, labels: [bug]}`. Each run adds it after the body as a fenced JSON block under the line `Context for this run (from deployment <name>):`. Use it for values that change more often than the task: a team name, labels, a date range. `bobos deployments get` shows it.

## The agent version

| File | Version that each run uses |
|---|---|
| No `agent_version` | The agent's current version when the deployment was last applied. Applying the deployment again moves it to the newest version. |
| `agent_version: 3` | Version 3, also when the same apply changes the agent. |

`bobos apply hello` alone makes a new agent version, but the deployment keeps the old one until the deployment is applied again. Tell the user this after an agent change.

## How apply finds deployments

| Path given to `bobos apply` | Read as |
|---|---|
| A `.md` file in a folder named `deployments` | A deployment |
| A `.md` file whose header has `schedule` (also `schedule: null`) | A deployment |
| Any other `.md` file | An agent manifest |
| A project folder | `memory/*.yaml`, `environments/*.yaml`, `agents/<name>/agent.md`, `<name>/agent.md`, then `deployments/*.md` |

`bobos deployments apply <path>` takes a deployment file, or a folder with deployment files in it or in its `deployments` folder, and applies only those.

## Errors

| Message | Fix |
|---|---|
| `has a "message" in its YAML header` | Move the message to the body. |
| `unknown deployment key: '<key>'` | Remove the key. |
| `unknown schedule key: '<key>' (allowed: cron, timezone)` | Remove the key. |
| `schedule is required: {cron, timezone}` | Add `schedule`: a cron, or `schedule: null` for a deployment without a schedule. A server from before deployments without a schedule gives this error for `schedule: null` too: it needs a newer Bob OS. |
| `schedule.cron must be a five-field cron expression` | Fix the expression. |
| `schedule.cron '<cron>' never fires` | Choose a date that exists. |
| `schedule.timezone must be an IANA time zone` | Use a name such as `UTC` or `America/Chicago`. |
| `message is required: the Markdown body of the deployment file` | Write the body. |
| `context must be a JSON object` / `context must be at most 16 KB as JSON` | Use a mapping; make it smaller. |
| `agent_version must be a positive integer` | Fix the number. |
| `repository.url must be an HTTPS git URL without credentials in it` | Use `https://` and no user name or password. |
| `repository.push must be one of branches, session, all, off` | Quote `"off"`. |
| `Agent '<name>' does not exist; apply it first` | Apply the agent first, or in the same apply. |
| `Agent '<name>' is archived; apply it again first` | Apply the agent. |
| `Environment '<name>' does not exist; apply it first` | Apply the environment first. |
| `Memory store '<name>' not found` | Apply `memory/<name>.yaml` first, or in the same apply. |
| `Memory store '<name>' is archived; it cannot be attached` | Remove the store from `memory_stores`, or use another store. An archived store cannot come back. |
| `"memory_stores" in <file> ...` (`must be a list`, `has <n> stores; the limit is 8`, `has an unknown key`, `names the store "<name>" twice`) | Fix the `memory_stores` list. |
| `Deployment '<name>' is archived; an archived deployment cannot change` | Use a new name. |
| `The <field> contains a hidden secret ([secret:NAME])` | Retype the text without the mark. |
| `Only the owner of deployment '<name>' or an admin can <action> it` | Ask the owner or an admin. |
