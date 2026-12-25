"""Fixes from the pre-release review: the record, the platform and the command line.

Each test class says in its docstring which problem it guards against. The engine, quiz
and plan fixes are tested beside the code they change (test_engine_session, test_quizflow_*,
test_grading*, test_flows_core_*); these are the ones with no natural home there.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import chart, clock, constants, curriculum, settings, store, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

START = "2026-12-20T15:00:00Z"
SETTINGS = {"utc_offset_minutes": 0, "daily_goal_minutes": 30}
LEARNER = {"name": "Ada", "goal": "physics", "target": "astrophysics"}
QUIZ_ID = "q-20261220-150000-alg_001"


def at(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def day(n, hour=15):
    """An ISO time n days after START."""
    return (at(START) + timedelta(days=n, hours=hour - 15)).strftime("%Y-%m-%dT%H:%M:%SZ")


def saved_part(state):
    return {key: value for key, value in state.items()
            if not key.startswith("_") and key not in ("updated_at", "checksum")}


class HomeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-review-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = START
        self.addCleanup(self._restore_now, previous)
        store.init_home(self.home, SETTINGS, LEARNER)

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def commit_row(self, when, cid="alg_001", **fields):
        """One load-change-commit cycle, as one command would do it."""
        state = store.load(self.home)
        row = store.row(state, cid)
        row.update(fields)
        store.set_row(state, cid, row)
        store.commit(self.home, state, "test", {"cid": cid}, now=at(when))
        return state

    def etta(self, *argv, now=None):
        code, out = etta.run(["--home", self.home, "--now", now or START] + list(argv))
        return code, out

    def day_files(self):
        return store.history_paths(self.home)


class TailWithAHole(HomeCase):
    """Replaying the log after an older snapshot checks that no change is skipped."""

    def build_six_days(self):
        for n in range(1, 7):
            self.commit_row(day(n), cid="alg_%03d" % n, attempts=n)
        return store.load(self.home)

    def restore_old_snapshot(self, n):
        """Put the backup of day n back as state.json, newer on disk than every history file."""
        backup = self.path("backups", "state-%s.json" % day(n)[:10])
        shutil.copy(backup, self.path("state.json"))
        future = time.time() + 3600
        os.utime(self.path("state.json"), (future, future))

    def test_an_old_snapshot_with_changes_in_an_older_day_file_reads_every_file(self):
        final = self.build_six_days()
        self.restore_old_snapshot(2)            # seq 2; seq 3 sits in the day-3 file, outside the newest three
        loaded = store.load(self.home)
        self.assertEqual(saved_part(loaded), saved_part(final))
        self.assertNotIn("_log_gap", loaded)

    def test_a_real_hole_is_reported_and_never_folded_over(self):
        final = self.build_six_days()
        self.restore_old_snapshot(2)
        os.remove([path for path in self.day_files() if path.endswith(day(3)[:10] + ".jsonl")][0])
        loaded = store.load(self.home)
        self.assertEqual(loaded["_log_gap"], {"after_seq": 2, "unapplied": 4})
        self.assertNotIn("alg_004", loaded["concepts"], "nothing after the hole is applied")
        self.assertEqual(loaded["seq"], final["seq"], "the next save continues after the highest seq")
        code, status = self.etta("status", now=day(6, 18))
        self.assertEqual((code, status["log_gap"]), (0, {"after_seq": 2, "unapplied": 4}))
        code, doctor = self.etta("doctor", now=day(6, 18))
        self.assertIn("hole in the history log", doctor["home"]["state"])
        self.assertIs(doctor["healthy"], False)
        # the next save records the whole state, so the log can rebuild it again
        self.commit_row(day(6, 19), cid="alg_009", attempts=1)
        self.assertTrue(json.loads(open(self.day_files()[-1]).read().splitlines()[-1]).get("full"))
        self.assertNotIn("_log_gap", store.load(self.home))
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(store.load(self.home)))

    def test_past_a_hole_a_whole_state_event_is_a_new_start(self):
        self.build_six_days()
        before_hole = store.load(self.home)
        before_hole["_history_behind"] = True          # day 7's event records the whole state
        store.set_row(before_hole, "alg_007", dict(store.row(before_hole, "alg_007"), attempts=7))
        store.commit(self.home, before_hole, "test", {}, now=at(day(7)))
        final = store.load(self.home)
        self.restore_old_snapshot(2)
        os.remove([path for path in self.day_files() if path.endswith(day(3)[:10] + ".jsonl")][0])
        loaded = store.load(self.home)
        self.assertEqual(saved_part(loaded), saved_part(final))
        self.assertNotIn("_log_gap", loaded)

    def test_a_second_hole_after_a_whole_state_event_does_not_throw_that_event_away(self):
        # C069: with a hole on each side of a whole-state event, the load fell back to the
        # events before the first hole, and the next save made that smaller record the current
        # one, although the whole-state event alone holds everything up to its own change.
        self.build_six_days()
        with open(self.path("backups", "state-%s.json" % day(2)[:10]), "rb") as handle:
            old_snapshot = handle.read()
        before_hole = store.load(self.home)
        before_hole["_history_behind"] = True          # day 7's event records the whole state
        store.set_row(before_hole, "alg_007", dict(store.row(before_hole, "alg_007"), attempts=7))
        store.commit(self.home, before_hole, "test", {}, now=at(day(7)))
        for n in range(8, 11):
            self.commit_row(day(n), cid="alg_%03d" % n, attempts=n)
        with open(self.path("state.json"), "wb") as handle:
            handle.write(old_snapshot)                 # seq 2
        future = time.time() + 3600
        os.utime(self.path("state.json"), (future, future))
        for lost in (3, 9):
            os.remove([path for path in self.day_files() if path.endswith(day(lost)[:10] + ".jsonl")][0])
        loaded = store.load(self.home)
        self.assertEqual(loaded["_log_gap"], {"after_seq": 8, "unapplied": 2})
        self.assertEqual(sorted(loaded["concepts"]),
                         ["alg_%03d" % n for n in range(1, 9)], "everything up to the second hole")
        self.assertEqual(loaded["seq"], 10, "the next save continues after the highest seq")
        # The next save records what the history can vouch for, the whole-state event included.
        self.commit_row(day(10, 19), cid="alg_011", attempts=1)
        self.assertEqual(store.load(self.home)["concepts"]["alg_007"]["attempts"], 7)
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(store.load(self.home)))

    # C416: an event whose line still reads and still carries its number, and has lost its
    # patch, was folded in as a change of nothing: the load moved past it and said nothing.

    def drop_patch(self, n):
        """Take the patch out of the one event of day n's file. Returns the event's number."""
        (path,) = [path for path in self.day_files() if path.endswith(day(n)[:10] + ".jsonl")]
        with open(path, encoding="utf-8") as handle:
            (line,) = handle.read().splitlines()
        event = json.loads(line)
        del event["patch"]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(event, separators=(",", ":")) + "\n")
        return event["seq"]

    def test_an_event_without_its_patch_is_a_hole_the_load_never_folds_over(self):
        self.build_six_days()
        self.restore_old_snapshot(2)
        self.assertEqual(self.drop_patch(4), 4)
        loaded = store.load(self.home)
        self.assertEqual(loaded["_log_gap"], {"after_seq": 3, "unapplied": 3})
        self.assertEqual(sorted(loaded["concepts"]), ["alg_001", "alg_002", "alg_003"])
        self.assertEqual(loaded["seq"], 6, "the next save continues after the highest seq")
        code, doctor = self.etta("doctor", now=day(6, 18))
        self.assertIn("hole", doctor["home"]["state"])
        self.assertIs(doctor["healthy"], False)

    def test_past_an_event_without_its_patch_a_whole_state_event_is_a_new_start(self):
        # C069's rule holds for this kind of hole as for a lost line: what comes after a later
        # whole-state event can be replayed, and nothing is reported as lost.
        self.build_six_days()
        before_hole = store.load(self.home)
        before_hole["_history_behind"] = True          # day 7's event records the whole state
        store.set_row(before_hole, "alg_007", dict(store.row(before_hole, "alg_007"), attempts=7))
        store.commit(self.home, before_hole, "test", {}, now=at(day(7)))
        self.commit_row(day(8), cid="alg_008", attempts=8)
        final = store.load(self.home)
        self.restore_old_snapshot(2)
        self.drop_patch(4)
        loaded = store.load(self.home)
        self.assertEqual(saved_part(loaded), saved_part(final))
        self.assertNotIn("_log_gap", loaded)
        self.assertEqual(store.history_holes(self.home), [])


class ARepairNeverRestsOnAnEventWithoutItsPatch(HomeCase):
    """C416: with the patch of the newest lesson's event gone, `doctor` said healthy, the
    export said complete, a dry `rebuild` named no missing event, and `rebuild --apply`
    replaced the snapshot with a record in which the lesson had never been done."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.etta("placement", "skip", now=day(0, 16))[0], 0)
        self.assertEqual(self.etta("lesson", "start", "alg_001", now=day(1))[0], 0)
        self.assertEqual(self.etta("lesson", "done", "alg_001", now=day(1, 16))[0], 0)
        self.before = store.load(self.home)
        self.assertEqual(self.before["concepts"]["alg_001"]["lesson_done"], day(1)[:10])
        self.assertGreater(self.before["xp"]["total"], 0)
        path = self.day_files()[-1]
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        event = json.loads(lines[-1])
        self.assertEqual(event["type"], "lesson_done")
        del event["patch"]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines[:-1] + [json.dumps(event, separators=(",", ":"))]) + "\n")
        self.lost = event["seq"]

    def kept(self, state):
        return (state["concepts"]["alg_001"].get("lesson_done"), state["xp"]["total"])

    def test_doctor_finds_the_hole_and_the_export_is_not_complete(self):
        code, doctor = self.etta("doctor", now=day(2))
        self.assertIs(doctor["healthy"], False, doctor)
        self.assertEqual(doctor["home"]["state"], "ok", "the record itself is not affected")
        self.assertEqual(doctor["home"]["history_holes"]["count"], 1)
        self.assertIn("rebuild --apply", doctor["home"]["history_holes"]["note"])
        code, export = self.etta("export", now=day(2))
        self.assertEqual(code, 0, export)
        self.assertIs(export["complete"], False)
        self.assertIn({"missing": "history_events", "count": 1, "reason": transfer.REASON_MISSING_HISTORY},
                      export["left_out"])

    def test_a_dry_rebuild_says_the_history_holds_less_than_the_snapshot(self):
        code, looked = self.etta("rebuild", now=day(2))
        self.assertEqual((code, looked["identical"], looked["applied"]), (0, False, False), looked)
        self.assertEqual(looked["log_incomplete"], {"snapshot_ahead_by": 0, "missing_events": 1})
        self.assertIn("snapshot is the copy to trust", looked["note"])
        self.assertIn("rebuild --apply keeps the record as it stands", looked["note"])
        self.assertEqual(self.kept(store.load(self.home)), self.kept(self.before))

    def test_rebuild_apply_keeps_the_record_and_mends_the_history(self):
        code, mended = self.etta("rebuild", "--apply", now=day(2))
        self.assertEqual((code, mended["applied"]), (0, True), mended)
        self.assertEqual({key: mended["history_mended"][key] for key in ("lost_changes", "numbers")},
                         {"lost_changes": 1, "numbers": [[self.lost, self.lost]]})
        self.assertIn("holds what they did", mended["history_mended"]["say"])
        after = store.load(self.home)
        self.assertEqual(self.kept(after), self.kept(self.before), "the lesson is still done")
        self.assertEqual((after["seq"], after["concepts"], after["xp"]),
                         (self.before["seq"] + 1, self.before["concepts"], self.before["xp"]))
        self.assertIs(self.etta("doctor", now=day(2, 16))[1]["healthy"], True)
        code, again = self.etta("rebuild", now=day(2, 17))
        self.assertEqual((again["identical"], "log_incomplete" in again), (True, False))
        # The history alone now brings the whole record back.
        for name in ("state.json", "state.json.bak"):
            os.remove(self.path(name))
        shutil.rmtree(self.path("backups"))
        self.assertEqual(self.kept(store.load(self.home)), self.kept(self.before))

    def test_where_the_hole_is_not_mended_the_snapshot_is_still_never_replaced(self):
        # A week the folder's link marks as not held explains a hole, so nothing is mended
        # (bringing that week in fills it); the rebuild is refused as for a line cut short.
        from ettalib import partkeys, syncids
        week = partkeys.part_key(os.path.relpath(self.day_files()[-1], self.home).replace(os.sep, "/"))
        os.makedirs(self.path(".etta-sync"))
        with open(syncids.sync_path(self.home, syncids.BASE_FILE), "w", encoding="utf-8") as handle:
            json.dump({syncids.BASE_NOT_HELD: [week]}, handle)
        code, refused = self.etta("rebuild", "--apply", now=day(2))
        self.assertEqual((code, refused["code"]), (2, "E_LOG_INCOMPLETE"), refused)
        self.assertIn("Nothing was changed", refused["fix"])
        self.assertEqual(self.kept(store.load(self.home)), self.kept(self.before))


class OneCommandAtATime(HomeCase):
    """A save that would overwrite another command's change is refused."""

    def test_the_second_of_two_overlapping_commands_saves_nothing(self):
        first, second = store.load(self.home), store.load(self.home)
        store.set_row(first, "alg_001", dict(store.row(first, "alg_001"), attempts=1))
        store.commit(self.home, first, "test", {}, now=at(day(0, 16)))
        with open(self.path("state.json"), "rb") as handle:
            state_before = handle.read()
        lines_before = sum(len(open(path).read().splitlines()) for path in self.day_files())
        store.set_row(second, "alg_002", dict(store.row(second, "alg_002"), attempts=1))
        with self.assertRaises(EttaError) as caught:
            store.commit(self.home, second, "test", {}, now=at(day(0, 16)))
        self.assertEqual(caught.exception.code, "E_BUSY")
        self.assertIn("one Etta command at a time", caught.exception.fix)
        with open(self.path("state.json"), "rb") as handle:
            self.assertEqual(handle.read(), state_before)
        self.assertEqual(sum(len(open(path).read().splitlines()) for path in self.day_files()), lines_before)
        self.assertEqual(store.load(self.home)["concepts"]["alg_001"]["attempts"], 1)

    def test_doctor_flags_a_seq_written_twice(self):
        self.commit_row(day(0, 16), attempts=1)
        last = self.day_files()[-1]
        with open(last, encoding="utf-8") as handle:
            line = handle.read().splitlines()[-1]
        with open(last, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        self.assertEqual(store.repeated_seqs(self.home), [1])
        code, doctor = self.etta("doctor", now=day(0, 17))
        self.assertEqual(doctor["home"]["duplicate_seqs"], [1])
        self.assertIs(doctor["healthy"], False)


class MissingMarker(HomeCase):
    """A record whose etta.json went missing is found, opened and repaired."""

    def setUp(self):
        super().setUp()
        self.commit_row(day(0, 16), attempts=2)
        os.remove(self.path("etta.json"))

    def test_load_restores_the_marker_from_the_state(self):
        state = store.load(self.home)
        self.assertTrue(state["_marker_restored"])
        self.assertEqual(state["concepts"]["alg_001"]["attempts"], 2)
        with open(self.path("etta.json"), encoding="utf-8") as handle:
            marker = json.load(handle)
        self.assertEqual((marker["app"], marker["schema_version"], marker["created_at"]),
                         ("Etta", constants.SCHEMA_VERSION, START))

    def test_the_folder_is_still_found_and_the_reply_says_what_was_written(self):
        self.assertEqual([found["home"] for found in store.discover([self.tmp])], [self.home])
        code, out = etta.run(["--now", day(0, 17), "open", "--root", self.tmp])
        self.assertEqual((code, out["found"], out["marker_restored"]), (0, 1, True))
        self.assertIn("etta.json", out["dirty"])
        self.assertTrue(os.path.isfile(self.path("etta.json")))

    def test_init_points_back_to_the_record(self):
        os.remove(self.path("state.json"))       # only the log and backups are left
        with self.assertRaises(EttaError) as caught:
            store.init_home(self.home, SETTINGS, LEARNER)
        self.assertEqual(caught.exception.code, "E_ALREADY_INITIALIZED")
        self.assertIn("open --home", caught.exception.fix)
        self.assertNotIn("different folder", caught.exception.fix)

    def test_an_empty_folder_is_still_not_a_home(self):
        empty = os.path.join(self.tmp, "Other")
        os.makedirs(empty)
        with self.assertRaises(EttaError) as caught:
            store.load(empty)
        self.assertEqual(caught.exception.code, "E_NO_HOME")


class WorkingCopies(HomeCase):
    """What a bridged working copy (a copy in the sandbox of a folder the scripts cannot
    write) is told."""

    def test_export_counts_what_this_folder_does_not_hold(self):
        for n in range(1, 4):
            self.commit_row(day(n), attempts=n, last_quiz=QUIZ_ID)
        whole = transfer.export_bundle(self.home, store.load(self.home), at(day(3, 16)))
        # left_out is a list of named entries since the zip export (export version 4)
        missing = {item["missing"]: item["count"] for item in whole["left_out"] if "missing" in item}
        self.assertEqual(missing, {"quiz_records": 1})
        self.assertIs(whole["complete"], False)
        # a working copy: the state and today's day file only
        for path in self.day_files()[:-1]:
            os.remove(path)
        out = transfer.export_bundle(self.home, store.load(self.home), at(day(3, 16)))
        missing = {item["missing"]: item["count"] for item in out["left_out"] if "missing" in item}
        # C063: 3, not 2. The count left out the record's first event (seq 0), which is in one
        # of the day files removed here.
        self.assertEqual(missing, {"history_events": 3, "quiz_records": 1})
        # C414: this test once required "copy the learner's quizzes/ and history/" here; those
        # two folders do not make a working copy whole, so the warning asks for the whole folder.
        self.assertIn("needs the learner's whole Etta folder: copy all of it in (everything but .etta-sync/)",
                      out["warnings"][0])

    def test_an_unrecoverable_copy_is_told_to_fetch_the_history_not_to_init(self):
        for rel in ("state.json", "state.json.bak", "backups", "history"):
            if os.path.isdir(self.path(rel)):
                shutil.rmtree(self.path(rel))
            elif os.path.exists(self.path(rel)):
                os.remove(self.path(rel))
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        self.assertEqual(caught.exception.code, "E_STATE_UNRECOVERABLE")
        self.assertIn("copy the learner's whole history/ folder", caught.exception.fix)
        self.assertIn("never init", caught.exception.fix)
        self.assertNotIn("start again", caught.exception.fix)

    def test_a_headless_copy_is_told_the_same(self):
        for n in range(1, 4):
            self.commit_row(day(n), attempts=n)
        for rel in ("state.json", "state.json.bak"):
            os.remove(self.path(rel))
        shutil.rmtree(self.path("backups"))
        for path in self.day_files()[:-1]:
            os.remove(path)
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        self.assertEqual(caught.exception.code, "E_STATE_UNRECOVERABLE")
        self.assertIn("copy the learner's whole history/ folder", caught.exception.fix)

    def test_a_missing_quiz_record_names_the_file_to_copy(self):
        with self.assertRaises(EttaError) as caught:
            store.load_quiz_record(self.home, QUIZ_ID)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_QUIZ")
        self.assertIn("working on a copy", caught.exception.fix)
        self.assertIn("quizzes/2026-12/%s.json" % QUIZ_ID, caught.exception.fix)

    def test_a_new_day_file_on_a_day_that_already_has_events_is_warned_about(self):
        self.commit_row(day(1, 9), attempts=1)            # the learner's day file for day 1
        today_file = self.day_files()[-1]
        os.remove(today_file)                              # a working copy made without it
        state = self.commit_row(day(1, 10), attempts=2)
        self.assertEqual(len(state["_warnings"]), 1)
        self.assertIn("instead of copying it over", state["_warnings"][0])
        # an ordinary first change of a new day is not warned about
        state = self.commit_row(day(2, 9), attempts=3)
        self.assertNotIn("_warnings", state)

    def test_the_warning_reaches_the_reply(self):
        self.commit_row(day(1, 9), attempts=1)
        os.remove(self.day_files()[-1])
        note = os.path.join(self.tmp, "note.json")
        with open(note, "w", encoding="utf-8") as handle:
            json.dump({"text": "likes pictures"}, handle)
        code, out = self.etta("note", "--file", note, now=day(1, 10))
        self.assertEqual(code, 0, out)
        self.assertIn("instead of copying it over", out["warnings"][0])


class TimeZones(unittest.TestCase):
    """With no time-zone data at all, the fix names --utc-offset."""

    def test_no_zone_data_says_to_pass_an_offset(self):
        with mock.patch.object(clock, "ZoneInfo", None):
            error = settings.bad_zone("Europe/London")
        self.assertIn("no time-zone data", error.message)
        self.assertIn("--utc-offset", error.fix)
        self.assertIn("daylight saving will not be followed", error.fix)

    def test_an_unknown_name_with_zone_data_keeps_the_old_advice(self):
        if not settings.zone_data():
            self.skipTest("this machine has no time-zone data")
        error = settings.bad_zone("Mars/Olympus")
        self.assertIn("IANA name", error.fix)


class IsolatedPython(unittest.TestCase):
    """The engine finds its own library under python3 -I (no script folder on sys.path)."""

    def test_selfcheck_runs_isolated_from_another_folder(self):
        work = tempfile.mkdtemp(prefix="etta-isolated-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        done = subprocess.run([sys.executable, "-I", "-B", os.path.join(_paths.SCRIPTS_DIR, "etta.py"),
                               "selfcheck"], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        out = json.loads(done.stdout.decode("utf-8"))
        self.assertIs(out["passed"], True)


class StatusDates(HomeCase):
    """next_review is never a date already past; what is due now is counted."""

    def test_next_review_is_the_first_day_after_today(self):
        state = store.load(self.home)
        for cid, due in (("alg_001", day(-2)[:10]), ("alg_002", day(0)[:10]), ("alg_003", day(3)[:10]),
                         ("alg_004", day(9)[:10])):
            store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9, due=due))
        store.commit(self.home, state, "test", {}, now=at(day(0, 16)))
        code, status = self.etta("status", now=day(0, 17))
        self.assertEqual((status["next_review"], status["due_now"]), (day(3)[:10], 2))


class ChartKeys(unittest.TestCase):
    """A key a chart does not know is reported, never silently replaced by a default."""

    def test_a_misspelled_key_is_named_with_the_known_keys(self):
        spec, problems, _ = chart.check({"funcs": [{"expr": "x^2"}], "domian": [0, 4]})
        self.assertIsNotNone(spec)
        self.assertEqual(len(problems), 1)
        self.assertIn('"domian"', problems[0])
        self.assertIn("domain", problems[0].split("known keys")[1])
        with self.assertRaises(EttaError) as caught:
            chart.parse_spec({"funcs": [{"expr": "x^2"}], "domian": [0, 4]}, strict=True)
        self.assertEqual(caught.exception.code, "E_BAD_CHART")

    def test_keys_inside_functions_and_series_are_checked_too(self):
        _, problems, _ = chart.check({"funcs": [{"expr": "x", "lable": "line"}]})
        self.assertIn('function 1: unknown key "lable"', problems[0])
        _, problems, _ = chart.check({"kind": "line", "data": [{"points": [[0, 1]], "color": "red"}]})
        self.assertIn('series 1: unknown key "color"', problems[0])

    def test_a_spec_with_only_known_keys_has_no_problems(self):
        _, problems, _ = chart.check({"title": "t", "xlabel": "x", "ylabel": "y", "domain": [-1, 1],
                                      "range": [0, 1], "funcs": [{"expr": "x^2", "label": "p"}]})
        self.assertEqual(problems, [])


NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
                "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20}


class ReadmeCounts(unittest.TestCase):
    """The README's counts of concepts, subjects and projects are those of the built data."""

    def number(self, text):
        return int(text) if text.isdigit() else NUMBER_WORDS[text.lower()]

    def test_the_readme_states_the_shipped_counts(self):
        with open(os.path.join(_paths.PLUGIN_DIR, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        cur = curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum"))
        word = r"(\d+|%s)" % "|".join(NUMBER_WORDS)
        stated = {"concepts": re.findall(word + r" concepts", readme, re.I),
                  "subjects": re.findall(word + r" subjects", readme, re.I),
                  "projects": re.findall(word + r" projects", readme, re.I)}
        actual = {"concepts": len(cur.ids()), "subjects": len(cur.domains()), "projects": len(cur.projects())}
        for kind, found in stated.items():
            self.assertTrue(found, "the README no longer states how many %s there are" % kind)
            for text in found:
                self.assertEqual(self.number(text), actual[kind], "README: %s %s" % (text, kind))


PUBLIC_DIR = os.path.join(os.path.dirname(_paths.PLUGIN_DIR), "public")


class PublicPageCounts(unittest.TestCase):
    """C323: the public repository's README and index state how large the course is, in
    whole and subject by subject. They were written by hand in that repository alone, and one
    count stayed wrong through two releases. The pages are kept in public/ now, and every
    number they state about the course is held to the built curriculum."""

    @classmethod
    def setUpClass(cls):
        cur = curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum"))
        cls.cur = cur
        cls.subjects = []
        for item in cur.domains():
            cls.subjects.append({
                "domain": item["domain"], "name": item["display_name"], "phase": item["phase"],
                "concepts": item["n_concepts"],
                "sections": [(module["title"], module["n"]) for module in item["modules"]],
                "projects": [project["t"] for project in cur.projects().values() if project["d"] == item["domain"]]})
        ids = cur.ids()
        cls.totals = {
            "concepts": len(ids), "subjects": len(cls.subjects),
            "sections": sum(len(subject["sections"]) for subject in cls.subjects),
            "objectives": sum(len(cur.concept(cid)["learning_objectives"]) for cid in ids),
            "mistakes": sum(len(cur.concept(cid)["error_patterns"]) for cid in ids),
            "links": sum(len(cur.prereqs(cid)) for cid in ids),
            "projects": len(cur.projects())}
        with open(os.path.join(PUBLIC_DIR, "README.md"), encoding="utf-8") as handle:
            cls.readme = handle.read()
        with open(os.path.join(PUBLIC_DIR, "index.md"), encoding="utf-8") as handle:
            cls.index = handle.read()

    @staticmethod
    def said(number):
        """A count as the pages write it: 1,650."""
        return "{:,}".format(number)

    def word(self, number):
        """A small count as a word, as the pages write the number of subjects."""
        (word,) = [word for word, value in NUMBER_WORDS.items() if value == number]
        return word

    def test_the_built_curriculum_was_read(self):
        self.assertGreater(self.totals["concepts"], 500)
        self.assertEqual(sum(subject["concepts"] for subject in self.subjects), self.totals["concepts"])
        self.assertEqual(sum(len(subject["projects"]) for subject in self.subjects), self.totals["projects"])
        self.assertEqual(sum(count for subject in self.subjects for _title, count in subject["sections"]),
                         self.totals["concepts"])

    def test_the_readme_states_the_size_of_the_course(self):
        totals, said = self.totals, self.said
        for line in (
                "| **%s** concepts |" % said(totals["concepts"]),
                "| **%s** subjects in **%s** sections |" % (said(totals["subjects"]), said(totals["sections"])),
                "| **%s** learning objectives |" % said(totals["objectives"]),
                "| **%s** named mistakes |" % said(totals["mistakes"]),
                "| **%s** prerequisite links |" % said(totals["links"]),
                "| **%s** projects |" % said(totals["projects"]),
                "%s concepts in %s subjects, from algebra to astrophysics, with %s projects."
                % (said(totals["concepts"]), self.word(totals["subjects"]), said(totals["projects"])),
                "### The %s subjects\n" % self.word(totals["subjects"]),
                "| | **All %s** | **%s** | | **%s** | **%s** |"
                % (self.word(totals["subjects"]), said(totals["concepts"]), said(totals["sections"]),
                   said(totals["projects"])),
                "Every one of the %s concepts is written out the same way." % said(totals["concepts"])):
            self.assertIn(line, self.readme)
        # Each count is stated nowhere with another number: every "N concepts in", "N learning
        # objectives" and the like in the page is the one above.
        for pattern, key in ((r"\*\*([\d,]+)\*\* concepts \|", "concepts"),
                             (r"([\d,]+) concepts in ", "concepts"),
                             (r"one of the ([\d,]+) concepts", "concepts"),
                             (r"\*\*([\d,]+)\*\* learning objectives", "objectives"),
                             (r"\*\*([\d,]+)\*\* named mistakes", "mistakes"),
                             (r"\*\*([\d,]+)\*\* prerequisite links", "links"),
                             (r"\*\*([\d,]+)\*\* sections", "sections"),
                             (r"with ([\d,]+) projects\.", "projects")):
            found = re.findall(pattern, self.readme)
            self.assertTrue(found, pattern)
            self.assertEqual(set(found), {said(totals[key])}, pattern)

    def test_the_readme_states_three_objectives_a_concept_only_while_that_is_so(self):
        self.assertIn("learning objectives | three per concept:", self.readme)
        self.assertEqual({len(self.cur.concept(cid)["learning_objectives"]) for cid in self.cur.ids()}, {3})

    def test_the_readme_counts_each_stage(self):
        by_phase = {}
        for subject in self.subjects:
            by_phase[subject["phase"]] = by_phase.get(subject["phase"], 0) + subject["concepts"]
        self.assertEqual(sorted(by_phase), [1, 2, 3, 4])
        self.assertIn("By stage: foundations %d, calculus and higher math %d, physics %d, astrophysics %d.\n"
                      % tuple(by_phase[phase] for phase in (1, 2, 3, 4)), self.readme)

    def test_the_readme_states_each_subjects_counts_in_the_path_and_the_table(self):
        labels = re.findall(r'\["([^"\]]+)<br/>(\d+) concepts"\]', self.readme)
        self.assertEqual([(name.replace("<br/>", " "), int(count)) for name, count in labels],
                         [(subject["name"], subject["concepts"]) for subject in self.subjects],
                         "the path's boxes, in course order")
        rows = re.findall(r"^\| (\d+) \| \*\*([^*|]+)\*\* \| (\d+) \| `[^`|]*` \| (\d+) \| (\d+) \|$",
                          self.readme, re.M)
        self.assertEqual([(int(place), name, int(concepts), int(sections), int(projects))
                          for place, name, concepts, sections, projects in rows],
                         [(place, subject["name"], subject["concepts"], len(subject["sections"]),
                           len(subject["projects"])) for place, subject in enumerate(self.subjects, start=1)])

    def test_the_readme_lays_out_each_subject_as_the_curriculum_has_it(self):
        opened = re.findall(r"<details>\n<summary><b>([^<]+)</b> · (\d+) concepts · (\d+) sections · (\d+) projects"
                            r"</summary>\n(.*?)\n</details>", self.readme, re.S)
        self.assertEqual([name for name, _c, _s, _p, _body in opened], [subject["name"] for subject in self.subjects])
        for subject, (name, concepts, sections, projects, body) in zip(self.subjects, opened):
            with self.subTest(subject=name):
                self.assertEqual((int(concepts), int(sections), int(projects)),
                                 (subject["concepts"], len(subject["sections"]), len(subject["projects"])))
                listed = re.findall(r"^\| (\d+) \| ([^|]+) \| `[^`|]*` (\d+) \|$", body, re.M)
                self.assertEqual([(int(place), title, int(count)) for place, title, count in listed],
                                 [(place, title, count)
                                  for place, (title, count) in enumerate(subject["sections"], start=1)])
                named = body.split("\nProjects:\n", 1)[1]
                self.assertEqual(re.findall(r"^- (.+)$", named, re.M), subject["projects"])

    def test_the_index_states_the_shipped_counts(self):
        self.assertIn("The curriculum, %s concepts and %s projects:\n"
                      % (self.said(self.totals["concepts"]), self.said(self.totals["projects"])), self.index)
        table = self.index.split("The curriculum, ", 1)[1].split("\n\n", 2)[1]
        rows = re.findall(r"^\| `([a-z_]+)\.json` \| (\d+) \| (\d+) \|$", table, re.M)
        self.assertEqual([(name, int(concepts), int(projects)) for name, concepts, projects in rows],
                         [(self.file_of(subject["domain"]), subject["concepts"], len(subject["projects"]))
                          for subject in self.subjects])

    def test_the_public_pages_say_nothing_of_testing(self):
        # The owner's rule: tests, simulations, bug reports and remarks on what has or has not
        # happened are for this repository. The public pages hold what helps a person use Etta.
        said = re.compile(r"\{\{tests\}\}|\btest (suite|run)|\btests\b|\b(is|not|un) ?tested\b|\bsimulations\b|\baudit"
                          r"|\bbugs?\b|\bmeasured\b|only the first steps", re.I)
        for name in sorted(os.listdir(PUBLIC_DIR)):
            with open(os.path.join(PUBLIC_DIR, name), encoding="utf-8") as handle:
                self.assertEqual([line for line in handle if said.search(line)], [], name)

    def test_the_version_is_left_for_the_release_to_fill_in(self):
        # The figure that changes with every release is written as {{version}}, and tools/release.py
        # fills it in. A page that stated it as a number would be wrong from the next release on.
        self.assertEqual(self.readme.count("This is version {{version}}."), 1)
        self.assertEqual(self.readme.count("{{version}}"), 1)
        for name in sorted(os.listdir(PUBLIC_DIR)):
            with open(os.path.join(PUBLIC_DIR, name), encoding="utf-8") as handle:
                text = handle.read()
            with self.subTest(page=name):
                self.assertEqual(re.findall(r"\b\d+\.\d+\.\d+\b", text), [], "a full version number")
                self.assertEqual(sorted(set(re.findall(r"\{\{[^{}]*\}\}", text)) - {"{{version}}"}), [])
        # The version the release fills in is the engine's own.
        with open(os.path.join(_paths.PLUGIN_DIR, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["version"], constants.SKILL_VERSION)

    @staticmethod
    def file_of(domain):
        """The name of the built file that holds a subject, without its ending."""
        folder = os.path.join(_paths.DATA_DIR, "curriculum")
        for name in sorted(os.listdir(folder)):
            if name == "index.json" or not name.endswith(".json"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                if json.load(handle).get("domain") == domain:
                    return name[:-len(".json")]
        raise AssertionError("no built file holds the subject %s" % domain)


if __name__ == "__main__":
    unittest.main()
