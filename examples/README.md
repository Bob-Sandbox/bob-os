# Bob OS examples

| Example | What it shows |
|---|---|
| `hello/` | The smallest agent: one `agent.md` with a name, a description and instructions. |
| `pr-reviewer/` | A full agent folder: a skill, a subagent, a rule and a hook, in Bob's own file formats. |
| `environments/python-dev.yaml` | An environment that adds Python test tools to the base image. |

Apply them with the `bobos` CLI (see `../cli/README.md` to install it):

```bash
bobos apply examples/hello
bobos apply examples/pr-reviewer
bobos apply examples/environments/python-dev.yaml --wait
```

Or apply all of them at once with `bobos apply examples --wait`.

`bobos apply` shows what changes and asks before it changes anything. Add `--dry-run` to only see the plan.

`python-dev` adds packages, so Bob OS builds an image for it first. This takes a few minutes the first time. `--wait` waits until the image is ready. Without it, `bobos environments get python-dev` shows the status, and a session can use the environment when the status is `ready`.

## Run one

```bash
bobos sessions start hello --message "What is in this workspace?"
bobos sessions start pr-reviewer \
    --repo https://github.com/octocat/Hello-World \
    --env python-dev \
    --message "Review the most recent commit"
bobos sessions connect <session-id>
```

## What is in `pr-reviewer/`

| File | Bob format | Role |
|---|---|---|
| `agent.md` | The manifest | Lists the parts. The body is the agent's instructions. |
| `skills/review-checklist/SKILL.md` | Skill (`.bob/skills/<name>/SKILL.md`) | A checklist that Bob loads when it reviews. |
| `agents/test-runner.md` | Subagent preset (`.bob/agents/*.md`) | A read-and-execute worker that runs the tests. The text after `## Output Constraints` says what it returns. |
| `rules/style.md` | Rule (`.bob/rules/*.md`) | Always active. |
| `hooks/check-command.sh` | `PreToolUse` hook command | Reads the hook event as JSON on stdin and refuses `git push`, `git commit`, `git reset` and `rm -rf`. |

Paths in `agent.md` are relative to the agent folder. Every file must be inside the folder and must be text.

To give the agent an MCP server, add it to the header in Bob's `mcp.json` format, and name the secret it needs. Store the secret with `bobos secrets set GITHUB_TOKEN` first:

```yaml
mcp_servers:
  github:
    url: https://mcp.example.com/github
    headers:
      Authorization: Bearer ${GITHUB_TOKEN}
secrets: [GITHUB_TOKEN]
```
