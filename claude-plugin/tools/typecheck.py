#!/usr/bin/env python3
"""Run mypy over the engine's six annotated modules, for whoever has mypy installed.

    python3 -B tools/typecheck.py

The quiz's tables are declared in ettalib/typed.py, and six modules annotate their
functions with those declarations: quizflow.py, quizlog.py, quizschema.py, grading.py,
store.py and, for what it reads of a quiz, replay.py. The tests hold the tables the engine
writes to the declarations (tests/test_typed.py). They cannot find a misspelled field on a
line that no test runs; a static checker can. This runs one, mypy, over the six modules,
prints what it found and one line of totals, and exits

    0   mypy found nothing
    1   mypy found something: every message is shown, then the count for each module
    2   mypy is not installed for this Python: nothing was checked
    3   mypy did not run to the end, so nothing can be said

mypy is no part of Etta. The engine, its tests and the automatic check need the standard
library only, so this tool is not run by tools/check.py or by the workflow, and it imports
nothing but the standard library itself: it starts mypy as a separate program when it is
there (python3 -m pip install mypy). No file of settings is kept for it, so that nothing
is added to what the engine ships: what it asks of mypy is all in COMMAND below.

Only the six modules are reported on. mypy reads the modules they import for what those
declare and is told to keep quiet about them (--follow-imports=silent): they are not
annotated. Inside the six, mypy checks the functions that are annotated and passes over
the body of one that is not (`record` and `amend` in quizflow.py are two, and most of
replay.py, which is annotated only where it reads a quiz); a diagnostic is what mypy says,
and another version of mypy may say more or less. One thing mypy does not report at all: a
field it does not know that is read with `.get("...")` or asked for with `in`. It reports
one read as `table["..."]`. replay.py reads nearly every field with `.get`, so for it the
names of the fields are held by a test that reads its source instead
(tests/test_typed.py, WhatTheReplayReadsOfAQuiz).

Standard library only; run as python3 -B.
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

# The modules whose functions are annotated with the declarations of ettalib/typed.py
# (ANNOTATED in tests/test_typed_support.py is the same six).
MODULES = ("quizflow.py", "quizlog.py", "quizschema.py", "grading.py", "store.py", "replay.py")
# No cache is written: it would land in the engine's folder.
COMMAND = ("-B", "-m", "mypy", "--no-incremental", "--cache-dir=" + os.devnull, "--follow-imports=silent")
_DIAGNOSTIC = re.compile(r"(?:.*[\\/])?(?P<module>[^\\/:]+\.py):\d+(?::\d+)?: error: ")

FOUND, NOT_INSTALLED, NOT_RUN = 1, 2, 3


def _installed():
    """Whether this Python can import mypy."""
    return importlib.util.find_spec("mypy") is not None


def _run(command, cwd):
    """Run `command` in `cwd`; (its exit status, all it printed)."""
    done = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    return done.returncode, done.stdout


def main(argv=None, scripts_dir=SCRIPTS_DIR, run=_run, installed=_installed, say=print):
    """Run the check and return the exit status. `run`, `installed` and `say` are there for
    the tests, which stand in for mypy."""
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
    # mypy exits 0 with a line that says it found nothing, and 1 with the diagnostics it
    # found. Anything else (no such file, a crash, no word at all, a diagnostic on no module
    # of the six) is not a result.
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
