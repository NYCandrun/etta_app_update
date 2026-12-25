"""Joining a folder that has history to a shared record that has history, and an export of the
same learner (docs/design/SYNC.md, sections 1.3, 1.4 and 7.4), tested on folders directly,
without a store.

Two copies of one learner's folder stand for a computer and the shared record: they share a
history up to a point, then each may study on its own through the engine's own functions. The
shared record's copy is put into the computer's .etta-sync/incoming/ exactly as a whole load
would put it there: every carried file, byte for byte, with its own modification time. Every
file a command writes is given the command's time, so the files' times agree with the history.

- compare names one of the six cases of section 1.4, sums up each side's work in counts and
  dates, counts an import event as no work, and never changes the folder;
- join applies each outcome: nothing moves, the folder is brought up to date, the folder's
  record stays and what only the record has is copied in, the folder's work is set aside and
  the folder takes the record (combine), the folder takes the record (keep-shared), or the
  shared record is copied first and the folder kept (keep-folder);
- before anything in the folder changes, a full copy goes to exports/etta-before-link-<date>.zip,
  every file about to be overwritten or removed must be in it, and an interrupted join is
  finished; another learner is refused with nothing written;
- an export of the same learner is brought in and joined like the shared record.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import timedelta
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import lessons, partkeys, quizflow, replay, replayaside, store  # noqa: E402
from ettalib import syncids, syncjoin, syncpack, syncstate, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_quizflow_support import CUR, answers_for, completed_row, judgments_for, standard_quiz  # noqa: E402

from datetime import datetime, timezone  # noqa: E402

START = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)
NOW = "2026-12-21T18:00:00Z"                     # the clock while the tests run
SETTINGS = {"utc_offset_minutes": -300}          # the learner's local time is five hours behind
LEARNER = {"name": "Ada", "target": "astrophysics"}
NANOSECONDS = 10 ** 9
DAY = 24 * 60                                   # minutes in a day
BEFORE_LINK = "exports/etta-before-link-2026-12-21.zip"
SHARED_BEFORE_LINK = "exports/etta-shared-before-link-2026-12-21.zip"


def at(minutes):
    """START plus this many minutes."""
    return START + timedelta(minutes=minutes)


def ns(when):
    return int(when.timestamp()) * NANOSECONDS


def snapshot(folder):
    """Every folder and file under `folder`: {relative path: None for a folder, or (bytes,
    modification time in nanoseconds) for a file}."""
    found = {}
    for root, dirs, names in os.walk(folder):
        found[os.path.relpath(root, folder).replace(os.sep, "/") + "/"] = None
        for name in names:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder).replace(os.sep, "/")] = (handle.read(),
                                                                             os.stat(path).st_mtime_ns)
    return found


def carried(folder):
    """{relative path: (bytes, modification time in nanoseconds)} of every file the folder carries."""
    out = {}
    for items in partkeys.carried_files(folder)["parts"].values():
        for item in items:
            with open(os.path.join(folder, *item["path"].split("/")), "rb") as handle:
                out[item["path"]] = (handle.read(), item["mtime_ns"])
    return out


def stage(home, record_home):
    """Put a whole copy of `record_home` into `home`/.etta-sync/incoming/, as a load of the
    shared record would: every carried file, byte for byte, with its modification time."""
    incoming = syncstate.incoming_dir(home)
    shutil.rmtree(incoming, ignore_errors=True)
    for path, (data, mtime_ns) in carried(record_home).items():
        store.write_raw(incoming, path, data, mtime_ns)
    return incoming


def zip_files(path):
    """{member path: bytes} of an export zip, without its list of contents."""
    with zipfile.ZipFile(path) as archive:
        return dict((name, archive.read(name)) for name in archive.namelist() if name != transfer.MANIFEST_NAME)


class Device(object):
    """One copy of the learner's folder, driven through the engine's functions one command at
    a time. Each command loads the record afresh, as a separate run of etta.py would, and the
    files it writes are given its time."""

    def __init__(self, home):
        self.home = home

    def path(self, rel):
        return os.path.join(self.home, *rel.split("/"))

    def stamp(self, paths, when):
        for rel in paths:
            if os.path.exists(self.path(rel)):
                os.utime(self.path(rel), ns=(ns(when), ns(when)))

    def command(self, when, call):
        out = call(store.load(self.home))
        self.stamp(out.get("dirty") or [], when)
        return out

    def init(self, when, learner=None):
        state = store.init_home(self.home, SETTINGS, learner or LEARNER, when)
        self.stamp(state["_dirty"], when)
        return self

    def ready(self, when):
        """Onboarding finished and the first two algebra concepts completed."""
        def call(state):
            state["onboarding"] = {"complete": True, "placement": None}
            for cid in ("alg_001", "alg_002"):
                row = store.row(state, cid)
                row.update(completed_row(last_attempt=when.date().isoformat(),
                                         last_correct=when.date().isoformat()))
                store.set_row(state, cid, row)
            return store.commit(self.home, state, "test_setup", {}, when)
        return self.command(when, call)

    def quiz(self, when, cid, tag, record=True):
        """A whole quiz (new, submit, record) a minute apart; or, without `record`, one left in progress."""
        quiz = standard_quiz(tag)
        out = self.command(when, lambda state: quizflow.new(self.home, state, CUR, cid, "standard", quiz, when))
        later = when + timedelta(minutes=1)
        self.command(later, lambda state: quizflow.submit(self.home, state, CUR, answers_for(quiz), later))
        if record:
            last = when + timedelta(minutes=2)
            self.command(last, lambda state: quizflow.record(self.home, state, CUR, judgments_for(quiz), None, last))
        return out["quiz_id"]

    def lesson(self, when, cid, notes):
        return self.command(when, lambda state: lessons.done(self.home, state, CUR, cid, when, rungs=1,
                                                             worked="analogy", notes_text=notes))

    def note(self, when, text):
        return self.command(when, lambda state: lessons.add_note(self.home, state, text, when))

    def write(self, rel, text, when):
        """A file the learner (or the tutor for them) writes, which records no event."""
        store.write_text(self.home, rel, text)
        self.stamp([rel], when)

    def copy_to(self, home):
        shutil.copytree(self.home, home, copy_function=shutil.copy2)
        return Device(home)

    def last_seq(self):
        return max(event["seq"] for event in store.iter_events(self.home))

    def created_at(self):
        return store.load(self.home)["created_at"]


class JoinCase(unittest.TestCase):
    """A computer folder and a copy of it standing for the shared record, which share a history:

    shared: init; set-up; a quiz on alg_001; a note an hour after the start (the common point)

    Each test lets either side study after that point (study_on_computer, study_on_record)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-sync-join-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = NOW
        self.addCleanup(self._restore_now, previous)
        self.computer = Device(os.path.join(self.tmp, "computer", "Etta")).init(at(0))
        self.computer.ready(at(1))
        self.computer.quiz(at(2), "alg_001", "S")
        self.computer.note(at(60), "Likes worked examples")
        self.point = self.computer.last_seq()
        self.record = self.computer.copy_to(os.path.join(self.tmp, "record", "Etta"))

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def study_on_computer(self):
        """A lesson on alg_003 with notes and a quiz on it, then a chart: on December 21."""
        self.computer.lesson(at(70), "alg_003", "Think of the number line as a road.")
        self.computer_quiz = self.computer.quiz(at(75), "alg_003", "C")
        self.computer.write("charts/slope-field.svg", "<svg>slope</svg>\n", at(81))

    def study_on_record(self):
        """A quiz on alg_019 and a note, on the record's device: on December 21."""
        self.record_quiz = self.record.quiz(at(72), "alg_019", "Q")
        self.record.note(at(80), "Prefers short sessions")

    def stage(self, record=None):
        return stage(self.computer.home, (record or self.record).home)

    def assert_code(self, code, call, *args, **kwargs):
        with self.assertRaises(EttaError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assert_plain(caught.exception.message)
        self.assert_plain(caught.exception.fix)
        return caught.exception

    def assert_plain(self, text):
        """A message in sentences, with no shorthand left in by mistake."""
        self.assertTrue(text and text.strip(), "every message and every fix says something")
        self.assertTrue(text.rstrip().endswith((".", "?", ")")), text)
        for shorthand in ("TODO", "%s", "%d", "%r", "None", "e.g.", "i.e.", "etc"):
            self.assertNotIn(shorthand, text)

    def assert_untouched(self, before, folder=None):
        self.assertEqual(snapshot(folder or self.computer.home), before)

    def assert_holds_record(self, folder=None, record=None, also=()):
        """The folder's carried files are the record's, byte for byte and time for time, plus the
        paths in `also`."""
        mine = carried(folder or self.computer.home)
        theirs = carried((record or self.record).home)
        self.assertEqual(sorted(set(mine) - set(theirs)), sorted(also))
        for path, value in theirs.items():
            self.assertEqual(mine.get(path), value, path)


# --- comparing ------------------------------------------------------------------------------------

class CompareTest(JoinCase):
    def compare(self, **options):
        before = snapshot(self.computer.home)
        out = syncjoin.compare(self.computer.home, **options)
        self.assert_untouched(before)
        self.assert_plain(out["say"])
        return out

    def test_the_same_history_needs_nothing(self):
        self.stage()
        out = self.compare()
        self.assertEqual(out["case"], syncjoin.SAME_HISTORY)
        self.assertFalse(out["ask"])
        self.assertEqual(out["choices"], [])
        self.assertEqual(out["common_point"]["seq"], self.point)
        self.assertEqual(out["common_point"]["date"], "2026-12-21")
        self.assertEqual((out["folder"]["events"], out["record"]["events"]), (0, 0))
        self.assertEqual(out["files_to_copy_in"], [])
        self.assertEqual(out["learner"], {"created_at": self.computer.created_at(), "name": "Ada"})
        self.assertIn("same history", out["say"])

    def test_a_folder_behind_is_told_what_the_record_has(self):
        self.study_on_record()
        self.stage()
        out = self.compare()
        self.assertEqual(out["case"], syncjoin.FOLDER_BEHIND)
        self.assertFalse(out["ask"])
        record = out["record"]
        self.assertEqual((record["quizzes"], record["notes"], record["events"]), (1, 1, 4))
        self.assertEqual((record["first_date"], record["last_date"]), ("2026-12-21", "2026-12-21"))
        self.assertEqual(record["words"], "a quiz and a note on December 21")
        self.assertEqual(out["folder"]["events"], 0)
        self.assertEqual(out["say"], "Your shared record has a quiz and a note on December 21 that this folder "
                                     "doesn't. I'll bring this folder up to date from it, after keeping a full "
                                     "copy of this folder; files only in this folder are kept.")

    def test_a_folder_ahead_is_told_it_will_be_saved(self):
        self.study_on_computer()
        self.record.write("charts/phone-chart.svg", "<svg>phone</svg>\n", at(90))
        self.stage()
        out = self.compare()
        self.assertEqual(out["case"], syncjoin.FOLDER_AHEAD)
        self.assertEqual(out["folder"]["words"], "a quiz and a lesson on December 21")
        self.assertEqual(out["record"]["events"], 0)
        self.assertEqual(out["files_to_copy_in"], ["charts/phone-chart.svg"])
        self.assertIn("I'll save it to the shared record", out["say"])
        self.assertIn("I'll also copy in a file that only the shared record has", out["say"])

    def test_both_with_work_are_asked_and_combining_is_recommended(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        out = self.compare()
        self.assertEqual(out["case"], syncjoin.BOTH_HAVE_WORK)
        self.assertTrue(out["ask"])
        self.assertEqual([item["choice"] for item in out["choices"]],
                         [syncjoin.COMBINE, syncjoin.KEEP_SHARED, syncjoin.KEEP_FOLDER])
        self.assertEqual(out["recommended"], syncjoin.COMBINE)
        self.assertEqual([item["recommended"] for item in out["choices"]], [True, False, False])
        for item in out["choices"]:
            self.assert_plain(item["words"])
        self.assertIn("since December 21", out["choices"][0]["words"])
        self.assertEqual(out["say"],
                         "This folder and your shared record both have work the other lacks: this folder has a "
                         "quiz and a lesson on December 21 that the shared record doesn't, and the shared record "
                         "has a quiz and a note on December 21 that this folder doesn't. I recommend adding this "
                         "folder's work on top of the shared record; anything that can't be carried I'll name. Either way I'll "
                         "keep a full copy of this folder first. Should I go ahead?")

    def test_histories_with_no_line_in_common_are_offered_two_choices(self):
        rewrite_history(self.record.home)
        self.stage()
        out = self.compare()
        self.assertEqual(out["case"], syncjoin.NO_SHARED_HISTORY)
        self.assertIsNone(out["common_point"])
        self.assertEqual([item["choice"] for item in out["choices"]], [syncjoin.KEEP_SHARED, syncjoin.KEEP_FOLDER])
        self.assertIsNone(out["recommended"])
        self.assertEqual(out["folder"]["quizzes"], 1, "with nothing shared, all of each history is described")
        self.assertEqual(out["record"]["notes"], 1)
        self.assertIn("don't share any history", out["say"])
        self.assertIn("Which would you like?", out["say"])

    def test_another_learner_is_named_and_refused(self):
        other = Device(os.path.join(self.tmp, "other", "Etta")).init(at(5), {"name": "Ben"})
        self.stage(other)
        out = self.compare()
        self.assertEqual(out["case"], syncjoin.DIFFERENT_LEARNERS)
        self.assertEqual(out["refused"]["code"], "E_SYNC_WRONG_RECORD")
        self.assertEqual(out["other_learner"]["name"], "Ben")
        self.assertIsNone(out["folder"])
        self.assertIn("different learner", out["say"])
        self.assertIn("(Ada) started on December 21, 2026", out["say"])
        self.assertIn("(Ben) on December 21, 2026", out["say"])

    def test_an_import_does_not_count_as_work(self):
        # A folder made from an export of the record (its history and one import event) is behind
        # a record that studied since: the import is not work.
        imported = import_copy(self.tmp, self.computer, "imported", at(65))
        self.study_on_record()
        stage(imported.home, self.record.home)
        out = syncjoin.compare(imported.home)
        self.assertEqual(out["case"], syncjoin.FOLDER_BEHIND)
        self.assertEqual((out["folder"]["events"], out["folder"]["imports"]), (0, 1))
        # The other way round: a record made by importing an export is behind a folder that studied.
        record = import_copy(self.tmp, self.computer, "record-imported", at(65))
        self.study_on_computer()
        self.stage(record)
        out = syncjoin.compare(self.computer.home)
        self.assertEqual(out["case"], syncjoin.FOLDER_AHEAD)
        self.assertEqual((out["record"]["events"], out["record"]["imports"]), (0, 1))

    def test_an_import_on_one_side_only_follows_the_lines(self):
        imported = import_copy(self.tmp, self.computer, "imported", at(65))
        stage(imported.home, self.computer.home)
        out = syncjoin.compare(imported.home)
        self.assertEqual(out["case"], syncjoin.FOLDER_AHEAD, "only this folder has lines after the point")
        self.assertEqual(out["folder"]["words"], "nothing")
        self.assertIn("only an import, which carries no study", out["say"])
        self.stage(imported)
        out = syncjoin.compare(self.computer.home)
        self.assertEqual(out["case"], syncjoin.FOLDER_BEHIND)
        self.assertIn("only an import, which carries no study", out["say"])

    def test_the_head_chain_is_tried_first(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        tip = syncids.tip_hash(history_line(self.computer.home, self.point))
        head = {"etta": 1, "seq": self.record.last_seq(), "tip": "0" * 64,
                "chain": [[3, "p3", float(self.point), tip]]}
        out = syncjoin.compare(self.computer.home, head=head)
        self.assertEqual(out["case"], syncjoin.BOTH_HAVE_WORK)
        self.assertEqual(out["common_point"]["seq"], self.point)

    def test_work_on_several_days_is_given_as_a_span(self):
        self.record.quiz(at(DAY), "alg_019", "Q")
        self.record.note(at(2 * DAY), "Back after a weekend")
        self.stage()
        out = syncjoin.compare(self.computer.home)
        self.assertEqual(out["record"]["words"], "a quiz and a note from December 22 to 23")

    def test_an_explicit_folder_can_stand_for_the_record(self):
        self.study_on_record()
        out = syncjoin.compare(self.computer.home, incoming=self.record.home)
        self.assertEqual(out["case"], syncjoin.FOLDER_BEHIND)
        self.assertFalse(os.path.exists(syncids.sync_path(self.computer.home)), "nothing was created")

    def test_what_cannot_be_compared_is_refused_with_nothing_written(self):
        before = snapshot(self.computer.home)
        self.assert_code("E_USAGE", syncjoin.compare, self.computer.home)
        self.assert_code("E_USAGE", syncjoin.compare, self.computer.home, source=syncjoin.SOURCE_EXPORT)
        self.assert_untouched(before)
        self.assert_code("E_NO_HOME", syncjoin.compare, os.path.join(self.tmp, "nowhere"))
        incoming = syncstate.incoming_dir(self.computer.home)
        store.write_raw(incoming, "history/2026-12/2026-12-21.jsonl", b"{}\n", None)
        before = snapshot(self.computer.home)
        self.assert_code("E_SYNC_DAMAGED", syncjoin.compare, self.computer.home)
        self.assert_untouched(before)
        with self.assertRaises(ValueError):
            syncjoin.compare(self.computer.home, source="a guess")
        with self.assertRaises(ValueError):
            syncjoin.compare(self.computer.home, incoming=self.computer.home)

    def test_a_record_from_a_newer_etta_is_refused(self):
        incoming = self.stage()
        for name in (store.STATE_FILE, store.BAK_FILE):
            path = os.path.join(incoming, name)
            with open(path, "rb") as handle:
                state = json.loads(handle.read().decode("utf-8"))
            state["schema_version"] = 99
            state["checksum"] = store.checksum(state)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(state, handle)
        before = snapshot(self.computer.home)
        self.assert_code("E_NEWER_SCHEMA", syncjoin.compare, self.computer.home)
        self.assert_untouched(before)

    def test_a_record_in_an_older_data_format_is_refused(self):
        # C375: the copy staged for a join names its own data format. One older than this
        # engine reads is not compared or joined; the folder is left as it is.
        incoming = self.stage()
        for name in (store.STATE_FILE, store.BAK_FILE):
            path = os.path.join(incoming, name)
            with open(path, "rb") as handle:
                state = json.loads(handle.read().decode("utf-8"))
            state["schema_version"] = C.SCHEMA_OLDEST_READ - 1
            state["checksum"] = store.checksum(state)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(state, handle)
        before = snapshot(self.computer.home)
        error = self.assert_code("E_OLDER_SCHEMA", syncjoin.compare, self.computer.home)
        self.assertIn("Your shared Etta record", error.say)
        error = self.assert_code("E_OLDER_SCHEMA", syncjoin.compare, self.computer.home,
                                 incoming=incoming, source=syncjoin.SOURCE_EXPORT)
        self.assertIn("This export file", error.say)
        self.assert_untouched(before)

    def test_a_folder_whose_state_is_damaged_is_known_by_its_copy_or_its_marker(self):
        self.study_on_record()
        self.stage()
        with open(self.computer.path(store.STATE_FILE), "w") as handle:
            handle.write("{not json")
        self.assertEqual(syncjoin.compare(self.computer.home)["case"], syncjoin.FOLDER_BEHIND)
        os.remove(self.computer.path(store.BAK_FILE))
        self.assertEqual(syncjoin.compare(self.computer.home)["case"], syncjoin.FOLDER_BEHIND,
                         "the marker still names the learner")

    def test_the_summary_counts_each_kind_of_work(self):
        def event(seq, kind, day, **payload):
            return {"seq": seq, "type": kind, "date": day, "at": day + "T12:00:00Z", "payload": payload}
        events = [event(0, "placement", "2026-11-30"),
                  event(1, "quiz_new", "2026-11-30", quiz_id="q1"), event(2, "quiz_submit", "2026-11-30", quiz_id="q1"),
                  event(3, "quiz_record", "2026-11-30", quiz_id="q1"),
                  event(4, "quiz_new", "2026-12-01", quiz_id="q2"), event(5, "testout_failed", "2026-12-01", quiz_id="q2"),
                  event(6, "quiz_new", "2026-12-01", quiz_id="q3"), event(7, "quiz_discard", "2026-12-01", quiz_id="q3"),
                  event(8, "quiz_new", "2026-12-02", quiz_id="q4"),
                  event(9, "quiz_amend", "2026-12-02", quiz_id="q1"),
                  event(10, "lesson_start", "2026-12-02", concept="a"), event(11, "lesson_done", "2026-12-02", concept="a"),
                  event(12, "lesson_start", "2026-12-02", concept="b"),
                  event(13, "note", "2026-12-02"), event(14, "setting", "2026-12-02"),
                  event(15, "setting", "2026-12-02"), event(16, "project_record", "2026-12-02"),
                  event(18, "rebuild", "2026-12-02"),
                  event(19, "import", "2027-01-05")]
        words = syncjoin._Words(syncjoin.SOURCE_SHARED, SETTINGS, START)
        out = syncjoin.summary_of_work(events, words)
        self.assertEqual(out["events"], 18)
        self.assertEqual(out["imports"], 1)
        # C411: the counts have one more field, for corrected lesson pages (none here).
        self.assertEqual(dict((field, out[field]) for field in syncjoin.COUNT_FIELDS),
                         {"quizzes": 2, "corrections": 1, "lessons": 1, "lessons_started": 1,
                          "quizzes_in_progress": 1, "notes": 1, "settings": 2, "projects": 1, "placements": 1,
                          "other": 1, "pages_corrected": 0})
        self.assertEqual((out["first_date"], out["last_date"]), ("2026-11-30", "2026-12-02"),
                         "an import is not work, so its date does not count")
        self.assertEqual(out["words"], "2 quizzes, a quiz correction, a lesson, a lesson begun, a quiz in "
                                       "progress, a note, 2 changes of settings, a project review, a placement "
                                       "and a change of another kind from November 30 to December 2")
        self.assertEqual(syncjoin.summary_of_work([event(1, "import", "2026-12-02")], words)["words"], "nothing")
        self.assertEqual(syncjoin.summary_of_work([event(1, "init", "2026-12-02")], words)["words"],
                         "nothing that counts as study")

    def test_a_recorded_placement_check_is_not_called_a_quiz_in_progress(self):
        # Its event names no quiz, so the question before a join said "a quiz in progress and a placement".
        def event(seq, kind, **payload):
            return {"seq": seq, "type": kind, "date": "2026-12-02", "at": "2026-12-02T12:00:00Z", "payload": payload}
        words = syncjoin._Words(syncjoin.SOURCE_SHARED, SETTINGS, START)
        quiz_id = "q-20261202-120000-placement"
        events = [event(1, "init"), event(2, "quiz_new", quiz_id=quiz_id), event(3, "quiz_submit", quiz_id=quiz_id),
                  event(4, "placement", seeded=12)]
        self.assertEqual(syncjoin.summary_of_work(events, words)["words"], "a placement on December 2")
        self.assertEqual(syncjoin.summary_of_work(events[:3], words)["words"], "a quiz in progress on December 2")

    def test_a_corrected_lesson_page_is_counted_and_named_as_one_and_not_as_a_change_of_another_kind(self):
        # C411: `lesson notes` saves an event of its own, which the summary counted under "other".
        def event(seq, kind, day, **payload):
            return {"seq": seq, "type": kind, "date": day, "at": day + "T12:00:00Z", "payload": payload}
        words = syncjoin._Words(syncjoin.SOURCE_SHARED, SETTINGS, START)
        out = syncjoin.summary_of_work([event(1, "lesson_notes", "2026-12-02", concept="a")], words)
        self.assertEqual((out["events"], out["pages_corrected"], out["other"]), (1, 1, 0))
        self.assertEqual(out["words"], "a corrected lesson page on December 2")
        events = [event(1, "lesson_start", "2026-12-01", concept="a"), event(2, "lesson_done", "2026-12-01", concept="a"),
                  event(3, "lesson_notes", "2026-12-02", concept="a"), event(4, "lesson_notes", "2026-12-02", concept="b"),
                  event(5, "note", "2026-12-02")]
        out = syncjoin.summary_of_work(events, words)
        self.assertEqual(out["words"], "a lesson, 2 corrected lesson pages and a note from December 1 to 2")
        # A reader of the reply finds every count it knew where it was: the new one follows them.
        self.assertEqual(list(out)[-3:], ["other", "pages_corrected", "words"])

    def test_dates_name_the_year_only_when_it_is_needed(self):
        words = syncjoin._Words(syncjoin.SOURCE_SHARED, SETTINGS, START)
        day = datetime(2026, 12, 30).date()
        self.assertEqual(words.span(day, day), "on December 30")
        self.assertEqual(words.span(datetime(2026, 11, 3).date(), day), "from November 3 to December 30")
        self.assertEqual(words.span(day, datetime(2027, 1, 2).date()), "from December 30, 2026 to January 2, 2027")
        self.assertEqual(words.span(datetime(2025, 3, 1).date(), datetime(2025, 3, 4).date()),
                         "from March 1 to 4, 2025")


# --- joining --------------------------------------------------------------------------------------

class JoinTest(JoinCase):
    def join(self, choice=None, **options):
        out = syncjoin.join(self.computer.home, choice, **options)
        self.assert_plain(out["say"])
        self.assertIsNone(syncstate.apply_pending(self.computer.home), "the move is finished")
        return out

    def assert_before_link(self, out, before_files):
        """The before-link zip is written, reads back whole, and holds the folder as it was."""
        self.assertEqual(out["before_link"], BEFORE_LINK)
        self.assertIn(BEFORE_LINK, out["dirty"])
        path = self.computer.path(BEFORE_LINK)
        checked = transfer.check_zip(path)
        self.assertEqual(checked["learner"]["created_at"], self.computer.created_at())
        files = zip_files(path)
        self.assertEqual(sorted(files), sorted(before_files))
        for rel, (data, _mtime) in before_files.items():
            self.assertEqual(files[rel], data, rel)

    def test_the_same_history_moves_nothing(self):
        self.stage()
        before = snapshot(self.computer.home)
        out = self.join()
        self.assertEqual((out["case"], out["mode"]), (syncjoin.SAME_HISTORY, syncjoin.MODE_ADD))
        self.assertEqual((out["written"], out["removed"], out["dirty"]), ([], [], []))
        self.assertIsNone(out["before_link"])
        self.assertFalse(out["unsaved"])
        self.assertIsNone(out["replay"])
        self.assert_untouched(before)
        self.assertEqual(out["say"], "This folder and your shared record hold the same history, so nothing "
                                     "needed to move.")

    def test_a_chart_only_the_record_has_is_copied_in_after_a_full_copy(self):
        self.record.write("charts/phone-chart.svg", "<svg>phone</svg>\n", at(90))
        self.stage()
        before = carried(self.computer.home)
        out = self.join()
        self.assertEqual(out["case"], syncjoin.SAME_HISTORY)
        self.assert_before_link(out, before)
        self.assertEqual(out["added"], ["charts/phone-chart.svg"])
        self.assert_holds_record()
        self.assertFalse(out["unsaved"])
        self.assertIn("I copied in a file that only the shared record had: charts/phone-chart.svg.", out["say"])

    def test_a_folder_behind_is_brought_up_to_date(self):
        self.study_on_record()
        self.computer.write("reading-list.txt", "Feynman, volume one\n", at(70))
        self.record.write("reading-list.txt", "Feynman, volumes one and two\n", at(71))
        self.computer.write("ideas.txt", "A rocket question\n", at(72))
        self.stage()
        before = carried(self.computer.home)
        out = self.join()
        self.assertEqual((out["case"], out["mode"]), (syncjoin.FOLDER_BEHIND, syncjoin.MODE_UPDATE))
        self.assert_before_link(out, before)
        self.assert_holds_record(also=["ideas.txt"])
        self.assertEqual(out["replaced"], ["reading-list.txt"], "the learner's file that differed is named")
        self.assertEqual(out["dropped"], [])
        self.assertTrue(out["unsaved"], "the file only in this folder is still to be saved")
        self.assertIn("The file reading-list.txt was different in the shared record, so the shared record's "
                      "version is now in this folder; this folder's copy is in %s." % BEFORE_LINK, out["say"])
        self.assertTrue(out["say"].startswith("This folder is now up to date with your shared record, which had "
                                              "a quiz and a note on December 21."))
        state = store.load(self.computer.home)
        self.assertEqual(state["seq"], self.record.last_seq())
        self.assertEqual(store.rebuild(self.computer.home)["concepts"], state["concepts"])

    def test_record_files_only_in_a_folder_behind_are_removed(self):
        # A folder made from an export imported a day later holds an import line in a day file
        # the record does not have: it goes, and the copy made first holds it.
        imported = import_copy(self.tmp, self.computer, "imported", at(DAY))
        self.study_on_record()
        stage(imported.home, self.record.home)
        before = carried(imported.home)
        out = syncjoin.join(imported.home)
        self.assertEqual(out["case"], syncjoin.FOLDER_BEHIND)
        self.assertIn("history/2026-12/2026-12-22.jsonl", out["removed"])
        self.assertIn("history/2026-12/2026-12-22.jsonl", zip_files(os.path.join(imported.home, BEFORE_LINK)))
        self.assert_holds_record(folder=imported.home)
        self.assertFalse(out["unsaved"])
        self.assertEqual(sorted(before), sorted(zip_files(os.path.join(imported.home, BEFORE_LINK))))

    def test_a_folder_ahead_keeps_its_record_and_takes_what_only_the_record_has(self):
        self.study_on_computer()
        self.computer.write("reading-list.txt", "Feynman, volume one\n", at(85))
        self.record.write("reading-list.txt", "Feynman, volumes one and two\n", at(86))
        self.record.write("charts/phone-chart.svg", "<svg>phone</svg>\n", at(90))
        self.stage()
        before = carried(self.computer.home)
        out = self.join()
        self.assertEqual((out["case"], out["mode"]), (syncjoin.FOLDER_AHEAD, syncjoin.MODE_ADD))
        self.assert_before_link(out, before)
        mine = carried(self.computer.home)
        self.assertEqual(dict((path, value) for path, value in mine.items() if path != "charts/phone-chart.svg"),
                         before, "the folder's own files are as they were")
        self.assertEqual(mine["charts/phone-chart.svg"], carried(self.record.home)["charts/phone-chart.svg"])
        self.assertEqual(out["added"], ["charts/phone-chart.svg"])
        self.assertEqual(out["differ"], ["reading-list.txt"])
        self.assertEqual(out["shared_before_link"], SHARED_BEFORE_LINK)
        shared = zip_files(self.computer.path(SHARED_BEFORE_LINK))
        self.assertEqual(shared["reading-list.txt"], b"Feynman, volumes one and two\n",
                         "the shared record's version is kept before the folder's replaces it")
        self.assertTrue(out["unsaved"])
        self.assertIn("The file reading-list.txt was different in the shared record, and this folder's version "
                      "is kept; the shared record's version is in %s." % SHARED_BEFORE_LINK, out["say"])
        self.assertTrue(out["say"].startswith("This folder has a quiz and a lesson on December 21 that your shared "
                                              "record doesn't; it will be saved to the shared record."))

    def test_a_folder_ahead_with_nothing_to_take_writes_nothing(self):
        self.study_on_computer()
        self.stage()
        before = snapshot(self.computer.home)
        out = self.join()
        self.assertEqual(out["case"], syncjoin.FOLDER_AHEAD)
        self.assertEqual((out["dirty"], out["before_link"], out["shared_before_link"]), ([], None, None))
        self.assertTrue(out["unsaved"])
        self.assert_untouched(before)

    def test_combine_sets_the_folders_work_aside_and_takes_the_record(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        before = carried(self.computer.home)
        out = self.join(syncjoin.COMBINE)
        self.assertEqual((out["case"], out["choice"], out["mode"]),
                         (syncjoin.BOTH_HAVE_WORK, syncjoin.COMBINE, syncjoin.MODE_REPLACE))
        self.assert_before_link(out, before)
        self.assert_holds_record()
        self.assertEqual(out["replay"], out["aside"])
        self.assertEqual(os.path.dirname(out["aside"]), syncstate.aside_root(self.computer.home))
        aside = replayaside.read_aside(out["aside"])
        self.assertEqual(aside["common_point"]["seq"], self.point)
        self.assertEqual(aside["events"]["count"], out["folder"]["events"])
        self.assertIn("charts/slope-field.svg", out["dropped"])
        self.assertIn("charts/slope-field.svg", [item["path"] for item in aside["files"]])
        self.assertTrue(out["say"].startswith("This folder's own work (a quiz and a lesson on December 21) is set "
                                              "aside; next it is added on top of the shared record"))
        # The replay then carries the folder's work onto the record it now holds.
        result = replay.run(self.computer.home, out["aside"], at(150), cur=CUR)
        self.assertTrue(result["done"])
        self.assertTrue(any(item.get("quiz_id") == self.computer_quiz for item in result["carried"]))
        state = store.load(self.computer.home)
        self.assertEqual(state["concepts"]["alg_019"]["attempts"], 1, "the record's quiz is kept")
        self.assertEqual(state["concepts"]["alg_003"]["attempts"], 1, "the folder's quiz is replayed")
        self.assertTrue(os.path.isfile(self.computer.path("charts/slope-field.svg")), "its chart comes back")

    def test_keep_shared_replaces_the_folder_and_keeps_what_is_never_carried(self):
        self.study_on_computer()
        self.study_on_record()
        big = "projects/alg_proj_01/scan.bin"
        self.computer.write(big, "x" * 600000, at(85))      # too large to carry: kept on this device
        self.stage()
        backups = snapshot(self.computer.path("backups"))
        before = carried(self.computer.home)
        out = self.join(syncjoin.KEEP_SHARED)
        self.assertEqual((out["choice"], out["mode"]), (syncjoin.KEEP_SHARED, syncjoin.MODE_REPLACE))
        self.assert_before_link(out, before)
        self.assert_holds_record()
        self.assertIsNone(out["aside"])
        self.assertEqual(syncstate.aside_dirs(self.computer.home), [])
        self.assertIn("charts/slope-field.svg", out["dropped"])
        self.assertTrue(any(path.startswith("lessons/") for path in out["dropped"]))
        self.assertTrue(os.path.isfile(self.computer.path(big)), "a file never carried is never removed")
        self.assertEqual(snapshot(self.computer.path("backups")), backups, "the daily safety copies are kept")
        self.assertFalse(out["unsaved"])
        self.assertIn("This folder now holds the shared record; this folder's own work (a quiz and a lesson on "
                      "December 21) is not in it.", out["say"])
        self.assertIn("taken out of it; they are in %s." % BEFORE_LINK, out["say"])
        self.assertEqual(store.load(self.computer.home)["seq"], self.record.last_seq())

    def test_keep_folder_copies_the_shared_record_first_and_changes_nothing(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        before = snapshot(self.computer.home)
        out = self.join(syncjoin.KEEP_FOLDER)
        self.assertEqual((out["choice"], out["mode"]), (syncjoin.KEEP_FOLDER, syncjoin.MODE_KEEP))
        self.assertIsNone(out["before_link"])
        self.assertEqual(out["shared_before_link"], SHARED_BEFORE_LINK)
        self.assertEqual(out["dirty"], [SHARED_BEFORE_LINK])
        checked = transfer.check_zip(self.computer.path(SHARED_BEFORE_LINK))
        self.assertEqual(checked["learner"]["created_at"], self.computer.created_at())
        theirs = carried(self.record.home)
        files = zip_files(self.computer.path(SHARED_BEFORE_LINK))
        self.assertEqual(sorted(files), sorted(theirs))
        self.assertEqual(files[store.STATE_FILE], theirs[store.STATE_FILE][0])
        after = snapshot(self.computer.home)
        self.assertEqual(dict((path, value) for path, value in after.items() if not path.startswith("exports")),
                         before, "nothing in the folder moved")
        self.assertTrue(out["unsaved"])
        self.assertIn("it will replace the shared record at the next save", out["say"])
        self.assertIn("A full copy of the shared record as it was, including its own work (a quiz and a note "
                      "on December 21), is in %s." % SHARED_BEFORE_LINK, out["say"])

    def test_with_no_shared_history_the_learner_keeps_one_side(self):
        rewrite_history(self.record.home)
        self.stage()
        before = snapshot(self.computer.home)
        self.assert_code("E_USAGE", syncjoin.join, self.computer.home, syncjoin.COMBINE)
        self.assert_untouched(before)
        out = self.join(syncjoin.KEEP_SHARED)
        self.assertEqual(out["case"], syncjoin.NO_SHARED_HISTORY)
        self.assert_holds_record()

    def test_choices_are_checked_before_anything_is_written(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        before = snapshot(self.computer.home)
        error = self.assert_code("E_USAGE", syncjoin.join, self.computer.home)
        self.assertIn("needs the learner's choice", error.message)
        self.assert_code("E_USAGE", syncjoin.join, self.computer.home, "merge")
        self.assert_untouched(before)
        self.stage(self.computer)            # now the same history: no choice fits
        before = snapshot(self.computer.home)
        error = self.assert_code("E_USAGE", syncjoin.join, self.computer.home, syncjoin.KEEP_SHARED)
        self.assertIn("no choice is needed", error.message)
        self.assert_untouched(before)

    def test_another_learner_is_refused_with_nothing_written(self):
        other = Device(os.path.join(self.tmp, "other", "Etta")).init(at(5))
        other.quiz(at(10), "alg_001", "O")
        self.stage(other)
        before = snapshot(self.computer.home)
        for choice in (None,) + syncjoin.CHOICES:
            error = self.assert_code("E_SYNC_WRONG_RECORD", syncjoin.join, self.computer.home, choice)
            self.assertIn("different learner", error.message)
            self.assertIn("never combined", error.fix)
        self.assert_untouched(before)
        self.assertFalse(os.path.exists(self.computer.path("exports")))

    def test_an_earlier_copy_is_never_replaced(self):
        self.study_on_record()
        self.stage()
        store.write_raw(self.computer.home, BEFORE_LINK, b"an earlier copy", None)
        out = self.join()
        self.assertEqual(out["before_link"], "exports/etta-before-link-2026-12-21-2.zip")
        with open(self.computer.path(BEFORE_LINK), "rb") as handle:
            self.assertEqual(handle.read(), b"an earlier copy")

    def test_a_file_changed_after_the_copy_stops_the_join_before_anything_moves(self):
        self.study_on_record()
        self.stage()
        real = transfer.export_zip

        def export_then_change(home, out_path, **options):
            reply = real(home, out_path, **options)
            if os.path.abspath(home) == os.path.abspath(self.computer.home):
                with open(self.computer.path(store.STATE_FILE), "a") as handle:
                    handle.write("\n")
            return reply

        before = carried(self.computer.home)
        with mock.patch.object(transfer, "export_zip", side_effect=export_then_change):
            error = self.assert_code("E_BUSY", syncjoin.join, self.computer.home)
        self.assertIn(BEFORE_LINK, error.fix)
        after = carried(self.computer.home)
        self.assertEqual(after[store.STATE_FILE][0], before[store.STATE_FILE][0] + b"\n")
        self.assertEqual(dict((path, value) for path, value in after.items() if path != store.STATE_FILE),
                         dict((path, value) for path, value in before.items() if path != store.STATE_FILE))
        self.assertIsNone(syncstate.apply_pending(self.computer.home), "nothing was begun")

    def test_a_command_sent_while_the_join_moves_files_is_refused_and_writes_nothing(self):
        """C014: a command that saved after the join's last check and before its files moved
        was written over, with nothing said and no copy kept. The join now holds the folder's
        lock, so a real command sent at that moment waits and is refused."""
        self.study_on_record()
        self.stage()
        real = syncstate.begin_apply
        seen = {}

        def a_command_arrives(home, details, now=None):
            if not seen:
                before = snapshot(self.computer.home)
                done = subprocess.run(
                    [sys.executable, "-B", os.path.join(_paths.SCRIPTS_DIR, "etta.py"), "--home", self.computer.home,
                     "--now", "2026-12-21T17:00:00Z", "set", "daily_goal_minutes", "45"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                    env=dict((key, value) for key, value in os.environ.items() if key != "ETTA_NOW"))
                seen["reply"] = json.loads(done.stdout.decode("utf-8"))
                seen["untouched"] = snapshot(self.computer.home) == before
            return real(home, details, now)

        with mock.patch.object(syncstate, "begin_apply", side_effect=a_command_arrives):
            out = self.join()
        self.assertEqual((seen["reply"]["ok"], seen["reply"].get("code")), (False, "E_BUSY"), seen["reply"])
        self.assertIn("nothing was saved", seen["reply"]["message"])
        self.assertTrue(seen["untouched"], "the refused command changed no file")
        self.assertEqual(out["mode"], syncjoin.MODE_UPDATE)
        self.assertEqual(carried(self.computer.home), carried(self.record.home), "the folder is the record, whole")
        self.assertNotIn(store.LOCK_FILE, os.listdir(self.computer.home))

    def test_a_file_the_copy_cannot_hold_is_kept_and_named(self):
        self.study_on_computer()
        self.study_on_record()
        # A learner's file with the name the export gives its own list of contents stays out of
        # every export, so no copy of it can be made first.
        self.computer.write(transfer.MANIFEST_NAME, "{}\n", at(85))
        self.stage()
        out = self.join(syncjoin.KEEP_SHARED)
        self.assertEqual(out["kept"], [{"path": transfer.MANIFEST_NAME, "reason": syncjoin.KEPT_NO_COPY}])
        self.assertTrue(os.path.isfile(self.computer.path(transfer.MANIFEST_NAME)))
        self.assertNotIn(transfer.MANIFEST_NAME, out["dropped"])
        self.assertTrue(out["unsaved"])
        self.assertIn("The file %s was kept as it was, because the copy of this folder made first could not "
                      "hold it." % transfer.MANIFEST_NAME, out["say"])

    def test_a_file_kept_on_this_device_only_is_never_overwritten(self):
        self.study_on_record()
        path = "projects/alg_proj_01/scan.bin"
        self.record.write(path, "small\n", at(85))
        self.computer.write(path, "x" * 600000, at(86))      # too large to carry
        self.stage()
        out = self.join()
        self.assertEqual(out["kept"], [{"path": path, "reason": syncjoin.KEPT_NOT_CARRIED}])
        self.assertEqual(os.path.getsize(self.computer.path(path)), 600000)
        self.assertIn("kept on this device only", out["say"])

    def test_an_interrupted_move_is_finished(self):
        self.study_on_computer()
        self.study_on_record()
        twin = self.computer.copy_to(os.path.join(self.tmp, "twin", "Etta"))
        stage(twin.home, self.record.home)
        self.stage()
        real = store.write_raw
        failed = []

        def fail_once_on_the_state(home, relpath, data, mtime_ns):
            if relpath == store.STATE_FILE and not failed and os.path.abspath(home) == self.computer.home:
                failed.append(relpath)
                raise EttaError("E_WRITE_FAILED", "Could not write.", "Try again.")
            return real(home, relpath, data, mtime_ns)

        with mock.patch.object(store, "write_raw", side_effect=fail_once_on_the_state):
            self.assert_code("E_WRITE_FAILED", syncjoin.join, self.computer.home, syncjoin.KEEP_SHARED)
        pending = syncstate.apply_pending(self.computer.home)
        self.assertEqual(pending["details"]["join"]["phase"], syncjoin.PHASE_MOVING)
        self.assert_code("E_SYNC_LOAD_UNFINISHED", syncjoin.join, self.computer.home, syncjoin.KEEP_SHARED)
        out = syncjoin.finish(self.computer.home)
        self.assertTrue(out["finished"])
        self.assertIn(store.STATE_FILE, out["written"])
        self.assertIsNone(syncstate.apply_pending(self.computer.home))
        self.assertEqual(out["before_link"], BEFORE_LINK)
        self.assertIn("charts/slope-field.svg", out["dropped"], "what the first call named is still named")
        whole = syncjoin.join(twin.home, syncjoin.KEEP_SHARED)
        self.assertEqual(carried(self.computer.home), carried(twin.home))
        self.assertEqual(sorted(out["dropped"]), sorted(whole["dropped"]))
        self.assertIsNone(syncjoin.finish(self.computer.home), "nothing is left to finish")

    def test_a_combine_interrupted_while_setting_aside_is_finished(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        real = replayaside.set_aside

        def stop(*args, **kwargs):
            raise KeyboardInterrupt()       # the process stops part-way: the marker stays, as after a crash

        with mock.patch.object(replayaside, "set_aside", side_effect=stop), \
                mock.patch.object(syncstate, "end_apply", return_value=[]):
            with self.assertRaises(KeyboardInterrupt):
                syncjoin.join(self.computer.home, syncjoin.COMBINE)
        self.assertEqual(syncstate.apply_pending(self.computer.home)["details"]["join"]["phase"],
                         syncjoin.PHASE_SET_ASIDE)
        self.assertEqual(real, replayaside.set_aside)
        out = syncjoin.finish(self.computer.home)
        self.assertIsNone(syncstate.apply_pending(self.computer.home))
        aside = replayaside.read_aside(out["aside"])
        self.assertEqual(aside["common_point"]["seq"], self.point)
        self.assert_holds_record()

    def test_a_failed_set_aside_leaves_the_folder_as_it_was(self):
        self.study_on_computer()
        self.study_on_record()
        self.stage()
        before = carried(self.computer.home)
        with mock.patch.object(replayaside, "set_aside",
                               side_effect=EttaError("E_WRITE_FAILED", "Could not write.", "Try again.")):
            self.assert_code("E_WRITE_FAILED", syncjoin.join, self.computer.home, syncjoin.COMBINE)
        self.assertIsNone(syncstate.apply_pending(self.computer.home), "nothing was moved, so nothing is half done")
        self.assertEqual(carried(self.computer.home), before)

    def test_the_caller_can_keep_the_marker_to_finish_its_own_part(self):
        self.study_on_record()
        self.stage()
        details = {"head_version": 7, "head": {"gen": 3}}
        out = syncjoin.join(self.computer.home, details=details, keep_marker=True)
        self.assertEqual(out["details"], details)
        pending = syncstate.apply_pending(self.computer.home)
        self.assertEqual(pending["details"]["head_version"], 7)
        self.assertTrue(pending["details"]["join"]["keep_marker"])
        again = syncjoin.finish(self.computer.home)      # as after a crash before the caller's part
        self.assertEqual(again["details"], details)
        self.assertEqual(again["written"], [], "everything was already in place")
        self.assertIsNotNone(syncstate.apply_pending(self.computer.home), "the caller still removes it")
        syncstate.end_apply(self.computer.home)
        self.assertIsNone(syncjoin.finish(self.computer.home))
        with self.assertRaises(ValueError):
            syncjoin.join(self.computer.home, details={"join": 1})

    def test_finish_ignores_a_load_that_is_not_a_join(self):
        syncstate.begin_apply(self.computer.home, {"head_version": 2})
        self.assertIsNone(syncjoin.finish(self.computer.home))


# --- an export of the same learner (section 7.4) ---------------------------------------------------

class ExportTest(JoinCase):
    def export(self, device, name="record.zip"):
        path = os.path.join(self.tmp, name)
        transfer.export_zip(device.home, path, now=at(100))
        return path

    def test_an_export_of_the_same_learner_is_joined_like_the_shared_record(self):
        self.study_on_record()
        zip_path = self.export(self.record)
        before = snapshot(self.computer.home)
        staged = syncjoin.stage_export(self.computer.home, zip_path)
        self.assertEqual(staged["incoming"], syncstate.incoming_dir(self.computer.home))
        self.assertEqual(staged["learner"]["created_at"], self.computer.created_at())
        self.assertEqual(dict((path, value) for path, value in snapshot(self.computer.home).items()
                              if not path.startswith(syncids.SYNC_DIR)), before,
                         "only the sync folder was written")
        out = syncjoin.compare(self.computer.home, source=syncjoin.SOURCE_EXPORT)
        self.assertEqual(out["case"], syncjoin.FOLDER_BEHIND)
        self.assertEqual(out["say"], "The export has a quiz and a note on December 21 that this folder doesn't. "
                                     "I'll bring this folder up to date from it, after keeping a full copy of "
                                     "this folder; files only in this folder are kept.")
        joined = syncjoin.join(self.computer.home, source=syncjoin.SOURCE_EXPORT)
        self.assertTrue(joined["say"].startswith("This folder is now up to date with the export"))
        self.assert_holds_record()

    def test_an_older_export_brings_nothing_in(self):
        old = self.export(self.record)
        self.study_on_computer()
        syncjoin.stage_export(self.computer.home, old)
        out = syncjoin.compare(self.computer.home, source=syncjoin.SOURCE_EXPORT)
        self.assertEqual(out["case"], syncjoin.FOLDER_AHEAD)
        self.assertIn("so nothing needs to come in from the export", out["say"])
        before = carried(self.computer.home)
        joined = syncjoin.join(self.computer.home, source=syncjoin.SOURCE_EXPORT)
        self.assertEqual(carried(self.computer.home), before)
        self.assertEqual(joined["say"], "This folder already held everything in the export, so its record is "
                                        "unchanged.")

    def test_an_export_with_work_of_its_own_is_combined_or_left_unused(self):
        self.study_on_record()
        zip_path = self.export(self.record)
        self.study_on_computer()
        syncjoin.stage_export(self.computer.home, zip_path)
        out = syncjoin.compare(self.computer.home, source=syncjoin.SOURCE_EXPORT)
        self.assertEqual(out["case"], syncjoin.BOTH_HAVE_WORK)
        self.assertIn("I recommend combining them", out["say"])
        self.assertEqual(out["choices"][2]["words"], "Keep this folder as it is: the export is not used.")
        before = snapshot(self.computer.home)
        kept = syncjoin.join(self.computer.home, syncjoin.KEEP_FOLDER, source=syncjoin.SOURCE_EXPORT)
        self.assertIsNone(kept["shared_before_link"], "the export file is itself the copy")
        self.assert_untouched(before)
        combined = syncjoin.join(self.computer.home, syncjoin.COMBINE, source=syncjoin.SOURCE_EXPORT)
        self.assertIsNotNone(combined["aside"])
        self.assert_holds_record()

    def test_another_learners_export_is_refused_with_nothing_written(self):
        other = Device(os.path.join(self.tmp, "other", "Etta")).init(at(5))
        zip_path = self.export(other, "other.zip")
        before = snapshot(self.computer.home)
        error = self.assert_code("E_SYNC_WRONG_RECORD", syncjoin.stage_export, self.computer.home, zip_path)
        self.assertIn("This export belongs to a different learner", error.message)
        self.assertIn("the folder of the learner who made it", error.fix)
        self.assert_untouched(before)

    def test_a_file_that_is_not_an_export_is_refused_with_nothing_written(self):
        junk = os.path.join(self.tmp, "junk.zip")
        with zipfile.ZipFile(junk, "w") as archive:
            archive.writestr("hello.txt", "hello")
        before = snapshot(self.computer.home)
        self.assert_code("E_BAD_IMPORT", syncjoin.stage_export, self.computer.home, junk)
        self.assert_untouched(before)

    def test_a_new_export_replaces_what_incoming_held_and_a_failed_unpack_leaves_nothing(self):
        self.stage()
        self.study_on_record()
        zip_path = self.export(self.record)
        syncjoin.stage_export(self.computer.home, zip_path)
        self.assertEqual(carried(syncstate.incoming_dir(self.computer.home)), carried(self.record.home))
        with mock.patch.object(transfer, "unpack_zip",
                               side_effect=EttaError("E_WRITE_FAILED", "Could not write.", "Try again.")):
            self.assert_code("E_WRITE_FAILED", syncjoin.stage_export, self.computer.home, zip_path)
        self.assertFalse(os.path.exists(syncstate.incoming_dir(self.computer.home)),
                         "a part-written copy is never left to be compared")

    def test_an_export_is_not_brought_in_while_a_load_is_half_applied(self):
        zip_path = self.export(self.record)
        syncstate.begin_apply(self.computer.home, {"head_version": 2})
        self.assert_code("E_SYNC_LOAD_UNFINISHED", syncjoin.stage_export, self.computer.home, zip_path)


# --- helpers that build folders ---------------------------------------------------------------------

def history_line(home, seq):
    for path in store.history_paths(home):
        with open(path, "rb") as handle:
            for raw in handle:
                raw = raw.rstrip(b"\r\n")
                if raw and json.loads(raw.decode("utf-8"))["seq"] == seq:
                    return raw
    raise AssertionError("no line at %d" % seq)


def rewrite_history(home):
    """Write every history line again with other spacing: the same events, but no line the
    other copy holds, as in a folder whose history was written out again by another program."""
    for path in store.history_paths(home):
        with open(path, "rb") as handle:
            events = [json.loads(raw.decode("utf-8")) for raw in handle if raw.strip()]
        with open(path, "w", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event, separators=(", ", ": "), ensure_ascii=False) + "\n")


def import_copy(tmp, device, name, when):
    """A new folder holding an export of `device`, imported at `when`: its history, then one
    import event."""
    zip_path = os.path.join(tmp, name + ".zip")
    transfer.export_zip(device.home, zip_path, now=when)
    fresh = Device(os.path.join(tmp, name, "Etta")).init(when)
    out = transfer.import_zip(fresh.home, zip_path, now=when, cur=CUR)
    fresh.stamp(out["dirty"][-2:], when)        # the import's own day file and state
    return fresh


if __name__ == "__main__":
    unittest.main()
