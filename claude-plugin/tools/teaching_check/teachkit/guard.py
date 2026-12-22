"""A hook for the tutor's session, asked before every tool call. It refuses two things:

- a call that names a place outside the run's own folder, so that nothing there can be read or
  written (the engine would otherwise make a learner's folder wherever `--home` says);
- in a scenario with "refuse_once", the first call of one engine command, as a host that asks
  before running commands may. Everything after it goes through.

    python3 -B guard.py <the run's own folder> <marker file> [<words of the engine command>]

Claude Code gives a hook the call as JSON on standard input. The marker file remembers that the
one refusal has been given. Only the session under test has the hook.
"""

import json
import os
import re
import shlex
import sys

HARMLESS = ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr")


def places(call):
    """Every path a tool call names."""
    given = call.get("tool_input") or {}
    if call.get("tool_name", "Bash") != "Bash":
        found = [given.get(name) for name in ("file_path", "path", "notebook_path")]
        pattern = given.get("pattern") if call.get("tool_name") == "Glob" else None
        return [text for text in found + [pattern and pattern.split("*")[0]] if text]
    command = given.get("command") or ""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split, lexer.commenters = True, ""
        words = list(lexer)
    except ValueError:
        words = command.split()
    words += [word.split("=", 1)[1] for word in words if "=" in word]
    return [word for word in words if re.match(r"^(/|~|\.\.|\$\{?HOME)", word) or "/../" in word]


def outside(text, root, cwd):
    if text in HARMLESS:
        return False
    path = os.path.realpath(os.path.join(cwd, os.path.expanduser(os.path.expandvars(text))))
    return path != root and not path.startswith(root + os.sep)


def refusal(call, root, marker, words):
    root, cwd = os.path.realpath(root), call.get("cwd") or os.getcwd()
    if any(outside(text, root, cwd) for text in places(call)):
        return "Only files and folders under %s can be used." % root
    command = " ".join(((call.get("tool_input") or {}).get("command") or "").split())
    if words and "etta.py" in command and (" " + words + " ") in command + " " and not os.path.exists(marker):
        with open(marker, "w") as handle:
            handle.write("refused once\n")
        return "Permission to use Bash for this command was denied."
    return None


def main(root, marker, words):
    why = refusal(json.load(sys.stdin), root, marker, words)
    if why:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], " ".join(sys.argv[3:]))
