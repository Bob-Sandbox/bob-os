# Bob OS examples

Example agents and environments. [docs/guides/examples.md](../docs/guides/examples.md) says what each one shows, how to run it, and what to expect.

| Example | Kind | Shows |
|---|---|---|
| `hello/` | Agent | The smallest agent: one `agent.md`. |
| `pr-reviewer/` | Agent | A skill, a subagent, a rule, a hook, approvals and limits, in Bob's own file formats. |
| `app-builder/` | Agent | Builds the app that a repository's README specifies and opens a pull request with `bobos-pr`. Needs `GIT_TOKEN`. |
| `environments/python-dev.yaml` | Environment | Python, pytest and ruff on top of the base image. |
| `environments/node-gh.yaml` | Environment | The GitHub CLI on top of the base image. |

Apply all of them with `bobos apply examples --yes --wait`.
