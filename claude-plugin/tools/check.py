#!/usr/bin/env python3
"""Run the plugin's tests: every test file in a process of its own, a few at a time.

    python3 -B tools/check.py [--fast] [--jobs N] [FILE ...]

With no FILE, every tests/test_*.py is run. FILE names test files to run instead
(test_store or test_store.py). Each file is run as `python3 -B -m unittest FILE` from the
tests folder, the way one file is run by hand, so one file's failure, crash or leftover
state cannot touch another's result. A line is printed as each file finishes, then the
whole output of every file that failed, then one line of totals. The exit status is 0
when every file passed and 1 when any did not.

--fast leaves out the files listed in SLOW below. What is left takes about a minute and
covers most of the engine's rules; it is a quick check while working, not a replacement
for the whole run before a change is handed over. So that the list is kept up to date,
the whole run names any file outside SLOW that took longer than the middle one of the
SLOW files did in the same run (a comparison that holds on a slow machine too).

--jobs is how many files run at once (default: one per processor). Do not raise it above
the number of processors: a few tests give a command a time limit on the clock.

A file is counted as failed when it runs no tests at all, unless its name ends in
_support (those files hold fixtures that other test files share, and no tests).

Standard library only; run as python3 -B.
"""

import argparse
import concurrent.futures
import glob
import os
import re
import statistics
import subprocess
import sys
import time

sys.dont_write_bytecode = True

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(TOOLS_DIR)
TESTS_DIR = os.path.join(BASE_DIR, "tests")

# The files that take a quarter of a minute or more when four files run at once. Most of
# them start the engine as a separate program for every command.
SLOW = (
    "test_american_english",
    "test_audit_grading",
    "test_audit_review",
    "test_behavior_lock",
    "test_cli",
    "test_cli_sync",
    "test_e2e_journey",
    "test_e2e_scenarios",
    "test_engine_simulation",
    "test_review_storage",
    "test_surfaces_dashboard",
    "test_sync_pack",
    "test_sync_save",
    "test_tools",
    "test_tools_teaching",
)
SLOW_NOTE_NEEDS = 3             # how many SLOW files must have run before others are compared
FILE_TIMEOUT_SECONDS = 1800     # one file still running after this long is stopped and failed
NO_TESTS_SUFFIX = "_support"    # test_*_support.py: shared fixtures, no tests

OK, FAILED, NO_TESTS = "ok", "FAILED", "no tests"


def test_files(tests_dir=TESTS_DIR):
    """The name of every test file in the folder, without .py, sorted."""
    return sorted(os.path.basename(path)[:-3]
                  for path in glob.glob(os.path.join(tests_dir, "test_*.py")))


def run_file(name, tests_dir=TESTS_DIR):
    """Run one test file. Returns {"name", "verdict", "tests", "skipped", "seconds", "output"}."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    started = time.time()
    try:
        done = subprocess.run([sys.executable, "-B", "-m", "unittest", name], cwd=tests_dir,
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=FILE_TIMEOUT_SECONDS)
        code, output = done.returncode, done.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        code = None
        output = ((exc.stdout or b"").decode("utf-8", "replace")
                  + "\nStopped: still running after %d seconds.\n" % FILE_TIMEOUT_SECONDS)
    seconds = time.time() - started
    ran = re.findall(r"^Ran (\d+) tests? in ", output, re.MULTILINE)
    tests = int(ran[-1]) if ran else None
    skipped = re.findall(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", output, re.MULTILINE)
    if tests == 0 and code in (0, 5):       # Python 3.12 and later exit 5 when no tests ran
        verdict = NO_TESTS if name.endswith(NO_TESTS_SUFFIX) else FAILED
        if verdict == FAILED:
            output += ("\n%s ran no tests. Only a file named test_*%s.py may hold none.\n"
                       % (name, NO_TESTS_SUFFIX))
    else:
        verdict = OK if code == 0 and tests else FAILED
    return {"name": name, "verdict": verdict, "tests": tests or 0,
            "skipped": int(skipped[-1]) if skipped else 0, "seconds": seconds, "output": output}


def line_for(result, width):
    line = "%-8s %-*s %5d tests %7.1f s" % (result["verdict"], width, result["name"],
                                           result["tests"], result["seconds"])
    if result["skipped"]:
        line += "  (%d skipped)" % result["skipped"]
    return line


def run(names, tests_dir=TESTS_DIR, jobs=None, say=print):
    """Run the named files, `jobs` at a time, saying a line as each finishes. Returns the
    results in the order of `names`."""
    jobs = max(1, jobs or os.cpu_count() or 1)
    width = max([len(name) for name in names] + [1])
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        waiting = [pool.submit(run_file, name, tests_dir) for name in names]
        for future in concurrent.futures.as_completed(waiting):
            result = future.result()
            results[result["name"]] = result
            say(line_for(result, width))
    return [results[name] for name in names]


def report(results, wall_seconds, slow=SLOW, say=print):
    """Say the output of each failed file, the notes and the totals. Returns the exit status."""
    failed = [r for r in results if r["verdict"] == FAILED]
    for result in failed:
        say("")
        say("-" * 20 + " " + result["name"] + " " + "-" * 20)
        say(result["output"].rstrip("\n"))
    say("")
    slow_times = [r["seconds"] for r in results if r["name"] in slow and r["verdict"] == OK]
    if len(slow_times) >= SLOW_NOTE_NEEDS:
        middle = statistics.median(slow_times)
        for result in results:
            if result["seconds"] > middle and result["name"] not in slow:
                say("Note: %s took %.0f seconds, longer than half of the files in SLOW "
                    "(tools/check.py); add it there so that --fast stays fast."
                    % (result["name"], result["seconds"]))
    skipped = sum(r["skipped"] for r in results)
    empty = sum(1 for r in results if r["verdict"] == NO_TESTS)
    say("%d files: %d passed, %d failed, %d with no tests of their own. %d tests%s. "
        "%.0f seconds of testing in %.0f seconds."
        % (len(results), sum(1 for r in results if r["verdict"] == OK), len(failed), empty,
           sum(r["tests"] for r in results), ", %d skipped" % skipped if skipped else "",
           sum(r["seconds"] for r in results), wall_seconds))
    if failed:
        say("FAILED: " + " ".join(r["name"] for r in failed))
    return 1 if failed else 0


def main(argv=None, tests_dir=TESTS_DIR, say=None):
    say = say or (lambda line: print(line, flush=True))
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("files", nargs="*", metavar="FILE",
                        help="test files to run (default: every test_*.py in tests/)")
    parser.add_argument("--fast", action="store_true",
                        help="leave out the slow files (the SLOW list in this tool)")
    parser.add_argument("--jobs", type=int, default=None,
                        help="how many files run at once (default: one per processor)")
    args = parser.parse_args(argv)
    every = test_files(tests_dir)
    names = [name[:-3] if name.endswith(".py") else name for name in args.files] or every
    names = list(dict.fromkeys(names))          # a file named twice runs once
    unknown = sorted(set(names) - set(every))
    if unknown:
        say("No such test file in %s: %s" % (tests_dir, " ".join(unknown)))
        return 2
    if args.fast:
        names = [name for name in names if name not in SLOW]
    if not names:
        say("No test files to run.")
        return 2
    started = time.time()
    results = run(names, tests_dir, args.jobs, say)
    return report(results, time.time() - started, SLOW, say)


if __name__ == "__main__":
    sys.exit(main())
