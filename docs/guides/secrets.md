# Secrets

The vault holds the credentials that sessions need, such as your Bob API key. You store a value once under a name. Agents and environments name the secret, never the value. A value can be set and deleted, but never read back.

## Set a secret

The value comes from one of three places. It is never a command argument and is never printed.

A hidden prompt, when you type the value:

```bash
bobos secrets set BOB_API_KEY
```

Standard input, for scripts:

```bash
printf %s "$TOKEN" | bobos secrets set GIT_TOKEN
```

An environment variable:

```bash
bobos secrets set BOB_API_KEY --from-env BOB_API_KEY
```

Each prints `Success: Stored secret <NAME>.` Setting a name again replaces the value.

| Rule | Detail |
|---|---|
| Name | Capital letters, digits and `_`, starting with a letter: `[A-Z][A-Z0-9_]*`. |
| Value | At least 8 characters and at most 64 KB. |

A shorter value is refused:

```text
Error: Secret value must be at least 8 characters: every stored value is replaced with [secret:NAME] wherever it appears, and a short one would also hit ordinary words
```

## List and delete

```bash
bobos secrets list
```

```text
  NAME          UPDATED
 ────────────────────────
  BOB_API_KEY   2m ago
  DEMO_TOKEN    just now
```

```bash
bobos secrets delete DEMO_TOKEN
```

In the console, the **Secrets** page does the same: set a name and a value, see the names, delete.

## Project secrets and member secrets

The vault of a [project](projects-and-members.md) has two kinds of secrets:

| Kind | Who sets it | Which sessions use it |
|---|---|---|
| Project secret | An admin of the project, without `--mine` | Every session of the project. |
| Member secret | Each member for themselves, with `--mine` | Only the sessions that this member started. |

Store your own secret with `--mine`. `secrets list --mine` and `secrets delete <NAME> --mine` work the same way:

```bash
bobos secrets set BOB_API_KEY --mine
```

At the start of each turn, Bob OS takes each name that the turn needs. It uses the member secret of the member who started the session. If that member has none, it uses the project secret. A member secret of another member is never used.

A member sees the names of the project secrets, and cannot set or delete them:

```text
Error: Only an admin of project payments can set project secrets (set your own with --mine); eve is a member
```

## Which secrets a sandbox gets

A sandbox gets these secrets as environment variables, and no others. `GIT_TOKEN` is not among them: it goes to the turn's git proxy (see below).

| Secret | When |
|---|---|
| `BOB_API_KEY` | Always. Bob calls its model service with it. |
| The names in the agent's `secrets` | Always, for that agent. |
| The names in the environment's `secrets` | Always, for that environment. |

A session does not start when a named secret is missing:

```text
Error: No BOB_API_KEY secret is stored for eve or for project payments. Run: bobos secrets set BOB_API_KEY --mine (your own key), or: bobos secrets set BOB_API_KEY (the key of the project)
Error: Secrets not in the vault: DOCS_TOKEN. Run: bobos secrets set DOCS_TOKEN
```

## `BOB_API_KEY`

Every session needs it. Each turn uses the value that is in the vault when the turn starts, so a new key takes effect with the next turn. A turn uses the `BOB_API_KEY` of the member who started the session, else the project's `BOB_API_KEY`. The Bob credits of a turn go to the owner of that key. For this reason only the member who started a session can send it a message.

## `GIT_TOKEN`

Bob OS uses `GIT_TOKEN` to clone a private repository, to push, and to open pull requests on GitHub. The token never enters the sandbox: each turn of a session with a repository has a git proxy beside the sandbox that adds the token to the session repository's git requests, and Bob's `git push` goes through it. The proxy applies the session's push rule (`--push`, default `branches`). For a git host that wants another user name than `x-access-token`, also store `GIT_USERNAME`. A member can store their own token with `bobos secrets set GIT_TOKEN --mine`: their sessions then use it before the project's `GIT_TOKEN`. See [Security](../security.md#the-repository).

> **Warning:** The proxy uses the token for everything the push rule allows. With `--push all`, Bob can do whatever the token permits in the session's repository. Store a token with only the access that these sessions need, for example a fine-grained token for the repositories you give to agents.

## Redaction

Bob OS replaces secret values with `[secret:NAME]` in everything a session reports: messages, tool calls and results, titles and approval requests. It replaces every project secret and every member secret of the member who started the session. The value never reaches the event log. A message that contains the value of `DEMO_TOKEN` is stored like this:

```text
you> Repeat this text exactly: [secret:DEMO_TOKEN]
```

Redaction is the reason for the 8-character minimum: a short value would also replace ordinary words.

Redaction matches the exact value only. A changed form of the value, for example the value in base64, reversed, or split by other text, is not replaced and reaches the log.

Redaction protects the log, not the sandbox. Inside the sandbox, Bob and every program it runs can read the values the sandbox gets. This includes the agent's own shell commands: they can read `BOB_API_KEY` and every secret that the agent declares. The environment's network rules are the main control on where a value can go. See [Security](../security.md).

## Where the values live

The server encrypts each value with the vault key before it stores it in Postgres. The vault key is a setting of the server (`BOBOS_VAULT_KEY`), and no client holds it. On a local stack it is in `~/.bobos/local/<stack>/.env`. Keep that file: without the key, the stored secrets cannot be read. Operators rotate the key with `bobos-admin vault rotate-key`, see [bobos-admin](../operate/admin.md#rotate-the-vault-key).
