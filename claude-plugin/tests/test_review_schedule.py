"""Fixes from the third review: the review schedule and the time zone offset setting.

EarlyPass and EarlyPassOnTheCommandLine: a passed quiz taken before the due date never
brings the next review sooner than it already was (sm2.update_etta2), with the cases that
must keep coming back sooner. OffsetWhileAZoneIsSet: `set utc_offset_minutes` is refused
while a stored time zone decides the local day, where it used to report a change that
changed nothing.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import clock, constants as C, settings, sm2, store  # noqa: E402

TODAY = date(2026, 12, 20)


def days_from_today(n):
    return (TODAY + timedelta(days=n)).isoformat()


def held_row(interval, days_held, **fields):
    """A completed concept quizzed `days_held` days ago, when it was given `interval` days."""
    base = {"mastery": 0.9, "ease": 2.5, "interval": interval, "streak": 1, "attempts": 2,
            "last_attempt": days_from_today(-days_held), "last_correct": days_from_today(-days_held),
            "due": days_from_today(interval - days_held), "lesson_done": days_from_today(-days_held - 40)}
    base.update(fields)
    return base


def update(row, n_correct=5, n_total=5, felt=None, mastery_after=0.9, today=TODAY, **more):
    fields, _ = sm2.update_etta2(row, n_correct, n_total, felt, today, mastery_after, **more)
    return fields


class EarlyPass(unittest.TestCase):
    """A pass before the due date keeps at least the days the review had left."""

    def test_a_pass_one_day_into_thirty_keeps_the_old_date(self):
        # The fault as reported: this used to give 6 days.
        row = held_row(30, 1)
        fields = update(row)
        self.assertEqual((fields["interval"], fields["due"]), (29, row["due"]))

    def test_a_pass_one_day_into_180_keeps_the_old_date(self):
        row = held_row(180, 1, ease=2.7, streak=4)
        fields = update(row)
        self.assertEqual((fields["interval"], fields["due"]), (179, row["due"]))

    def test_no_early_pass_brings_the_review_sooner(self):
        for interval in (2, 6, 15, 30, 84, 180):
            for days_held in range(1, interval):
                for ease in (C.EASE_MIN, 2.5, C.EASE_MAX):
                    row = held_row(interval, days_held, ease=ease)
                    fields = update(row)
                    self.assertGreaterEqual(fields["due"], row["due"], (interval, days_held, ease))
                    self.assertLessEqual(fields["interval"], C.INTERVAL_MAX)

    def test_growth_from_the_days_held_still_counts_when_it_is_longer(self):
        # 20 days held grow to 50, which is later than the 10 days left.
        self.assertEqual(update(held_row(30, 20))["interval"], 50)

    def test_ease_and_streak_are_as_after_any_other_pass(self):
        fields = update(held_row(30, 1))
        self.assertEqual((fields["ease"], fields["streak"], fields["attempts"]), (2.5, 2, 3))
        self.assertEqual((fields["last_attempt"], fields["last_correct"]), (TODAY.isoformat(),) * 2)

    def test_there_is_still_no_expert_push_before_the_due_date(self):
        fields = update(held_row(10, 1), mastery_after=0.97)
        self.assertEqual(fields["interval"], 9)

    def test_the_day_may_be_given_as_text(self):
        row = held_row(30, 1)
        self.assertEqual(update(row, today=TODAY.isoformat()), update(row))

    def test_a_lesson_finished_on_the_day_of_the_last_quiz_or_before_is_not_a_reteach(self):
        for lesson_done in (days_from_today(-1), days_from_today(-9), None):
            row = held_row(30, 1, lesson_done=lesson_done)
            self.assertEqual(update(row)["due"], row["due"], lesson_done)

    def test_a_lesson_finished_after_the_day_of_the_quiz_is_not_a_reteach(self):
        # C081: a quiz graded again later (quiz amend) is worked out for its own day. A lesson
        # finished again since then came after the quiz, so it says nothing about how the
        # concept stood when the quiz was taken; it used to bring the review back in 6 days.
        for lesson_done in (days_from_today(1), days_from_today(30)):
            row = held_row(30, 1, lesson_done=lesson_done)
            self.assertEqual(update(row)["due"], row["due"], lesson_done)
        # finished again on the day of the quiz itself, after an earlier quiz: still a reteach
        row = held_row(30, 2, lesson_done=days_from_today(0))
        self.assertEqual(update(row)["due"], days_from_today(5))

    def test_a_date_out_of_range_is_held_to_the_longest_interval(self):
        row = held_row(30, 1, due=days_from_today(400))
        self.assertEqual(update(row)["interval"], C.INTERVAL_MAX)

    # The cases that must keep coming back sooner, as they did before.

    def test_a_pass_that_felt_hard_comes_back_sooner(self):
        fields = update(held_row(30, 1), felt="hard")
        self.assertEqual((fields["interval"], fields["due"]), (C.FIRST_GROWTH_DAYS, days_from_today(6)))

    def test_a_pass_after_the_lesson_was_taken_again_comes_back_sooner(self):
        fields = update(held_row(30, 2, lesson_done=days_from_today(-1)))
        self.assertEqual((fields["interval"], fields["due"]), (5, days_from_today(5)))

    def test_a_placed_concept_starts_at_the_first_interval(self):
        # Placement gives a date about two months out that no quiz earned.
        placed = held_row(1, 1, attempts=0, streak=0, seeded=True, last_attempt=None, last_correct=None,
                          lesson_done=None, due=days_from_today(C.SEED_REVIEW_DAYS - 1))
        fields = update(placed, n_correct=6, n_total=6)
        self.assertEqual((fields["interval"], fields["due"]), (C.FIRST_GROWTH_DAYS, days_from_today(6)))

    def test_a_miss_comes_back_sooner(self):
        self.assertEqual(update(held_row(30, 10), n_correct=1)["interval"], C.INTERVAL_MIN)   # failed
        self.assertEqual(update(held_row(30, 10), n_correct=3)["interval"], 5)                # a near miss: half

    def test_a_near_miss_before_the_due_date_never_moves_the_review_later(self):
        # C080: 3 of 5 with 20 days left of a 180-day interval used to give 80 days (half of
        # the 160 held), 60 days later than the date already set.
        row = held_row(180, 160)
        fields = update(row, n_correct=3)
        self.assertEqual((fields["interval"], fields["due"]), (20, row["due"]))
        self.assertEqual((fields["streak"], fields["ease"]), (0, 2.3))
        for interval in (2, 6, 15, 30, 84, 180):
            for days_held in range(1, interval):
                for n_correct in (0, 1, 2, 3):
                    row = held_row(interval, days_held)
                    due = update(row, n_correct=n_correct)["due"]
                    self.assertLessEqual(due, row["due"], (interval, days_held, n_correct))

    def test_a_near_miss_is_still_half_the_days_held_when_that_is_sooner(self):
        # C080: the halving stays. 90 days into 180 it is 45 days, sooner than the 90 left; on
        # the due date itself it is half the interval.
        self.assertEqual(update(held_row(180, 90), n_correct=3)["interval"], 45)
        self.assertEqual(update(held_row(180, 120), n_correct=3)["interval"], 60)
        self.assertEqual(update(held_row(180, 180), n_correct=3)["interval"], 90)
        self.assertEqual(update(held_row(180, 200), n_correct=3)["interval"], 90)

    def test_a_pass_that_leaves_mastery_under_the_gate_comes_back_tomorrow(self):
        fields = update(held_row(30, 1), mastery_after=0.7)
        self.assertEqual((fields["interval"], fields["due"]), (C.INTERVAL_MIN, days_from_today(1)))

    # What the rule must leave alone.

    def test_a_review_on_or_after_its_due_date_is_scheduled_as_before(self):
        self.assertEqual(update(held_row(6, 6))["interval"], 15)
        self.assertEqual(update(held_row(6, 9))["interval"], 15)
        self.assertEqual(update(held_row(6, 6), mastery_after=0.97)["interval"], C.EXPERT_MIN_INTERVAL_DAYS)

    def test_a_second_quiz_on_the_same_day_is_scheduled_as_before(self):
        # After an ordinary first quiz of the day, and after a milestone slip (interval 3, due tomorrow).
        again = held_row(30, 0)
        fields = update(again)
        self.assertEqual((fields["interval"], fields["due"], fields["streak"]), (30, again["due"], 1))
        slipped = held_row(3, 0, due=days_from_today(1))
        fields = update(slipped)
        self.assertEqual((fields["interval"], fields["due"], fields["streak"]), (3, days_from_today(3), 1))


def questions(start, count):
    return [{"type": "fill_in_blank", "prompt": "What is %d plus 1?" % n, "blanks": [str(n + 1)],
             "is_transfer": n == start} for n in range(start, start + count)]


class CommandLineCase(unittest.TestCase):
    """A learner folder driven through the command line's own dispatcher (etta.run)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-review-schedule-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        # etta.run puts --now in ETTA_NOW; leave the variable as it was found.
        self.addCleanup(self._restore_now, os.environ.pop("ETTA_NOW", None))

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def run_etta(self, now, *argv):
        return etta.run(["--home", self.home, "--now", now] + [str(arg) for arg in argv])

    def etta(self, now, *argv):
        code, out = self.run_etta(now, *argv)
        self.assertEqual(code, 0, out)
        return out

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return path

    def sit(self, day, concept, kind, sheet, felt=None):
        """One quiz on `day`, every answer right: quiz new, quiz submit, quiz record."""
        now = day + "T10:05:00Z"
        # C325: the warning this quiz draws is accepted.
        self.etta(now, "quiz", "new", "--accept-warnings",
                  concept, "--kind", kind, "--file", self.write("quiz.json", sheet))
        answers = {"q%d" % n: question["blanks"][0] for n, question in enumerate(sheet, 1)}
        self.etta(now, "quiz", "submit", "--file", self.write("answers.json", answers))
        return self.etta(now, "quiz", "record", *(["--felt", felt] if felt else []))

    def row(self, concept):
        return store.row(store.load(self.home), concept)


class EarlyPassOnTheCommandLine(CommandLineCase):
    """The everyday case: a concept at 30 days, and one more quiz the learner asked for the next day."""

    def thirty_days(self):
        self.etta("2026-01-01T10:00:00Z", "init")
        self.etta("2026-01-01T10:00:00Z", "placement", "skip")
        self.sit("2026-01-01", "alg_001", "testout", questions(0, 6))
        self.sit("2026-01-07", "alg_001", "review", questions(10, 5))
        row = self.row("alg_001")
        self.assertEqual((row["interval"], row["due"]), (30, "2026-02-06"))

    def test_extra_practice_the_next_day_keeps_the_review_date(self):
        self.thirty_days()
        reply = self.sit("2026-01-08", "alg_001", "review", questions(20, 5))
        row = self.row("alg_001")
        self.assertEqual((row["interval"], row["due"], row["streak"]), (29, "2026-02-06", 3))
        self.assertIn("February 6", reply["say"])

    def test_extra_practice_that_felt_hard_comes_back_sooner(self):
        self.thirty_days()
        self.sit("2026-01-08", "alg_001", "review", questions(20, 5), felt="hard")
        row = self.row("alg_001")
        self.assertEqual((row["interval"], row["due"]), (6, "2026-01-14"))

    def test_a_quiz_after_the_lesson_was_taken_again_comes_back_sooner(self):
        self.thirty_days()
        self.etta("2026-01-08T09:00:00Z", "lesson", "start", "alg_001")
        self.assertTrue(self.etta("2026-01-08T09:20:00Z", "lesson", "done", "alg_001")["again"])
        self.sit("2026-01-09", "alg_001", "review", questions(20, 5))
        row = self.row("alg_001")
        self.assertEqual((row["interval"], row["due"]), (5, "2026-01-14"))

    def test_a_placed_concept_starts_at_six_days_on_its_first_quiz(self):
        self.etta("2026-01-01T10:00:00Z", "init")
        self.etta("2026-01-01T10:00:00Z", "placement", "skip")
        self.sit("2026-01-01", "alg_006", "testout", questions(0, 6))
        placed = self.row("alg_002")
        self.assertEqual((placed["attempts"], placed["due"]), (0, "2026-03-02"))
        self.sit("2026-01-02", "alg_002", "check", questions(100, 6))
        row = self.row("alg_002")
        self.assertEqual((row["interval"], row["due"]), (6, "2026-01-08"))


class OffsetWhileAZoneIsSet(CommandLineCase):
    """At 02:00 UTC on January 10 it is January 9 in New York and January 10 in Tokyo."""

    NOW = "2026-01-10T02:00:00Z"

    def with_zone(self):
        """A folder whose stored time zone is New York (stored directly, so the test also
        runs where this machine has no time-zone data)."""
        self.etta(self.NOW, "init", "--utc-offset", -300)
        state = store.load(self.home)
        state["settings"]["tz"] = "America/New_York"
        store.commit(self.home, state, "test_setup", {}, clock.parse_iso(self.NOW))

    def settings(self):
        return store.load(self.home)["settings"]

    def today(self):
        return self.etta(self.NOW, "status")["today"]

    def test_the_offset_is_refused_while_the_zone_decides_the_day(self):
        if settings.zone_offset_minutes("America/New_York", clock.parse_iso(self.NOW)) is None:
            self.skipTest("this machine has no time-zone data")
        self.with_zone()
        before, seq = self.settings(), store.load(self.home)["seq"]
        self.assertEqual(self.today(), "2026-01-09")
        code, out = self.run_etta(self.NOW, "set", "utc_offset_minutes", 540)
        self.assertNotEqual(code, 0)
        self.assertEqual((out["ok"], out["code"]), (False, "E_BAD_SETTING"))
        self.assertIn("America/New_York", out["message"])
        self.assertIn("set tz none, then set utc_offset_minutes", out["fix"])
        self.assertIn("Nothing was changed", out["fix"])
        self.assertEqual((self.settings(), store.load(self.home)["seq"]), (before, seq))
        self.assertEqual(self.today(), "2026-01-09")
        # An offset out of range is refused as before.
        self.assertEqual(self.run_etta(self.NOW, "set", "utc_offset_minutes", 9000)[1]["code"], "E_BAD_SETTING")

    def test_the_two_ways_the_refusal_names_both_work(self):
        if settings.zone_offset_minutes("Asia/Tokyo", clock.parse_iso(self.NOW)) is None:
            self.skipTest("this machine has no time-zone data")
        self.with_zone()
        self.assertEqual(self.etta(self.NOW, "set", "tz", "Asia/Tokyo")["value"], "Asia/Tokyo")
        self.assertEqual((self.settings()["utc_offset_minutes"], self.today()), (540, "2026-01-10"))
        self.etta(self.NOW, "set", "tz", "none")
        self.assertEqual(self.etta(self.NOW, "set", "utc_offset_minutes", -300)["value"], -300)
        self.assertEqual((self.settings()["tz"], self.today()), (None, "2026-01-09"))

    def test_the_offset_is_taken_when_the_stored_zone_cannot_be_used_here(self):
        # As on Python 3.8 or a machine with no time-zone data: there the clock reads the offset.
        self.with_zone()
        with mock.patch.object(clock, "ZoneInfo", None):
            self.assertEqual(self.today(), "2026-01-09")
            self.assertEqual(self.etta(self.NOW, "set", "utc_offset_minutes", 540)["value"], 540)
            self.assertEqual(self.today(), "2026-01-10")
        self.assertEqual(self.settings()["tz"], "America/New_York", "the zone name is kept")

    def test_the_offset_is_taken_when_no_zone_is_stored(self):
        self.etta(self.NOW, "init", "--utc-offset", -300)
        self.assertEqual(self.today(), "2026-01-09")
        self.assertEqual(self.etta(self.NOW, "set", "utc_offset_minutes", 540)["value"], 540)
        self.assertEqual(self.today(), "2026-01-10")


if __name__ == "__main__":
    unittest.main()
