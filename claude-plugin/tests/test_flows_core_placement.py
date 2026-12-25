"""placement.py: the probes, seeding for every ladder outcome, a late placement
after a skip or an import, the subject credit of a capstone test-out, and the
guarantee that what is seeded never leaves a gap in the prerequisite graph.

Exact seeds are checked on the small test curriculum; the shipped curriculum
is checked for properties only.
"""

import copy
import itertools
import json
import os
import tempfile
import unittest
from datetime import date, timedelta

from test_flows_core_support import (HomeCase, NOW, TODAY, days_from_today, ids, quizzed, real,
                                     seeded, small_placement, write_curriculum)

from ettalib import constants as C
from test_quizflow_support import answers_for, choice_quiz, judgments_for

from ettalib import brief, placement, quizflow, session, store
from ettalib.errors import EttaError

LADDER = ["alg_002", "alg_004", "alg_006", "alg_009"]
PRECALC = "precalc_001"     # counts from rung 3 and also vouches for the Functions module
TRIG = "trig_002"           # counts from rung 2

# What the ladder alone seeds at each rung: algebra from the start, in order.
LADDER_SEEDS = {0: set(), 1: ids(1, 2), 2: ids(1, 4), 3: ids(1, 6), 4: ids(1, 10)}
# What a side probe adds on top, by rung (worked out by hand from the small curriculum).
PRECALC_ADDS = {3: {"alg_011", PRECALC}, 4: {"alg_011", PRECALC}}
TRIG_ADDS = {2: {"trig_001", TRIG}, 3: {"trig_001", TRIG}, 4: {"trig_001", TRIG}}


def results_for(rung, precalc=False, trig=False, ladder=None, sides=None):
    """Answers of a learner who passes the first `rung` ladder probes and the named side probes."""
    ladder = LADDER if ladder is None else ladder
    sides = [PRECALC, TRIG] if sides is None else sides
    correct = set(ladder[:rung])
    if precalc:
        correct.add(sides[0])
    if trig:
        correct.add(sides[1])
    return [{"concept_id": probe, "correct": probe in correct} for probe in ladder + sides]


def expected_seeds(rung, precalc, trig):
    seeds = set(LADDER_SEEDS[rung])
    if precalc:
        seeds |= PRECALC_ADDS.get(rung, set())
    if trig:
        seeds |= TRIG_ADDS.get(rung, set())
    return seeds


def placed_row(by="placement"):
    """A row the placement check placed (`by` "testout" for a capstone test-out's subject credit)."""
    return {"seeded": True, "seeded_by": by, "mastery": C.SEED_MASTERY, "last_correct": "2026-12-21",
            "due": days_from_today(C.SEED_REVIEW_DAYS)}


class ProbeTests(HomeCase):
    def test_six_probes_in_asking_order(self):
        probes = placement.probes(self.cur)
        self.assertEqual([p["id"] for p in probes], LADDER + [PRECALC, TRIG])
        self.assertEqual(len(probes), C.QUIZ_KINDS["placement"][0])

    def test_each_probe_carries_a_brief_for_one_question(self):
        state = self.new_state()
        for probe in placement.probes(self.cur):
            with self.subTest(probe=probe["id"]):
                self.assertEqual(set(probe), {"id", "title", "domain", "tier", "objectives", "error_patterns"})
                concept = self.cur.concept(probe["id"])
                self.assertEqual(probe["title"], concept["title"])
                self.assertEqual(probe["domain"], concept["domain"])
                self.assertEqual(probe["tier"], concept["tier"])
                self.assertEqual(probe["objectives"], concept["learning_objectives"])
                # the same error patterns as the concept's lesson brief, for wrong options that diagnose
                lesson = brief.build(state, self.cur, probe["id"], "lesson", TODAY)
                self.assertEqual(probe["error_patterns"], lesson["concept"]["error_patterns"])


def assert_session_offers_reachable_work(test, state, cur, seeds):
    """What the session offers after a placement: no placed concept as new work, and
    every new item rests on held prerequisites. A just-in-time "check" of a placed
    concept (SPEC-2 3.6) is allowed, right before the item that builds on it."""
    plan = session.build(state, cur, TODAY, minutes=60)
    test.assertEqual(plan["mode"], "normal")
    test.assertTrue(plan["queue"])
    for item in plan["queue"]:
        if item["kind"] == "check":
            test.assertIn(item["id"], seeds)
            continue
        test.assertNotIn(item["id"], seeds, "a placed concept must not be queued as new work")
        test.assertEqual(item["kind"], "new")
        for pid in cur.prereqs(item["id"]):
            test.assertTrue(session.held(state, cur, pid, TODAY),
                            "%s offered while %s is not held" % (item["id"], pid))
    return plan


def assert_closed(test, cur, seeds):
    for cid in seeds:
        for pid in cur.prereqs(cid):
            test.assertIn(pid, seeds, "%s is seeded but its prerequisite %s is not" % (cid, pid))


class ApplyResultTests(HomeCase):
    def test_every_rung_with_and_without_the_side_probes(self):
        counts = {}
        for rung in range(5):
            for precalc in (False, True):
                for trig in (False, True):
                    with self.subTest(rung=rung, precalc=precalc, trig=trig):
                        self.setUp()    # a fresh home for each outcome
                        state = self.new_state(placed=False)
                        out = placement.apply_result(self.home, state, self.cur,
                                                     results_for(rung, precalc, trig), NOW)
                        want = expected_seeds(rung, precalc, trig)
                        counts[(rung, precalc, trig)] = out["seeded"]
                        self.check_outcome(state, out, rung, want, precalc + trig)
        self.assertEqual(counts[(0, True, True)], 0)
        self.assertEqual(counts[(1, True, True)], 2)
        self.assertEqual(counts[(2, True, False)], 4)
        self.assertEqual(counts[(2, True, True)], 6)
        self.assertEqual(counts[(3, True, True)], 10)
        self.assertEqual(counts[(4, False, False)], 10)
        self.assertEqual(counts[(4, True, True)], 14)

    def check_outcome(self, state, out, rung, want, sides_correct):
        # exactly the expected concepts were seeded, each as a placement, not as an attempt
        self.assertEqual(set(state["concepts"]), want)
        for cid in want:
            self.assertEqual(state["concepts"][cid], placed_row(), cid)
        assert_closed(self, self.cur, want)
        assert_session_offers_reachable_work(self, state, self.cur, want)
        # the whole-curriculum counts agree: every seed is "completed, unverified", nothing else moved
        counts = session.counts(state, self.cur, TODAY)
        self.assertEqual((counts["completed"], counts["unverified"], counts["in_progress"]),
                         (len(want), len(want), 0))

        # the result and the onboarding record
        correct = rung + sides_correct
        self.assertEqual((out["correct"], out["total"], out["rung"], out["seeded"]),
                         (correct, 6, rung, len(want)))
        # The start is the first thing to study; a check of a placed concept it builds on
        # (SPEC-2 3.6) comes just before it and is named alongside.
        queue = session.build(state, self.cur, TODAY)["queue"]
        self.assertEqual(out["start"], next(item for item in queue if item["kind"] != "check"))
        if queue[0]["kind"] == "check":
            self.assertEqual((out["check"], out["check"]["for"]), (queue[0], out["start"]["id"]))
            self.assertIn("check of " + queue[0]["title"], out["say"])
        else:
            self.assertNotIn("check", out)
        self.assertIn("%d of 6" % correct, out["say"])
        self.assertIn(out["start"]["title"], out["say"])
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-21.jsonl", "state.json"])
        record = state["onboarding"]["placement"]
        self.assertTrue(state["onboarding"]["complete"])
        self.assertEqual(record["date"], "2026-12-21")
        self.assertEqual((record["correct"], record["total"], record["rung"], record["seeded"],
                          record["skipped"]), (correct, 6, rung, len(want), False))
        self.assertNotIn("late", record)
        self.assertEqual(len(record["passed"]), correct)
        self.assertTrue(placement.placed(state))

        saved = self.reload()
        self.assertEqual(saved["concepts"], state["concepts"])
        self.assertEqual(saved["onboarding"], state["onboarding"])
        last = self.events()[-1]
        self.assertEqual((last["type"], last["payload"]["rung"]), ("placement", rung))

    def test_side_probes_do_not_count_below_their_rung(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur, results_for(2, True, True), NOW)
        self.assertNotIn(PRECALC, state["concepts"], "precalculus counts only from rung 3")
        self.assertIn(TRIG, state["concepts"])
        self.assertEqual(out["correct"], 4, "the answer still counts as correct in the score")
        self.assertEqual(state["onboarding"]["placement"]["passed"], ["alg_002", "alg_004", PRECALC, TRIG])

    def missing(self, *wrong):
        """The state and the reply after every probe but these was answered right."""
        self.setUp()
        state = self.new_state(placed=False)
        answers = [{"concept_id": probe, "correct": probe not in wrong} for probe in LADDER + [PRECALC, TRIG]]
        return state, placement.apply_result(self.home, state, self.cur, answers, NOW)

    def test_rung_is_the_unbroken_run_from_the_bottom(self):
        # alg_009 was right, above a miss: not counted, since a second rung was missed too.
        state, out = self.missing("alg_004", "alg_006")
        self.assertEqual((out["rung"], out["correct"], out["seeded"]), (1, 4, 2))
        self.assertEqual(set(state["concepts"]), ids(1, 2))

    def test_one_wrong_answer_does_not_throw_the_others_away(self):
        # Before 1.20.0 a slip on the first question placed nothing, though five harder ones were right.
        everything = expected_seeds(4, True, True)
        for probe in LADDER[:-1]:
            with self.subTest(missed=probe):
                state, out = self.missing(probe)
                self.assertEqual((out["rung"], out["correct"]), (4, 5))
                self.assertEqual(set(state["concepts"]), everything - {probe})
                self.assertEqual(out["start"]["id"], probe, "the topic answered wrong is the first lesson")
                self.assertEqual(state["onboarding"]["placement"]["rung"], 4)

    def test_a_slip_is_forgiven_to_someone_who_knows_no_functions_or_trigonometry(self):
        for probe in LADDER[:2]:
            with self.subTest(missed=probe):
                state, out = self.missing(probe, PRECALC, TRIG)
                self.assertEqual((out["rung"], out["correct"]), (4, 3))
                self.assertEqual(set(state["concepts"]), expected_seeds(4, False, False) - {probe})
        # One right answer above the miss is not enough: it may be a guess.
        self.assertEqual(self.missing(LADDER[2], PRECALC, TRIG)[1]["rung"], 2)
        self.assertEqual(self.missing(LADDER[2], TRIG)[1]["rung"], 4)

    def test_a_miss_on_the_last_rung_or_a_side_probe_leaves_out_only_what_it_vouches_for(self):
        state, out = self.missing(LADDER[-1])
        self.assertEqual((out["rung"], set(state["concepts"])), (3, expected_seeds(3, True, True)))
        state, out = self.missing(TRIG)
        self.assertEqual((out["rung"], set(state["concepts"])), (4, expected_seeds(4, True, False)))

    def test_a_learner_at_the_top_of_the_check_hears_that_a_test_out_goes_further(self):
        words = "a test-out quiz can place a whole subject at once"
        self.assertIn(words, self.missing()[1]["say"])
        self.assertIn(words, self.missing("alg_002")[1]["say"])
        self.assertNotIn(words, self.missing("alg_006", "alg_009")[1]["say"])

    def test_failing_everything_starts_at_the_first_concept(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur, results_for(0), NOW)
        self.assertEqual((out["correct"], out["rung"], out["seeded"]), (0, 0, 0))
        self.assertEqual(out["start"]["id"], self.cur.ids()[0])
        self.assertEqual(state["concepts"], {})
        self.assertIn("from the beginning", out["say"])
        self.assertNotIn("now placed", out["say"])
        self.assertEqual(out["seeded_by_domain"], {})
        self.assertTrue(state["onboarding"]["complete"])

    def test_passing_everything_opens_every_subject_the_answers_reach(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur, results_for(4, True, True), NOW)
        self.assertEqual(out["seeded"], 14)
        self.assertNotIn(out["start"]["id"], state["concepts"])
        self.assertNotEqual(out["start"]["id"], self.cur.ids()[0])
        open_now = [cid for cid in self.cur.ids()
                    if session.status(state, self.cur, cid, TODAY)["status"] == "available"]
        self.assertEqual(open_now, ["alg_012", "trig_003", "precalc_002"])
        self.assertIn(out["start"]["id"], open_now)
        self.assertEqual(out["seeded_by_domain"], {"algebra": 11, "trigonometry": 2, "precalculus": 1})
        self.assertEqual(sum(out["seeded_by_domain"].values()), out["seeded"])
        self.assertIn("11 Algebra, 2 Trigonometry and 1 Pre-Calculus concept are now placed", out["say"])

    def test_missing_answers_count_as_wrong(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur,
                                     [{"concept_id": "alg_002", "correct": True}], NOW)
        self.assertEqual((out["correct"], out["total"], out["rung"]), (1, 6, 1))

    def test_contradicting_or_unknown_entries_cannot_raise_the_placement(self):
        state = self.new_state(placed=False)
        answers = [{"concept_id": "alg_002", "correct": True},
                   {"concept_id": "alg_002", "correct": False},     # same probe twice, once wrong
                   {"concept_id": "alg_004", "correct": True},
                   {"concept_id": "qm_030", "correct": True},       # not a probe
                   "junk", None]
        out = placement.apply_result(self.home, state, self.cur, answers, NOW)
        self.assertEqual((out["correct"], out["total"], out["rung"], out["seeded"]), (1, 6, 0, 0))
        self.assertEqual(state["concepts"], {})

    def test_real_quiz_history_is_never_overwritten(self):
        state = self.new_state(placed=False)
        quizzed(state, "alg_002", mastery=0.4, attempts=2)
        before = copy.deepcopy(state["concepts"]["alg_002"])
        out = placement.apply_result(self.home, state, self.cur, results_for(2), NOW)
        self.assertEqual(state["concepts"]["alg_002"], before)
        self.assertEqual(out["seeded"], 3)

    def test_a_concept_with_a_lesson_begun_is_left_alone(self):
        state = self.new_state(placed=False)
        row = store.row(state, "alg_003")
        row["lesson_started"] = days_from_today(-1)
        store.set_row(state, "alg_003", row)
        out = placement.apply_result(self.home, state, self.cur, results_for(2), NOW)
        self.assertEqual(state["concepts"]["alg_003"], {"lesson_started": days_from_today(-1)})
        self.assertEqual(out["seeded"], 3)

    def test_seeds_do_not_fade_and_are_never_queued_as_new_work(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, self.cur, results_for(2), NOW)
        for days in (0, 59, 60, 61, 400):
            day = TODAY + timedelta(days=days)
            with self.subTest(days=days):
                self.assertTrue(session.held(state, self.cur, "alg_004", day))
                self.assertEqual(session.effective(state, "alg_004", day), C.SEED_MASTERY)
                info = session.status(state, self.cur, "alg_004", day)
                self.assertEqual((info["status"], info["unverified"], info["review_due"]),
                                 ("completed", True, False))
                queued = [item["id"] for item in session.build(state, self.cur, day, minutes=60)["queue"]
                          if item["kind"] != "check"]
                self.assertFalse(set(queued) & ids(1, 4))

    def test_local_date_follows_the_learner_utc_offset(self):
        # 15:00 UTC is already the 22nd at UTC+10
        state = self.new_state(placed=False, settings={"utc_offset_minutes": 600})
        placement.apply_result(self.home, state, self.cur, results_for(1), NOW)
        self.assertEqual(state["onboarding"]["placement"]["date"], "2026-12-22")
        self.assertEqual(state["concepts"]["alg_001"]["due"],
                         (date(2026, 12, 22) + timedelta(days=C.SEED_REVIEW_DAYS)).isoformat())


class LatePlacementTests(HomeCase):
    """A placement taken after a skip, or after an import, only adds seeds."""

    def test_placement_after_a_skip_adds_seeds_and_is_then_final(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, self.cur, NOW)
        self.assertFalse(placement.placed(state))
        out = placement.apply_result(self.home, state, self.cur, results_for(2), NOW + timedelta(days=3))
        self.assertEqual(out["seeded"], 4)
        self.assertIn("4 more Algebra concepts are now placed", out["say"])
        self.assertEqual(out["seeded_by_domain"], {"algebra": 4})
        record = state["onboarding"]["placement"]
        self.assertEqual((record["late"], record["skipped"], record["rung"], record["date"]),
                         (True, False, 2, "2026-12-24"))
        self.assertTrue(placement.placed(state))
        self.assertTrue(self.events()[-1]["payload"]["late"])
        with self.assertRaises(EttaError) as caught:
            placement.apply_result(self.home, state, self.cur, results_for(4), NOW)
        self.assertEqual(caught.exception.code, "E_ALREADY_PLACED")

    def test_a_late_placement_leaves_what_was_started_alone(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, self.cur, NOW)
        quizzed(state, "alg_001", mastery=0.9, attempts=1)
        row = store.row(state, "alg_002")
        row["lesson_started"] = TODAY.isoformat()
        store.set_row(state, "alg_002", row)
        before = copy.deepcopy(state["concepts"])
        out = placement.apply_result(self.home, state, self.cur, results_for(2), NOW)
        self.assertEqual(out["seeded"], 2)
        for cid in ("alg_001", "alg_002"):
            self.assertEqual(state["concepts"][cid], before[cid])
        for cid in ("alg_003", "alg_004"):
            self.assertEqual(state["concepts"][cid], placed_row())

    def test_a_placement_after_an_import_skips_what_was_already_placed(self):
        state = self.new_state(placed=False)
        state["onboarding"] = {"complete": True, "placement": {
            "date": "2026-11-01", "correct": 0, "total": 0, "passed": [], "rung": 0, "seeded": 1,
            "skipped": True, "source": "etta-import"}}
        row = store.row(state, "alg_001")
        row.update({"seeded": True, "mastery": C.SEED_MASTERY, "last_correct": "2026-11-01",
                    "due": "2027-01-01"})
        store.set_row(state, "alg_001", row)
        store.commit(self.home, state, "test_setup", {}, NOW)
        self.assertFalse(placement.placed(state))
        out = placement.apply_result(self.home, state, self.cur, results_for(1), NOW)
        self.assertEqual(out["seeded"], 1)
        self.assertEqual(state["concepts"]["alg_001"]["last_correct"], "2026-11-01")
        self.assertEqual(state["concepts"]["alg_002"], placed_row())
        self.assertTrue(state["onboarding"]["placement"]["late"])

    def test_a_late_placement_that_adds_nothing_does_not_say_from_the_beginning(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, self.cur, NOW)
        out = placement.apply_result(self.home, state, self.cur, results_for(0), NOW)
        self.assertEqual(out["seeded"], 0)
        self.assertNotIn("from the beginning", out["say"])
        self.assertIn(out["start"]["title"], out["say"])


class AlreadyPlacedTests(HomeCase):
    def assert_already_placed(self, call, fix_mentions):
        state = self.reload()
        before = copy.deepcopy({k: v for k, v in state.items() if not k.startswith("_")})
        with self.assertRaises(EttaError) as caught:
            call(state)
        self.assertEqual(caught.exception.code, "E_ALREADY_PLACED")
        self.assertIn(fix_mentions, caught.exception.fix)
        self.assertEqual({k: v for k, v in state.items() if not k.startswith("_")}, before)
        self.assertEqual(self.reload()["seq"], before["seq"])

    def test_apply_twice(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, self.cur, results_for(1), NOW)
        self.assert_already_placed(
            lambda s: placement.apply_result(self.home, s, self.cur, results_for(4, True, True), NOW),
            "testout")
        self.assertEqual(set(self.reload()["concepts"]), ids(1, 2))

    def test_the_fix_names_the_capstone_test_out(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, self.cur, results_for(1), NOW)
        self.assert_already_placed(
            lambda s: placement.apply_result(self.home, s, self.cur, results_for(1), NOW), "capstone")

    def test_skip_after_apply(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, self.cur, results_for(2), NOW)
        self.assert_already_placed(lambda s: placement.skip(self.home, s, self.cur, NOW), "testout")
        self.assertFalse(self.reload()["onboarding"]["placement"]["skipped"])

    def test_skip_twice(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, self.cur, NOW)
        self.assert_already_placed(lambda s: placement.skip(self.home, s, self.cur, NOW),
                                   "--kind placement")

    def test_skip_once_onboarding_is_complete(self):
        self.new_state(placed=True)
        self.assert_already_placed(lambda s: placement.skip(self.home, s, self.cur, NOW),
                                   "--kind placement")


class SkipAfterATestoutTests(HomeCase):
    """A learner who passed a capstone test-out before onboarding finished keeps what it placed."""

    def pass_the_algebra_capstone_testout(self, state):
        quiz = choice_quiz("Capstone", C.QUIZ_KINDS["testout"][0], 2)
        quizflow.new(self.home, state, self.cur, "alg_012", "testout", quiz, NOW)
        quizflow.submit(self.home, state, self.cur, answers_for(quiz), NOW)
        return quizflow.record(self.home, state, self.cur, judgments_for(quiz), None, NOW)

    def test_a_passed_capstone_testout_before_placement_opens_the_plan(self):
        state = self.new_state(placed=False)
        passed = self.pass_the_algebra_capstone_testout(state)
        self.assertIs(passed["passed"], True)
        self.assertTrue(state["onboarding"]["complete"])
        plan = session.build(state, self.cur, TODAY)
        self.assertEqual(plan["mode"], "normal")
        self.assertTrue(plan["queue"])
        # the placement quiz can still be taken afterward, and only adds to what is placed
        self.assertFalse(placement.placed(state))
        out = placement.apply_result(self.home, state, self.cur, results_for(4, True, True),
                                     NOW + timedelta(days=1))
        self.assertTrue(state["onboarding"]["placement"]["late"])
        self.assertEqual(set(out["seeded_by_domain"]) - {"trigonometry", "precalculus"}, set())

    def test_skip_reports_how_many_concepts_a_testout_already_placed(self):
        state = self.new_state(placed=False)
        placement.credit_subject(state, self.cur, "alg_012", TODAY)     # eleven algebra concepts
        out = placement.skip(self.home, state, self.cur, NOW)
        self.assertTrue(out["say"].startswith("Placement skipped; 11 concepts are already placed from your test-out."),
                        out["say"])
        self.assertNotIn("nothing is marked as known", out["say"])
        self.assertNotIn("from the beginning", out["say"])
        self.assertEqual(len(self.reload()["concepts"]), 11)

    def test_skip_with_nothing_placed_says_so(self):
        state = self.new_state(placed=False)
        out = placement.skip(self.home, state, self.cur, NOW)
        self.assertIn("Placement skipped, nothing is marked as known.", out["say"])


class PlacedTests(unittest.TestCase):
    def test_only_a_real_placement_counts(self):
        real_record = {"date": "2026-12-21", "correct": 3, "total": 6, "passed": [], "rung": 2,
                       "seeded": 4, "skipped": False}
        cases = [
            ({}, False),
            ({"onboarding": None}, False),
            ({"onboarding": {"complete": False, "placement": None}}, False),
            ({"onboarding": {"complete": True, "placement": None}}, False),
            ({"onboarding": {"complete": True, "placement": dict(real_record, skipped=True)}}, False),
            ({"onboarding": {"complete": True, "placement": dict(real_record, total=0)}}, False),
            ({"onboarding": {"complete": True, "placement": "yes"}}, False),
            ({"onboarding": {"complete": True, "placement": real_record}}, True),
            ({"onboarding": {"complete": True, "placement": dict(real_record, late=True)}}, True),
        ]
        for state, want in cases:
            with self.subTest(state=state):
                self.assertEqual(placement.placed(state), want)
                if want:
                    with self.assertRaises(EttaError) as caught:
                        placement.refuse_if_placed(state)
                    self.assertEqual(caught.exception.code, "E_ALREADY_PLACED")
                    self.assertTrue(caught.exception.fix)
                else:
                    self.assertIsNone(placement.refuse_if_placed(state))


class CreditSubjectTests(HomeCase):
    TRIG_CREDIT = ids(1, 4, "trig") | ids(1, 12)     # the subject (not its capstone) and all of algebra

    def test_a_capstone_credits_its_subject_and_everything_beneath_it(self):
        state = self.new_state()
        seq = state["seq"]
        out = placement.credit_subject(state, self.cur, "trig_005", TODAY)
        self.assertEqual(out, {"n": 16, "by_domain": {"algebra": 12, "trigonometry": 4}})
        self.assertEqual(set(state["concepts"]), self.TRIG_CREDIT)
        for cid in self.TRIG_CREDIT:
            self.assertEqual(state["concepts"][cid], placed_row(by="testout"), cid)
        assert_closed(self, self.cur, self.TRIG_CREDIT)
        self.assertEqual((self.reload()["seq"], self.reload()["concepts"]), (seq, {}), "the caller commits")

    def test_the_capstone_itself_is_left_to_its_own_quiz(self):
        state = self.new_state()
        placement.credit_subject(state, self.cur, "trig_005", TODAY)
        self.assertNotIn("trig_005", state["concepts"])
        self.assertEqual(session.status(state, self.cur, "trig_005", TODAY)["status"], "available")

    def test_started_or_placed_concepts_are_left_alone(self):
        state = self.new_state()
        quizzed(state, "alg_001", mastery=0.4, attempts=2)
        seeded(state, "alg_002")
        state["concepts"]["alg_002"]["due"] = "2027-03-01"
        row = store.row(state, "trig_001")
        row["lesson_done"] = TODAY.isoformat()
        store.set_row(state, "trig_001", row)
        before = copy.deepcopy(state["concepts"])
        out = placement.credit_subject(state, self.cur, "trig_005", TODAY)
        self.assertEqual(out, {"n": 13, "by_domain": {"algebra": 10, "trigonometry": 3}})
        for cid in ("alg_001", "alg_002", "trig_001"):
            self.assertEqual(state["concepts"][cid], before[cid])

    def test_a_subject_with_nothing_beneath_it(self):
        state = self.new_state()
        out = placement.credit_subject(state, self.cur, "alg_012", "2026-12-21")
        self.assertEqual(out, {"n": 11, "by_domain": {"algebra": 11}})
        self.assertEqual(set(state["concepts"]), ids(1, 11))
        counts = session.counts(state, self.cur, TODAY)
        self.assertEqual((counts["completed"], counts["unverified"]), (11, 11))

    def test_a_topic_missed_on_a_test_out_that_passed_is_not_placed_then_or_later(self):
        state = self.new_state()
        for cid, quiz in (("alg_003", "q-passed"), ("alg_005", "q-failed"), ("trig_002", "q-now")):
            row = store.row(state, cid)
            row["mistakes"] = [{"date": "2026-12-20", "q": "x", "a": "7",
                                "source": {"quiz": quiz, "q": "q1"}}]
            store.set_row(state, cid, row)
        placement.mark(state, ["alg_001"], TODAY, "q-passed")       # by this an earlier pass is known
        placement.credit_subject(state, self.cur, "trig_005", TODAY, by="q-now")
        placed = {cid for cid, row in state["concepts"].items() if row.get("seeded")}
        # Missed on a pass: taught. Missed on a test-out that failed (alg_005): the pass since speaks for it.
        self.assertEqual(self.TRIG_CREDIT - placed, {"alg_003", "trig_002"})

    def test_a_school_subject_whose_own_test_out_was_not_passed_is_not_placed_whole(self):
        state = self.new_state()
        row = dict(store.row(state, "alg_012"), testouts={"date": "2026-12-20", "n": 1})
        store.set_row(state, "alg_012", row)
        self.assertEqual(set(placement.subject_credit_ids(state, self.cur, "trig_005")),
                         ids(1, 4, "trig") | ids(1, 8), "what trigonometry builds on, and no more")
        quizzed(state, "alg_012", mastery=0.9)      # passed since
        self.assertIn("alg_011", placement.subject_credit_ids(state, self.cur, "trig_005"))

    def test_crediting_twice_adds_nothing(self):
        state = self.new_state()
        placement.credit_subject(state, self.cur, "alg_012", TODAY)
        snapshot = copy.deepcopy(state["concepts"])
        out = placement.credit_subject(state, self.cur, "alg_012", TODAY + timedelta(days=5))
        self.assertEqual(out, {"n": 0, "by_domain": {}})
        self.assertEqual(state["concepts"], snapshot)

    def test_subject_credit_ids_reads_only_and_keeps_canonical_order(self):
        state = self.new_state()
        quizzed(state, "alg_003", mastery=0.9)
        snapshot = copy.deepcopy(state["concepts"])
        chosen = placement.subject_credit_ids(state, self.cur, "trig_005")
        self.assertEqual(state["concepts"], snapshot)
        self.assertEqual(chosen, [cid for cid in self.cur.ids() if cid in self.TRIG_CREDIT - {"alg_003"}])


class OneWriterOfTheMarkTests(HomeCase):
    """C343: the placed mark is written by placement.mark alone (the quiz flow's test-out path
    calls it, and credit_subject passes on which test-out placed the rows), and
    placement.unplace takes it off again."""

    def test_mark_writes_the_five_fields_and_unplace_takes_them_back(self):
        state = self.new_state(placed=False)
        placement.mark(state, ["alg_001", "alg_002"], TODAY, "q-20261221-150000-alg_010")
        due = (TODAY + timedelta(days=C.SEED_REVIEW_DAYS)).isoformat()
        for cid in ("alg_001", "alg_002"):
            self.assertEqual(state["concepts"][cid],
                             {"seeded": True, "seeded_by": "q-20261221-150000-alg_010",
                              "mastery": C.SEED_MASTERY, "last_correct": TODAY.isoformat(), "due": due})
        row = store.row(state, "alg_001")
        row["seeded_also"] = ["q-other"]
        placement.unplace(row)
        store.set_row(state, "alg_001", row)
        self.assertNotIn("alg_001", {cid for cid, kept in state["concepts"].items() if kept})
        self.assertEqual(store.row(state, "alg_001"), store.row({}, "alg_001"))

    def test_a_subject_credit_names_the_test_out_that_gave_it(self):
        state = self.new_state(placed=False)
        placement.credit_subject(state, self.cur, "alg_012", TODAY, by="q-20261221-150000-alg_012")
        self.assertEqual({row["seeded_by"] for row in state["concepts"].values()}, {"q-20261221-150000-alg_012"})
        # without it, as rows were written before the quiz id was kept
        older = {"concepts": {}}
        placement.credit_subject(older, self.cur, "alg_012", TODAY)
        self.assertEqual({row["seeded_by"] for row in older["concepts"].values()}, {placement.BY_TESTOUT})


class PlacementDataTests(HomeCase):
    def custom(self, placement_data):
        folder = tempfile.mkdtemp(prefix="etta-placement-", dir=self.tmp)
        return write_curriculum(folder, placement=placement_data)

    def test_missing_or_broken_placement_file_is_a_clear_error(self):
        cur = self.custom({"ladder": [{"probe": "alg_999", "seed_modules": []}], "side": []})
        with self.assertRaises(EttaError) as caught:
            placement.probes(cur)
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
        self.assertIn("alg_999", caught.exception.message)

        os.remove(os.path.join(os.path.dirname(cur.data_dir), placement.PLACEMENT_FILE))
        state = self.new_state(placed=False)
        with self.assertRaises(EttaError) as caught:
            placement.apply_result(self.home, state, cur, results_for(4), NOW)
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
        self.assertTrue(caught.exception.fix)
        self.assertFalse(state["onboarding"]["complete"], "nothing was changed")

    def test_except_must_be_a_list(self):
        data = small_placement()
        data["ladder"][0]["except"] = "alg_001"
        with self.assertRaises(EttaError) as caught:
            placement.probes(self.custom(data))
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
        self.assertIn("except", caught.exception.message)

    def test_except_leaves_out_concepts_the_probe_gives_no_evidence_for(self):
        data = small_placement()
        data["ladder"][3]["except"] = ["alg_010"]        # in Quadratics, but alg_009 does not rest on it
        cur = self.custom(data)
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, cur, results_for(4), NOW)
        self.assertEqual(set(state["concepts"]), ids(1, 9))
        self.assertEqual(out["seeded"], 9)
        assert_closed(self, cur, set(state["concepts"]))

    def test_except_never_removes_what_the_probe_itself_rests_on(self):
        data = small_placement()
        data["ladder"][3]["except"] = ["alg_007"]        # alg_009 needs it, so it stays
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, self.custom(data), results_for(4), NOW)
        self.assertIn("alg_007", state["concepts"])


class ShippedPlacementTests(HomeCase):
    """The shipped curriculum and placement table, for properties only (the content changes)."""

    def setUp(self):
        super().setUp()
        self.cur = real()
        with open(os.path.join(_data_dir(), placement.PLACEMENT_FILE), encoding="utf-8") as handle:
            data = json.load(handle)
        self.ladder = [step["probe"] for step in data["ladder"]]
        self.sides = [step["probe"] for step in data["side"]]

    def answers(self, rung, side_flags):
        correct = set(self.ladder[:rung]) | {p for p, ok in zip(self.sides, side_flags) if ok}
        return [{"concept_id": p, "correct": p in correct} for p in self.ladder + self.sides]

    def test_probes_exist_climb_and_fit_on_a_screen(self):
        probes = placement.probes(self.cur)
        self.assertEqual([p["id"] for p in probes], self.ladder + self.sides)
        self.assertEqual(len(probes), C.QUIZ_KINDS["placement"][0])
        positions = [self.cur.position(p) for p in self.ladder]
        self.assertEqual(positions, sorted(positions))
        for probe in probes:
            self.assertTrue(probe["objectives"], probe["id"])
            self.assertNotEqual(self.cur.kind(probe["id"]), "capstone")
        # Read once, from `placement probes`, never with every status: a little room for the
        # error patterns each probe carries for its wrong options.
        size = len(json.dumps(probes, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLess(size, 4 * 1024)

    def test_every_outcome_seeds_a_closed_set_and_offers_reachable_work(self):
        for rung in range(len(self.ladder) + 1):
            for flags in itertools.product((False, True), repeat=len(self.sides)):
                with self.subTest(rung=rung, sides=flags):
                    self.setUp()
                    state = self.new_state(placed=False)
                    out = placement.apply_result(self.home, state, self.cur, self.answers(rung, flags), NOW)
                    seeds = set(state["concepts"])
                    self.assertEqual(out["seeded"], len(seeds))
                    assert_closed(self, self.cur, seeds)
                    self.assertFalse([cid for cid in seeds if self.cur.kind(cid) == "capstone"])
                    if seeds:
                        assert_session_offers_reachable_work(self, state, self.cur, seeds)

    def test_nothing_right_starts_at_the_first_concept(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur,
                                     self.answers(0, [False] * len(self.sides)), NOW)
        self.assertEqual(out["start"]["id"], self.cur.ids()[0])

    def test_everything_right_starts_past_the_seeds_on_held_ground(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur,
                                     self.answers(len(self.ladder), [True] * len(self.sides)), NOW)
        start = out["start"]["id"]
        self.assertNotEqual(start, self.cur.ids()[0])
        self.assertNotIn(start, state["concepts"])
        for pid in self.cur.prereqs(start):
            self.assertTrue(session.held(state, self.cur, pid, TODAY), pid)

    def vouched(self, probe):
        """What one passed probe's step vouches for: its modules but its exceptions,
        the probe and everything it rests on."""
        plan = placement._plan(self.cur)
        step = next(s for s in plan["ladder"] + plan["side"] if s["probe"] == probe)
        return placement._seeds_for(self.cur, step)

    def test_no_outcome_starts_at_a_concept_a_passed_probe_vouches_for(self):
        for rung in range(len(self.ladder) + 1):
            for flags in itertools.product((False, True), repeat=len(self.sides)):
                with self.subTest(rung=rung, sides=flags):
                    self.setUp()
                    state = self.new_state(placed=False)
                    out = placement.apply_result(self.home, state, self.cur, self.answers(rung, flags), NOW)
                    counted = set(self.ladder[:rung]) | {
                        p for p, ok, step in zip(self.sides, flags, placement._plan(self.cur)["side"])
                        if ok and rung >= step["min_rung"]}
                    for probe in counted:
                        self.assertNotIn(out["start"]["id"], self.vouched(probe), probe)
                    # A concept no probe tests is never placed, and the result says so.
                    tested = set().union(*(self.vouched(p) for p in self.ladder + self.sides))
                    if out["seeded"] and out["start"]["id"] not in tested:
                        self.assertIs(out["start_untested"], True)
                        self.assertIn("Placement does not test %s, so we'll start there"
                                      % out["start"]["title"], out["say"])
                    else:
                        self.assertNotIn("start_untested", out)
                    self.assertFalse(set(state["concepts"]) - tested)

    def test_every_rung_seeds_a_closed_set_on_its_own(self):
        for rung in range(len(self.ladder) + 1):
            with self.subTest(rung=rung):
                self.setUp()
                state = self.new_state(placed=False)
                placement.apply_result(self.home, state, self.cur,
                                       self.answers(rung, [False] * len(self.sides)), NOW)
                assert_closed(self, self.cur, set(state["concepts"]))

    def test_a_placed_start_comes_with_a_check_that_can_be_planned(self):
        # SPEC-2 3.6: the check named with the start is a real "check" quiz the flow accepts.
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, self.cur,
                                     self.answers(len(self.ladder), [True] * len(self.sides)), NOW)
        check = out["check"]
        self.assertEqual((check["kind"], check["for"]), ("check", out["start"]["id"]))
        self.assertIn(check["id"], state["concepts"])
        self.assertIn(check["id"], self.cur.prereqs(out["start"]["id"]))

    def test_a_capstone_credit_is_closed_on_the_shipped_curriculum(self):
        for entry in self.cur.domains():
            capstone = self.cur.capstone(entry["domain"])
            if not capstone:
                continue
            with self.subTest(subject=entry["domain"]):
                state = {"concepts": {}}
                out = placement.credit_subject(state, self.cur, capstone, TODAY)
                credited = set(state["concepts"])
                self.assertEqual(out["n"], len(credited))
                self.assertEqual(sum(out["by_domain"].values()), out["n"])
                left = set(placement.subject_left_out(self.cur, capstone, {})["ids"])
                self.assertTrue(set(self.cur.domain_concepts(entry["domain"])) - {capstone} - left <= credited)
                self.assertNotIn(capstone, credited)
                self.assertFalse(left & credited, "nothing resting on a later subject is credited")
                later = [d["domain"] for d in self.cur.domains()
                         if self.cur.domain_rank(d["domain"]) > self.cur.domain_rank(entry["domain"])]
                self.assertFalse([cid for cid in credited if self.cur.domain(cid) in later])
                assert_closed(self, self.cur, credited)
                for domain in placement.SCHOOL_SUBJECTS:
                    if self.cur.domain_rank(domain) < self.cur.domain_rank(entry["domain"]):
                        self.assertTrue(set(self.cur.domain_concepts(domain)) <= credited, domain)

    def test_after_a_calculus_test_out_the_next_subject_is_open(self):
        # Before 1.20.0 the plan went back to Literal Equations, and 42 school topics calculus does not use
        # held up vectors, linear systems and mechanics.
        state = {"concepts": {}, "onboarding": {"complete": True}}
        capstone = self.cur.capstone("single_variable_calculus")
        placement.credit_subject(state, self.cur, capstone, TODAY)
        quizzed(state, capstone, mastery=0.9)
        for domain in ("multivariable_calculus", "linear_algebra", "classical_mechanics"):
            plan = session.build(state, self.cur, TODAY, domain=domain)
            new = [item["id"] for item in plan["queue"] if item["kind"] == "new"]
            self.assertEqual([self.cur.domain(cid) for cid in new], [domain], domain)
        new = [item["id"] for item in session.build(state, self.cur, TODAY)["queue"] if item["kind"] == "new"]
        self.assertEqual([self.cur.domain(cid) for cid in new], ["multivariable_calculus"])

    def test_what_waits_for_a_later_subject_waits_only_until_it_is_held(self):
        capstone = self.cur.capstone("thermodynamics")
        self.assertIn(capstone, placement.subject_left_out(self.cur, capstone, {})["ids"])
        state = {"concepts": {}}
        placement.credit_subject(state, self.cur, self.cur.capstone("quantum_mechanics"), TODAY)
        self.assertEqual(placement.subject_left_out(self.cur, capstone, state)["ids"], [])
        out = placement.credit_subject(state, self.cur, capstone, TODAY)
        self.assertGreater(out["by_domain"]["thermodynamics"], 0)
        self.assertFalse([cid for cid in self.cur.domain_concepts("thermodynamics")
                          if cid != capstone and not store.row(state, cid)["seeded"]])
        # Being quizzed is not enough: the later topic has to be complete.
        waits = [cid for cid in self.cur.ancestors(capstone) if self.cur.domain(cid) == "quantum_mechanics"]
        quizzed(state, waits[0], mastery=0.5)
        self.assertIn(capstone, placement.subject_left_out(self.cur, capstone, state)["ids"])


def _data_dir():
    return os.path.dirname(os.path.normpath(real().data_dir))


if __name__ == "__main__":
    unittest.main()
