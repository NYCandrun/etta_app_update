"""placement.py: the probes, seeding for every ladder outcome, skip, and the
guarantee that what is seeded never leaves a gap in the prerequisite graph."""

import copy
import json
import os
import shutil
import unittest
from datetime import date, timedelta

from test_flows_core_support import CUR, HomeCase, NOW, TODAY, alg, days_from_today, quizzed

from ettalib import constants as C
from ettalib import curriculum, placement, session, store
from ettalib.errors import EttaError

LADDER = ["alg_010", "alg_025", "alg_042", "alg_051"]
PRECALC = "precalc_001"     # counts from rung 3
TRIG = "trig_007"           # counts from rung 2

# What the ladder alone seeds at each rung: algebra from the start, in order.
LADDER_SEEDS = {0: set(), 1: alg(1, 10), 2: alg(1, 25), 3: alg(1, 42), 4: alg(1, 51)}
# What a side probe adds on top, by rung (worked out by hand from the curriculum).
PRECALC_ADDS = {3: {"alg_052", "alg_053", "precalc_001"},
                4: {"alg_052", "alg_053", "precalc_001"}}
TRIG_ADDS = {2: {"alg_029", "alg_043", "trig_001", "trig_005", "trig_007"},
             3: {"alg_043", "trig_001", "trig_005", "trig_007"},
             4: {"trig_001", "trig_005", "trig_007"}}


def results_for(rung, precalc=False, trig=False):
    """Answers of a learner who passes the first `rung` ladder probes and the named side probes."""
    correct = set(LADDER[:rung])
    if precalc:
        correct.add(PRECALC)
    if trig:
        correct.add(TRIG)
    return [{"concept_id": probe, "correct": probe in correct} for probe in LADDER + [PRECALC, TRIG]]


def expected_seeds(rung, precalc, trig):
    seeds = set(LADDER_SEEDS[rung])
    if precalc:
        seeds |= PRECALC_ADDS.get(rung, set())
    if trig:
        seeds |= TRIG_ADDS.get(rung, set())
    return seeds


class ProbeTests(unittest.TestCase):
    def test_six_probes_in_asking_order(self):
        probes = placement.probes(CUR)
        self.assertEqual([p["id"] for p in probes], LADDER + [PRECALC, TRIG])
        self.assertEqual(len(probes), C.QUIZ_KINDS["placement"][0])

    def test_each_probe_carries_a_brief_for_one_question(self):
        for probe in placement.probes(CUR):
            with self.subTest(probe=probe["id"]):
                self.assertEqual(set(probe), {"id", "title", "domain", "tier", "objectives"})
                concept = CUR.concept(probe["id"])
                self.assertEqual(probe["title"], concept["title"])
                self.assertEqual(probe["domain"], concept["domain"])
                self.assertEqual(probe["tier"], concept["tier"])
                self.assertEqual(probe["objectives"], concept["learning_objectives"])
                self.assertTrue(probe["objectives"])

    def test_probes_are_small_enough_to_print(self):
        size = len(json.dumps(placement.probes(CUR), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLess(size, 3 * 1024)

    def test_ladder_probes_climb_through_algebra(self):
        ids = CUR.ids()
        self.assertEqual(sorted(LADDER, key=ids.index), LADDER)
        self.assertTrue(all(CUR.domain(p) == "algebra" for p in LADDER))


class ApplyResultTests(HomeCase):
    def test_every_rung_with_and_without_the_side_probes(self):
        expected_counts = {}
        for rung in range(5):
            for precalc in (False, True):
                for trig in (False, True):
                    with self.subTest(rung=rung, precalc=precalc, trig=trig):
                        self.setUp()    # a fresh home for each outcome
                        state = self.new_state(placed=False)
                        out = placement.apply_result(self.home, state, CUR,
                                                     results_for(rung, precalc, trig), NOW)
                        want = expected_seeds(rung, precalc, trig)
                        expected_counts[(rung, precalc, trig)] = len(want)
                        self.check_outcome(state, out, rung, want, precalc + trig)
        # the sizes, written out so a curriculum change that shifts them is noticed
        self.assertEqual(expected_counts[(0, True, True)], 0)
        self.assertEqual(expected_counts[(1, True, True)], 10)
        self.assertEqual(expected_counts[(2, True, False)], 25)
        self.assertEqual(expected_counts[(2, True, True)], 30)
        self.assertEqual(expected_counts[(3, False, False)], 42)
        self.assertEqual(expected_counts[(3, True, True)], 49)
        self.assertEqual(expected_counts[(4, False, False)], 51)
        self.assertEqual(expected_counts[(4, True, True)], 57)

    def check_outcome(self, state, out, rung, want, sides_correct):
        # exactly the expected concepts were seeded, each as a placement, not as an attempt
        self.assertEqual(set(state["concepts"]), want)
        for cid in want:
            self.assertEqual(state["concepts"][cid],
                             {"seeded": True, "mastery": C.SEED_MASTERY, "last_correct": "2026-12-21",
                              "due": days_from_today(C.SEED_REVIEW_DAYS)}, cid)

        # the seeded set is closed under prerequisites: no seeded concept rests on an unseeded one
        for cid in want:
            for pid in CUR.prereqs(cid):
                self.assertIn(pid, want, "%s is seeded but its prerequisite %s is not" % (cid, pid))

        # what the session then offers is new work whose prerequisites are all held
        plan = session.build(state, CUR, TODAY, minutes=60)
        self.assertEqual(plan["mode"], "normal")
        self.assertTrue(plan["queue"])
        for item in plan["queue"]:
            self.assertNotIn(item["id"], want, "a placed concept must not be queued")
            self.assertEqual(item["kind"], "new")
            for pid in CUR.prereqs(item["id"]):
                self.assertTrue(session.held(state, CUR, pid, TODAY),
                                "%s offered while %s is not held" % (item["id"], pid))
        # the whole-curriculum counts agree: every seed is "completed, unverified", nothing else moved
        counts = session.counts(state, CUR, TODAY)
        self.assertEqual(counts["completed"], len(want))
        self.assertEqual(counts["unverified"], len(want))
        self.assertEqual(counts["in_progress"], 0)

        # the result and the onboarding record
        correct = rung + sides_correct
        self.assertEqual((out["correct"], out["total"], out["rung"], out["seeded"]),
                         (correct, 6, rung, len(want)))
        self.assertEqual(out["start"], session.next_up(state, CUR, TODAY))
        self.assertEqual(out["start"], session.build(state, CUR, TODAY)["queue"][0])
        self.assertIn("%d of 6" % correct, out["say"])
        self.assertIn(out["start"]["title"], out["say"])
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-21.jsonl", "state.json"])
        record = state["onboarding"]["placement"]
        self.assertTrue(state["onboarding"]["complete"])
        self.assertEqual(record["date"], "2026-12-21")
        self.assertEqual((record["correct"], record["total"], record["rung"], record["seeded"],
                          record["skipped"]), (correct, 6, rung, len(want), False))
        self.assertEqual(len(record["passed"]), correct)

        # it is all on disk
        saved = self.reload()
        self.assertEqual(saved["concepts"], state["concepts"])
        self.assertEqual(saved["onboarding"], state["onboarding"])
        last = self.events()[-1]
        self.assertEqual(last["type"], "placement")
        self.assertEqual(last["payload"]["rung"], rung)

    def test_side_probes_do_not_count_below_their_rung(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, CUR, results_for(2, precalc=True, trig=True), NOW)
        self.assertNotIn(PRECALC, state["concepts"], "precalculus counts only from rung 3")
        self.assertIn(TRIG, state["concepts"])
        self.assertEqual(out["correct"], 4, "the answer still counts as correct in the score")
        self.assertEqual(state["onboarding"]["placement"]["passed"], ["alg_010", "alg_025", PRECALC, TRIG])

    def test_rung_is_the_unbroken_run_from_the_bottom(self):
        state = self.new_state(placed=False)
        answers = [{"concept_id": "alg_010", "correct": True},
                   {"concept_id": "alg_025", "correct": False},
                   {"concept_id": "alg_042", "correct": True},      # above a miss: not counted
                   {"concept_id": "alg_051", "correct": True},
                   {"concept_id": PRECALC, "correct": True},
                   {"concept_id": TRIG, "correct": True}]
        out = placement.apply_result(self.home, state, CUR, answers, NOW)
        self.assertEqual((out["rung"], out["correct"], out["seeded"]), (1, 5, 10))
        self.assertEqual(set(state["concepts"]), alg(1, 10))

    def test_failing_everything_starts_at_the_first_concept(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, CUR, results_for(0), NOW)
        self.assertEqual((out["correct"], out["rung"], out["seeded"]), (0, 0, 0))
        self.assertEqual(out["start"]["id"], "alg_001")
        self.assertEqual(state["concepts"], {})
        self.assertIn("from the beginning", out["say"])
        self.assertNotIn("marked as placed", out["say"])
        self.assertTrue(state["onboarding"]["complete"])

    def test_passing_everything_starts_past_the_ladder_not_at_alg_001(self):
        # NOTE for the maintainer: the build brief expected this learner to start in
        # precalculus or trigonometry. With the shipped placement.json they do not:
        # the last algebra module (alg_m12, Functions) is in no seed list, and only
        # alg_052/alg_053 come in as prerequisites of precalc_001. So the first
        # concept offered is alg_054, with trigonometry and precalculus open beside it.
        state = self.new_state(placed=False, learner={"target": "astrophysics"})
        out = placement.apply_result(self.home, state, CUR, results_for(4, True, True), NOW)
        self.assertEqual(out["seeded"], 57)
        self.assertNotEqual(out["start"]["id"], "alg_001")
        self.assertEqual(out["start"]["id"], "alg_054")
        self.assertEqual(CUR.meta("alg_054")["module"], "alg_m12")
        self.assertIn("Function Operations and Composition in Algebra", out["say"])
        open_now = [cid for cid in CUR.ids()
                    if session.status(state, CUR, cid, TODAY)["status"] == "available"]
        self.assertEqual(open_now, ["alg_054", "alg_056", "trig_002", "trig_006",
                                    "precalc_015", "precalc_018", "linalg_001"])

    def test_missing_answers_count_as_wrong(self):
        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, CUR, [{"concept_id": "alg_010", "correct": True}], NOW)
        self.assertEqual((out["correct"], out["total"], out["rung"]), (1, 6, 1))

    def test_contradicting_or_unknown_entries_cannot_raise_the_placement(self):
        state = self.new_state(placed=False)
        answers = [{"concept_id": "alg_010", "correct": True},
                   {"concept_id": "alg_010", "correct": False},     # same probe twice, once wrong
                   {"concept_id": "alg_025", "correct": True},
                   {"concept_id": "qm_030", "correct": True},       # not a probe
                   "junk", None]
        out = placement.apply_result(self.home, state, CUR, answers, NOW)
        self.assertEqual((out["correct"], out["total"], out["rung"], out["seeded"]), (1, 6, 0, 0))
        self.assertEqual(state["concepts"], {})

    def test_real_quiz_history_is_never_overwritten(self):
        state = self.new_state(placed=False)
        quizzed(state, "alg_003", mastery=0.4, attempts=2)
        before = copy.deepcopy(state["concepts"]["alg_003"])
        out = placement.apply_result(self.home, state, CUR, results_for(1), NOW)
        self.assertEqual(state["concepts"]["alg_003"], before)
        self.assertEqual(out["seeded"], 9)

    def test_seeds_do_not_fade_and_are_never_queued_until_attempted(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, CUR, results_for(2), NOW)
        for days in (0, 59, 60, 61, 400):
            day = TODAY + timedelta(days=days)
            with self.subTest(days=days):
                self.assertTrue(session.held(state, CUR, "alg_010", day))
                self.assertEqual(session.effective(state, "alg_010", day), C.SEED_MASTERY)
                info = session.status(state, CUR, "alg_010", day)
                self.assertEqual((info["status"], info["unverified"], info["review_due"]),
                                 ("completed", True, False))
                queued = [item["id"] for item in session.build(state, CUR, day, minutes=60)["queue"]]
                self.assertFalse(set(queued) & alg(1, 25))

    def test_exact_profile_also_offers_only_reachable_work(self):
        state = self.new_state(placed=False, settings={"engine_profile": "exact"})
        placement.apply_result(self.home, state, CUR, results_for(3, trig=True), NOW)
        plan = session.build(state, CUR, TODAY)
        self.assertTrue(plan["queue"])
        for item in plan["queue"]:
            self.assertNotIn(item["id"], state["concepts"])
            for pid in CUR.prereqs(item["id"]):
                self.assertTrue(session.held(state, CUR, pid, TODAY, "exact"))

    def test_local_date_follows_the_learner_utc_offset(self):
        # 15:00 UTC is already the 22nd at UTC+10
        state = self.new_state(placed=False, settings={"utc_offset_minutes": 600})
        placement.apply_result(self.home, state, CUR, results_for(1), NOW)
        self.assertEqual(state["onboarding"]["placement"]["date"], "2026-12-22")
        self.assertEqual(state["concepts"]["alg_001"]["due"],
                         (date(2026, 12, 22) + timedelta(days=C.SEED_REVIEW_DAYS)).isoformat())


class AlreadyPlacedTests(HomeCase):
    def assert_already_placed(self, call):
        state = self.reload()
        before = copy.deepcopy({k: v for k, v in state.items() if not k.startswith("_")})
        with self.assertRaises(EttaError) as caught:
            call(state)
        self.assertEqual(caught.exception.code, "E_ALREADY_PLACED")
        self.assertIn("testout", caught.exception.fix)
        self.assertEqual({k: v for k, v in state.items() if not k.startswith("_")}, before)
        self.assertEqual(self.reload()["seq"], before["seq"])

    def test_apply_twice(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, CUR, results_for(1), NOW)
        self.assert_already_placed(
            lambda s: placement.apply_result(self.home, s, CUR, results_for(4, True, True), NOW))
        self.assertEqual(set(self.reload()["concepts"]), alg(1, 10))

    def test_apply_after_skip(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, CUR, NOW)
        self.assert_already_placed(
            lambda s: placement.apply_result(self.home, s, CUR, results_for(4), NOW))
        self.assertEqual(self.reload()["concepts"], {})

    def test_skip_after_apply(self):
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, CUR, results_for(2), NOW)
        self.assert_already_placed(lambda s: placement.skip(self.home, s, CUR, NOW))
        self.assertFalse(self.reload()["onboarding"]["placement"]["skipped"])

    def test_skip_twice(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, CUR, NOW)
        self.assert_already_placed(lambda s: placement.skip(self.home, s, CUR, NOW))


class SkipTests(HomeCase):
    def test_skip_seeds_nothing_and_finishes_onboarding(self):
        state = self.new_state(placed=False)
        self.assertEqual(session.build(state, CUR, TODAY)["mode"], "first_run")
        out = placement.skip(self.home, state, CUR, NOW)
        self.assertEqual((out["skipped"], out["seeded"], out["rung"]), (True, 0, 0))
        self.assertEqual(out["start"]["id"], "alg_001")
        self.assertIn("Real Number System", out["say"])
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-21.jsonl", "state.json"])

        saved = self.reload()
        self.assertEqual(saved["concepts"], {})
        self.assertEqual(saved["onboarding"], {"complete": True, "placement": {
            "date": "2026-12-21", "correct": 0, "total": 0, "passed": [],
            "rung": 0, "seeded": 0, "skipped": True}})
        self.assertEqual(self.events()[-1]["type"], "placement_skip")
        self.assertEqual(session.build(saved, CUR, TODAY)["mode"], "normal")


class PlacementDataTests(HomeCase):
    def copy_of_data(self):
        """A private copy of the skill's data folder; returns (curriculum dir, placement path)."""
        source = os.path.dirname(curriculum.DATA_DIR)
        target = os.path.join(self.tmp, "data")
        shutil.copytree(source, target)
        return os.path.join(target, "curriculum"), os.path.join(target, placement.PLACEMENT_FILE)

    def test_missing_or_broken_placement_file_is_a_clear_error(self):
        data_dir, path = self.copy_of_data()
        cur = curriculum.Curriculum(data_dir)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"ladder": [{"probe": "alg_999", "seed_modules": []}], "side": []}')
        with self.assertRaises(EttaError) as caught:
            placement.probes(cur)
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
        self.assertIn("alg_999", caught.exception.message)

        os.remove(path)
        state = self.new_state(placed=False)
        with self.assertRaises(EttaError) as caught:
            placement.apply_result(self.home, state, cur, results_for(4), NOW)
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
        self.assertFalse(state["onboarding"]["complete"], "nothing was changed")

    def test_a_side_probe_may_list_seed_modules_too(self):
        # Not used by the shipped data. It shows the one-line data change that makes a
        # learner who passes everything start beyond algebra: let the precalculus probe
        # vouch for the Functions module it sits on top of.
        data_dir, path = self.copy_of_data()
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        for step in data["side"]:
            if step["probe"] == PRECALC:
                step["seed_modules"] = ["alg_m12"]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        cur = curriculum.Curriculum(data_dir)

        state = self.new_state(placed=False)
        out = placement.apply_result(self.home, state, cur, results_for(4, True, True), NOW)
        self.assertEqual(out["seeded"], 60)
        self.assertTrue(alg(52, 56) <= set(state["concepts"]))
        self.assertEqual(cur.domain(out["start"]["id"]), "trigonometry")
        for cid in state["concepts"]:
            for pid in cur.prereqs(cid):
                self.assertIn(pid, state["concepts"])

        # still closed when the ladder stopped at rung 3 (quadratics not passed)
        self.setUp()
        state = self.new_state(placed=False)
        placement.apply_result(self.home, state, cur, results_for(3, True, False), NOW)
        self.assertEqual(set(state["concepts"]), alg(1, 42) | alg(52, 56) | {PRECALC})
        for cid in state["concepts"]:
            for pid in cur.prereqs(cid):
                self.assertIn(pid, state["concepts"])


if __name__ == "__main__":
    unittest.main()
