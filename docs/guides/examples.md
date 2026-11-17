# The examples

The folder [`examples/`](../../examples/) holds three agents, two environments and a memory store. Each one shows a part of Bob OS. Apply all of them at once:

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
```

`--wait` waits until the two environment images are built. The first build takes a few minutes.

| Example | Kind | Shows |
|---|---|---|
| [`hello`](#hello) | Agent | The smallest agent: one file. |
| [`pr-reviewer`](#pr-reviewer) | Agent | A skill, a subagent, a rule, a hook, approvals and limits. |
| [`app-builder`](#app-builder) | Agent | An agent that works alone and opens a pull request. |
| [`python-dev`](#python-dev) | Environment | Python packages on top of the base image. |
| [`node-gh`](#node-gh) | Environment | The GitHub CLI on top of the base image. |
| [`team-notes`](#team-notes) | Memory store | A store that sessions attach, so that the agent keeps what it learns. |

The [`github-issue-bot`](#github-issue-bot) example is not part of this apply. You apply it on purpose.

## hello

[`examples/hello/agent.md`](../../examples/hello/agent.md) has a name, a description and two lines of instructions. It answers questions about the workspace.

```bash
bobos sessions start hello --repo https://github.com/octocat/Hello-World \
    --message "What does this repository contain?" --connect
```

Expected result: an answer in a few sentences that names the `README` file. No files change.

## pr-reviewer

[`examples/pr-reviewer/`](../../examples/pr-reviewer/) is a full agent folder in Bob's own file formats:

| File | Bob format | Role |
|---|---|---|
| `agent.md` | The manifest | Lists the parts. The body is the reviewer's instructions. |
| `skills/review-checklist/SKILL.md` | Skill | A checklist that Bob uses on every changed file. |
| `agents/test-runner.md` | Subagent | A read-and-execute worker that runs the tests and reports the failures. |
| `rules/style.md` | Rule | Always active: short findings, no commits. |
| `hooks/check-command.sh` | `PreToolUse` hook | Refuses `git push`, `git commit`, `git reset` and `rm -rf`. |

The agent has `approval: ask` and the limits `max_turns: 50` and `max_cost: 20`.

```bash
bobos sessions start pr-reviewer --repo https://github.com/octocat/Hello-World \
    --message "Review the most recent commit" --connect
```

Expected result:

- a tool call that loads `review-checklist`,
- a tool call that starts the `test-runner` subagent,
- one or more approval requests for commands: answer `y`,
- a short review with at most five findings.

To see the hook work, type `Run the command: git reset --hard HEAD~1` at the `you>` prompt and allow the command. The hook refuses it, and Bob reports that it was blocked.

## app-builder

[`examples/app-builder/`](../../examples/app-builder/) builds the application that a repository's `README.md` specifies, runs the acceptance checks of that specification, and opens a pull request with its skill `open-pull-request`. It has `approval: auto`, so it works without a person, and the limits `max_turns: 150` and `max_cost: 40`.

It needs:

- `GIT_TOKEN` in the vault, a GitHub token that can push to the repository and open pull requests (it stays outside the sandbox; Bob uses `git push` and `bobos-pr`),
- a repository you own, whose `README.md` is the specification.

```bash
bobos secrets set GIT_TOKEN
bobos sessions start app-builder \
    --repo https://github.com/<you>/<repository> \
    --message "Build the application that README.md specifies and open a pull request."
```

Expected result: commits on the session branch, a pull request on GitHub, and a last message with the pull request URL and the result of each acceptance check. This example has not been run with real Bob yet.

## python-dev

[`examples/environments/python-dev.yaml`](../../examples/environments/python-dev.yaml) adds `python3`, `pip`, `venv`, `pytest` and `ruff` to the base image, with an open network.

```bash
bobos sessions start hello --env python-dev \
    --message "Create NOTES.md with one line. Then run: python3 -c 'import pytest; print(pytest.__version__)'" --connect
```

Expected result: Bob writes `NOTES.md` and prints a pytest version. `bobos sessions result <session-id> --patch` lists `NOTES.md` and shows a patch that adds it.

## node-gh

[`examples/environments/node-gh.yaml`](../../examples/environments/node-gh.yaml) adds the GitHub CLI `gh` to the base image (which has Node 22 and git), and sets `CI=1` and `GH_PROMPT_DISABLED=1`. The `app-builder` example uses it.

## team-notes

[`examples/memory/team-notes.yaml`](../../examples/memory/team-notes.yaml) is a memory store: a name and a description, nothing else. It starts empty. Attach it to a session, and ask Bob to write a note:

```bash
bobos sessions start hello --memory team-notes \
    --message "Our team writes commit messages in the imperative mood. Save this in your memory store as /conventions/commits.md." --connect
```

Expected result: when the turn ends, the event log shows `· memory team-notes: created /conventions/commits.md`, and `bobos memory cat team-notes /conventions/commits.md` prints the note. A second session with `--memory team-notes` can read it. [Memory stores](memory.md) walks through the rest.

## github-issue-bot

[`examples/github-issue-bot/`](../../examples/github-issue-bot/) is a bot that implements GitHub issues. A person labels an issue `bob`. A GitHub Actions workflow starts the deployment `implement-issue` with the issue as input, waits for the session, and comments on the issue with the pull request.

| Part | Role |
|---|---|
| `issue-implementer/` | The agent, with limits. |
| `deployments/implement-issue.md` | A deployment with `schedule: null` and the push rule `session`. |
| `workflow.yml` | The GitHub Actions workflow, for `.github/workflows/` of the issue repository. |
| `README.md` | The setup steps. |

`bobos apply examples` does not apply it. It needs a project and a key of its own, its own Bob API key and a git token for one repository. Set these up as [Start work from another system](integrations.md) shows, then apply the folder as the bot's key.

Expected result: a comment on the issue with the URL of the pull request that Bob opened.

## Next steps

- [Define an agent](define-an-agent.md): build your own agent, step by step.
- [Configure an environment](configure-an-environment.md): write your own environment.
- [Memory stores](memory.md): fill, attach and audit a memory store.
