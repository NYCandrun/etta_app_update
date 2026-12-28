#!/usr/bin/env python3
"""Run mypy over the engine's six annotated modules, for whoever has mypy installed.

    python3 -B tools/typecheck.py

mypy checks only the functions that are annotated, and it does not report an unknown field that is
read with `.get("...")` or asked for with `in`.
"""

import importlib.util
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(TOOLS_DIR)
SCRIPTS_DIR = os.path.join(BASE_DIR, "etta", "skills", "etta-tutor", "scripts")

# ANNOTATED in tests/test_typed_support.py must be the same six.
MODULES = ("quizflow.py", "quizlog.py", "quizschema.py", "grading.py", "store.py", "replay.py")
# No cache is written: it would land in the engine's folder.
COMMAND = ("-B", "-m", "mypy", "--no-incremental", "--cache-dir=" + os.devnull, "--follow-imports=silent")
_DIAGNOSTIC = re.compile(r"(?:.*[\\/])?(?P<module>[^\\/:]+\.py):\d+(?::\d+)?: error: ")

FOUND, NOT_INSTALLED, NOT_RUN = 1, 2, 3


def _installed():
    return importlib.util.find_spec("mypy") is not None


def _run(command, cwd):
    """(exit status, all it printed)."""
    done = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    return done.returncode, done.stdout


def main(argv=None, scripts_dir=SCRIPTS_DIR, run=_run, installed=_installed, say=print):
    """`run`, `installed` and `say` are parameters so that the tests can replace mypy."""
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        say("usage: python3 -B tools/typecheck.py    (it takes no arguments)")
        return NOT_RUN
    if not installed():
        say("mypy is not installed for this Python (%s). Nothing was checked." % sys.executable)
        say("To install it: %s -m pip install mypy" % os.path.basename(sys.executable))
        say("mypy is no part of Etta: the tests (tools/check.py) do not need it.")
        return NOT_INSTALLED
    code, output = run([sys.executable] + list(COMMAND) + ["ettalib/" + name for name in MODULES], scripts_dir)
    lines = output.splitlines()
    counts = dict.fromkeys(MODULES, 0)
    elsewhere = 0
    for line in lines:
        found = _DIAGNOSTIC.match(line)
        if found and found.group("module") in counts:
            counts[found.group("module")] += 1
        elif found or ": error: " in line:
            elsewhere += 1
    total = sum(counts.values())
    for line in lines:
        say(line)
    # mypy exits 0 with a line that says it found nothing, and 1 with the diagnostics it found.
    # Anything else (a crash, a diagnostic on no module of the six) is not a result.
    clean = code == 0 and total == 0 and any(line.startswith("Success:") for line in lines)
    if code not in (0, 1) or elsewhere or not (clean or (code == 1 and total)):
        say("mypy did not run to the end (exit status %s). Nothing can be said of the six modules." % code)
        return NOT_RUN
    if clean:
        say("0 diagnostics in the six modules.")
        return 0
    say("%d diagnostic%s in the six modules: %s." % (
        total, "" if total == 1 else "s", ", ".join("%s %d" % (name, counts[name]) for name in MODULES)))
    return FOUND


if __name__ == "__main__":
    sys.exit(main())
