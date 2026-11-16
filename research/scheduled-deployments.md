# Scheduled tasks for Bob agents: how Claude Managed Agents does it

Research for a new feature: run a Bob agent on a schedule. Written 2026-11-15.

Sources:
- Claude Managed Agents docs, "Scheduled deployments" (platform.claude.com/docs/en/managed-agents/scheduled-deployments), fetched 2026-11-15. The fetch returned excerpts, not the full page.
- The Managed Agents webhooks reference (`deployment.*` and `deployment_run.*` events), and the `ant apply` file layout.
- The AgentOS scheduler in agno 3.2.0 (`agno/scheduler/`, `agno/os/routers/schedules/`). This is the version the Bob OS server installs.
- The Bob OS server code (`server/src/bobos_server/`), `SPEC.md` and `ARCHITECTURE.md`.

`research/claude-managed-agents.md` already lists deployments in its resource table. This note goes deeper on that one resource.

## Recommendation

Copy the Managed Agents design closely. Add one new resource, the **deployment**: a saved session start (agent, environment, repository, first message, limits) plus a cron schedule. Each time the schedule fires, Bob OS starts a new, ordinary session, and writes a **deployment run** record that links the firing to that session or to the error that stopped it.

For the engine, reuse the AgentOS scheduler's poller and database tables, and write a small Bob OS executor. The executor starts the session in-process through `SessionStore.create`. Do not use the stock AgentOS executor. It calls HTTP endpoints, and for Bob OS's `/v1/sessions` it records no session ID (details in "What AgentOS already gives us").

Adam decided on 2026-11-15: a schedule is a separate deployment file, not part of the agent folder, and the feature is in the MVP.

## How Claude Managed Agents does it

### The resource

A deployment bundles everything that one session needs, plus a schedule:

| Field | Meaning |
|---|---|
| `name` | A display name. |
| `agent` | The agent ID. The deployment pins the agent version that is current when the deployment is created or updated. |
| `environment_id` | The environment that each session runs in. |
| `initial_events` | At least one starting event: a `user.message` or a `user.define_outcome` (a goal with a rubric that a grader checks). A `system.message` is also allowed here. |
| `schedule` | `{type: "cron", expression, timezone}`. Standard five-field POSIX cron and an IANA timezone. The smallest step is one minute. |
| `budget` (optional) | A dollar cap. The cap applies to **each run** separately, not to all runs together. |
| Resources (optional) | Files, GitHub repositories, memory stores and vaults, as on a session. |

A deployment ID has the prefix `depl_`. The response shows `schedule.upcoming_runs_at`, the next fire times. The user can see that the cron expression means what they think it means.

In the `ant apply` file layout, a deployment is one Markdown file: YAML frontmatter holds the fields, and the Markdown body is the message that starts each run. It refers to the agent and the environment by file path.

```markdown
---
name: Weekly compliance scan
agent: ../agents/scanner.md
environment_id: ../environments/cloud.yaml
schedule:
  type: cron
  expression: "0 20 * * 5"
  timezone: America/New_York
---

Run the weekly compliance scan.
```

### Timing

- **Jitter.** A run starts up to 15% of the interval after its listed time (at least 5 seconds, at most 9 minutes). An hourly deployment can start 9 minutes late.
- **Daylight saving time.** Matching uses wall-clock time. On a spring-forward day, a time that does not exist (for example 2 AM) does not fire. On a fall-back day, a time that occurs twice fires twice.
- **No backfill.** After a pause, the schedule resumes at the next occurrence. Missed runs are not made up.
- **Limit.** 1,000 scheduled deployments per organization.

### Deployment runs

Every attempt to fire writes a deployment run (prefix `drun_`), whether it succeeds or fails:

```json
{
  "id": "drun_01abc124",
  "deployment_id": "depl_01xyz",
  "trigger_context": { "type": "schedule", "scheduled_at": "2026-05-09T00:00:00Z" },
  "session_id": null,
  "error": { "type": "environment_archived_error", "message": "environment `env_01abc` is archived" },
  "agent": { "type": "agent", "id": "agent_01ghi789", "version": 3 },
  "created_at": "2026-05-09T00:00:01Z"
}
```

- A successful run has a `session_id`. From there the user follows the session as usual.
- A failed run has an `error`. The documented types include `environment_archived_error`, `agent_archived_error`, `vault_not_found`, `session_rate_limited_error` and `service_unavailable`.
- The run list can be filtered to failures only (`has_error=true`).
- The run records **whether the session started**, not whether the agent's work succeeded. The work's result is in the session.

### Lifecycle

| Action | Effect |
|---|---|
| **Pause** | Stops scheduled firings. Running sessions continue. Manual runs still work. Sets `paused_reason: {type: "manual"}`. |
| **Unpause** | Resumes at the next occurrence. No backfill. |
| **Manual run** | `POST /v1/deployments/{id}/run` starts a session now, with `trigger_context.type: "manual"`. It is meant for testing before the first scheduled run, and it works while the deployment is paused. |
| **Archive** | Final. The schedule stops and the deployment cannot be changed again. |

### Failure behavior

- **Rate limit when a session starts:** the run is recorded as failed and is not retried. The schedule tries again at the next occurrence. The deployment is not paused.
- **Error that the next firing cannot fix** (archived environment, missing vault, archived subagent): the run is recorded as failed and the deployment **pauses itself**. `paused_reason.error.type` repeats the run's error type. The user fixes the cause, then unpauses.
- **Agent archived:** the deployment is archived in the same operation. **Agent deleted:** the next firing archives the deployment. No run is recorded in either case.
- A deployment keeps its pinned agent version. To move it to a newer version, the user updates the deployment with the same agent ID.

### Notifications

Webhooks report each lifecycle change (`deployment.created`, `updated`, `paused`, `unpaused`, `archived`, `deleted`) and each scheduled run (`deployment_run.started`, `succeeded`, `failed`). Manual runs send no `deployment_run.*` events.

### Approvals

No client is connected when a run fires. If the agent asks for approval, the session waits until something answers. Managed Agents expects the answer to come from a webhook handler on the `session.status_idled` event. Without one, the session waits forever.

### What the docs show

The docs describe two ways to fire a deployment: the cron schedule and the manual run. The fetched page showed no event triggers (for example "on push" or "on a new issue"). The fetch returned excerpts only, so this is what the docs show, not proof that nothing else exists.

## What AgentOS already gives us

Bob OS runs on AgentOS (agno 3.2.0). That version has a cron scheduler, and Bob OS does not turn it on yet (`AgentOS(scheduler=False)` is the default).

What it has:
- Tables for schedules and schedule runs in the Postgres database that Bob OS already uses. The Postgres adapter has `claim_due_schedule`.
- A poller that claims due schedules with a worker lock, so one schedule cannot fire twice at the same time, and a limit on concurrent runs (`max_concurrent`, default 10).
- Cron parsing, timezone checks and next-run calculation (`croniter` and `pytz`).
- Enable and disable (the equivalent of pause), manual trigger, retries (`max_retries`, `retry_delay_seconds`), a timeout, and a run history.

Why the stock executor does not fit Bob OS:
- **No link to the session.** The executor treats only `/agents|teams|workflows/{id}/runs` as a run (`RUN_ENDPOINT_RE`). A Bob OS session starts at `POST /v1/sessions`. For any other endpoint the executor sends a plain request and records `session_id: None`. The link from a run to its session is the most useful part of a deployment run, and this loses it.
- **The wrong identity.** The executor authenticates with one `internal_service_token` for the whole server. A Bob OS session belongs to a project and to the member who started it: the turns use that member's `BOB_API_KEY` and `GIT_TOKEN` (ARCHITECTURE.md 13.4), and the cost is booked to that member.

The poller calls `executor.execute(schedule, db)` and does not care which class the executor is. So Bob OS can keep the poller, the lock and the tables, and give it its own executor that:
1. Loads the deployment and its owner (project and member).
2. Calls `SessionStore.create(identity_of_owner, body)` in-process, with the stored agent, pinned version, environment, repository and message. One `POST /v1/sessions` body already carries all of these.
3. Writes the run record with the session ID, or with the error.
4. Pauses the deployment on an error that the next firing cannot fix.

Not yet checked: whether the AgentOS schedule tables can hold the Bob OS fields (project, owner, pinned version, repository) through `payload` and `user_id`, or whether Bob OS needs its own `deployments` table and uses only the agno cron and lock code. This is an implementation choice and does not change the design.

## How it maps onto Bob OS

| Managed Agents | Bob OS |
|---|---|
| Deployment (`depl_`) | A deployment in a project, stored in Postgres beside sessions. |
| `agent` pinned to a version | The same. `sessions.create` already takes `agent_version`. |
| `environment_id` | The environment name. |
| GitHub repository resource | `repository: {url, ref, push}`, the same object a session takes. |
| `initial_events` (`user.message`) | `message`. In the deployment file, the Markdown body. |
| `user.define_outcome` | No equivalent. Bob OS has no grader. Leave it out. |
| Vaults on the deployment | No change needed. A turn already gets project secrets and the owner's member secrets. |
| `budget` per run | The limits in the agent manifest already apply to each session. A per-deployment override can wait. |
| Deployment run (`drun_`) | A run record: deployment, trigger (schedule or manual), scheduled time, session ID or error, agent version. |
| Pause, unpause, run, archive | The same four actions. |
| Webhooks | Bob OS has no webhooks. The console and `bobos deployments runs` show the history. Webhooks can come later. |
| `ant apply` deployment file | `deployments/<name>.md`, applied with `bobos deployments apply` (or by the existing apply command). |

The CLI follows the rules that the other `bobos` commands follow:

```
bobos deployments apply deployments/nightly-triage.md
bobos deployments list
bobos deployments get nightly-triage          # shows the next fire times
bobos deployments run nightly-triage          # a manual run, for testing
bobos deployments pause|unpause|archive nightly-triage
bobos deployments runs nightly-triage [--failed]
```

## Design points for Bob OS

1. **Whose run is it?** A scheduled session needs a member as its starter, for secrets and for cost. Recommendation: the member who created the deployment owns it. If that member's key is revoked or the member leaves the project, the next firing fails and the deployment pauses itself, with a clear error.
2. **Approvals with nobody there.** Under `approval: ask`, a scheduled session stops and waits for a person. Managed Agents lets it wait. Recommendation: allow it, and make it visible. The session shows as idle and waiting for approval in the console and in `bobos sessions list`, and the user answers it the normal way. Many scheduled agents will use `auto`.
3. **Pin the agent version.** The same rule as Managed Agents. Applying the deployment file again moves it to the latest agent version.
4. **One host, limited sandboxes.** Bob OS runs on one host. Each run starts a sandbox. The poller's `max_concurrent` is the first limit. Managed Agents does not document what happens when a run is still going at the next firing: it simply starts another session. Bob OS should do the same at first, and count deployments toward the existing sandbox limits.
5. **Downtime.** If the server is down at a fire time, that run is missed. No backfill, as in Managed Agents.
6. **Jitter.** Not needed on one host. Leave it out.
7. **The time zone and daylight saving time.** Use an IANA zone and the wall clock, as Managed Agents does. One difference, found in the implementation: the AgentOS cron code (croniter) does not skip a time that does not exist on a spring-forward day. It fires at the next valid time (02:30 fires at 03:00). Bob OS keeps this behavior. A time that occurs twice on a fall-back day fires twice, as in Managed Agents.

## Decisions

Adam decided on 2026-11-15:

1. **The schedule lives in a separate deployment file** (`deployments/<name>.md`), the Managed Agents way. One agent can have several schedules with different messages and repositories, and the agent folder stays the same whether or not the agent is scheduled.
2. **The feature is in the MVP.**
