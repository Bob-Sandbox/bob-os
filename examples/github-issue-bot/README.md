# GitHub issue bot

A person adds the label `bob` to a GitHub issue. A GitHub Actions workflow starts the deployment `implement-issue` with the issue as input, waits until Bob's turn ends, and comments on the issue with the pull request that Bob opened.

We set it up in four steps: the bot's project and key, the agent and the deployment, the workflow, and a try. [Start work from another system](../../docs/guides/integrations.md) explains the calls behind it.

| File | What it is |
|---|---|
| `issue-implementer/agent.md` | The agent. It implements the issue, runs the tests, and opens a pull request with `bobos-pr`. |
| `deployments/implement-issue.md` | The deployment: `schedule: null`, the push rule `session`, no memory stores. |
| `workflow.yml` | The GitHub Actions workflow. Copy it to `.github/workflows/` of the issue repository. |

`bobos apply examples` does not apply this example. You apply it on purpose, with the bot's key.

## What you need

- A Bob OS server of a release that has run input, and the `bobos` CLI of the same release. `bobos deployments run --help` lists `--input`.
- An admin key for that server.
- A Bob API key for the bot only, with a low budget.
- A fine-grained GitHub token for the one issue repository, with read and write access to contents and pull requests. Bob OS uses it to push and to open pull requests.
- A CI runner that can reach Bob OS. See [Reach Bob OS from the runner](#reach-bob-os-from-the-runner).

## 1. Give the bot its own project and key

The bot uses a member key in a project of its own, so the key reaches nothing else. As an admin, create the project, the key and the git token:

```bash
bobos projects create bots
bobos keys create github-bot --project bots
bobos secrets set GIT_TOKEN --project bots
```

`keys create` prints the token once. Keep it for the CI secret `BOBOS_API_TOKEN`. `GIT_TOKEN` is a project secret: the git proxy of each session in `bots` uses it to push and to open pull requests, outside the sandbox.

Now work as the bot, in a new shell: `BOBOS_API_URL` and `BOBOS_API_TOKEN` win over your own login. Store the bot's own Bob API key as its member secret:

```bash
export BOBOS_API_URL=https://bobos.example.com
read -rs BOBOS_API_TOKEN && export BOBOS_API_TOKEN
bobos secrets set BOB_API_KEY --mine
```

## 2. Apply the agent and the deployment

In `deployments/implement-issue.md`, change `https://github.com/OWNER/REPO` to your issue repository. Then, in the bot's shell, apply this folder from a checkout of the Bob OS repository (`https://github.com/Bob-Sandbox/bob-os`):

```bash
bobos apply examples/github-issue-bot --yes
```

The output lists `agent issue-implementer` and `deployment implement-issue`. The bot key now owns the deployment. **Only the bot key applies it:** a person who applies it again becomes its owner, and the bot's calls then fail with `403 forbidden`.

## 3. Add the workflow

Copy `workflow.yml` to `.github/workflows/bob.yml` of the issue repository. Then add these settings to that repository (Settings, Secrets and variables, Actions):

| Name | Kind | Value |
|---|---|---|
| `BOBOS_API_URL` | Variable | The address of Bob OS, for example `https://bobos.example.com`. |
| `BOBOS_API_TOKEN` | Secret | The token of the key `github-bot`. |
| `BOBOS_CLI_TOKEN` | Secret | A GitHub token that can read the contents of the private repository `Bob-Sandbox/bob-os`. The workflow downloads the CLI package from its releases. It is not the `GIT_TOKEN`. |
| `BOBOS_VERSION` | Variable, optional | The release of the CLI, the same as the server's, for example `0.5.7`. Default: the latest release. |

Create the label `bob` in the issue repository, if it is not there. The runner needs `gh` and `jq`; GitHub's hosted runners have both. The workflow installs Node.js 22 itself.

### Reach Bob OS from the runner

The default install listens on `127.0.0.1`, so a hosted runner cannot reach it. Choose one:

- A self-hosted runner in the same network as Bob OS. Set `runs-on: self-hosted` in the workflow.
- A TLS reverse proxy in front of Bob OS. See [TLS with a reverse proxy](../../docs/operate/deploy.md#tls-with-a-reverse-proxy).

## 4. Try it

Add the label `bob` to an issue. The workflow:

1. writes the issue (number, title, body and URL) to a file, through environment variables;
2. starts the run with the key `gh-<repository>-<CI run id>`, and tries again for 30 minutes when no sandbox is free;
3. comments "Bob is working on this issue", with a link to the session in the Bob OS console;
4. waits for at most 150 minutes;
5. comments on the issue with the result.

Expected result: a comment "Bob is working on this issue" at once, and later a comment "Bob opened a pull request for this issue", with the URL. The pull request says `Fixes #<number>`.

The link opens `<server>/console/sessions/<session-id>?project=<project>`: the console shows the session in its project. In a new browser tab, the console first asks for a token. A project key of the bot's project, or an admin key, can see the session.

The comments are fixed texts with the session id and its console link, the outcome, and only URLs that start with `<server>/<your repository>/pull/`, where the server is `https://github.com` or the address of your GitHub Enterprise. It never holds Bob's answer or the pull request title: the issue text can steer them.

| Comment | What to do |
|---|---|
| Bob could not start: Bob OS answered `<code>` | No session started. Fix the cause, for example `missing_bob_api_key`, then re-run the workflow. |
| Bob OS did not confirm that Bob started | The comment gives the exit code of the start. A session can run all the same: the answer can be lost after Bob OS started it. Read the workflow log, then re-run the workflow. It sends the same key, so it gets the same run, and never a second session. |
| Bob finished, but the workflow could not read its result | Re-run the workflow: it gets the same session, and reads the result again. |
| Bob waits for an approval | An admin answers it in the Bob OS console. Then re-run the workflow. |
| Bob stopped before it finished | Read the session in the console. The outcome is `failed`, `limit`, `interrupted`, `restarted`, `archived` or `idle`. |
| Bob still works after 150 minutes | Re-run the workflow to wait again. |

A re-run keeps the CI run id, so it gets the same session and never starts a second one. A new label event starts a new run.

## Approvals

The agent keeps the default `approval: ask`, so a session can stop at an approval. Only the bot key or an admin can answer it; an admin answers in the console. **Do not change the agent to `approval: auto`:** the input comes from outside, and with `auto` no person sees a command before it runs.

## Stop the bot

| To stop | Do this |
|---|---|
| One session | Cancel the workflow run. Its last steps interrupt the session. |
| The bot | An admin revokes its key: `bobos keys revoke <key-id> --project bots`. Or archive the deployment: `bobos deployments archive implement-issue --project bots`. |

**Pause does not stop the bot.** A run call works while the deployment is paused.

## Safety

Anyone who can write an issue writes its text, but only a person who can add labels (triage access or more) starts Bob. The example follows these rules:

| Rule | Why |
|---|---|
| The agent sets `limits` (`max_turns: 100`, `max_cost: 10`). | Limits are the only cap on the cost of one session. |
| The push rule is `session`. | Bob pushes only its own branch, and can open a pull request from it. |
| No memory store. If you add one, attach it `read_only`. | Injected text cannot persist into later runs. |
| Neither the agent nor the environment names `GIT_TOKEN`. | Only the git proxy, outside the sandbox, holds the token. |
| The workflow has `permissions: {}`, and the job only `issues: write`. | The workflow cannot change the repository. |

What these rules do not stop:

- **Every turn puts the Bob API key into the sandbox.** Injected text can make Bob send it out, also from a `restricted` network. This is why the bot has its own Bob API key, with a low budget.
- **A leaked bot token can apply agents and start sessions in the project `bots`.** Revoke the key at once.

## Next steps

- [Start work from another system](../../docs/guides/integrations.md): the run, the key, the wait and the result, also with `curl`.
- [CLI reference](../../docs/reference/cli.md#run-with-input): every option of `deployments run` and `sessions wait`.
