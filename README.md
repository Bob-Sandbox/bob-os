# Bob OS

Bob OS (Bob Managed Agents) runs custom IBM Bob agents as autonomous agents, on infrastructure you host. You define an agent in one Markdown file with a YAML header, in the formats Bob already uses. Bob OS runs each session of that agent in its own sandbox container, keeps the full event log, asks you before sensitive actions, and gives you the answer and the changes as a patch or a branch. You use it from the `bobos` CLI or from the web console.

**Status:** private: the repository, the images and the releases need access to the `Bob-Sandbox` organization. Tested on macOS with Podman.

![The Bob OS console: the Home page with an approval request, the key numbers and the live activity](docs/images/console-home.png)

## Quickstart

You need Node 22 or later, Podman (or Docker) with compose, a GitHub token with `read:packages`, and a Bob API key.

```bash
gh release download --repo Bob-Sandbox/bob-os --pattern 'bobos-*.tgz'
npm install -g ./bobos-*.tgz
podman login ghcr.io -u <your-github-user>
bobos local up
bobos secrets set BOB_API_KEY
bobos apply examples/hello --yes
bobos sessions start hello --repo https://github.com/octocat/Hello-World \
    --message "What does this repository contain?" --connect
```

`bobos console` opens the web console. `bobos skills install` teaches your coding agent (Claude Code, Cursor, Codex) to use Bob OS. To build the images from this checkout instead of pulling them, run `bobos local up --build`. The [Quickstart](docs/quickstart.md) explains each step.

## Documentation

| You want to | Read |
|---|---|
| Understand what Bob OS is | [Overview](docs/overview.md) |
| Try it on your machine | [Quickstart](docs/quickstart.md) |
| Define an agent | [Define an agent](docs/guides/define-an-agent.md) |
| Configure an environment | [Configure an environment](docs/guides/configure-an-environment.md) |
| Run sessions | [Run sessions](docs/guides/run-sessions.md) |
| Drive a session from `acpx`, an editor or another agent | [Use Bob OS from an ACP client](docs/guides/acp.md) |
| Run an agent on a schedule | [Scheduled deployments](docs/guides/scheduled-deployments.md) |
| Use the console | [The console](docs/guides/console.md) |
| Give each team a project and each member a key | [Projects and members](docs/guides/projects-and-members.md) |
| Deploy on a server | [Deploy on a server](docs/operate/deploy.md) |
| Test everything | [Test everything from scratch](docs/guides/test-from-scratch.md) |

[All documentation](docs/README.md) also lists the reference pages, security and troubleshooting.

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
