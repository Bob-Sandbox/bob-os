# Bob OS documentation

## Start here

- [Overview](overview.md): what Bob OS is, the concepts, and how a session runs.
- [Quickstart](quickstart.md): run a first session on your machine.

## Guides

- [Define an agent](guides/define-an-agent.md): build an agent folder step by step.
- [Configure an environment](guides/configure-an-environment.md): packages, variables, secrets and network rules for the sandbox.
- [Run sessions](guides/run-sessions.md): start, follow, approve, get the result, push the branch.
- [Use Bob OS from an ACP client](guides/acp.md): start or join a session from `acpx`, an editor or another agent with `bobos acp`.
- [Memory stores](guides/memory.md): let an agent keep what it learns from one session to the next.
- [Scheduled deployments](guides/scheduled-deployments.md): run an agent on a schedule, test it, watch its runs, pause it.
- [Start work from another system](guides/integrations.md): start a deployment from a CI job, a bot or a script, with input, safe retries, a wait for the outcome and the pull request.
- [Secrets](guides/secrets.md): the vault, project and member secrets, `BOB_API_KEY`, `GIT_TOKEN` and redaction.
- [Projects and members](guides/projects-and-members.md): a project for each team, a key for each member, and who can do what.
- [The console](guides/console.md): the web UI, page by page.
- [The examples](guides/examples.md): what each example agent and environment shows.
- [Test everything from scratch](guides/test-from-scratch.md): a complete manual test on one machine.

## Reference

- [Agent manifest](reference/agent-manifest.md): every key of `agent.md`, the file rules and the errors.
- [Environment](reference/environment.md): every key, the statuses and the network rules.
- [CLI](reference/cli.md): every `bobos` command and option, output formats and exit codes.

## Operate

- [Deploy on a server](operate/deploy.md): RHEL 9 with Podman, for a team.
- [bobos-admin](operate/admin.md): doctor, upgrade, backup and restore, the first key of a project, key and token rotation.
- [Release and pipeline](operate/release-and-pipeline.md): the GitHub workflows and how to cut a release.
- [Security](security.md): what is protected and the hardening checklist.
- [Troubleshooting](troubleshooting.md): error messages and their fixes.

## Design documents (for contributors)

- [SPEC.md](../SPEC.md): what Bob OS is meant to be, the guiding document.
- [CONTRACTS.md](CONTRACTS.md): the contracts between the parts: topology, compiled agent definition, HTTP API.
- [API.md](API.md): the integration API standard: how CI jobs, bots and scripts start and follow work. Phase 1 is built; the later phases are a proposal.
- [SDK-PYTHON.md](SDK-PYTHON.md): the planned Python client for the HTTP API. Not built yet.
- [DISTRIBUTION.md](DISTRIBUTION.md): how Bob OS is packaged, deployed and operated.
