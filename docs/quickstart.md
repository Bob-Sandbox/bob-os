# Quickstart

At the end of this page, Bob OS runs on your machine and you have a finished session: Bob has read a GitHub repository in a sandbox and answered a question about it. It takes about 15 minutes, most of it the first image download.

We do this in four parts: install the CLI, start Bob OS, run the smallest agent, and stop.

## What you need

| Item | Check |
|---|---|
| Node 22 or later | `node --version` prints `v22` or higher. |
| Podman 4.9 or later, running | `podman info` prints no error. On macOS, start the machine first with `podman machine start`. Docker with the compose plugin also works. |
| A compose provider | `podman compose version` (or `docker compose version`) prints a version. If it fails, install `podman-compose` or Docker Compose. |
| Access to the private Bob OS repository and images | Your GitHub account is a member of the `Bob-Sandbox` organization: you can open github.com/Bob-Sandbox/bob-os. If not, ask an owner of the organization. |
| A GitHub token with the `read:packages` scope | A classic token from GitHub's **Settings > Developer settings > Personal access tokens**. Podman uses it to pull the images. |
| The GitHub CLI, signed in | `gh auth status` shows your account. |
| A checkout of this repository, for the example agents | `git clone https://github.com/Bob-Sandbox/bob-os.git && cd bob-os`. Run the commands below from its root. |
| A Bob API key | The key that Bob Shell uses, from your Bob account. Bob OS gives it to Bob in each sandbox: the container where a session runs. |

Bob OS uses port 7700 on `127.0.0.1` (`bobos local up --port <port>` picks another) and names everything it creates `bobos-...`. It does not touch your other containers. The [Overview](overview.md) explains the terms agent, session, sandbox and vault.

## Install the CLI

Download the CLI package of the latest release and install it:

```bash
gh release download --repo Bob-Sandbox/bob-os --pattern 'bobos-*.tgz'
npm install -g ./bobos-*.tgz
```

`bobos --cli-version` now prints the version you installed.

> **Note:** To install from a checkout of this repository instead, run `cd cli && npm ci && npm run build && npm link`.

## Start Bob OS

Sign in to the GitHub container registry once. Use your GitHub user name, and paste the `read:packages` token when Podman asks for the password:

```bash
podman login ghcr.io -u <your-github-user>
```

With Docker, run `docker login ghcr.io -u <your-github-user>` instead. `bobos` uses `podman compose` when it works, else `docker compose`.

Start the stack:

```bash
bobos local up
```

The command pulls the server image and the sandbox image (about 1 GB together), starts Postgres and the server, and waits until the server is healthy. It ends with:

```text
Bob OS is running at http://127.0.0.1:7700 (server "local").

Next:
  bobos secrets set BOB_API_KEY        store your Bob API key in the vault
  bobos apply ./my-agent               create an agent from its folder
  bobos sessions start <agent> --message "..."
```

`bobos local up` also saved the server as `local` with its API token, so the next commands need no login.

### Build the images from source instead

If you cannot pull the images, build them from a checkout of this repository. This takes several minutes the first time:

```bash
bobos local up --build
```

Run it inside the checkout, or set `BOBOS_SOURCE` to the checkout's folder when the CLI was installed from the package.

## Run the smallest agent

### Store your Bob API key

Put the key in the vault. The prompt hides what you type:

```bash
bobos secrets set BOB_API_KEY
```

`bobos secrets list` shows `BOB_API_KEY` and when it was set. The value can never be read back.

### Create the agent

The `hello` agent is one file, [`examples/hello/agent.md`](../examples/hello/agent.md). From the root of your checkout, create the agent:

```bash
bobos apply examples/hello --yes
```

You see the plan and the result:

```text
+ agent hello (create)
Success: Created agent hello version 1
```

### Start a session

Give the agent a repository and a question, and attach your terminal to the session:

```bash
bobos sessions start hello --repo https://github.com/octocat/Hello-World \
    --message "What does this repository contain?" --connect
```

You see the session id, then Bob's tool calls, then Bob's answer, which names the `README` file. The first turn takes 20 to 40 seconds. Bob's words differ from run to run; the lines have this shape:

```text
Started session sesn_<id>.
Connected to sesn_<id>: agent hello, running.
you> What does this repository contain?
· running
> <tool> <input>
  ok <tool> <short result>
bob> <Bob's answer>
· turn done: end_turn, $<cost>, total $<cost>, <n> model turns, <n> tool calls, <time>, 0 files changed
· idle (end_turn)
you>
```

Each message you send starts one turn. The session is now idle and waits for you. Type another question at the `you>` prompt, or type `/detach` to leave. The session stays on the server.

## Check it works

List the sessions:

```bash
bobos sessions list
```

Your session shows `idle (end_turn)` in the `STATE` column and `1` in the `TURNS` column. To read Bob's last answer again, run `bobos sessions result <session-id>` with the id that `sessions start` printed. If the state is `idle (error)`, `bobos sessions events <session-id>` shows the error; see [Troubleshooting](troubleshooting.md).

## Stop Bob OS

Stop the stack. Your agents, sessions and secrets are kept:

```bash
bobos local down
```

`bobos local up` starts it again in a few seconds. To delete all data as well, run `bobos local down --volumes`.

## Next steps

- [Run sessions](guides/run-sessions.md): approvals, results, patches and pushing a branch.
- [Define an agent](guides/define-an-agent.md): write your own agent.
- [The examples](guides/examples.md): what each example agent does.
- [The console](guides/console.md): the same work in the browser, with `bobos console`.
- [Projects and members](guides/projects-and-members.md): share the installation with a team.
- [Troubleshooting](troubleshooting.md): if a step fails.
