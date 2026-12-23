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
        self.assertIn("copy the learner's quizzes/ and history/", out["warnings"][0])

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


if __name__ == "__main__":
    unittest.main()
