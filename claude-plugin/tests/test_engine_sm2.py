"""sm2.py: the desktop app's SM-2 table (its fixtures) and every branch of the engine's update (SPEC-2 2.2)."""

import unittest
from datetime import date

import test_engine_support  # noqa: F401  (puts the scripts folder on sys.path)
from ettalib import constants as C
from ettalib import sm2

TODAY = date(2026, 12, 20)
YESTERDAY = "2026-12-19"


def row(**fields):
    base = {"mastery": 0.0, "ease": 2.5, "interval": 1, "due": None, "last_correct": None,
            "last_attempt": None, "attempts": 0, "streak": 0}
    base.update(fields)
    return base


class RustSm2Fixtures(unittest.TestCase):
    """The SM-2 table's tests from the desktop app (adaptive/sm2.rs); the engine uses the same table."""

    def test_sm2_failed_resets_and_drops_ease(self):
        ease, interval = sm2.apply("failed", 2.5, 30)
        self.assertEqual(interval, 1)
        self.assertAlmostEqual(ease, 2.3, delta=1e-9)

    def test_sm2_ease_floor_enforced(self):
        ease, _ = sm2.apply("failed", 1.35, 10)
        self.assertGreaterEqual(ease, C.EASE_MIN)
        self.assertAlmostEqual(ease, C.EASE_MIN, delta=1e-9)

    def test_sm2_easy_raises_ease_capped(self):
        ease, _ = sm2.apply("easy", 2.5, 6)
        self.assertAlmostEqual(ease, 2.6, delta=1e-9)
        capped, _ = sm2.apply("easy", 3.45, 6)
        self.assertLessEqual(capped, C.EASE_MAX)
        self.assertAlmostEqual(capped, C.EASE_MAX, delta=1e-9)

    def test_sm2_interval_capped_at_180(self):
        interval, ease = 120, 3.0
        for _ in range(10):
            _, interval = sm2.apply("good", ease, interval)
            self.assertLessEqual(interval, C.INTERVAL_MAX)
        self.assertEqual(interval, C.INTERVAL_MAX)

    def test_sm2_initial_graduation_one_to_six(self):
        _, first = sm2.apply("good", 2.5, 1)
        self.assertEqual(first, C.FIRST_GROWTH_DAYS)
        _, second = sm2.apply("good", 2.5, first)
        self.assertEqual(second, 15)


class ApplyAndGrow(unittest.TestCase):
    def test_hard_grows_by_the_lowered_ease(self):
        ease, interval = sm2.apply("hard", 2.5, 10)
        self.assertAlmostEqual(ease, 2.3)
        self.assertEqual(interval, 23)

    def test_easy_grows_by_the_raised_ease(self):
        ease, interval = sm2.apply("easy", 2.5, 10)
        self.assertAlmostEqual(ease, 2.6)
        self.assertEqual(interval, 26)

    def test_grow_rounds_half_away_from_zero(self):
        self.assertEqual(sm2.grow(3, 2.5), 8)    # 7.5 -> 8 (Python's round() would give 8 too)
        self.assertEqual(sm2.grow(5, 2.5), 13)   # 12.5 -> 13 (Python's round() gives 12)
        self.assertEqual(sm2.grow(7, 1.5), 11)   # 10.5 -> 11 (Python's round() gives 10)

    def test_grow_bounds(self):
        self.assertEqual(sm2.grow(0, 2.5), C.FIRST_GROWTH_DAYS)
        self.assertEqual(sm2.grow(1, 1.3), C.FIRST_GROWTH_DAYS)
        self.assertEqual(sm2.grow(179, 3.5), C.INTERVAL_MAX)

    def test_unknown_quality_is_rejected(self):
        with self.assertRaises(ValueError):
            sm2.apply("perfect", 2.5, 1)


class UpdateEngine(unittest.TestCase):
    def update(self, before, n_correct, n_total=10, felt=None, mastery_after=0.9, today=TODAY):
        return sm2.update_etta2(before, n_correct, n_total, felt, today, mastery_after)

    def test_first_pass_is_good_and_graduates(self):
        fields, quality = self.update(row(), 8)
        self.assertEqual(quality, "good")
        self.assertEqual(fields, {"ease": 2.5, "interval": 6, "due": "2026-12-26", "streak": 1,
                                  "attempts": 1, "last_attempt": "2026-12-20",
                                  "last_correct": "2026-12-20"})

    def test_failed_below_sixty_percent(self):
        before = row(ease=2.5, interval=15, streak=4, attempts=6, last_correct="2026-12-05",
                     last_attempt="2026-12-05")
        fields, quality = self.update(before, 5, mastery_after=0.85)
        self.assertEqual(quality, "failed")
        self.assertAlmostEqual(fields["ease"], 2.3)
        self.assertEqual(fields["interval"], 1)
        self.assertEqual(fields["due"], "2026-12-21")
        self.assertEqual(fields["streak"], 0)
        self.assertEqual(fields["attempts"], 7)
        self.assertEqual(fields["last_attempt"], "2026-12-20")
        self.assertEqual(fields["last_correct"], "2026-12-05")  # unchanged

    def test_failed_ignores_felt(self):
        _, quality = self.update(row(), 5, felt="hard")
        self.assertEqual(quality, "failed")

    def test_ease_never_drops_below_the_floor(self):
        fields, _ = self.update(row(ease=1.35), 0)
        self.assertAlmostEqual(fields["ease"], C.EASE_MIN)

    def test_near_miss_is_hard_and_halves_the_interval(self):
        before = row(ease=2.5, interval=15, streak=2, last_correct="2026-12-05")
        fields, quality = self.update(before, 7, mastery_after=0.85)
        self.assertEqual(quality, "hard")
        self.assertAlmostEqual(fields["ease"], 2.3)
        self.assertEqual(fields["interval"], 7)
        self.assertEqual(fields["due"], "2026-12-27")
        self.assertEqual(fields["streak"], 0)
        self.assertEqual(fields["last_correct"], "2026-12-05")  # a near miss is not a pass

    def test_near_miss_at_interval_one_stays_at_one(self):
        fields, quality = self.update(row(interval=1), 6, mastery_after=0.85)
        self.assertEqual(quality, "hard")
        self.assertEqual(fields["interval"], 1)

    def test_passed_but_felt_hard_uses_the_app_hard_row(self):
        before = row(ease=2.5, interval=10, streak=5)
        fields, quality = self.update(before, 10, felt="hard")
        self.assertEqual(quality, "hard")
        self.assertAlmostEqual(fields["ease"], 2.3)
        self.assertEqual(fields["interval"], 23)
        self.assertEqual(fields["streak"], 6)
        self.assertEqual(fields["last_correct"], "2026-12-20")

    def test_felt_ok_is_not_hard(self):
        _, quality = self.update(row(), 9, felt="ok")
        self.assertEqual(quality, "good")

    def test_easy_needs_the_streak_and_ninety_percent(self):
        fields, quality = self.update(row(interval=6, streak=2), 9)
        self.assertEqual(quality, "easy")
        self.assertAlmostEqual(fields["ease"], 2.6)
        self.assertEqual(fields["interval"], 16)  # 6 * 2.6 = 15.6
        self.assertEqual(fields["streak"], 3)
        # the streak without the score
        _, quality = self.update(row(interval=6, streak=2), 8)
        self.assertEqual(quality, "good")
        # the score without the streak
        _, quality = self.update(row(interval=6, streak=1), 10)
        self.assertEqual(quality, "good")

    def test_easy_ease_is_capped(self):
        fields, quality = self.update(row(ease=3.45, interval=6, streak=7), 10)
        self.assertEqual(quality, "easy")
        self.assertAlmostEqual(fields["ease"], C.EASE_MAX)

    def test_fraction_boundaries(self):
        cases = [(8, 10, "good"), (4, 5, "good"), (7, 10, "hard"), (6, 10, "hard"),
                 (3, 5, "hard"), (5, 10, "failed"), (2, 4, "failed"), (3, 4, "hard")]
        for n_correct, n_total, expected in cases:
            _, quality = self.update(row(), n_correct, n_total)
            self.assertEqual(quality, expected, "%d/%d" % (n_correct, n_total))

    def test_mastery_below_the_gate_brings_it_back_tomorrow(self):
        # A pass on the quiz, but the concept as a whole is not yet held.
        before = row(interval=6, streak=1)
        fields, quality = self.update(before, 8, mastery_after=0.79)
        self.assertEqual(quality, "good")
        self.assertEqual(fields["interval"], 1)
        self.assertEqual(fields["due"], "2026-12-21")
        self.assertEqual(fields["ease"], 2.5)
        self.assertEqual(fields["streak"], 2)
        # exactly at the gate counts as held
        fields, _ = self.update(before, 8, mastery_after=C.GATE)
        self.assertEqual(fields["interval"], 15)

    def test_same_day_guard_never_lengthens_the_schedule(self):
        before = row(ease=2.5, interval=6, streak=2, attempts=3, last_attempt="2026-12-20",
                     last_correct="2026-12-20")
        fields, quality = self.update(before, 10)
        # a second quiz the same day adds no spacing evidence: the streak does not climb
        self.assertEqual(quality, "good")
        self.assertEqual(fields["interval"], 6)   # not 16
        self.assertEqual(fields["ease"], 2.5)     # not 2.6
        self.assertEqual(fields["due"], "2026-12-26")
        self.assertEqual(fields["streak"], 2)
        self.assertEqual(fields["attempts"], 4)

    def test_same_day_guard_still_lets_a_bad_quiz_shorten_it(self):
        before = row(ease=2.5, interval=6, attempts=1, last_attempt="2026-12-20")
        fields, quality = self.update(before, 4)
        self.assertEqual(quality, "failed")
        self.assertEqual(fields["interval"], 1)
        self.assertAlmostEqual(fields["ease"], 2.3)

    def test_guard_does_not_apply_on_a_later_day(self):
        before = row(ease=2.5, interval=6, streak=2, attempts=3, last_attempt=YESTERDAY)
        fields, _ = self.update(before, 10)
        self.assertEqual(fields["interval"], 16)
        self.assertAlmostEqual(fields["ease"], 2.6)

    def test_same_day_guard_with_a_string_date(self):
        before = row(interval=6, last_attempt="2026-12-20")
        fields, _ = self.update(before, 10, today="2026-12-20")
        self.assertEqual(fields["interval"], 6)
        self.assertEqual(fields["last_attempt"], "2026-12-20")

    def test_interval_is_capped_at_180(self):
        fields, _ = self.update(row(interval=150, ease=3.0, streak=1), 8)
        self.assertEqual(fields["interval"], C.INTERVAL_MAX)

    def test_expert_rule_pushes_a_solid_concept_out(self):
        # A pass on a concept quizzed before, leaving mastery at EXPERT_MASTERY.
        before = row(interval=6, streak=1, attempts=1, last_attempt="2026-12-14")
        fields, quality = self.update(before, 8, mastery_after=C.EXPERT_MASTERY)
        self.assertEqual(quality, "good")
        self.assertEqual(fields["interval"], C.EXPERT_MIN_INTERVAL_DAYS)   # not 15
        self.assertEqual(fields["due"], "2027-01-19")
        self.assertEqual(fields["ease"], 2.5)          # the ease is the table's, untouched
        # just under the line: the table's interval
        fields, _ = self.update(before, 8, mastery_after=0.9499)
        self.assertEqual(fields["interval"], 15)

    def test_expert_rule_compares_the_rounded_mastery(self):
        before = row(interval=6, streak=1, attempts=1)
        fields, _ = self.update(before, 10, mastery_after=0.94995)
        self.assertEqual(fields["interval"], C.EXPERT_MIN_INTERVAL_DAYS)

    def test_expert_rule_needs_a_quiz_before_this_one(self):
        fields, _ = self.update(row(attempts=0), 10, mastery_after=1.0)
        self.assertEqual(fields["interval"], C.FIRST_GROWTH_DAYS)

    def test_expert_rule_needs_a_pass(self):
        before = row(interval=6, streak=3, attempts=4)
        fields, quality = self.update(before, 7, mastery_after=0.96)
        self.assertEqual(quality, "hard")
        self.assertEqual(fields["interval"], 3)

    def test_expert_rule_never_shortens_a_longer_interval(self):
        before = row(interval=40, ease=2.5, streak=1, attempts=5)
        fields, _ = self.update(before, 8, mastery_after=1.0)
        self.assertEqual(fields["interval"], 100)

    def test_expert_rule_does_not_apply_when_the_quiz_felt_hard(self):
        # A learner who found it hard should see it again sooner, not wait a month:
        # the ease drops as before and the interval is the SM-2 "hard" row (6 x 2.3).
        before = row(interval=6, streak=1, attempts=2)
        fields, quality = self.update(before, 10, felt="hard", mastery_after=1.0)
        self.assertEqual(quality, "hard")
        self.assertAlmostEqual(fields["ease"], 2.3)
        self.assertEqual(fields["interval"], 14)
        self.assertLess(fields["interval"], C.EXPERT_MIN_INTERVAL_DAYS)
        # felt "ok" (or not said) still gets the push
        for felt in ("ok", None):
            fields, _ = self.update(before, 10, felt=felt, mastery_after=1.0)
            self.assertEqual(fields["interval"], C.EXPERT_MIN_INTERVAL_DAYS, felt)

    def test_same_day_guard_still_wins_over_the_expert_rule(self):
        before = row(interval=6, streak=2, attempts=3, last_attempt="2026-12-20")
        fields, _ = self.update(before, 10, mastery_after=1.0)
        self.assertEqual(fields["interval"], 6)

    def test_expert_rule_respects_the_interval_cap(self):
        # EXPERT_MIN_INTERVAL_DAYS is far below INTERVAL_MAX; the result never passes it
        before = row(interval=170, ease=3.0, streak=1, attempts=9)
        fields, _ = self.update(before, 10, mastery_after=1.0)
        self.assertEqual(fields["interval"], C.INTERVAL_MAX)
        self.assertLessEqual(C.EXPERT_MIN_INTERVAL_DAYS, C.INTERVAL_MAX)

    def test_row_is_not_mutated_and_sparse_rows_use_defaults(self):
        before = row()
        snapshot = dict(before)
        self.update(before, 10)
        self.assertEqual(before, snapshot)
        fields, quality = sm2.update_etta2({}, 10, 10, None, TODAY, 1.0)
        self.assertEqual((fields["ease"], fields["interval"], fields["attempts"], quality),
                         (2.5, 6, 1, "good"))

    def test_empty_quiz_is_rejected(self):
        with self.assertRaises(ValueError):
            sm2.update_etta2(row(), 0, 0, None, TODAY, 0.0)


class WhatAPassIs(unittest.TestCase):
    """C028: what counts as a pass is stated once (sm2.is_pass), for the schedule and for the
    quiz flow's account of a quiz. Before, each compared the fraction right with
    PASS_FRACTION for itself, and the share of a mixed sheet was a third statement."""

    def test_a_pass_is_the_passing_fraction_of_the_answers_that_count(self):
        self.assertEqual(C.PASS_FRACTION, 0.8)
        for right, total, passed in ((8, 10, True), (7, 10, False), (4, 5, True), (3, 5, False), (1, 1, True),
                                     (2, 3, False), (10, 10, True), (0, 4, False)):
            self.assertIs(sm2.is_pass(right, total), passed, (right, total))

    def test_never_a_pass_with_no_answer_counted(self):
        for share in (False, True):
            self.assertIs(sm2.is_pass(0, 0, share=share), False)
            self.assertIs(sm2.is_pass(0, -1, share=share), False)

    def test_a_share_of_a_mixed_sheet_passes_with_one_slip_in_three_or_more(self):
        self.assertEqual((C.MIXED_SHARE_MIN_QUESTIONS, C.MIXED_SHARE_SLIPS), (3, 1))
        for right, total, passed in ((2, 3, True), (1, 3, False), (3, 4, True), (2, 4, False), (2, 2, True),
                                     (1, 2, False), (1, 1, True), (0, 1, False)):
            self.assertIs(sm2.is_pass(right, total, share=True), passed, (right, total))
            self.assertIs(sm2.share_passed(right, total), passed, (right, total))
        self.assertIs(sm2.is_pass(2, 3), False, "the same answers on a quiz of their own are not a pass")

    def test_the_schedule_asks_the_same_function(self):
        # The streak goes up after a pass and back to nothing after a miss: what the schedule
        # calls a pass is what is_pass calls one, for a quiz and for a share.
        for right, total, share in ((8, 10, False), (7, 10, False), (2, 3, False), (2, 3, True), (1, 3, True),
                                    (3, 3, True), (1, 2, True)):
            fields, quality = sm2.update_etta2(row(streak=2, last_attempt="2026-12-10"), right, total, None,
                                               TODAY, 0.9, share=share)
            passed = sm2.is_pass(right, total, share=share)
            self.assertEqual(fields["streak"], 3 if passed else 0, (right, total, share))
            self.assertEqual("last_correct" in fields and fields["last_correct"] == "2026-12-20", passed)
            self.assertEqual(quality in ("good", "easy"), passed, (right, total, share, quality))


class UpdateMilestone(unittest.TestCase):
    """C344: the milestone rule is the schedule module's own, with the step that brings a
    concept left under the gate back tomorrow (it used to sit in the quiz flow)."""

    def test_all_right_raises_the_ease_and_leaves_the_date(self):
        fields, quality = sm2.update_milestone(row(ease=2.5, interval=30, due="2027-01-10"), True, TODAY, 0.9)
        self.assertEqual(quality, "held")
        self.assertEqual(fields, {"ease": 2.5 + C.MILESTONE_EASE_UP, "last_attempt": "2026-12-20",
                                  "last_correct": "2026-12-20"})

    def test_all_right_on_a_review_already_due_moves_it_to_tomorrow(self):
        # It used to stay due, so the plan asked about the concept again the same day.
        for due in ("2026-12-20", "2026-12-01"):
            fields, quality = sm2.update_milestone(row(ease=2.5, interval=30, due=due), True, TODAY, 0.9)
            self.assertEqual((quality, fields["due"]), ("held", "2026-12-21"), due)
            self.assertNotIn("interval", fields, "the review itself still grows from the 30 days held")

    def test_a_slip_halves_the_interval_and_never_pushes_the_review_out(self):
        fields, quality = sm2.update_milestone(row(ease=2.5, interval=30, due="2027-01-10"), False, TODAY, 0.85)
        self.assertEqual(quality, "slipped")
        self.assertEqual(fields, {"ease": 2.5 - C.MILESTONE_EASE_DOWN, "interval": 15, "due": "2027-01-04",
                                  "last_attempt": "2026-12-20"})
        sooner = sm2.update_milestone(row(ease=2.5, interval=30, due="2026-12-24"), False, TODAY, 0.85)[0]
        self.assertEqual((sooner["interval"], sooner["due"]), (15, "2026-12-24"))

    def test_under_the_gate_it_comes_back_tomorrow_whatever_the_answers(self):
        for all_right, quality in ((False, "slipped"), (True, "held")):
            fields, said = sm2.update_milestone(row(ease=2.5, interval=30, due="2027-01-10"), all_right, TODAY, 0.7)
            self.assertEqual((said, fields["interval"], fields["due"]), (quality, C.INTERVAL_MIN, "2026-12-21"))


if __name__ == "__main__":
    unittest.main()
