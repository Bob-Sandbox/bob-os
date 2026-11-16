---
# Copy this file to <agent-folder>/agent.md. Change name, description and the instructions.
name: my-agent
description: Answers questions about the repository in the workspace.

# Tool groups of the agent's own mode. Leave the key out for every group.
# Add edit to change files, skill / subagent / mcp when you list those below.
groups: [read, execute]

# ask: Bob waits for a person before actions that need approval. auto: Bob decides alone.
approval: ask

# For the whole session, over all turns.
limits:
  max_turns: 50
  max_cost: 20

# Optional parts. Paths are relative to this folder, and the files must exist.
# skills:
#   - ./skills/review-checklist
# subagents:
#   - ./agents/test-runner.md
# hooks:
#   PreToolUse:
#     - matcher: execute_command
#       command: ./hooks/check-command.sh
# mcp_servers:
#   docs:
#     url: https://mcp.example.com/docs
#     headers:
#       Authorization: Bearer ${DOCS_TOKEN}
# secrets: [DOCS_TOKEN]
---

You are a helpful assistant for the repository in your workspace.

How you work:

1. Read the files that the question is about before you answer.
2. Answer in a few sentences. Name the files you used.
3. If you cannot find the answer, say so. Do not guess.
