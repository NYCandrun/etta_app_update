"""Faults that the review of the audit fixes confirmed, each with a test that fails on the
code as it stood before its repair (a test that only guards a repair says so).

The learner's folder (ettalib/store.py, transfer.py, projects.py):
- a folder that lets files be made but not removed no longer refuses every save for the first
  minute after the lock file is made, and its leftover temporary files stay few and empty;
- a quiz command that finds the folder's lock held is refused before it writes the quiz in
  progress, and a project review before it writes its two files;
- the event that records the import of an incomplete export carries the whole state, so the
  imported folder's history can still rebuild its record.

Projects, charts and the mixed sheet (projects.py, chart.py, the references):
- the `project brief` reply names the given data made in an earlier sitting, and the tutor is
  told to use them as they are;
- project feedback that is cut to fit is named in the reply's warnings, and the limits are stated;
- an axis whose neighboring ticks share a label is named in a warning;
- the reference says a planned mixed sheet may hold one concept more or one fewer than offered.

Two devices (replay.py, syncstate.py, synccmds.py):
- a regrade both devices made differently is named as not carried;
- a setting changed twice in one sitting ends at its last value;
- `sync status` lists a file whose name cannot be carried, with its reason;
- the reference says what a replay carries of a relabel (all of it, since the quiz log).

Quizzes (mathq.py, quizschema.py, quizflow.py):
- two whole numbers too large for a float to tell apart are compared exactly;
- two questions that differ only in the letter case of a symbol are two questions;
- a relabeled mistake is counted once at the quiz's next correction (C301: by the quiz and
  question each kept mistake names; the engine no longer catches up a relabel that an earlier
  engine made, since no record of that engine is read).

And two paths that only library tests covered, through the command line: an import over a quiz
in progress, and `sync unlink --keep folder` with set-aside work that cannot be written.

Standard library only.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

import _paths
from test_audit_store import HomeCase, at, temporary_files, tree, write_lock
import test_cli
from test_cli import CUR, ETTA, CliCase
from test_cli import at as minute_at
from test_quizflow_support import answers_for, choice_quiz, judgments_for, sheet, standard_quiz

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants, mathq, partkeys, projects, replay, replayaside, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

import test_audit_progress  # noqa: E402
import test_audit_sync  # noqa: E402
from test_cli_sync import LinkedTest  # noqa: E402

from test_sync_replay import ReplayCase  # noqa: E402
from test_sync_replay import at as replay_at  # noqa: E402


# --- the folder's lock and temporary files where nothing can be removed -----------------------

# Runs etta.py in a process where the folder refuses every removal ("remove") or every removal
# and every rename ("remove,rename"), as an append-only or bridged folder does.
REFUSING = r"""
import os, runpy, sys

def refuse(*args, **kwargs):
    raise PermissionError(1, "Operation not permitted")

refused, script = sys.argv[1].split(","), sys.argv[2]
if "remove" in refused:
    os.remove = os.unlink = refuse
if "rename" in refused:
    os.replace = os.rename = refuse
sys.argv = sys.argv[2:]
runpy.run_path(script, run_name="__main__")
"""


class AFolderThatRemovesNothingOnTheCommandLine(CliCase):
    """Each command is a process of its own, as the tutor runs it."""

    def refusing(self, refused, *args, now):
        wrapper = self.write("refusing.py", REFUSING)
        done = subprocess.run([sys.executable, "-B", wrapper, refused, ETTA, "--home", self.home, "--now", now]
                              + [str(arg) for arg in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=self.scratch, env=self.env, timeout=120)
        self.assertEqual(done.stderr, b"")
        return json.loads(done.stdout.decode("utf-8"))

    def test_the_commands_of_a_first_sitting_are_all_saved(self):
        # What onboarding runs one after the other, well inside the lock's first minute.
        started = time.monotonic()
        replies = [self.refusing("remove", "init", "--goal-minutes", "30", "--utc-offset", "0",
                                 now="2026-12-21T15:00:00Z"),
                   self.refusing("remove", "set", "route", "direct", now="2026-12-21T15:00:20Z"),
                   self.refusing("remove", "placement", "skip", now="2026-12-21T15:00:40Z"),
                   self.refusing("remove", "set", "days_per_week", "4", now="2026-12-21T15:01:00Z")]
        self.assertEqual([(reply["ok"], reply.get("code")) for reply in replies], [(True, None)] * 4, replies)
        self.assertLess(time.monotonic() - started, 4 * store.LOCK_WAIT_SECONDS, "no command waited for a lock")
        state = self.state()
        self.assertEqual((state["seq"], state["settings"]["days_per_week"]), (3, 4))
        self.assertEqual(store.repeated_seqs(self.home), [])
        self.assertIs(self.etta("doctor")["healthy"], True)

    def test_temporary_files_do_not_pile_up_where_renaming_is_refused_too(self):
        self.refusing("remove,rename", "init", "--goal-minutes", "30", "--utc-offset", "0",
                      now="2026-12-21T15:00:00Z")
        counts = []
        for minute in range(1, 9):
            reply = self.refusing("remove,rename", "set", "days_per_week", 1 + minute % 7,
                                  now="2026-12-21T15:%02d:00Z" % minute)
            self.assertIs(reply["ok"], True, reply)
            counts.append(len(temporary_files(self.home)))
        self.assertEqual(counts[2:], [counts[2]] * 6, "the same few leftovers after three saves and after eight")
        files = tree(self.home)
        # (The folder probe that `init` makes leaves its own few bytes, as it always did.)
        self.assertEqual([path for path in temporary_files(self.home)
                          if files[path] and not path.startswith(".etta-probe")], [],
                         "no leftover holds a copy of the learner's record")
        self.assertEqual(self.state()["settings"]["days_per_week"], 2)
        self.assertIs(self.etta("doctor")["healthy"], True)


class AFolderThatRemovesNothing(HomeCase):

    def refuse_removal(self, only=None):
        """os.remove refused inside the learner's folder (for one file name, or for every file)."""
        real = os.remove

        def refuse(path, *args, **kwargs):
            inside = os.path.abspath(str(path)).startswith(self.home + os.sep)
            if inside and (only is None or os.path.basename(str(path)) == only):
                raise PermissionError(1, "Operation not permitted", str(path))
            return real(path, *args, **kwargs)

        return mock.patch.object(store.os, "remove", side_effect=refuse)

    def test_a_lock_that_could_not_be_removed_does_not_block_the_next_saves(self):
        with self.refuse_removal(only=store.LOCK_FILE), mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            first = self.change("Bea", "2026-12-20T15:05:00Z")
            second = self.change("Cy", "2026-12-20T15:05:10Z")
            third = self.change("Di", "2026-12-20T15:05:20Z")
        self.assertEqual([first["seq"], second["seq"], third["seq"]], [2, 3, 4])
        self.assertEqual(store.load(self.home)["learner"]["name"], "Di")
        self.assertEqual(store.repeated_seqs(self.home), [])

    def test_a_removal_that_failed_only_once_leaves_no_lock_for_good(self):
        with self.refuse_removal(only=store.LOCK_FILE):
            self.change("Bea", "2026-12-20T15:05:00Z")
        self.assertIn(store.LOCK_FILE, tree(self.home), "the folder kept the lock that once")
        held = []
        real_write = store._write_file

        def watched(path, data):
            with open(self.path(store.LOCK_FILE), "rb") as handle:
                held.append(handle.read())
            real_write(path, data)

        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1), \
                mock.patch.object(store, "_write_file", side_effect=watched):
            self.change("Cy", "2026-12-20T15:05:10Z")
        self.assertTrue(held and len(set(held)) == 1, "the next save holds a lock of its own")
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_only_a_lock_that_was_refused_removal_is_dated_as_abandoned(self):
        """Guards the repair: another command's lock, and one this save removed, stay as they are."""
        lock = write_lock(self.home)
        state = store.load(self.home)
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            self.assert_code("E_BUSY", store.commit, self.home, state, "test", {}, now=at("2026-12-20T15:05:00Z"))
        self.assertLess(abs(time.time() - os.path.getmtime(lock)), store.LOCK_ABANDONED_SECONDS)

    def test_a_leftover_temporary_file_is_cleared_and_a_folder_of_that_name_is_no_obstacle(self):
        """Guards the repair: only a file that cannot be removed is written through again."""
        target = self.path("pending", "quiz.json")
        os.makedirs(os.path.dirname(target))
        with open(target + ".tmp", "wb") as handle:
            handle.write(b"left by a command that was cut short")
        store.write_pending(self.home, {"quiz_id": None, "n": 1})
        self.assertEqual(temporary_files(self.home), [])
        os.makedirs(target + ".tmp")
        store.write_pending(self.home, {"quiz_id": None, "n": 2})
        self.assertEqual(store.read_pending(self.home)["n"], 2)
        self.assertEqual(temporary_files(self.home), [])

    def test_every_write_reuses_one_leftover_where_nothing_is_removed_or_renamed(self):
        target = self.path("pending", "quiz.json")
        with self.refuse_removal(), mock.patch.object(store.os, "replace", side_effect=PermissionError(1, "no")):
            for n in range(1, 6):
                store.write_pending(self.home, {"quiz_id": None, "n": n})
        self.assertEqual(store.read_pending(self.home)["n"], 5)
        files = tree(self.home)
        left = [path for path in files if path.startswith("pending/") and path.endswith(".tmp")]
        self.assertEqual(len(left), 2, left)
        self.assertIn("pending/quiz.json.tmp", left)
        self.assertEqual([files[path] for path in left], [b"", b""])
        self.assertTrue(os.path.isfile(target))


# --- a command refused for the folder's lock has written nothing ------------------------------

class ProjectCase(CliCase):
    """A learner on the shipped curriculum with one project open and its brief written."""

    def open_project(self, pid):
        self.placed()
        state = self.state()
        for cid in CUR.projects()[pid]["req"]:
            store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9, due="2027-01-20",
                                           last_attempt="2026-12-20", last_correct="2026-12-20"))
        store.commit(self.home, state, "test_setup", {})
        self.etta("project", "brief", pid)

    def project_files(self, pid):
        return sorted(name for name in os.listdir(os.path.join(self.home, "projects", pid)))


class ACommandRefusedForTheLockTouchesNothing(ProjectCase):
    """The lock is one another command's save left (or holds): E_BUSY says "nothing was saved"."""

    def refused_with_the_lock_held(self, *args, **kwargs):
        home = kwargs.get("home") or self.home
        lock = write_lock(home)
        before = tree(home)
        refused = self.fails("E_BUSY", *args, **kwargs)
        self.assertIn("nothing was saved", refused["message"])
        self.assertEqual(tree(home), before, "no file of the folder was made or changed")
        os.remove(lock)
        return refused

    def test_quiz_new_save_and_submit(self):
        self.placed()
        quiz = standard_quiz("A")
        # C325: the warning this quiz draws is accepted.
        self.refused_with_the_lock_held("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard",
                                        "--file", self.write("quiz.json", quiz), now="2026-12-21T15:10:00Z")
        self.assertIs(self.etta("quiz", "status", now="2026-12-21T15:11:00Z")["pending"], False)
        # Repeating the step, as the error says to, works: no quiz was left in progress.
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard",
                  "--file", self.write("quiz.json", quiz), now="2026-12-21T15:12:00Z")
        self.refused_with_the_lock_held("quiz", "save", "--file", self.write("some.json", {"q1": "a"}),
                                        now="2026-12-21T15:13:00Z")
        answers = self.write("answers.json", answers_for(quiz, ("q2",)))
        self.refused_with_the_lock_held("quiz", "submit", "--file", answers, now="2026-12-21T15:14:00Z")
        self.assertNotEqual(self.etta("quiz", "status", now="2026-12-21T15:14:30Z").get("phase"),
                            "awaiting_judgment")
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q2",))),
                  now="2026-12-21T15:15:00Z")
        recorded = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments_for(quiz, ("q2",))),
                             now="2026-12-21T15:16:00Z")
        self.assertEqual(recorded["score"]["correct"], 9)
        kinds = [event["type"] for path in store.history_paths(self.home) for event in store.events_in(path)]
        self.assertEqual([kind for kind in kinds if kind.startswith("quiz_")],
                         ["quiz_new", "quiz_submit", "quiz_record"])
        self.assertIs(self.etta("doctor", now="2026-12-21T15:17:00Z")["healthy"], True)

    def test_a_project_review_leaves_no_files_and_the_repeat_writes_one_pair(self):
        pid = "alg_proj_03"
        self.open_project(pid)
        result = {"score": 82, "summary": "It works.", "strengths": ["clear"], "improvements": ["test more"]}
        self.refused_with_the_lock_held("project", "record", pid, "--file", self.write("result.json", result),
                                        now="2026-12-21T15:30:00Z")
        self.assertEqual(self.project_files(pid), ["BRIEF.md"])
        recorded = self.etta("project", "record", pid, "--file", self.write("result.json", result),
                             now="2026-12-21T15:31:00Z")
        self.assertEqual(recorded["feedback_path"], "projects/%s/feedback-2026-12-21.md" % pid)
        self.assertEqual(self.project_files(pid),
                         ["BRIEF.md", "evaluation-2026-12-21.json", "feedback-2026-12-21.md"])
        self.assertEqual(self.state()["projects"][pid]["attempts"], 1)


    def test_a_finished_lessons_page_is_not_replaced(self):
        """C071: the new page used to replace the old one before the save was refused."""
        self.placed()
        concept = test_cli.FIRST
        self.etta("lesson", "start", concept, now="2026-12-21T15:10:00Z")
        first = self.etta("lesson", "done", concept, "--notes-file", self.write("first.md", "FIRST PAGE.\n"),
                          now="2026-12-21T15:20:00Z")
        page = next(path for path in first["dirty"] if path.startswith("lessons/"))
        self.assertIn("FIRST PAGE.", self.read(page))
        self.refused_with_the_lock_held("lesson", "done", concept, "--notes-file",
                                        self.write("second.md", "SECOND PAGE.\n"), now="2026-12-21T15:30:00Z")
        self.assertIn("FIRST PAGE.", self.read(page))
        again = self.etta("lesson", "done", concept, "--notes-file", self.write("second.md", "SECOND PAGE.\n"),
                          now="2026-12-21T15:31:00Z")
        self.assertEqual(again["xp"], [])
        self.assertIn("SECOND PAGE.", self.read(page))

    def test_quiz_record_leaves_no_record_and_no_report(self):
        """C024: `quiz record` wrote the quiz's record and report before its save, with no check."""
        self.placed()
        quiz = standard_quiz("A")
        # C325: the warning this quiz draws is accepted.
        started = self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard",
                            "--file", self.write("quiz.json", quiz), now="2026-12-21T15:10:00Z")
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q2",))),
                  now="2026-12-21T15:15:00Z")
        judgments = self.write("judgments.json", judgments_for(quiz, ("q2",)))
        self.refused_with_the_lock_held("quiz", "record", "--file", judgments, now="2026-12-21T15:16:00Z")
        self.assertEqual([path for path in tree(self.home) if path.startswith("quizzes/")], [])
        self.assertEqual(self.etta("quiz", "status", now="2026-12-21T15:16:30Z")["phase"], "awaiting_judgment")
        recorded = self.etta("quiz", "record", "--file", judgments, now="2026-12-21T15:17:00Z")
        self.assertEqual((recorded["quiz_id"], recorded["score"]["correct"]), (started["quiz_id"], 9))

    def test_an_import_keeps_the_quiz_in_progress_and_replaces_nothing(self):
        """C060: an import refused for the lock had already deleted the fresh folder's quiz in
        progress, replaced the record's files and left the mark of an import cut short."""
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        bundle = os.path.join(self.home, self.etta("export", now=minute_at(20))["path"])
        fresh = os.path.join(self.tmp, "Laptop", "Etta")
        self.init(home=fresh)
        probes = self.etta("placement", "probes", home=fresh, now=minute_at(22))["probes"]
        quiz = [dict(test_cli.mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        # C325: the warning this quiz draws is accepted.
        started = self.etta("quiz", "new", "--accept-warnings", "--kind", "placement",
                            "--file", self.write("placement.json", quiz), home=fresh, now=minute_at(23))
        self.etta("quiz", "save", "--file", self.write("part.json", {"answers": {"q1": "b"}}), home=fresh,
                  now=minute_at(24))
        self.refused_with_the_lock_held("import", bundle, "--apply", home=fresh, now=minute_at(25))
        self.assertFalse(os.path.exists(os.path.join(fresh, store.IMPORT_MARK_FILE)))
        status = self.etta("status", home=fresh, now=minute_at(26))
        self.assertEqual(status["pending_quiz"]["quiz_id"], started["quiz_id"])
        # Repeating the step works, and the reply still names the quiz it discards.
        applied = self.etta("import", bundle, "--apply", home=fresh, now=minute_at(27))
        self.assertEqual(applied["discarded_quiz"], {"quiz_id": started["quiz_id"], "kind": "placement"})
        self.assertEqual(self.state(fresh)["concepts"], self.state()["concepts"])


class TwoCommandsAtTheSameMoment(ProjectCase):
    """C067 and the faults it explains (C024, C025, C125): two commands that overlapped could
    both read the record, and the one whose save was then refused had already written a file of
    its own, sometimes over the file of the command that was saved.

    Each test runs one command in this process and, at the moment that command has read the
    record and written nothing yet, a second command as a real process, to its end. The first
    holds the folder's lock from before it read, so the second waits and is refused: it has
    written nothing, and the first's files are the ones the record names."""

    def setUp(self):
        super().setUp()
        previous = os.environ.get("ETTA_NOW")
        self.addCleanup(HomeCase._restore_now, previous)

    def during(self, first, second, now="2026-12-21T16:00:00Z"):
        """Returns (the first command's exit code and reply, the second's reply)."""
        seen = {}
        real_load = store.load

        def load(home, *args, **kwargs):
            state = real_load(home, *args, **kwargs)
            if not seen:
                seen["before"] = tree(self.home)
                try:
                    seen["reply"] = self.fails("E_BUSY", *second, now=now)
                except AssertionError as failure:       # raised below, not taken for a bug of the first command
                    seen["failure"] = failure
                seen["after"] = tree(self.home)
            return state

        with mock.patch.object(store, "load", side_effect=load):
            code, out = etta.run(["--home", self.home, "--now", now] + [str(arg) for arg in first])
        self.assertTrue(seen, "the first command read the record")
        if "failure" in seen:
            raise seen["failure"]
        self.assertIn("nothing was saved", seen["reply"]["message"])
        self.assertEqual(seen["after"], seen["before"], "the refused command made and changed no file")
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertNotIn(store.LOCK_FILE, tree(self.home))
        self.assertEqual(store.repeated_seqs(self.home), [])
        return out, seen["reply"]

    def events(self, kind):
        return [event for path in store.history_paths(self.home) for event in store.events_in(path)
                if event["type"] == kind]

    def test_a_lesson_finished_while_a_setting_is_changed(self):
        self.placed()
        concept = test_cli.FIRST
        self.etta("lesson", "start", concept, now="2026-12-21T15:10:00Z")
        done, _ = self.during(("lesson", "done", concept, "--notes-file", self.write("notes.md", "The page.\n")),
                              ("set", "days_per_week", "4"))
        page = next(path for path in done["dirty"] if path.startswith("lessons/"))
        self.assertIn("The page.", self.read(page))
        self.assertEqual(len(self.events("lesson_done")), 1)
        self.assertEqual(self.events("setting"), [], "the setting was refused, and said so")
        self.assertIs(self.etta("doctor", now="2026-12-21T16:05:00Z")["healthy"], True)

    def submitted(self, quiz):
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard",
                  "--file", self.write("quiz.json", quiz), now="2026-12-21T15:10:00Z")
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q2",))),
                  now="2026-12-21T15:15:00Z")

    def test_two_judgments_of_one_quiz(self):
        """C024: the refused judgment had replaced the saved one's quiz record and report."""
        self.placed()
        quiz = standard_quiz("A")
        self.submitted(quiz)
        kind_one = self.write("kind.json", judgments_for(quiz, ("q2",)))            # 9 of 10
        strict_one = self.write("strict.json", judgments_for(quiz, ("q2", "q8")))   # 8 of 10
        recorded, _ = self.during(("quiz", "record", "--file", kind_one), ("quiz", "record", "--file", strict_one))
        self.assertEqual(recorded["score"]["correct"], 9)
        event, = self.events("quiz_record")
        self.assertEqual(event["payload"]["quiz_id"], recorded["quiz_id"])
        review = self.etta("quiz", "review", recorded["quiz_id"], now="2026-12-21T16:05:00Z")
        self.assertEqual(review["score"]["correct"], 9, "the quiz's file is the one the record names")
        report = next(path for path in recorded["dirty"] if path.startswith("quizzes/") and path.endswith(".md"))
        self.assertIn("9 of 10", self.read(report))
        # Sent again afterward, the other judgment is refused as a quiz already recorded.
        before = tree(self.home)
        again = self.etta("quiz", "record", "--file", strict_one, now="2026-12-21T16:06:00Z", code=2)
        self.assertIn(again["code"], ("E_NO_PENDING_QUIZ", "E_ALREADY_RECORDED"))
        self.assertEqual(tree(self.home), before)
        self.assertIs(self.etta("doctor", now="2026-12-21T16:07:00Z")["healthy"], True)

    def test_two_saves_of_a_quiz_in_progress(self):
        """C025: the refused save had rewritten the quiz in progress, dropping the answer that
        the other command had reported as saved."""
        self.placed()
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard",
                  "--file", self.write("quiz.json", standard_quiz("A")), now="2026-12-21T15:10:00Z")
        self.during(("quiz", "save", "--file", self.write("b.json", {"answers": {"q1": "b"}})),
                    ("quiz", "save", "--file", self.write("a.json", {"answers": {"q1": "a"}})))
        self.assertEqual(store.read_pending(self.home)["saved_answers"], {"q1": "b"})
        self.assertEqual(len(self.events("quiz_save")), 1)

    def test_two_submissions_of_one_quiz(self):
        """C025: a refused submit had left its answers in the quiz in progress, with no event."""
        self.placed()
        quiz = standard_quiz("A")
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard",
                  "--file", self.write("quiz.json", quiz), now="2026-12-21T15:10:00Z")
        first = self.write("first.json", answers_for(quiz, ("q2",)))
        second = self.write("second.json", answers_for(quiz, ("q3", "q4")))
        self.during(("quiz", "submit", "--file", first), ("quiz", "submit", "--file", second))
        self.assertEqual(store.read_pending(self.home)["answers"], answers_for(quiz, ("q2",))["answers"])
        self.assertEqual(len(self.events("quiz_submit")), 1)

    def test_two_reviews_of_one_project(self):
        """C125: the refused review had replaced the saved review's feedback and evaluation."""
        pid = "alg_proj_03"
        self.open_project(pid)
        good = self.write("good.json", {"score": 91, "summary": "Review A scored 91.", "strengths": ["clear"],
                                        "improvements": ["test more"]})
        poor = self.write("poor.json", {"score": 12, "summary": "Review B scored 12.", "strengths": ["a start"],
                                        "improvements": ["finish it"]})
        recorded, _ = self.during(("project", "record", pid, "--file", good), ("project", "record", pid, "--file", poor))
        self.assertEqual(recorded["score"], 91)
        self.assertEqual(self.project_files(pid),
                         ["BRIEF.md", "evaluation-2026-12-21.json", "feedback-2026-12-21.md"])
        event, = self.events("project_record")
        self.assertEqual((event["payload"]["score"], event["payload"]["evaluation"]),
                         (91, "evaluation-2026-12-21.json"))
        self.assertEqual(json.loads(self.read(recorded["evaluation_path"]))["result"]["score"], 91)
        self.assertIn("91 out of 100", self.read(recorded["feedback_path"]))
        self.assertEqual(self.state()["projects"][pid]["submissions"][0]["score"], 91)


class AReviewWhoseSaveIsRefusedLeavesNoFiles(ProjectCase):
    """The other kind of E_BUSY: another command saved while this one ran."""

    def test_a_project_review_leaves_no_files_and_the_repeat_writes_one_pair(self):
        pid = "alg_proj_03"
        self.open_project(pid)
        stale = self.state()
        self.etta("set", "days_per_week", "5", now="2026-12-21T15:20:00Z")
        result = {"score": 82, "summary": "It works.", "strengths": ["clear"], "improvements": ["test more"]}
        with self.assertRaises(EttaError) as caught:
            projects.record(self.home, stale, CUR, pid, dict(result), at("2026-12-21T15:30:00Z"))
        self.assertEqual(caught.exception.code, "E_BUSY")
        self.assertEqual(self.project_files(pid), ["BRIEF.md"])
        recorded = self.etta("project", "record", pid, "--file", self.write("result.json", result),
                             now="2026-12-21T15:31:00Z")
        self.assertEqual(recorded["feedback_path"], "projects/%s/feedback-2026-12-21.md" % pid)
        self.assertEqual(self.project_files(pid),
                         ["BRIEF.md", "evaluation-2026-12-21.json", "feedback-2026-12-21.md"])


class TheEarlyCheckWaitsAsTheSaveDoes(HomeCase):

    def test_a_lock_that_goes_while_the_check_waits_does_not_refuse_the_command(self):
        """Guards the repair: the early check waits for a save in progress, as the save itself does."""
        lock = write_lock(self.home)
        state = store.load(self.home)
        real_sleep = time.sleep

        def lock_goes(seconds):
            if os.path.exists(lock):
                os.remove(lock)
            real_sleep(seconds)

        with mock.patch.object(store.time, "sleep", side_effect=lock_goes):
            store.refuse_if_stale(self.home, state)
        self.assertFalse(os.path.exists(lock))

    def test_an_abandoned_lock_and_no_lock_let_the_command_go_on(self):
        """Guards the repair: only a lock a command may still hold makes the check wait."""
        state = store.load(self.home)
        store.refuse_if_stale(self.home, state)
        lock = write_lock(self.home, store.LOCK_ABANDONED_SECONDS + 30)
        started = time.monotonic()
        store.refuse_if_stale(self.home, state)
        self.assertLess(time.monotonic() - started, store.LOCK_WAIT_SECONDS / 2)
        self.assertTrue(os.path.exists(lock), "the check takes no lock and removes none")

    def test_a_held_lock_refuses_with_the_words_of_the_save(self):
        write_lock(self.home)
        state = store.load(self.home)
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            error = self.assert_code("E_BUSY", store.refuse_if_stale, self.home, state)
        self.assertIn("nothing was saved", error.message)
        self.assertIn("wait a minute", error.fix)


# --- an import of an export made across a hole in the history ---------------------------------

class AnImportAcrossAHoleInTheHistory(CliCase):

    def events(self, home):
        return [event for path in store.history_paths(home) for event in store.events_in(path)]

    def source_with_a_hole(self):
        """A folder whose state.json is behind its history, with one line of that history lost."""
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        with open(os.path.join(self.home, "state.json"), "rb") as handle:
            early = handle.read()
        seq_then = self.state()["seq"]
        self.etta("set", "days_per_week", "5", now="2026-12-21T15:20:00Z")
        self.etta("note", "--file", self.write("note.json", {"text": "Likes worked examples."}),
                  now="2026-12-21T15:21:00Z")
        self.sit("alg_002", "standard", standard_quiz("B"), 30)
        for name in ("state.json", "state.json.bak"):
            with open(os.path.join(self.home, name), "wb") as handle:
                handle.write(early)
        for name in os.listdir(os.path.join(self.home, "backups")):
            os.remove(os.path.join(self.home, "backups", name))
        day = store.history_paths(self.home)[-1]
        with open(day, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        with open(day, "w", encoding="utf-8") as handle:
            handle.write("\n".join(line for line in lines if json.loads(line)["seq"] != seq_then + 2) + "\n")
        return seq_then

    def test_the_imported_history_can_still_rebuild_the_imported_record(self):
        self.source_with_a_hole()
        self.assertIn("log_gap", self.etta("status", now="2026-12-21T17:00:00Z"))
        exported = self.etta("export", now="2026-12-21T17:01:00Z")
        self.assertIs(exported["complete"], False)
        fresh = os.path.join(self.root, "Etta-new")
        self.init(home=fresh, now="2026-12-21T17:05:00Z")
        imported = self.etta("import", os.path.join(self.home, exported["path"]), "--apply", home=fresh,
                             now="2026-12-21T17:06:00Z")
        self.assertIs(imported["complete_at_export"], False)
        event = [event for event in self.events(fresh) if event["type"] == "import"][-1]
        self.assertIs(event.get("full"), True, "the import's own event records the whole state")
        rebuilt = self.etta("rebuild", home=fresh, now="2026-12-21T17:07:00Z")
        self.assertIs(rebuilt["identical"], True, rebuilt)
        self.etta("set", "days_per_week", "3", home=fresh, now="2026-12-21T17:08:00Z")
        self.assertIs(self.etta("rebuild", home=fresh, now="2026-12-21T17:09:00Z")["identical"], True)
        # With every snapshot lost on the new device, the history gives the same record back.
        kept = self.state(fresh)
        for name in ("state.json", "state.json.bak"):
            os.remove(os.path.join(fresh, name))
        for name in os.listdir(os.path.join(fresh, "backups")):
            os.remove(os.path.join(fresh, "backups", name))
        again = self.state(fresh)
        for section in ("concepts", "xp", "settings", "learner"):
            self.assertEqual(again[section], kept[section], section)

    def test_a_complete_export_is_imported_with_an_ordinary_event(self):
        """Guards the repair: only an export that was not complete costs a whole-state event."""
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        exported = self.etta("export", now="2026-12-21T17:01:00Z")
        self.assertIs(exported["complete"], True)
        fresh = os.path.join(self.root, "Etta-new")
        self.init(home=fresh, now="2026-12-21T17:05:00Z")
        self.etta("import", os.path.join(self.home, exported["path"]), "--apply", home=fresh,
                  now="2026-12-21T17:06:00Z")
        event = [event for event in self.events(fresh) if event["type"] == "import"][-1]
        self.assertFalse(event.get("full"))
        self.assertIs(self.etta("rebuild", home=fresh, now="2026-12-21T17:07:00Z")["identical"], True)


# --- a project's given data are made once ------------------------------------------------------

def instructions(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as handle:
        return handle.read()


REFERENCES = os.path.join(_paths.SKILL_DIR, "references")


class GivenDataAreMadeOnce(ProjectCase):

    def test_the_brief_reply_names_what_was_given_in_an_earlier_sitting(self):
        pid = "alg_proj_03"
        self.open_project(pid)
        first = self.etta("project", "brief", pid, now="2026-12-21T16:00:00Z")
        self.assertEqual(first["given"], [])
        folder = os.path.join(self.home, "projects", pid)
        for name, text in (("GIVEN.md", "# Given\n"), ("given-sales.csv", "month,units\n1,40\n"),
                           ("my-fit.txt", "the learner's own work so far\n")):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                handle.write(text)
        os.makedirs(os.path.join(folder, "given-folder"))
        before = tree(self.home)
        later = self.etta("project", "brief", pid, now="2026-12-26T16:00:00Z")
        self.assertEqual(later["given"], ["projects/%s/GIVEN.md" % pid, "projects/%s/given-sales.csv" % pid])
        after = tree(self.home)
        for path in ("projects/%s/GIVEN.md" % pid, "projects/%s/given-sales.csv" % pid,
                     "projects/%s/my-fit.txt" % pid):
            self.assertEqual(after[path], before[path], "the engine leaves the given files as they are")

    def test_the_tutor_is_told_to_use_what_exists_and_never_make_it_again(self):
        extras = instructions(REFERENCES, "extras.md")
        bullet = extras.split("**What a brief says is supplied or given, you provide", 1)[1].split("\n\n", 1)[0]
        self.assertNotIn("make it now (", bullet, "the instruction to make the data is no longer unconditional")
        for words in ("`given`", "made in an earlier sitting", "use them as they are",
                      "never make or change them again unless the learner asks for a fresh set"):
            self.assertIn(words, bullet)
        command = instructions(_paths.PLUGIN_DIR, "commands", "project.md")
        self.assertIn("unless they were made in an earlier sitting", command)


# --- the replay of a sitting: a differing regrade, and a setting changed twice ----------------

SHARED_QUIZ_ON = "alg_008"      # open in the replay tests' small curriculum, not yet quizzed


class ARegradeBothDevicesMade(ReplayCase):
    """Both devices hold one quiz with its free response (q8) scored 0; each regrades it."""

    def both_regrade(self, mine, other):
        quiz_id = self.other.quiz(replay_at(31), SHARED_QUIZ_ON, standard_quiz("RV"), wrong=("q8",))
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.mine.amend(replay_at(45), quiz_id, {"q8": {"score": mine, "basis": "regrade"}})
        self.other.amend(replay_at(50), quiz_id, {"q8": {"score": other, "basis": "regrade"}})
        return quiz_id, self.replay(self.set_aside())

    def test_a_different_score_is_named_as_not_carried(self):
        quiz_id, reply = self.both_regrade(mine=1.0, other=0.5)
        self.assertEqual(reply["carried"], [])
        self.assertEqual(self.kinds(reply["not_carried"]), ["quiz"], reply["say"])
        item = reply["not_carried"][0]
        self.assertEqual(item["code"], "E_ALREADY_AMENDED")
        self.assertIn("your other device had already corrected q8 of it in another way", item["text"])
        self.assertIn("q8", reply["say"])
        self.assertPlain(reply)
        result = [entry for entry in store.load_quiz_record(self.mine.home, quiz_id)["results"]
                  if entry["id"] == "q8"][0]
        self.assertEqual(result["score"], 0.5, "the correction the shared record already held stands")
        self.assertEqual(self.replayed(), [])
        self.assertHealthy()

    def test_the_same_score_is_already_there_and_nothing_is_said(self):
        """Guards the repair: the very same correction on both devices is still settled quietly."""
        _quiz_id, reply = self.both_regrade(mine=0.5, other=0.5)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(reply["already"], 1)

    def test_a_question_corrected_before_the_devices_parted_does_not_count_as_different(self):
        """Guards the repair: a later correction's event lists the earlier question too."""
        quiz_id = self.other.quiz(replay_at(31), SHARED_QUIZ_ON, standard_quiz("RV"), wrong=("q1", "q8"))
        self.other.amend(replay_at(35), quiz_id, {"q8": {"score": 0.5, "basis": "regrade"}})
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.mine.amend(replay_at(45), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        self.other.note(replay_at(50), "Meanwhile, on the other device")
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(sorted(store.load_quiz_record(self.mine.home, quiz_id)["amended"]), ["q1", "q8"])


class ASettingChangedTwiceInOneSitting(ReplayCase):

    def goal(self, device=None):
        return store.load((device or self.mine).home)["settings"]["daily_goal_minutes"]

    def test_the_last_change_stands_when_it_returns_to_the_other_devices_value(self):
        self.other.set(replay_at(31), "daily_goal_minutes", 45)
        self.mine.set(replay_at(40), "daily_goal_minutes", 15)
        self.mine.set(replay_at(90), "daily_goal_minutes", 45)      # the latest change of all
        self.assertEqual((self.goal(), self.goal(self.other)), (45, 45))
        reply = self.replay(self.set_aside())
        self.assertEqual(self.goal(), 45, reply["say"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual([event["payload"]["value"] for event in self.replayed()], [15, 45])
        self.assertIn("45 minutes", reply["carried"][-1]["text"])
        self.assertHealthy()

    def test_a_replay_stopped_between_the_two_changes_still_ends_at_the_last(self):
        """Guards the repair: planned afresh, the change already replayed is found by its time."""
        self.other.set(replay_at(31), "daily_goal_minutes", 45)
        self.mine.set(replay_at(40), "daily_goal_minutes", 15)
        self.mine.set(replay_at(90), "daily_goal_minutes", 45)
        aside = self.set_aside()
        self.replay(aside, limit=1)
        self.assertEqual(self.goal(), 15)
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        reply = self.replay(aside)
        self.assertTrue(reply["done"])
        self.assertEqual(self.goal(), 45)
        self.assertEqual([event["payload"]["value"] for event in self.replayed()], [15, 45])

    def test_one_change_to_the_other_devices_value_is_still_already_there(self):
        """Guards the repair: with no earlier change in the sitting, the value alone settles it."""
        self.other.set(replay_at(31), "daily_goal_minutes", 45)
        self.mine.set(replay_at(40), "daily_goal_minutes", 45)
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["not_carried"], reply["already"]), ([], [], 1))
        self.assertEqual(self.goal(), 45)

    def test_two_changes_both_older_than_the_other_devices_are_named_and_not_applied(self):
        """Guards the repair: an earlier change that loses by time does not unsettle the later one."""
        self.mine.set(replay_at(31), "daily_goal_minutes", 15)
        self.mine.set(replay_at(32), "daily_goal_minutes", 45)
        self.other.set(replay_at(40), "daily_goal_minutes", 45)
        reply = self.replay(self.set_aside())
        self.assertEqual(self.goal(), 45)
        self.assertEqual(reply["carried"], [])
        self.assertEqual(len(reply["not_carried"]), 1, reply["say"])
        self.assertIn("15 minutes", reply["not_carried"][0]["text"])
        self.assertEqual(reply["already"], 1)


# --- a file left on its device because of its name is named by `sync status` ------------------

@unittest.skipIf(os.name == "nt", "a file name cannot hold a backslash on Windows")
class AFileWhoseNameCannotBeCarried(LinkedTest):
    """Every command a separate program, against the tests' stand-in store."""

    in_process = False

    def test_sync_status_names_it_once_with_its_reason(self):
        os.makedirs(os.path.join(self.home, "notes"))
        for name in ("my\\work.txt", "plain.txt"):
            with open(os.path.join(self.home, "notes", name), "w", encoding="utf-8") as handle:
                handle.write("the learner's own notes\n")
        note = self.computer.command(["note", "--file", self.files.write({"text": "Wrote some notes."})], self.at(10))
        self.assertEqual(self.computer.carry(note)["step"], "ready")
        first = self.computer.command(["sync", "status"], self.at(11))
        self.assertIs(first["unsaved"], False)
        kept = [item for item in first["kept_here"] if item["path"] == "notes/my\\work.txt"]
        self.assertEqual(len(kept), 1, first["kept_here"])
        self.assertEqual(kept[0]["reason"], partkeys.REASON_NAME_NOT_CARRIED)
        self.assertIn("rename it and it is carried", kept[0]["reason"])
        self.assertEqual([item["path"] for item in first["kept_here_not_told"]], ["notes/my\\work.txt"])
        again = self.computer.command(["sync", "status"], self.at(12))
        self.assertEqual([item["path"] for item in again["kept_here"]], ["notes/my\\work.txt"])
        self.assertEqual(again["kept_here_not_told"], [], "the learner is told once")
        # The other device gets the file with a plain name, and not this one.
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertEqual(os.listdir(os.path.join(phone.home, "notes")), ["plain.txt"])
        # Renamed, it is carried, and no longer listed.
        os.rename(os.path.join(self.home, "notes", "my\\work.txt"), os.path.join(self.home, "notes", "my-work.txt"))
        renamed = self.computer.command(["sync", "status"], self.at(13))
        self.assertEqual(renamed["kept_here"], [])
        self.assertIs(renamed["unsaved"], True)

    def test_a_file_held_back_for_its_size_is_listed_beside_it(self):
        """Guards the repair: the two reasons share the list, each entry with its own."""
        with open(os.path.join(self.home, "odd\\name.txt"), "w", encoding="utf-8") as handle:
            handle.write("x\n")
        with open(os.path.join(self.home, "big-photo.raw"), "wb") as handle:
            handle.write(b"x" * (constants.OTHER_FILE_MAX_BYTES + 1))
        status = self.computer.command(["sync", "status"], self.at(11))
        self.assertEqual(sorted(item["path"] for item in status["kept_here"]), ["big-photo.raw", "odd\\name.txt"])
        self.assertEqual(sorted(item["path"] for item in status["kept_here_not_told"]),
                         ["big-photo.raw", "odd\\name.txt"])
        for item in status["kept_here"]:
            self.assertTrue(item["reason"])


# --- the answer checker and the check for a repeated question ---------------------------------

def compare(answer, *accepted):
    return mathq.compare(answer, list(accepted))


def fill(prompt, key):
    return {"type": "fill_in_blank", "prompt": prompt, "blanks": [key], "explanation": "See the definition.",
            "difficulty": 1}


class WholeNumbersAtTheEdgeOfAFloat(CliCase):
    """Between about 4.5*10^15 and 9*10^15 every float is a whole number, so the rounding of
    8.2*10^15 lands on a neighboring whole number of the one the key holds."""

    PAIRS = (("8.2*10^15", "82*10^14"), ("8.2*10^15", "8200000000000000"), ("8.7*10^15", "8700000000000000"),
             ("82*10^14", "8.2*10^15"), ("5.3*10^15", "5300000000000000"), ("6.02*10^15", "602*10^13"))

    def test_scientific_notation_matches_the_same_number_written_out(self):
        for answer, key in self.PAIRS:
            self.assertEqual(compare(answer, key), "correct", (answer, key))

    def test_no_mantissa_of_two_or_three_digits_fails_in_that_range(self):
        failed = []
        for mantissa in range(10, 1000):
            text = str(mantissa)
            digits = len(text)
            written_out = text + "0" * (16 - digits)
            if not 4.5e15 <= int(written_out) <= 9.1e15:
                continue
            answer = "%s.%s*10^15" % (text[0], text[1:])
            for pair in ((answer, written_out), (written_out, answer)):
                if compare(*pair) != "correct":
                    failed.append(pair)
        self.assertEqual(failed, [])

    def test_whole_numbers_that_really_differ_are_still_wrong(self):
        """Guards the repair: the gap of 1 is far above float rounding at these sizes."""
        for answer, key in (("1000000008", "1000000007"), ("1000000001", "1000000000"), ("3628801", "3628800"),
                            ("123456789013", "123456789012"), ("10^12+1", "10^12"),
                            ("100000000000001", "100000000000000"), ("8200000000000100", "8.2*10^15")):
            self.assertEqual(compare(answer, key), "incorrect", (answer, key))

    def test_the_allowance_for_rounding_is_neither_nothing_nor_wide(self):
        """A square root has no exact value here, so the floats decide. No test met the allowance: it
        could be set to nothing, or a thousand times wider, and every test still passed."""
        self.assertEqual(compare("sqrt(4)*4.1*10^15", "8200000000000000"), "correct")
        self.assertEqual(compare("sqrt(4)*4100000000000004", "8200000000000000"), "incorrect")

    def test_through_the_command_line(self):
        self.placed()
        quiz = standard_quiz("WN")
        quiz[5] = fill("WN: how many meters is 8.2 petameters?", "82*10^14")
        quiz[6] = fill("WN: how many meters is 8.7 petameters?", "8700000000000000")
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz))
        answers = answers_for(quiz)
        answers["answers"].update(q6="8.2*10^15", q7="8.7*10^15")
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", answers))
        self.assertIn("q6", submitted["auto_correct"])
        self.assertIn("q7", submitted["auto_correct"])
        self.assertEqual(submitted["to_verify"], [])


def choices(prompt, right):
    return {"type": "multiple_choice", "prompt": prompt, "explanation": "Substitute and work it out.",
            "difficulty": 2, "options": [{"text": text, "isCorrect": text == right} for text in ("6", "8", "9", "12")]}


class QuestionsThatDifferInTheCaseOfASymbol(CliCase):
    """f and F, g and G, v and V name different things: such questions are not a repeat."""

    def new(self, quiz, code=0):
        return self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz),
                         code=code)

    def test_two_functions_named_f_and_F_make_two_questions(self):
        self.placed()
        quiz = standard_quiz("CS")
        quiz[0] = choices("Let $f(x) = 3x$ and $F(x) = x^2 - 1$. Find $f(3)$.", "9")
        quiz[1] = choices("Let $f(x) = 3x$ and $F(x) = x^2 - 1$. Find $F(3)$.", "8")
        quiz[5] = fill("A cart has speed v = 4 m/s and a tank has volume V = 4 L. Give v.", "4")
        quiz[6] = fill("A cart has speed v = 4 m/s and a tank has volume V = 4 L. Give V.", "4")
        quiz[7] = dict(quiz[7], prompt="State the SI unit of $g$, and say what it measures.")
        quiz[8] = dict(quiz[7], prompt="State the SI unit of $G$, and say what it measures.", is_transfer=True)
        self.assertEqual(self.new(quiz)["n"], 10)

    def test_a_true_repeat_is_still_refused(self):
        """Guards the repair (and the decision that a word-for-word repeat is refused): the same
        question again, with other spacing, or with its options in another order."""
        self.placed()
        for change in ("same", "spacing", "shuffled"):
            with self.subTest(change=change):
                quiz = standard_quiz("CS")
                quiz[0] = choices("Let $f(x) = 3x$. Find $f(3)$.", "9")
                again = json.loads(json.dumps(quiz[0]))
                if change == "spacing":
                    again["prompt"] = "  " + again["prompt"].replace(" ", "   ")
                if change == "shuffled":
                    again["options"].reverse()
                quiz[1] = again
                before = tree(self.home)
                refused = self.new(quiz, code=2)
                self.assertEqual(refused["code"], "E_BAD_QUIZ")
                self.assertIn("q2 repeats q1 word for word", refused["message"])
                self.assertEqual(tree(self.home), before)


# --- project feedback that is cut to fit says so ------------------------------------------------

class FeedbackCutToFit(ProjectCase):

    PID = "alg_proj_03"

    def record(self, **result):
        body = dict({"score": 61, "summary": "A fair start."}, **result)
        return self.etta("project", "record", self.PID, "--file", self.write("result.json", body),
                         now="2026-12-21T16:00:00Z")

    def test_the_reply_names_every_field_that_was_cut(self):
        self.open_project(self.PID)
        long_summary = " ".join("Sentence %d of the summary." % n for n in range(1, 140))
        self.assertGreater(len(long_summary), projects.SUMMARY_MAX_CHARS)
        reply = self.record(summary=long_summary, strengths=["short", "s" * (projects.LINE_MAX_CHARS + 1)],
                            improvements=["i" * 900], next_steps=["n" * 401],
                            corrections=[{"where": "step 2", "wrong": "w" * 700, "right": "the right value"}])
        self.assertEqual(len(reply["warnings"]), 1, reply["warnings"])
        warning = reply["warnings"][0]
        for name in ("summary", "strengths[2]", "improvements[1]", "next_steps[1]", "corrections[1].wrong"):
            self.assertIn(name, warning)
        for name in ("strengths[1]", "corrections[1].right", "corrections[1].where"):
            self.assertNotIn(name, warning)
        self.assertIn("%d characters" % projects.SUMMARY_MAX_CHARS, warning)
        self.assertIn("%d characters" % projects.LINE_MAX_CHARS, warning)
        self.assertIn("in the chat", warning)
        kept = json.loads(self.read(reply["evaluation_path"]))["result"]
        self.assertEqual(len(kept["summary"]), projects.SUMMARY_MAX_CHARS)
        self.assertTrue(kept["summary"].endswith("\u2026"), "the cut is marked in the saved text, as before")

    def test_text_within_the_limits_is_kept_whole_and_carries_no_warning(self):
        self.open_project(self.PID)
        reply = self.record(summary="s" * projects.SUMMARY_MAX_CHARS, strengths=["g" * projects.LINE_MAX_CHARS],
                            corrections=[{"wrong": "w" * projects.LINE_MAX_CHARS, "right": "r"}])
        self.assertNotIn("warnings", reply)
        kept = json.loads(self.read(reply["evaluation_path"]))["result"]
        self.assertEqual((kept["summary"], kept["strengths"]),
                         ("s" * projects.SUMMARY_MAX_CHARS, ["g" * projects.LINE_MAX_CHARS]))

    def test_the_instructions_state_the_limits_and_promise_no_more_than_is_kept(self):
        extras = instructions(REFERENCES, "extras.md")
        paragraph = [text for text in extras.split("\n\n") if text.startswith("`strengths`, `improvements`")][0]
        self.assertNotIn("so that the saved feedback holds everything that was said: merge", paragraph)
        for words in ("2,000 characters", "400", "`warnings`", "in the chat"):
            self.assertIn(words, paragraph)
        agent = instructions(_paths.PLUGIN_DIR, "agents", "project-reviewer.md")
        self.assertIn("2,000 characters", agent)
        self.assertIn("400", agent)
        self.assertIn("%d characters" % projects.SUMMARY_MAX_CHARS, projects.RESULT_FIX)
        self.assertIn("%d characters" % projects.LINE_MAX_CHARS, projects.RESULT_FIX)
        self.assertEqual((projects.SUMMARY_MAX_CHARS, projects.LINE_MAX_CHARS), (2000, 400),
                         "extras.md and project-reviewer.md state these two limits")


# --- an axis whose tick labels repeat is reported -----------------------------------------------

def line_chart(points, **more):
    return dict({"kind": "line", "title": "Readings", "xlabel": "trial", "ylabel": "value",
                 "data": [{"label": "measured", "points": points}]}, **more)


class RepeatedTickLabels(CliCase):
    """Raw large or tiny values over a narrow span: the labels hold at most four digits."""

    def chart(self, spec):
        return self.etta("chart", "--file", self.write("chart.json", spec), "--name", "readings")

    def tick_labels(self, reply):
        return re.findall(r'text-anchor="end"[^>]*>([^<]*)</text>', self.read(reply["path"]))

    def test_the_chart_command_warns_when_neighboring_ticks_share_a_label(self):
        self.placed()
        cases = (("y", line_chart([[1, 100000.0], [2, 100000.5], [3, 100001.2], [4, 100002.0]])),
                 ("y", line_chart([[1, 9999990], [2, 10000004], [3, 10000015]])),
                 ("y", line_chart([[1, 6.56280e-7], [2, 6.56285e-7], [3, 6.56310e-7], [4, 6.56330e-7]])),
                 ("x", line_chart([[149597000, 1], [149597900, 2], [149598800, 3], [149599700, 4]])))
        for axis, spec in cases:
            with self.subTest(points=spec["data"][0]["points"]):
                reply = self.chart(spec)
                warnings = [text for text in reply.get("warnings", []) if "the same tick label" in text]
                self.assertEqual(len(warnings), 1, reply.get("warnings"))
                self.assertIn("the %s axis" % axis, warnings[0])
                self.assertIn("another unit", warnings[0])
                self.assertIn("difference from a base value", warnings[0])
                self.assertIn("|", reply["table"], "the chart is still drawn, and its table is right")

    def test_a_function_plot_and_a_bar_chart_are_checked_too(self):
        self.placed()
        plot = {"funcs": [{"expr": "100000 + x/1000", "label": "drift"}], "domain": [0, 2]}
        self.assertIn("the y axis", " ".join(self.chart(plot).get("warnings", [])))
        bars = {"kind": "bar", "categories": ["a", "b"], "data": [{"label": "n", "points": [[1, 3], [2, 5]]}]}
        self.assertNotIn("warnings", self.chart(bars))

    def test_axes_that_read_true_carry_no_warning(self):
        """Guards the repair: ordinary charts, and the large axes the earlier fix made distinct."""
        self.placed()
        for spec in (line_chart([[0, 0], [1, 4.9], [2, 9.8], [3, 14.7]]),
                     line_chart([[2019, 251000], [2020, 256200], [2021, 262900], [2022, 268400]]),
                     line_chart([[1, 100000], [2, 100003], [3, 100006]]),
                     line_chart([[1, 5.0e7], [2, 5.001e7], [3, 5.004e7]]),
                     line_chart([[1, 5.0], [2, 5.0], [3, 5.0]]),
                     {"funcs": [{"expr": "x^2", "label": "y = x^2"}], "domain": [-3, 3]}):
            with self.subTest(spec=spec):
                reply = self.chart(spec)
                self.assertNotIn("warnings", reply)
                labels = self.tick_labels(reply)
                self.assertEqual(len(set(labels)), len(labels), labels)

    def test_a_quiz_figure_with_such_an_axis_is_sealed_with_a_warning(self):
        self.placed()
        quiz = standard_quiz("TL")
        quiz[0] = dict(quiz[0], prompt="TL: which trial of the figure gave the largest reading?",
                       chart=line_chart([[1, 100000.0], [2, 100000.5], [3, 100001.2], [4, 100002.0]]))
        # C325: the warning this quiz draws is accepted.
        reply = self.etta("quiz", "new", "--accept-warnings",
                          "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz))
        self.assertEqual(reply["n"], 10)
        self.assertTrue([text for text in reply["warnings"] if "q1" in text and "the same tick label" in text],
                        reply["warnings"])

    def test_the_tutor_is_told_how_to_choose_the_values_of_an_axis(self):
        charts = instructions(REFERENCES, "charts.md")
        self.assertIn("four significant digits", charts)
        self.assertIn("difference from a base value", charts)


# --- a mixed sheet offered under a minutes override and the sheet that is planned --------------

class TheMixedSheetThatIsPlanned(CliCase):
    """`quiz plan` sizes the sheet for the daily goal, whatever time `session` was given."""

    # The learner with plain reviews due today that the existing mixed sheet tests build.
    roots = test_audit_progress.MixedOfferThroughTheCommandLine.roots
    learner = test_audit_progress.MixedOfferThroughTheCommandLine.learner

    def offered_and_planned(self, goal, due, minutes):
        self.learner(due=due)
        self.etta("set", "daily_goal_minutes", goal)
        offered = self.etta("session", "--minutes", minutes)["mixed_option"]["concepts"]
        planned = [item["id"] for item in self.etta("quiz", "plan", "--kind", "mixed")["concepts"]]
        return offered, planned

    def test_the_plan_can_hold_one_concept_fewer_and_the_document_says_so(self):
        offered, planned = self.offered_and_planned(goal=30, due=4, minutes=60)
        self.assertEqual((len(offered), len(planned)), (4, 3))
        self.assertEqual(planned, offered[:3], "the concept left off stays due as a review of its own")
        sentence = instructions(REFERENCES, "quiz-kinds.md")    # the sheets moved there (C102)
        self.assertIn("one concept more or one fewer than the offer named", sentence)
        self.assertNotIn("may hold one concept more than the offer named", sentence)
        self.assertIn("a concept left off stays due as a review of its own", sentence)

    def test_the_plan_can_hold_one_concept_more(self):
        """Guards the documents: the other direction, which they already named."""
        offered, planned = self.offered_and_planned(goal=15, due=4, minutes=30)
        self.assertEqual((len(offered), len(planned)), (3, 4))
        self.assertEqual(planned[:3], offered)

# --- a relabel, and the next correction of that quiz ---------------------------------------------

RELABEL = {"basis": "relabel", "error_pattern": "corrected_error", "reason": "looked at the work again"}
KEY_ERROR = {"verdict": "correct", "basis": "key_error"}


def seen(mistakes):
    return sorted((mistake.get("pattern"), mistake.get("count", 1)) for mistake in mistakes)


class ARelabelThenCorrections(CliCase):
    """C301: this class pinned the repair for a relabel that the earlier engine made. That
    engine moved a relabeled mistake on the concept's row and left the quiz record's own copy
    of the mistakes under the first label; a correction subtracted that copy from the row, so
    the engine marked each relabel it had moved in the copy ("in_record") and caught up the
    others before a correction.

    None of that is left. Every kept mistake names the quiz and the question it comes from,
    and a correction takes exactly those off the row. A relabel moves the mistake on the row
    only: the record's copy stays under the first label, as the earlier engine left it, and
    the same scenarios must end with every mistake counted once."""

    CONCEPT = "alg_001"

    def sat(self, labels):
        """A standard quiz with the questions in `labels` answered wrongly. Returns its id."""
        self.placed()
        quiz = choice_quiz("UT", 10, transfers=2)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  self.CONCEPT, "--kind", "standard", "--file", self.write("quiz.json", quiz),
                  now=minute_at(0))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, wrong=tuple(labels))),
                  now=minute_at(5))
        judgments = {qid: {"error_pattern": pattern, "note": "slipped on " + qid} for qid, pattern in labels.items()}
        return self.etta("quiz", "record", "--file", self.write("judgments.json", {"judgments": judgments}),
                         now=minute_at(7))["quiz_id"]

    def amend(self, quiz_id, changes, minute):
        return self.etta("quiz", "amend", quiz_id, "--file", self.write("changes.json", changes),
                         now=minute_at(minute))

    def record(self, quiz_id):
        return json.loads(self.read(store.quiz_record_path(quiz_id)))

    def rewrite(self, quiz_id, record):
        with open(os.path.join(self.home, store.quiz_record_path(quiz_id)), "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=1)

    def relabel_leaving_the_records_copy(self, quiz_id, qid, minute, concept=None):
        """Relabel, and see that the record's copy of the row is left under the first label
        with no mark on the log entry, while the row names the answer under the new one."""
        def part(record):
            return record["per_concept"][concept] if concept else record
        before = self.record(quiz_id)
        self.amend(quiz_id, {qid: RELABEL}, minute)
        record = self.record(quiz_id)
        self.assertEqual(sorted(record["relabeled"][qid]), ["at", "reason", "was"])
        self.assertEqual(part(record)["after"]["mistakes"], part(before)["after"]["mistakes"])
        self.assertIn(("corrected_error", {"quiz": quiz_id, "q": qid}), self.named(concept))

    def kept(self, concept=None):
        return seen(self.state()["concepts"][concept or self.CONCEPT].get("mistakes", []))

    def named(self, concept=None):
        """[(pattern, quiz answer)] for every quiz answer the concept's kept mistakes count."""
        return [(mistake.get("pattern"), source)
                for mistake in self.state()["concepts"][concept or self.CONCEPT].get("mistakes", [])
                for source in store.mistake_sources(mistake)]

    def assertHealthy(self):
        self.assertIs(self.etta("doctor", now=minute_at(500))["healthy"], True)

    def test_correcting_another_question_counts_the_new_label_once(self):
        quiz_id = self.sat({"q8": "first_error", "q9": "second_error", "q10": "third_error"})
        self.relabel_leaving_the_records_copy(quiz_id, "q9", 20)
        self.assertEqual(self.kept(), [("corrected_error", 1), ("first_error", 1), ("third_error", 1)])
        self.amend(quiz_id, {"q10": KEY_ERROR}, 30)
        # Failed before the fix: corrected_error came out seen twice.
        self.assertEqual(self.kept(), [("corrected_error", 1), ("first_error", 1)])
        record = self.record(quiz_id)
        self.assertEqual(seen(record["after"]["mistakes"]), self.kept(), "each grading writes the copy again")
        self.assertEqual(sorted(self.named()), [("corrected_error", {"quiz": quiz_id, "q": "q9"}),
                                                ("first_error", {"quiz": quiz_id, "q": "q8"})])
        self.amend(quiz_id, {"q8": KEY_ERROR}, 40)
        self.assertEqual(self.kept(), [("corrected_error", 1)])
        self.assertHealthy()

    def test_correcting_the_relabeled_question_takes_its_mistake_away(self):
        quiz_id = self.sat({"q8": "first_error", "q9": "second_error", "q10": "third_error"})
        self.relabel_leaving_the_records_copy(quiz_id, "q9", 20)
        self.amend(quiz_id, {"q9": KEY_ERROR}, 30)
        # Failed before the fix: corrected_error stayed although q9 was now right.
        self.assertEqual(self.kept(), [("first_error", 1), ("third_error", 1)])
        self.assertHealthy()

    def test_two_mistakes_under_one_label(self):
        quiz_id = self.sat({"q8": "same_error", "q9": "same_error", "q10": "same_error"})
        self.relabel_leaving_the_records_copy(quiz_id, "q9", 20)
        self.assertEqual(self.kept(), [("corrected_error", 1), ("same_error", 2)])
        self.amend(quiz_id, {"q10": KEY_ERROR}, 30)
        # Failed before the fix: corrected_error 2 and same_error 1.
        self.assertEqual(self.kept(), [("corrected_error", 1), ("same_error", 1)])
        self.assertHealthy()

    def test_the_quizs_mistakes_are_found_on_the_row_whatever_the_records_copy_says_of_them(self):
        """C301: this was test_a_correction_saved_since_the_relabel_already_wrote_the_copy_again,
        which took the "in_record" mark off a relabel's entry by hand. There is no mark now.
        Here the record's copy of the row is put back by hand to how the first grading left
        it, with all four mistakes under one label: the two corrections still take each of
        the quiz's own answers off the row once, because the row names them."""
        quiz_id = self.sat({"q7": "same_error", "q8": "same_error", "q9": "same_error", "q10": "same_error"})
        first = self.record(quiz_id)["after"]["mistakes"]
        self.assertEqual(seen(first), [("same_error", 4)])
        self.amend(quiz_id, {"q9": RELABEL}, 20)
        self.amend(quiz_id, {"q10": KEY_ERROR}, 30)
        self.assertEqual(self.kept(), [("corrected_error", 1), ("same_error", 2)])
        record = self.record(quiz_id)
        record["after"]["mistakes"] = first
        self.rewrite(quiz_id, record)
        self.amend(quiz_id, {"q8": KEY_ERROR}, 40)
        self.assertEqual(self.kept(), [("corrected_error", 1), ("same_error", 1)])
        self.assertEqual(sorted(self.named()), [("corrected_error", {"quiz": quiz_id, "q": "q9"}),
                                                ("same_error", {"quiz": quiz_id, "q": "q7"})])
        self.assertHealthy()

    def test_a_relabel_made_now_needs_no_catching_up(self):
        """Guards the repair: the present engine's own relabel, then two corrections."""
        quiz_id = self.sat({"q8": "same_error", "q9": "same_error", "q10": "third_error"})
        self.amend(quiz_id, {"q9": RELABEL}, 20)
        self.amend(quiz_id, {"q10": KEY_ERROR}, 30)
        self.assertEqual(self.kept(), [("corrected_error", 1), ("same_error", 1)])
        self.amend(quiz_id, {"q8": KEY_ERROR}, 40)
        self.assertEqual(self.kept(), [("corrected_error", 1)])
        self.assertHealthy()

    def test_on_a_mixed_sheet_the_concepts_own_part_is_counted_once(self):
        # C301: was test_on_a_mixed_sheet_the_concepts_own_part_is_caught_up; nothing is caught up.
        self.placed()
        roots = test_cli.Part2Commands.opening(constants.MIXED_MAX_CONCEPTS)
        test_cli.Part2Commands.completed_rows(self, roots)
        chosen = [item["id"] for item in self.etta("quiz", "plan", "--kind", "mixed")["concepts"]]
        each = constants.MIXED_QUESTIONS_PER_CONCEPT
        quiz = sheet("UT", chosen, each)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "--kind", "mixed", "--file", self.write("mixed.json", quiz), now=minute_at(1))
        first, second = chosen[0], chosen[1]
        wrong = {"q1": "same_error", "q2": "same_error", "q%d" % (each + 1): "same_error"}
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, wrong=tuple(wrong))),
                  now=minute_at(10))
        judgments = {qid: {"error_pattern": pattern} for qid, pattern in wrong.items()}
        quiz_id = self.etta("quiz", "record", "--file", self.write("judgments.json", {"judgments": judgments}),
                            now=minute_at(11))["quiz_id"]
        self.relabel_leaving_the_records_copy(quiz_id, "q1", 20, concept=first)
        self.amend(quiz_id, {"q2": KEY_ERROR}, 30)
        # Failed before the fix: corrected_error came out seen twice on the first concept.
        self.assertEqual(self.kept(first), [("corrected_error", 1)])
        self.assertEqual(self.kept(second), [("same_error", 1)], "another concept's part is left alone")
        self.assertHealthy()

# --- two paths the tutor walks that only library tests covered ----------------------------------

class AnImportOverAQuizInProgressThroughTheCommandLine(CliCase):
    """The decided behavior (the import discards the fresh folder's quiz, and says so), as the
    tutor meets it: in the printed replies of `import` and `import --apply`."""

    def test_the_dry_run_announces_it_and_the_apply_reports_it(self):
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        bundle = os.path.join(self.home, self.etta("export", now=minute_at(20))["path"])
        fresh = os.path.join(self.tmp, "Laptop", "Etta")
        self.init(home=fresh)
        self.assertNotIn("would_discard_quiz", self.etta("import", bundle, home=fresh, now=minute_at(21)))
        probes = self.etta("placement", "probes", home=fresh, now=minute_at(22))["probes"]
        quiz = [dict(test_cli.mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        # C325: the warning this quiz draws is accepted.
        started = self.etta("quiz", "new", "--accept-warnings", "--kind", "placement",
                            "--file", self.write("placement.json", quiz), home=fresh, now=minute_at(23))
        self.etta("quiz", "save", "--file", self.write("part.json", {"answers": {"q1": "b"}}), home=fresh,
                  now=minute_at(24))
        before = tree(fresh)

        dry = self.etta("import", bundle, home=fresh, now=minute_at(25))
        self.assertEqual((dry["applied"], dry["can_apply"]), (False, True))
        announced = dry["would_discard_quiz"]
        self.assertEqual((announced["quiz_id"], announced["kind"]), (started["quiz_id"], "placement"))
        self.assertIn("discards it and any answers given so far", announced["say"])
        self.assertIn("Tell the learner before you apply", announced["say"])
        self.assertEqual(tree(fresh), before, "the dry run changes nothing")

        applied = self.etta("import", bundle, "--apply", home=fresh, now=minute_at(26))
        self.assertIs(applied["applied"], True)
        self.assertEqual(applied["discarded_quiz"], {"quiz_id": started["quiz_id"], "kind": "placement"})
        self.assertNotIn("would_discard_quiz", applied)
        self.assertFalse(os.path.exists(os.path.join(fresh, "pending", "quiz.json")))
        self.assertIsNone(self.etta("status", home=fresh, now=minute_at(27))["pending_quiz"])
        self.assertEqual(self.state(fresh)["concepts"], self.state()["concepts"])


class UnlinkKeepsDamagedSetAsideWorkThroughTheCommandLine(unittest.TestCase):
    """`sync unlink --keep folder` with a set-aside sitting that can be neither replayed nor
    written as a sitting file: the printed reply says where the work was kept."""

    # The linked folder with one sitting set aside that the library tests of this path build.
    NOTE = test_audit_sync.UnlinkKeepsSetAsideWorkTest.NOTE
    setUp = test_audit_sync.UnlinkKeepsSetAsideWorkTest.setUp
    at = staticmethod(test_audit_sync.UnlinkKeepsSetAsideWorkTest.at)
    damage = test_audit_sync.UnlinkKeepsSetAsideWorkTest.damage
    holds_the_note = test_audit_sync.UnlinkKeepsSetAsideWorkTest.holds_the_note

    def command(self, *args, code=0):
        env = {key: value for key, value in os.environ.items() if not key.startswith("ETTA_")}
        done = subprocess.run([sys.executable, "-B", ETTA, "--home", self.home, "--now", "2026-12-21T16:00:00Z"]
                              + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                              cwd=self.tmp, timeout=120)
        self.assertEqual((done.returncode, done.stderr), (code, b""), done.stdout)
        return json.loads(done.stdout.decode("utf-8"))

    def test_the_reply_names_what_was_kept_and_the_note_is_still_on_disk(self):
        self.damage()
        before = test_audit_sync.snapshot(self.aside)
        out = self.command("sync", "unlink", "--keep", "folder")
        self.assertIs(out["ok"], True)
        self.assertIs(out["unlinked"], True)
        self.assertEqual(out["kept_aside"], [self.kept])
        self.assertEqual(out["files"], [])
        self.assertIn(self.kept, out["say"])
        self.assertIn("not lost", out["say"])
        self.assertEqual(out["save_error"]["code"], "E_BAD_FILE")
        self.assertFalse(os.path.exists(os.path.join(self.home, ".etta-sync")))
        self.assertEqual(test_audit_sync.snapshot(os.path.join(self.home, *self.kept.split("/"))), before,
                         "moved as it was")
        self.assertTrue(self.holds_the_note(self.kept + "/" + replayaside.EVENTS_FILE))
        # The folder goes on as an ordinary one.
        self.assertIs(self.command("doctor")["healthy"], True)
        self.assertIs(self.command("status")["ok"], True)

    def test_a_refused_unlink_prints_the_refusal_and_removes_nothing(self):
        self.damage()
        with open(os.path.join(self.home, "exports"), "w") as handle:
            handle.write("in the way")                    # exports/ cannot be made: a file has its name
        before = test_audit_sync.snapshot(self.home)
        refused = self.command("sync", "unlink", "--keep", "folder", code=2)
        self.assertEqual((refused["ok"], refused["code"]), (False, "E_WRITE_FAILED"))
        self.assertIn("was not unlinked", refused["message"])
        self.assertEqual(test_audit_sync.snapshot(self.home), before)


# --- what a replay carries of a relabel, said as it is ------------------------------------------

class WhatAReplayCarriesOfARelabel(unittest.TestCase):

    def test_the_tutor_is_told_that_a_relabel_is_added_as_a_step_of_its_own(self):
        # Since the quiz log, a replay sends the relabel again (tests/test_review_corrections.py
        # shows what it leaves), so the reference no longer warns that it is not carried.
        sync = instructions(REFERENCES, "sync-problems.md")    # the table of problems moved there (C102)
        self.assertIn("A correction or a relabel made in the sitting is added as a step of its own, to a quiz "
                      "from before the sitting as well", sync)
        self.assertIn("corrected or relabeled in another way keeps that device's change", sync)
        self.assertNotIn("the relabel itself is not carried", sync)
        self.assertNotIn("do not relabel that question again", sync)


if __name__ == "__main__":
    unittest.main()
