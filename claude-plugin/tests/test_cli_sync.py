"""The command line's side of the shared learner record (docs/design/SYNC.md, sections 1.2, 5.2
and 5.4, and the folder-only promise of section 11.1).

What is checked here:

  - A folder kept on its own is untouched: no reply carries a "sync" field, no .etta-sync/ is
    made, and none of the sync modules is even imported, so a fault in them cannot reach it.
  - Every action and flag of `sync` is on the command line and reaches the sync modules as
    given, and wrong command lines are refused with nothing changed.
  - On a linked folder, a command that records a change carries the write that saves it, a
    step toward one carries "later", and while a save's outcome is unknown every such reply
    carries the check instead. open and status say whether the folder is linked, has unsaved
    work, or has a save whose outcome is unknown.
  - The tutor of tests/sync_driver.py, playing whole sittings against the stand-in store, works
    through the real command line (`python3 -B etta.py ...` as a separate program), with every
    command a step prints run exactly as printed, and also from a read-only copy of the skill.
"""

import argparse
import ast
import hashlib
import inspect
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import curriculum, partkeys, store, sync, synccmds, syncids, syncjoin, syncpack, syncstate  # noqa: E402
from ettalib import constants, syncsteps, transfer  # noqa: E402
import sync_driver as D  # noqa: E402
from sync_fake_store import FakeStore  # noqa: E402
from test_quizflow_support import answers_for, judgments_for, standard_quiz, with_set  # noqa: E402

ETTA = os.path.join(_paths.SCRIPTS_DIR, "etta.py")
ETTALIB = os.path.join(_paths.SCRIPTS_DIR, "ettalib")
CONCEPT = "alg_001"                     # the first concept of the course, open after placement skip
CHART = {"title": "A parabola", "funcs": [{"expr": "x^2", "label": "y = x^2"}], "domain": [-3, 3]}

# The modules that make up the shared record's machinery: every module of ettalib whose name
# begins with "sync" or "replay". syncids (names and ids) and partkeys (which part a file goes
# in) are shared with the export, which uses the same rule for what a record carries, so they
# are not counted: they read no sync state and change nothing.
SYNC_MODULES = sorted("ettalib." + name[:-3] for name in os.listdir(ETTALIB)
                      if name.endswith(".py") and name.startswith(("sync", "replay")) and name != "syncids.py")

WHEN = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)   # when the learners of the quick tests began
RECORDED = "recorded"                   # the reply carries the write that saves the change
LATER = "later"                         # the reply carries "later"


def iso(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def carried(home):
    """{path: SHA-256} of every file the record carries, the views left out (each device draws
    its own dashboard)."""
    out = {}
    for key, entries in partkeys.carried_files(home)["parts"].items():
        if key == partkeys.VIEWS:
            continue
        for entry in entries:
            with open(os.path.join(home, *entry["path"].split("/")), "rb") as handle:
                out[entry["path"]] = hashlib.sha256(handle.read()).hexdigest()
    return out


def snapshot(folder):
    """{relative path: (modification time, SHA-256)} of every file and folder under `folder`."""
    seen = {}
    for base, _, names in os.walk(folder):
        seen[os.path.relpath(base, folder) + os.sep] = os.stat(base).st_mtime_ns
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                seen[os.path.relpath(path, folder)] = (os.stat(path).st_mtime_ns,
                                                       hashlib.sha256(handle.read()).hexdigest())
    return seen


def set_writable(folder, writable):
    for base, _, names in os.walk(folder):
        for path in [base] + [os.path.join(base, name) for name in names]:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            os.chmod(path, (mode | stat.S_IWUSR) if writable
                     else (mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)))


def notes_of(home):
    return [event["payload"].get("text") for event in D.events(home) if event["type"] == "note"]


def head_of(fake, rec):
    found = fake.document(syncids.head_path(rec))
    return syncpack.read_head(found["data"], rec=rec) if found else None


def clean_env(user_home):
    env = {key: value for key, value in os.environ.items() if key not in ("ETTA_NOW", "ETTA_HOME")}
    env["HOME"] = user_home
    return env


# --- running the engine the way the tutor does --------------------------------------------------

class Cli(object):
    """`python3 -B etta.py [--home H] [--now T] ...` as a separate program, one JSON object out.
    With in_process the same arguments go to etta.run in this process instead (quicker, for
    tests that make many calls)."""

    def __init__(self, test, script=ETTA, in_process=False, cwd=None):
        self.test = test
        self.script = script
        self.in_process = in_process
        self.cwd = cwd or tempfile.gettempdir()
        self.env = clean_env(os.path.join(self.cwd, "userhome"))

    def run(self, argv, home=None, now=None):
        """(exit code, the printed object)."""
        full = (["--home", home] if home else []) + (["--now", iso(now)] if now else []) + [str(a) for a in argv]
        if self.in_process:
            saved = os.environ.get("ETTA_NOW")
            try:
                return etta.run(full)
            finally:
                if saved is None:
                    os.environ.pop("ETTA_NOW", None)
                else:
                    os.environ["ETTA_NOW"] = saved
        done = subprocess.run([sys.executable, "-B", self.script] + full, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=self.cwd, env=self.env, timeout=300)
        self.test.assertEqual(done.stderr, b"", (argv, done.stderr.decode("utf-8", "replace")))
        lines = done.stdout.decode("utf-8").splitlines()
        self.test.assertEqual(len(lines), 1, (argv, done.stdout))
        return done.returncode, json.loads(lines[0])

    def ok(self, argv, home=None, now=None):
        code, out = self.run(argv, home=home, now=now)
        self.test.assertEqual((code, out.get("ok")), (0, True), (argv, out))
        return out

    def fails(self, wanted, argv, home=None, now=None):
        code, out = self.run(argv, home=home, now=now)
        self.test.assertEqual((code, out.get("ok"), out.get("code")), (2, False, wanted), (argv, out))
        self.test.assertTrue(out.get("fix"), out)
        return out


def as_argv(text, values):
    """A command a step printed ("sync next --saved <the file the read saved>", say), its
    placeholders filled in, as the argument list the real command line takes. Used in place of
    the driver's own parser, so every printed command goes through etta.py's parser as it is."""
    marks = {}

    def mark(match):
        name = "PLACEHOLDER%d" % len(marks)
        marks[name] = match.group(1)
        return name

    tokens = shlex.split(D._PLACEHOLDER.sub(mark, text))
    if tokens[:1] != ["sync"]:
        raise D.DriverError("a printed step names a command that is not a sync command: %r" % text)
    return {"argv": [values(marks[token]) if token in marks else token for token in tokens]}


class CliTutor(D.Tutor):
    """The driver's tutor, running every `sync` command through the command line: the steps are
    carried out against the stand-in store as the driver does, and each command a step names is
    run as printed, with --home (the folder the replies name) and --now added."""

    def __init__(self, cli, *args, **kwargs):
        D.Tutor.__init__(self, *args, **kwargs)
        self.cli = cli

    def call(self, kwargs):
        if "argv" in kwargs:
            argv = list(kwargs["argv"])
        else:
            argv = ["sync", "next"]
            for name in ("start", "lost", "check", "closing"):
                if kwargs.get(name):
                    argv.append("--" + name)
            if kwargs.get("start") and kwargs.get("surface") is None:
                kwargs["surface"] = self.kind
            for name in ("surface", "slug", "root", "record", "saved", "cursor", "wrote", "refused"):
                if kwargs.get(name) is not None:
                    argv += ["--" + name, str(kwargs[name])]
        home = None if "--root" in argv else (kwargs.get("home") or self.home)
        code, reply = self.cli.run(argv, home=home, now=self.now)
        if code != 0:
            raise D.DriverError("%s failed: %r" % (" ".join(argv), reply))
        reply.pop("ok")
        if reply.get("home"):
            self.home = reply["home"]
        return reply

    def command(self, argv, when):
        """A tutor's command (note, quiz record, ...) on this device's folder at `when`."""
        self.now = when
        return self.cli.ok(argv, home=self.home, now=when)

    def carry(self, reply):
        """What the tutor does with a reply's "sync" field: carry out its save to "ready" (or run
        the command it names). Returns the last step, or None when there was nothing to do."""
        field = reply.get("sync")
        if isinstance(field, dict) and "step" in field:
            return self.follow(dict(field["step"], home=self.home))
        if isinstance(field, dict) and "then" in field:
            return self.run(D.parse_command(field["then"], self._no_values))
        return None

    def begin(self, reply):
        """Follow the steps a sync command's own reply starts with."""
        reply = dict(reply)
        reply.pop("ok", None)
        if reply.get("home"):
            self.home = reply["home"]
        return self.follow(reply)


class LearnerFiles(object):
    """The files a tutor writes for the engine, in a scratch folder outside the Etta folder."""

    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.count = 0

    def write(self, value, name="input"):
        self.count += 1
        path = os.path.join(self.folder, "%s-%d.json" % (name, self.count))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False)
        return path


# --- the command line itself ------------------------------------------------------------------------

class TheSyncCommandLine(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-clisync-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cli = Cli(self, in_process=True, cwd=self.tmp)

    def test_the_events_that_record_a_quiz_are_listed_once(self):
        # C378: store and the replay each spelled the same pair.
        from ettalib import replay
        self.assertIs(replay.RECORD_TYPES, store.RECORDING_EVENTS)

    def test_set_and_the_replay_read_one_list_of_settings(self):
        # C362: the settings `set` takes and the settings a replay applies were two lists kept
        # in step by hand; both are now the one list in constants.py, read through settings.py,
        # which stores a setting for `set` and for the replay alike (settings.apply). The
        # command-line file and the replay keep no list of their own.
        from ettalib import constants as C
        from ettalib import replay, settings
        self.assertIs(settings.SETTING_KEYS, C.SETTING_KEYS)
        self.assertIs(settings.LEARNER_SETTINGS, C.LEARNER_SETTINGS)
        for module in (etta, replay):
            for name in ("SETTING_KEYS", "LEARNER_SETTINGS", "LEARNER_KEYS", "_apply_setting"):
                self.assertFalse(hasattr(module, name), "%s.%s" % (module.__name__, name))
        # the replay's words for each setting cover exactly that list
        self.assertEqual(sorted(replay.SETTING_WORDS), sorted(C.SETTING_KEYS + C.LEARNER_SETTINGS))
        # and each is a setting the record's shape declares
        from ettalib import shape
        self.assertEqual(sorted(C.SETTING_KEYS), sorted(field.name for field in shape.SETTINGS))
        self.assertLessEqual(set(C.LEARNER_SETTINGS), set(field.name for field in shape.LEARNER))

    def test_the_names_written_out_in_etta_py_are_the_sync_modules_own(self):
        self.assertEqual(etta.SYNC_SURFACES, syncsteps.SURFACES)
        self.assertEqual(etta.SYNC_CHOICES, syncjoin.CHOICES)
        self.assertEqual(etta.SYNC_KEEPS, synccmds.KEEPS)
        self.assertEqual(etta.SYNC_LINK_FILE, syncids.LINK_FILE)
        self.assertEqual(store.SYNC_DIR, syncids.SYNC_DIR)
        home = os.path.join(self.tmp, "Etta")
        D.new_learner(home, "Ada", WHEN)
        self.assertFalse(etta.is_linked(home))
        self.assertEqual(etta.is_linked(home), syncids.is_linked(home))
        D.link_new(home, "a-page", "computer", WHEN)
        self.assertTrue(etta.is_linked(home))
        self.assertEqual(etta.is_linked(home), syncids.is_linked(home))

    def test_every_action_and_flag_of_the_design_is_on_the_command_line(self):
        parser = etta.build_parser()
        lines = {
            "next": ["sync", "next", "--start", "--surface", "chat", "--slug", "S", "--root", "R", "--record", "r",
                     "--saved", "F", "--cursor", "C", "--wrote", "3", "--refused", "conflict", "--lost", "--check",
                     "--closing"],
            "status": ["sync", "status"],
            "page": ["sync", "page", "--name-file", "F"],
            "link": ["sync", "link", "--slug", "S", "--new", "--record", "r", "--choose", "combine", "--page-link",
                     "L", "--surface", "code"],
            "unlink": ["sync", "unlink", "--keep", "shared", "--surface", "chat"],
            "sitting-file": ["sync", "sitting-file"],
            "adopt": ["sync", "adopt", "--file", "F", "--choose", "keep-folder", "--same-learner", "--surface",
                      "code"],
            "verify": ["sync", "verify", "--saved", "F", "--cursor", "C", "--surface", "chat"],
        }
        handlers = {"next": etta.cmd_sync_next, "status": etta.cmd_sync_status, "page": etta.cmd_sync_page,
                    "link": etta.cmd_sync_link, "unlink": etta.cmd_sync_unlink,
                    "sitting-file": etta.cmd_sync_sitting_file, "adopt": etta.cmd_sync_adopt,
                    "verify": etta.cmd_sync_verify}
        for action, argv in lines.items():
            with self.subTest(action=action):
                args = parser.parse_args(["--home", "H"] + argv)
                self.assertIs(args.handler, handlers[action])
        args = parser.parse_args(lines["next"])
        self.assertEqual((args.start, args.surface, args.slug, args.root, args.record, args.saved, args.cursor,
                          args.wrote, args.refused, args.lost, args.check, args.closing),
                         (True, "chat", "S", "R", "r", "F", "C", "3", "conflict", True, True, True))
        for choice in syncjoin.CHOICES:
            self.assertEqual(parser.parse_args(["sync", "link", "--slug", "S", "--choose", choice]).choose, choice)
        for keep in synccmds.KEEPS:
            self.assertEqual(parser.parse_args(["sync", "unlink", "--keep", keep]).keep, keep)
        options = set()
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for sub in action.choices["sync"]._actions:
                    if isinstance(sub, argparse._SubParsersAction):
                        for inner in sub.choices.values():
                            for item in inner._actions:
                                options.update(item.option_strings)
        self.assertLessEqual(set(etta.SYNC_DASH_VALUES), options)

    def test_each_flag_reaches_the_sync_modules_as_given(self):
        home = os.path.join(self.tmp, "Etta")
        D.new_learner(home, "Ada", WHEN)
        seen = {}

        def keep(name):
            def fake(*args, **kwargs):
                seen[name] = (args, kwargs)
                return {"step": "ready"}
            return fake

        names = ("status", "page", "link", "unlink", "sitting_file", "adopt", "verify")
        patches = [mock.patch.object(sync, "next_step", keep("next"))]
        patches += [mock.patch.object(synccmds, name, keep(name)) for name in names]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        now = "2026-12-21T15:00:00Z"
        self.cli.ok(["--now", now, "sync", "next", "--home", home, "--saved", "/x/read.jsonl", "--cursor", "-c1"])
        args, kwargs = seen.pop("next")
        self.assertEqual((kwargs["home"], kwargs["saved"], kwargs["cursor"], kwargs["start"], kwargs["lost"]),
                         (home, "/x/read.jsonl", "-c1", False, False))
        self.assertEqual(iso(kwargs["now"]), now)
        self.assertIsNotNone(kwargs["cur"])
        self.cli.ok(["sync", "next", "--start", "--surface", "chat", "--slug", "pg", "--root", self.tmp, "--record",
                     "abcdefghij"])
        kwargs = seen.pop("next")[1]
        self.assertEqual((kwargs["home"], kwargs["start"], kwargs["surface"], kwargs["slug"], kwargs["root"],
                          kwargs["record"]), (None, True, "chat", "pg", self.tmp, "abcdefghij"))
        self.cli.ok(["sync", "next", "--home", home, "--refused", "-32000 the version did not match"])
        self.assertEqual(seen.pop("next")[1]["refused"], "-32000 the version did not match")
        self.cli.ok(["sync", "next", "--home", home, "--refused", "-1"])
        self.assertEqual(seen.pop("next")[1]["refused"], "-1")
        self.cli.ok(["sync", "next", "--home", home, "--wrote", "7"])
        self.assertEqual(seen.pop("next")[1]["wrote"], "7")
        for flag in ("--lost", "--check", "--closing"):
            self.cli.ok(["sync", "next", "--home", home, flag])
            self.assertIs(seen.pop("next")[1][flag[2:]], True)

        self.cli.ok(["sync", "status", "--home", home])
        self.assertEqual(seen.pop("status")[0], (home,))
        self.cli.ok(["sync", "page", "--home", home, "--name-file", "/x/name.txt"])
        self.assertEqual(seen.pop("page"), ((home,), {"name_file": "/x/name.txt"}))
        # --home is passed to sync link exactly as given, even for a folder that holds an Etta folder.
        parent = os.path.dirname(home)
        self.cli.ok(["sync", "link", "--home", parent, "--slug", "pg", "--record", "abcdefghij", "--choose",
                     "keep-shared", "--page-link", "https://example.invalid/page", "--surface", "chat"])
        args, kwargs = seen.pop("link")
        self.assertEqual((args, kwargs["new"], kwargs["record"], kwargs["choose"], kwargs["page_link"],
                          kwargs["surface"]),
                         ((parent, "pg"), False, "abcdefghij", "keep-shared", "https://example.invalid/page", "chat"))
        self.cli.ok(["sync", "link", "--home", home, "--slug", "pg", "--new"])
        self.assertIs(seen.pop("link")[1]["new"], True)
        self.cli.ok(["sync", "unlink", "--home", home, "--keep", "folder", "--surface", "code"])
        self.assertEqual((seen["unlink"][1]["keep"], seen.pop("unlink")[1]["surface"]), ("folder", "code"))
        self.cli.ok(["sync", "sitting-file", "--home", home])
        self.assertEqual(seen.pop("sitting_file")[0], (home,))
        self.cli.ok(["sync", "adopt", "--home", home, "--file", "/x/etta-sitting.zip", "--choose", "combine"])
        args, kwargs = seen.pop("adopt")
        self.assertEqual((args, kwargs["choose"]), ((home, "/x/etta-sitting.zip"), "combine"))
        # C019: the learner's word that a sitting file is theirs is given only when it is said.
        self.assertIs(kwargs["same_learner"], False)
        self.cli.ok(["sync", "adopt", "--home", home, "--file", "/x/etta-sitting.zip", "--same-learner"])
        self.assertIs(seen.pop("adopt")[1]["same_learner"], True)
        self.cli.ok(["sync", "verify", "--home", home])
        self.assertEqual(seen["verify"][1]["saved"], None)
        self.cli.ok(["sync", "verify", "--home", home, "--saved", "none"])
        self.assertEqual(seen.pop("verify")[1]["saved"], "none")
        self.cli.ok(["sync", "verify", "--home", home, "--saved", "/x/page.jsonl", "--cursor", "-next"])
        self.assertEqual(seen.pop("verify")[1]["cursor"], "-next")
        self.assertEqual(seen, {})

    def test_wrong_sync_command_lines_are_refused_and_change_nothing(self):
        home = os.path.join(self.tmp, "Etta")
        D.new_learner(home, "Ada", WHEN)
        before = snapshot(home)
        for argv in (["sync"], ["sync", "frobnicate"], ["sync", "next", "--surface", "phone"],
                     ["sync", "next", "--wrote"], ["sync", "next", "--cursor", "--check"],
                     ["sync", "link", "--slug", "S", "--choose", "maybe"], ["sync", "unlink", "--keep", "both"],
                     ["sync", "adopt", "--choose", "merge"], ["sync", "status", "--everything"]):
            with self.subTest(argv=argv):
                out = self.cli.fails("E_USAGE", argv, home=home)
                self.assertIn("Wrong command line", out["message"])
        self.assertEqual(snapshot(home), before)

    def test_sync_commands_on_a_folder_that_is_not_linked_change_nothing(self):
        home = os.path.join(self.tmp, "Etta")
        D.new_learner(home, "Ada", WHEN)
        before = snapshot(home)
        status = self.cli.ok(["sync", "status"], home=home)
        self.assertIs(status["linked"], False)
        for argv in (["sync", "next"], ["sync", "next", "--check"], ["sync", "next", "--closing"],
                     ["sync", "sitting-file"], ["sync", "verify"],
                     ["sync", "adopt", "--file", os.path.join(self.tmp, "missing.zip")]):
            with self.subTest(argv=argv):
                self.cli.fails("E_SYNC_NOT_LINKED", argv, home=home)
        unlinked = self.cli.ok(["sync", "unlink"], home=home)
        self.assertIs(unlinked["unlinked"], False)
        self.assertEqual(snapshot(home), before)
        self.assertFalse(os.path.exists(os.path.join(home, store.SYNC_DIR)))

    def test_a_page_written_before_linking_does_not_link_the_folder(self):
        home = os.path.join(self.tmp, "Etta")
        D.new_learner(home, "Ada", WHEN)
        name = os.path.join(self.tmp, "name.txt")
        with open(name, "w", encoding="utf-8") as handle:
            handle.write("Ada")
        page = self.cli.ok(["sync", "page", "--name-file", name], home=home)
        self.assertEqual(page["title"], "Etta learner record")
        self.assertTrue(os.path.isfile(page["file"]))
        files = LearnerFiles(os.path.join(self.tmp, "scratch"))
        self.assertNotIn("sync", self.cli.ok(["note", "--file", files.write({"text": "Likes vectors."})], home=home))
        self.assertNotIn("sync", self.cli.ok(["status"], home=home))

    def test_selfcheck_checks_the_shared_record_only_on_a_linked_folder(self):
        home = os.path.join(self.tmp, "Etta")
        D.new_learner(home, "Ada", WHEN)
        alone = self.cli.ok(["selfcheck"], home=home)
        self.assertFalse([item for item in alone["checks"] if item["check"].startswith("shared record")])
        D.link_new(home, "a-page", "computer", WHEN)
        linked = self.cli.ok(["selfcheck"], home=home)
        shared = [item for item in linked["checks"] if item["check"].startswith("shared record")]
        self.assertEqual(len(shared), 2)
        self.assertTrue(all(item["passed"] for item in shared), shared)
        self.assertIs(linked["passed"], True)
        self.assertEqual(len(self.cli.ok(["selfcheck"])["checks"]), len(alone["checks"]))


# --- a folder kept on its own -------------------------------------------------------------------------

FOLDER_ONLY_SCRIPT = r"""
import json, sys
sys.path.insert(0, %(scripts)r)
for name in %(blocked)r:
    sys.modules[name] = None          # importing it now fails, as a broken install would
import etta
calls = json.loads(open(%(calls)r, encoding="utf-8").read())
outs = []
quiz_id = None
for argv in calls:
    argv = [quiz_id if item == "@quiz_id" else item for item in argv]
    code, out = etta.run(argv)
    outs.append({"argv": argv, "code": code, "out": out})
    if isinstance(out, dict) and out.get("quiz_id") and out.get("ok"):
        quiz_id = out["quiz_id"]
print(json.dumps({"outs": outs, "modules": sorted(sys.modules)}))
"""


class FolderKeptOnItsOwn(unittest.TestCase):
    """Section 1.2: a folder without .etta-sync/link.json behaves exactly as before the shared record."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-clisync-alone-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        self.files = LearnerFiles(os.path.join(self.tmp, "scratch"))

    def day_of_commands(self, home, minute=0):
        """Every command a tutor uses in a sitting, from init to export, each at its own minute."""
        quiz = standard_quiz("A")
        drifted = self.files.write({"q10": {"verdict": "correct", "basis": "key_error"}}, "changes")
        commands = [
            ["init", "--goal-minutes", "30", "--profile-file", self.files.write({"name": "Ada"})],
            ["placement", "probes"], ["placement", "skip"], ["open"], ["status"], ["session"],
            ["brief", CONCEPT, "--for", "lesson"], ["concept", CONCEPT], ["outline", "algebra"],
            ["search", "linear"], ["lesson", "start", CONCEPT],
            ["lesson", "done", CONCEPT, "--rungs", "1", "--worked", "analogy"],
            ["note", "--file", self.files.write({"text": "Likes vectors."})],
            # C325: the warning this quiz draws is accepted.
            ["quiz", "new", "--accept-warnings", CONCEPT, "--kind", "standard", "--file", self.files.write(quiz, "quiz")],
            ["quiz", "status"],
            ["quiz", "submit", "--file", self.files.write(answers_for(quiz, ["q10"]))],
            ["quiz", "submit"],
            ["quiz", "record", "--file", self.files.write(judgments_for(quiz, ["q10"]))],
            ["quiz", "review", "@quiz_id"], ["quiz", "amend", "@quiz_id", "--file", drifted],
            # C325: the warning this quiz draws is accepted.
            ["quiz", "new", "--accept-warnings",
             CONCEPT, "--kind", "standard", "--file", self.files.write(with_set(standard_quiz("B"), 2), "quiz")],
            ["quiz", "discard"],
            ["chart", "--file", self.files.write(CHART)], ["dashboard"], ["progress"], ["badges"], ["forecast"],
            ["set", "daily_goal_minutes", "45"], ["set", "name", "--file", self.files.write({"text": "Ada L"})],
            ["project", "list"], ["rebuild"], ["rebuild", "--apply"], ["export"], ["doctor"], ["selfcheck"],
            ["curriculum", "validate"],
        ]
        out = []
        for number, argv in enumerate(commands):
            when = "2026-12-21T%02d:%02d:00Z" % (15 + (minute + number) // 60, (minute + number) % 60)
            out.append(["--home", home, "--now", when] + argv)
        return out

    def run_script(self, calls, blocked=()):
        path = os.path.join(self.tmp, "calls.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(calls, handle)
        script = FOLDER_ONLY_SCRIPT % {"scripts": _paths.SCRIPTS_DIR, "calls": path, "blocked": list(blocked)}
        done = subprocess.run([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=self.tmp, env=clean_env(os.path.join(self.tmp, "userhome")), timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8").splitlines()[-1])

    def test_a_folder_kept_on_its_own_gets_no_sync_field_no_sync_folder_and_no_sync_module(self):
        self.assertIn("ettalib.sync", SYNC_MODULES)
        self.assertIn("ettalib.replay", SYNC_MODULES)
        result = self.run_script(self.day_of_commands(self.home))
        for item in result["outs"]:
            with self.subTest(command=item["argv"][4:]):
                self.assertEqual((item["code"], item["out"].get("ok")), (0, True), item["out"])
                self.assertNotIn("sync", item["out"])
        self.assertTrue(any(item["argv"][4:6] == ["quiz", "amend"] for item in result["outs"]))
        self.assertFalse(os.path.exists(os.path.join(self.home, store.SYNC_DIR)))
        loaded = [name for name in result["modules"] if name in SYNC_MODULES]
        self.assertEqual(loaded, [], "a folder kept on its own never imports the sync modules")

    def test_a_broken_sync_module_cannot_reach_a_folder_kept_on_its_own(self):
        result = self.run_script(self.day_of_commands(self.home), blocked=SYNC_MODULES)
        for item in result["outs"]:
            with self.subTest(command=item["argv"][4:]):
                self.assertEqual((item["code"], item["out"].get("ok")), (0, True), item["out"])
                self.assertNotIn("sync", item["out"])

    def test_a_broken_sync_module_never_turns_a_recorded_change_into_a_failure(self):
        """On a linked folder, a fault in the sync modules comes back inside the "sync" field; the
        change itself is recorded and its reply is a success."""
        home = D.new_learner(self.home, "Ada", WHEN)
        D.link_new(home, "a-page", "computer", WHEN)
        calls = [["--home", home, "--now", "2026-12-21T15:10:00Z", "note", "--file",
                  self.files.write({"text": "Asks good questions."})],
                 ["--home", home, "--now", "2026-12-21T15:11:00Z", "chart", "--file", self.files.write(CHART)],
                 ["--home", home, "--now", "2026-12-21T15:12:00Z", "status"],
                 ["--home", home, "--now", "2026-12-21T15:13:00Z", "open"]]
        result = self.run_script(calls, blocked=["ettalib.sync"])
        note, lesson, status, opened = [item["out"] for item in result["outs"]]
        for out in (note, lesson):
            self.assertIs(out["ok"], True, out)
            self.assertEqual(out["sync"]["error"]["code"], "E_INTERNAL")
            self.assertIn("sync next --check", out["sync"]["error"]["fix"])
        for out in (status, opened):
            self.assertIs(out["ok"], True, out)
            self.assertIs(out["sync"]["linked"], True)
            self.assertEqual(out["sync"]["error"]["code"], "E_INTERNAL")
        self.assertEqual(notes_of(home), ["Asks good questions."])


# --- the "sync" field of a linked folder's replies ---------------------------------------------------------

class LinkedTest(unittest.TestCase):
    """Ada, a learner past placement, whose computer folder is linked to a new record in the page."""

    in_process = True
    script = ETTA

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-clisync-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.object(D, "parse_command", as_argv)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fake = FakeStore()
        self.addCleanup(self.fake.close)
        self.start = self.fake.now()
        self.cli = Cli(self, script=self.script, in_process=self.in_process, cwd=self.tmp)
        self.files = LearnerFiles(os.path.join(self.tmp, "scratch"))
        self.home = os.path.join(self.tmp, "Etta")
        self.computer = CliTutor(self.cli, self.fake, self.fake.default, home=self.home, now=self.at(0))
        self.computer.command(["init", "--goal-minutes", "30", "--profile-file", self.files.write({"name": "Ada"})],
                              self.at(0))
        self.computer.command(["placement", "skip"], self.at(1))
        first = self.computer.command(["sync", "link", "--slug", self.fake.slug, "--new", "--surface", "code"],
                                      self.at(2))
        self.assertEqual(self.computer.begin(first)["step"], "ready")
        self.rec = syncstate.read_link(self.home)["rec"]
        self.sandbox = os.path.join(self.tmp, "sandbox")
        os.makedirs(self.sandbox)

    def at(self, minutes=0, days=0):
        return self.start + timedelta(days=days, minutes=minutes)

    def phone(self, name="phone", when=None):
        return CliTutor(self.cli, self.fake, self.fake.surface(name), kind="chat", now=when or self.at(60),
                        choose="Ada")

    def assertSaved(self, home=None):
        """The store's head is this folder's newest state, and nothing is left unsaved."""
        home = home or self.home
        self.assertEqual(head_of(self.fake, self.rec)["seq"], store.load(home)["seq"])
        brief = self.cli.ok(["status"], home=home, now=self.computer.now)["sync"]
        self.assertEqual(brief, {"linked": True, "unsaved": False, "unknown_outcome": False})

    def assertSameRecord(self, *homes):
        first = carried(homes[0])
        for other in homes[1:]:
            self.assertEqual(first, carried(other))

    def quiz(self, tutor, minute, tag="A", kinds=None):
        """A whole quiz through the command line, each reply's save carried out. Returns the
        record reply; `kinds` collects (command, what its sync field was)."""
        quiz = standard_quiz(tag)
        # C325: the warning this quiz draws is accepted.
        steps = [(["quiz", "new", "--accept-warnings",
                   CONCEPT, "--kind", "standard", "--file", self.files.write(quiz, "quiz")], LATER),
                 (["quiz", "submit", "--file", self.files.write(answers_for(quiz, ["q10"]))], LATER),
                 (["quiz", "submit"], LATER),          # the judging lists again
                 (["quiz", "record", "--file", self.files.write(judgments_for(quiz, ["q10"]))], RECORDED)]
        for number, (argv, expected) in enumerate(steps):
            out = tutor.command(argv, self.at(minute + number))
            self.check_field(out, expected, argv)
            if expected == RECORDED:
                self.assertEqual(tutor.carry(out)["step"], "ready", tutor.steps[-3:])
        return out

    def check_field(self, out, expected, argv):
        if expected == LATER:
            self.assertEqual(out.get("sync"), "later", (argv, out.get("sync")))
        else:
            field = out.get("sync")
            self.assertIsInstance(field, dict, (argv, field))
            self.assertEqual(field["step"]["step"], "write", (argv, field))
            self.assertIn("then", field["step"])
            self.assertNotIn("home", field["step"])


# C339: whether a command's change is offered to the shared record is decided in each command's
# handler (with_sync), so a new command that forgets to decide would have its change saved late.
# Every command of the parser is listed here with what it does on a linked folder, and the test
# below fails for a command that is not listed or whose handler does something else.
BRIEF = "brief"                         # the reply carries {"linked", "unsaved", "unknown_outcome"}
NOTHING = "nothing"                     # it changes nothing the shared record carries
OWN_STEPS = "its own steps"             # a `sync` command: it prints the steps itself
OFFERED = {
    "open": BRIEF,                      # and the save of a curriculum upgrade, when it records one
    "init": NOTHING,                    # a new folder is not linked yet
    "status": BRIEF,
    "session": NOTHING, "brief": NOTHING, "concept": NOTHING, "outline": NOTHING, "search": NOTHING,
    # C411: "lesson notes" was LATER here (the page went with the next save). The correction is
    # recorded as an event of its own now, so it is offered to the shared record like any other.
    "lesson start": LATER, "lesson done": RECORDED, "lesson notes": RECORDED,
    "note": RECORDED,
    "next": RECORDED,                   # when it adds or clears a request
    "mistakes": NOTHING,
    "placement probes": NOTHING, "placement skip": RECORDED,
    "quiz plan": NOTHING, "quiz new": LATER, "quiz status": NOTHING, "quiz save": RECORDED,
    "quiz submit": LATER, "quiz record": RECORDED, "quiz discard": LATER, "quiz review": NOTHING,
    "quiz amend": RECORDED,
    "chart": LATER,
    "progress": NOTHING, "badges": NOTHING,
    "dashboard": LATER,
    "forecast": NOTHING,
    "project list": NOTHING, "project brief": LATER, "project record": RECORDED,
    "set": RECORDED,
    "export": NOTHING,                  # exports/ is never carried
    "import": RECORDED,                 # once applied
    "rebuild": RECORDED,                # with --apply
    "doctor": NOTHING, "selfcheck": NOTHING, "curriculum validate": NOTHING,
    "sync next": OWN_STEPS, "sync status": OWN_STEPS, "sync page": OWN_STEPS, "sync link": OWN_STEPS,
    "sync unlink": OWN_STEPS, "sync sitting-file": OWN_STEPS, "sync adopt": OWN_STEPS, "sync verify": OWN_STEPS,
}


def commands_of(parser, words=()):
    """Every command the parser takes, as ("quiz new", its handler)."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found = []
            for name, sub in action.choices.items():
                found.extend(commands_of(sub, words + (name,)))
            return found
    return [(" ".join(words), parser.get_default("handler"))]


def asked_of_the_shared_record(handler):
    """What a command's handler asks for, read from its code: RECORDED and LATER for with_sync
    with and without recorded=False, BRIEF for sync_brief or open's with_upgrade."""
    found = set()
    for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(handler)))):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id == "with_sync":
            later = any(word.arg == "recorded" and getattr(word.value, "value", None) is False
                        for word in node.keywords)
            found.add(LATER if later else RECORDED)
        elif node.func.id in ("sync_brief", "with_upgrade"):
            found.add(BRIEF)
    return sorted(found)


class EveryCommandDecides(unittest.TestCase):
    """C339: no command is left without a decision on what a linked folder's reply carries."""

    def test_every_command_says_what_it_offers_the_shared_record(self):
        commands = commands_of(etta.build_parser())
        self.assertGreater(len(commands), 40)
        for name, handler in commands:
            with self.subTest(command=name):
                self.assertIn(name, OFFERED,
                              "`%s` is a new command: decide whether it records a change (with_sync), is a step "
                              "toward one (with_sync, recorded=False) or changes nothing the shared record "
                              "carries, then list it in OFFERED here and at the top of etta.py" % name)
                expected = [] if OFFERED[name] in (NOTHING, OWN_STEPS) else [OFFERED[name]]
                self.assertEqual(asked_of_the_shared_record(handler), expected, name)
        self.assertEqual(sorted(set(OFFERED) - set(name for name, _ in commands)), [], "commands that are gone")

    def test_the_list_at_the_top_of_etta_py_names_the_same_commands(self):
        text = " ".join(etta.__doc__.split())
        recorded = text[text.index("a command that records a change ("):text.index("a step toward a recorded change")]
        later = text[text.index("a step toward a recorded change ("):text.index("while an earlier save's outcome")]
        for name, offered in sorted(OFFERED.items()):
            with self.subTest(command=name):
                if name != "open" and offered in (RECORDED, LATER):
                    self.assertIn(name, recorded if offered == RECORDED else later)
                    self.assertNotIn(name + ",", later if offered == RECORDED else recorded)
        self.assertIn("open when it records a curriculum upgrade", recorded)

    def test_the_reading_of_a_handler_tells_the_three_apart(self):
        def recorded(call):
            return with_sync(call, {})                                       # noqa: F821

        def later(call):
            return with_sync(call, {},                                       # noqa: F821
                             recorded=False)

        def forgot(call):
            return {"saved": True}

        self.assertEqual(asked_of_the_shared_record(recorded), [RECORDED])
        self.assertEqual(asked_of_the_shared_record(later), [LATER])
        self.assertEqual(asked_of_the_shared_record(forgot), [])


class LinkedReplies(LinkedTest):

    def test_a_recorded_change_carries_its_save_and_a_step_toward_one_carries_later(self):
        recorded = self.quiz(self.computer, 10)
        self.assertSaved()
        # 1.22: the progress pages follow every quiz, but here that would send them to the page each time.
        self.assertNotIn("dashboard.html", recorded["dirty"])
        minute = 20
        drifted = self.files.write({"q10": {"verdict": "correct", "basis": "key_error"}}, "changes")
        for argv, expected in (
                (["quiz", "amend", recorded["quiz_id"], "--file", drifted], RECORDED),
                (["lesson", "start", CONCEPT], LATER),
                (["lesson", "done", CONCEPT, "--rungs", "1", "--worked", "analogy"], RECORDED),
                # C411: this line once required LATER ("C082: a corrected lesson page is a learner's
                # file, as a chart is"). The correction is an event now and is saved at once.
                (["lesson", "notes", CONCEPT, "--notes-file", self.files.write("The corrected page.", "page")],
                 RECORDED),
                (["note", "--file", self.files.write({"text": "Likes vectors."})], RECORDED),
                (["set", "daily_goal_minutes", "45"], RECORDED),
                (["set", "name", "--file", self.files.write({"text": "Ada L"})], RECORDED),
                (["chart", "--file", self.files.write(CHART)], LATER),
                (["dashboard"], LATER),
                # C325: the warning this quiz draws is accepted.
                (["quiz", "new", "--accept-warnings", CONCEPT, "--kind", "standard", "--file",
                  self.files.write(with_set(standard_quiz("B"), 2), "quiz")], LATER),
                (["quiz", "discard"], LATER)):
            with self.subTest(command=argv[:2]):
                minute += 1
                out = self.computer.command(argv, self.at(minute))
                self.check_field(out, expected, argv)
                if expected == RECORDED:
                    self.assertEqual(self.computer.carry(out)["step"], "ready", self.computer.steps[-3:])
                    self.assertSaved()
        # What the steps toward a change wrote goes with the next save.
        self.assertIs(self.computer.command(["status"], self.at(40))["sync"]["unsaved"], True)
        last = self.computer.command(["note", "--file", self.files.write({"text": "Drew a parabola."})], self.at(41))
        self.assertEqual(self.computer.carry(last)["step"], "ready")
        self.assertSaved()
        phone = self.phone(when=self.at(90))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertIn("charts/a-parabola.svg", carried(phone.home))
        self.assertEqual(notes_of(phone.home), ["Likes vectors.", "Drew a parabola."])

    def test_a_project_brief_carries_later_and_its_record_carries_a_save(self):
        shipped = curriculum.default()
        project = "alg_proj_03"
        state = store.load(self.home)
        for cid in shipped.projects()[project]["req"]:          # what the project draws on, as if learned
            store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9, due="2027-02-20",
                                           last_attempt="2027-01-03", last_correct="2027-01-03"))
        store.commit(self.home, state, "test_setup", {})
        brief = self.computer.command(["project", "brief", project], self.at(10))
        self.check_field(brief, LATER, ["project", "brief"])
        result = {"score": 82, "summary": "Works.", "strengths": ["clear"], "improvements": ["test more"],
                  "patterns": [], "files": ["cipher.py"]}
        recorded = self.computer.command(["project", "record", project, "--file", self.files.write(result)],
                                         self.at(11))
        self.check_field(recorded, RECORDED, ["project", "record"])
        self.assertEqual(self.computer.carry(recorded)["step"], "ready")
        self.assertSaved()
        self.assertIn("projects/%s/BRIEF.md" % project, carried(self.home))

    def test_read_only_commands_and_exports_carry_no_sync_field(self):
        for argv in (["session"], ["brief", CONCEPT, "--for", "lesson"], ["progress"], ["badges"], ["forecast"],
                     ["project", "list"], ["quiz", "status"], ["rebuild"], ["export"], ["doctor"], ["selfcheck"]):
            with self.subTest(command=argv):
                self.assertNotIn("sync", self.computer.command(argv, self.at(10)))

    def test_open_and_status_say_whether_the_folder_is_linked_and_has_unsaved_work(self):
        saved = {"linked": True, "unsaved": False, "unknown_outcome": False}
        self.assertEqual(self.computer.command(["status"], self.at(3))["sync"], saved)
        opened = self.cli.ok(["open", "--root", self.tmp], now=self.at(3))
        self.assertEqual((opened["found"], opened["sync"]), (1, saved))
        self.assertEqual(self.computer.command(["open"], self.at(3))["sync"], saved)
        # A chart is a step toward a change: it is unsaved until the next save.
        self.computer.command(["chart", "--file", self.files.write(CHART)], self.at(4))
        self.assertEqual(self.computer.command(["status"], self.at(5))["sync"], dict(saved, unsaved=True))
        self.assertEqual(self.computer.command(["open"], self.at(5))["sync"], dict(saved, unsaved=True))
        self.assertEqual(self.computer.closing()["step"], "ready")
        self.assertEqual(self.computer.command(["status"], self.at(6))["sync"], saved)

    def test_sync_status_which_marks_what_it_reported_holds_the_folders_lock(self):
        # End review (C067): `sync status` writes link.json (which files kept on this device only
        # the learner has been told of) and was the one sync command that did so without the
        # folder's lock, so it changed a folder while another command held it.
        big = "projects/demo/scan.png"
        store.write_raw(self.home, big, b"x" * (constants.PROJECT_FILE_MAX_BYTES + 1), int(self.at(4).timestamp()) * 10 ** 9)
        lock = os.path.join(self.home, store.LOCK_FILE)
        with open(lock, "wb") as handle:
            handle.write(b"4242 another-command\n")
        before = snapshot(self.home)
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            self.cli.fails("E_BUSY", ["sync", "status"], home=self.home, now=self.at(5))
        self.assertEqual(snapshot(self.home), before, "nothing was written while another command held the folder")
        os.remove(lock)
        told = self.computer.command(["sync", "status"], self.at(6))
        self.assertEqual([item["path"] for item in told["kept_here_not_told"]], [big])
        self.assertEqual(self.computer.command(["sync", "status"], self.at(7))["kept_here_not_told"], [])
        self.assertFalse(os.path.exists(lock))

    def test_a_sitting_begun_with_a_root_holds_the_lock_of_the_working_copy_it_finds(self):
        # End review (C067): `sync next --start --root` names no --home, so `run` holds no lock
        # for it. In a chat whose working copy is already there it settles a save, replays a
        # sitting set aside and writes this folder's sync files all the same, and did so while
        # another command held the folder.
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        argv = ["sync", "next", "--start", "--surface", "chat", "--slug", self.fake.slug, "--root", self.sandbox,
                "--record", self.rec]
        lock = os.path.join(phone.home, store.LOCK_FILE)
        with open(lock, "wb") as handle:
            handle.write(b"4242 another-command\n")
        before = snapshot(phone.home)
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            self.cli.fails("E_BUSY", argv, now=self.at(70))
        self.assertEqual(snapshot(phone.home), before, "nothing was written while another command held the folder")
        os.remove(lock)
        again = self.cli.ok(argv, now=self.at(71))
        self.assertEqual((again["step"], again["home"]), ("read", phone.home))
        self.assertFalse(os.path.exists(lock))

    def test_open_saves_the_curriculum_upgrade_it_records(self):
        state = store.load(self.home)
        state["curriculum"] = {"id": "astrolabe-421", "version": 3}      # as an older Etta wrote it
        store.commit(self.home, state, "test_setup", {})
        marker_path = os.path.join(self.home, "etta.json")
        with open(marker_path, encoding="utf-8") as handle:
            marker = json.load(handle)
        marker["curriculum"] = {"id": "astrolabe-421", "version": 3}
        with open(marker_path, "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        opened = self.computer.command(["open"], self.at(10))
        self.assertIn("curriculum_upgrade", opened)
        field = opened["sync"]
        self.assertEqual((field["linked"], field["unsaved"], field["unknown_outcome"]), (True, True, False))
        self.assertEqual(field["step"]["step"], "write")
        self.assertEqual(self.computer.carry(opened)["step"], "ready")
        self.assertSaved()
        again = self.computer.command(["open"], self.at(11))
        self.assertNotIn("curriculum_upgrade", again)
        self.assertEqual(again["sync"], {"linked": True, "unsaved": False, "unknown_outcome": False})

    def test_placement_results_carry_their_save(self):
        ben = os.path.join(self.tmp, "Ben")
        laptop = CliTutor(self.cli, self.fake, self.fake.surface("laptop"), home=ben, now=self.at(30))
        laptop.command(["init", "--goal-minutes", "30", "--profile-file", self.files.write({"name": "Ben"})],
                       self.at(30))
        first = laptop.command(["sync", "link", "--slug", self.fake.slug, "--new"], self.at(31))
        self.assertEqual(laptop.begin(first)["step"], "ready")
        skipped = laptop.command(["placement", "skip"], self.at(32))
        self.check_field(skipped, RECORDED, ["placement", "skip"])
        self.assertEqual(laptop.carry(skipped)["step"], "ready")
        rec = syncstate.read_link(ben)["rec"]
        self.assertNotEqual(rec, self.rec)
        self.assertEqual(head_of(self.fake, rec)["seq"], store.load(ben)["seq"])

    def test_rebuild_that_changes_the_record_carries_its_save(self):
        self.quiz(self.computer, 10)
        state = store.load(self.home)
        del state["_base"]
        state["xp"]["total"] = 5000                                     # as hand-editing state.json would
        snapshot_state = dict((key, value) for key, value in state.items() if not key.startswith("_"))
        snapshot_state["checksum"] = store.checksum(snapshot_state)
        with open(os.path.join(self.home, "state.json"), "w", encoding="utf-8") as handle:
            json.dump(snapshot_state, handle)
        self.assertNotIn("sync", self.computer.command(["rebuild"], self.at(20)))
        applied = self.computer.command(["rebuild", "--apply"], self.at(21))
        self.assertIs(applied["applied"], True)
        self.check_field(applied, RECORDED, ["rebuild", "--apply"])
        self.assertEqual(self.computer.carry(applied)["step"], "ready")
        self.assertSaved()

    def test_an_import_carries_its_save_only_once_applied(self):
        def imported(home, path, apply=False, now=None, cur=None):
            if apply:
                D.note(home, "Brought in from an export.", now)
            return {"applied": bool(apply), "dirty": []}

        with mock.patch.object(transfer, "import_bundle", imported):
            dry = self.computer.command(["import", os.path.join(self.tmp, "export.zip")], self.at(10))
            self.assertNotIn("sync", dry)
            done = self.computer.command(["import", os.path.join(self.tmp, "export.zip"), "--apply"], self.at(11))
        self.check_field(done, RECORDED, ["import", "--apply"])
        self.assertEqual(self.computer.carry(done)["step"], "ready")
        self.assertSaved()
        # The real import refuses a folder that is linked: nothing is written, and an error has no sync field.
        other = os.path.join(self.tmp, "Other")
        self.cli.ok(["init", "--goal-minutes", "30"], home=other, now=self.at(12))
        exported = self.cli.ok(["export"], home=other, now=self.at(13))
        refused = self.cli.fails("E_HOME_NOT_EMPTY", ["import", os.path.join(other, exported["path"]), "--apply"],
                                 home=self.home, now=self.at(14))
        self.assertNotIn("sync", refused)

    def test_while_a_save_outcome_is_unknown_every_reply_carries_the_check(self):
        note = self.computer.command(["note", "--file", self.files.write({"text": "First note."})], self.at(10))
        self.check_field(note, RECORDED, ["note"])
        # The turn ended before the write was made or its reply came back: nobody knows its outcome.
        check = {"then": "sync next --check"}
        for argv in (["lesson", "start", CONCEPT], ["note", "--file", self.files.write({"text": "Second note."})],
                     ["chart", "--file", self.files.write(CHART)]):
            with self.subTest(command=argv[:2]):
                self.assertEqual(self.computer.command(argv, self.at(11))["sync"], check)
        unknown = {"linked": True, "unsaved": True, "unknown_outcome": True}
        self.assertEqual(self.computer.command(["status"], self.at(12))["sync"], unknown)
        self.assertEqual(self.computer.command(["open"], self.at(12))["sync"], unknown)
        last = self.computer.command(["dashboard"], self.at(13))
        self.assertEqual(self.computer.carry(last)["step"], "ready")
        self.assertSaved()
        phone = self.phone(when=self.at(30))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertEqual(notes_of(phone.home), ["First note.", "Second note."])

    def test_a_sync_field_that_cannot_be_worked_out_never_fails_the_command(self):
        with mock.patch.object(sync, "reply_field", side_effect=RuntimeError("a fault in the sync module")):
            out = self.computer.command(["note", "--file", self.files.write({"text": "Kept anyway."})], self.at(10))
        self.assertEqual(out["sync"]["error"]["code"], "E_INTERNAL")
        self.assertIn("a fault in the sync module", out["sync"]["error"]["message"])
        self.assertEqual(notes_of(self.home), ["Kept anyway."])
        with mock.patch.object(sync, "status_brief", side_effect=RuntimeError("another fault")):
            status = self.computer.command(["status"], self.at(11))
        self.assertEqual((status["sync"]["linked"], status["sync"]["error"]["code"]), (True, "E_INTERNAL"))
        # The next save carries the note all the same.
        self.assertEqual(self.computer.check()["step"], "ready")
        self.assertSaved()


# --- whole sittings through the real command line -------------------------------------------------------

class ThroughTheCommandLine(LinkedTest):
    """The driver's tutor, every command run as a separate program, as the tutor runs it."""

    in_process = False

    def test_a_computer_folder_and_a_phone_chat_keep_one_record(self):
        self.quiz(self.computer, 10)
        phone = self.phone()
        ready = phone.start(slug=self.fake.slug, root=self.sandbox)
        self.assertEqual(ready["step"], "ready")
        self.assertEqual(phone.home, os.path.join(self.sandbox, syncstate.RECORDS_DIR, self.rec))
        self.assertSameRecord(self.home, phone.home)
        self.assertFalse(any("code_tool" in step for step in phone.steps), "a chat's steps name no Claude Code tool")
        note = phone.command(["note", "--file", self.files.write({"text": "Studied on the bus."})], self.at(70))
        self.check_field(note, RECORDED, ["note"])
        self.assertEqual(phone.carry(note)["step"], "ready")
        # The computer's next sitting loads the phone's note.
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(notes_of(self.home), ["Studied on the bus."])
        self.assertSaved()

    def test_another_device_saving_first_is_replayed_on_top(self):
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        computer_note = self.computer.command(["note", "--file", self.files.write({"text": "From the computer."})],
                                              self.at(61))
        self.assertEqual(self.computer.carry(computer_note)["step"], "ready")
        phone_note = phone.command(["note", "--file", self.files.write({"text": "From the phone."})], self.at(62))
        self.assertEqual(phone.carry(phone_note)["step"], "ready", phone.steps[-3:])
        self.assertIn("Your other device saved some work", phone.said_text())
        self.computer.now = self.at(90)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(sorted(notes_of(self.home)), ["From the computer.", "From the phone."])

    def test_a_lesson_page_corrected_on_the_device_that_saves_second_reaches_every_device(self):
        # C411: the corrected page was left behind when the sitting was set aside and replayed,
        # and the learner was told to update Etta.
        def page(name, text):
            path = os.path.join(self.files.folder, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
            return path
        wrong = "The square root of 9 is either 3 or -3."
        right = "The square root of 9 is 3. Both 3 and -3 solve x squared equals 9."
        self.computer.command(["lesson", "start", CONCEPT], self.at(10))
        done = self.computer.command(["lesson", "done", CONCEPT, "--notes-file", page("page.md", wrong)], self.at(15))
        self.assertEqual(self.computer.carry(done)["step"], "ready")
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        computer_note = self.computer.command(["note", "--file", self.files.write({"text": "From the computer."})],
                                              self.at(61))
        self.assertEqual(self.computer.carry(computer_note)["step"], "ready")
        corrected = phone.command(["lesson", "notes", CONCEPT, "--notes-file", page("corrected.md", right)],
                                  self.at(62))
        self.check_field(corrected, RECORDED, ["lesson", "notes"])
        self.assertEqual(phone.carry(corrected)["step"], "ready", phone.steps[-3:])
        said = phone.said_text()
        self.assertIn("Your other device saved some work", said)
        self.assertIn("Added to your record: the corrected notes for the lesson on %s." % done["concept"]["title"],
                      said)
        self.assertNotIn("update Etta", said)
        self.computer.now = self.at(90)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        for home in (self.home, phone.home):
            with open(os.path.join(home, *done["notes_path"].split("/")), encoding="utf-8") as handle:
                text = handle.read()
            self.assertEqual((text.count(right), text.count(wrong), text.count("*Corrected ")), (1, 0, 1), text)
        self.assertEqual(notes_of(self.home), ["From the computer."])
        self.assertSaved()

    def test_a_lost_reply_and_a_stopped_sitting_are_settled_without_writing_twice(self):
        self.computer.surface.lose_reply(on="write")
        note = self.computer.command(["note", "--file", self.files.write({"text": "Reply lost."})], self.at(10))
        self.assertEqual(self.computer.carry(note)["step"], "ready")
        self.assertSaved()
        self.computer.surface.stop_after(0)
        note = self.computer.command(["note", "--file", self.files.write({"text": "Sitting stopped."})], self.at(11))
        self.assertIs(self.computer.carry(note)["stopped"], True)
        self.assertIs(self.computer.command(["status"], self.at(12))["sync"]["unknown_outcome"], True)
        self.computer.surface.resume()
        later = self.computer.command(["lesson", "start", CONCEPT], self.at(13))
        self.assertEqual(later["sync"], {"then": "sync next --check"})
        self.assertEqual(self.computer.carry(later)["step"], "ready")
        self.assertSaved()
        self.assertEqual(notes_of(self.home), ["Reply lost."] + ["Sitting stopped."])

    def test_a_whole_copy_of_the_record_goes_into_an_empty_folder_named_exactly(self):
        self.quiz(self.computer, 10)
        copy_home = os.path.join(self.tmp, "Copy")
        laptop = CliTutor(self.cli, self.fake, self.fake.surface("laptop"), home=copy_home, now=self.at(30))
        first = laptop.command(["sync", "link", "--slug", self.fake.slug, "--record", self.rec], self.at(30))
        self.assertEqual(laptop.begin(first)["step"], "ready")
        self.assertEqual(laptop.home, copy_home)
        self.assertSameRecord(self.home, copy_home)
        self.assertEqual(syncstate.read_link(copy_home)["rec"], self.rec)
        # A folder that holds another folder is never searched for an Etta folder by sync link:
        # nothing inside it is touched.
        holder = os.path.join(self.tmp, "Holder")
        shutil.copytree(self.home, os.path.join(holder, "Etta"), ignore=shutil.ignore_patterns(store.SYNC_DIR))
        before = snapshot(holder)
        self.cli.fails("E_NO_HOME", ["sync", "link", "--slug", self.fake.slug, "--record", self.rec], home=holder,
                       now=self.at(31))
        self.assertEqual(snapshot(holder), before)

    def test_verify_and_the_status_of_the_record_through_the_command_line(self):
        self.quiz(self.computer, 10)
        report = self.computer.begin(self.computer.command(["sync", "verify"], self.at(20)))
        self.assertEqual(report["step"], "ready")
        self.assertTrue(report["verify"]["parts"])
        status = self.computer.command(["sync", "status"], self.at(21))
        self.assertIs(status["linked"], True)
        self.assertEqual((status["record"]["id"], status["unsaved"], status["unknown_outcome"]),
                         (self.rec, False, False))


class FromAReadOnlySkillCopy(LinkedTest):
    """The same sittings from an installed copy of the skill that cannot be written to: nothing
    inside it is written or touched (SPEC-2's promise, kept by the sync commands too)."""

    in_process = False

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="etta-clisync-ro-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.skill = os.path.join(tmp, "installed", "etta-tutor")
        shutil.copytree(_paths.SKILL_DIR, self.skill, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        set_writable(self.skill, False)
        self.addCleanup(set_writable, self.skill, True)
        self.before = snapshot(self.skill)
        self.script = os.path.join(self.skill, "scripts", "etta.py")
        LinkedTest.setUp(self)

    def test_a_sitting_on_two_devices_from_a_read_only_copy_writes_nothing_in_it(self):
        self.quiz(self.computer, 10)
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        note = phone.command(["note", "--file", self.files.write({"text": "From a read-only copy."})], self.at(70))
        self.assertEqual(phone.carry(note)["step"], "ready")
        self.computer.now = self.at(80)
        self.assertEqual(self.computer.start()["step"], "ready")
        verified = self.computer.begin(self.computer.command(["sync", "verify"], self.at(81)))
        self.assertEqual(verified["step"], "ready")
        self.computer.command(["sync", "status"], self.at(82))
        self.computer.command(["selfcheck"], self.at(83))
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(snapshot(self.skill), self.before, "nothing inside the skill folder was written or touched")


if __name__ == "__main__":
    unittest.main()
