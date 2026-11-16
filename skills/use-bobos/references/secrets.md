# Secrets and the vault

Contents: how a value gets in, names and values, project and member secrets, which secrets a sandbox gets, `BOB_API_KEY`, `GIT_TOKEN`, redaction.

The vault stores credentials that sessions need. Agents and environments name a secret, never its value. A value can be set and deleted, never read back, by the CLI or the console.

## How a value gets in

The value is never a command argument and is never printed. It comes from one of three places:

| Source | Command (the user types it) |
|---|---|
| A hidden prompt | `bobos secrets set BOB_API_KEY` |
| Standard input | `printf %s "$TOKEN" \| bobos secrets set GIT_TOKEN` |
| An environment variable | `bobos secrets set BOB_API_KEY --from-env BOB_API_KEY` |

Without a terminal, `bobos secrets set` reads stdin, and empty stdin gives `The value is empty. Nothing was stored.` So you cannot set a secret for the user. Give them the command and wait until they say it is done. Then check with `bobos secrets list`.

| Rule | Detail |
|---|---|
| Name | `[A-Z][A-Z0-9_]*`: capital letters, digits and `_`, starting with a letter. |
| Value | At least 8 characters, at most 64 KB. A shorter value is refused, because redaction would hit ordinary words. |

Setting a name again replaces the value. Each turn reads the vault when it starts, so a new value takes effect with the next turn.

## Project secrets and member secrets

| Kind | Who sets it | Used by |
|---|---|---|
| Project secret (no `--mine`) | An admin | Every session of the project |
| Member secret (`--mine`) | Each member for themselves | Only the sessions that this member started |

For each name, a session uses the member secret of the member who started it, else the project secret. It never uses another member's secret. `bobos secrets list` lists project secret names; `bobos secrets list --mine` lists your own. `bobos secrets delete <NAME>` and `bobos secrets delete <NAME> --mine` delete without a prompt: confirm with the user first.

A member who tries to set a project secret gets `Only an admin can set project secrets (set your own with --mine); <name> is a member of project <project>`.

## Which secrets a sandbox gets

| Secret | When |
|---|---|
| `BOB_API_KEY` | Always. Bob calls its model service with it. |
| The names in the agent's `secrets` | For that agent. |
| The names in the environment's `secrets` | For that environment. |

A session does not start when one of them is missing:

```text
Error: No BOB_API_KEY secret is stored for eve or for project payments. Run: bobos secrets set BOB_API_KEY --mine (your own key), or: bobos secrets set BOB_API_KEY (the key of the project)
Error: Secrets not in the vault: DOCS_TOKEN. Run: bobos secrets set DOCS_TOKEN
```

## `BOB_API_KEY`

Every session needs it. A turn uses the key of the member who started the session, else the project key. The Bob credits of a turn go to that key's owner. In a project with several members, each member usually stores their own with `--mine`.

## `GIT_TOKEN`

Used to clone private repositories, to push, and to open pull requests. It never enters the sandbox: a git proxy beside each turn adds it to the session repository's requests and applies the session's push rule. For a git host that wants a user name other than `x-access-token`, also store `GIT_USERNAME`. Recommend a fine-grained token that reaches only the repositories given to agents: with push rule `all`, Bob can do whatever the token permits in that repository.

## Redaction

Bob OS replaces every stored value with `[secret:NAME]` in everything a session reports: messages, tool calls and results, titles and approval requests. It uses every project secret and every member secret of the session's starter. Redaction matches the exact value only; a changed form, such as base64, is not replaced.

Redaction protects the log, not the sandbox. Inside the sandbox, Bob and every program it runs can read the secrets the sandbox gets. The environment's network rules are the main control on where a value can go.
