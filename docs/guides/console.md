# The console

The console is the web UI of Bob OS. It does the same work as the `bobos` CLI, through the same API: start and follow sessions, answer approvals, edit agents and environments, manage memory stores and secrets, and see the usage. The server serves it at `/console/`.

![The Home page](../images/console-home.png)

## Open it

From a machine where the CLI is logged in to the server:

```bash
bobos console
```

Your browser opens the console, signed in with the API token of the current server. The token travels in the URL fragment (`#token=...`), which the browser never sends to the server. The console keeps the token in the browser tab and removes it from the address bar.

`bobos console --print` prints the URL instead. The URL contains the token: do not share it. You can load that URL in a tab where the console is already open: the console signs in with the new token. For another local stack add `--stack <name>`, and for another server `--server <name>`.

Without the CLI, open `<server-url>/console/` and paste the token when the console asks for it: the installation key, your admin key or your project key (see [Projects and members](projects-and-members.md)). **Sign out**, at the bottom right, removes the token from the tab.

The status bar at the bottom shows, from left to right: the health of the server, its version, the project, who you are (your member name and role, or `installation key`), the stack, and the sandbox backend. Each item has an icon and a tooltip. With an admin key or the installation key, a click on the project opens the list of projects, and you switch the project there.

Every table shows 25 rows a page. The header row stays in place while the rows scroll, and the arrows below the table move between pages. A table is as tall as its rows. On the list pages (Sessions, Agents, Environments, Deployments, Memory, Members) a long table stops at the bottom of the window, and only its rows scroll. The arrows appear only when there is more than one page. A list page remembers its page and how far you scrolled, and the Sessions page also remembers its filters: open a row, go back, and you are where you were. This lasts as long as the browser tab. To scroll with the keyboard, click the table or move to it with Tab, then use the arrow keys or Page Up and Page Down.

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

**Sessions** lists every session of the project with its state, agent, turns and cost. **Started by** names the member who started each session, and **Mine** shows only your own. Forks are listed under the session they were forked from: a session with forks shows how many it has, and its arrow shows or hides them. A fork whose original is not in the list is shown on its own. A group of sessions moves to the top when any session in it changes, and it counts as one row for the pages. **Load at most** sets how many of the newest sessions the console loads; the pages divide those. **New session** asks for the agent, the environment, the repository and the first message. With a repository, it also asks what Bob can push, and it shows if the vault has a `GIT_TOKEN`. **Memory stores** attaches up to 8 memory stores, each **Read and write** or **Read only**.

Open a session to work with it:

![A session that waits for an approval](../images/console-session-approval.png)

- **Transcript** shows your messages, Bob's messages, the plan and the tool calls. An approval request shows the tool and its input, with **Allow** and **Deny**.
- **Changes** shows the changed files and the diff, with **Download patch**.
- **Event log** is the full log. **Follow new events** keeps it live.
- **Raw JSON** shows the API data.
- The box at the bottom sends the next message. **Interrupt** stops the running turn. Only the member who started the session can send messages. In a session that another member started, the box is replaced by the notice `Only <name> can send messages to this session.`
- An action that your role does not allow is disabled, and its tooltip says who can do it. A refused call shows the server's message and does not sign you out.
- The details panel, on the right, shows the session, the usage, the plan and the result, and has **Push branch**, **Fork**, **Restart**, **Archive** and **Delete**. **Fork** starts a new session from a copy of this one: its workspace, its settings and Bob's conversation. You choose the agent version (the same, the latest or another), the environment, a title and an optional first message. Clear **Copy Bob's conversation** to let Bob start a new conversation on the copied workspace. **Fork** is off while the session runs or waits for an approval. The new session opens, and its transcript and the details panel link back to the original. **Restart** stops a running turn, clears a run that a failed turn left behind, and leaves the session idle. You can choose another agent version for the next turns, and, in your own session, a message that starts a turn at once. **Delete** removes the session for good, with its events, result and workspace, after you confirm. **Details** at its top hides the panel and shows it again. The panel is shown when you open a session for the first time, and the browser remembers your choice for each session.

## Agents

**Agents** lists the agents with their version. Open one to see its instructions, mode and tools, platform settings, MCP servers, hooks, files, versions and sessions. **Start session** starts a session with it.

**Create agent** opens the new-agent page. It has two ways to make the agent:

- **Fill in a form**: the agent's name, description and instructions under **Basics**, then the folded sections **Tools and approval** (the tool groups, who approves a risky action, and the start mode), **Limits**, **Secrets**, **MCP servers and hooks** (written as YAML) and **Files**. The card on the right sums up what you filled in.
- **Template or file**: start from an example of the repository (`hello`, `app-builder`, `pr-reviewer`, or a short starter), or open your own `agent.md` or agent folder. The editor shows `agent.md` and each other file of the agent in its own tab, with **+ Add file**.

The two are views of the same agent: switch at any time, and the other view shows your changes. Settings that the form does not show, such as skills, subagents and rules, stay as they are. A moment after each edit, the console asks the server for a dry run, the same as `bobos apply --dry-run`, and shows what **Create agent** will do. When the server refuses the agent, its message shows next to the field it is about, and **Create agent** stays off until you fix it.

**Edit**, on an agent's page, opens the same page with the agent filled in, as **Form** and **agent.md**. The name cannot change. **Save** stores a new version, and it stays off while nothing changes. **Reset** goes back to the stored agent.

![The new-agent form](../images/console-agent-form.png)

## Environments

**Environments** lists the environments with their status and image. Open an environment to see its packages, variables and secrets, network rules and, after a failed build, the build log.

![The Environments page](../images/console-environments.png)

**Create environment** opens the new-environment page. As for agents, **Fill in a form** and **Template or file** are two views of the same environment:

- The form has **General** (the name and a description), **Networking** (**Unrestricted**, or **Limited** with the allowed hosts, one per line), **Packages** (apt, pip and npm), **Variables and secrets**, and **Base image**.
- **Template or file** starts from an example (`python-dev`, `node-gh`, or a short starter) or from your own `.yaml` file, and shows the YAML that `bobos apply` reads.

A dry run after each edit says what **Create environment** will do, for example that the server builds an image for the packages, and shows the server's warnings. A server error shows next to its field. **Edit**, on an environment's page, opens the same page with the environment filled in. The default environment cannot be changed.

![The new-environment form](../images/console-environment-form.png)

## Deployments

**Deployments** lists the agents that run on a schedule, one row each: **Enabled**, the name, the cron expression with the offset of its time zone, the agent and its version, the next run and the last change. The **Enabled** switch pauses and unpauses a deployment. Its owner and every admin can use it. Open a deployment to see its message, its next runs and its runs, and to run, pause or archive it.

**Create deployment** opens a panel beside the table. Fill in the name, the cron expression (or pick a preset), the agent and the environment, the first message, an optional context (a JSON object that each run adds to its first message; **Format** indents it), an optional description and the time zone. A few moments after each edit, the panel shows the next three runs, or the server's reason why the deployment cannot apply. When the name is taken, the panel says so: **Create** then updates that deployment. **Memory stores (optional)** attaches memory stores to each run, as the `memory_stores` key does. **Advanced configuration** holds the agent version (by default the latest one), a repository, its branch and the push rule. **Edit**, on a row or on a deployment's page, opens the same panel with the deployment's settings, for its owner and admins. The name cannot change. Before you save, the panel lists what will change, and when you are not the owner it says that you become the owner: the runs then start as you and use your secrets. **Create** and **Save** do what `bobos apply` does with a `deployments/<name>.md` file; see [Scheduled deployments](scheduled-deployments.md).

## Memory

**Memory** lists the memory stores of the project with their number of memories. **Status** shows active, archived or all stores. **Create memory store** asks for a name and a description; Bob reads the description in every session that attaches the store.

Open a store to browse its memories as a tree of files. Select a file to read it, **Edit** it or **Delete** it. **Add memory** creates one. **History** lists the versions of a memory, with the session or member that made each, and **Store history** lists every change of the store. **Restore** makes an old version current again; **Redact** removes an old version's content for good (admins). The actions menu archives the store, or deletes it (admins). An archived store is read only. A session's page shows its attached stores, and its transcript shows what Bob OS saved, refused or dropped in a conflict, with links to the memories. See [Memory stores](memory.md).

## Apply

**Apply** does what `bobos apply <path>` does. Drop a folder or files on the page, or use **Choose a folder** or **Choose files**. It accepts an agent folder, an `agent.md`, an environment `.yaml` or a project folder. The console reads the files in your browser, shows the plan, and applies it when you confirm. **Wait for the environments** follows the image builds.

## Secrets

**Secrets** sets a secret (a name and a value), lists the names with the time of the last change, and deletes a secret. A value cannot be read back.

The page has two lists. **My secrets** are your member secrets: only the sessions that you start use them. **Project secrets** are for every session of the project. **Store in** chooses the list for a new secret. A member sees the names of the project secrets and cannot change them. See [Secrets](secrets.md#project-secrets-and-member-secrets).

![The Secrets page in the Bob Light theme](../images/console-secrets-light.png)

## Usage

**Usage** shows the cost and the sessions per day, and the cost per agent, as `bobos usage` does. **Cost per member** shows the cost of the last 14 days for each member who started sessions, like the `MEMBER` table of `bobos usage`.

## Members

**Members** is for an admin. It lists the keys of the project with their role, prefix, last use and status. **New key** asks for a name; the new key is a member of the project. Admin keys are made with `bobos admins create`. The console shows the token once, with **Copy**, and the `bobos login` command for the member. **Revoke** stops a key at once; its sessions and secrets stay.

## Projects

With an admin key or the installation key, the menu has a **Project** list. It switches the console to another project. The browser tab keeps the choice. **New project…** at the end of the list creates a project. With a project key, the console works in that key's project and has no list.

A link can name the project of the page that it opens: `<server-url>/console/sessions/<session-id>?project=bots` opens that session in the project `bots`. The tab keeps the project as its choice, and the console removes `?project=` from the address bar. In a new tab, the console first asks for the token. With a project key, the key's own project wins. The GitHub issue bot in `examples/github-issue-bot/` posts such links.

## Platform

**Platform** is shown only with an admin key or the installation key. It shows the server's status: API address, health, database, engine, version, sandbox image and backend, as `bobos status` does.

## What the console cannot do

The console works only through the API. It cannot start, stop or upgrade the stack: use `bobos local up`, `bobos local down` and `bobos local upgrade` on your machine, or the operator's compose commands on a server.

## The menu

In the expanded menu, the button at the top, beside the Bob OS name, collapses the menu to a rail of icons. The collapsed rail shows only the Bob logo at the top. Click the logo to expand the menu again. The browser remembers your choice.

## Themes

The list at the bottom of the menu switches between **Bob Dark** and **Bob Light**. Expand the menu to see it. The browser remembers your choice.
