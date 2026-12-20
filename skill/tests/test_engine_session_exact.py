"""session.py under profile "exact": every test in adaptive/session.rs, plus the
skill-side wrapper (modes, queue items) around the ported session builder.

The Rust tests build rows in SQLite; here the same rows are written straight
into the state dict (placement_seeded -> "seeded", last_attempt_at ->
"last_attempt", next_review -> "due", attempt_count -> "attempts").
"""

import unittest

from test_engine_support import TODAY, FakeCurriculum, RankedCurriculum, days_ago, make_state
from ettalib import constants as C
from ettalib import session
from ettalib.errors import EttaError


def exact_state(concepts=None, goal=30, new_per_session=3, **more):
    return make_state(concepts, profile="exact", goal=goal, new_per_session=new_per_session, **more)


def build(state, cur, goal=None):
    return session.build(state, cur, TODAY, minutes=goal)


class RustSessionFixtures(unittest.TestCase):

    def test_load_all_round_trips_prerequisites(self):
        # Rust: load_all_round_trips_prerequisites_through_sqlite. There is no
        # SQL row mapper here; the equivalent is that prerequisites come from
        # the curriculum and untouched concepts get default rows. (The app reads
        # rows ORDER BY id; here that order is the curriculum's position.)
        cur = FakeCurriculum([("alg_002", "algebra", ["alg_001"]), ("alg_001", "algebra", [])])
        state = exact_state()
        row = session.learner_row(state, "alg_002")
        self.assertEqual((row["mastery"], row["ease"], row["interval"], row["attempts"]),
                         (0.0, 2.5, 1, 0))
        self.assertIsNone(row["due"])
        self.assertFalse(row["seeded"])
        self.assertEqual(session.status(state, cur, "alg_002", TODAY)["blocked_by"], ["alg_001"])
        self.assertEqual(session.status(state, cur, "alg_001", TODAY)["status"], "available")
        self.assertEqual(build(state, cur)["concepts_new"], ["alg_001"])

    def test_budget_allows_more_than_one_and_scales_with_goal(self):
        self.assertGreater(session.exact_new_budget(3, 60), 1)
        self.assertEqual(session.exact_new_budget(3, 15), 3)
        self.assertEqual(session.exact_new_budget(3, 60), 3 + 3)

    def test_budget_is_capped(self):
        self.assertLessEqual(session.exact_new_budget(10, 60), 12)

    def test_interleave_weaves_new_and_review(self):
        out = session.interleave(["n1", "n2"], ["r1", "r2", "r3"])
        self.assertEqual(out, ["n1", "r1", "n2", "r2", "r3"])

    def test_gating_uses_effective_not_raw_mastery(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"])])
        state = exact_state({"alg_001": {"mastery": 0.95, "ease": 1.3, "interval": 1,
                                         "last_correct": days_ago(120), "attempts": 5}})
        self.assertGreaterEqual(session.learner_row(state, "alg_001")["mastery"], C.GATE)
        self.assertLess(session.effective(state, "alg_001", TODAY), C.GATE)
        self.assertEqual(session.status(state, cur, "alg_002", TODAY)["status"], "locked")

    def test_placement_seeded_prereq_does_not_decay_or_relock(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []),
            ("alg_010", "algebra", []),
            ("prec_001", "precalc", ["alg_001"]),
            ("prec_002", "precalc", ["alg_010"]),
        ])
        seeded = {"mastery": 0.85, "ease": 2.5, "interval": 1, "last_correct": days_ago(30),
                  "attempts": 0, "seeded": True}
        attempted = dict(seeded, attempts=4, seeded=False)
        state = exact_state({"alg_001": seeded, "alg_010": attempted,
                             "prec_001": {"mastery": 0.3}, "prec_002": {"mastery": 0.3}})

        self.assertAlmostEqual(session.effective(state, "alg_001", TODAY), 0.85, delta=1e-9)
        self.assertLess(session.effective(state, "alg_010", TODAY), C.GATE)

        self.assertEqual(session.status(state, cur, "prec_001", TODAY)["status"], "available")
        self.assertEqual(session.status(state, cur, "prec_002", TODAY)["status"], "locked")
        seeded_status = session.status(state, cur, "alg_001", TODAY)
        self.assertEqual(seeded_status["status"], "completed")
        self.assertTrue(seeded_status["unverified"])

    def test_decay_clock_keys_to_last_attempt(self):
        # (a) never correct, last attempted 120 days ago: decays from that attempt.
        # (b) last correct 90 days ago but attempted (wrong) today: clock refreshed.
        state = exact_state({
            "alg_001": {"mastery": 0.75, "attempts": 5, "last_attempt": days_ago(120)},
            "alg_002": {"mastery": 0.75, "attempts": 5, "last_correct": days_ago(90),
                        "last_attempt": days_ago(0)},
        })
        self.assertLess(session.effective(state, "alg_001", TODAY), 0.5)
        self.assertGreater(session.effective(state, "alg_002", TODAY), 0.7)

    def test_session_cap_tracks_daily_goal_between_3_and_12(self):
        self.assertEqual(session.exact_session_cap(15), 3)
        self.assertEqual(session.exact_session_cap(30), 3)
        self.assertEqual(session.exact_session_cap(45), 5)
        self.assertEqual(session.exact_session_cap(60), 7)
        self.assertEqual(session.exact_session_cap(120), 12)

    def test_total_queue_capped_by_daily_goal(self):
        ids = ["alg_%03d" % (i + 1) for i in range(20)]
        cur = FakeCurriculum([(cid, "algebra", []) for cid in ids]
                             + [("trig_001", "trigonometry", []), ("trig_002", "trigonometry", [])])
        overdue = {"mastery": 0.5, "attempts": 3, "last_correct": days_ago(1), "due": days_ago(1)}
        state = exact_state({cid: dict(overdue) for cid in ids})

        plan = build(state, cur, goal=15)
        self.assertEqual(len(plan["interleaved_set"]), 3)
        self.assertEqual(len(plan["concepts_new"]), 2)
        self.assertEqual(len(plan["concepts_review"]), 1)
        self.assertEqual(plan["estimated_minutes"], 3 * C.MINUTES_PER_CONCEPT)

        plan = build(state, cur, goal=60)
        self.assertEqual(len(plan["interleaved_set"]), 7)

    def test_frontier_domain_leads_new_concepts_over_early_alphabet_siblings(self):
        cur = FakeCurriculum([
            ("alg_010", "algebra", []),
            ("svc_001", "single_variable_calculus", []),
            ("svc_002", "single_variable_calculus", ["svc_001"]),
            ("astr_001", "astrophysics", []),
        ])
        state = exact_state({"svc_001": {"mastery": 0.95, "attempts": 4,
                                         "last_correct": days_ago(0), "due": days_ago(-30)}})
        plan = build(state, cur)
        self.assertEqual(plan["concepts_new"], ["svc_002", "alg_010", "astr_001"])
        self.assertEqual(plan["interleaved_set"][0], "svc_002")

    def test_empty_session_fallback_skips_completed_concepts(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", [])])
        fresh = {"attempts": 4, "last_correct": days_ago(0), "due": days_ago(-30)}
        state = exact_state({"alg_001": dict(fresh, mastery=0.95),
                             "alg_002": dict(fresh, mastery=0.7, attempts=2)})
        plan = build(state, cur)
        self.assertEqual(plan["concepts_new"], ["alg_002"])

        state["concepts"]["alg_002"]["mastery"] = 0.95
        plan = build(state, cur)
        self.assertEqual(plan["interleaved_set"], [])


class ExactGatingAndReview(unittest.TestCase):

    def test_status_names(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
                              ("alg_003", "algebra", [])])
        state = exact_state({
            "alg_001": {"mastery": 0.7, "attempts": 2, "last_attempt": days_ago(0)},
            "alg_003": {"mastery": 0.9, "attempts": 2, "last_correct": days_ago(0)},
        })
        self.assertEqual(session.status(state, cur, "alg_001", TODAY)["status"], "in_progress")
        self.assertEqual(session.status(state, cur, "alg_002", TODAY),
                         {"status": "locked", "review_due": False, "unverified": False,
                          "blocked_by": ["alg_001"]})
        self.assertEqual(session.status(state, cur, "alg_003", TODAY)["status"], "completed")
        self.assertFalse(session.held(state, cur, "alg_001", TODAY))
        self.assertTrue(session.held(state, cur, "alg_003", TODAY))

    def test_started_work_never_locks_even_when_a_prerequisite_fades(self):
        # SPEC-2 2.3: the app could lock a quizzed concept again; neither profile does now.
        # Concepts nobody has started still lock on a faded prerequisite, as in the app.
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
                              ("alg_003", "algebra", ["alg_001"])])
        state = exact_state({
            "alg_001": {"mastery": 0.9, "attempts": 3, "last_correct": days_ago(40)},
            "alg_002": {"mastery": 0.7, "attempts": 2, "last_attempt": days_ago(0)},
        })
        self.assertLess(session.effective(state, "alg_001", TODAY), C.GATE)
        self.assertEqual(session.status(state, cur, "alg_002", TODAY),
                         {"status": "in_progress", "review_due": True, "unverified": False,
                          "blocked_by": []})
        self.assertEqual(session.status(state, cur, "alg_003", TODAY)["status"], "locked")
        state["concepts"]["alg_002"]["mastery"] = 0.95
        self.assertEqual(session.status(state, cur, "alg_002", TODAY)["status"], "completed")

    def test_review_is_due_when_dated_forced_or_faded(self):
        state = exact_state({
            "dated": {"mastery": 0.9, "attempts": 1, "last_correct": days_ago(0), "due": days_ago(0)},
            "unscheduled": {"mastery": 0.9, "attempts": 1, "last_correct": days_ago(0)},
            "forced": {"mastery": 0.9, "ease": 3.5, "attempts": 1, "last_correct": days_ago(60),
                       "last_attempt": days_ago(0), "due": days_ago(-30)},
            "faded": {"mastery": 0.7, "attempts": 1, "last_correct": days_ago(10), "due": days_ago(-30)},
            "fine": {"mastery": 0.7, "attempts": 1, "last_correct": days_ago(1), "due": days_ago(-30)},
            "untouched": {"mastery": 0.2, "due": days_ago(5)},
        })
        for cid, expected in [("dated", True), ("unscheduled", True), ("forced", True),
                              ("faded", True), ("fine", False), ("untouched", False)]:
            self.assertEqual(session.is_due(state, cid, TODAY), expected, cid)

    def test_reviews_in_the_new_concepts_domain_lead_then_most_faded(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []),
            ("trig_001", "trigonometry", []), ("trig_002", "trigonometry", []),
            ("trig_003", "trigonometry", []),
        ])
        due = {"attempts": 2, "last_correct": days_ago(0), "due": days_ago(1)}
        state = exact_state({
            "alg_001": dict(due, mastery=0.3),
            "alg_002": dict(due, mastery=0.5),
            "trig_001": dict(due, mastery=0.9),
            "trig_002": dict(due, mastery=0.4),
        }, goal=60)
        plan = build(state, cur)
        self.assertEqual(plan["concepts_new"], ["trig_003"])
        self.assertEqual(plan["concepts_review"], ["trig_002", "trig_001", "alg_001", "alg_002"])
        self.assertEqual(plan["interleaved_set"][:2], ["trig_003", "trig_002"])


class ExactPlanShape(unittest.TestCase):

    def test_queue_items_and_totals(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("alg_003", "algebra", [])])
        state = exact_state({
            "alg_001": {"mastery": 0.5, "attempts": 2, "last_correct": days_ago(3), "due": days_ago(3)},
            "alg_003": {"lesson_started": days_ago(1)},
        }, last_active=days_ago(2))
        plan = build(state, cur)
        self.assertEqual(plan["date"], TODAY.isoformat())
        self.assertEqual(plan["mode"], "normal")
        self.assertEqual(plan["days_away"], 2)
        self.assertEqual([(i["id"], i["kind"]) for i in plan["queue"]],
                         [("alg_002", "new"), ("alg_001", "review"), ("alg_003", "continue")])
        self.assertEqual((plan["n_new"], plan["n_review"], plan["n_due_total"]), (2, 1, 1))
        self.assertEqual(plan["estimated_minutes"], 24)
        review = plan["queue"][1]
        self.assertEqual(review, {"id": "alg_001", "title": "Title of alg_001", "domain": "algebra",
                                  "kind": "review", "est_minutes": 8, "why": "3 days overdue"})
        self.assertEqual(plan["queue"][0]["why"], "next in Algebra")

    def test_fallback_item_is_presented_as_a_review_of_unfinished_work(self):
        cur = FakeCurriculum([("alg_001", "algebra", [])])
        state = exact_state({"alg_001": {"mastery": 0.7, "attempts": 2,
                                         "last_correct": days_ago(0), "due": days_ago(-30)}})
        plan = build(state, cur)
        self.assertEqual(plan["concepts_new"], ["alg_001"])
        self.assertEqual([(i["kind"], i["why"]) for i in plan["queue"]],
                         [("review", "still in progress")])
        self.assertEqual(plan["n_due_total"], 0)

    def test_modes(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"])])
        self.assertEqual(build(exact_state(onboarded=False), cur)["mode"], "first_run")
        self.assertEqual(build(exact_state(onboarded=False), cur)["queue"], [])

        done = {"mastery": 0.95, "attempts": 4, "last_correct": days_ago(0), "due": days_ago(-30)}
        finished = build(exact_state({"alg_001": dict(done), "alg_002": dict(done)}), cur)
        self.assertEqual(finished["mode"], "finished")
        self.assertEqual(finished["queue"], [])
        self.assertEqual(finished["next_due"], days_ago(-30))

        # Placement seeds count as completed work.
        placed = build(exact_state({"alg_001": {"mastery": 0.85, "seeded": True},
                                    "alg_002": {"mastery": 0.85, "seeded": True}}), cur)
        self.assertEqual(placed["mode"], "finished")

        # Contrived (a seed under the gate), but it is the one way the app's
        # builder returns nothing while work remains: seeds are never queued.
        stuck = build(exact_state({"alg_001": {"mastery": 0.7, "seeded": True}}), cur)
        self.assertEqual(stuck["queue"], [])
        self.assertEqual(stuck["mode"], "all_caught_up")
        self.assertNotIn("next_due", stuck)

    def test_profile_argument_overrides_the_setting(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"])])
        concepts = {"alg_001": {"mastery": 0.9, "attempts": 3, "last_correct": days_ago(40),
                                "due": days_ago(-5)}}
        state = make_state(concepts, profile="etta2")
        self.assertEqual(session.status(state, cur, "alg_002", TODAY)["status"], "available")
        self.assertEqual(session.status(state, cur, "alg_002", TODAY, "exact")["status"], "locked")
        self.assertNotIn("interleaved_set", session.build(state, cur, TODAY))
        self.assertIn("interleaved_set", session.build(state, cur, TODAY, "exact"))

    def test_new_concepts_and_reviews_follow_the_curriculum_position(self):
        concepts = [("alg_001", "algebra", []), ("alg_002", "algebra", []),
                    ("alg_003", "algebra", []), ("alg_004", "algebra", [])]
        due = {"mastery": 0.5, "attempts": 2, "last_correct": days_ago(1), "due": days_ago(1)}
        state = exact_state({"alg_001": dict(due), "alg_003": dict(due)}, goal=60)
        plain = build(state, FakeCurriculum(concepts))
        self.assertEqual(plain["concepts_new"], ["alg_002", "alg_004"])
        self.assertEqual(plain["concepts_review"], ["alg_001", "alg_003"])
        ranked = RankedCurriculum(concepts, ["alg_004", "alg_003", "alg_002", "alg_001"])
        plan = build(state, ranked)
        self.assertEqual(plan["concepts_new"], ["alg_004", "alg_002"])
        self.assertEqual(plan["concepts_review"], ["alg_003", "alg_001"])
        self.assertEqual(session.due_reviews(state, ranked, TODAY), ["alg_003", "alg_001"])

    def test_goal_fields_and_maintenance_mode(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", [])])
        fresh = {"mastery": 0.95, "attempts": 4, "last_correct": days_ago(0), "due": days_ago(-30)}
        stale = dict(fresh, due=days_ago(0))
        plan = build(exact_state({"alg_001": dict(fresh), "alg_002": stale}, goal=15), cur)
        self.assertEqual(plan["mode"], "maintenance")
        self.assertEqual([i["id"] for i in plan["queue"]], ["alg_002"])
        self.assertEqual((plan["goal_minutes"], plan["over_goal_by"]), (15, 0))
        self.assertNotIn("mixed_option", plan)
        self.assertNotIn("milestone", plan)

    def test_domain_filter_restricts_new_concepts(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("trig_001", "trigonometry", [])])
        due = {"mastery": 0.5, "attempts": 2, "last_correct": days_ago(1), "due": days_ago(1)}
        state = exact_state({"alg_001": due})
        plan = session.build(state, cur, TODAY, domain="trigonometry")
        self.assertEqual(plan["concepts_new"], ["trig_001"])
        self.assertEqual(plan["concepts_review"], ["alg_001"])
        with self.assertRaises(EttaError) as caught:
            session.build(state, cur, TODAY, domain="alchemy")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_DOMAIN")

    def test_struggling_uses_the_exact_threshold(self):
        cur = FakeCurriculum([("alg_001", "algebra", [])])
        row = {"attempts": 1, "mastery": 0.1, "streak": 0, "window": [0] * C.STRUGGLE_MIN_ANSWERS_EXACT}
        self.assertTrue(session.struggling(exact_state({"alg_001": row}), cur, "alg_001", TODAY)["flag"])
        self.assertFalse(session.struggling(make_state({"alg_001": row}), cur, "alg_001", TODAY)["flag"])

    def test_forecast_includes_concepts_that_fade_below_reentry(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", [])])
        state = exact_state({
            "alg_001": {"mastery": 0.9, "attempts": 1, "last_correct": days_ago(0), "due": days_ago(-3)},
            # 0.7 * exp(-d / 35) drops under 0.6 on day 6
            "alg_002": {"mastery": 0.7, "attempts": 1, "last_correct": days_ago(0), "due": days_ago(-30)},
        })
        days = session.forecast(state, cur, TODAY, days=8)
        self.assertEqual([d["due"] for d in days], [0, 0, 0, 1, 0, 0, 1, 0])
        self.assertEqual(days[6]["ids"], ["alg_002"])


if __name__ == "__main__":
    unittest.main()
