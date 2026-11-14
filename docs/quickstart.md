# Quickstart

At the end of this page, Bob OS runs on your machine and you have a finished session: Bob has read a GitHub repository in a sandbox and answered a question about it. It takes about 15 minutes, most of it the first image download.

We do this in four parts: install the CLI, start Bob OS, run the smallest agent, and stop.

## What you need

| Item | Check |
|---|---|
| Node 22 or later | `node --version` prints `v22` or higher. |
| Podman 4.9 or later, running | `podman info` prints no error. On macOS, start the machine first with `podman machine start`. Docker with the compose plugin also works. |
| A compose provider | `podman compose version` (or `docker compose version`) prints a version. |
| Read access to the Bob OS images | A GitHub account in the `Bob-Sandbox` organization, and a GitHub token with the `read:packages` scope. The images are private. |
| A Bob API key | The key you use for Bob Shell. |

Bob OS uses port 7700 on `127.0.0.1` and names everything it creates `bobos-...`. It does not touch your other containers.

## Install the CLI

Download the CLI package of the release and install it:

```bash
gh release download v0.2.0 --repo Bob-Sandbox/bob-os --pattern 'bobos-0.2.0.tgz'
npm install -g ./bobos-0.2.0.tgz
```

`bobos --cli-version` now prints `0.2.0`.

> **Note:** To install from a checkout of this repository instead, run `cd cli && npm ci && npm run build && npm link`.

## Start Bob OS

Sign in to the GitHub container registry once. Use your GitHub user name, and paste the token when Podman asks for the password:

```bash
podman login ghcr.io -u <your-github-user>
```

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

The `hello` agent is one file, [`examples/hello/agent.md`](../examples/hello/agent.md). Get the examples with a checkout of this repository, then create the agent:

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

The session is now idle and waits for you. Type another question at the `you>` prompt, or type `/detach` to leave. The session stays on the server.

## Check it works

List the sessions:

```bash
bobos sessions list
```

Your session shows the state `idle (end_turn)` and one turn. To read Bob's last answer again, copy the id and run `bobos sessions result <session-id>`.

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
- [Troubleshooting](troubleshooting.md): if a step fails.
