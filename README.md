# Bob OS

Bob OS (Bob Managed Agents) runs custom IBM Bob agents as autonomous agents, on infrastructure you host. You define an agent in one Markdown file with a YAML header, in the formats Bob already uses. Bob OS runs each session of that agent in its own sandbox container, keeps the full event log, asks you before sensitive actions, and gives you the answer and the changes as a patch or a branch. You use it from the `bobos` CLI or from the web console.

**Status:** version 0.2.0, private. Tested on macOS with Podman. No release is published yet, so you build the images from this repository.

![The Bob OS console: the Home page with an approval request, the key numbers and the live activity](docs/images/console-home.png)

## Quickstart

You need Node 22 or later, Podman (or Docker) with compose, and a Bob API key.

```bash
cd cli && npm ci && npm run build && npm link && cd ..
bobos local up --build
bobos secrets set BOB_API_KEY
bobos apply examples/hello --yes
bobos sessions start hello --repo https://github.com/octocat/Hello-World \
    --message "What does this repository contain?" --connect
```

The first `bobos local up --build` builds two images and takes several minutes. `bobos console` opens the web console.

## Documentation

| You want to | Read |
|---|---|
| Try Bob OS on your machine | [Quickstart](#quickstart) and [the CLI guide](cli/README.md) |
| Define an agent | [Example agents](examples/README.md) |
| Configure an environment | [Example agents](examples/README.md) and [the CLI guide](cli/README.md#apply) |
| Run sessions | [The CLI guide](cli/README.md#sessions-connect) |
| Use the console | [The console](console/README.md) |
| Deploy on a server | [Deploy Bob OS](deploy/README.md) |
| Test everything | [Test Bob OS by hand](docs/MANUAL-TEST.md) |
| Build and release | [Release and pipeline](docs/operate/release-and-pipeline.md) |

## Repository layout

| Path | What it is |
|---|---|
| `cli/` | The `bobos` CLI (TypeScript) |
| `console/` | The web console (React). The server serves it at `/console/` |
| `server/` | The server and `bobos-admin`: an AgentOS application with the Bob OS API (Python) |
| `sandbox/` | The sandbox: container manager, runner, firewall (Python) |
| `runtime/` | The turn logic that runs Bob in a sandbox (Python) |
| `images/` | The two container images: server and sandbox |
| `deploy/` | The deployment bundle: compose files and `.env.example` |
| `examples/` | Example agents and environments |
| `e2e/` | End-to-end test scripts |
| `docs/` | User documentation and design documents |
| `.github/` | The CI, image, release and deploy workflows |
| `VERSION` | The one version of the CLI, the images and the bundle |
| `SPEC.md` | What Bob OS is: the guiding document |
| `IMPLEMENTATION.md` | How the work is done |
| `research/` | Research on Claude Managed Agents and Omnara |
