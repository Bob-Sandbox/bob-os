# Troubleshooting

Find the first words of the error message. Each entry gives the cause and the fix.

Contents: starting the stack, connecting, permissions, sessions, memory stores, apply.

## Starting the stack

| Message | Cause and fix |
|---|---|
| `The registry refused the images: they are private.` | Not signed in to `ghcr.io`, or the token cannot read the packages. The user runs `podman login ghcr.io -u <github-user>` with a `read:packages` token. Or build: `bobos local up --build` in a source checkout. |
| `address already in use` (port 7700) | Another program has the port. `bobos local up --port 7710`. The stack keeps that port. |
| `The image <image> of this stack is not on this machine.` | A stack built from source lost its local image. `bobos local up --build`, or `bobos local up --pull` for the published images. |
| `The sandbox image <image> has version <x>, but this server is <y>.` | Server and sandbox image come from different releases. Sessions fail with `sandbox_version_mismatch`. The operator sets `BOBOS_SANDBOX_IMAGE` to the sandbox image of the same release, or rebuilds an environment that uses an old custom base image. |
| `server` shows `(unhealthy)` | Read `bobos local logs server --tail 100`. |

## Connecting

| Message | Cause and fix |
|---|---|
| `Cannot reach Bob OS at <url> (ECONNREFUSED). Is it running?` (exit 2) | The server is down or the URL is wrong. `bobos local status`, then `bobos local up`. For a remote server, check the URL with `bobos servers list`. |
| `No Bob OS server is selected.` | `bobos local up`, `bobos login <url>`, or `bobos servers use <name>`. |
| `There is no server named "<name>".` | Wrong `--server` or `BOBOS_SERVER`. See `bobos servers list`. |
| `You are logged out of server "<name>".` | The user runs `bobos login <url> --name <name>`, or `bobos local up` for a local stack. |
| `The server at <url> refused the token. Nothing was saved.` | Wrong or rotated token. Ask the operator for the current one. |
| `Missing or wrong bearer token` | The installation key changed, the project key was revoked, or the project was archived. Log in again with a valid key, or ask an admin. |
| `No terminal to ask for the token.` | `bobos login` ran without a terminal. The user runs it in their own terminal. |

## Permissions and projects

| Message | Cause and fix |
|---|---|
| `Only an admin can <action>; <name> is a member of project <project>` | The action needs `admin`: project secrets, keys or projects. Ask an admin. For your own secret, add `--mine`. |
| `Only <name>, who started this session, can send messages to it` | Only the starter can send or push. Start your own session. |
| `Only <name>, who started this session, or an admin can ...` | Interrupt, approvals and archive need the starter or an admin. |
| `A project key is always a member` | `bobos keys create` makes member keys only. An admin creates an admin with `bobos admins create <name>`. |
| `This key belongs to project '<project>', not '<other>'` | A project key named another project through `--project`, `BOBOS_PROJECT_NAME` or the server entry. Leave the project out. |
| `Project '<name>' not found` | The project does not exist or is archived. `bobos projects list`. |
| `bobos whoami` shows `installation` unexpectedly | `BOBOS_API_TOKEN` is set in the shell and replaces the stored key. The user unsets it. |

## Sessions

| Message or symptom | Cause and fix |
|---|---|
| `No BOB_API_KEY secret is stored for <name> or for project <project>.` | The user runs `bobos secrets set BOB_API_KEY --mine`, or an admin runs `bobos secrets set BOB_API_KEY`. |
| `Secrets not in the vault: <NAME>.` | The agent or environment names a missing secret. The user runs `bobos secrets set <NAME>`. |
| `Environment '<name>' is building` or `is failed` (`environment_not_ready`) | Only a `ready` environment can be used. `bobos environments get <name>` shows the status and the build log. |
| `environment_archived` | The environment was archived. Apply its file again, or use another environment. |
| Session is `idle (error)` | `bobos sessions events <id> -o json | jq '.events[] | select(.type == "session.error") | .data.message'` gives the error. Send a message to try again; the workspace is kept. `Invalid or expired API key` means the user must set `BOB_API_KEY` again. |
| `Bob could not resume this session's conversation` | Bob lost or still locks its conversation. Send the next message: it starts a new Bob conversation in the same workspace. Bob does not remember the earlier turns; files and branch are unchanged. |
| Stop reason `cancelled` and nobody interrupted | The sandbox stopped the turn, often because the machine is short of memory. The warning is under the `turn.completed` line. Run fewer sessions at once, or give the machine more memory. |
| `�` in a tool result or a message | The text had a NUL character (binary output, `/proc/<pid>/cmdline`, `find -print0`). The database cannot store a NUL, so Bob OS shows `�` in its place. Nothing to fix. |
| `warning: Bob OS could not store an event of this turn and left it out` | The database refused one event. The turn went on; only that event is missing. The server log has the error. |
| `Bob OS could not store the end of this turn` | The session is `idle (error)`. The usage counts the turn, but its answer and changed-file list are not stored. The workspace is kept. Send the next message. |
| `[TIMED OUT after <n>s]` in a tool result | Bob Shell ended a long command (default 30 s, at most 270 s). Tell Bob in the message how long the command takes, or to run it in the background and read its output file. |
| `The session is working on a turn` (`session_busy`) | `bobos sessions send` and `bobos sessions push` need an idle session. Wait, or `bobos sessions interrupt <id>`. |
| `SessionBusyError: Session <id> already has run <run-id> in flight` on an idle session | An earlier turn failed on the server and left its run in flight. Send the message again: the server clears the stale run and starts the turn. `bobos sessions interrupt <id>` or `bobos sandboxes stop <id>` also clear it. On Bob OS 0.5.4 and earlier, only a server restart clears it. |
| `Approval <id> is not pending on this session` | Already answered, or the turn ended. `bobos sessions get <id>`. |
| `push_not_allowed` | The session is read-only (`--push off`). |
| `too_many_sandboxes` | The server runs its maximum number of sandboxes. Wait for other turns to end. |

## Memory stores

| Message or symptom | Cause and fix |
|---|---|
| `Memory store '<name>' not found` or `is archived` | The store is missing or archived; an archived store cannot be attached. `bobos memory list --all`. |
| `memory_unsupported` | The server uses the `agno` sandbox backend. Memory stores need the native backend. Ask the operator. |
| `! memory <store>: refused <path> (<reason>)` in the events | Bob OS did not save that change. `read_only`: the store is attached read only or archived. Other reasons: [memory.md](memory.md#events). |
| `! memory <store>: conflict on <path>` | The store changed first and kept its version. Read it with `bobos memory cat <store> <path>`. |
| `store_in_use` on `bobos memory delete` | A session that is not ended has the store. Archive those sessions, or archive the store instead. |

## Apply and output

| Message | Cause and fix |
|---|---|
| `apply needs confirmation.` | No terminal. Add `--dry-run` to see the plan, or `--yes` after the user agrees. |
| `unknown command 'list'` | `--json` stood before the command. Put it after: `bobos agents list --json`. |
| `unknown manifest key`, `uses 'model'`, `is a symbolic link to <path>, outside the agent folder` | Agent manifest errors. Use the build-bobos-agent skill. |
