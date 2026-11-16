# The console

The console is the web UI of Bob OS. It does the same work as the `bobos` CLI, through the same API: start and follow sessions, answer approvals, edit agents and environments, manage secrets, and see the usage. The server serves it at `/console/`.

![The Home page](../images/console-home.png)

## Open it

From a machine where the CLI is logged in to the server:

```bash
bobos console
```

Your browser opens the console, signed in with the API token of the current server. The token travels in the URL fragment (`#token=...`), which the browser never sends to the server. The console keeps the token in the browser tab and removes it from the address bar.

`bobos console --print` prints the URL instead. The URL contains the token: do not share it. You can load that URL in a tab where the console is already open: the console signs in with the new token. For another local stack add `--stack <name>`, and for another server `--server <name>`.

Without the CLI, open `<server-url>/console/` and paste the token when the console asks for it: the installation key or your project key (see [Projects and members](projects-and-members.md)). **Sign out**, at the bottom right, removes the token from the tab.

The status bar at the bottom shows, from left to right: the health of the server, its version, the project, who you are (your member name and role, or `installation key`), the stack, and the sandbox backend. Each item has an icon and a tooltip. With the installation key, a click on the project opens the list of projects, and you switch the project there.

## Home

Home shows first what needs you:

- approval requests, with **Allow**, **Deny** and **Open**,
- sessions that stopped on an error,
- a missing `BOB_API_KEY`,
- environments whose build failed.

Below are the key numbers (running sessions, sessions and cost today, cost of the last 7 days, agents, environments), quick actions, the live activity, the agents, and a chart of the last 14 days. On a new installation with no agents and no sessions, Home is a three-step guide instead.

Keyboard shortcuts on Home:

| Key | Action |
|---|---|
| `n` | New session |
| `a` | Create agent |
| `f` | Apply files |
| `s` | Add secret |
| `l` | Open the latest session |

## Sessions

**Sessions** lists every session of the project with its state, agent, turns and cost. **Started by** names the member who started each session, and **Mine** shows only your own. **New session** asks for the agent, the environment, the repository and the first message. With a repository, it also asks what Bob can push, and it shows if the vault has a `GIT_TOKEN`.

Open a session to work with it:

![A session that waits for an approval](../images/console-session-approval.png)

- **Transcript** shows your messages, Bob's messages, the plan and the tool calls. An approval request shows the tool and its input, with **Allow** and **Deny**.
- **Changes** shows the changed files and the diff, with **Download patch**.
- **Event log** is the full log. **Follow new events** keeps it live.
- **Raw JSON** shows the API data.
- The box at the bottom sends the next message. **Interrupt** stops the running turn. Only the member who started the session can send messages. In a session that another member started, the box is replaced by the notice `Only <name> can send messages to this session.`
- An action that your role does not allow is disabled, and its tooltip says who can do it. A refused call shows the server's message and does not sign you out.
- The details panel, on the right, shows the session, the usage, the plan and the result, and has **Push branch**, **Archive** and **Delete**. **Delete** removes the session for good, with its events, result and workspace, after you confirm. **Details** at its top hides the panel and shows it again. The panel is shown when you open a session for the first time, and the browser remembers your choice for each session.

## Agents

**Agents** lists the agents with their version. Open one to see its instructions, mode and tools, platform settings, MCP servers, hooks, files, versions and sessions. **Start session** starts a session with it.

**New agent** and **Edit** open the manifest editor: `agent.md` and each file of the agent in its own tab, and **+ Add file**. **Preview changes** shows what apply will change, the same as `bobos apply --dry-run`. **Apply** stores a new version.

![The agent editor after Preview changes](../images/console-agent-editor.png)

## Environments

**Environments** lists the environments with their status and image. **New environment** and **Edit** open the environment YAML, with **Preview changes** and **Apply**. Open an environment to see its packages, variables and secrets, network rules and, after a failed build, the build log.

![The Environments page](../images/console-environments.png)

## Deployments

**Deployments** lists the agents that run on a schedule, one row each: **Enabled**, the name, the cron expression with the offset of its time zone, the agent and its version, the next run and the last change. The **Enabled** switch pauses and unpauses a deployment. Its owner and every admin can use it. Open a deployment to see its message, its next runs and its runs, and to run, pause or archive it.

**Create deployment** opens a panel beside the table. Fill in the name, the cron expression (or pick a preset), the agent and the environment, the first message, an optional context (a JSON object that each run adds to its first message; **Format** indents it), an optional description and the time zone. A few moments after each edit, the panel shows the next three runs, or the server's reason why the deployment cannot apply. When the name is taken, the panel says so: **Create** then updates that deployment. **Advanced configuration** holds the agent version (by default the latest one), a repository, its branch and the push rule. **Edit**, on a row or on a deployment's page, opens the same panel with the deployment's settings, for its owner and admins. The name cannot change. Before you save, the panel lists what will change, and when you are not the owner it says that you become the owner: the runs then start as you and use your secrets. **Create** and **Save** do what `bobos apply` does with a `deployments/<name>.md` file; see [Scheduled deployments](scheduled-deployments.md).

## Apply

**Apply** does what `bobos apply <path>` does. Drop a folder or files on the page, or use **Choose a folder** or **Choose files**. It accepts an agent folder, an `agent.md`, an environment `.yaml` or a project folder. The console reads the files in your browser, shows the plan, and applies it when you confirm. **Wait for the environments** follows the image builds.

## Secrets

**Secrets** sets a secret (a name and a value), lists the names with the time of the last change, and deletes a secret. A value cannot be read back.

The page has two lists. **My secrets** are your member secrets: only the sessions that you start use them. **Project secrets** are for every session of the project. **Store in** chooses the list for a new secret. A member sees the names of the project secrets and cannot change them. See [Secrets](secrets.md#project-secrets-and-member-secrets).

![The Secrets page in the Bob Light theme](../images/console-secrets-light.png)

## Usage

**Usage** shows the cost and the sessions per day, and the cost per agent, as `bobos usage` does. **Cost per member** shows the cost of the last 14 days for each member who started sessions, like the `MEMBER` table of `bobos usage`.

## Members

**Members** is for an admin of the project. It lists the keys of the project with their role, prefix, last use and status. **New key** asks for a name and a role. The console shows the token once, with **Copy**, and the `bobos login` command for the member. **Revoke** stops a key at once; its sessions and secrets stay.

## Projects

With the installation key, the menu has a **Project** list. It switches the console to another project. The browser tab keeps the choice. **New project…** at the end of the list creates a project. With a project key, the console works in that key's project and has no list.

## Platform

**Platform** is shown only with the installation key. It shows the server's status: API address, health, database, engine, version, sandbox image and backend, as `bobos status` does.

## What the console cannot do

The console works only through the API. It cannot start, stop or upgrade the stack: use `bobos local up`, `bobos local down` and `bobos local upgrade` on your machine, or the operator's compose commands on a server.

## The menu

In the expanded menu, the button at the top, beside the Bob OS name, collapses the menu to a rail of icons. The collapsed rail shows only the Bob logo at the top. Click the logo to expand the menu again. The browser remembers your choice.

## Themes

The list at the bottom of the menu switches between **Bob Dark** and **Bob Light**. Expand the menu to see it. The browser remembers your choice.
