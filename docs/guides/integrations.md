# Start work from another system

A CI job, a bot or a script can start a deployment with data from an event, wait until the work ends, and read the result. This guide builds a GitHub issue bot: a person labels an issue `bob`, a deployment implements the issue, and the bot comments with the pull request.

We do this in six steps: give the bot its own project and key, write a deployment without a schedule, start a run with the issue as input, retry it safely, wait for the end, and read the pull request. Every command is in the [CLI reference](../reference/cli.md). Every call and rule is in the [integration API standard](../API.md).

## How it works

Three objects take part:

| Object | What it is for a caller |
|---|---|
| **Deployment** | The target. Its owner fixes the agent, the environment, the repository and its push rule, the memory stores and the first message. A caller sends data, never instructions. |
| **Run** | The record of one start. It says whether a session started, and which one. It does not say whether the work succeeded. |
| **Session** | The work. Its outcome and its result say how the work went. |

The `bobos` CLI makes these calls for you. A script can make them with any HTTP client:

```mermaid
sequenceDiagram
    participant I as GitHub issue
    participant J as Workflow job
    participant B as Bob OS
    I->>J: Label "bob" added
    J->>B: POST /v1/deployments/implement-issue/runs (the issue as input)
    B-->>J: The run: started, session id
    loop Until the outcome is not null
        J->>B: GET /v1/sessions/{id}/wait
        B-->>J: The outcome
    end
    J->>B: GET /v1/sessions/{id}/result
    B-->>J: pull_requests
    J->>I: A comment with the pull request URL
```

Three terms:

- **Input**: a JSON object that one run call sends. Bob OS adds it to the first message of the session, in a block of its own.
- **Idempotency key**: a value that the caller chooses for one start. Two calls with the same key start the work at most once.
- **Outcome**: one word for how the work ended, such as `completed` or `failed`.

## What you need

| Item | Check |
|---|---|
| A Bob OS server and the `bobos` CLI of a release that has run input. The caller must reach the server: see [Reach Bob OS from CI](#reach-bob-os-from-ci). | `bobos deployments run --help` lists `--input` |
| An admin key. See [Projects and members](projects-and-members.md). | `bobos whoami` shows `Role: admin` |
| A Bob API key for the bot only, with a low budget. | |
| A fine-grained GitHub token that can push to the one repository and open pull requests. | |
| A copy of [`examples/github-issue-bot/`](../../examples/github-issue-bot/) from the Bob OS repository, in a folder `bot/`. | `bot/README.md` exists |

The bot holds two keys. Its Bob OS key, a member key, makes the calls to Bob OS. Its Bob API key pays for Bob's work in each turn.

The examples below use `bobos.example.com` for the server and `acme/shop` for the repository. Replace them with yours.

## Step 1: Give the bot its own project and key

The bot uses a member key in a project of its own. The key reaches nothing outside that project, and you can revoke it alone. A narrower key type for bots is not there yet.

Logged in with your admin key, create the project, the key and the git token:

```bash
bobos projects create bots --description "Bots that start Bob OS work"
bobos keys create github-bot --project bots
bobos secrets set GIT_TOKEN --project bots
```

`keys create` prints the token once. Store it as a secret of the CI system, for example `BOBOS_API_TOKEN`. Each `secrets set` asks for the value with a hidden prompt. `GIT_TOKEN` is a project secret, so only the sessions of `bots` use it.

Now work as the bot key. `BOBOS_API_URL` and `BOBOS_API_TOKEN` win over every other setting of the CLI:

```bash
export BOBOS_API_URL=https://bobos.example.com
read -rs BOBOS_API_TOKEN && export BOBOS_API_TOKEN
bobos whoami
```

`whoami` shows `Project: bots`, `Role: member` and `Member: github-bot`. Store the bot's own Bob API key:

```bash
bobos secrets set BOB_API_KEY --mine
```

Give the bot a Bob API key that nothing else uses, with a low budget. [What the rules do not stop](#what-the-rules-do-not-stop) says why.

## Step 2: Write a deployment without a schedule

The folder `bot/` holds the agent `issue-implementer` and the deployment `implement-issue`. A deployment with `schedule: null` never fires by itself: only a run call starts it. Put your repository in the header of `bot/deployments/implement-issue.md`:

```markdown
---
name: implement-issue
agent: issue-implementer
repository: {url: https://github.com/acme/shop, push: session}
schedule: null
---
```

Write `schedule: null` in full. A file without the key `schedule` is refused (`invalid_schedule`). The Markdown body under the header is the task, as for every [deployment](scheduled-deployments.md#write-the-deployment-file).

A deployment that takes text from outside follows four rules. The example follows all four:

| Rule | Why |
|---|---|
| The agent sets `limits` (`max_turns`, `max_cost`). | Limits are the only cap on the cost of one session. |
| The repository's push rule is `session` (or `off`). | Bob pushes only its own branch `bobos/<id>`, and can open a pull request from it. |
| Memory stores, if any, are attached `read_only`. | Injected text cannot persist into later runs. |
| Neither the agent nor the environment names `GIT_TOKEN` in its `secrets`. | Bob OS then gives the token only to its git proxy, outside the sandbox. |

As the bot key, apply the folder:

```bash
bobos apply bot --yes
```

The bot key now owns the deployment. Each run starts its session as the owner, so the bot key is also the starter of each session. **Only the bot key applies the deployment.** A person who applies it again becomes the owner, and the bot's calls then fail with `403 forbidden`. To repair it, apply it again with the bot key.

## Step 3: Start a run with input

The input is a JSON object of your choice. Write it to `issue.json`:

```json
{"issue": {"number": 123, "title": "Fix the login redirect", "body": "When I sign in ..."}}
```

Start the run:

```bash
bobos deployments run implement-issue --input-file issue.json \
    --idempotency-key gh-acme/shop-9876543210 --retry 30m
```

In a script, the output is the run as JSON:

```json
{
  "id": "drun_3f9a1c2b7d4e5f60a1b2c3d4", "deployment": "implement-issue", "trigger": "manual",
  "scheduled_at": null, "agent_version": 4, "session_id": "sesn_1a2b3c4d5e6f7a8b9c0d1e2f",
  "error": null, "created_at": "2026-11-17T10:00:00Z",
  "status": "started",
  "triggered_by": {"id": "key_9b1e0c4d2a7f", "name": "github-bot"}
}
```

| `status` | Meaning |
|---|---|
| `started` | A session started. `session_id` names it. |
| `failed` | No session started, and no Bob credits were spent. `error` says why. The command exits with code 1. |
| `starting` | Not yet. The CLI reads the run again every 2 seconds, for at most 3 minutes. |

In a script, write the run to a file and check the exit code. Then keep the session id for the next steps:

```bash
bobos deployments run implement-issue --input-file issue.json \
    --idempotency-key gh-acme/shop-9876543210 --retry 30m > run.json || exit $?
SESSION_ID=$(jq -r .session_id run.json)
```

`--input <json>` gives the input on the command line, and `--input-file -` reads it from standard input. Never put text from outside, such as an issue body, on a shell command line: write it to a file first. The input is at most 64 KB as compact JSON and at most 16 levels deep. Bob OS never cuts it: a larger input fails with `422 input_too_large`.

### The same call with curl

The body holds the input under the key `input`. Any other key is refused (`422 unknown_key`). Write the body to `body.json`:

```json
{"input": {"issue": {"number": 123, "title": "Fix the login redirect", "body": "When I sign in ..."}}}
```

Send it:

```bash
curl -sS --max-time 90 https://bobos.example.com/v1/deployments/implement-issue/runs \
    -H "Authorization: Bearer $BOBOS_API_TOKEN" \
    -H "Content-Type: application/json" \
    -H "Idempotency-Key: gh-acme/shop-9876543210" \
    --data @body.json
```

The answer is the run. **A start that fails is still HTTP `200`**, so read `status`, not the HTTP status. A refused call, such as a wrong input or a reused key, answers `4xx` with `{"error": {"code", "message"}}`. The call can take more than 30 seconds: allow at least 60.

### What the agent sees

Bob OS adds the input to the first message, after the deployment's message and its `context`. The block starts with a line that names the caller, then holds the input as a `json` code block:

`````text
Input for this run (from member github-bot). ...
```json
{
  "issue": {
    "number": 123,
    "title": "Fix the login redirect",
    "body": "When I sign in ..."
  }
}
```
`````

Only the start of the first line, `Input for this run (from member github-bot)`, and the `json` block are fixed. Write the agent's instructions so that it treats this block as data.

**The label is not a control.** Text in an issue can still try to steer Bob. The controls are the limits and the push rule of step 2.

The run does not store the input. The session does, in its first message. On the native sandbox backend, `bobos sessions delete <session-id>` removes it. A fork of the session keeps its own copy.

## Step 4: Retry safely

A CI job retries after a lost answer, or when the server has no free sandbox (`too_many_sandboxes`). With the same idempotency key, a retry never starts the work twice:

| Call | Answer |
|---|---|
| A new key | A new run. |
| The same key and input; the first run started | A **replay**: that run again, with the header `Idempotent-Replayed: true`. No second session. |
| The same key and input; the first call is still starting | That run, `starting`. The CLI reads it again until it is `started` or `failed`. A script reads `GET /v1/deployments/implement-issue/runs/<run-id>`, for at most 3 minutes. |
| The same key and input; the first run failed | A new run. A failed run releases its key. |
| The same key with another input | `422 idempotency_key_reused`. |

`idempotency_key_reused` means that the caller used one key for two inputs. Do not retry it: fix how the caller makes its keys.

Choose a key that stays the same for the retries of one event and changes for each new event. A key has 1 to 255 letters, digits and the characters `._:/#@+=-`. It counts per deployment and per caller key, and it never expires. The issue bot uses `gh-<repository>-<CI run id>`: a re-run of the workflow keeps the CI run id and gets the same run, and a new label event gets a new run.

`--retry 30m` handles errors that can pass, such as `too_many_sandboxes` (`error.retryable: true`). The CLI sends the same call with the same key after 15 seconds, then doubles the pause up to 5 minutes, for 30 minutes in total. Then it exits with code 1 and prints the last run. An error with `retryable: false`, such as a missing `BOB_API_KEY`, needs a fix first. After the fix, the same key works again.

**Give every bot command an `--idempotency-key`.** Without it, each command makes its own key, so a command that runs again, for example in a CI re-run, starts a second run. `--wait` alone, without input or a key, uses the older run call, which has no replay.

## Step 5: Wait for the end

Wait for the outcome of the session:

```bash
bobos sessions wait sesn_1a2b3c4d5e6f7a8b9c0d1e2f --timeout 2h
```

Without `--timeout`, the command waits with no time limit. To start and wait in one command, add `--wait --timeout 2h` to `deployments run`: its output is then one JSON object, `{"run": ..., "wait": ...}`. In a script, the output of `sessions wait` is the wait result as JSON:

```json
{
  "outcome": "completed",
  "error": null,
  "session": {"id": "sesn_1a2b3c4d5e6f7a8b9c0d1e2f", "state": "idle", "reason": "end_turn", "...": "the rest of the session"}
}
```

The exit code follows the outcome:

| Outcome | Meaning | Exit code |
|---|---|---|
| `completed` | Bob finished the turn. | 0 |
| `awaiting_approval` | Bob waits for an approval. The bot key or an admin must answer. An admin answers in the [console](console.md) or with [`bobos sessions approve`](run-sessions.md#approvals). | 3 |
| `failed` | The turn failed. `error.message` says why. | 4 |
| `limit`, `interrupted`, `restarted`, `archived` | The turn ended another way. See [States and reasons](run-sessions.md#states-and-reasons). | 4 |
| `idle` | No turn has ended in the session yet. | 4 |
| `null` | The time limit passed. The work goes on. | 5 |

Exit code 1 is an error before the work, for example a run that did not start. Exit code 2 means that Bob OS cannot be reached or answered `5xx`. A later release can add outcomes: a script that gets an outcome it does not know stops and reports it.

### Wait from a script

`GET /v1/sessions/{id}/wait?timeout=<seconds>` holds the request until the session stops running, or until `timeout` passes (0 to 50 seconds, default 30). It always answers `200`, and a timeout is `"outcome": null`. Set the HTTP timeout to `timeout` plus 15 seconds, and call it in a loop:

```bash
deadline=$((SECONDS + 7200))
while [ "$SECONDS" -lt "$deadline" ]; do
  answer=$(curl -sSf --max-time 45 -H "Authorization: Bearer $BOBOS_API_TOKEN" \
      "https://bobos.example.com/v1/sessions/$SESSION_ID/wait?timeout=30") || exit 2
  outcome=$(printf '%s' "$answer" | jq -r '.outcome')
  [ "$outcome" != "null" ] && break
done
echo "$outcome"
```

The loop stops after two hours, like `--timeout 2h`. A wait changes nothing, so a repeat after a lost answer is safe. When the bot key was revoked, the call answers `401`.

## Step 6: Read the result

`bobos sessions result <session-id>` shows one `Pull request:` line for each pull request that the session opened. In a script, read the field `pull_requests`:

```bash
bobos sessions result "$SESSION_ID" --json | jq -r '.pull_requests[].url'
```

The field holds one item for each pull request, oldest first:

```json
{
  "pull_requests": [
    {"number": 42, "url": "https://github.com/acme/shop/pull/42", "title": "Fix the login redirect",
     "head": "bobos/1a2b3c4d", "base": "main", "repository": "https://github.com/acme/shop", "turn": 1, "seq": 37}
  ]
}
```

Bob OS records each pull request after the git host accepted it, and Bob cannot write this record. An empty list means that the session opened no pull request. Pull requests need the native sandbox backend, which is the default.

| Field | Can the bot trust it? |
|---|---|
| `number`, `url` | Yes. |
| `title` | No. Bob chose it. |
| `answer` (Bob's last message) | No. The input can steer it. |

**Post a fixed text with the URL.** Check first that the URL starts with the address of your own repository, for example `https://github.com/acme/shop/pull/`.

A script without the CLI reads the same field with a `GET` call. `patch=false` leaves out the diff:

```bash
curl -sSf --max-time 60 -H "Authorization: Bearer $BOBOS_API_TOKEN" \
    "https://bobos.example.com/v1/sessions/$SESSION_ID/result?patch=false" | jq -r '.pull_requests[].url'
```

## Stop the work

| To stop | Do this |
|---|---|
| One session, for example when the CI job is cancelled | `bobos sessions interrupt <session-id>`. The bot key can, because it started the session. |
| The bot | An admin revokes its key: `bobos keys revoke <key-id> --project bots`. Or an admin archives the deployment: `bobos deployments archive implement-issue --project bots`. |

**Pause does not stop the bot.** A run call works while the deployment is paused.

## What the rules do not stop

- **The Bob API key is in every sandbox.** Injected text can make Bob send it out, also from a [`restricted`](../reference/environment.md#network) network, because DNS and the shared addresses of Bob's model API stay open. This is why the bot has its own key with a low budget. See [Security](../security.md#what-the-sandbox-does-not-isolate).
- **A leaked bot token can apply agents and start sessions in `bots`.** The dedicated project keeps it away from everything else. Revoke the key at once.

## The GitHub issue bot

[`examples/github-issue-bot/`](../../examples/github-issue-bot/) has the whole bot: the agent `issue-implementer`, the deployment `implement-issue` and the GitHub Actions workflow `workflow.yml`. Copy the workflow to `.github/workflows/` of the issue repository. The example's README lists the CI secrets that it reads. When a person adds the label `bob` to an issue, the workflow:

1. writes the issue to a file, through an environment variable, never through a shell command line;
2. starts the run with the key `gh-<repository>-<CI run id>` and `--retry`, then waits for the outcome;
3. comments on the issue with a fixed text and the pull request URL. The comment step runs also when the start failed, and says so;
4. interrupts the session when the job is cancelled.

The job holds a CI runner for the whole session. After `awaiting_approval` or a timeout, a re-run of the workflow replays the same run and waits again.

### Reach Bob OS from CI

The default install listens on `127.0.0.1`, so a hosted CI runner cannot reach it. Use a self-hosted runner inside your network, or put a TLS reverse proxy in front of Bob OS. See [Deploy](../operate/deploy.md#tls-with-a-reverse-proxy).

## Other systems

| System | How |
|---|---|
| Jira Automation | "Send web request" with an `Authorization` header calls `POST /v1/deployments/<name>/runs`, with `Idempotency-Key: <issue key>-<event>`. Jira cannot wait, so the agent reports through its own tools. |
| Linear, Sentry, Notion | They sign their webhooks with HMAC and send no bearer token. A small relay checks the signature, maps the payload to `input`, and calls `POST /v1/deployments/<name>/runs`. |
| GitLab, Jenkins, Tekton and other CI | The CLI, as in the GitHub workflow. |
| External schedulers, such as Airflow | `bobos deployments run nightly-report --input '{"date": "2026-11-16"}' --idempotency-key airflow-<run id> --wait --timeout 2h`. A retry by the scheduler gets the same run. |

## What is not there yet

| Not yet | Today |
|---|---|
| Notifications from Bob OS | The caller waits for the outcome. |
| Follow-up messages from outside | Only the starter sends messages to a session. |
| Inbound webhooks | Every call needs a bearer token. A platform that only signs with HMAC needs a relay. |
| A narrower key for bots | A member key in a dedicated project, as in step 1. |

## Next steps

- [Scheduled deployments](scheduled-deployments.md): the deployment file, runs, pause and archive.
- [Run sessions](run-sessions.md): follow a session, answer approvals, read the result.
- [Projects and members](projects-and-members.md): projects, keys and who can do what.
- [CLI reference](../reference/cli.md#deployments): every `deployments` and `sessions` option.
