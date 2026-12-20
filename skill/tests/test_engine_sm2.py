"""sm2.py: the app's SM-2 fixtures (profile "exact") and every etta2 branch (SPEC-2 2.2)."""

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
    """Every test in adaptive/sm2.rs."""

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

    def test_classify_maps_quality(self):
        self.assertEqual(sm2.classify_exact(False, 5, 100, 20000), "failed")
        self.assertEqual(sm2.classify_exact(True, 3, 100, 20000), "easy")
        self.assertEqual(sm2.classify_exact(True, 1, 99999, 20000), "hard")
        self.assertEqual(sm2.classify_exact(True, 1, 100, 20000), "good")

    def test_slow_threshold_scales_with_tier(self):
        self.assertEqual(sm2.latency_threshold_ms(1), 20000)
        self.assertEqual(sm2.latency_threshold_ms(5), 60000)
        self.assertEqual(sm2.latency_threshold_ms(0), 20000)
        self.assertEqual(sm2.latency_threshold_ms(99), 60000)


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

    def test_classify_easy_beats_slow_and_missing_latency_is_good(self):
        self.assertEqual(sm2.classify_exact(True, 3, 99999, 20000), "easy")
        self.assertEqual(sm2.classify_exact(True, 1, None, 20000), "good")
        self.assertEqual(sm2.classify_exact(True, 1, 20000, 20000), "good")  # not strictly slower

    def test_unknown_quality_is_rejected(self):
        with self.assertRaises(ValueError):
            sm2.apply("perfect", 2.5, 1)


class UpdateExact(unittest.TestCase):
    """One update per quiz, as record_quiz does in commands_m3.rs."""

    def test_perfect_quiz_is_good_and_graduates(self):
        fields, quality = sm2.update_exact(row(), [True] * 5, None, 1, TODAY)
        self.assertEqual(quality, "good")
        self.assertEqual(fields, {"ease": 2.5, "interval": 6, "due": "2026-12-26", "streak": 1,
                                  "attempts": 1, "last_attempt": "2026-12-20",
                                  "last_correct": "2026-12-20"})

    def test_one_wrong_answer_fails_the_quiz(self):
        before = row(ease=2.5, interval=15, streak=2, attempts=3, last_correct="2026-12-01")
        fields, quality = sm2.update_exact(before, [True, True, False, True], None, 1, TODAY)
        self.assertEqual(quality, "failed")
        self.assertAlmostEqual(fields["ease"], 2.3)
        self.assertEqual(fields["interval"], 1)
        self.assertEqual(fields["due"], "2026-12-21")
        self.assertEqual(fields["streak"], 0)
        self.assertEqual(fields["attempts"], 4)
        self.assertEqual(fields["last_attempt"], "2026-12-20")
        self.assertEqual(fields["last_correct"], "2026-12-01")  # unchanged

    def test_third_perfect_quiz_in_a_row_is_easy(self):
        fields, quality = sm2.update_exact(row(interval=15, streak=2), [True] * 3, None, 1, TODAY)
        self.assertEqual(quality, "easy")
        self.assertAlmostEqual(fields["ease"], 2.6)
        self.assertEqual(fields["interval"], 39)
        self.assertEqual(fields["streak"], 3)

    def test_slow_answers_are_hard_and_the_threshold_scales_with_tier(self):
        slow_tier1, quality1 = sm2.update_exact(row(interval=6), [True] * 3, 25000, 1, TODAY)
        self.assertEqual(quality1, "hard")
        self.assertAlmostEqual(slow_tier1["ease"], 2.3)
        self.assertEqual(slow_tier1["interval"], 14)  # 6 * 2.3 = 13.8
        self.assertEqual(slow_tier1["last_correct"], "2026-12-20")
        _, quality2 = sm2.update_exact(row(interval=6), [True] * 3, 25000, 2, TODAY)
        self.assertEqual(quality2, "good")

    def test_does_not_mutate_the_row_and_accepts_a_date_string(self):
        before = row()
        snapshot = dict(before)
        fields, _ = sm2.update_exact(before, [True], None, 1, "2026-12-20")
        self.assertEqual(before, snapshot)
        self.assertEqual(fields["due"], "2026-12-26")


class UpdateEtta2(unittest.TestCase):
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
        self.assertEqual(quality, "easy")
        self.assertEqual(fields["interval"], 6)   # not 16
        self.assertEqual(fields["ease"], 2.5)     # not 2.6
        self.assertEqual(fields["due"], "2026-12-26")
        self.assertEqual(fields["streak"], 3)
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

    def test_expert_rule_ignores_felt_hard(self):
        # felt "hard" lowers the ease, but the concept is still pushed out
        before = row(interval=6, streak=1, attempts=2)
        fields, quality = self.update(before, 10, felt="hard", mastery_after=1.0)
        self.assertEqual(quality, "hard")
        self.assertAlmostEqual(fields["ease"], 2.3)
        self.assertEqual(fields["interval"], C.EXPERT_MIN_INTERVAL_DAYS)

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


if __name__ == "__main__":
    unittest.main()
