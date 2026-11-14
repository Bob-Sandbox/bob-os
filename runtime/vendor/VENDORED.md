# Vendored code

## bob-agent-sdk

| | |
|---|---|
| Source | `/Users/adamshedivy/Documents/IBM/sandbox/ai/bob-dev/bob-agent-sdk` (github.com/ajshedivy/bob-agent-sdk) |
| Commit | `a8ab8a38470006c44ca7a3b53e98cb2a3d4c7bf0` (2026-11-14). It is on `main` of github.com/ajshedivy/bob-agent-sdk through the merge commit `854c31c53d557e584703e263f6dd215a1d9e0296` (pull request #1, from `fix/state-outside-workspace`). It moves the SDK's session state out of the workspace, adds `hook_scope="global"`, and gives a settings file its exact bytes back. |
| Copied | `src/`, `pyproject.toml`, `README.md`. The source has no license file. |
| Changes | One, not yet in the source repository: `src/bob_agent_sdk/client.py`, `_on_hook_event` keeps the first tool name for a tool call id (`setdefault`), so a later `PreToolUse` event sent to the hook bridge cannot change the name that a permission request shows. It is meant for a branch `harden/hook-bridge` of the source; until that is merged, `client.py` differs from the commit and the other 17 files match it exactly. |

To update: copy the same paths from a newer commit, record the new commit here, and run the tests in `runtime/tests`.
