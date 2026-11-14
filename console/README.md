# Bob OS console

The console is the web UI of Bob OS. It opens on **Home**: what needs you now (approvals with Allow and Deny, sessions that stopped, a missing `BOB_API_KEY`, failed environment builds), the key numbers, quick actions with keyboard shortcuts (`n` new session, `a` create agent, `f` apply files, `s` add secret, `l` open the latest session), live activity, the agents, and a 14-day chart. With no agents and no sessions, Home is a three-step guide. Beyond Home it does what the `bobos` CLI does: agents, environments, secrets, sessions (live chat, approvals, interrupt, changes, event log), apply from files, usage, and the stack status. It uses the same `/v1` API as the CLI.

## Open it

The server serves the console at `/console/`. Open it with:

```bash
bobos console
```

This opens your browser with the API token in the URL fragment. The console keeps the token in the browser tab (sessionStorage) and removes it from the address bar. `bobos console --print` prints the URL instead. Without a token, the console asks you to paste one.

Starting and stopping the stack stays in the terminal: `bobos up` and `bobos down`.

## Develop it

You need Node 22 and a running stack. The dev server forwards API calls to the stack at `http://127.0.0.1:7730` (set `BOBOS_DEV_API` for another one).

```bash
npm install
npm run dev        # http://127.0.0.1:5173/console/
npm test           # unit tests (vitest)
npm run build      # type check and build to dist/
```

Open `http://127.0.0.1:5173/console/#token=<token>` with the token of that stack (`bobos console --print` prints it with the stack's own address).

The server image builds the console itself (`images/server/Containerfile`). To serve a local build from a server on the host, set `BOBOS_CONSOLE_DIR` to `console/dist`.

## Layout

| Path | What it is |
|---|---|
| `src/theme/themes.ts` | The design tokens, as named themes. "Bob Dark" comes from Bob's VS Code theme. "Bob Light" is derived from IBM Carbon, because Bob has no light theme. |
| `src/lib/` | The API client, the event stream reader, the agent manifest, the folder loader for apply, the diff parser, the usage totals. |
| `src/pages/` | One file per area. |
| `src/assets/bob-logo.png` | The Bob logo, copied unchanged from `bob/bob-extension/assets/icons/icon-bob.png` in the Bob monorepo. It is white only, so the console draws it through a CSS mask in the theme's logo color. `public/favicon.png` is the same logo on Bob navy. |
| `tests/` | Unit tests. |
