"""mastery.py: the engine's mastery score and forgetting curve (SPEC-2 2.1)."""

import math
import unittest

import test_engine_support  # noqa: F401  (puts the package on sys.path)
from ettalib import constants as C
from ettalib import mastery


def window(nontransfer_right=0, nontransfer_wrong=0, transfer_right=0, transfer_wrong=0):
    return ([1] * nontransfer_right + [0] * nontransfer_wrong
            + [3] * transfer_right + [2] * transfer_wrong)


def a(correct, transfer):
    """Same helper as the Rust tests: one attempt makes one window entry."""
    return mastery.entry(correct, transfer)


class Basics(unittest.TestCase):
    """The shape of the score and of forgetting (carried over from the desktop app's tests)."""

    def test_empty_window_is_zero(self):
        self.assertEqual(mastery.composite([]), 0.0)

    def test_all_correct_is_full_mastery(self):
        w = [a(True, False)] * 4 + [a(True, True)] * 2
        self.assertEqual(mastery.composite(w), 1.0)

    def test_transfer_term_is_live_not_dead(self):
        strong_transfer = [a(True, True), a(True, True), a(False, False), a(True, False)] * 2
        weak_transfer = [a(False, True), a(False, True), a(True, False), a(True, False)] * 2
        self.assertGreater(mastery.composite(strong_transfer), mastery.composite(weak_transfer))

    def test_decay_reduces_mastery_over_time(self):
        fresh = mastery.decayed(0.9, 0, 2.5)
        stale = mastery.decayed(0.9, 60, 2.5)
        self.assertAlmostEqual(fresh, 0.9, delta=1e-9)
        self.assertLess(stale, fresh)
        self.assertGreaterEqual(stale, 0.0)

    def test_higher_ease_decays_slower(self):
        easy = mastery.decayed(0.9, 30, 3.0)
        hard = mastery.decayed(0.9, 30, 1.5)
        self.assertGreater(easy, hard)

    def test_never_reviewed_does_not_decay(self):
        self.assertAlmostEqual(mastery.decayed(0.7, None, 2.5), 0.7, delta=1e-9)

    def test_decay_formula_and_ease_floor(self):
        self.assertAlmostEqual(mastery.decayed(0.8, C.DECAY_TAU_DAYS, 1.0), 0.8 * math.exp(-1))
        # ease under 1 is treated as 1
        self.assertAlmostEqual(mastery.decayed(0.8, C.DECAY_TAU_DAYS, 0.5), 0.8 * math.exp(-1))
        self.assertAlmostEqual(mastery.decayed(0.8, -3, 2.5), 0.8)
        self.assertEqual(mastery.decayed(1.7, None, 2.5), 1.0)

    def test_monotonic_where_the_apps_consistency_term_was_not(self):
        # The apps scored 1 of 10 below 0 of 10; the engine never does.
        self.assertGreater(mastery.composite(window(1, 9)), mastery.composite(window(0, 10)))
        self.assertEqual(mastery.composite(window(0, 10)), 0.0)


class Formula(unittest.TestCase):
    def test_formula_is_weighted_accuracy_and_transfer(self):
        # 6 of 8 plain right, 1 of 2 transfer right: .75 * .7 + .25 * .5
        self.assertEqual(mastery.composite(window(6, 2, 1, 1)), 0.65)
        self.assertEqual(mastery.composite(window(0, 10)), 0.0)
        self.assertEqual(mastery.composite(window(5, 5)), 0.5)

    def test_reference_ladder_for_a_first_ten_question_quiz(self):
        # SPEC-2 2.1: a standard quiz of ten questions, two of them transfer.
        self.assertEqual(mastery.composite(window(8, 0, 2, 0)), 1.0)
        self.assertEqual(mastery.composite(window(7, 1, 2, 0)), 0.925)
        self.assertEqual(mastery.composite(window(8, 0, 1, 1)), 0.8)
        self.assertEqual(mastery.composite(window(6, 2, 2, 0)), 0.85)
        self.assertEqual(mastery.composite(window(7, 1, 1, 1)), 0.725)
        self.assertEqual(mastery.composite(window(5, 3, 2, 0)), 0.775)

    def test_nine_of_ten_with_a_transfer_miss_clears_the_gate(self):
        score = mastery.composite(window(8, 0, 1, 1))
        self.assertGreaterEqual(score, C.GATE)
        self.assertTrue(mastery.at_gate(score))
        self.assertEqual(mastery.band(score), "high")

    def test_ladder_against_the_gate(self):
        passed = [window(8, 0, 2, 0), window(7, 1, 2, 0), window(8, 0, 1, 1), window(6, 2, 2, 0)]
        short = [window(7, 1, 1, 1), window(5, 3, 2, 0)]
        for w in passed:
            self.assertTrue(mastery.at_gate(mastery.composite(w)), w)
        for w in short:
            self.assertFalse(mastery.at_gate(mastery.composite(w)), w)

    def test_a_perfect_retry_lifts_a_near_miss_over_the_gate(self):
        def retry(first, fresh_transfer):
            w = [mastery.entry(*a) for a in first]
            for i in range(4):
                w = mastery.push_window(w, True, fresh_transfer and i == 3)
            return mastery.composite(w)

        right, wrong, t_right, t_wrong = (True, False), (False, False), (True, True), (False, True)
        # 8/10 with one transfer miss (0.725), then four right with one fresh transfer
        after = retry([right] * 7 + [wrong] + [t_right, t_wrong], True)
        self.assertEqual(after, 0.8095)
        self.assertAlmostEqual(after, (0.75 * 12 / 14) + (0.25 * 2 / 3), places=4)
        self.assertTrue(mastery.at_gate(after))
        # 7/10 with both transfer questions right (0.775), then four plain right
        after = retry([right] * 5 + [wrong] * 3 + [t_right, t_right], False)
        self.assertEqual(after, 0.8393)
        self.assertTrue(mastery.at_gate(after))

    def test_result_is_rounded_to_the_mastery_decimals(self):
        scale = 10 ** C.MASTERY_DECIMALS
        for n in range(C.MIN_EVIDENCE_ROWS, C.WINDOW + 1):
            for right in range(n + 1):
                score = mastery.composite(window(right, n - right - 2, 1, 1)
                                          if n - right >= 2 else window(right, n - right))
                self.assertEqual(score, math.floor(score * scale + 0.5) / scale)
        # 0.75 * 14/15 + 0.25 is 0.95 on paper; rounding keeps a float crumb from
        # deciding the expert rule (or the gate)
        self.assertEqual(mastery.composite(window(12, 1, 2, 0)), 0.95)

    def test_round_mastery_rounds_half_away_from_zero(self):
        self.assertEqual(mastery.round_mastery(0.79995), 0.8)
        self.assertEqual(mastery.round_mastery(0.79994), 0.7999)
        self.assertEqual(mastery.round_mastery(0.12345), 0.1235)   # round() would give 0.1234
        self.assertTrue(mastery.at_gate(0.79995))
        self.assertFalse(mastery.at_gate(0.79994))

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
                            self.assertGreaterEqual(after, before)
                            checked += 1
                        if t_wrong:
                            after = mastery.composite(
                                window(p_right, p_wrong, t_right + 1, t_wrong - 1))
                            self.assertGreaterEqual(after, before)
                            checked += 1
        self.assertGreater(checked, 10000)

    def test_monotonic_in_number_correct_without_transfer(self):
        for n in range(1, C.WINDOW + 1):
            scores = [mastery.composite(window(k, n - k)) for k in range(n + 1)]
            self.assertEqual(scores, sorted(scores), "n=%d" % n)
            self.assertEqual(scores[0], 0.0)

    def test_minimum_evidence_cap(self):
        for n in range(1, C.MIN_EVIDENCE_ROWS):
            self.assertEqual(mastery.composite(window(n, 0)), C.MIN_EVIDENCE_CAP, "n=%d" % n)
            self.assertFalse(mastery.at_gate(mastery.composite(window(n, 0))))
        self.assertEqual(mastery.composite(window(C.MIN_EVIDENCE_ROWS, 0)), 1.0)
        # the cap only lowers: a weak short window keeps its own score
        self.assertEqual(mastery.composite(window(2, 2)), 0.5)

    def test_transfer_rows_rule(self):
        # One transfer answer (wrong) is not enough evidence: the term uses accuracy.
        self.assertEqual(mastery.composite(window(9, 0, 0, 1)), 0.9)
        # Two transfer answers: the term is the transfer accuracy.
        self.assertEqual(mastery.composite(window(8, 0, 0, 2)), 0.6)
        self.assertEqual(mastery.composite(window(8, 0, 1, 1)), 0.8)
        # No transfer answers at all: accuracy again.
        self.assertEqual(mastery.composite(window(9, 1)), 0.9)

    def test_a_clean_eight_of_ten_clears_the_gate(self):
        # The apps' consistency term scored this under the gate and kept a passing learner locked out.
        self.assertGreaterEqual(mastery.composite(window(6, 2, 2, 0)), C.GATE)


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

if __name__ == "__main__":
    unittest.main()
