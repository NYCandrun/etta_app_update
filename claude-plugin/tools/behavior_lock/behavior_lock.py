#!/usr/bin/env python3
"""The Etta behavior lock: proof that a change to the engine's code changes nothing a tutor
or a learner can observe.

    python3 behavior_lock.py record --engine <folder that holds etta.py> --out before.json [--jobs 4]
        ... change the engine's code ...
    python3 behavior_lock.py record --engine <folder that holds etta.py> --out after.json [--jobs 4]
    python3 behavior_lock.py compare before.json after.json

`record` plays every scenario in the scenarios folder against the engine, each in its own
fresh temporary folder, through the engine's command line only. For every command it keeps
the exact arguments, the exit code, everything printed (byte for byte), and what the command
did to the files: every file is listed with its SHA-256 after every command, and the text of
text files is kept. `compare` prints `identical: N scenarios, M commands` and exits with 0
when two recordings agree in everything; otherwise it exits with 1 and shows, for each
scenario that differs, the first command that differs and what differs in it.

Other commands:  list (the scenarios),  show (one scenario's commands and replies),
coverage (which commands, options and error codes a recording reaches).

README.md, beside this file, explains what a difference means and what is pinned.
Python 3.8 or later, standard library only.
"""

import argparse
import concurrent.futures
import json
import os
import platform
import shlex
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from lockkit import coverage, play, recording, sandbox  # noqa: E402

PINS = [
    "time: every command is given --now. The real clock is not pinned: the engine reads it only to judge how "
    "old a lock file is and to wait for one, and no reply or file holds what it read",
    "time zone: TZ is set for every command (the scenario's zone; UTC unless its name ends in @<zone>)",
    "hash seed: PYTHONHASHSEED is set for every command, from the scenario's name and the command's number",
    "random bytes: os.urandom gives a fixed stream for each command (pin/sitecustomize.py), which fixes the "
    "shared record's ids, the lock file's token and the names of temporary files",
    "process id: os.getpid gives 4242 (pin/sitecustomize.py)",
    "file times: a file written during a command is given that command's --now as its modification time, "
    "both as the engine reads it during the command (pin/sitecustomize.py) and on disk afterward",
    "surroundings: HOME and TMPDIR point into the scenario's own folder; LANG and LC_ALL are C.UTF-8; "
    "the engine starts in the scenario's work folder",
    "a device without lzma: in one scenario some commands run as on a Python built without the lzma module "
    "(pin/sitecustomize.py makes its import fail); the recording shows which, by their replies",
]
REPLACED = {
    sandbox.ROOT_TOKEN: "the real path of the scenario's temporary folder, wherever it appears in arguments, "
                        "output and file contents",
    sandbox.ROOT_NAME_TOKEN: "the last part of that path, where it appears on its own",
    sandbox.SKILL_TOKEN: "the real path of the engine's skill folder (the folder above the one that holds etta.py)",
}
# What a recording leaves out because it is the engine itself, not something the engine did.
NOT_RECORDED = [
    "the engine's own files. One scenario copies the whole skill folder into its temporary folder, to damage "
    "the copy's data; a file or folder of such a copy that is the same as in the engine's skill folder is "
    "left out of the listings (a cleanup changes those files by design), and the copy's permissions are "
    "set to fixed values. What the scenario damaged, and anything the engine writes into the copy, is listed "
    "like any other file. Anything written into the real engine folder is reported in "
    "\"written_in_the_engine_folder\".",
]

# A mask is a hole in the proof, so there is exactly one, and it covers one value of one file
# that the engine did not write.
MASKS = [
    "the modification time of the stand-in lock file in the scenario 'damage: locks, leftovers and things in "
    "the way'. The scenario writes that file itself, to stand for another command that is still running. The "
    "engine decides whether a lock is abandoned by the real clock, so before each command the file is given "
    "the real time of five seconds ago, and its time is recorded as the word \"live\". The file's presence, "
    "size and content are recorded as for any file, and so are the engine's replies while it is there.",
]


def load_scenarios():
    import scenarios  # noqa: F401  (importing the package registers every scenario)
    return play.SCENARIOS


def play_one(job):
    """Play one scenario (in a worker process). Returns (name, its recording, surprises, seconds)."""
    name, engine, salt, parent, keep = job
    spec = load_scenarios()[name]
    started = time.time()
    box = sandbox.Sandbox(name, engine, spec.tz, salt=salt, python=sys.executable, parent=parent, keep=keep)
    tutor = play.run_scenario(spec, box)
    result = box.finish()
    result["about"] = spec.about
    return name, result, tutor.surprises, time.time() - started, box.root if keep else None


def cmd_record(args):
    engine = os.path.abspath(args.engine)
    if not os.path.isfile(os.path.join(engine, "etta.py")):
        sys.exit("record: %s does not hold etta.py" % engine)
    specs = load_scenarios()
    names = sorted(specs)
    if args.only:
        names = [name for name in names if any(word in name for word in args.only)]
        if not names:
            sys.exit("record: no scenario's name contains %s" % " or ".join(args.only))
    parent = os.path.abspath(args.tmp) if args.tmp else None
    if parent:
        os.makedirs(parent, exist_ok=True)
    where = os.path.realpath(parent or tempfile.gettempdir())
    if shlex.quote(where) != where:
        # The engine prints commands for the tutor to run next, and puts quotes around a path
        # in them only when the path needs quotes. A temporary folder whose own path needs
        # them would therefore change those replies, whatever the engine's code is.
        sys.exit("record: the temporary folders would be made in %r, a path a shell has to put in quotes (it "
                 "holds a space or another special character). The engine quotes such paths in the commands "
                 "it prints, so the recording would not match one made elsewhere. Give another folder with "
                 "--tmp: its path may hold letters, digits and the characters _ @ %% + = : , . / - only." % where)
    if shlex.quote(engine) != engine or shlex.quote(os.path.realpath(engine)) != os.path.realpath(engine):
        sys.stderr.write("NOTE: the engine's own path %r is one a shell has to put in quotes. Where a reply holds "
                         "that path inside a command, it will not match a recording of an engine kept at a path "
                         "that needs no quotes.\n" % engine)
    skill = os.path.dirname(engine)
    engine_before = sandbox.folder_fingerprint(skill)
    started = time.time()
    order = sorted(names, key=lambda name: (-specs[name].weight, name))
    jobs = [(name, engine, args.hash_salt, parent, args.keep) for name in order]
    results, surprises = {}, {}
    if args.jobs <= 1:
        finished = map(play_one, jobs)
    else:
        pool = concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs)
        finished = pool.map(play_one, jobs)
    for name, result, surprised, seconds, kept in finished:
        results[name] = result
        if surprised:
            surprises[name] = surprised
        if args.verbose:
            sys.stderr.write("%7.1f s  %5d commands  %s%s\n" % (seconds, result["commands"], name,
                                                                 "  kept in " + kept if kept else ""))
    engine_after = sandbox.folder_fingerprint(skill)
    written = sorted(path for path in set(engine_before) | set(engine_after)
                     if engine_before.get(path) != engine_after.get(path))
    header = {"tool": "Etta behavior lock", "pins": PINS, "replaced": REPLACED, "masks": MASKS,
              "not_recorded": NOT_RECORDED,
              "written_in_the_engine_folder": written,
              "scenarios_played": "all" if len(names) == len(specs) else names}
    information = {"engine": engine, "python": sys.version.split()[0], "platform": platform.platform(),
                   "zlib": _zlib_version(), "jobs": args.jobs, "hash_salt": args.hash_salt,
                   "seconds": round(time.time() - started, 1)}
    recording.write(args.out, header, information, results)
    commands = sum(result["commands"] for result in results.values())
    sys.stderr.write("recorded %d scenarios, %d commands in %.0f seconds: %s\n"
                     % (len(results), commands, time.time() - started, args.out))
    if written:
        sys.stderr.write("NOTE: the engine wrote into its own folder: %s\n" % ", ".join(written[:10]))
    if surprises:
        sys.stderr.write("NOTE: %d scenarios did not go as they were written (see the \"surprise\" and \"aborted\" "
                         "steps): %s\n" % (len(surprises), ", ".join(sorted(surprises))))
    return 0


def _zlib_version():
    import zlib
    return getattr(zlib, "ZLIB_RUNTIME_VERSION", zlib.ZLIB_VERSION)


def cmd_compare(args):
    try:
        before, after = recording.read(args.before), recording.read(args.after)
    except (OSError, ValueError) as error:
        sys.stderr.write("compare: %s\n" % error)
        return 2
    identical, lines = recording.compare(before, after)
    sys.stdout.write("\n".join(lines) + "\n")
    return 0 if identical else 1


def cmd_list(args):
    specs = load_scenarios()
    for name in sorted(specs):
        sys.stdout.write("%s\n    %s\n" % (name, specs[name].about))
    sys.stdout.write("%d scenarios\n" % len(specs))
    return 0


def cmd_show(args):
    found = recording.read(args.recording)
    names = [name for name in sorted(found["scenarios"]) if args.scenario in name]
    if not names:
        sys.stderr.write("show: no scenario's name contains %s\n" % args.scenario)
        return 2
    for name in names:
        item = found["scenarios"][name]
        sys.stdout.write("%s (%d commands, time zone %s)\n" % (name, item["commands"], item["tz"]))
        for index, step in enumerate(item["steps"]):
            if args.step and index + 1 != args.step:
                continue
            sys.stdout.write("%5d  %s\n" % (index + 1, recording.describe_step(step)))
            if step.get("kind") == "command":
                out = step["stdout"] if isinstance(step["stdout"], str) else json.dumps(step["stdout"])
                limit = None if args.step or args.full else 300
                sys.stdout.write("       exit %s  %s\n" % (step["exit"], out.strip()[:limit]))
                if step["stderr"]:
                    sys.stdout.write("       error output: %s\n" % str(step["stderr"])[:limit])
            files = step.get("files")
            if files and (args.files or args.step):
                for path in sorted(files["changed"]):
                    entry = files["changed"][path]
                    sys.stdout.write("       wrote   %s %s\n" % (path, "" if not entry else "(%s bytes, time %s)"
                                                                 % (entry.get("size"), entry.get("mtime"))))
                    if args.step and args.files and entry.get("text") is not None:
                        for line in recording.text_at(item["steps"], index, path) or []:
                            sys.stdout.write("           | %s\n" % line)
                for path in files["removed"]:
                    sys.stdout.write("       removed %s\n" % path)
    return 0


def cmd_coverage(args):
    found = recording.read(args.recording)
    engine = args.engine or found["information"].get("engine")
    sys.stdout.write(coverage.report(found, engine))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="behavior_lock.py", description="Record and compare the Etta engine's behavior.")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    commands.required = True
    sub = commands.add_parser("record", help="play every scenario against an engine and write a recording")
    sub.add_argument("--engine", required=True, help="the scripts folder that holds etta.py")
    sub.add_argument("--out", required=True, help="the recording to write (a JSON file)")
    sub.add_argument("--jobs", type=int, default=1, help="how many scenarios to play at the same time")
    sub.add_argument("--only", action="append", help="play only scenarios whose name contains this (may be repeated)")
    sub.add_argument("--tmp", help="make the temporary folders here instead of in the system's temporary folder")
    sub.add_argument("--hash-salt", default="", help="any text: gives every command another PYTHONHASHSEED "
                                                     "(the recording must not depend on it)")
    sub.add_argument("--keep", action="store_true", help="do not remove the temporary folders afterward")
    sub.add_argument("--verbose", action="store_true", help="report each scenario as it finishes")
    sub.set_defaults(run=cmd_record)
    sub = commands.add_parser("compare", help="compare two recordings")
    sub.add_argument("before")
    sub.add_argument("after")
    sub.set_defaults(run=cmd_compare)
    sub = commands.add_parser("list", help="list the scenarios")
    sub.set_defaults(run=cmd_list)
    sub = commands.add_parser("show", help="print a scenario's steps from a recording")
    sub.add_argument("recording")
    sub.add_argument("scenario", help="scenarios whose name contains this")
    sub.add_argument("--step", type=int, help="only this step, in full")
    sub.add_argument("--files", action="store_true", help="also the files each step wrote (with --step: their text)")
    sub.add_argument("--full", action="store_true", help="whole replies")
    sub.set_defaults(run=cmd_show)
    sub = commands.add_parser("coverage", help="which commands, options and error codes a recording reaches")
    sub.add_argument("recording")
    sub.add_argument("--engine", help="the scripts folder that holds etta.py (default: the one recorded)")
    sub.set_defaults(run=cmd_coverage)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
