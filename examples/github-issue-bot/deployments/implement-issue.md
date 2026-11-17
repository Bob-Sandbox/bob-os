---
name: implement-issue
description: Implements a GitHub issue that the workflow sends as input, and opens a pull request.
agent: issue-implementer
environment: default
# Change OWNER/REPO to the repository of the issues. With push: session, Bob pushes only its own branch.
repository: {url: https://github.com/OWNER/REPO, push: session}
# No schedule: only a run call starts this deployment.
schedule: null
---

Implement the GitHub issue in the input block below. Run the tests, then open
a pull request that says "Fixes #<number>" in its description.
