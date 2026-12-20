"""session.py under the default "etta2" profile: gating, review dates, the plan."""

import copy
import math
import unittest

from test_engine_support import TODAY, FakeCurriculum, days_ago, make_state
from ettalib import constants as C
from ettalib import session
from ettalib.errors import EttaError

CHAIN = FakeCurriculum([
    ("alg_001", "algebra", []),
    ("alg_002", "algebra", ["alg_001"]),
    ("alg_003", "algebra", ["alg_002"]),
])


def done(mastery=0.9, due_in=10, **more):
    """An attempted concept whose next review is `due_in` days away (negative = overdue)."""
    row = {"mastery": mastery, "attempts": 2, "streak": 1, "interval": 6,
           "last_correct": days_ago(3), "last_attempt": days_ago(3), "due": days_ago(-due_in)}
    row.update(more)
    return row


def status(state, cid, cur=CHAIN):
    return session.status(state, cur, cid, TODAY)


def kinds(plan):
    return [(item["id"], item["kind"]) for item in plan["queue"]]


class Held(unittest.TestCase):

    def held(self, row):
        return session.held(make_state({"alg_001": row}), CHAIN, "alg_001", TODAY)

    def test_untouched_concept_is_not_held(self):
        self.assertFalse(session.held(make_state(), CHAIN, "alg_001", TODAY))

    def test_seeded_and_unattempted_is_held(self):
        self.assertTrue(self.held({"mastery": 0.85, "seeded": True, "due": days_ago(-60)}))
        # ... however long ago the placement was
        self.assertTrue(self.held({"mastery": 0.85, "seeded": True, "due": days_ago(200)}))

    def test_attempted_needs_mastery_at_the_gate(self):
        self.assertTrue(self.held(done(mastery=C.GATE)))
        self.assertFalse(self.held(done(mastery=0.79)))

    def test_a_seed_stops_counting_once_the_concept_is_really_attempted(self):
        self.assertFalse(self.held(done(mastery=0.5, seeded=True)))
        self.assertTrue(self.held(done(mastery=0.9, seeded=True)))

    def test_overdue_within_the_grace_is_still_held(self):
        self.assertTrue(self.held(done(due_in=0)))
        self.assertTrue(self.held(done(due_in=-C.OVERDUE_GRACE_DAYS)))
        self.assertFalse(self.held(done(due_in=-C.OVERDUE_GRACE_DAYS - 1)))

    def test_no_review_date_counts_as_not_overdue(self):
        self.assertTrue(self.held(done(due=None)))

    def test_time_since_last_attempt_does_not_matter_before_the_due_date(self):
        row = done(due_in=5, last_correct=days_ago(100), last_attempt=days_ago(100), ease=1.3)
        self.assertTrue(self.held(row))


class Status(unittest.TestCase):

    def test_fresh_learner(self):
        state = make_state()
        self.assertEqual(status(state, "alg_001"), {"status": "available", "review_due": False,
                                                    "unverified": False, "blocked_by": []})
        self.assertEqual(status(state, "alg_002"), {"status": "locked", "review_due": False,
                                                    "unverified": False, "blocked_by": ["alg_001"]})

    def test_attempted_is_completed_or_in_progress_by_mastery(self):
        state = make_state({"alg_001": done(mastery=0.8), "alg_002": done(mastery=0.79)})
        self.assertEqual(status(state, "alg_001")["status"], "completed")
        self.assertEqual(status(state, "alg_002")["status"], "in_progress")

    def test_seeded_unattempted_is_completed_but_unverified(self):
        state = make_state({"alg_002": {"mastery": 0.85, "seeded": True, "due": days_ago(-60),
                                        "last_correct": days_ago(0)}})
        info = status(state, "alg_002")
        self.assertEqual(info["status"], "completed")
        self.assertTrue(info["unverified"])
        self.assertFalse(info["review_due"])
        self.assertEqual(info["blocked_by"], [])  # its own unheld prerequisite does not lock it
        self.assertEqual(status(state, "alg_003")["status"], "available")

    def test_a_verified_seed_is_no_longer_unverified(self):
        state = make_state({"alg_001": done(seeded=True)})
        self.assertFalse(status(state, "alg_001")["unverified"])

    def test_lesson_started_shows_in_progress(self):
        for field in ("lesson_started", "lesson_done"):
            state = make_state({"alg_001": {field: days_ago(1)}})
            self.assertEqual(status(state, "alg_001")["status"], "in_progress", field)

    def test_overdue_beyond_the_grace_stops_unlocking_dependents(self):
        within = make_state({"alg_001": done(due_in=-C.OVERDUE_GRACE_DAYS)})
        self.assertEqual(status(within, "alg_002")["status"], "available")
        beyond = make_state({"alg_001": done(due_in=-C.OVERDUE_GRACE_DAYS - 1)})
        info = status(beyond, "alg_002")
        self.assertEqual(info["status"], "locked")
        self.assertEqual(info["blocked_by"], ["alg_001"])
        # the overdue concept itself is still "completed", with a review due
        self.assertEqual(status(beyond, "alg_001")["status"], "completed")
        self.assertTrue(status(beyond, "alg_001")["review_due"])

    def test_started_concepts_never_lock(self):
        # alg_001 is long overdue AND weak; alg_002 has been quizzed already.
        state = make_state({"alg_001": done(mastery=0.4, due_in=-40),
                            "alg_002": done(mastery=0.6), "alg_003": done(mastery=0.9)})
        self.assertEqual(status(state, "alg_002")["status"], "in_progress")
        self.assertEqual(status(state, "alg_002")["blocked_by"], [])
        self.assertEqual(status(state, "alg_003")["status"], "completed")

    def test_a_lesson_alone_does_not_stop_a_concept_locking(self):
        state = make_state({"alg_001": done(mastery=0.5), "alg_002": {"lesson_started": days_ago(2)}})
        self.assertEqual(status(state, "alg_002")["status"], "locked")

    def test_every_prerequisite_must_be_held(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("alg_003", "algebra", ["alg_001", "alg_002"])])
        state = make_state({"alg_001": done(), "alg_002": done(mastery=0.7)})
        self.assertEqual(status(state, "alg_003", cur)["blocked_by"], ["alg_002"])
        state["concepts"]["alg_002"] = done()
        self.assertEqual(status(state, "alg_003", cur)["status"], "available")


class EffectiveAndDue(unittest.TestCase):

    def effective(self, row):
        return session.effective(make_state({"x": row}), "x", TODAY)

    def due(self, row):
        return session.is_due(make_state({"x": row}), "x", TODAY)

    def test_no_decay_until_a_review_is_overdue(self):
        row = done(mastery=0.9, due_in=3, last_attempt=days_ago(90), last_correct=days_ago(90))
        self.assertEqual(self.effective(row), 0.9)
        self.assertEqual(self.effective(done(mastery=0.9, due_in=0)), 0.9)
        self.assertEqual(self.effective({}), 0.0)

    def test_decay_counts_days_overdue_and_respects_ease(self):
        self.assertAlmostEqual(self.effective(done(mastery=0.9, due_in=-7, ease=2.5)),
                               0.9 * math.exp(-7 / (14 * 2.5)))
        self.assertAlmostEqual(self.effective(done(mastery=0.9, due_in=-7, ease=0.5)),
                               0.9 * math.exp(-7 / 14.0))

    def test_seeded_unattempted_never_decays(self):
        self.assertEqual(self.effective({"mastery": 0.85, "seeded": True, "due": days_ago(300)}), 0.85)

    def test_is_due(self):
        self.assertFalse(self.due({}))
        self.assertFalse(self.due({"mastery": 0.85, "seeded": True, "due": days_ago(300)}))
        self.assertTrue(self.due(done(due_in=0)))
        self.assertTrue(self.due(done(due_in=-1)))
        self.assertFalse(self.due(done(due_in=1)))
        self.assertTrue(self.due(done(due=None)))
        self.assertTrue(self.due(done(due="not a date")))

    def test_sixty_days_since_last_correct_forces_a_review(self):
        self.assertTrue(self.due(done(due_in=30, last_correct=days_ago(C.FORCE_REVIEW_DAYS))))
        self.assertFalse(self.due(done(due_in=30, last_correct=days_ago(C.FORCE_REVIEW_DAYS - 1))))
        self.assertFalse(self.due(done(due_in=30, last_correct=None)))

    def test_fading_alone_is_not_due_under_etta2(self):
        # Under "exact" a weak concept re-enters the queue; etta2 trusts the date.
        row = done(mastery=0.5, due_in=1)
        self.assertFalse(self.due(row))
        self.assertTrue(session.is_due(make_state({"x": row}), "x", TODAY, "exact"))

    def test_today_may_be_a_string(self):
        state = make_state({"x": done(due_in=0)})
        self.assertTrue(session.is_due(state, "x", TODAY.isoformat()))
        with self.assertRaises(ValueError):
            session.is_due(state, "x", "tomorrow")

    def test_unknown_profile(self):
        with self.assertRaises(EttaError):
            session.is_due(make_state(), "x", TODAY, "sm17")


def pool(n_due, n_new=12):
    """A flat curriculum: n_due concepts due for review today, n_new untouched roots."""
    due_ids = ["alg_%03d" % (i + 1) for i in range(n_due)]
    new_ids = ["trig_%03d" % (i + 1) for i in range(n_new)]
    cur = FakeCurriculum([(cid, "algebra", []) for cid in due_ids]
                         + [(cid, "trigonometry", []) for cid in new_ids])
    return cur, {cid: done(due_in=0) for cid in due_ids}


class BuildSlots(unittest.TestCase):

    def plan(self, goal, n_due, **state_args):
        cur, concepts = pool(n_due)
        return session.build(make_state(concepts, goal=goal, **state_args), cur, TODAY)

    def test_slots_for_each_goal_with_zero_one_and_many_due(self):
        expected = {  # goal -> {reviews due: (review slots, new slots)}
            15: {0: (0, 1), 1: (1, 1), 4: (1, 1)},
            30: {0: (0, 1), 1: (1, 1), 2: (2, 1), 6: (2, 1)},
            45: {0: (0, 2), 1: (1, 1), 3: (3, 1), 8: (3, 1)},
            60: {0: (0, 3), 1: (1, 2), 3: (3, 2), 5: (5, 1), 12: (5, 1)},
        }
        for goal, table in expected.items():
            for n_due, (n_review, n_new) in table.items():
                plan = self.plan(goal, n_due)
                label = "goal %d, %d due" % (goal, n_due)
                self.assertEqual(plan["mode"], "normal", label)
                self.assertEqual((plan["n_review"], plan["n_new"]), (n_review, n_new), label)
                self.assertEqual(plan["n_due_total"], n_due, label)
                self.assertEqual(len(plan["queue"]), n_review + n_new, label)
                self.assertEqual(plan["estimated_minutes"],
                                 n_review * C.REVIEW_MINUTES + n_new * C.NEW_MINUTES, label)

    def test_reviews_come_before_new_material(self):
        plan = self.plan(60, 3)
        self.assertEqual([item["kind"] for item in plan["queue"]],
                         ["review", "review", "review", "new", "new"])
        self.assertEqual([item["est_minutes"] for item in plan["queue"]], [6, 6, 6, 20, 20])

    def test_backlog_switches_to_catch_up(self):
        expected = {15: (5, 2), 30: (7, 5), 45: (9, 7), 60: (13, 10)}  # goal: (due, review slots)
        for goal, (n_due, n_review) in expected.items():
            label = "goal %d" % goal
            self.assertEqual(self.plan(goal, n_due - 1)["mode"], "normal", label)
            plan = self.plan(goal, n_due)
            self.assertEqual(plan["mode"], "catch_up", label)
            self.assertEqual((plan["n_review"], plan["n_new"]), (n_review, 0), label)
            self.assertEqual(plan["n_due_total"], n_due, label)
            self.assertTrue(all(item["kind"] == "review" for item in plan["queue"]), label)

    def test_a_week_away_switches_to_catch_up_even_with_one_review(self):
        plan = self.plan(30, 1, last_active=days_ago(C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["mode"], plan["days_away"]), ("catch_up", 7))
        self.assertEqual((plan["n_review"], plan["n_new"]), (1, 0))
        plan = self.plan(30, 1, last_active=days_ago(C.CATCHUP_AWAY_DAYS - 1))
        self.assertEqual((plan["mode"], plan["n_new"]), ("normal", 1))

    def test_catch_up_slots_never_exceed_what_is_due(self):
        plan = self.plan(60, 4, last_active=days_ago(20))
        self.assertEqual((plan["mode"], plan["n_review"], plan["n_new"]), ("catch_up", 4, 0))

    def test_a_long_break_with_nothing_due_is_a_normal_session(self):
        plan = self.plan(30, 0, last_active=days_ago(40))
        self.assertEqual((plan["mode"], plan["days_away"], plan["n_new"]), ("normal", 40, 1))

    def test_never_studied_means_zero_days_away(self):
        self.assertEqual(self.plan(30, 0)["days_away"], 0)

    def test_new_concepts_per_session_limits_new_slots(self):
        self.assertEqual(self.plan(60, 0, new_per_session=1)["n_new"], 1)
        self.assertEqual(self.plan(60, 0, new_per_session=2)["n_new"], 2)
        self.assertEqual(self.plan(60, 0, new_per_session=10)["n_new"], 3)

    def test_minutes_overrides_the_goal_for_one_plan(self):
        cur, concepts = pool(3)
        state = make_state(concepts, goal=15)
        plan = session.build(state, cur, TODAY, minutes=60)
        self.assertEqual((plan["n_review"], plan["n_new"]), (3, 2))
        short = session.build(make_state(concepts, goal=60), cur, TODAY, minutes=10)
        self.assertEqual((short["n_review"], short["n_new"]), (1, 1))

    def test_build_does_not_change_the_state(self):
        cur, concepts = pool(3)
        state = make_state(concepts, goal=45, target="trigonometry", last_active=days_ago(1))
        before = copy.deepcopy(state)
        session.build(state, cur, TODAY)
        session.forecast(state, cur, TODAY)
        session.counts(state, cur, TODAY)
        self.assertEqual(state, before)


class BuildOrdering(unittest.TestCase):

    def test_due_reviews_blocking_first_then_most_faded_then_id(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", []),
            ("alg_004", "algebra", []), ("alg_005", "algebra", []),
            ("alg_006", "algebra", ["alg_004"]),   # unstarted: alg_004 gates it
            ("alg_007", "algebra", ["alg_002"]),   # started already: alg_002 gates nothing new
            ("alg_008", "algebra", ["alg_003"]),   # placed past: alg_003 gates nothing new
        ])
        state = make_state({
            "alg_001": done(mastery=0.9, due_in=-2),
            "alg_002": done(mastery=0.9, due_in=-2),
            "alg_003": done(mastery=0.6, due_in=0),
            "alg_004": done(mastery=0.95, due_in=0),
            "alg_005": done(mastery=0.9, due_in=-9),
            "alg_007": done(due_in=20),
            "alg_008": {"mastery": 0.85, "seeded": True},
        }, goal=60)
        plan = session.build(state, cur, TODAY)
        self.assertEqual([i["id"] for i in plan["queue"] if i["kind"] == "review"],
                         ["alg_004", "alg_003", "alg_005", "alg_001", "alg_002"])

    def test_review_reasons(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("alg_003", "algebra", []), ("alg_004", "algebra", []),
                              ("alg_005", "algebra", []), ("alg_006", "algebra", ["alg_005"]),
                              ("alg_007", "algebra", []), ("alg_008", "algebra", ["alg_007"])])
        state = make_state({
            "alg_001": done(due_in=0),
            "alg_002": done(due_in=-1),
            "alg_003": done(due_in=-5),
            "alg_004": done(due_in=30, last_correct=days_ago(61)),
            "alg_005": done(mastery=0.7, due_in=0),    # not held, gates alg_006
            "alg_007": done(mastery=0.9, due_in=0),    # held (in grace): alg_008 is still open
        }, goal=60, last_active=days_ago(9))
        why = dict((i["id"], i["why"]) for i in session.build(state, cur, TODAY)["queue"])
        self.assertEqual(why, {
            "alg_001": "due today",
            "alg_002": "1 day overdue",
            "alg_003": "5 days overdue",
            "alg_004": "last correct 61 days ago",
            "alg_005": "due today; blocks Title of alg_006",
            "alg_007": "due today",
        })

    def test_new_concepts_follow_domain_rank_then_id(self):
        cur = FakeCurriculum([("trig_002", "trigonometry", []), ("trig_001", "trigonometry", []),
                              ("alg_002", "algebra", []), ("alg_001", "algebra", [])])
        plan = session.build(make_state(goal=60), cur, TODAY)
        self.assertEqual(kinds(plan), [("alg_001", "new"), ("alg_002", "new"), ("trig_001", "new")])
        self.assertEqual(plan["queue"][0]["why"], "next in Algebra")

    def test_target_closure_comes_first(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []),
            ("trig_001", "trigonometry", []),
            ("astr_001", "astrophysics", ["trig_001"]),
        ])
        plan = session.build(make_state(goal=60, target="astrophysics"), cur, TODAY)
        self.assertEqual([i["id"] for i in plan["queue"]], ["trig_001", "alg_001", "alg_002"])
        self.assertEqual(plan["queue"][0]["why"], "next in Trigonometry, needed for Astrophysics")
        self.assertEqual(plan["queue"][1]["why"], "next in Algebra")

        # a target inside the concept's own domain needs no "needed for"
        plan = session.build(make_state(goal=60, target="trigonometry"), cur, TODAY)
        self.assertEqual(plan["queue"][0]["id"], "trig_001")
        self.assertEqual(plan["queue"][0]["why"], "next in Trigonometry")

    def test_a_target_that_is_not_a_domain_is_ignored(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("trig_001", "trigonometry", [])])
        for target in (None, "", "become an astronaut"):
            plan = session.build(make_state(goal=60, target=target), cur, TODAY)
            self.assertEqual([i["id"] for i in plan["queue"]], ["alg_001", "trig_001"])

    def test_started_lessons_are_continued_first(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []),
            ("trig_001", "trigonometry", []), ("trig_002", "trigonometry", []),
            ("astr_001", "astrophysics", []),
        ])
        state = make_state({"trig_002": {"lesson_started": days_ago(1)},
                            "alg_002": {"lesson_done": days_ago(2)}},
                           goal=60, new_per_session=5, target="astrophysics")
        plan = session.build(state, cur, TODAY)
        self.assertEqual(kinds(plan), [("alg_002", "continue"), ("trig_002", "continue"),
                                       ("astr_001", "new")])
        self.assertEqual(plan["queue"][0]["why"], "lesson already started")
        self.assertEqual(plan["n_new"], 3)

    def test_seeded_and_locked_concepts_are_never_offered_as_new(self):
        state = make_state({"alg_001": {"mastery": 0.85, "seeded": True}}, goal=60)
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual(kinds(plan), [("alg_002", "new")])

    def test_queue_item_shape(self):
        plan = session.build(make_state({"alg_001": done(due_in=0)}), CHAIN, TODAY)
        self.assertEqual(plan["queue"], [
            {"id": "alg_001", "title": "Title of alg_001", "domain": "algebra", "kind": "review",
             "est_minutes": C.REVIEW_MINUTES, "why": "due today"},
            {"id": "alg_002", "title": "Title of alg_002", "domain": "algebra", "kind": "new",
             "est_minutes": C.NEW_MINUTES, "why": "next in Algebra"},
        ])
        self.assertEqual(sorted(plan), ["date", "days_away", "estimated_minutes", "mode",
                                        "n_due_total", "n_new", "n_review", "queue"])
        self.assertEqual(plan["date"], TODAY.isoformat())


class BuildModes(unittest.TestCase):

    def test_first_run_until_onboarding_is_complete(self):
        plan = session.build(make_state(onboarded=False), CHAIN, TODAY)
        self.assertEqual(plan["mode"], "first_run")
        self.assertEqual(plan["queue"], [])
        self.assertEqual((plan["n_review"], plan["n_new"], plan["estimated_minutes"]), (0, 0, 0))
        state = make_state()
        del state["onboarding"]
        self.assertEqual(session.build(state, CHAIN, TODAY)["mode"], "first_run")

    def test_all_caught_up_names_the_next_review_date(self):
        # alg_001 was quizzed today but is not yet held: it comes back tomorrow,
        # and until then everything else is locked behind it.
        state = make_state({"alg_001": done(mastery=0.7, due_in=1, last_attempt=days_ago(0))})
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual(plan["mode"], "all_caught_up")
        self.assertEqual(plan["queue"], [])
        self.assertEqual(plan["next_due"], days_ago(-1))
        self.assertEqual(plan["estimated_minutes"], 0)

    def test_finished_when_every_concept_is_completed(self):
        state = make_state({"alg_001": {"mastery": 0.85, "seeded": True},
                            "alg_002": done(due_in=12), "alg_003": done(due_in=4)})
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual(plan["mode"], "finished")
        self.assertEqual(plan["queue"], [])
        self.assertEqual(plan["next_due"], days_ago(-4))

    def test_finished_still_serves_due_reviews(self):
        state = make_state({"alg_001": done(), "alg_002": done(due_in=0), "alg_003": done()})
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual(plan["mode"], "finished")
        self.assertEqual(kinds(plan), [("alg_002", "review")])
        self.assertNotIn("next_due", plan)

    def test_in_progress_work_is_not_finished(self):
        state = make_state({"alg_001": done(), "alg_002": done(), "alg_003": done(mastery=0.7, due_in=0)})
        self.assertEqual(session.build(state, CHAIN, TODAY)["mode"], "normal")


class CountsNextUpStruggleForecast(unittest.TestCase):

    def test_counts(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
            ("alg_003", "algebra", ["alg_002"]), ("alg_004", "algebra", ["alg_003"]),
            ("alg_005", "algebra", ["alg_004"]), ("alg_006", "algebra", []),
            ("alg_007", "algebra", ["alg_001"]),
        ])
        state = make_state({
            "alg_001": {"mastery": 0.85, "seeded": True},     # completed, unverified, held
            "alg_002": done(mastery=0.9),                     # completed, held
            "alg_003": done(mastery=0.6),                     # in progress
            "alg_006": done(mastery=0.9, due_in=-30),         # completed, no longer held
            "alg_007": {"lesson_started": days_ago(1)},       # in progress (lesson only)
        })                                                    # alg_004, alg_005 locked
        self.assertEqual(session.counts(state, cur, TODAY),
                         {"completed": 3, "in_progress": 2, "available": 0, "locked": 2,
                          "total": 7, "held": 2, "unverified": 1})
        self.assertEqual(session.counts(make_state(), cur, TODAY),
                         {"completed": 0, "in_progress": 0, "available": 2, "locked": 5,
                          "total": 7, "held": 0, "unverified": 0})

    def test_next_up(self):
        state = make_state({"alg_001": done(due_in=0)}, goal=60)
        self.assertEqual(session.next_up(state, CHAIN, TODAY)["id"], "alg_001")
        after = session.next_up(state, CHAIN, TODAY, exclude="alg_001")
        self.assertEqual((after["id"], after["kind"]), ("alg_002", "new"))
        self.assertIsNone(session.next_up(state, CHAIN, TODAY, exclude=["alg_001", "alg_002"]))
        self.assertIsNone(session.next_up(make_state(onboarded=False), CHAIN, TODAY))

    def test_struggling_flag_needs_all_three_signs(self):
        def flag(**row):
            return session.struggling(make_state({"alg_002": row}), CHAIN, "alg_002", TODAY)["flag"]
        self.assertTrue(flag(attempts=3, mastery=0.29, streak=0))
        self.assertFalse(flag(attempts=2, mastery=0.29, streak=0))
        self.assertFalse(flag(attempts=3, mastery=0.3, streak=0))
        self.assertFalse(flag(attempts=3, mastery=0.29, streak=1))
        self.assertFalse(session.struggling(make_state(), CHAIN, "alg_002", TODAY)["flag"])

    def test_struggling_detour_lists_unverified_then_weak_prerequisites(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", []),
            ("alg_004", "algebra", []), ("alg_005", "algebra", []),
            ("alg_006", "algebra", ["alg_001", "alg_002", "alg_003", "alg_004", "alg_005"]),
        ])
        state = make_state({
            "alg_001": done(mastery=0.5),
            "alg_002": done(mastery=0.95),
            "alg_003": {"mastery": 0.85, "seeded": True},
            "alg_004": done(mastery=0.79),
            "alg_005": done(mastery=0.1),
            "alg_006": {"attempts": 4, "mastery": 0.2, "streak": 0},
        })
        result = session.struggling(state, cur, "alg_006", TODAY)
        self.assertTrue(result["flag"])
        self.assertEqual(result["detour"], [
            {"id": "alg_003", "title": "Title of alg_003", "reason": "unverified"},
            {"id": "alg_001", "title": "Title of alg_001", "reason": "weak"},
            {"id": "alg_004", "title": "Title of alg_004", "reason": "weak"},
        ])
        self.assertEqual(session.struggling(state, cur, "alg_001", TODAY),
                         {"flag": False, "detour": []})

    def test_forecast(self):
        ids = ["alg_%03d" % (i + 1) for i in range(12)]
        cur = FakeCurriculum([(cid, "algebra", []) for cid in ids])
        concepts = {cid: done(due_in=-2) for cid in ids[:6]}           # six overdue -> day 0
        concepts["alg_007"] = done(due_in=0)                           # due today -> day 0
        concepts["alg_008"] = done(due_in=1)
        concepts["alg_009"] = done(due_in=3)
        concepts["alg_010"] = done(due_in=3)
        concepts["alg_011"] = done(due_in=50, last_correct=days_ago(55))  # forced on day 5
        concepts["alg_012"] = {"mastery": 0.85, "seeded": True, "due": days_ago(-2)}  # never queued
        state = make_state(concepts)

        days = session.forecast(state, cur, TODAY, days=7)
        self.assertEqual([d["date"] for d in days], [days_ago(-n) for n in range(7)])
        self.assertEqual([d["due"] for d in days], [7, 1, 0, 2, 0, 1, 0])
        self.assertEqual(days[0]["ids"], ids[:5])
        self.assertEqual(days[3]["ids"], ["alg_009", "alg_010"])
        self.assertEqual(days[5]["ids"], ["alg_011"])

        self.assertEqual(len(session.forecast(state, cur, TODAY)), 14)
        self.assertEqual(sum(d["due"] for d in session.forecast(state, cur, TODAY, days=2)), 8)

    def test_forecast_day_zero_matches_the_plan(self):
        cur, concepts = pool(4)
        state = make_state(concepts)
        self.assertEqual(session.forecast(state, cur, TODAY, days=1)[0]["due"],
                         session.build(state, cur, TODAY)["n_due_total"])


if __name__ == "__main__":
    unittest.main()
