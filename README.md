# Bob OS

Bob OS, or Bob Managed Agents, is an agent management platform for IBM Bob. You define a custom Bob agent in a manifest, and Bob OS runs it as an autonomous agent in a sandbox on your own machine.

Status: MVP on the `mvp` branch. Tested on macOS with Podman.

## Quickstart

You need Podman or Docker, Node 22 or later, and a Bob API key.

```bash
cd cli && npm install && npm run build && npm link && cd ..
```

```bash
bobos up
```

```bash
bobos secrets set BOB_API_KEY
```

```bash
bobos apply examples/hello
```

```bash
bobos sessions start hello --repo https://github.com/octocat/Hello-World --message "What does this repository contain?" --connect
```

To use the web console instead of the terminal:

```bash
bobos console
```

`bobos up` builds three container images the first time. `cli/README.md` has the full command reference. `docs/MANUAL-TEST.md` is a guide to test every feature by hand.

## What is here

| Path | What it is |
|---|---|
| `SPEC.md` | What Bob OS is. The guiding document. |
| `IMPLEMENTATION.md` | How the work is done. |
| `docs/CONTRACTS.md` | The contracts between the parts: the topology, the compiled agent definition, the HTTP API. |
| `cli/` | The `bobos` CLI (TypeScript). |
| `console/` | The console: the web UI of Bob OS (React). The server serves it at `/console/`. |
| `server/` | The server: an AgentOS application with the Bob OS API (Python). |
| `sandbox/` | The sandbox: container manager, runner, firewall (Python). |
| `runtime/` | The turn logic that runs Bob: agent files, workspace and git, fake Bob for tests (Python). |
| `images/` | The container images. |
| `examples/` | Example agents and an example environment. |
| `e2e/` | End-to-end scripts, including the acceptance test `e2e/run.sh`. |
| `research/` | Research reports on Claude Managed Agents and Omnara. |
