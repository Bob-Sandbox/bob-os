#!/bin/sh
# PreToolUse hook for execute_command.
# Bob sends the hook event as JSON on stdin: {"tool_name": ..., "tool_input": {"command": ...}, ...}.
# To refuse the call, print a PreToolUse decision with "deny" and a reason.
# Print nothing to let the call run.

event=$(cat)

deny() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$1"
  exit 0
}

case "$event" in
  *'git push'*)   deny "The reviewer does not push. Report the finding instead." ;;
  *'git commit'*) deny "The reviewer does not commit. Report the finding instead." ;;
  *'git reset'*)  deny "The reviewer does not rewrite history." ;;
  *'rm -rf'*)     deny "Deleting files is not allowed during a review." ;;
esac

exit 0
