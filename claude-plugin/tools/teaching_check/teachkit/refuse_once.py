"""A hook for the claude command: refuse the first call of one engine command, as a host that
asks before running commands may, and let everything after it through.

    python3 -B refuse_once.py <marker file> <words of the engine command>

Claude Code gives a hook the call as JSON on standard input. The marker file remembers that the
refusal has been given. Used by scenarios with "refuse_once"; only the session under test has it.
"""

import json
import os
import sys


def main(marker, words):
    call = json.load(sys.stdin)
    command = (call.get("tool_input") or {}).get("command") or ""
    if "etta.py" not in command or (" " + words + " ") not in (" ".join(command.split()) + " ") or os.path.exists(marker):
        return
    with open(marker, "w") as handle:
        handle.write("refused once\n")
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "Permission to use Bash for this command was denied."}}))


if __name__ == "__main__":
    main(sys.argv[1], " ".join(sys.argv[2:]))
