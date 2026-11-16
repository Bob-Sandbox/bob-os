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

Apply all of them with `bobos apply examples --yes --wait`. The deployment is not part of that: it starts sessions on a schedule, so apply it on purpose, after `hello`, with `bobos apply examples/scheduled --yes`. [Scheduled deployments](../docs/guides/scheduled-deployments.md) walks through it.
