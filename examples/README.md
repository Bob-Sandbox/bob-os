# Bob OS examples

Example agents, environments, a memory store and a deployment. [docs/guides/examples.md](../docs/guides/examples.md) says what each one shows, how to run it, and what to expect.

| Example | Kind | Shows |
|---|---|---|
| `hello/` | Agent | The smallest agent: one `agent.md`. |
| `pr-reviewer/` | Agent | A skill, a subagent, a rule, a hook, approvals and limits, in Bob's own file formats. |
| `app-builder/` | Agent | Builds the app that a repository's README specifies and opens a pull request with `bobos-pr`. Needs `GIT_TOKEN`. |
| `environments/python-dev.yaml` | Environment | Python, pytest and ruff on top of the base image. |
| `environments/node-gh.yaml` | Environment | The GitHub CLI on top of the base image. |
| `memory/team-notes.yaml` | Memory store | A store that sessions can attach with `bobos sessions start <agent> --memory team-notes`. |
| `scheduled/deployments/weekday-hello.md` | Deployment | Runs `hello` on a repository every weekday at 9:00 in Chicago. |
| `github-issue-bot/` | Agent, deployment and GitHub Actions workflow | Implements a GitHub issue when a person labels it `bob`, and comments with the pull request. A deployment without a schedule that takes the issue as input. |

Apply all of them with `bobos apply examples --yes --wait`. The deployment is not part of that: it starts sessions on a schedule, so apply it on purpose, after `hello`, with `bobos apply examples/scheduled --yes`. [Scheduled deployments](../docs/guides/scheduled-deployments.md) walks through it.

The GitHub issue bot is not part of it either. It needs a project, a key and a Bob API key of its own: follow [its README](github-issue-bot/README.md), then apply it with the bot's key, with `bobos apply examples/github-issue-bot --yes`.
