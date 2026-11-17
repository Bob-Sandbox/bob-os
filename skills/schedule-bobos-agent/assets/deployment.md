---
# Save as deployments/<name>.md. The file name and `name` should match.
name: weekday-hello
description: Asks the hello agent for a short summary of a repository every weekday morning.

# The agent must exist before you apply. Without agent_version, the current version is pinned.
agent: hello
# agent_version: 1
environment: default

# Optional. push is branches (default), session, all or off. Quote "off".
repository: {url: https://github.com/octocat/Hello-World, push: "off"}

# Five fields: minute hour day-of-month month day-of-week. Quote the expression.
# timezone is an IANA name; the default is UTC.
# Or schedule: null for a deployment that only `bobos deployments run` starts.
schedule: {cron: "0 9 * * 1-5", timezone: America/Chicago}

# Optional. Added to the first message of each run as a JSON block.
context: {audience: new contributors, sentences: 3}

# Optional. Memory stores that each session attaches (at most 8). access: read_write (default) or read_only.
# memory_stores:
#   - store: team-notes
#     access: read_only
#     instructions: Read the notes about this repository before you start.
---

Read the README of the repository and summarize what the project is in three sentences.
