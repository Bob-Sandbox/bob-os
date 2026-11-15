# Vendored code

## bob-agent-sdk

| | |
|---|---|
| Source | `/Users/adamshedivy/Documents/IBM/sandbox/ai/bob-dev/bob-agent-sdk` (github.com/ajshedivy/bob-agent-sdk) |
| Commit | `a8ab8a38470006c44ca7a3b53e98cb2a3d4c7bf0` (2026-11-14). It is on `main` of github.com/ajshedivy/bob-agent-sdk through the merge commit `854c31c53d557e584703e263f6dd215a1d9e0296` (pull request #1, from `fix/state-outside-workspace`). It moves the SDK's session state out of the workspace, adds `hook_scope="global"`, and gives a settings file its exact bytes back. |
| Copied | `src/`, `pyproject.toml`, `README.md`. The source has no license file. |
| Changes | Two, not yet in the source repository. The first: `src/bob_agent_sdk/_errors.py`. `ACPError` puts Bob's reason (`data["details"]` of a JSON-RPC error) in its text and in a new `details` attribute. Bob answers an internal error with the message `Internal error` only and the cause in `data`, so before this change the error said only `Internal error (code -32603)`. The second is in its own section below. All other copied files match the commit exactly. |

To update: copy the same paths from a newer commit, record the new commit here, and run the tests in `runtime/tests`.

### Hook bridge change, not yet in the source

`src/bob_agent_sdk/client.py` differs from the commit above. `_on_hook_event` keeps the first tool name for a tool call id (`setdefault`), so a later `PreToolUse` event sent to the hook bridge cannot change the name that a permission request shows. The commands Bob runs inherit the bridge's URL and token. The change is meant for a branch `harden/hook-bridge` of the source. When the source has it, copy that commit and remove this section.
