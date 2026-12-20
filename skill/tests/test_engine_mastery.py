"""mastery.py: the app's mastery fixtures (profile "exact") and the etta2 rules."""

import unittest

import test_engine_support  # noqa: F401  (puts the package on sys.path)
from ettalib import constants as C
from ettalib import mastery
from ettalib.errors import EttaError


def window(nontransfer_right=0, nontransfer_wrong=0, transfer_right=0, transfer_wrong=0):
    return ([1] * nontransfer_right + [0] * nontransfer_wrong
            + [3] * transfer_right + [2] * transfer_wrong)


def a(correct, transfer):
    """Same helper as the Rust tests: one attempt -> one window entry."""
    return mastery.entry(correct, transfer)


class RustMasteryFixtures(unittest.TestCase):
    """Every test in adaptive/mastery_calc.rs, under profile "exact"."""

    def test_empty_window_is_zero(self):
        self.assertEqual(mastery.composite([], "exact"), 0.0)

    def test_all_correct_is_full_mastery(self):
        w = [a(True, False), a(True, False), a(True, True)]
        self.assertAlmostEqual(mastery.composite(w, "exact"), 1.0, delta=1e-9)

    def test_transfer_term_is_live_not_dead(self):
        strong_transfer = [a(True, True), a(True, True), a(False, False), a(True, False)]
        weak_transfer = [a(False, True), a(False, True), a(True, False), a(True, False)]
        self.assertGreater(mastery.composite(strong_transfer, "exact"),
                           mastery.composite(weak_transfer, "exact"))

    def test_decay_reduces_mastery_over_time(self):
        fresh = mastery.effective_exact(0.9, 0, 2.5)
        stale = mastery.effective_exact(0.9, 60, 2.5)
        self.assertAlmostEqual(fresh, 0.9, delta=1e-9)
        self.assertLess(stale, fresh)
        self.assertGreaterEqual(stale, 0.0)

    def test_higher_ease_decays_slower(self):
        easy = mastery.effective_exact(0.9, 30, 3.0)
        hard = mastery.effective_exact(0.9, 30, 1.5)
        self.assertGreater(easy, hard)

    def test_never_reviewed_does_not_decay(self):
        self.assertAlmostEqual(mastery.effective_exact(0.7, None, 2.5), 0.7, delta=1e-9)


class ExactFormula(unittest.TestCase):
    def test_worked_values(self):
        # 3 of 4 right, both transfer items right: .5*.75 + .25*(1 - .1875/.25) + .25*1
        self.assertAlmostEqual(mastery.composite(window(1, 1, 2, 0), "exact"), 0.6875)
        # all wrong is "perfectly consistent" in the app's formula
        self.assertAlmostEqual(mastery.composite(window(0, 10), "exact"), 0.25)

    def test_exact_is_not_monotonic(self):
        # The quirk etta2 removes: 1 of 10 right scores below 0 of 10.
        self.assertLess(mastery.composite(window(1, 9), "exact"),
                        mastery.composite(window(0, 10), "exact"))

    def test_one_transfer_row_counts_in_exact(self):
        self.assertAlmostEqual(mastery.composite(window(9, 0, 0, 1), "exact"), 0.61)

    def test_decay_formula_and_ease_floor(self):
        import math
        self.assertAlmostEqual(mastery.effective_exact(0.8, 14, 1.0), 0.8 * math.exp(-1))
        # ease under 1 is treated as 1
        self.assertAlmostEqual(mastery.effective_exact(0.8, 14, 0.5), 0.8 * math.exp(-1))
        self.assertAlmostEqual(mastery.effective_exact(0.8, -3, 2.5), 0.8)
        self.assertEqual(mastery.effective_exact(1.7, None, 2.5), 1.0)


class Etta2Formula(unittest.TestCase):
    def test_default_profile_is_etta2(self):
        w = window(5, 0)
        self.assertEqual(mastery.composite(w), mastery.composite(w, "etta2"))
        self.assertEqual(C.DEFAULT_PROFILE, "etta2")

    def test_pass_table_for_a_ten_question_quiz_with_two_transfer_items(self):
        self.assertAlmostEqual(mastery.composite(window(8, 0, 2, 0)), 1.0)
        self.assertAlmostEqual(mastery.composite(window(7, 1, 2, 0)), 0.86)
        self.assertAlmostEqual(mastery.composite(window(8, 0, 1, 1)), 0.735)
        self.assertGreaterEqual(mastery.composite(window(7, 1, 2, 0)), C.GATE)
        self.assertLess(mastery.composite(window(8, 0, 1, 1)), C.GATE)

    def test_monotonic_over_every_window_up_to_twenty_answers(self):
        # Mastery depends only on four counts, so every window is covered.
        # Turning any one wrong answer into a right one must never lower it.
        checked = 0
        for n in range(1, C.WINDOW + 1):
            for n_transfer in range(0, n + 1):
                for t_right in range(0, n_transfer + 1):
                    for p_right in range(0, n - n_transfer + 1):
                        p_wrong = n - n_transfer - p_right
                        t_wrong = n_transfer - t_right
                        before = mastery.composite(window(p_right, p_wrong, t_right, t_wrong))
                        self.assertGreaterEqual(before, 0.0)
                        self.assertLessEqual(before, 1.0)
                        if p_wrong:
                            after = mastery.composite(
                                window(p_right + 1, p_wrong - 1, t_right, t_wrong))
                            self.assertGreaterEqual(after, before - 1e-12)
                            checked += 1
                        if t_wrong:
                            after = mastery.composite(
                                window(p_right, p_wrong, t_right + 1, t_wrong - 1))
                            self.assertGreaterEqual(after, before - 1e-12)
                            checked += 1
        self.assertGreater(checked, 10000)

    def test_monotonic_in_number_correct_without_transfer(self):
        for n in range(1, C.WINDOW + 1):
            scores = [mastery.composite(window(k, n - k)) for k in range(n + 1)]
            self.assertEqual(scores, sorted(scores), "n=%d" % n)
            self.assertEqual(scores[0], 0.0)

    def test_consistency_is_zero_below_half_accuracy(self):
        # 2 of 10: only the accuracy and transfer terms remain -> .5*.2 + .25*.2
        self.assertAlmostEqual(mastery.composite(window(2, 8)), 0.15)
        # exactly half: variance is at its maximum, so consistency is 0 anyway
        self.assertAlmostEqual(mastery.composite(window(5, 5)), 0.375)
        self.assertAlmostEqual(mastery.composite(window(0, 10)), 0.0)

    def test_minimum_evidence_cap(self):
        for n in range(1, C.MIN_EVIDENCE_ROWS):
            self.assertEqual(mastery.composite(window(n, 0)), C.MIN_EVIDENCE_CAP, "n=%d" % n)
            self.assertLess(mastery.composite(window(n, 0)), C.GATE)
        self.assertAlmostEqual(mastery.composite(window(C.MIN_EVIDENCE_ROWS, 0)), 1.0)
        # the cap only lowers: a weak short window keeps its own score
        self.assertAlmostEqual(mastery.composite(window(2, 2)), 0.375)
        # and the app's formula has no such cap
        self.assertAlmostEqual(mastery.composite(window(3, 0), "exact"), 1.0)

    def test_transfer_rows_rule(self):
        # One transfer answer (wrong) is not enough evidence: the term uses accuracy.
        self.assertAlmostEqual(mastery.composite(window(9, 0, 0, 1)), 0.5 * 0.9 + 0.25 * 0.64 + 0.25 * 0.9)
        # Two transfer answers: the term is the transfer accuracy.
        self.assertAlmostEqual(mastery.composite(window(8, 0, 0, 2)), 0.5 * 0.8 + 0.25 * 0.36 + 0.0)
        self.assertAlmostEqual(mastery.composite(window(8, 0, 1, 1)), 0.735)
        # No transfer answers at all: accuracy again.
        self.assertAlmostEqual(mastery.composite(window(9, 1)), 0.5 * 0.9 + 0.25 * 0.64 + 0.25 * 0.9)

    def test_agrees_with_exact_where_no_etta2_rule_applies(self):
        for n in range(C.MIN_EVIDENCE_ROWS, C.WINDOW + 1):
            for n_transfer in (0, 2, 3):
                for right in range((n + 1) // 2, n - n_transfer + 1):
                    w = window(right, n - n_transfer - right, n_transfer, 0)
                    self.assertEqual(mastery.composite(w, "etta2"), mastery.composite(w, "exact"))


class WindowAndBand(unittest.TestCase):
    def test_entry_encoding(self):
        self.assertEqual([mastery.entry(False, False), mastery.entry(True, False),
                          mastery.entry(False, True), mastery.entry(True, True)], [0, 1, 2, 3])

    def test_push_window_appends_and_does_not_mutate(self):
        w = [1, 0]
        out = mastery.push_window(w, True, True)
        self.assertEqual(out, [1, 0, 3])
        self.assertEqual(w, [1, 0])

    def test_push_window_keeps_the_newest_twenty(self):
        w = []
        for i in range(25):
            w = mastery.push_window(w, i >= 5, False)
        self.assertEqual(len(w), C.WINDOW)
        self.assertEqual(w, [1] * 20)

    def test_composite_reads_only_the_newest_twenty(self):
        self.assertAlmostEqual(mastery.composite([0] * 30 + [1] * 20), 1.0)

    def test_band_edges(self):
        self.assertEqual(mastery.band(0.0), "low")
        self.assertEqual(mastery.band(0.29), "low")
        self.assertEqual(mastery.band(0.3), "mid")
        self.assertEqual(mastery.band(0.6), "mid")
        self.assertEqual(mastery.band(0.61), "high")
        self.assertEqual(mastery.band(1.0), "high")

    def test_unknown_profile_is_an_etta_error(self):
        with self.assertRaises(EttaError) as caught:
            mastery.composite([1], "sm17")
        self.assertEqual(caught.exception.code, "E_BAD_PROFILE")


if __name__ == "__main__":
    unittest.main()
