"""Faults two outside reviews found in storing, exporting and importing the record, each with
the test that pins its fix and the controls that must keep working.

What is promised:
  - An import whose process is killed partway never leaves a shortened record that opens as if
    it were whole. From the moment the folder's own record is about to be replaced until the
    import's own event is saved, the folder holds the file .etta-importing and no command loads
    it (E_IMPORT_UNFINISHED). Running the import again in the same folder starts it over and
    ends it. As a second guard, the state is written before the history, so a folder whose mark
    was removed by hand opens with the whole exported state or does not open at all.
  - An export says it is complete only when the folder holds the record file of every quiz its
    own history says was recorded, however long ago. A working copy is asked for no more than
    before, and a part the folder does not hold is still named as not held, not as lacking.
  - An export that is not complete never replaces a complete one made the same day.
  - An import that was cut short is finished only with the same export file. Before its first
    file arrives the import keeps a list of the files it is about to put in the folder
    (.etta-import-journal), so that another export imported there later takes them out first,
    and no file of one learner stays in another learner's record or export. Where the folder's
    own record has already been replaced (the mark), another export is refused, and so is a
    mark or a list that cannot be read, and a folder that was studied in since the cut.
  - Outside `import`, the engine deletes nothing of a cut import's but the list itself. In a
    fresh folder that holds the list and no mark, every command that would change the folder,
    but `import`, is refused, and `open` says the same in one warning; the advice given is
    advice that works there. In a folder that holds progress the list stops nothing: the next
    command that works removes the list alone and says which listed files it left.
  - An older JSON export imports under the rules of the zip: a quiz in progress in the fresh
    folder is named in the dry run and discarded when applied, in the same words, and a quiz
    record of the folder's own that differs is never overwritten.
  - A quiz recorded more than three days after it was opened is still in that day's summary.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import date, datetime, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants, curriculum, partkeys, store, synccmds, syncids, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_surfaces_transfer import json_export  # noqa: E402

MARK = ".etta-importing"
JOURNAL = ".etta-import-journal"
IMPORT_NOW = "2026-05-12T12:00:00Z"


def whole_record(quiz_id, kind="standard", **more):
    """The least a quiz record's file may hold and still be read as that quiz's record
    (store.quiz_record_fault), for a test that only needs a record to be there.

    C418: the tests that use this once stored a record of two or three fields ("quiz_id",
    "kind", sometimes a note). Such a file is damage now: an export of its folder is not
    complete, and it is not read back."""
    record = {"quiz_id": quiz_id, "kind": kind, "title": "A quiz", "date": "2026-01-01", "questions": [],
              "results": [], "score": {"correct": 0, "total": 0, "percent": 0}, "passed": False, "review": []}
    record.update(more)
    return record


def day(n, clock="12:05:00"):
    """The time `clock` on May n, 2026, as the command line takes it."""
    return "2026-05-%02dT%sZ" % (n, clock)


def moment(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def hashes(folder):
    """{relative path: the file's bytes} of every file in a folder."""
    out = {}
    for base, _folders, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            with open(full, "rb") as handle:
                out[os.path.relpath(full, folder).replace(os.sep, "/")] = handle.read()
    return out


class Killed(BaseException):
    """Stands for the import's process being killed: nothing in the engine catches it, so
    nothing after the point where it is raised is written or tidied up."""


# What a killed process looks like from outside: the import runs as its own process, which ends
# at once, with no reply and nothing tidied up, when it is about to write its Nth file.
KILLED_IMPORT = """
import os, sys
sys.path.insert(0, sys.argv[1])
import etta
from ettalib import store
real, calls, stop = store.write_raw, [0], int(sys.argv[2])
def write(*args, **kwargs):
    calls[0] += 1
    if calls[0] == stop:
        sys.stdout.flush()
        os._exit(137)
    return real(*args, **kwargs)
store.write_raw = write
sys.exit(etta.main(sys.argv[3:]))
"""


class Case(unittest.TestCase):
    """Learner folders in a temporary folder, driven through the engine's commands."""

    def setUp(self):
        old_now = os.environ.get("ETTA_NOW")

        def restore():
            if old_now is None:
                os.environ.pop("ETTA_NOW", None)
            else:
                os.environ["ETTA_NOW"] = old_now
        self.addCleanup(restore)
        self.tmp = tempfile.mkdtemp(prefix="etta-review-storage-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scratch = os.path.join(self.tmp, "scratch")
        os.makedirs(self.scratch)
        self._files = 0

    def put(self, value):
        """A file the tutor writes for a command to read: JSON, or plain text for a string."""
        self._files += 1
        path = os.path.join(self.scratch, "input-%d.json" % self._files)
        with open(path, "w", encoding="utf-8") as handle:
            if isinstance(value, str):
                handle.write(value)
            else:
                json.dump(value, handle)
        return path

    def etta(self, home, *args, now, code=0, data=None):
        """Run one command as the tutor does. Returns the object it prints."""
        argv = ["--home", home, "--now", now] + [str(arg) for arg in args]
        if data is not None:
            argv += ["--file", self.put(data)]
        got, out = etta.run(argv)
        self.assertEqual(got, code, out)
        return out

    def new_home(self, name, now=day(3, "12:00:00"), learner=None):
        home = os.path.join(self.tmp, name, "Etta")
        self.etta(home, "init", now=now)
        if learner:
            self.etta(home, "set", "name", now=now, data=learner)
        return home

    def quiz_on(self, home, n, kind, concept="alg_001", right=True):
        """Open, answer and record one six-question quiz on May n. Returns its id."""
        questions = [dict(type="fill_in_blank", prompt="Compute %d plus 1." % (n * 10 + i),
                          blanks=[str(n * 10 + i + 1)], is_transfer=(i == 1)) for i in range(1, 7)]
        # C325: the warning this quiz draws is accepted.
        opened = self.etta(home, "quiz", "new", "--accept-warnings", concept, "--kind", kind, now=day(n), data=questions)
        answers = {"q%d" % i: str(n * 10 + i + 1) if right else "no idea" for i in range(1, 7)}
        self.etta(home, "quiz", "submit", now=day(n, "12:06:00"), data=answers)
        self.etta(home, "quiz", "record", now=day(n, "12:07:00"))
        return opened["quiz_id"]

    def studied_home(self, name="Source", days=8):
        """A learner who skipped placement on May 3, passed a test-out on alg_001 that day and
        reviewed it on each following day: one recorded quiz a day. Returns (home, [quiz ids])."""
        home = self.new_home(name, learner="Source")
        self.etta(home, "placement", "skip", now=day(3, "12:02:00"))
        return home, [self.quiz_on(home, 3 + k, "testout" if k == 0 else "review") for k in range(days)]

    def export(self, home, now=day(10, "13:00:00")):
        out = self.etta(home, "export", now=now)
        return out, os.path.join(home, *out["path"].split("/"))

    def missing(self, out):
        return {item["missing"]: item["count"] for item in out["left_out"] if "missing" in item}

    def quiz_file(self, home, quiz_id, ending=".json"):
        return os.path.join(home, *store.quiz_record_path(quiz_id).split("/"))[:-len(".json")] + ending


# --- an import that is killed partway -----------------------------------------------------------

class ACutImport(Case):

    def setUp(self):
        super().setUp()
        self.source, _ = self.studied_home(days=5)
        _, self.zip_path = self.export(self.source)
        self.whole = store.load(self.source)
        with zipfile.ZipFile(self.zip_path) as archive:
            names = archive.namelist()[1:]
        self.learner_files = [name for name in names if not transfer._is_record_file(name)]
        self.record_files = sorted((name for name in names if transfer._is_record_file(name)),
                                   key=transfer._record_order)
        self.total = len(names)

    def fresh(self, name):
        return self.new_home(name, now=IMPORT_NOW)

    def cut(self, home, at_write, zip_path=None):
        """Run the applied import, killed just before its `at_write`th file is written."""
        real, calls = store.write_raw, [0]

        def write(*args, **kwargs):
            calls[0] += 1
            if calls[0] == at_write:
                raise Killed()
            return real(*args, **kwargs)
        with mock.patch.object(store, "write_raw", side_effect=write):
            with self.assertRaises(Killed):
                transfer.import_zip(home, zip_path or self.zip_path, now=moment(IMPORT_NOW))

    def opens(self, home):
        """(None, the state) when the folder loads, else (the error's code, None)."""
        try:
            return None, store.load(home)
        except EttaError as exc:
            return exc.code, None

    def assert_whole(self, home):
        """The folder holds the whole exported record, its import recorded, and is healthy."""
        state = store.load(home)
        self.assertEqual(state["seq"], self.whole["seq"] + 1, "the export's history, then the import's own event")
        self.assertEqual(state["concepts"], self.whole["concepts"])
        self.assertEqual(state["xp"], self.whole["xp"])
        self.assertNotIn("_recovered_from", state)
        self.assertFalse(os.path.lexists(os.path.join(home, MARK)))
        rebuilt = self.etta(home, "rebuild", now=IMPORT_NOW)
        self.assertIs(rebuilt["identical"], True, rebuilt)
        self.assertNotIn("log_incomplete", rebuilt)
        self.assertIs(self.etta(home, "doctor", now=IMPORT_NOW)["healthy"], True)
        self.assertIs(self.etta(home, "export", now=IMPORT_NOW)["complete"], True)

    def test_the_state_is_written_first_then_its_copy_then_the_history_and_the_marker_last(self):
        tops = []
        for name in self.record_files:
            top = name.split("/")[0]
            if top not in tops:
                tops.append(top)
        self.assertEqual(tops, ["state.json", "state.json.bak", "history", "etta.json"])
        self.assertEqual(transfer._RECORD_ORDER,
                         ("state.json", "state.json.bak", "archive", "pending", "history", "etta.json"))

    def test_as_reported_a_process_killed_in_the_middle_of_the_history(self):
        """The fault: three of the history's day files written, then the process killed. The
        folder opened from that short history with fewer XP, flagged by nothing a tutor would
        stop at, and importing again was refused."""
        home = self.fresh("Target")
        third_day = [name for name in self.record_files if name.startswith("history/")][2]
        stop = len(self.learner_files) + self.record_files.index(third_day) + 2
        done = subprocess.run([sys.executable, "-B", "-c", KILLED_IMPORT, _paths.SCRIPTS_DIR, str(stop),
                               "--home", home, "--now", IMPORT_NOW, "import", self.zip_path, "--apply"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        self.assertEqual((done.returncode, done.stdout), (137, b""), done.stderr)
        days_written = [name for name in hashes(home) if name.startswith("history/")]
        self.assertEqual(len(days_written), 3, "part of the history, as in the report")

        refused = self.etta(home, "status", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["code"], "E_IMPORT_UNFINISHED")
        self.assertIn("etta-export-2026-05-10.zip", refused["message"])
        self.assertIn("Run the import again in this folder", refused["fix"])
        # C067: the import held the folder's lock for its whole length, and a killed process
        # leaves it behind. Until that lock is a minute old, a command that writes is refused
        # for it, with the advice to wait a minute; the commands that read say what happened.
        lock = os.path.join(home, store.LOCK_FILE)
        self.assertTrue(os.path.isfile(lock))
        busy = self.etta(home, "set", "daily_goal_minutes", "45", now=IMPORT_NOW, code=2)
        self.assertEqual(busy["code"], "E_BUSY")
        self.assertIn("wait a minute", busy["fix"])
        a_minute_ago = time.time() - store.LOCK_ABANDONED_SECONDS - 30
        os.utime(lock, (a_minute_ago, a_minute_ago))
        for command in (("session",), ("set", "daily_goal_minutes", "45"), ("export",), ("quiz", "status")):
            self.assertEqual(self.etta(home, *command, now=IMPORT_NOW, code=2)["code"], "E_IMPORT_UNFINISHED")
        doctor = self.etta(home, "doctor", now=IMPORT_NOW)
        self.assertIs(doctor["healthy"], False)
        self.assertIn("E_IMPORT_UNFINISHED", doctor["home"]["state"])

        again = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)
        self.assertIs(again["applied"], True)
        self.assertEqual(again["imported"]["xp"], self.whole["xp"]["total"])
        # C058: this line used to say the mark is named nowhere. The import that finishes a cut
        # one now names the mark it removed, so that a working copy's deletion is repeated.
        self.assertNotIn(MARK, again["dirty"])
        self.assertIn(MARK, again["removed"])
        self.assert_whole(home)

    def test_cut_at_any_file_the_folder_never_opens_short_and_the_import_can_be_run_again(self):
        clean = self.fresh("Clean")
        transfer.import_zip(clean, self.zip_path, now=moment(IMPORT_NOW))
        expected = hashes(clean)
        for at_write in range(1, self.total + 1):
            with self.subTest(killed_before_file=at_write):
                home = self.fresh("Cut-%d" % at_write)
                self.cut(home, at_write)
                code, state = self.opens(home)
                if at_write <= len(self.learner_files):
                    # Its own record was not touched yet: still the fresh folder it was.
                    self.assertIsNone(code)
                    self.assertEqual((state["seq"], state["concepts"], state["xp"]["total"]), (0, {}, 0))
                    self.assertFalse(os.path.lexists(os.path.join(home, MARK)))
                else:
                    self.assertEqual(code, "E_IMPORT_UNFINISHED")
                before = hashes(home)
                dry = transfer.import_bundle(home, self.zip_path)
                self.assertEqual((dry["applied"], dry["can_apply"]), (False, True))
                self.assertEqual(hashes(home), before, "a dry run writes nothing")
                report = transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
                self.assertIs(report["applied"], True)
                self.assertEqual(hashes(home), expected, "the same files as an import that was never cut")

    def test_without_the_mark_a_cut_folder_opens_whole_or_not_at_all(self):
        """The second guard, for a folder whose mark was removed by hand: no history that stops
        early is ever read as the record, because the state is in the folder before the history."""
        opened = 0
        for at_write in range(len(self.learner_files) + 1, self.total + 1):
            with self.subTest(killed_before_file=at_write):
                home = self.fresh("Unmarked-%d" % at_write)
                self.cut(home, at_write)
                os.remove(os.path.join(home, MARK))
                code, state = self.opens(home)
                if code is None:
                    opened += 1
                    self.assertEqual(state["xp"], self.whole["xp"])
                    self.assertEqual(state["concepts"], self.whole["concepts"])
                    self.assertEqual(state["seq"], self.whole["seq"])
                else:
                    self.assertEqual(code, "E_NO_HOME")
        self.assertGreater(opened, 3, "the cuts within the history are among them")

    def test_cut_before_its_own_event_is_saved_or_before_the_mark_is_removed(self):
        for name, target in (("commit", "commit"), ("mark", "end_import")):
            with self.subTest(killed_before=target):
                home = self.fresh("Late-" + name)
                with mock.patch.object(store, target, side_effect=Killed()):
                    with self.assertRaises(Killed):
                        transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
                store._release_lock(home, None)     # a killed process leaves no one to release it
                self.assertEqual(self.opens(home)[0], "E_IMPORT_UNFINISHED")
                self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
                self.assert_whole(home)

    def test_a_write_the_folder_refuses_leaves_the_mark_and_the_import_can_be_repeated_there(self):
        home = self.fresh("Full")
        real = store.write_raw

        def fail_history(folder, rel, data, mtime_ns):
            if rel.startswith("history/"):
                raise EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: disk full", "free space")
            return real(folder, rel, data, mtime_ns)
        with mock.patch.object(store, "write_raw", side_effect=fail_history):
            with self.assertRaises(EttaError) as caught:
                transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertIn("do not study in it", caught.exception.fix)
        self.assertIn("run the import again in this folder", caught.exception.fix)
        self.assertEqual(self.opens(home)[0], "E_IMPORT_UNFINISHED")
        self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
        self.assert_whole(home)

    def test_a_failure_before_the_folders_own_record_is_touched_leaves_no_mark(self):
        home = self.fresh("Early")
        with mock.patch.object(store, "write_raw", side_effect=EttaError("E_WRITE_FAILED", "disk full", "free space")):
            with self.assertRaises(EttaError) as caught:
                transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
        self.assertIn("still holds its own fresh record", caught.exception.fix)
        self.assertFalse(os.path.lexists(os.path.join(home, MARK)))
        self.assertEqual(store.load(home)["seq"], 0)

    def test_when_the_mark_cannot_be_written_the_folders_own_record_is_not_touched(self):
        home = self.fresh("NoMark")
        refusal = EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: disk full", "free space")
        with mock.patch.object(store, "begin_import", side_effect=refusal):
            with self.assertRaises(EttaError) as caught:
                transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
        self.assertIn("still holds its own fresh record", caught.exception.fix)
        self.assertEqual(store.load(home)["seq"], 0)
        self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
        self.assert_whole(home)

    def test_an_import_that_is_not_cut_leaves_no_mark_and_cannot_be_run_twice(self):
        home = self.fresh("Whole")
        report = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)
        self.assertNotIn(MARK, hashes(home))
        self.assertNotIn(MARK, report["dirty"] + report["removed"])
        self.assert_whole(home)
        again = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)
        self.assertEqual(again["code"], "E_HOME_NOT_EMPTY")

    def test_a_working_copy_of_a_cut_folder_is_refused_and_finishing_there_names_the_mark(self):
        """C058: a working copy made as references/storage.md lists it carries the mark, so
        nothing is studied in it; and the import that finishes there says the mark is gone, so
        the tutor deletes it in the learner's own folder too."""
        home = self.fresh("Target")
        self.cut(home, self.total)                      # every file but the last, and the mark is in
        with open(os.path.join(_paths.SKILL_DIR, "references", "storage.md"), encoding="utf-8") as handle:
            step = [line for line in handle if line.startswith("1. Make a working copy")]
        self.assertEqual(len(step), 1)
        self.assertIn("`%s`" % MARK, step[0])
        copy = os.path.join(self.tmp, "copy", "Etta")
        for rel in ("etta.json", "state.json", MARK):
            if os.path.isfile(os.path.join(home, rel)):
                os.makedirs(copy, exist_ok=True)
                shutil.copy2(os.path.join(home, rel), os.path.join(copy, rel))
        refused = self.etta(copy, "lesson", "start", "alg_001", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["code"], "E_IMPORT_UNFINISHED")
        report = self.etta(copy, "import", self.zip_path, "--apply", now=IMPORT_NOW)
        self.assertIn(MARK, report["removed"])
        self.assertNotIn(MARK, report["dirty"])
        self.assertFalse(os.path.lexists(os.path.join(copy, MARK)))

    def test_a_json_export_does_not_touch_a_cut_folder(self):
        # C165: the reader of one-file JSON exports is gone. Such a file was refused here with
        # E_IMPORT_UNFINISHED, when that reader loaded the folder; now it is refused for what it
        # is, before the folder is looked at. Either way the cut folder is left as it was.
        home = self.fresh("Json")
        self.cut(home, self.total)
        json_path = os.path.join(self.tmp, "etta-export-2026-05-10.json")
        with open(json_path, "w", encoding="utf-8") as handle:
            handle.write(json_export(self.whole))
        before = hashes(home)
        for apply in (False, True):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(home, json_path, apply=apply, now=moment(IMPORT_NOW))
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertEqual(hashes(home), before)

    def test_a_cut_folder_that_was_linked_meanwhile_is_still_refused(self):
        home = self.fresh("Linked")
        self.cut(home, self.total)
        os.makedirs(os.path.join(home, ".etta-sync"))
        with open(os.path.join(home, ".etta-sync", "link.json"), "w", encoding="utf-8") as handle:
            handle.write("{}")
        self.assertIn("linked to a shared learner record", transfer.import_bundle(home, self.zip_path)["blocked"])

    def test_a_different_learners_export_is_refused_in_a_folder_whose_import_was_cut_short(self):
        """C062: the retry of a cut import was taken on trust to be the same export. Another
        learner's export was applied instead, and the first learner's notes and quiz records,
        written before the cut, stayed in the second learner's folder and exports."""
        # Two learners are told apart by the moment their record began.
        other = self.new_home("Other", now=day(2, "09:00:00"), learner="Ben")
        self.etta(other, "placement", "skip", now=day(3, "12:02:00"))
        self.quiz_on(other, 4, "testout")
        _, other_zip = self.export(other, now=day(6, "13:00:00"))
        home = self.fresh("Target")
        self.cut(home, len(self.learner_files) + 2)         # the mark is in, the record is half written
        with open(os.path.join(home, MARK), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["created_at"], self.whole["created_at"])
        before = hashes(home)
        dry = transfer.import_bundle(home, other_zip)
        self.assertIs(dry["can_apply"], False)
        self.assertIn("another learner", dry["blocked"])
        self.assertIn("etta-export-2026-05-10.zip", dry["blocked"])
        with self.assertRaises(EttaError) as caught:
            transfer.import_zip(home, other_zip, now=moment(IMPORT_NOW))
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertIn("new, empty folder", caught.exception.fix)
        self.assertEqual(hashes(home), before, "nothing was written")
        # C062: this test once required a later export of the same learner to be applicable here
        # ("The first learner's own export still finishes there, a later one of theirs
        # included"). A file the learner removed before the later export then stayed in the
        # folder from the cut one. Only the same file finishes a cut import now.
        _, later_zip = self.export(self.source, now=day(11, "13:00:00"))
        later = transfer.import_bundle(home, later_zip)
        self.assertIs(later["can_apply"], False)
        self.assertIn("another export file (etta-export-2026-05-10.zip)", later["blocked"])
        self.assertNotIn("another learner", later["blocked"])
        self.assertEqual(hashes(home), before)
        self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
        self.assert_whole(home)

    def test_a_mark_that_does_not_name_its_export_stops_the_retry(self):
        # C062: this test was "a mark that names no learner does not stop the retry", and once
        # required the import to be applied over a mark that says only the file's name, as a
        # version before 1.15 wrote it. A mark that does not say which export it stands for
        # (one from before 1.16, or one that cannot be read) no longer permits anything: the
        # folder cannot be told from one that holds part of another learner's record.
        for name, mark in (("older", json.dumps({"app": "Etta", "kind": "import-in-progress",
                                                 "file": "etta-export-2026-05-10.zip"})),
                           ("as-1-15", json.dumps({"app": "Etta", "kind": "import-in-progress",
                                                   "file": "etta-export-2026-05-10.zip",
                                                   "created_at": self.whole["created_at"]})),
                           ("torn", "{ torn")):
            with self.subTest(mark=name):
                home = self.fresh("Mark-" + name)
                self.cut(home, self.total)
                with open(os.path.join(home, MARK), "w", encoding="utf-8") as handle:
                    handle.write(mark)
                before = hashes(home)
                dry = transfer.import_bundle(home, self.zip_path)
                self.assertIs(dry["can_apply"], False)
                self.assertIn("does not say which export file it was", dry["blocked"])
                with self.assertRaises(EttaError) as caught:
                    transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
                self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
                self.assertIn("new, empty folder", caught.exception.fix)
                self.assertEqual(hashes(home), before, "nothing was written")
                # C062, second round: every command's refusal there once said to run the
                # import again in this folder with the same file, which the import refuses.
                # Only the advice that works is given.
                refused = self.etta(home, "status", now=IMPORT_NOW, code=2)
                self.assertEqual(refused["code"], "E_IMPORT_UNFINISHED")
                self.assertNotIn("Run the import again in this folder", refused["fix"])
                self.assertEqual(refused["fix"], (
                    "Run init on a new, empty folder and import the export file there. The import cannot be "
                    "finished in this folder: the note it left (.etta-importing) does not say which export file "
                    "it was (a version of Etta before 1.16 wrote it, or it cannot be read). Do not study in "
                    "this folder. The export file itself is unchanged."))
                self.assertEqual(hashes(home), before)

    def test_a_mark_that_names_its_export_is_told_to_run_the_import_again_there(self):
        home = self.fresh("Mark-1-16")
        self.cut(home, self.total)
        refused = self.etta(home, "status", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["code"], "E_IMPORT_UNFINISHED")
        self.assertIn("Run the import again in this folder with the same export file (import <file> --apply)",
                      refused["fix"])
        self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)

    def test_a_mark_beside_a_list_that_cannot_be_read_or_names_another_export_is_told_only_of_a_new_folder(self):
        """C062, third round. The fault: the mark named its export, so every command's refusal
        said "Run the import again in this folder", and the import then refused the same
        file, because the list beside the mark could not be read (or was of another export).
        The advice to run it again is given only where the import would be taken."""
        new_folder_only = (
            "Run init on a new, empty folder and import the export file there. The import cannot be finished "
            "in this folder: the list it kept of its files (.etta-import-journal) cannot be read or is of "
            "another export file than the note it left (.etta-importing) names. Do not study in this folder. "
            "The export file itself is unchanged.")
        whole = self.fresh("List-as-written")
        self.cut(whole, self.total)
        with open(os.path.join(whole, JOURNAL), encoding="utf-8") as handle:
            journal = json.load(handle)
        for name, text in (("torn", "{ torn"), ("not-an-object", "[]"),
                           ("another-export", json.dumps(dict(journal, archive="0" * 64))),
                           ("no-digest", json.dumps({key: value for key, value in journal.items() if key != "archive"})),
                           ("no-files", json.dumps({key: value for key, value in journal.items() if key != "files"})),
                           ("an-entry-without-its-digest", json.dumps(dict(journal, files=[{"path": "notes.txt"}]))),
                           ("no-learner", json.dumps({key: value for key, value in journal.items() if key != "learner"}))):
            with self.subTest(journal=name):
                home = self.fresh("Marked-list-" + name)
                self.cut(home, self.total)
                with open(os.path.join(home, JOURNAL), "w", encoding="utf-8") as handle:
                    handle.write(text)
                before = hashes(home)
                for command in ("status", "open", "export"):
                    refused = self.etta(home, command, now=IMPORT_NOW, code=2)
                    self.assertEqual((refused["code"], refused["fix"]), ("E_IMPORT_UNFINISHED", new_folder_only))
                # The import run again there is in fact refused.
                again = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)
                self.assertEqual(again["code"], "E_HOME_NOT_EMPTY")
                self.assertIn("new, empty folder", again["fix"])
                self.assertEqual(hashes(home), before)
        # The advice that is given works.
        new = self.fresh("Marked-list-new")
        self.assertIs(self.etta(new, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_whole(new)
        # Where the list is as the import wrote it, or is not there at all (a working copy made
        # without it), the import is taken, and the advice is to run it again.
        gone = self.fresh("Marked-no-list")
        self.cut(gone, self.total)
        os.remove(os.path.join(gone, JOURNAL))
        for home in (whole, gone):
            refused = self.etta(home, "status", now=IMPORT_NOW, code=2)
            self.assertIn("Run the import again in this folder with the same export file (import <file> --apply)",
                          refused["fix"])
            self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
            self.assert_whole(home)

    # --- C062: what a cut import leaves is never taken for another learner's --------------------

    def ben(self, name="Other", began=day(2, "09:00:00")):
        """Another learner, with one recorded quiz and a file of their own. Returns (home, the
        export zip, the files of a folder that export was imported into and nothing else)."""
        other = self.new_home(name, now=began, learner="Ben")
        self.etta(other, "placement", "skip", now=day(3, "12:02:00"))
        self.quiz_on(other, 4, "testout")
        with open(os.path.join(other, "bens-own.txt"), "w", encoding="utf-8") as handle:
            handle.write("Ben wrote this.\n")
        _, other_zip = self.export(other, now=day(6, "13:00:00"))
        clean = self.fresh(name + "-clean")
        transfer.import_zip(clean, other_zip, now=moment(IMPORT_NOW))
        return other, other_zip, hashes(clean)

    def assert_only(self, home, expected, of_the_first):
        """The folder holds the second learner's record and nothing of the first learner's: the
        files of an import that was never cut, and an export of it that carries none of the
        first learner's files and says it is whole."""
        self.assertEqual(hashes(home), expected)
        self.assertIs(self.etta(home, "doctor", now=IMPORT_NOW)["healthy"], True)
        out, zip_path = self.export(home, now=day(13, "13:00:00"))
        self.assertIs(out["complete"], True)
        with zipfile.ZipFile(zip_path) as archive:
            carried = set(archive.namelist())
            state = json.loads(archive.read("state.json").decode("utf-8"))
        self.assertEqual(state["learner"]["name"], "Ben")
        self.assertEqual(sorted(carried & set(of_the_first)), [], "a file of the first learner's")

    def firsts_own(self, other_zip):
        """The first learner's files that the second learner's export does not hold."""
        with zipfile.ZipFile(other_zip) as archive:
            return [name for name in self.learner_files if name not in archive.namelist()]

    def test_the_list_is_in_the_folder_before_the_first_file_of_the_export(self):
        home = self.fresh("First")
        self.cut(home, 1)                               # killed before any file of the export is written
        self.assertEqual(sorted(set(hashes(home)) - set(hashes(self.fresh("Bare")))), [JOURNAL])
        with open(os.path.join(home, JOURNAL), encoding="utf-8") as handle:
            journal = json.load(handle)
        # C062, third round: the second round required a key "home" here (when the folder's own
        # record began), which told the clean-up of that round whose the listed files were.
        # Nothing reads it now that no command but `import` removes a listed file.
        self.assertEqual(sorted(journal), ["app", "archive", "file", "files", "kind", "learner"])
        self.assertEqual((journal["app"], journal["kind"], journal["file"]),
                         ("Etta", "import-journal", "etta-export-2026-05-10.zip"))
        self.assertEqual(journal["learner"], {"created_at": self.whole["created_at"], "name": "Source"})
        with zipfile.ZipFile(self.zip_path) as archive:
            listed = json.loads(archive.read("etta-export.json").decode("utf-8"))
            self.assertEqual(journal["archive"], hashlib.sha256(archive.read("etta-export.json")).hexdigest())
        digests = {entry["path"]: entry["sha256"] for entry in listed["files"]}
        self.assertEqual(journal["files"], [{"path": name, "sha256": digests[name]} for name in self.learner_files])
        self.assertEqual(partkeys.why_not_carried(JOURNAL), partkeys.REASON_TEMPORARY)
        self.assertEqual(self.opens(home)[0], None, "its own fresh record still opens")
        # The import that goes through leaves no list behind.
        self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
        self.assertNotIn(JOURNAL, hashes(home))
        self.assert_whole(home)

    # --- C062, third round: outside `import`, nothing of a cut import's is deleted but its list ---

    VIEWS = ("PROGRESS.md", "dashboard.html")
    CUT = ("The import of etta-export-2026-05-10.zip into this folder was cut short before it replaced the "
           "folder's record")
    # What a fresh folder is told where the import can go on, and where it cannot.
    GOES_ON = (CUT + ", so the folder may hold files of that export beside its own record, in which nothing has "
               "been learned yet.",
               "No command changes this folder until an import finishes here. Run the import again in this "
               "folder with the same file (import <file> --apply): it starts over and finishes. Or run init on "
               "a new, empty folder and use that one.")
    NEW_FOLDER = ("No command changes this folder, and no import can finish in it as it is. Run init on a new, "
                  "empty folder and use that one; the export file can be imported there.")

    def left_note(self, count, first):
        """The warning of the command that removed the list beside a record that went on."""
        if count == 1:
            return ("An import of etta-export-2026-05-10.zip into this folder was cut short, and this folder's "
                    "record is not that export's. Of the files that import listed, 1 is in this folder as the "
                    "export holds it and is not named by this record (%s). It was left where it is: only the "
                    "list the import kept (.etta-import-journal) was removed." % first)
        return ("An import of etta-export-2026-05-10.zip into this folder was cut short, and this folder's "
                "record is not that export's. Of the files that import listed, %d are in this folder as the "
                "export holds them and are not named by this record (the first is %s). They were left where "
                "they are: only the list the import kept (.etta-import-journal) was removed." % (count, first))

    def copy_without_the_list(self, home, name="copy", also=()):
        """A working copy made as the instructions said before 1.16: the marker, the state and
        the history, and neither of the two files an import keeps."""
        copy = os.path.join(self.tmp, name, "Etta")
        os.makedirs(copy)
        for rel in ("etta.json", "state.json") + tuple(also):
            shutil.copy2(os.path.join(home, rel), os.path.join(copy, rel))
        shutil.copytree(os.path.join(home, "history"), os.path.join(copy, "history"))
        return copy

    def carry_back(self, copy, home, out):
        """What the tutor does after a command in a working copy: every path in `dirty` is
        copied to the learner's folder, and every path in `removed` deleted there."""
        for rel in out.get("dirty", []):
            target = os.path.join(home, *rel.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(os.path.join(copy, *rel.split("/")), target)
        for rel in out.get("removed", []):
            if os.path.lexists(os.path.join(home, *rel.split("/"))):
                os.remove(os.path.join(home, *rel.split("/")))
        return out

    def foreign(self, home):
        """The first learner's files in the folder, the two views apart (the folder draws its
        own again)."""
        return sorted(rel for rel in set(self.learner_files) & set(hashes(home)) if rel not in self.VIEWS)

    def went_on(self, name, at_write=None, began=IMPORT_NOW):
        """A folder whose import was cut before the mark and whose own record then went on, in
        a working copy made without the list: it holds progress, the list, and the first
        learner's files. Returns (the folder, those files)."""
        home = self.new_home(name, now=began)
        self.cut(home, len(self.learner_files) if at_write is None else at_write)
        theirs = self.foreign(home)
        copy = self.copy_without_the_list(home, name=name + "-copy")
        self.carry_back(copy, home, self.etta(copy, "placement", "skip", now=day(12, "13:00:00")))
        self.assertEqual(self.foreign(home), theirs, "the first learner's files are beside a record that went on")
        self.assertIn(JOURNAL, hashes(home))
        return home, theirs

    def assert_nothing_but_the_list_went(self, home, before):
        """No file that was in the folder is gone but the list, and every file of the
        learner's is as it was, byte for byte."""
        after = hashes(home)
        self.assertEqual(sorted(set(before) - set(after)), [JOURNAL])
        own = [rel for rel in before if rel != JOURNAL and not transfer._is_record_file(rel)
               and rel not in self.VIEWS and not rel.startswith(("backups/", "exports/"))]
        self.assertEqual({rel: after[rel] for rel in own}, {rel: before[rel] for rel in own})

    def assert_import_says_the_folder_holds_progress(self, home):
        before = hashes(home)
        dry = self.etta(home, "import", self.zip_path, now=IMPORT_NOW)
        self.assertIs(dry["can_apply"], False)
        self.assertIn("already holds a learner's progress", dry["blocked"])
        refused = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["code"], "E_HOME_NOT_EMPTY")
        self.assertIn("already holds a learner's progress", refused["message"])
        self.assertEqual(hashes(home), before)

    def assert_nothing_changes_until_an_import(self, home, message, advice, now=IMPORT_NOW):
        """Every command that would change the folder, but `import`, is refused in these words
        and changes nothing; `open` says the same in one warning; a command that reads answers."""
        before = hashes(home)
        for command, data in ((("placement", "skip"), None), (("set", "daily_goal_minutes", "45"), None),
                              (("export",), None), (("lesson", "start", "alg_001"), None), (("dashboard",), None),
                              (("note",), {"text": "One."}), (("quiz", "discard"), None), (("rebuild", "--apply"), None),
                              (("lesson", "done", "no_such_concept"), None)):
            with self.subTest(command=command):
                refused = self.etta(home, *command, now=now, code=2, data=data)
                self.assertEqual((refused["code"], refused["message"], refused["fix"]),
                                 ("E_IMPORT_UNFINISHED", message, advice + " Nothing was changed."))
                self.assertNotIn("removed", refused)
        self.assertEqual(self.etta(home, "status", now=now)["ok"], True)
        self.assertEqual(self.etta(home, "rebuild", now=now)["ok"], True)
        self.assertIs(self.etta(home, "doctor", now=now)["healthy"], True)
        for found in (self.open_root(os.path.dirname(home)), self.etta(home, "open", now=now)):
            self.assertIs(found["first_run"], True)
            self.assertEqual(found["warnings"], [message + " " + advice])
        self.assertEqual(hashes(home), before, "and nothing was written or removed")

    def test_a_fresh_folder_that_holds_a_cut_imports_list_changes_nothing_until_an_import_finishes(self):
        """C062, third round. The first round required this refusal in every folder that held
        the list, which locked a folder that holds progress for good. The second round
        (test_a_fresh_folder_has_what_a_cut_import_left_removed_by_its_next_change) required
        that no command be refused and that the next command that changed the folder remove
        the listed files and name them in `removed`; that removal could take a learner's own
        files. Now the refusal is back for a fresh folder alone, where nothing has been
        learned and an import can still finish, and nothing but `import` deletes a file."""
        home = self.fresh("Beside")
        self.cut(home, len(self.learner_files))
        self.assertEqual(len(self.foreign(home)), 10)
        self.assert_nothing_changes_until_an_import(home, *self.GOES_ON)
        # The advice, followed: the same file is imported here.
        self.assertIs(self.etta(home, "import", self.zip_path, now=IMPORT_NOW)["can_apply"], True)
        self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_whole(home)
        self.assertEqual(self.etta(home, "set", "daily_goal_minutes", "45", now=IMPORT_NOW)["removed"], [])
        self.assertNotIn("warnings", self.etta(home, "open", now=IMPORT_NOW))
        # Or a new, empty folder is used.
        new = self.fresh("Beside-new")
        self.assertEqual(self.etta(new, "set", "daily_goal_minutes", "45", now=IMPORT_NOW)["removed"], [])
        self.assertNotIn("warnings", self.etta(new, "open", now=IMPORT_NOW))
        # An import is the one command that takes files out: another learner's export is
        # imported as into any fresh folder, the first one's files removed first.
        _, other_zip, expected = self.ben()
        twin = self.fresh("Beside-2")
        self.cut(twin, len(self.learner_files))
        self.assertIs(self.etta(twin, "import", other_zip, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_only(twin, expected, self.firsts_own(other_zip))

    def test_a_fresh_folder_whose_record_began_in_the_same_second_as_the_exports_is_told_what_works(self):
        """The fault (second round): `open` there promised that the same file goes on and that
        the next command removes the files, and neither happened. The second round's test
        (test_where_the_two_records_began_in_the_same_second_nothing_is_removed_and_the_tutor_is_told)
        required of the fresh folder that `set` work and remove nothing, and of one that holds
        progress a warning that Etta cannot tell whose the files are."""
        home = self.new_home("Twin-fresh", now=self.whole["created_at"])
        self.cut(home, len(self.learner_files))
        self.assert_nothing_changes_until_an_import(home, *self.GOES_ON)
        self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_whole(home)
        # One that went on reads as the export's own record: only the list goes, and nothing is said.
        on, theirs = self.went_on("Twin", began=self.whole["created_at"])
        before = hashes(on)
        out = self.etta(on, "note", now=day(12, "13:10:00"), data={"text": "Prefers worked examples."})
        self.assertEqual((out["removed"], out.get("warnings")), ([JOURNAL], None))
        self.assert_nothing_but_the_list_went(on, before)
        self.assertEqual(self.foreign(on), theirs)

    def test_a_fresh_folder_whose_list_cannot_be_read_is_told_only_of_a_new_folder(self):
        """The fault (second round): `open` said to run the import again there, which the
        import then refused. The second round's test
        (test_a_list_that_cannot_be_read_stops_no_command_and_is_left_for_the_import_to_refuse)
        required that `placement skip` and `export` work beside such a list and leave it."""
        home = self.fresh("Torn-list")
        self.cut(home, len(self.learner_files))
        with open(os.path.join(home, JOURNAL), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        self.assert_nothing_changes_until_an_import(
            home, "An import into this folder was cut short before it replaced the folder's record, and the list "
            "it kept of its files (.etta-import-journal) cannot be read.", self.NEW_FOLDER)
        # The import run again there is refused, which is why that advice is not given.
        self.assertEqual(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)["code"],
                         "E_HOME_NOT_EMPTY")
        # The advice that is given works.
        new = self.fresh("Torn-new")
        self.assertIs(self.etta(new, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_whole(new)

    def test_a_list_that_cannot_be_read_beside_a_record_that_went_on_is_removed_and_nothing_else(self):
        home, theirs = self.went_on("Torn-on")
        with open(os.path.join(home, JOURNAL), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        before = hashes(home)
        out = self.etta(home, "note", now=day(12, "13:10:00"), data={"text": "Prefers worked examples."})
        self.assertEqual((out["removed"], out.get("warnings")), ([JOURNAL], None))
        self.assert_nothing_but_the_list_went(home, before)

    def test_as_reported_a_file_the_learner_put_where_the_list_names_one_is_never_deleted_or_named(self):
        """The fault (second round): after a cut before the first file arrived, the learner
        copied her own newer files to paths the list names. The next command, in a working
        copy that cannot see them, named those paths in `removed` and said the import had put
        the files there, and the tutor deleted them in the learner's folder."""
        home = self.fresh("By-hand-files")
        self.cut(home, 1)
        mine = [rel for rel in self.learner_files if rel.endswith(".md") and rel not in self.VIEWS][:2]
        for rel in mine:
            os.makedirs(os.path.dirname(os.path.join(home, *rel.split("/"))), exist_ok=True)
            with open(os.path.join(home, *rel.split("/")), "w", encoding="utf-8") as handle:
                handle.write("The learner's own newer file, copied here by hand.\n")
        kept = {rel: hashes(home)[rel] for rel in mine}
        # In the folder itself no import can finish (it never writes over such a file), and the
        # folder is told only what works.
        differs = ("This Etta folder holds a file of its own that differs from the export's file of the same name, "
                   "and an import never overwrites it: %s (and 1 more)." % mine[0])
        self.assert_nothing_changes_until_an_import(home, "%s. %s" % (self.CUT, differs), self.NEW_FOLDER)
        refused = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)
        self.assertEqual((refused["code"], refused["message"]), ("E_HOME_NOT_EMPTY", differs))
        # In a working copy, which holds the list and not those files, the command is refused
        # too, and names nothing to delete.
        copy = self.copy_without_the_list(home, also=(JOURNAL,))
        refused = self.etta(copy, "set", "daily_goal_minutes", "45", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["code"], "E_IMPORT_UNFINISHED")
        self.carry_back(copy, home, refused)
        self.assertEqual({rel: hashes(home)[rel] for rel in mine}, kept)
        new = self.fresh("By-hand-new")
        self.assertIs(self.etta(new, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_whole(new)

    def test_a_working_copy_of_a_fresh_folder_that_carries_the_list_is_refused_as_the_folder_is(self):
        """Second round (test_a_working_copy_that_carries_the_list_names_what_to_delete_in_the_learners_folder):
        `placement skip` in such a copy was required to work and to name every listed path in
        `removed`, though the copy held none of them and could not see what was at them."""
        home = self.fresh("Bridged-on")
        self.cut(home, len(self.learner_files))
        before = hashes(home)
        copy = self.copy_without_the_list(home, also=(JOURNAL,))
        refused = self.etta(copy, "placement", "skip", now=day(12, "13:00:00"), code=2)
        self.assertEqual((refused["code"], refused["message"], refused["fix"]),
                         ("E_IMPORT_UNFINISHED", self.GOES_ON[0], self.GOES_ON[1] + " Nothing was changed."))
        self.carry_back(copy, home, refused)
        self.assertEqual(hashes(home), before)
        # The advice, followed in the copy: the import finishes there and names the list.
        report = self.carry_back(copy, home, self.etta(copy, "import", self.zip_path, "--apply", now=IMPORT_NOW))
        self.assertIn(JOURNAL, report["removed"])
        self.assert_whole(home)

    def test_as_reported_a_list_left_by_an_import_that_another_engine_finished_locks_nothing(self):
        """The fault: an import cut after its mark was finished by version 1.15.0, which removes
        the mark and does not know the list. `doctor` then called the folder healthy, and every
        command that writes, `export` included, was refused with advice that led away from the
        learner's own record. The same for a list a cloud drive brought back."""
        for name in ("finished by an engine that does not know the list", "the list brought back"):
            with self.subTest(route=name):
                home = self.fresh("Left-" + name[:8].strip())
                self.cut(home, self.total if name.startswith("finished") else 1)
                kept = os.path.join(self.tmp, "kept-" + name[:8].strip())
                shutil.move(os.path.join(home, JOURNAL), kept)
                self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
                shutil.move(kept, os.path.join(home, JOURNAL))
                files = hashes(home)
                self.assertIs(self.etta(home, "doctor", now=IMPORT_NOW)["healthy"], True)
                out, zip_path = self.export(home, now=day(13, "13:00:00"))
                # The record is the export's own: every file the list names is part of it and stays.
                self.assertEqual(out["removed"], [JOURNAL])
                self.assertNotIn("warnings", out)
                self.assertIs(out["complete"], True)
                with zipfile.ZipFile(zip_path) as archive:
                    self.assertEqual(sorted(set(self.learner_files) - set(archive.namelist())), [])
                after = hashes(home)
                self.assertEqual({rel: data for rel, data in after.items() if not rel.startswith("exports/")},
                                 {rel: data for rel, data in files.items() if rel != JOURNAL})
                noted = self.etta(home, "note", now=day(13, "13:05:00"), data={"text": "Prefers worked examples."})
                self.assertNotIn("removed", noted)
                self.assertEqual(store.load(home)["xp"], self.whole["xp"])
                self.assert_import_says_the_folder_holds_progress(home)

    def test_a_mark_deleted_by_hand_without_the_list_leaves_the_record_its_files(self):
        home = self.fresh("By-hand")
        self.cut(home, self.total)                      # every file but the marker, which a load restores
        os.remove(os.path.join(home, MARK))
        out = self.etta(home, "note", now=day(13, "13:05:00"), data={"text": "Prefers worked examples."})
        self.assertEqual(out["removed"], [JOURNAL])
        self.assertEqual(sorted(set(self.learner_files) - set(hashes(home))), [])
        self.assertEqual(store.load(home)["xp"], self.whole["xp"])
        self.assertIs(self.etta(home, "export", now=day(13, "13:10:00"))["complete"], True)

    def test_as_reported_a_cut_before_the_mark_then_study_in_a_copy_made_without_the_list(self):
        """The fault (first round): the folder's own record went on in a working copy that did
        not carry the list. Back in the folder, nothing could be written or exported, and the
        two refusals named an import that could never finish there and a new folder.
        C062, third round: the second round required here that the next command remove the 10
        listed files and name each in `removed`. Now it removes the list alone, and says which
        files it left."""
        home, theirs = self.went_on("Went-on")
        self.assertEqual(self.etta(home, "status", now=day(12, "13:05:00"))["ok"], True)
        self.assertNotIn("warnings", self.etta(home, "open", now=day(12, "13:05:00")))
        self.assert_import_says_the_folder_holds_progress(home)
        before = hashes(home)
        out = self.etta(home, "note", now=day(12, "13:10:00"), data={"text": "Prefers worked examples."})
        self.assertEqual(out["removed"], [JOURNAL])
        listed_first = [rel for rel in self.learner_files if rel in theirs][0]
        self.assertEqual(out["warnings"], [self.left_note(10, listed_first)])
        self.assert_nothing_but_the_list_went(home, before)
        self.assertEqual(self.foreign(home), theirs)
        state = store.load(home)
        self.assertEqual(state["learner"]["notes"][0]["text"], "Prefers worked examples.")
        self.assertIs(state["onboarding"]["complete"], True)
        # Said once: the folder goes on as any other.
        again = self.etta(home, "note", now=day(12, "13:15:00"), data={"text": "Likes short quizzes."})
        self.assertEqual((again.get("removed"), again.get("warnings")), (None, None))
        self.assertIs(self.etta(home, "doctor", now=day(13, "13:00:00"))["healthy"], True)
        self.assert_import_says_the_folder_holds_progress(home)

    def test_the_export_that_is_the_next_change_removes_the_list_alone_and_carries_what_was_left(self):
        """C062, third round. The second round
        (test_the_export_that_is_the_next_change_carries_none_of_the_cut_imports_files)
        required that this export first remove the cut import's files and carry none of them.
        Known and accepted now: in a folder that went on they stay, and its exports carry them."""
        home, theirs = self.went_on("Export-first")
        before = hashes(home)
        out, zip_path = self.export(home, now=day(12, "13:10:00"))
        self.assertEqual(out["removed"], [JOURNAL])
        self.assertEqual(out["warnings"], [self.left_note(10, [rel for rel in self.learner_files if rel in theirs][0])])
        self.assertIs(out["complete"], True)
        self.assert_nothing_but_the_list_went(home, before)
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(sorted(set(archive.namelist()) & set(theirs)), theirs)

    def test_a_working_copy_of_a_folder_that_went_on_names_the_list_alone_and_says_nothing_of_files(self):
        """A copy that carries the list and none of the listed files cannot see what is at
        those paths in the learner's folder, so it names none of them and claims nothing."""
        home, theirs = self.went_on("Copy-on")
        before = hashes(home)
        copy = self.copy_without_the_list(home, name="bridged", also=(JOURNAL,))
        out = self.carry_back(copy, home, self.etta(copy, "note", now=day(12, "13:10:00"), data={"text": "One."}))
        self.assertEqual((out["removed"], out.get("warnings")), ([JOURNAL], None))
        self.assert_nothing_but_the_list_went(home, before)
        self.assertEqual(self.foreign(home), theirs)

    def test_a_refused_command_removes_nothing_and_the_list_stays_for_the_next_one(self):
        """The fault (second round): a command that was then refused had already deleted the
        listed files, and said nothing. That round's test
        (test_a_command_that_fails_after_the_files_were_removed_leaves_the_list_and_the_next_names_them)
        required only that the list stay and the next command name the files."""
        home, theirs = self.went_on("Refused")
        before = hashes(home)
        for command in (("quiz", "discard"), ("lesson", "done", "no_such_concept"), ("quiz", "record"),
                        ("import", self.zip_path, "--apply")):
            with self.subTest(command=command):
                refused = self.etta(home, *command, now=day(12, "13:10:00"), code=2)
                self.assertNotIn("removed", refused)
        self.assertEqual(hashes(home), before)
        out = self.etta(home, "set", "daily_goal_minutes", "45", now=day(12, "13:15:00"))
        self.assertEqual(out["removed"], [JOURNAL])
        self.assert_nothing_but_the_list_went(home, before)

    def test_as_reported_a_folder_that_refuses_deletions_is_not_locked_by_the_list(self):
        """The fault (second round): where the folder refused a deletion, every command that
        writes answered E_WRITE_FAILED, with a fix that led back to the same refusal."""
        home, theirs = self.went_on("No-delete")

        def refuse(path, *args, **kwargs):
            raise PermissionError(1, "Operation not permitted", str(path))
        with mock.patch("os.remove", side_effect=refuse), mock.patch("os.unlink", side_effect=refuse):
            for minute in (10, 11):
                out = self.etta(home, "note", now=day(12, "13:%d:00" % minute), data={"text": "Note %d." % minute})
                self.assertNotIn(JOURNAL, out.get("removed") or [])
                self.assertEqual([text for text in out.get("warnings") or [] if "import" in text], [])
            self.assertIs(self.etta(home, "export", now=day(12, "13:20:00"))["ok"], True)
        self.assertEqual(len(store.load(home)["learner"]["notes"]), 2)
        self.assertEqual(self.foreign(home), theirs)
        self.assertTrue(os.path.lexists(os.path.join(home, JOURNAL)), "the list stays until it can be removed")
        # Once the folder lets a file go, the list goes and the tutor is told.
        out = self.etta(home, "note", now=day(12, "13:30:00"), data={"text": "Note 30."})
        self.assertEqual(out["removed"], [JOURNAL])
        self.assertEqual(len(out["warnings"]), 1)
        self.assertEqual(self.foreign(home), theirs)

    def test_as_reported_a_listed_path_that_lies_under_a_link_locks_nothing_and_touches_nothing_outside(self):
        """The fault (second round): a listed path under a folder that had become a link made
        every command that writes answer E_BAD_PATH."""
        home, theirs = self.went_on("Linked-path")
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "f.txt"), "wb") as handle:
            handle.write(b"x")
        try:
            os.symlink(outside, os.path.join(home, "ld"))
        except (OSError, NotImplementedError):
            self.skipTest("this platform makes no links")
        with open(os.path.join(home, JOURNAL), encoding="utf-8") as handle:
            journal = json.load(handle)
        journal["files"].append({"path": "ld/f.txt", "sha256": hashlib.sha256(b"x").hexdigest()})
        with open(os.path.join(home, JOURNAL), "w", encoding="utf-8") as handle:
            json.dump(journal, handle)
        out = self.etta(home, "note", now=day(12, "13:10:00"), data={"text": "One."})
        self.assertEqual(out["removed"], [JOURNAL])
        self.assertEqual(out["warnings"], [self.left_note(10, [rel for rel in self.learner_files if rel in theirs][0])])
        self.assertTrue(os.path.isfile(os.path.join(outside, "f.txt")))
        self.assertEqual(self.foreign(home), theirs)
        self.assertIs(self.etta(home, "set", "daily_goal_minutes", "45", now=day(12, "13:15:00"))["ok"], True)

    PID = "alg_proj_01"

    def rich_export(self):
        """Ann's earlier record and its export: a lesson with its page, a quiz, a chart, and a
        project with its given files, her work and one review. Returns (the zip, its learner
        files)."""
        home = self.new_home("Ann", learner="Ann")
        self.etta(home, "placement", "skip", now=day(3, "12:02:00"))
        self.etta(home, "lesson", "start", "alg_001", now=day(3, "12:05:00"))
        self.etta(home, "lesson", "done", "alg_001", "--notes-file", self.put("# Real numbers\n\nAnn's first page.\n"),
                  now=day(3, "12:30:00"))
        self.quiz_on(home, 4, "testout")
        self.etta(home, "chart", "--name", "slope", now=day(4, "12:20:00"),
                  data={"kind": "line", "title": "Slope", "data": [{"points": [[0, 0], [1, 2], [2, 4]]}]})
        self.mastered_for_the_project(home, day(4, "12:25:00"))
        self.etta(home, "project", "brief", self.PID, now=day(4, "12:30:00"))
        for name, text in (("GIVEN.md", "# Given\n\nUse data.csv.\n"), ("given-data.csv", "x,y\n1,2\n2,4\n"),
                           ("model.txt", "Ann's first model: y = 2x\n")):
            with open(os.path.join(home, "projects", self.PID, name), "w", encoding="utf-8") as handle:
                handle.write(text)
        self.etta(home, "project", "record", self.PID, now=day(4, "13:00:00"),
                  data={"score": 55, "summary": "A start.", "strengths": ["Clear"], "files": ["model.txt"]})
        out, zip_path = self.export(home, now=day(5, "13:00:00"))
        self.assertIs(out["complete"], True)
        with zipfile.ZipFile(zip_path) as archive:
            files = {name: archive.read(name) for name in archive.namelist()[1:] if not transfer._is_record_file(name)}
        return zip_path, files

    def mastered_for_the_project(self, home, now):
        state = store.load(home)
        for cid in curriculum.default().projects()[self.PID]["req"]:
            store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9, due="2026-09-01",
                                           last_attempt=now[:10], last_correct=now[:10]))
        store.commit(home, state, "test_setup", {}, moment(now))

    def test_as_reported_files_of_the_learners_own_at_listed_paths_are_never_deleted_or_named(self):
        """The fault (second round): the import of Ann's own earlier export was cut before the
        mark, and she then studied in that folder with an engine that does not know the list:
        a lesson whose page took the place of the import's, a chart drawn again under the same
        name, a project begun with `project brief` and not yet reviewed, her newer work in
        it. The next command in the folder removed the project's given files (the same bytes
        as the export's, and the record names no project that has no review yet). In a working
        copy it named for deletion her chart, the project's brief and her work, which the copy
        could not see, and said the import had put them there."""
        zip_path, exported = self.rich_export()
        home = self.fresh("Ann-new")
        with mock.patch.object(store, "begin_import", side_effect=Killed()):
            with self.assertRaises(Killed):
                transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
        store._release_lock(home, None)
        self.assertEqual(sorted(set(exported) - set(hashes(home))), [], "every file of the export's is in")
        aside = os.path.join(self.tmp, "aside-list")
        shutil.move(os.path.join(home, JOURNAL), aside)       # an engine that does not know the list
        self.etta(home, "placement", "skip", now=day(13, "12:02:00"))
        self.etta(home, "lesson", "start", "alg_001", now=day(13, "12:05:00"))
        page = self.etta(home, "lesson", "done", "alg_001", "--notes-file",
                         self.put("# Real numbers\n\nAnn's SECOND page, written after the cut.\n"),
                         now=day(13, "12:30:00"))["notes_path"]
        self.etta(home, "chart", "--name", "slope", now=day(13, "12:40:00"),
                  data={"kind": "line", "title": "Slope", "data": [{"points": [[0, 1], [1, 3], [2, 5]]}]})
        self.mastered_for_the_project(home, day(13, "12:45:00"))
        self.etta(home, "project", "brief", self.PID, now=day(13, "12:50:00"))
        model = "projects/%s/model.txt" % self.PID
        with open(os.path.join(home, *model.split("/")), "w", encoding="utf-8") as handle:
            handle.write("Ann's SECOND model, in progress: y = 2x + 1\n")
        shutil.move(aside, os.path.join(home, JOURNAL))
        self.assertNotIn(self.PID, store.load(home).get("projects") or {})
        before = hashes(home)
        newer = [rel for rel in (page, "charts/slope.svg", model) if before[rel] != exported[rel]]
        self.assertEqual(newer, [page, "charts/slope.svg", model], "her own newer files, where the list names one")
        same = [rel for rel in exported if rel not in self.VIEWS and before[rel] == exported[rel]]
        self.assertIn("projects/%s/GIVEN.md" % self.PID, same)
        self.assertIn("projects/%s/given-data.csv" % self.PID, same)
        # In the folder itself.
        real = os.path.join(self.tmp, "Ann-real", "Etta")
        shutil.copytree(home, real)
        out = self.etta(real, "note", now=day(14, "12:00:00"), data={"text": "Likes examples."})
        self.assertEqual(out["removed"], [JOURNAL])
        self.assert_nothing_but_the_list_went(real, before)
        self.assertEqual(out["warnings"], [self.left_note(len(same), same[0]).replace(
            "etta-export-2026-05-10.zip", "etta-export-2026-05-05.zip")])
        self.assertIs(self.etta(real, "doctor", now=day(14, "12:01:00"))["healthy"], True)
        # In a working copy made as the instructions say, which holds none of those files.
        copy = self.copy_without_the_list(home, name="Ann-copy", also=(JOURNAL,))
        out = self.carry_back(copy, home, self.etta(copy, "note", now=day(14, "12:00:00"),
                                                    data={"text": "Likes examples."}))
        self.assertEqual((out["removed"], out.get("warnings")), ([JOURNAL], None))
        self.assert_nothing_but_the_list_went(home, before)

    def test_a_page_the_record_names_is_not_counted_among_what_was_left(self):
        """Second round (test_a_file_the_record_names_or_one_changed_since_is_left_and_said):
        the folder's own page, written where the cut import had put one, was required to be
        left and named in a warning beside the files that were removed. Now nothing is
        removed, and the warning counts only files that are still as the export holds them
        and that the record does not name: here there is none, so nothing is said."""
        source = self.new_home("Paged", learner="Source")
        self.etta(source, "placement", "skip", now=day(3, "12:02:00"))
        self.etta(source, "lesson", "start", "alg_001", now=day(4))
        done = self.etta(source, "lesson", "done", "alg_001", "--notes-file", self.put("# The first learner's page\n"),
                         now=day(4, "12:30:00"))
        page = done["notes_path"]
        _, zip_path = self.export(source)
        for name, notes in (("Own-page", "# My own page\n"), ("Same-page", "# The first learner's page\n")):
            with self.subTest(page=name):
                home = self.new_home(name, now=day(2, "09:00:00"))
                with mock.patch.object(store, "begin_import", side_effect=Killed()):
                    with self.assertRaises(Killed):
                        transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
                store._release_lock(home, None)
                theirs = hashes(home)[page]
                copy = self.copy_without_the_list(home, name=name + "-copy")
                self.carry_back(copy, home, self.etta(copy, "placement", "skip", now=day(4, "11:00:00")))
                self.carry_back(copy, home, self.etta(copy, "lesson", "start", "alg_001", now=day(4)))
                mine = self.carry_back(copy, home, self.etta(copy, "lesson", "done", "alg_001", "--notes-file",
                                                             self.put(notes), now=day(4, "12:30:00")))
                self.assertEqual(mine["notes_path"], page)
                self.assertEqual(hashes(home)[page] == theirs, name == "Same-page")
                before = hashes(home)
                # In a working copy that carries the list and not the lessons, and in the folder.
                bridged = self.copy_without_the_list(home, name=name + "-bridged", also=(JOURNAL,))
                told = self.etta(bridged, "note", now=day(12, "13:40:00"), data={"text": "One."})
                self.assertEqual((told["removed"], told.get("warnings")), ([JOURNAL], None))
                out = self.etta(home, "note", now=day(12, "13:45:00"), data={"text": "Two."})
                self.assertEqual((out["removed"], out.get("warnings")), ([JOURNAL], None))
                self.assert_nothing_but_the_list_went(home, before)

    def test_as_reported_a_failure_at_the_mark_then_another_learners_export(self):
        """The fault: the first learner's files were in the folder, the mark could not be
        written, and the folder still opened as fresh. Another learner's export was then
        applied, and its next export carried the first learner's quiz records as its own."""
        _, other_zip, expected = self.ben()
        mine = self.firsts_own(other_zip)
        self.assertGreater(len(mine), 5)
        home = self.fresh("Target")
        refusal = EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: disk full", "free space")
        with mock.patch.object(store, "begin_import", side_effect=refusal):
            with self.assertRaises(EttaError):
                transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
        self.assertEqual(sorted(set(mine) - set(hashes(home))), [], "the first learner's files are in the folder")
        self.assertIsNone(self.opens(home)[0])
        before = hashes(home)
        dry = transfer.import_bundle(home, other_zip)
        self.assertIs(dry["can_apply"], True)
        # Every file the cut import put here, those included whose names the other export has too.
        self.assertEqual(dry["would_remove"], {"file": "etta-export-2026-05-10.zip", "count": len(self.learner_files),
                                               "paths": self.learner_files[:transfer.WOULD_REMOVE_SHOWN]})
        self.assertEqual(sorted(set(mine) - set(dry["would_remove"]["paths"])), [])
        self.assertEqual(hashes(home), before, "a dry run writes nothing")
        report = self.etta(home, "import", other_zip, "--apply", now=IMPORT_NOW)
        self.assertIs(report["applied"], True)
        self.assertEqual(sorted(set(mine) - set(report["removed"])), [], "each is named as removed")
        self.assertIn(JOURNAL, report["removed"])
        self.assertEqual(sorted(set(report["removed"]) & set(report["dirty"])), [])
        self.assertTrue(any("etta-export-2026-05-10.zip" in text and "were removed" in text
                            for text in report["warnings"]), report.get("warnings"))
        self.assert_only(home, expected, mine)

    def test_killed_before_the_mark_at_any_file_then_another_learners_export(self):
        _, other_zip, expected = self.ben()
        mine = self.firsts_own(other_zip)
        for at_write in range(1, len(self.learner_files) + 1):
            with self.subTest(killed_before_file=at_write):
                home = self.fresh("Early-%d" % at_write)
                self.cut(home, at_write)
                self.assertFalse(os.path.lexists(os.path.join(home, MARK)))
                self.assertIs(transfer.import_zip(home, other_zip, now=moment(IMPORT_NOW))["applied"], True)
                self.assert_only(home, expected, mine)

    def test_with_the_mark_in_another_learner_is_refused_whenever_their_record_began(self):
        """The mark told learners apart by the second their records began, so a learner whose
        record began in the same second as the first one's was let in."""
        for name, began in (("another-time", day(2, "09:00:00")), ("the-same-second", day(3, "12:00:00"))):
            with self.subTest(began=name):
                other, other_zip, _ = self.ben("Ben-" + name, began=began)
                if name == "the-same-second":
                    self.assertEqual(store.load(other)["created_at"], self.whole["created_at"])
                home = self.fresh("Marked-" + name)
                self.cut(home, len(self.learner_files) + 2)
                before = hashes(home)
                dry = transfer.import_bundle(home, other_zip)
                self.assertIs(dry["can_apply"], False)
                self.assertIn("etta-export-2026-05-10.zip", dry["blocked"])
                with self.assertRaises(EttaError) as caught:
                    transfer.import_zip(home, other_zip, now=moment(IMPORT_NOW))
                self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
                self.assertIn("with its own export file", caught.exception.fix)
                self.assertIn("new, empty folder", caught.exception.fix)
                self.assertEqual(hashes(home), before, "nothing was written")
                # The original file still finishes it.
                self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
                self.assert_whole(home)

    def test_a_mark_that_cannot_be_read_lets_no_export_in(self):
        _, other_zip, _ = self.ben()
        home = self.fresh("Torn-mark")
        self.cut(home, len(self.learner_files) + 2)
        with open(os.path.join(home, MARK), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        before = hashes(home)
        for zip_path in (other_zip, self.zip_path):
            with self.assertRaises(EttaError) as caught:
                transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
            self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
            self.assertIn("cannot be read or does not say which export file it was", caught.exception.message)
            self.assertIn("new, empty folder", caught.exception.fix)
        self.assertEqual(hashes(home), before)

    def test_a_list_that_cannot_be_read_or_contradicts_the_mark_lets_no_export_in(self):
        _, other_zip, _ = self.ben()
        for name, at_write, text in (
                ("torn-no-mark", 3, "{ torn"),
                ("no-files-no-mark", 3, json.dumps({"app": "Etta", "kind": "import-journal", "archive": "0" * 64})),
                ("torn-with-mark", len(self.learner_files) + 2, "{ torn"),
                ("another-file-with-mark", len(self.learner_files) + 2,
                 json.dumps({"app": "Etta", "kind": "import-journal", "archive": "0" * 64, "files": []}))):
            with self.subTest(journal=name):
                home = self.fresh("List-" + name)
                self.cut(home, at_write)
                with open(os.path.join(home, JOURNAL), "w", encoding="utf-8") as handle:
                    handle.write(text)
                before = hashes(home)
                for zip_path in (other_zip, self.zip_path):
                    self.assertIs(transfer.import_bundle(home, zip_path)["can_apply"], False)
                    with self.assertRaises(EttaError) as caught:
                        transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
                    self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
                    self.assertIn(JOURNAL, caught.exception.message)
                    self.assertIn("new, empty folder", caught.exception.fix)
                self.assertEqual(hashes(home), before)

    def test_a_file_changed_since_the_cut_import_wrote_it_is_not_removed(self):
        _, other_zip, _ = self.ben()
        home = self.fresh("Changed")
        self.cut(home, len(self.learner_files))
        changed = self.learner_files[0]
        with open(os.path.join(home, *changed.split("/")), "a", encoding="utf-8") as handle:
            handle.write("\nthe learner's own line\n")
        before = hashes(home)
        dry = transfer.import_bundle(home, other_zip)
        self.assertIs(dry["can_apply"], False)
        self.assertIn(changed, dry["blocked"])
        with self.assertRaises(EttaError) as caught:
            transfer.import_zip(home, other_zip, now=moment(IMPORT_NOW))
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertIn("has been changed since", caught.exception.message)
        self.assertIn("move the named file out", caught.exception.fix)
        self.assertEqual(hashes(home), before, "nothing was removed")

    def test_a_file_the_fresh_folder_held_already_is_not_the_imports_to_remove(self):
        _, other_zip, expected = self.ben()
        home = self.fresh("Own")
        shared = self.learner_files[0]
        with zipfile.ZipFile(self.zip_path) as archive:
            data = archive.read(shared)
        os.makedirs(os.path.dirname(os.path.join(home, *shared.split("/"))))
        with open(os.path.join(home, *shared.split("/")), "wb") as handle:
            handle.write(data)                          # the same bytes: no obstacle to the import
        self.cut(home, len(self.learner_files))
        report = transfer.import_zip(home, other_zip, now=moment(IMPORT_NOW))
        self.assertNotIn(shared, report["removed"])
        self.assertEqual(hashes(home), dict(expected, **{shared: data}))

    def test_a_later_export_of_the_same_learner_does_not_keep_a_file_removed_since(self):
        """The reported case: the learner removed a file before a later export; brought in over
        the cut import of the earlier one, the folder kept the file and exported it again."""
        source, _ = self.studied_home("Remover", days=2)
        page = os.path.join(source, "my-page.md")
        with open(page, "w", encoding="utf-8") as handle:
            handle.write("An earlier page.\n")
        _, early_zip = self.export(source, now=day(5, "13:00:00"))
        early = os.path.join(self.tmp, "early.zip")
        shutil.copyfile(early_zip, early)
        os.remove(page)
        self.etta(source, "set", "daily_goal_minutes", "45", now=day(6, "12:00:00"))
        _, later_zip = self.export(source, now=day(6, "13:00:00"))
        clean = self.fresh("Later-clean")
        transfer.import_zip(clean, later_zip, now=moment(IMPORT_NOW))
        with zipfile.ZipFile(early) as archive:
            writes = len(archive.namelist()) - 1
            first_record = 1 + len([n for n in archive.namelist()[1:] if not transfer._is_record_file(n)])

        def cut_early(home, at_write):
            real, calls = store.write_raw, [0]

            def write(*args, **kwargs):
                calls[0] += 1
                if calls[0] == at_write:
                    raise Killed()
                return real(*args, **kwargs)
            with mock.patch.object(store, "write_raw", side_effect=write):
                with self.assertRaises(Killed):
                    transfer.import_zip(home, early, now=moment(IMPORT_NOW))
        # Cut before the folder's own record was touched: the later export goes in cleanly.
        home = self.fresh("Later-early")
        cut_early(home, first_record - 1)               # killed before the last of the learner's files
        self.assertFalse(os.path.lexists(os.path.join(home, MARK)))
        self.assertIn("my-page.md", hashes(home))
        report = transfer.import_zip(home, later_zip, now=moment(IMPORT_NOW))
        self.assertIn("my-page.md", report["removed"])
        self.assertEqual(hashes(home), hashes(clean))
        # Cut after it: only the earlier file finishes there.
        home = self.fresh("Later-marked")
        cut_early(home, writes)
        before = hashes(home)
        with self.assertRaises(EttaError) as caught:
            transfer.import_zip(home, later_zip, now=moment(IMPORT_NOW))
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertIn("another export file (early.zip)", caught.exception.message)
        self.assertEqual(hashes(home), before)
        self.assertIs(transfer.import_zip(home, early, now=moment(IMPORT_NOW))["applied"], True)

    def test_every_refused_write_of_an_import_leaves_a_folder_that_can_go_on(self):
        """Each write the import makes, the list's own included, is refused in turn. The same
        export then finishes there as an import that was never stopped; and another learner's
        export either goes in with nothing of the first learner's, or is refused and changes
        nothing."""
        _, other_zip, expected_other = self.ben()
        mine = self.firsts_own(other_zip)
        clean = self.fresh("Stop-clean")
        transfer.import_zip(clean, self.zip_path, now=moment(IMPORT_NOW))
        expected = hashes(clean)

        def stopped(home, stop):
            reached = []

            def gate(kind, path):
                reached.append("%s %s" % (kind, os.path.relpath(path, home).replace(os.sep, "/")))
                return len(reached) == stop
            real_write, real_append, real_delete = store._write_file_at, store._append_line, store._delete

            def write(path, data, mtime_ns):
                if gate("write", path):
                    raise OSError(28, "No space left on device")
                return real_write(path, data, mtime_ns)

            def append(path, line):
                if gate("append", path):
                    raise OSError(28, "No space left on device")
                return real_append(path, line)

            def delete(folder, rel, state):
                if gate("delete", os.path.join(folder, *rel.split("/"))):
                    raise EttaError("E_WRITE_FAILED", "Could not delete %s in the learner's folder." % rel,
                                    "Check the folder is still connected and writable.")
                return real_delete(folder, rel, state)
            with mock.patch.object(store, "_write_file_at", side_effect=write), \
                    mock.patch.object(store, "_append_line", side_effect=append), \
                    mock.patch.object(store, "_delete", side_effect=delete):
                code, out = etta.run(["--home", home, "--now", IMPORT_NOW, "import", self.zip_path, "--apply"])
            return code, out, reached

        stop, seen, let_in, refused = 0, [], 0, 0
        while True:
            stop += 1
            home, twin = self.fresh("Stop-%d" % stop), self.fresh("Stop-%d-other" % stop)
            code, out, reached = stopped(home, stop)
            if len(reached) < stop:
                break
            stopped(twin, stop)
            where = reached[stop - 1]
            seen.append(where)
            with self.subTest(refused=where, stop=stop):
                if code != 0:
                    self.assertEqual(out.get("code"), "E_WRITE_FAILED", out)
                    self.assertTrue(out.get("fix"))
                    again = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)
                    self.assertIs(again["applied"], True)
                elif MARK in hashes(home):
                    # The last step failed quietly enough to answer: the mark alone is left.
                    self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)
                # A stop at a safety copy may leave it unwritten, as for any other command.
                self.assertEqual([rel for rel in sorted(set(hashes(home)) ^ set(expected))
                                  if not rel.startswith("backups/") and rel != "state.json.bak"], [])
                self.assertIs(self.etta(home, "doctor", now=IMPORT_NOW)["healthy"], True)
                # The same stop, and then the other learner's export.
                before = hashes(twin)
                got, other = etta.run(["--home", twin, "--now", IMPORT_NOW, "import", other_zip, "--apply"])
                if got == 0:
                    let_in += 1
                    self.assert_only(twin, expected_other, mine)
                else:
                    refused += 1
                    self.assertEqual(other.get("code"), "E_HOME_NOT_EMPTY", other)
                    self.assertEqual(hashes(twin), before)
        self.assertEqual(seen[0], "write " + JOURNAL, "the list is the import's first write")
        self.assertIn("delete " + JOURNAL, seen)
        self.assertGreater(let_in, len(self.learner_files))
        self.assertGreater(refused, 3)

    def test_the_working_copy_is_told_to_carry_the_list_and_finishing_there_names_it(self):
        with open(os.path.join(_paths.SKILL_DIR, "references", "storage.md"), encoding="utf-8") as handle:
            step = [line for line in handle if line.startswith("1. Make a working copy")]
        self.assertIn("`%s`" % JOURNAL, step[0])
        _, other_zip, _ = self.ben()
        mine = self.firsts_own(other_zip)
        home = self.fresh("Bridged")
        self.cut(home, len(self.learner_files))
        copy = os.path.join(self.tmp, "copy", "Etta")
        os.makedirs(copy)
        for rel in ("etta.json", "state.json", JOURNAL):
            shutil.copy2(os.path.join(home, rel), os.path.join(copy, rel))
        shutil.copytree(os.path.join(home, "history"), os.path.join(copy, "history"))
        report = self.etta(copy, "import", other_zip, "--apply", now=IMPORT_NOW)
        # The copy never held the first learner's files; they are named all the same, so that
        # the tutor deletes them in the learner's own folder with the rest of `removed`.
        self.assertEqual(sorted(set(mine) - set(report["removed"])), [])
        self.assertIn(JOURNAL, report["removed"])

    # --- C058: a cut folder that was studied in since ---------------------------------------------

    def studied_in_since(self, home):
        """Do what a working copy made without the import's two files, or an engine that did
        not know them, did: study in the cut folder, the files still in it afterward."""
        aside = tempfile.mkdtemp(dir=self.tmp)
        left = [name for name in (MARK, JOURNAL) if os.path.lexists(os.path.join(home, name))]
        for name in left:
            shutil.move(os.path.join(home, name), os.path.join(aside, name))
        self.etta(home, "note", now=day(12, "13:00:00"), data={"text": "Prefers worked examples."})
        for name in left:
            shutil.move(os.path.join(aside, name), os.path.join(home, name))

    def killed_at(self, home, stop, zip_path=None):
        """Run the applied import, killed just before its `stop`th write to the folder (a file
        written, a line appended or a file deleted, counted together; 0 for never). Returns
        the writes it reached, each as "<kind> <path>"."""
        reached = []

        def gate(kind, path):
            reached.append("%s %s" % (kind, os.path.relpath(path, home).replace(os.sep, "/")))
            if len(reached) == stop:
                raise Killed()
        real_write, real_append, real_delete = store._write_file_at, store._append_line, store._delete

        def write(path, data, mtime_ns):
            gate("write", path)
            return real_write(path, data, mtime_ns)

        def append(path, line):
            gate("append", path)
            return real_append(path, line)

        def delete(folder, rel, state):
            gate("delete", os.path.join(folder, *rel.split("/")))
            return real_delete(folder, rel, state)
        with mock.patch.object(store, "_write_file_at", side_effect=write), \
                mock.patch.object(store, "_append_line", side_effect=append), \
                mock.patch.object(store, "_delete", side_effect=delete):
            try:
                transfer.import_zip(home, zip_path or self.zip_path, now=moment(IMPORT_NOW))
            except Killed:
                pass
        store._release_lock(home, None)     # a killed process leaves no one to release it
        return reached

    def history_types(self, home):
        return [event["type"] for path in store.history_paths(home) for event in store.events_in(path)]

    def test_a_cut_after_the_imports_own_curriculum_upgrade_is_finished_as_before(self):
        """C058, second round: an engine whose curriculum is later than the export's saves a
        "curriculum_upgrade" event ahead of the import's own, so the import's own event is the
        second change after the export's last. An import cut at one of its last writes was then
        refused when it was run again, and told that the folder had been used since."""
        later = constants.CURRICULUM_VERSION + 1
        with mock.patch.object(constants, "CURRICULUM_VERSION", later):
            control = self.fresh("Later-control")
            writes = self.killed_at(control, 0)
            self.assertEqual(self.history_types(control)[-2:], ["curriculum_upgrade", "import"])
            marked = 0
            for stop in range(len(writes) - 8, len(writes) + 1):
                with self.subTest(killed_before=writes[stop - 1]):
                    home = self.fresh("Later-%d" % stop)
                    self.killed_at(home, stop)
                    marked += os.path.lexists(os.path.join(home, MARK))
                    self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
                    state = store.load(home)
                    self.assertEqual(state["seq"], self.whole["seq"] + 2)
                    self.assertEqual(state["curriculum"]["version"], later)
                    self.assertEqual(self.history_types(home)[-2:], ["curriculum_upgrade", "import"])
            self.assertEqual(marked, 9, "every one of these stops left the mark")
            # Study after those two events is still study.
            home = self.fresh("Later-studied")
            self.killed_at(home, len(writes))
            self.studied_in_since(home)
            dry = transfer.import_bundle(home, self.zip_path)
            self.assertIn("1 change that the export does not hold", dry["blocked"])

    def test_a_cut_folder_studied_in_since_is_not_imported_over(self):
        """C058: the retry of a cut import removed the folder's record and wrote the export's
        again, and with it erased whatever had been studied there since the cut."""
        home = self.fresh("Studied")
        self.cut(home, self.total)                      # every file but the marker, which a load restores
        self.studied_in_since(home)
        before = hashes(home)
        dry = transfer.import_bundle(home, self.zip_path)
        self.assertIs(dry["can_apply"], False)
        self.assertIn("has been used since the import of etta-export-2026-05-10.zip", dry["blocked"])
        self.assertIn("1 change that the export does not hold", dry["blocked"])
        refused = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["code"], "E_HOME_NOT_EMPTY")
        for words in ("To keep that work", MARK, JOURNAL, "doctor", "new, empty folder", "Nothing was changed"):
            self.assertIn(words, refused["fix"])
        self.assertEqual(hashes(home), before)
        # What the fix says to do keeps the work.
        os.remove(os.path.join(home, MARK))
        os.remove(os.path.join(home, JOURNAL))
        self.assertIs(self.etta(home, "doctor", now=day(12, "13:10:00"))["healthy"], True)
        state = store.load(home)
        self.assertEqual(state["learner"]["notes"][0]["text"], "Prefers worked examples.")
        self.assertEqual(state["xp"], self.whole["xp"])

    KEEP = ("To keep that work, do not import here: delete the files .etta-importing and .etta-import-journal "
            "from this folder, then run doctor there, and rebuild --apply if doctor asks for it. If doctor then "
            "counts history_missing, the folder lacks history from before the import was cut and its exports say "
            "they are incomplete: the export file (a zip) still holds that history, so keep it, and the folder is "
            "whole again once it holds every line of the files under history/ in that file. Copy in each file "
            "the folder lacks; where both hold a file of the same day, never replace the folder's: add the "
            "export's lines that it lacks above its own. To give that work up instead, run init on a new, empty "
            "folder and import the file there. Nothing was changed.")

    def test_the_advice_to_keep_the_work_says_what_the_folder_then_lacks_and_how_it_is_made_whole(self):
        """C058, second round. Cut before the export's history was all written, the folder that
        is kept lacks that history for good: `doctor` counts it, `rebuild --apply` has nothing
        to do, and every export says it is incomplete. The advice said none of it. The export
        file still holds the history, and its files put where the folder lacks them make the
        folder whole."""
        home = self.fresh("Kept")
        self.cut(home, len(self.learner_files) + 4)     # the state, its copy and one day of the history are in
        self.studied_in_since(home)
        refused = self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW, code=2)
        # C058, third round: the second round required "...and the folder is whole again once the
        # files under history/ that it lacks are copied in from that file." That is not enough
        # where the folder holds a file of the same day with other lines (the next test).
        self.assertEqual(refused["fix"], self.KEEP)
        os.remove(os.path.join(home, MARK))
        os.remove(os.path.join(home, JOURNAL))
        doctor = self.etta(home, "doctor", now=day(12, "13:10:00"))
        self.assertIs(doctor["healthy"], True)
        self.assertGreater(doctor["home"]["history_missing"], 5)
        self.assertIs(self.etta(home, "rebuild", "--apply", now=day(12, "13:11:00"))["applied"], False)
        out, _ = self.export(home, now=day(12, "13:12:00"))
        self.assertEqual((out["complete"], sorted(self.missing(out))), (False, ["history_events"]))
        # What the advice says makes it whole.
        with zipfile.ZipFile(self.zip_path) as archive:
            for name in archive.namelist():
                target = os.path.join(home, *name.split("/"))
                if name.startswith("history/") and not os.path.lexists(target):
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as handle:
                        handle.write(archive.read(name))
        doctor = self.etta(home, "doctor", now=day(12, "13:20:00"))
        self.assertIs(doctor["healthy"], True)
        self.assertNotIn("history_missing", doctor["home"])
        self.assertIs(self.etta(home, "export", now=day(12, "13:21:00"))["complete"], True)
        self.assertIs(self.etta(home, "rebuild", now=day(12, "13:22:00"))["identical"], True)
        state = store.load(home)
        self.assertEqual(state["learner"]["notes"][0]["text"], "Prefers worked examples.")
        self.assertEqual(state["xp"], self.whole["xp"])

    def test_the_advice_followed_makes_the_folder_whole_when_the_study_fell_on_a_day_the_export_holds(self):
        """C058, third round. Export, import and study on one day: the import was cut before
        that day of the export's history was written, and the study then wrote a file of the
        same name. The advice said to copy in the history files the folder lacks, and it
        lacked none by name, so the folder stayed short for good; a tutor who copied the
        export's file over the folder's lost the line of the study. Both files' lines belong
        in the one file."""
        source, _ = self.studied_home("Same-day", days=3)
        self.etta(source, "note", now=day(12, "09:00:00"), data={"text": "Before the export."})
        _, zip_path = self.export(source, now=day(12, "10:00:00"))
        whole = store.load(source)
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()[1:]
        record_files = sorted((name for name in names if transfer._is_record_file(name)), key=transfer._record_order)
        last_day = "history/2026-05/2026-05-12.jsonl"
        self.assertEqual([name for name in record_files if name.startswith("history/")][-1], last_day)
        home = self.fresh("Same-day-kept")
        self.cut(home, len(names) - len(record_files) + record_files.index(last_day) + 1, zip_path)
        self.assertNotIn(last_day, hashes(home), "cut just before the last day of the history was written")
        self.studied_in_since(home)                     # a note that afternoon: the day's file, written anew
        study = hashes(home)[last_day]
        refused = self.etta(home, "import", zip_path, "--apply", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["fix"], self.KEEP)
        os.remove(os.path.join(home, MARK))
        os.remove(os.path.join(home, JOURNAL))
        doctor = self.etta(home, "doctor", now=day(12, "13:10:00"))
        self.assertEqual((doctor["healthy"], doctor["home"]["history_missing"]), (True, 1))
        self.assertIs(self.etta(home, "export", now=day(12, "13:12:00"))["complete"], False)
        # The advice, followed to the letter.
        with zipfile.ZipFile(zip_path) as archive:
            for name in archive.namelist():
                target = os.path.join(home, *name.split("/"))
                if not name.startswith("history/"):
                    continue
                if not os.path.lexists(target):
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as handle:
                        handle.write(archive.read(name))
                    continue
                with open(target, "rb") as handle:
                    own = handle.read()
                lacking = [line for line in archive.read(name).split(b"\n")
                           if line.strip() and line not in own.split(b"\n")]
                if lacking:
                    self.assertEqual(name, last_day)
                    with open(target, "wb") as handle:
                        handle.write(b"\n".join(lacking) + b"\n" + own)
        self.assertIn(study, hashes(home)[last_day], "the line of the study is kept")
        doctor = self.etta(home, "doctor", now=day(12, "13:20:00"))
        self.assertIs(doctor["healthy"], True)
        self.assertNotIn("history_missing", doctor["home"])
        self.assertIs(self.etta(home, "export", now=day(12, "13:21:00"))["complete"], True)
        self.assertIs(self.etta(home, "rebuild", now=day(12, "13:22:00"))["identical"], True)
        state = store.load(home)
        self.assertEqual(sorted(note["text"] for note in state["learner"]["notes"]),
                         ["Before the export.", "Prefers worked examples."])
        self.assertEqual(state["xp"], whole["xp"])
        with open(os.path.join(_paths.SKILL_DIR, "references", "storage.md"), encoding="utf-8") as handle:
            self.assertIn("a day file both hold is never replaced: it gains the export's lines that it lacks",
                          handle.read())

    def test_a_cut_folder_that_holds_only_its_own_fresh_history_is_finished_as_before(self):
        """The control for C058: killed between the mark and the removal of the fresh folder's
        own record, the folder holds a history the export does not, and it is no study."""
        home = self.fresh("Window")
        self.etta(home, "set", "daily_goal_minutes", "45", now=IMPORT_NOW)      # its own history is longer
        with mock.patch.object(store, "remove_raw", side_effect=Killed()):
            with self.assertRaises(Killed):
                transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))
        store._release_lock(home, None)
        self.assertTrue(os.path.lexists(os.path.join(home, MARK)))
        self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
        self.assert_whole(home)

    def test_an_export_whose_history_holds_one_number_twice_can_be_finished_after_a_cut(self):
        """C058, second round: two commands saved at once leave two history lines with one
        number (`doctor`: duplicate_seqs). Such an export is complete and imports. Cut and run
        again, it was compared one line per number, so its own second line counted as study
        done since, and the import could not be finished."""
        source, _ = self.studied_home("Twice", days=3)
        path = store.history_paths(source)[-1]
        with open(path, encoding="utf-8") as handle:
            twin = json.loads(handle.read().splitlines()[-1])
        twin["at"], twin["origin"] = day(5, "12:07:01"), twin["origin"] + "x"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(twin, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.assertEqual(self.etta(source, "doctor", now=day(10, "13:00:00"))["home"]["duplicate_seqs"], [twin["seq"]])
        out, zip_path = self.export(source)
        self.assertIs(out["complete"], True)
        for name, target in (("event", "commit"), ("mark", "end_import")):
            with self.subTest(killed_before=target):
                home = self.fresh("Twice-" + name)
                with mock.patch.object(store, target, side_effect=Killed()):
                    with self.assertRaises(Killed):
                        transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
                store._release_lock(home, None)
                self.assertTrue(os.path.lexists(os.path.join(home, MARK)))
                self.assertIs(transfer.import_bundle(home, zip_path)["can_apply"], True)
                self.assertIs(transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))["applied"], True)
                self.assertEqual(hashes(home)[os.path.relpath(path, source).replace(os.sep, "/")],
                                 hashes(source)[os.path.relpath(path, source).replace(os.sep, "/")])
        # A line with a number the export holds, and not a line of the export, is still study.
        home = self.fresh("Twice-studied")
        with mock.patch.object(store, "end_import", side_effect=Killed()):
            with self.assertRaises(Killed):
                transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
        store._release_lock(home, None)
        other = dict(twin, at=day(5, "12:07:02"), origin=twin["origin"] + "y")
        with open(os.path.join(home, os.path.relpath(path, source)), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(other, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.assertIn("1 change that the export does not hold", transfer.import_bundle(home, zip_path)["blocked"])

    def test_an_export_whose_history_holds_a_line_separator_in_a_text_can_be_finished_after_a_cut(self):
        """C058, third round: `set goal` and `set name` keep a U+2028 the learner pasted, raw,
        in their history line. The folder's history is split on the newline alone
        (store.line_events), but the import read the export's by str.splitlines, which splits
        at that character too: the export's own line was never found among the export's
        lines, so a cut import of such an export could not be finished, and was told the
        folder "has been used since"."""
        source, _ = self.studied_home("Pasted", days=2)
        self.etta(source, "set", "goal", now=day(5, "12:00:00"),
                  data="Pass the entrance exam\u2028and understand orbits")
        self.etta(source, "set", "name", now=day(5, "12:01:00"), data="Ann\u2029Lee")
        history = b"".join(data for rel, data in sorted(hashes(source).items()) if rel.startswith("history/"))
        self.assertIn("\u2028".encode("utf-8"), history, "kept raw in the history line")
        self.assertIn("\u2029".encode("utf-8"), history)
        out, zip_path = self.export(source)
        self.assertIs(out["complete"], True)
        for name, target in (("event", "commit"), ("mark", "end_import")):
            with self.subTest(killed_before=target):
                home = self.fresh("Pasted-" + name)
                with mock.patch.object(store, target, side_effect=Killed()):
                    with self.assertRaises(Killed):
                        transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
                store._release_lock(home, None)
                self.assertTrue(os.path.lexists(os.path.join(home, MARK)))
                dry = transfer.import_bundle(home, zip_path)
                self.assertEqual((dry["can_apply"], dry.get("blocked")), (True, None))
                self.assertIs(self.etta(home, "import", zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
                self.assertEqual(store.load(home)["learner"]["goal"], "Pass the entrance exam\u2028and understand orbits")
        # A line the export does not hold is still study, whatever characters it carries.
        home = self.fresh("Pasted-studied")
        with mock.patch.object(store, "end_import", side_effect=Killed()):
            with self.assertRaises(Killed):
                transfer.import_zip(home, zip_path, now=moment(IMPORT_NOW))
        store._release_lock(home, None)
        self.studied_in_since(home)
        self.assertIn("1 change that the export does not hold", transfer.import_bundle(home, zip_path)["blocked"])

    def test_a_closing_save_the_folder_refuses_is_told_as_an_import_that_did_not_finish(self):
        """C417 meets the import (second round). The import's own event was in the history and
        its state could not be written: the error said the change was saved and to run
        `status`, with no "saved" in the reply, and `status` was then refused, because the
        mark was still in the folder. What works is the import run again."""
        home = self.fresh("Closing")
        real = store._write_file

        def write(path, data):
            if os.path.basename(path) == store.STATE_FILE:
                raise OSError(5, "Input/output error")
            return real(path, data)
        with mock.patch.object(store, "_write_file", side_effect=write):
            code, out = etta.run(["--home", home, "--now", IMPORT_NOW, "import", self.zip_path, "--apply"])
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertEqual(sorted(out), ["code", "fix", "message", "ok"], "nothing says saved")
        self.assertEqual(out["message"], (
            "The import of etta-export-2026-05-10.zip did not finish: its files are in the folder, but its last "
            "step failed (state.json could not be written: [Errno 5] Input/output error)."))
        self.assertEqual(out["fix"], (
            "No command opens this folder until the import is finished. Check the folder is still connected and "
            "has room, then run the import again in this folder with the same file (import <file> --apply): it "
            "starts over and finishes. Or run init on a new, empty folder and import the file there. The export "
            "file itself is unchanged."))
        self.assertEqual(self.etta(home, "status", now=IMPORT_NOW, code=2)["code"], "E_IMPORT_UNFINISHED")
        self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
        self.assert_whole(home)
        # The same when the list or the mark cannot be removed, the import's event being saved.
        for target in ("end_import_journal", "end_import"):
            with self.subTest(refused=target):
                home = self.fresh("Closing-" + target)
                refusal = EttaError("E_WRITE_FAILED", "Could not delete a file in the learner's folder.",
                                    "Check the folder is still connected and writable.")
                with mock.patch.object(store, target, side_effect=refusal):
                    code, out = etta.run(["--home", home, "--now", IMPORT_NOW, "import", self.zip_path, "--apply"])
                self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
                self.assertIn("did not finish", out["message"])
                self.assertIn("Could not delete a file in the learner's folder", out["message"])
                self.assertIn("run the import again in this folder with the same file", out["fix"])
                self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=IMPORT_NOW)["applied"], True)
                self.assert_whole(home)

    def open_root(self, root, code=0):
        got, out = etta.run(["--now", IMPORT_NOW, "open", "--root", root])
        self.assertEqual(got, code, out)
        return out

    def test_open_and_init_name_the_unfinished_import_wherever_it_was_cut(self):
        """C065: cut after the folder's own record was removed and before the exported state
        was written, the folder has no marker and no state, so `open --root` reported no record
        and suggested starting one, and `init` there was refused without a word of the import."""
        first_record_file = len(self.learner_files) + 1
        for name, at_write in (("own-removed", first_record_file), ("state-in", first_record_file + 1),
                               ("last-file", self.total)):
            with self.subTest(cut=name):
                home = self.fresh("Open-" + name)
                self.cut(home, at_write)
                self.assertTrue(os.path.lexists(os.path.join(home, MARK)))
                found = self.open_root(os.path.dirname(home), code=2)
                self.assertEqual(found["code"], "E_IMPORT_UNFINISHED")
                self.assertIn("Run the import again in this folder", found["fix"])
                refused = self.etta(home, "init", now=IMPORT_NOW, code=2)
                self.assertEqual(refused["code"], "E_IMPORT_UNFINISHED")
                self.assertIs(transfer.import_zip(home, self.zip_path, now=moment(IMPORT_NOW))["applied"], True)
                self.assert_whole(home)

    def test_a_cut_before_the_mark_is_still_found_as_the_fresh_folder_it_is(self):
        home = self.fresh("Open-early")
        self.cut(home, 1)
        found = self.open_root(os.path.dirname(home))
        self.assertEqual((found["found"], found["first_run"]), (1, True))

    def test_open_says_that_an_import_was_cut_short_in_a_fresh_folder_before_setup_starts(self):
        """Second round: the instructions said `open` answers E_IMPORT_UNFINISHED in a folder
        whose import stopped before the mark. It answers as for any fresh folder, with one
        warning. C062, third round: the second round required that warning to say that the
        same file goes on where it stopped and that the next command that changes the folder
        removes the files the import left; neither was true in every folder. Now it says what
        the refusal of the first command of a setup would say (the tests of each case hold
        `open` to the same words: assert_nothing_changes_until_an_import)."""
        home = self.fresh("Open-told")
        self.cut(home, len(self.learner_files))
        before = hashes(home)
        for found in (self.open_root(os.path.dirname(home)), self.etta(home, "open", now=IMPORT_NOW)):
            self.assertIs(found["first_run"], True)
            self.assertEqual(found["warnings"], [" ".join(self.GOES_ON)])
        self.assertEqual(hashes(home), before, "`open` removes nothing")
        refused = self.etta(home, "set", "daily_goal_minutes", "45", now=IMPORT_NOW, code=2)
        self.assertEqual(refused["message"] + " " + refused["fix"], " ".join(self.GOES_ON) + " Nothing was changed.")
        # A folder that holds progress is not asked to finish an import: none can finish there.
        went_on, _ = self.went_on("Open-went-on")
        self.assertNotIn("warnings", self.etta(went_on, "open", now=day(12, "13:05:00")))
        self.assertIn(JOURNAL, hashes(went_on), "`open` leaves the list for the next command that changes the folder")
        # With the mark in, `open` is refused like every command.
        marked = self.fresh("Open-marked")
        self.cut(marked, self.total)
        self.assertEqual(self.etta(marked, "open", now=IMPORT_NOW, code=2)["code"], "E_IMPORT_UNFINISHED")

    def test_the_instructions_say_what_open_answers_with_the_mark_and_without_it(self):
        with open(os.path.join(_paths.SKILL_DIR, "references", "storage.md"), encoding="utf-8") as handle:
            text = [line for line in handle if line.startswith("`ETTA import <file>` is a dry run")][0]
        with_mark, without = text.split("Where the import stopped before it replaced the folder's record", 1)
        self.assertIn("refuses every command with `E_IMPORT_UNFINISHED`, `open` included", with_mark)
        # C062, third round: the second round required that this part not name the refusal at
        # all and say "`open` answers as for any folder". A fresh folder is refused again.
        self.assertIn("the folder still opens", without)
        self.assertIn("every command that would change it, except `import`, is refused with `E_IMPORT_UNFINISHED`, "
                      "and `open` answers with a warning that says the same", without)
        self.assertIn("Outside `import` the engine deletes none of those files", without)
        self.assertIn("the next command that changes the folder removes only the list", without)
        self.assertIn("its exports carry them", without)

    def test_an_abandoned_cut_folder_beside_a_good_record_does_not_become_a_second_choice(self):
        # The learner followed the advice to import into a new folder; the cut folder is still there.
        root = os.path.join(self.tmp, "Both")
        cut = os.path.join(root, "Old", "Etta")
        self.etta(cut, "init", now=IMPORT_NOW)
        self.cut(cut, len(self.learner_files) + 1)
        shutil.move(cut, os.path.join(root, "Abandoned"))
        good = os.path.join(root, "Etta")
        self.etta(good, "init", now=IMPORT_NOW)
        transfer.import_zip(good, self.zip_path, now=moment(IMPORT_NOW))
        found = self.open_root(root)
        self.assertEqual(found["found"], 1)
        self.assertEqual(found["learner"]["name"], "Source")
        self.assertEqual([entry["home"] for entry in store.discover([root])], [good])
        # With no record there at all, the cut folder is what is found.
        only = store.discover([os.path.join(root, "Abandoned")])
        self.assertEqual(only, [{"home": os.path.join(root, "Abandoned"), "learner": None, "last_active": None,
                                 "schema_version": None, "import_unfinished": True}])

    def test_the_search_with_no_folder_named_finds_a_cut_folder_too(self):
        home = self.fresh("Search")
        self.cut(home, len(self.learner_files) + 1)
        found = store.find_homes(environ={}, cwd=os.path.dirname(home), user_home=os.path.join(self.tmp, "nobody"))
        self.assertEqual([(entry["home"], entry.get("import_unfinished")) for entry in found["homes"]],
                         [(home, True)])

    def test_the_mark_is_never_carried_and_a_note_that_cannot_be_read_still_counts(self):
        self.assertEqual(partkeys.why_not_carried(MARK), partkeys.REASON_TEMPORARY)
        home = self.fresh("Torn")
        self.assertIsNone(store.unfinished_import(home))
        with open(os.path.join(home, MARK), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        self.assertEqual(store.unfinished_import(home), {})
        with self.assertRaises(EttaError) as caught:
            store.load(home)
        self.assertEqual(caught.exception.code, "E_IMPORT_UNFINISHED")
        self.assertIn("An import into this folder was cut short", caught.exception.message)
        store.end_import(home)
        self.assertEqual(store.load(home)["seq"], 0)


# --- an export that lacks a quiz record the history names ---------------------------------------

class ExportNamesEveryRecordedQuiz(Case):

    def setUp(self):
        super().setUp()
        self.home, self.ids = self.studied_home(days=8)

    def test_as_reported_an_older_quiz_record_that_has_gone_is_named(self):
        """The fault: with the second day's quiz record gone, the export still said complete
        (the concept's row names only its newest quizzes) and replaced that day's whole export."""
        first, first_path = self.export(self.home)
        self.assertEqual((first["complete"], first["carried"]["quiz_records"], first["path"]),
                         (True, 8, "exports/etta-export-2026-05-10.zip"))
        whole_bytes = hashes(self.home)[first["path"]]
        os.remove(self.quiz_file(self.home, self.ids[1]))

        second, second_path = self.export(self.home, now=day(10, "14:00:00"))
        self.assertIs(second["complete"], False)
        self.assertEqual(self.missing(second), {"quiz_records": 1})
        self.assertEqual(second["carried"]["quiz_records"], 7)
        self.assertIn("This folder lacks 1 quiz record of your record", second["say"])
        self.assertIn("but not all of it", second["say"])
        self.assertTrue(any("lacks 1 quiz record(s)" in text for text in second["warnings"]))
        # And the whole export made earlier that day is still there, untouched.
        self.assertEqual(second["path"], "exports/etta-export-2026-05-10-incomplete.zip")
        self.assertEqual(second["dirty"], [second["path"]])
        self.assertEqual(second["kept_complete"], first["path"])
        self.assertIn("The complete export made earlier today, etta-export-2026-05-10.zip, is still there",
                      second["say"])
        self.assertEqual(hashes(self.home)[first["path"]], whole_bytes)
        self.assertIs(transfer.check_zip(second_path)["complete"], False)
        self.assertIs(transfer.check_zip(first_path)["complete"], True)

    def test_a_failed_test_out_that_was_recorded_is_asked_for_too(self):
        state = store.load(self.home)
        state["xp"]["total"] += 1                 # any change, so that the event is saved
        failed = "q-20260511-090000-alg_002"
        store.commit(self.home, state, "testout_failed", {"quiz_id": failed}, moment(day(11)))
        self.assertEqual(transfer._recorded_quizzes(self.home), set(self.ids) | {failed})
        self.assertEqual(self.missing(self.export(self.home, now=day(11, "13:00:00"))[0]), {"quiz_records": 1})
        store.save_quiz_record(self.home, whole_record(failed, "testout"))
        self.assertEqual(self.missing(self.export(self.home, now=day(11, "14:00:00"))[0]), {})

    def test_only_events_that_record_a_quiz_are_counted(self):
        state = store.load(self.home)
        for seq, (kind, payload) in enumerate((
                ("quiz_new", {"quiz_id": "q-20260511-090000-alg_002", "kind": "standard"}),
                ("quiz_submit", {"quiz_id": "q-20260511-090000-alg_002"}),
                ("quiz_discard", {"quiz_id": "q-20260511-090000-alg_002"}),
                ("quiz_record", {"quiz_id": "not a quiz id"}),
                ("quiz_record", {"quiz_id": None}),
                ("quiz_record", None))):
            state["xp"]["total"] += 1
            store.commit(self.home, state, kind, payload, moment(day(11, "09:%02d:00" % seq)))
        out, _ = self.export(self.home, now=day(11, "13:00:00"))
        self.assertEqual((out["complete"], self.missing(out)), (True, {}))

    def test_a_folder_that_holds_everything_stays_complete(self):
        out, _ = self.export(self.home)
        self.assertEqual((out["complete"], self.missing(out), out["carried"]["quiz_records"]), (True, {}, 8))
        self.assertNotIn("kept_complete", out)
        self.assertNotIn("warnings", out)
        self.assertTrue(out["say"].startswith("Your whole Etta record is saved in etta-export-2026-05-10.zip"))

    def test_the_newest_quiz_record_is_noticed_as_before(self):
        os.remove(self.quiz_file(self.home, self.ids[-1]))
        out, _ = self.export(self.home)
        self.assertEqual((out["complete"], self.missing(out)), (False, {"quiz_records": 1}))
        # C414: this test once required the usual name here ("no whole export to keep: the usual
        # name"). A working copy does not show the whole export in the learner's own folder, and
        # the file copied there replaced it, so an incomplete export has a name of its own always.
        self.assertEqual(out["path"], "exports/etta-export-2026-05-10-incomplete.zip")
        self.assertNotIn("kept_complete", out)

    def test_a_working_copy_is_asked_for_no_more_than_before(self):
        """The working copy the tutor makes holds the marker, the state and the newest day of the
        history. Its export was already incomplete, and it still counts the same quiz records:
        those the concept rows name. Days of history it does not hold ask for nothing."""
        copy = os.path.join(self.tmp, "sandbox", "Etta")
        newest = "history/2026-05/2026-05-10.jsonl"
        for rel in ("etta.json", "state.json", newest):
            os.makedirs(os.path.dirname(os.path.join(copy, rel)), exist_ok=True)
            shutil.copyfile(os.path.join(self.home, rel), os.path.join(copy, rel))
        state = store.load(copy)
        named_by_rows = transfer._quizzes_referred_to(state)
        self.assertLess(len(named_by_rows), len(self.ids), "the rows name only the newest quizzes")
        out, _ = self.export(copy)
        self.assertIs(out["complete"], False)
        self.assertEqual(self.missing(out)["quiz_records"], len(named_by_rows))
        self.assertGreater(self.missing(out)["history_events"], 0)

    def test_a_working_copy_with_the_whole_history_names_every_quiz_until_the_records_are_copied_in(self):
        copy = os.path.join(self.tmp, "sandbox", "Etta")
        os.makedirs(copy)
        for rel in ("etta.json", "state.json"):
            shutil.copyfile(os.path.join(self.home, rel), os.path.join(copy, rel))
        shutil.copytree(os.path.join(self.home, "history"), os.path.join(copy, "history"))
        out, _ = self.export(copy)
        self.assertEqual((out["complete"], self.missing(out)), (False, {"quiz_records": 8}))
        # C414: this test once required "copy the learner's quizzes/ and history/ folders into
        # it" here. Those two folders do not make a copy whole (the lesson pages and the project
        # files are not in them), so the warning asks for the whole folder.
        self.assertIn("an export meant as a backup needs the learner's whole Etta folder: copy all of it in "
                      "(everything but .etta-sync/) and export again", out["warnings"][0])
        self.assertIn("Never copy an export over an export that is already in the learner's exports folder.",
                      out["warnings"][0])
        self.assertEqual(out["path"], "exports/etta-export-2026-05-10-incomplete.zip")
        shutil.copytree(os.path.join(self.home, "quizzes"), os.path.join(copy, "quizzes"))
        again, _ = self.export(copy, now=day(10, "14:00:00"))
        self.assertEqual((again["complete"], self.missing(again)), (True, {}))
        self.assertEqual(again["path"], "exports/etta-export-2026-05-10.zip")

    def test_a_part_this_folder_does_not_hold_is_named_as_not_held_not_as_lacking(self):
        os.makedirs(os.path.join(self.home, ".etta-sync"))
        with open(os.path.join(self.home, ".etta-sync", syncids.BASE_FILE), "w", encoding="utf-8") as handle:
            json.dump({syncids.BASE_NOT_HELD: ["quiz-2026-05-1"]}, handle)      # May 1 to 7
        os.remove(self.quiz_file(self.home, self.ids[1]))                       # recorded on May 4
        out, _ = self.export(self.home)
        self.assertIs(out["complete"], False)
        self.assertEqual(self.missing(out), {})
        self.assertEqual([item["key"] for item in out["left_out"] if "key" in item], ["quiz-2026-05-1"])

    def test_which_export_of_a_day_is_written_over(self):
        gone = self.quiz_file(self.home, self.ids[1])
        kept = os.path.join(self.tmp, "kept.json")
        shutil.move(gone, kept)
        usual, short = "exports/etta-export-2026-05-10.zip", "exports/etta-export-2026-05-10-incomplete.zip"
        # C414: this test once required that, with no whole export yet, an incomplete one takes
        # the usual name and a later one replaces it, and that a whole export then replaces the
        # incomplete one. An incomplete export never has the usual name now: each is written
        # over the last incomplete one, and no file is under the usual name until a whole export.
        for clock in ("13:00:00", "13:10:00"):
            out, _ = self.export(self.home, now=day(10, clock))
            self.assertEqual((out["path"], out["complete"]), (short, False))
            self.assertNotIn("kept_complete", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, *usual.split("/"))))
        # A whole export takes the usual name, and a later whole one replaces it.
        shutil.move(kept, gone)
        for clock in ("13:20:00", "13:30:00"):
            out, _ = self.export(self.home, now=day(10, clock))
            self.assertEqual((out["path"], out["complete"]), (usual, True))
        self.assertEqual(self.manifest(short)["exported_at"], day(10, "13:10:00"), "and leaves the other")
        # From then on an incomplete export of that day is written beside it, each over the last.
        shutil.move(gone, kept)
        for clock in ("13:40:00", "13:50:00"):
            out, _ = self.export(self.home, now=day(10, clock))
            self.assertEqual((out["path"], out["complete"], out["kept_complete"]), (short, False, usual))
        self.assertIs(self.manifest(usual)["complete"], True)
        self.assertEqual(self.manifest(short)["exported_at"], day(10, "13:50:00"))
        # C414: this test once required the usual name on the next day, which has no whole export
        # of its own. The incomplete export of that day has its own name too.
        self.assertEqual(self.export(self.home, now=day(11, "13:00:00"))[0]["path"],
                         "exports/etta-export-2026-05-11-incomplete.zip")

    def test_the_monthly_offer_still_finds_the_whole_export(self):
        self.export(self.home)
        os.remove(self.quiz_file(self.home, self.ids[1]))
        self.export(self.home, now=day(10, "14:00:00"))
        found = synccmds.last_whole_export(self.home, now=moment(day(10, "15:00:00")))
        self.assertEqual((found["path"], found["exported_at"]),
                         ("exports/etta-export-2026-05-10.zip", day(10, "13:00:00")))

    def test_a_file_under_the_exports_name_that_is_no_export_is_written_over_as_before(self):
        os.makedirs(os.path.join(self.home, "exports"))
        usual = os.path.join(self.home, "exports", "etta-export-2026-05-10.zip")
        with open(usual, "wb") as handle:
            handle.write(b"PK not an export")
        # C414: this test once required an incomplete export to be written over such a file. An
        # incomplete export no longer takes the usual name, so it leaves the file and does not
        # call it a complete export that was kept; a whole export is written over it as before.
        gone = self.quiz_file(self.home, self.ids[1])
        kept = os.path.join(self.tmp, "kept.json")
        shutil.move(gone, kept)
        out, _ = self.export(self.home)
        self.assertEqual(out["path"], "exports/etta-export-2026-05-10-incomplete.zip")
        self.assertNotIn("kept_complete", out)
        with open(usual, "rb") as handle:
            self.assertEqual(handle.read(), b"PK not an export")
        shutil.move(kept, gone)
        out, _ = self.export(self.home, now=day(10, "13:10:00"))
        self.assertEqual((out["path"], out["complete"]), ("exports/etta-export-2026-05-10.zip", True))
        self.assertIs(self.manifest("exports/etta-export-2026-05-10.zip")["complete"], True)

    def test_a_copy_kept_under_another_name_is_not_renamed(self):
        os.remove(self.quiz_file(self.home, self.ids[1]))
        for _ in range(2):
            out = transfer.export_zip(self.home, "exports/etta-before-link-2026-05-10.zip", now=moment(day(10)))
            self.assertEqual((out["path"], out["complete"]), ("exports/etta-before-link-2026-05-10.zip", False))

    def manifest(self, rel):
        with zipfile.ZipFile(os.path.join(self.home, *rel.split("/"))) as archive:
            return json.loads(archive.read(archive.namelist()[0]).decode("utf-8"))


# --- an export that lacks a lesson page or a project's feedback ----------------------------------

class TheExportOfAWorkingCopy(Case):
    """C414: an export said "Your whole Etta record is saved" of a working copy made as
    references/storage.md lists it, which holds no lesson page and no project file, and of the
    same copy once quizzes/ and history/ were copied in, as the warning advised. Copied back as
    `dirty`, it took the place of the whole export the learner had made that day.

    From 1.16 the record names the lesson pages it has saved (the concept row's "notes") and
    the feedback and evaluation files of its project reviews (each project's journal, and the
    folder's own history), and an export that lacks one says so and names it. An export that
    is not complete has a name of its own, which no complete export ever has."""

    PID = "alg_proj_01"
    NOTES = "Synthetic notes: every real number is rational or irrational.\n"
    PAGE = "lessons/algebra/alg_001-real-number-system.md"
    RESULT = {"score": 82, "summary": "Careful model and fit.", "strengths": ["Reasonable assumptions."]}
    FEEDBACK = "projects/alg_proj_01/feedback-2026-05-03.md"
    EVALUATION = "projects/alg_proj_01/evaluation-2026-05-03.json"
    USUAL = "exports/etta-export-2026-05-03.zip"
    SHORT = "exports/etta-export-2026-05-03-incomplete.zip"

    def learner(self, name="Learner", project=False):
        """A learner whose whole history is one day, May 3: a lesson finished with its page
        and, with `project`, three test-outs and a project review."""
        home = self.new_home(name, learner="Alpha")
        self.etta(home, "placement", "skip", now=day(3, "12:01:00"))
        self.etta(home, "lesson", "start", "alg_001", now=day(3, "12:02:00"))
        done = self.etta(home, "lesson", "done", "alg_001", "--notes-file", self.put(self.NOTES),
                         now=day(3, "12:03:00"))
        self.assertEqual(done["notes_path"], self.PAGE)
        if project:
            self.quiz_on(home, 3, "testout")
            state = store.load(home)
            for cid in curriculum.default().projects()[self.PID]["req"]:
                store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9, due="2026-07-01",
                                               last_attempt="2026-05-03", last_correct="2026-05-03"))
            store.commit(home, state, "test_setup", {}, moment(day(3, "12:10:00")))
            review = self.etta(home, "project", "record", self.PID, now=day(3, "12:20:00"), data=self.RESULT)
            self.assertEqual((review["feedback_path"], review["evaluation_path"]), (self.FEEDBACK, self.EVALUATION))
        return home

    def working_copy(self, home, name="sandbox", also=()):
        """The copy references/storage.md has the tutor make of a folder the scripts cannot
        reach: the marker, the state, the newest day of the history, and the folders in `also`."""
        copy = os.path.join(self.tmp, name, "Etta")
        newest = os.path.relpath(store.history_paths(home)[-1], home).replace(os.sep, "/")
        for rel in ("etta.json", "state.json", newest):
            os.makedirs(os.path.dirname(os.path.join(copy, rel)), exist_ok=True)
            shutil.copy2(os.path.join(home, rel), os.path.join(copy, rel))
        for folder in also:
            if os.path.isdir(os.path.join(home, folder)):
                shutil.copytree(os.path.join(home, folder), os.path.join(copy, folder), dirs_exist_ok=True)
        return copy

    def lacking(self, out):
        return {item["missing"]: item.get("paths") for item in out["left_out"] if "missing" in item}

    def restored(self, zip_path, name):
        home = self.new_home(name, now=day(4, "09:00:00"))
        self.etta(home, "import", zip_path, "--apply", now=day(4, "09:01:00"))
        return home

    def test_the_record_names_the_page_a_lesson_saved(self):
        home = self.learner()
        self.assertEqual(store.load(home)["concepts"]["alg_001"]["notes"], self.PAGE)
        event = [event for event in store.iter_events(home) if event["type"] == "lesson_done"][-1]
        self.assertEqual(event["payload"]["notes"], self.PAGE)
        self.assertEqual(event["patch"]["concepts"]["alg_001"]["notes"], self.PAGE, "in the lesson's own save")
        # A lesson finished without a page: the record says that it has none, so an export of a
        # working copy has nothing to wonder about.
        other = self.new_home("NoPage")
        self.etta(other, "placement", "skip", now=day(3, "12:01:00"))
        self.etta(other, "lesson", "done", "alg_001", now=day(3, "12:31:00"))
        self.assertEqual(store.load(other)["concepts"]["alg_001"]["notes"], "")
        last = list(store.iter_events(other))[-1]
        # C411: this asked that the event hold no "notes" at all. It now says that the lesson
        # wrote no page, as the row does, so a replay can tell it from an event of 1.15.0.
        self.assertEqual((last["type"], last["payload"]["notes"]), ("lesson_done", ""))
        out, _ = self.export(self.working_copy(other, "NoPageCopy"), now=day(3, "13:00:00"))
        self.assertEqual((out["complete"], self.lacking(out)), (True, {}))
        self.assertNotIn("lesson_pages_not_recorded", out)
        self.assertNotIn("cannot tell", out["say"])
        # Taught again without a page, the lesson keeps the page it has.
        self.etta(home, "lesson", "done", "alg_001", now=day(3, "12:32:00"))
        self.assertEqual(store.load(home)["concepts"]["alg_001"]["notes"], self.PAGE)

    def test_as_reported_the_prescribed_copy_of_a_lesson_is_not_the_whole_record(self):
        home = self.learner()
        whole, whole_zip = self.export(home, now=day(3, "13:00:00"))
        self.assertEqual((whole["complete"], whole["path"], whole["carried"]["lesson_files"]), (True, self.USUAL, 1))
        good = hashes(home)[self.USUAL]

        copy = self.working_copy(home)
        out, short_zip = self.export(copy, now=day(3, "13:10:00"))
        self.assertIs(out["complete"], False)
        self.assertEqual(self.lacking(out), {"lesson_pages": [self.PAGE]})
        self.assertEqual(out["left_out"][-1], {"missing": "lesson_pages", "count": 1,
                                               "reason": transfer.REASON_MISSING_LESSON_PAGES, "paths": [self.PAGE]})
        self.assertIn("but not all of it", out["say"])
        self.assertIn("This folder lacks 1 lesson page (%s) of your record, so it is not in it." % self.PAGE,
                      out["say"])
        (warning,) = out["warnings"]
        self.assertIn("1 lesson page(s)", warning)
        self.assertIn("whole Etta folder", warning)
        self.assertIn(".etta-sync/", warning)
        self.assertIn("Never copy an export over", warning)
        self.assertIs(transfer.check_zip(short_zip)["complete"], False)

        # The name is one no complete export has, though no complete export is in sight here.
        self.assertEqual((out["path"], out["dirty"]), (self.SHORT, [self.SHORT]))
        self.assertNotIn("kept_complete", out)
        # Copied back as `dirty`, it lies beside the whole export, which is as it was.
        for rel in out["dirty"]:
            shutil.copy2(os.path.join(copy, rel), os.path.join(home, rel))
        self.assertEqual(hashes(home)[self.USUAL], good, "the whole export of that day is untouched")
        with zipfile.ZipFile(os.path.join(home, self.USUAL)) as archive:
            self.assertEqual(archive.read(self.PAGE), hashes(home)[self.PAGE])

        # What the short export restores says of itself that the page is not there.
        short = self.restored(short_zip, "FromCopy")
        self.assertNotIn(self.PAGE, hashes(short))
        again, _ = self.export(short, now=day(4, "09:10:00"))
        self.assertEqual((again["complete"], self.lacking(again)), (False, {"lesson_pages": [self.PAGE]}))
        self.assertIs(self.etta(short, "doctor", now=day(4, "09:11:00"))["healthy"], True)
        # And the whole export restores the page byte for byte.
        full = self.restored(whole_zip, "FromWhole")
        self.assertEqual(hashes(full)[self.PAGE], hashes(home)[self.PAGE])

    def test_as_reported_every_quiz_and_the_whole_history_do_not_make_a_copy_whole(self):
        home = self.learner(project=True)
        whole, whole_zip = self.export(home, now=day(3, "13:00:00"))
        self.assertEqual((whole["complete"], whole["path"]), (True, self.USUAL))
        good = hashes(home)[self.USUAL]

        copy = self.working_copy(home)
        first, _ = self.export(copy, now=day(3, "13:10:00"))
        self.assertEqual(sorted(self.lacking(first)), ["lesson_pages", "project_files", "quiz_records"])
        # The advice the warning once gave: copy quizzes/ and history/ in, and export again.
        copy = self.working_copy(home, also=("quizzes", "history"))
        out, short_zip = self.export(copy, now=day(3, "13:20:00"))
        self.assertIs(out["complete"], False)
        self.assertEqual(self.lacking(out), {"lesson_pages": [self.PAGE],
                                             "project_files": [self.EVALUATION, self.FEEDBACK]})
        self.assertEqual([item["missing"] for item in out["left_out"] if "missing" in item],
                         ["lesson_pages", "project_files"])
        self.assertIn("This folder lacks 1 lesson page (%s) and 2 project files (%s and 1 more) of your record, "
                      "so they are not in it." % (self.PAGE, self.EVALUATION), out["say"])
        self.assertEqual(out["path"], self.SHORT)
        for rel in out["dirty"]:
            shutil.copy2(os.path.join(copy, rel), os.path.join(home, rel))
        self.assertEqual(hashes(home)[self.USUAL], good, "the whole export of that day is untouched")

        short = self.restored(short_zip, "FromCopy")
        self.assertEqual([rel for rel in (self.PAGE, self.FEEDBACK, self.EVALUATION) if rel in hashes(short)], [])
        # The whole folder's export restores the page, the feedback and the evaluation byte for byte.
        full, source = hashes(self.restored(whole_zip, "FromWhole")), hashes(home)
        for rel in (self.PAGE, self.FEEDBACK, self.EVALUATION):
            self.assertEqual(full[rel], source[rel], rel)

    def test_the_whole_folder_brought_in_is_complete_and_carries_every_file(self):
        """What the instructions now ask for before an export meant as a backup: the whole
        folder, all but .etta-sync/."""
        home = self.learner(project=True)
        copy = os.path.join(self.tmp, "whole-copy", "Etta")
        shutil.copytree(home, copy)
        out, zip_path = self.export(copy, now=day(3, "13:00:00"))
        self.assertEqual((out["complete"], self.lacking(out), out["path"]), (True, {}, self.USUAL))
        self.assertNotIn("warnings", out)
        self.assertNotIn("lesson_pages_not_recorded", out)
        with zipfile.ZipFile(zip_path) as archive:
            for rel in (self.PAGE, self.FEEDBACK, self.EVALUATION):
                self.assertEqual(archive.read(rel), hashes(home)[rel], rel)

    def test_doctor_reports_what_a_copy_lacks_and_calls_it_healthy(self):
        home = self.learner(project=True)
        copy = self.working_copy(home, also=("quizzes", "history"))
        out = self.etta(copy, "doctor", now=day(3, "13:30:00"))
        self.assertIs(out["healthy"], True, out)
        self.assertEqual((out["home"]["lesson_pages_missing"], out["home"]["project_files_missing"]), (1, 2))
        whole = self.etta(home, "doctor", now=day(3, "13:30:00"))
        self.assertIs(whole["healthy"], True)
        for key in ("lesson_pages_missing", "project_files_missing", "lesson_pages_not_recorded"):
            self.assertNotIn(key, whole["home"])

    def as_saved_by_1_15(self, home):
        """Take the page's name out of the concept's row, as a record written before 1.16
        holds it: the lesson is finished, and nothing says whether it left a page."""
        state = store.load(home)
        del state["concepts"]["alg_001"]["notes"]
        store.commit(home, state, "test_setup", {}, moment(day(3, "12:40:00")))
        return home

    def test_a_record_from_before_1_16_stays_complete_and_says_what_it_cannot_tell(self):
        home = self.as_saved_by_1_15(self.learner())
        # In the whole folder the page is there to see: nothing to say.
        whole, _ = self.export(home, now=day(3, "13:00:00"))
        self.assertEqual((whole["complete"], whole["path"]), (True, self.USUAL))
        self.assertNotIn("lesson_pages_not_recorded", whole)
        self.assertNotIn("cannot tell", whole["say"])
        # In a copy without it, the record does not say that a page was saved: not incomplete,
        # and the tutor is told, by the count and the warning.
        copy = self.working_copy(home)
        out, _ = self.export(copy, now=day(3, "13:10:00"))
        self.assertEqual((out["complete"], self.lacking(out)), (True, {}))
        self.assertEqual(out["lesson_pages_not_recorded"], 1)
        self.assertTrue(any("cannot tell" in text and "whole Etta folder" in text for text in out["warnings"]))
        # C414, second round: this test once required the learner's `say` to hold "Etta cannot
        # tell whether a page of 1 lesson is missing from it" here. A whole folder whose lessons
        # were finished before 1.16 without a page looks the same, and its learner was told so
        # at every backup for good. The learner is told only where the export is not complete.
        self.assertEqual(out["say"], "Your whole Etta record is saved in etta-export-2026-05-03.zip (%d KB), in "
                         "the exports folder of your Etta folder." % ((out["bytes"] + 999) // 1000))
        doctor = self.etta(copy, "doctor", now=day(3, "13:30:00"))
        self.assertIs(doctor["healthy"], True)
        self.assertEqual(doctor["home"]["lesson_pages_not_recorded"], 1)
        self.assertNotIn("lesson_pages_missing", doctor["home"])

    def test_the_learner_is_told_what_cannot_be_told_only_where_the_export_is_not_complete(self):
        """C414, second round. As reported: in a whole, healthy folder written by 1.15 whose
        lessons were finished without a page, every export told the learner, for good, that
        Etta cannot tell whether a page is missing."""
        home = self.as_saved_by_1_15(self.learner(project=True))
        os.remove(os.path.join(home, *self.PAGE.split("/")))      # as a lesson finished without a page
        for n in (1, 2):
            whole, _ = self.export(home, now=day(3, "13:0%d:00" % n))
            self.assertEqual((whole["complete"], whole["path"]), (True, self.USUAL))
            self.assertEqual(whole["say"], "Your whole Etta record is saved in etta-export-2026-05-03.zip (%d KB), "
                             "in the exports folder of your Etta folder." % ((whole["bytes"] + 999) // 1000))
            # The tutor is still told, as before.
            self.assertEqual(whole["lesson_pages_not_recorded"], 1)
            self.assertEqual(len(whole["warnings"]), 1)
            self.assertIn("The record does not say whether 1 finished lesson(s) have a page", whole["warnings"][0])
        # A copy that lacks something else of the record: the export is not complete, and the
        # learner is told both.
        out, _ = self.export(self.working_copy(home), now=day(3, "13:10:00"))
        self.assertIs(out["complete"], False)
        self.assertIn("quiz_records", self.lacking(out))
        self.assertIn("Etta cannot tell whether a page of 1 lesson is missing from it: it was finished before Etta "
                      "began to list its lesson pages, and this folder holds no page for it.", out["say"])
        self.assertEqual(out["lesson_pages_not_recorded"], 1)

    def test_a_page_corrected_since_is_named_by_the_record_and_asked_for(self):
        # C411: `lesson notes` records the page it writes, as `lesson done` does.
        home = self.as_saved_by_1_15(self.learner())
        self.etta(home, "lesson", "notes", "alg_001", "--notes-file",
                  self.put("The corrected page."), now=day(3, "12:50:00"))
        self.assertEqual(store.load(home)["concepts"]["alg_001"]["notes"], self.PAGE)
        out, _ = self.export(self.working_copy(home), now=day(3, "13:10:00"))
        self.assertEqual((out["complete"], self.lacking(out)), (False, {"lesson_pages": [self.PAGE]}))
        self.assertNotIn("lesson_pages_not_recorded", out)

    def test_a_part_this_folder_does_not_hold_is_not_asked_for(self):
        home = self.learner(project=True)
        os.makedirs(os.path.join(home, ".etta-sync"))
        with open(os.path.join(home, ".etta-sync", syncids.BASE_FILE), "w", encoding="utf-8") as handle:
            json.dump({syncids.BASE_NOT_HELD: ["lessons-algebra", "project-" + self.PID]}, handle)
        for rel in (self.PAGE, self.FEEDBACK, self.EVALUATION):
            os.remove(os.path.join(home, rel))
        out, _ = self.export(home, now=day(3, "13:00:00"))
        self.assertEqual((out["complete"], self.lacking(out)), (False, {}))
        self.assertEqual(sorted(item["key"] for item in out["left_out"] if "key" in item),
                         ["lessons-algebra", "project-" + self.PID])

    def test_a_review_older_than_the_journal_keeps_is_asked_for_by_the_history(self):
        home = self.learner(project=True)
        state = store.load(home)
        state["projects"][self.PID]["submissions"] = []     # as when more reviews than the journal keeps followed
        store.commit(home, state, "test_setup", {}, moment(day(3, "12:50:00")))
        os.remove(os.path.join(home, self.FEEDBACK))
        out, _ = self.export(home, now=day(3, "13:00:00"))
        self.assertEqual(self.lacking(out), {"project_files": [self.FEEDBACK]})


# --- an export imported over a quiz in progress, or over a quiz record ----------------------------

class AnImportOverAQuizInProgress(Case):
    """C165: these faults were found in the reader of the one-file JSON exports, which said
    nothing of a quiz in progress and wrote over a quiz record. That reader is gone (no
    published version wrote such a file, and the owner starts clean), so each test now holds
    the zip import, the only one left, to the same rule; a JSON export is refused whole."""

    def setUp(self):
        super().setUp()
        self.source = self.new_home("Source", learner="Source")
        self.etta(self.source, "placement", "skip", now=day(3, "12:02:00"))
        self.quiz_id = self.quiz_on(self.source, 3, "testout")
        self.json_path = os.path.join(self.tmp, "etta-export-2026-05-03.json")
        with open(self.json_path, "w", encoding="utf-8") as handle:
            handle.write(json_export(store.load(self.source),
                                     quizzes=[store.load_quiz_record(self.source, self.quiz_id)]))
        self.zip_path = self.export(self.source, now=day(3, "13:00:00"))[1]

    def target_with_a_submitted_placement(self, name):
        """A new folder whose learner has handed in six placement answers, not yet recorded."""
        home = self.new_home(name, now=day(4, "12:00:00"), learner="Target")
        probes = self.etta(home, "placement", "probes", now=day(4))["probes"]
        questions = [dict(concept_id=item["id"], type="fill_in_blank", prompt="What is %d + 1?" % i,
                          blanks=[str(i + 1)], explanation="Add one.") for i, item in enumerate(probes)]
        opened = self.etta(home, "quiz", "new", "--kind", "placement", now=day(4), data=questions)
        self.etta(home, "quiz", "submit", now=day(4, "12:06:00"),
                  data={"q%d" % (i + 1): str(i + 1) for i in range(len(questions))})
        return home, opened["quiz_id"]

    def test_the_placement_in_progress_is_named_and_discarded(self):
        """The fault, as it was reported of the JSON reader: nothing was said of the quiz, it
        stayed in the folder, and `quiz record` then recorded the first learner's placement
        into the imported record."""
        home, quiz_id = self.target_with_a_submitted_placement("Target")
        dry = self.etta(home, "import", self.zip_path, now=day(4, "12:10:00"))
        self.assertIs(dry["can_apply"], True)
        self.assertEqual((dry["would_discard_quiz"]["quiz_id"], dry["would_discard_quiz"]["kind"]),
                         (quiz_id, "placement"))
        self.assertTrue(os.path.isfile(os.path.join(home, store.PENDING_FILE)), "a dry run discards nothing")

        applied = self.etta(home, "import", self.zip_path, "--apply", now=day(4, "12:11:00"))
        self.assertEqual(applied["discarded_quiz"], {"quiz_id": quiz_id, "kind": "placement"})
        self.assertNotIn("would_discard_quiz", applied)
        self.assertIn(store.PENDING_FILE, applied["removed"])
        self.assertFalse(os.path.exists(os.path.join(home, store.PENDING_FILE)))
        refused = self.etta(home, "quiz", "record", now=day(4, "12:12:00"), code=2)
        self.assertEqual(refused["code"], "E_NO_PENDING_QUIZ")
        state = store.load(home)
        self.assertEqual(state["learner"]["name"], "Source")
        self.assertEqual(sorted(state["concepts"]), sorted(store.load(self.source)["concepts"]))

    def test_a_json_export_is_refused_and_the_quiz_in_progress_stays(self):
        # C165: the JSON reader discarded the quiz in the zip import's own words. Now the file
        # is not read, so nothing is discarded, and the learner's answers can still be recorded.
        home, quiz_id = self.target_with_a_submitted_placement("ByJson")
        before = hashes(home)
        for words in (("import", self.json_path), ("import", self.json_path, "--apply")):
            refused = self.etta(home, *words, now=day(4, "12:10:00"), code=2)
            self.assertEqual(refused["code"], "E_BAD_IMPORT")
            self.assertNotIn("would_discard_quiz", refused)
        self.assertEqual(hashes(home), before)
        self.assertEqual(store.read_pending(home)["quiz_id"], quiz_id)
        recorded = self.etta(home, "quiz", "record", now=day(4, "12:12:00"))
        self.assertEqual((recorded["quiz_id"], recorded["kind"]), (quiz_id, "placement"))

    def test_a_damaged_quiz_file_is_named_too(self):
        home = self.new_home("Damaged", now=day(4, "12:00:00"))
        os.makedirs(os.path.join(home, "pending"))
        with open(os.path.join(home, store.PENDING_FILE), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        dry = transfer.import_bundle(home, self.zip_path)
        self.assertEqual((dry["would_discard_quiz"]["quiz_id"], dry["would_discard_quiz"]["kind"]), (None, None))
        self.assertIn("its file is damaged", dry["would_discard_quiz"]["say"])
        applied = transfer.import_bundle(home, self.zip_path, apply=True, now=moment(day(4, "12:11:00")))
        self.assertEqual(applied["discarded_quiz"], {"quiz_id": None, "kind": None})
        self.assertFalse(os.path.exists(os.path.join(home, store.PENDING_FILE)))

    def test_a_folder_with_no_quiz_in_progress_imports_as_it_did(self):
        home = self.new_home("Plain", now=day(4, "12:00:00"))
        dry = self.etta(home, "import", self.zip_path, now=day(4, "12:10:00"))
        self.assertEqual((dry["can_apply"], "would_discard_quiz" in dry), (True, False))
        applied = self.etta(home, "import", self.zip_path, "--apply", now=day(4, "12:11:00"))
        self.assertNotIn("discarded_quiz", applied)
        self.assertNotIn(store.PENDING_FILE, applied["removed"])
        self.assertEqual(applied["carried"]["quiz_records"], 1)
        self.assertEqual(store.load_quiz_record(home, self.quiz_id)["quiz_id"], self.quiz_id)

    def test_an_import_that_is_blocked_names_no_quiz_and_discards_nothing(self):
        home, _ = self.target_with_a_submitted_placement("Blocked")
        os.makedirs(os.path.join(home, ".etta-sync"))
        with open(os.path.join(home, ".etta-sync", "link.json"), "w", encoding="utf-8") as handle:
            handle.write("{}")
        dry = transfer.import_bundle(home, self.zip_path)
        self.assertEqual((dry["can_apply"], "would_discard_quiz" in dry), (False, False))
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(home, self.zip_path, apply=True, now=moment(day(4, "12:11:00")))
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertTrue(os.path.isfile(os.path.join(home, store.PENDING_FILE)))

    def test_a_quiz_record_of_the_folders_own_that_differs_is_never_overwritten(self):
        """The fault, as it was reported of the JSON reader: it wrote over a quiz record already
        in the fresh folder. The zip import refuses, and a JSON export writes nothing at all."""
        home = self.new_home("Own", now=day(4, "12:00:00"))
        own = whole_record(self.quiz_id, note="this folder's own")
        store.save_quiz_record(home, own)
        before = hashes(home)
        dry = self.etta(home, "import", self.zip_path, now=day(4, "12:10:00"))
        self.assertIs(dry["can_apply"], False)
        self.assertIn(store.quiz_record_path(self.quiz_id), dry["blocked"])
        refused = self.etta(home, "import", self.zip_path, "--apply", now=day(4, "12:11:00"), code=2)
        self.assertEqual(refused["code"], "E_HOME_NOT_EMPTY")
        refused = self.etta(home, "import", self.json_path, "--apply", now=day(4, "12:11:00"), code=2)
        self.assertEqual(refused["code"], "E_BAD_IMPORT")
        self.assertEqual(hashes(home), before)
        self.assertEqual(store.load_quiz_record(home, self.quiz_id), own)

    def test_a_quiz_record_that_is_the_same_is_no_obstacle(self):
        home = self.new_home("Same", now=day(4, "12:00:00"))
        shutil.copytree(os.path.join(self.source, "quizzes"), os.path.join(home, "quizzes"))
        self.assertIs(self.etta(home, "import", self.zip_path, now=day(4, "12:10:00"))["can_apply"], True)
        self.assertIs(self.etta(home, "import", self.zip_path, "--apply", now=day(4, "12:11:00"))["applied"], True)


# --- a quiz recorded many days after it was opened -----------------------------------------------

class RecordedDaysLater(Case):

    QUESTIONS = [dict(type="fill_in_blank", prompt="Evaluate %d + 1" % i, blanks=[str(i + 1)],
                      explanation="Add one", is_transfer=(i == 1)) for i in range(1, 7)]
    ANSWERS = {"q%d" % i: str(i + 1) for i in range(1, 7)}

    def answered_on_march_31(self, name):
        home = self.new_home(name, now="2026-03-31T15:00:00Z")
        self.etta(home, "placement", "skip", now="2026-03-31T15:00:00Z")
        # C325: the warning this quiz draws is accepted.
        opened = self.etta(home, "quiz", "new", "--accept-warnings",
                           "alg_001", "--kind", "testout", now="2026-03-31T15:00:00Z",
                           data=self.QUESTIONS)
        self.etta(home, "quiz", "submit", now="2026-03-31T15:10:00Z", data=self.ANSWERS)
        return home, opened["quiz_id"]

    def test_as_reported_the_days_summary_names_the_quiz_however_late_it_was_recorded(self):
        """The fault: recorded four or ten days after it was answered, the quiz and the change
        in mastery were missing from that day's summary, which then showed only XP and badges."""
        for delay, recorded_on in ((0, "2026-03-31"), (1, "2026-04-01"), (3, "2026-04-03"), (4, "2026-04-04"),
                                   (10, "2026-04-10")):
            with self.subTest(days_later=delay):
                home, quiz_id = self.answered_on_march_31("Late-%d" % delay)
                self.etta(home, "quiz", "record", now=recorded_on + "T16:00:00Z")
                done = self.etta(home, "status", now=recorded_on + "T16:05:00Z")["done_today"]
                self.assertEqual(done["quizzes"], [{"title": "Real Number System", "kind": "testout",
                                                    "score": "6 of 6 right"}])
                self.assertEqual([(item["mastery_start"], item["mastery_now"]) for item in done["concepts"]],
                                 [(0, 100)])
                self.assertEqual(store.quiz_ids_on(home, date.fromisoformat(recorded_on)), [quiz_id])
                # And on no other day: not the day it was opened (unless that is the same day),
                # nor the day after it was recorded.
                if delay:
                    self.assertEqual(store.quiz_ids_on(home, date(2026, 3, 31)), [])
                self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 11)), [])

    def test_a_placement_check_recorded_days_later_is_in_that_days_summary_too(self):
        # C034: the placement event is the one recording event that does not name its quiz, so
        # a check graded four or more days after it was answered was missing from the summary.
        for delay, recorded_on in ((0, "2026-03-31"), (3, "2026-04-03"), (4, "2026-04-04"), (10, "2026-04-10")):
            with self.subTest(days_later=delay):
                home = self.new_home("Placed-%d" % delay, now="2026-03-31T15:00:00Z")
                probes = self.etta(home, "placement", "probes", now="2026-03-31T15:01:00Z")["probes"]
                questions = [dict(concept_id=item["id"], type="fill_in_blank", prompt="What is %d + 1?" % i,
                                  blanks=[str(i + 1)], explanation="Add one.") for i, item in enumerate(probes)]
                opened = self.etta(home, "quiz", "new", "--kind", "placement", now="2026-03-31T15:02:00Z",
                                   data=questions)
                self.etta(home, "quiz", "submit", now="2026-03-31T15:10:00Z",
                          data={"q%d" % (i + 1): str(i + 1) for i in range(len(questions))})
                self.etta(home, "quiz", "record", now=recorded_on + "T16:00:00Z")
                self.assertEqual(store.quiz_ids_on(home, date.fromisoformat(recorded_on)), [opened["quiz_id"]])
                done = self.etta(home, "status", now=recorded_on + "T16:05:00Z")["done_today"]
                self.assertEqual([item["kind"] for item in done["quizzes"]], ["placement"])
                if delay:
                    self.assertEqual(store.quiz_ids_on(home, date(2026, 3, 31)), [])
                self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 11)), [])

    def test_late_quizzes_come_first_in_the_order_they_were_opened(self):
        home, late = self.answered_on_march_31("Order")
        self.etta(home, "quiz", "record", now="2026-04-10T16:00:00Z")
        state = store.load(home)
        older = "q-20260320-100000-alg_002"
        same_day = "q-20260410-170000-alg_003"
        for quiz_id in (older, same_day):
            store.save_quiz_record(home, {"quiz_id": quiz_id, "kind": "standard", "date": "2026-04-10"})
        state["xp"]["total"] += 1
        store.commit(home, state, "quiz_record", {"quiz_id": older}, moment("2026-04-10T16:30:00Z"))
        self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 10)), [older, late, same_day])

    def test_the_record_itself_still_says_which_day_it_counts_on(self):
        """An event dated today may record a quiz for another day (work from another sitting,
        replayed here): the record's own date decides, as it does for the quizzes found by name.
        A record that is missing or cannot be read is not counted through the history."""
        home = self.new_home("Dates", now="2026-04-10T12:00:00Z")
        state = store.load(home)
        other_day, unreadable, missing = ("q-20260320-100000-alg_001", "q-20260320-110000-alg_002",
                                         "q-20260320-120000-alg_003")
        store.save_quiz_record(home, {"quiz_id": other_day, "kind": "standard", "date": "2026-03-21"})
        with open(self.quiz_file(home, unreadable), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        for minute, quiz_id in enumerate((other_day, unreadable, missing)):
            state["xp"]["total"] += 1
            store.commit(home, state, "quiz_record", {"quiz_id": quiz_id}, moment("2026-04-10T13:%02d:00Z" % minute))
        self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 10)), [])

    def test_only_the_days_own_recording_events_are_read(self):
        home = self.new_home("Events", now="2026-04-09T12:00:00Z")
        state = store.load(home)
        quiz_id = "q-20260320-100000-alg_001"
        store.save_quiz_record(home, {"quiz_id": quiz_id, "kind": "standard", "date": "2026-04-10"})
        state["xp"]["total"] += 1
        store.commit(home, state, "quiz_record", {"quiz_id": quiz_id}, moment("2026-04-09T13:00:00Z"))
        for minute, kind in enumerate(("quiz_new", "quiz_submit", "quiz_amend", "quiz_discard")):
            state["xp"]["total"] += 1
            store.commit(home, state, kind, {"quiz_id": quiz_id}, moment("2026-04-10T13:%02d:00Z" % minute))
        self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 10)), [],
                         "recorded by an event of the day before, and only named by other events that day")
        state["xp"]["total"] += 1
        store.commit(home, state, "testout_failed", {"quiz_id": quiz_id}, moment("2026-04-10T14:00:00Z"))
        self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 10)), [quiz_id])

    def test_a_folder_without_that_history_finds_quizzes_by_name_as_before(self):
        home = os.path.join(self.tmp, "NoHistory")
        inside = "q-20260407-200000-alg_001"
        for quiz_id in (inside, "q-20260406-200000-alg_002"):       # the second: opened four days before
            store.save_quiz_record(home, {"quiz_id": quiz_id, "kind": "standard", "date": "2026-04-10"})
        self.assertEqual(store.quiz_ids_on(home, date(2026, 4, 10)), [inside])


# --- doctor and the export ask one question of the folder, in one way (C057, C063, C016, C406) ---

class DoctorAndTheExportAgree(Case):
    """Neither says the record is healthy or whole without comparing what the folder holds
    with what the record says it should hold. A folder that only holds part of the record
    (a working copy) is not damaged; a file that is there and cannot be read is."""

    def setUp(self):
        super().setUp()
        self.home, self.ids = self.studied_home(days=4)

    def doctor(self, home=None, now=day(10, "13:30:00")):
        out = self.etta(home or self.home, "doctor", now=now)
        return out, out["home"]

    def day_file(self, n, home=None):
        return os.path.join(home or self.home, "history", "2026-05", "2026-05-%02d.jsonl" % n)

    def lines(self, path):
        with open(path, "rb") as handle:
            return handle.read().splitlines(True)

    def rewrite(self, path, lines):
        with open(path, "wb") as handle:
            handle.write(b"".join(lines))

    FINDINGS = ("history_unreadable_lines", "history_missing", "history_holes", "quiz_records_missing",
                "quiz_records_unreadable", "duplicate_seqs", "quiz_files_behind", "checks_failed")

    def test_a_whole_folder_is_healthy_and_complete_and_carries_no_finding(self):
        out, report = self.doctor()
        self.assertIs(out["healthy"], True, out)
        self.assertEqual(report["history_events"], report["seq"] + 1)
        self.assertEqual([key for key in self.FINDINGS if key in report], [])
        export, _ = self.export(self.home)
        self.assertEqual((export["complete"], self.missing(export)), (True, {}))
        self.assertNotIn("quiz_records_unreadable", export)

    def test_a_wrong_kind_of_value_in_the_state_is_reported_and_left_as_it_is(self):
        """As reported (C346): a state holding text where a number belongs was called healthy.
        A load repairs nothing; doctor names the field, and setting it again puts it right."""
        path = os.path.join(self.home, "state.json")
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        state["settings"]["new_concepts_per_session"] = "three"
        state["concepts"]["alg_001"]["due"] = "soon"
        state["checksum"] = store.checksum(state)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        before = hashes(self.home)
        out, report = self.doctor()
        self.assertIs(out["healthy"], False, out)
        self.assertEqual(report["state"], "ok", "the state loads: its checksum matches")
        self.assertEqual(report["state_problems"], {
            "count": 2,
            "fields": ["settings.new_concepts_per_session holds 'three', where a whole number belongs",
                       "concepts.alg_001.due holds 'soon', where a date written YYYY-MM-DD belongs"],
            "note": "Each of these fields holds the wrong kind of value. Nothing was changed. A setting is put "
                    "right by setting it again; for anything else, tell the learner and do not edit the file."})
        self.assertEqual(hashes(self.home), before, "doctor changed the folder")
        self.etta(self.home, "set", "new_concepts_per_session", "3", now=day(10, "13:31:00"))
        out, report = self.doctor(now=day(10, "13:32:00"))
        self.assertEqual(report["state_problems"]["count"], 1)
        self.assertIs(out["healthy"], False)

    def test_a_quiz_record_cut_short_is_found_by_both_and_the_whole_export_is_kept(self):
        """As reported (C057): doctor said healthy, and the export said "Your whole Etta record
        is saved" and replaced the good export made earlier that day."""
        first, first_path = self.export(self.home)
        self.assertEqual((first["complete"], first["path"]), (True, "exports/etta-export-2026-05-10.zip"))
        whole_zip = hashes(self.home)[first["path"]]
        damaged = self.quiz_file(self.home, self.ids[1])
        rel = store.quiz_record_path(self.ids[1])
        with open(damaged, "rb") as handle:
            whole_record = handle.read()
        with open(damaged, "wb") as handle:
            handle.write(whole_record[:20])

        out, report = self.doctor()
        self.assertIs(out["healthy"], False)
        found = report["quiz_records_unreadable"]
        self.assertEqual((found["count"], found["quizzes"]), (1, [self.ids[1]]))
        self.assertIn("earlier complete export", found["note"])
        self.assertNotIn("quiz_records_missing", report)

        second, second_path = self.export(self.home, now=day(10, "14:00:00"))
        self.assertIs(second["complete"], False)
        self.assertEqual(self.missing(second), {"quiz_records": 1})
        self.assertEqual(second["quiz_records_unreadable"], [rel])
        self.assertEqual((second["path"], second["kept_complete"]),
                         ("exports/etta-export-2026-05-10-incomplete.zip", first["path"]))
        self.assertEqual(hashes(self.home)[first["path"]], whole_zip, "the whole export is untouched")
        self.assertIn("but not all of it", second["say"])
        self.assertIn("1 quiz record in this folder is damaged and cannot be read", second["say"])
        self.assertNotIn("This folder lacks", second["say"])
        (warning,) = second["warnings"]
        self.assertIn(rel, warning)
        self.assertIn("earlier complete export", warning)
        self.assertNotIn("copy the learner's quizzes/", warning, "that advice is for a record that is not there")
        with zipfile.ZipFile(second_path) as archive:
            self.assertEqual(archive.read(rel), whole_record[:20], "the damaged file is carried as it is")
        self.assertIs(transfer.check_zip(second_path)["complete"], False)

        # The way out the note gives: the file from the earlier complete export.
        with zipfile.ZipFile(first_path) as archive:
            good = archive.read(rel)
        with open(damaged, "wb") as handle:
            handle.write(good)
        self.assertIs(self.doctor()[0]["healthy"], True)
        third, _ = self.export(self.home, now=day(10, "15:00:00"))
        self.assertEqual((third["complete"], third["path"]), (True, first["path"]))

    # C418: a quiz record that still parsed and still named its quiz counted as whole, whatever
    # else of it was gone or changed. One test for each damage that was reproduced on a copy of
    # a real record: what doctor, the export and `quiz review` say of it, here and in the
    # folder a fresh import of that export makes.

    def change_record(self, quiz_id, change, home=None):
        """Change one quiz's record file by hand, as no command does."""
        path = self.quiz_file(home or self.home, quiz_id)
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
        change(record)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)

    def assert_review_refused(self, home, quiz_id, words, now):
        refused = self.etta(home, "quiz", "review", quiz_id, now=now, code=2)
        self.assertEqual(refused["code"], "E_UNKNOWN_QUIZ", refused)
        self.assertIn("is damaged", refused["message"])
        self.assertIn(words, refused["message"])
        self.assertIn(store.quiz_record_path(quiz_id), refused["message"], "the file is named")
        self.assertIn("earlier complete export", refused["fix"])
        self.assertIn("another device", refused["fix"])
        self.assertNotIn("quiz_id", refused, "nothing of the record is handed on")

    def assert_damage_is_found_by_every_reader(self, change, words):
        first, first_path = self.export(self.home)
        self.assertEqual((first["complete"], first["path"]), (True, "exports/etta-export-2026-05-10.zip"))
        whole_zip = hashes(self.home)[first["path"]]
        quiz_id, rel = self.ids[1], store.quiz_record_path(self.ids[1])
        whole = self.etta(self.home, "quiz", "review", quiz_id, now=day(10, "13:10:00"))
        self.change_record(quiz_id, change)

        out, report = self.doctor()
        self.assertIs(out["healthy"], False, report)
        found = report["quiz_records_unreadable"]
        self.assertEqual((found["count"], found["quizzes"]), (1, [quiz_id]))
        second, second_path = self.export(self.home, now=day(10, "14:00:00"))
        self.assertIs(second["complete"], False)
        self.assertEqual(second["quiz_records_unreadable"], [rel])
        self.assertEqual((second["path"], second["kept_complete"]),
                         ("exports/etta-export-2026-05-10-incomplete.zip", first["path"]))
        self.assertEqual(hashes(self.home)[first["path"]], whole_zip, "the day's whole export is untouched")
        self.assert_review_refused(self.home, quiz_id, words, day(10, "14:05:00"))

        # A fresh import carries the file as it is: the folder it makes says the same.
        target = self.new_home("Target", now=IMPORT_NOW)
        self.etta(target, "import", second_path, "--apply", now=IMPORT_NOW)
        self.assert_review_refused(target, quiz_id, words, "2026-05-12T12:10:00Z")
        out, report = self.doctor(target, now="2026-05-12T12:20:00Z")
        self.assertIs(out["healthy"], False)
        self.assertEqual(report["quiz_records_unreadable"]["quizzes"], [quiz_id])

        # The way out the refusal gives: that one file from the earlier complete export.
        with zipfile.ZipFile(first_path) as archive:
            good = archive.read(rel)
        for home, now in ((self.home, day(10, "15:00:00")), (target, "2026-05-12T12:30:00Z")):
            store.write_raw(home, rel, good, None)
            self.assertEqual(self.etta(home, "quiz", "review", quiz_id, now=now), whole)
            self.assertIs(self.doctor(home, now=now)[0]["healthy"], True)

    def test_a_quiz_record_without_its_review_is_damage_and_not_an_internal_error(self):
        """As reported: doctor said healthy, the export said complete and took the place of the
        day's earlier whole export, and `quiz review` failed with E_INTERNAL."""
        self.assert_damage_is_found_by_every_reader(lambda record: record.pop("review"), '"review" is missing')

    def test_a_quiz_record_that_names_another_quiz_is_never_read_back_as_this_one(self):
        """As reported: doctor and the export found it, and `quiz review` still answered, with
        the other quiz's id."""
        self.assert_damage_is_found_by_every_reader(
            lambda record: record.update(quiz_id=record["quiz_id"] + "-2"), "another quiz")

    def test_a_quiz_record_whose_total_is_text_is_damage(self):
        """As reported: healthy, complete, and `quiz review` handed the text on as the total."""
        self.assert_damage_is_found_by_every_reader(
            lambda record: record["score"].update(total=str(record["score"]["total"])), "three whole numbers")

    def test_a_quiz_record_whose_score_contradicts_itself_is_damage(self):
        """As reported: with the count of right answers changed to zero, healthy, complete, and
        `quiz review` said 0 of 6 right, 100%, passed. The three numbers of the score are set
        against one another; they are not worked out again from the answers."""
        self.assertEqual(self.etta(self.home, "quiz", "review", self.ids[1], now=day(10, "13:05:00"))["score"],
                         {"correct": 6, "total": 6, "percent": 100})
        self.assert_damage_is_found_by_every_reader(lambda record: record["score"].update(correct=0), "contradict")

    def test_a_quiz_record_without_its_log_still_reads_and_only_its_correction_is_refused(self):
        """Reported with the others, and left as decided (C165): the review of a quiz needs
        nothing of the log, so the record reads, here and after an import, and the one command
        that needs the log says by name that it is gone."""
        quiz_id = self.ids[-1]
        whole = self.etta(self.home, "quiz", "review", quiz_id, now=day(10, "13:10:00"))
        self.change_record(quiz_id, lambda record: record.pop("log"))
        self.assertIs(self.doctor()[0]["healthy"], True)
        export, zip_path = self.export(self.home)
        self.assertIs(export["complete"], True)
        target = self.new_home("Target", now=IMPORT_NOW)
        self.etta(target, "import", zip_path, "--apply", now=IMPORT_NOW)
        for home, now in ((self.home, day(10, "14:00:00")), (target, "2026-05-12T12:10:00Z")):
            self.assertEqual(self.etta(home, "quiz", "review", quiz_id, now=now), whole)
            refused = self.etta(home, "quiz", "amend", quiz_id, now=now, code=2,
                                data={"q1": {"verdict": "correct", "basis": "equivalent_answer"}})
            self.assertEqual(refused["code"], "E_AMEND_TOO_LATE", refused)
            self.assertIn("does not hold the log of what was sent", refused["message"])

    def test_a_record_that_is_missing_and_one_that_is_damaged_are_each_given_their_own_words(self):
        os.remove(self.quiz_file(self.home, self.ids[0]))
        with open(self.quiz_file(self.home, self.ids[2]), "w", encoding="utf-8") as handle:
            handle.write("[]")
        out, report = self.doctor()
        self.assertIs(out["healthy"], False)
        self.assertEqual((report["quiz_records_missing"], report["quiz_records_unreadable"]["count"]), (1, 1))
        export, _ = self.export(self.home)
        self.assertEqual(self.missing(export), {"quiz_records": 2})
        self.assertIn("This folder lacks 1 quiz record of your record, so it is not in it.", export["say"])
        self.assertIn("1 quiz record in this folder is damaged and cannot be read", export["say"])
        self.assertEqual(len(export["warnings"]), 2)
        self.assertIn("lacks 1 quiz record(s) and 0 history event(s)", export["warnings"][0])

    def test_a_quiz_record_that_no_longer_reads_and_that_nothing_names_is_still_found(self):
        stray = "q-20260401-100000-alg_009"
        store.write_raw(self.home, store.quiz_record_path(stray), b'{"quiz_id": "q-2026', None)
        self.assertEqual(self.doctor()[1]["quiz_records_unreadable"]["quizzes"], [stray])
        self.assertEqual(self.export(self.home)[0]["quiz_records_unreadable"], [store.quiz_record_path(stray)])

    def test_a_history_that_lacks_its_first_event_is_not_a_whole_record(self):
        """As reported (C063): the export counted from the second event, so it said complete."""
        first_day = self.day_file(3)
        lines = self.lines(first_day)
        self.assertEqual(json.loads(lines[0])["seq"], 0)
        self.rewrite(first_day, lines[1:])
        export, _ = self.export(self.home)
        self.assertEqual((export["complete"], self.missing(export)), (False, {"history_events": 1}))
        self.assertIn("This folder lacks 1 history entry of your record", export["say"])
        out, report = self.doctor()
        self.assertEqual((report["history_missing"], report["history_events"]), (1, report["seq"]))
        self.assertIs(out["healthy"], True, "a history that starts late is a partial copy, not damage")
        self.assertNotIn("history_holes", report)

    def test_an_export_that_lacks_its_first_event_is_made_whole_by_the_import_whatever_it_claims(self):
        """C061: a zip written before the count was put right lacks the record's first event and
        still says it is complete. Imported, its history could not rebuild the record, so with
        the snapshot and its copies gone nothing opened."""
        first_day = self.day_file(3)
        self.rewrite(first_day, self.lines(first_day)[1:])
        whole = {"events": 0, "unreadable_lines": 0, "missing": 0, "holes": 0}
        with mock.patch.object(store, "check_history", return_value=whole):      # the count as it was
            export, zip_path = self.export(self.home)
        self.assertIs(export["complete"], True)
        target = self.new_home("Target", now=IMPORT_NOW)
        report = self.etta(target, "import", zip_path, "--apply", now=IMPORT_NOW)
        self.assertIs(report["applied"], True)
        last = json.loads(self.lines(os.path.join(target, "history", "2026-05", "2026-05-12.jsonl"))[-1])
        self.assertEqual((last["type"], last.get("full")), ("import", True))
        rebuilt = self.etta(target, "rebuild", now=IMPORT_NOW)
        self.assertEqual((rebuilt["identical"], "log_incomplete" in rebuilt), (True, False))
        # The history alone now brings the record back.
        xp = store.load(target)["xp"]
        for name in ("state.json", "state.json.bak"):
            os.remove(os.path.join(target, name))
        shutil.rmtree(os.path.join(target, "backups"))
        status = self.etta(target, "status", now=IMPORT_NOW)
        self.assertEqual((status["recovered_from"], status["gamification"]["xp"]), ("history", xp["total"]))

    def test_the_import_of_a_whole_export_still_records_only_what_it_changed(self):
        export, zip_path = self.export(self.home)
        self.assertIs(export["complete"], True)
        target = self.new_home("Target", now=IMPORT_NOW)
        self.etta(target, "import", zip_path, "--apply", now=IMPORT_NOW)
        last = json.loads(self.lines(os.path.join(target, "history", "2026-05", "2026-05-12.jsonl"))[-1])
        self.assertEqual((last["type"], "full" in last), ("import", False))

    def test_a_history_line_lost_or_cut_from_the_middle_is_damage(self):
        """As reported (C016): doctor said healthy, and counted the cut line as an event."""
        seq = store.load(self.home)["seq"]
        lines = self.lines(self.day_file(4))
        self.rewrite(self.day_file(4), lines[:1] + lines[2:])                 # one line removed
        lines = self.lines(self.day_file(5))
        self.rewrite(self.day_file(5), [lines[0][:len(lines[0]) // 2] + b"\n"] + lines[1:])   # one cut short
        out, report = self.doctor()
        self.assertIs(out["healthy"], False)
        self.assertEqual(report["state"], "ok", "the record itself is not affected")
        self.assertEqual((report["history_events"], report["history_unreadable_lines"], report["history_missing"]),
                         (seq + 1 - 2, 1, 2))
        self.assertEqual(report["history_holes"]["count"], 2)
        self.assertIn("state.json", report["history_holes"]["note"])
        export, _ = self.export(self.home)
        self.assertEqual((export["complete"], self.missing(export)), (False, {"history_events": 2}))
        self.assertEqual(self.etta(self.home, "rebuild", now=day(10, "13:40:00"))["log_incomplete"]["missing_events"], 2)

    def last_event(self, home=None):
        files = sorted(name for name in hashes(home or self.home) if name.startswith("history/"))
        return json.loads(self.lines(os.path.join(home or self.home, *files[-1].split("/")))[-1])

    def test_a_hole_with_no_fuller_copy_is_mended_by_rebuild_apply(self):
        """C016, carried over: nothing ever wrote a whole-state entry past a hole, so with no
        fuller copy of history/ the folder stayed unhealthy for good."""
        lines = self.lines(self.day_file(4))
        lost = json.loads(lines[1])["seq"]
        self.rewrite(self.day_file(4), lines[:1] + lines[2:])
        before = store.load(self.home)
        out, report = self.doctor()
        self.assertIs(out["healthy"], False)
        self.assertIn("rebuild --apply", report["history_holes"]["note"])
        looked = self.etta(self.home, "rebuild", now=day(10, "13:35:00"))
        self.assertEqual((looked["applied"], looked["log_incomplete"]["missing_events"]), (False, 1))
        self.assertIn("rebuild --apply", looked["note"])

        mended = self.etta(self.home, "rebuild", "--apply", now=day(10, "13:40:00"))
        self.assertIs(mended["applied"], True)
        self.assertEqual({key: mended["history_mended"][key] for key in ("lost_changes", "numbers")},
                         {"lost_changes": 1, "numbers": [[lost, lost]]})
        self.assertIn("cannot be recovered", mended["history_mended"]["say"])
        self.assertIn("holds what they did", mended["history_mended"]["say"])
        self.assertIn("history/2026-05/2026-05-10.jsonl", mended["dirty"])
        after = store.load(self.home)
        self.assertEqual((after["seq"], after["concepts"], after["xp"]), (before["seq"] + 1, before["concepts"], before["xp"]))
        self.assertNotIn("_recovered_from", after)
        event = self.last_event()
        self.assertEqual((event["type"], event["full"], event["seq"]), ("rebuild", True, after["seq"]))
        self.assertEqual(event["payload"], {"sections": [], "concepts": 0}, "the event a rebuild already writes")

        out, report = self.doctor()
        self.assertIs(out["healthy"], True, out)
        self.assertNotIn("history_holes", report)
        self.assertEqual(report["history_missing"], 1, "the lost entry is still counted, for information")
        again = self.etta(self.home, "rebuild", now=day(10, "13:45:00"))
        self.assertEqual((again["identical"], "log_incomplete" in again), (True, False))
        nothing = self.etta(self.home, "rebuild", "--apply", now=day(10, "13:50:00"))
        self.assertEqual((nothing["applied"], "history_mended" in nothing), (False, False))
        self.assertEqual(store.load(self.home)["seq"], after["seq"], "nothing more was saved")
        # The history alone brings the whole record back from here on.
        for name in ("state.json", "state.json.bak"):
            os.remove(os.path.join(self.home, name))
        shutil.rmtree(os.path.join(self.home, "backups"))
        alone = store.load(self.home)
        self.assertEqual((alone["_recovered_from"], alone["concepts"], alone["xp"]), ("history", before["concepts"], before["xp"]))
        self.assertNotIn("_log_missing", alone)

    def test_the_mending_names_every_run_of_lost_changes(self):
        lines = self.lines(self.day_file(4))
        first = json.loads(lines[0])["seq"]
        self.rewrite(self.day_file(4), lines[:1])                      # the rest of the day is gone
        gone = len(lines) - 1
        lines = self.lines(self.day_file(6))
        single = json.loads(lines[1])["seq"]
        self.rewrite(self.day_file(6), lines[:1] + lines[2:])
        mended = self.etta(self.home, "rebuild", "--apply", now=day(10, "13:40:00"))
        self.assertEqual({key: mended["history_mended"][key] for key in ("lost_changes", "numbers")},
                         {"lost_changes": gone + 1, "numbers": [[first + 1, first + gone], [single, single]]})
        self.assertIn("%d changes" % (gone + 1), mended["history_mended"]["say"])
        self.assertIs(self.doctor()[0]["healthy"], True)

    def test_a_record_recovered_at_the_hole_is_told_what_is_not_in_it(self):
        lines = self.lines(self.day_file(5))
        self.rewrite(self.day_file(5), lines[:1] + lines[2:])
        # The snapshot and its copies are older than the hole.
        for name in ("state.json", "state.json.bak"):
            os.remove(os.path.join(self.home, name))
        shutil.rmtree(os.path.join(self.home, "backups"))
        status = self.etta(self.home, "status", now=day(10, "13:30:00"))
        self.assertIn("log_missing", status)
        mended = self.etta(self.home, "rebuild", "--apply", now=day(10, "13:40:00"))
        self.assertIs(mended["applied"], True)
        self.assertIn("is not in the record", mended["history_mended"]["say"])
        self.assertNotIn("holds what they did", mended["history_mended"]["say"])
        self.assertIs(self.doctor()[0]["healthy"], True)
        self.assertNotIn("log_missing", self.etta(self.home, "status", now=day(10, "13:50:00")))

    def test_a_hole_that_a_week_not_held_explains_is_not_mended(self):
        lines = self.lines(self.day_file(4))
        self.rewrite(self.day_file(4), lines[:1] + lines[2:])
        week = partkeys.part_key("history/2026-05/2026-05-04.jsonl")
        os.makedirs(os.path.join(self.home, ".etta-sync"))
        with open(syncids.sync_path(self.home, syncids.BASE_FILE), "w", encoding="utf-8") as handle:
            json.dump({syncids.BASE_NOT_HELD: [week]}, handle)
        before = hashes(self.home)
        _code, out = etta.run(["--home", self.home, "--now", day(10, "13:40:00"), "rebuild", "--apply"])
        self.assertNotIn("history_mended", out)
        self.assertEqual(hashes(self.home), before, "bringing that week in is what fills this hole")

    def test_a_line_left_by_a_save_that_was_cut_off_raises_no_alarm(self):
        newest = self.day_file(6)
        with open(newest, "ab") as handle:
            handle.write(self.lines(newest)[-1][:40])        # half a line, and no line end
        self.etta(self.home, "set", "days_per_week", "4", now=day(6, "18:00:00"))
        out, report = self.doctor()
        self.assertIs(out["healthy"], True, out)
        self.assertEqual((report["history_events"], report["history_unreadable_lines"]), (report["seq"] + 1, 1))
        self.assertNotIn("history_missing", report)
        self.assertNotIn("history_holes", report)
        self.assertIs(self.export(self.home)[0]["complete"], True)

    def test_early_days_gone_behind_a_whole_state_event_still_count_for_the_export(self):
        """The rebuild's rule ignores everything before the last whole-state event, which is
        right for rebuilding and would be a false "complete" here."""
        state = store.load(self.home)
        state["_history_behind"] = True             # as the save after a recovery records the whole state
        state["xp"]["total"] += 1
        store.commit(self.home, state, "test", {}, moment(day(7)))
        os.remove(self.day_file(4))
        gone = len(self.lines(self.day_file(5)))
        os.remove(self.day_file(5))
        export, _ = self.export(self.home)
        self.assertIs(export["complete"], False)
        self.assertGreater(self.missing(export)["history_events"], gone)
        out, report = self.doctor()
        self.assertEqual(report["history_missing"], self.missing(export)["history_events"])
        self.assertNotIn("history_holes", report, "the whole-state event carries everything before it")
        self.assertIs(out["healthy"], True)
        self.assertNotIn("log_incomplete", self.etta(self.home, "rebuild", now=day(10, "13:40:00")))

    def test_a_working_copy_is_told_what_it_lacks_and_is_not_called_damaged(self):
        copy = os.path.join(self.tmp, "sandbox", "Etta")
        for rel in ("etta.json", "state.json", "history/2026-05/2026-05-06.jsonl"):
            os.makedirs(os.path.dirname(os.path.join(copy, rel)), exist_ok=True)
            shutil.copyfile(os.path.join(self.home, rel), os.path.join(copy, rel))
        named_by_rows = transfer._quizzes_referred_to(store.load(copy))
        out, report = self.doctor(copy)
        self.assertIs(out["healthy"], True, out)
        self.assertEqual(report["quiz_records_missing"], len(named_by_rows))
        self.assertGreater(report["history_missing"], 0)
        export, _ = self.export(copy)
        self.assertEqual(self.missing(export), {"quiz_records": report["quiz_records_missing"],
                                                "history_events": report["history_missing"]})

    def test_a_week_of_history_that_is_not_held_explains_a_hole(self):
        lines = self.lines(self.day_file(4))
        self.rewrite(self.day_file(4), lines[:1] + lines[2:])
        self.assertIs(self.doctor()[0]["healthy"], False)
        week = partkeys.part_key("history/2026-05/2026-05-04.jsonl")
        os.makedirs(os.path.join(self.home, ".etta-sync"))
        with open(syncids.sync_path(self.home, syncids.BASE_FILE), "w", encoding="utf-8") as handle:
            json.dump({syncids.BASE_NOT_HELD: [week]}, handle)
        self.assertEqual(syncids.read_not_held(self.home), [week])
        out, report = self.doctor()
        self.assertNotIn("history_holes", report)
        self.assertIs(out["healthy"], True)

    def test_a_damaged_quiz_in_progress_is_not_healthy(self):
        """As reported (C406): the quiz and its answers were lost, and doctor said healthy."""
        self.etta(self.home, "quiz", "new", "alg_001", "--kind", "review", now=day(7),
                  data=[dict(type="fill_in_blank", prompt="Compute %d plus 1." % i, blanks=[str(i + 1)],
                             is_transfer=(i == 1)) for i in range(1, 7)])
        self.assertIs(self.doctor()[0]["healthy"], True)
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write("{broken")
        out, report = self.doctor()
        self.assertIs(report["pending_quiz"]["damaged"], True)
        self.assertIs(out["healthy"], False)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symbolic links")
    def test_a_link_to_nowhere_in_the_history_folder_stops_no_command(self):
        """As reported (C406): every command that opens the record failed with an internal
        error whose advice was to run doctor, which failed the same way."""
        for name in (".#2026-05-06.jsonl", "2026-05-02.jsonl"):
            try:
                os.symlink("someone@somewhere.1234", os.path.join(self.home, "history", "2026-05", name))
            except OSError:
                self.skipTest("this folder does not take symbolic links")
        for command in (["status"], ["next"], ["open"], ["rebuild"]):
            self.assertIs(self.etta(self.home, *command, now=day(10, "13:10:00"))["ok"], True, command)
        out, report = self.doctor()
        self.assertIs(out["healthy"], True, out)
        self.assertEqual(report["history_events"], report["seq"] + 1)
        self.assertIs(self.export(self.home)[0]["ok"], True)

    def test_a_state_file_nested_too_deeply_to_read_is_recovered_like_any_damaged_one(self):
        with open(os.path.join(self.home, "state.json"), "wb") as handle:
            handle.write(b"[" * 100000)
        self.assertEqual(self.etta(self.home, "status", now=day(10, "13:10:00"))["recovered_from"], "state.json.bak")
        out, report = self.doctor()
        self.assertTrue(report["state"].startswith("recovered from state.json.bak"), report["state"])
        self.assertIs(out["healthy"], False)

    def test_a_check_that_fails_is_a_finding_and_the_other_checks_still_report(self):
        with mock.patch.object(store, "repeated_seqs", side_effect=RuntimeError("no such luck")):
            out, report = self.doctor()
        self.assertIs(out["healthy"], False)
        self.assertEqual(report["checks_failed"], [{"check": "duplicate_seqs", "error": "RuntimeError: no such luck"}])
        self.assertEqual((report["state"], report["history_events"]), ("ok", report["seq"] + 1))
        with mock.patch.object(store, "check_history", side_effect=OSError("cannot list")):
            out, report = self.doctor()
        self.assertEqual([item["check"] for item in report["checks_failed"]], ["record_files"])
        self.assertNotIn("history_events", report)
        self.assertEqual((out["healthy"], report["state"], report["writable"]), (False, "ok", True))
        with mock.patch.object(store, "probe", side_effect=RuntimeError("no probe")):
            out, report = self.doctor()
        self.assertEqual([item["check"] for item in report["checks_failed"]], ["writable"])
        self.assertIs(out["healthy"], False)

    def test_a_state_report_that_fails_unexpectedly_is_said_and_not_raised(self):
        from ettalib import quizflow
        with mock.patch.object(quizflow, "status", side_effect=TypeError("not a quiz")):
            out, report = self.doctor()
        self.assertEqual(report["state"], "E_INTERNAL: TypeError: not a quiz")
        self.assertIs(out["healthy"], False)
        self.assertEqual(report["history_events"], report["seq"] + 1, "the checks after it still ran")

    def test_the_tutor_is_told_what_the_new_findings_mean(self):
        with open(os.path.join(_paths.SKILL_DIR, "references", "storage.md"), encoding="utf-8") as handle:
            text = handle.read()
        for name in ("`history_unreadable_lines`", "`history_missing`", "`history_holes`", "`quiz_records_missing`",
                     "`quiz_records_unreadable`", "`checks_failed`"):
            self.assertIn(name, text)
        self.assertIn("earlier complete export", text)


if __name__ == "__main__":
    unittest.main()
