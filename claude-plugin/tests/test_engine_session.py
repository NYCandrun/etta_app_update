"""session.py: gating, review dates, decay, the plan (SPEC-2 2.2-2.3).

The slot counts below assume the shipped minutes (REVIEW 6, REFRESH 10,
RELEARN 15, NEW 20, QUIZ 10, a mixed sheet 4 a concept for 3 to 4 plain
reviews); the curricula are small fakes built here, never the real one.
"""

import copy
import math
import unittest

from test_engine_support import TODAY, FakeCurriculum, RankedCurriculum, days_ago, make_state
from ettalib import constants as C
from ettalib import mastery as mastery_calc
from ettalib import session, sm2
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


def solid(due_in=0, **more):
    """A concept so well known that it adds nothing to the consolidation load."""
    return done(mastery=1.0, due_in=due_in, interval=30, **more)


def status(state, cid, cur=CHAIN):
    return session.status(state, cur, cid, TODAY)


def kinds(plan):
    return [(item["id"], item["kind"]) for item in plan["queue"]]


def flat(n, prefix="alg", domain="algebra"):
    ids = ["%s_%03d" % (prefix, i + 1) for i in range(n)]
    return ids, [(cid, domain, []) for cid in ids]


def pool(n_due, n_new=12, row=solid):
    """A flat curriculum: n_due concepts due for review today, n_new untouched roots."""
    due_ids, due_concepts = flat(n_due)
    _, new_concepts = flat(n_new, "trig", "trigonometry")
    return FakeCurriculum(due_concepts + new_concepts), {cid: row() for cid in due_ids}


MILESTONE_MINUTES = C.MILESTONE_MINUTES_PER_CONCEPT * C.MILESTONE_MAX_CONCEPTS


def review_minutes(n_plain):
    """Minutes for n plain reviews: the first MIXED_MAX_CONCEPTS share a sheet once there are enough."""
    if n_plain < C.MIXED_MIN_DUE:
        return n_plain * C.REVIEW_MINUTES
    in_sheet = min(n_plain, C.MIXED_MAX_CONCEPTS)
    return in_sheet * C.MIXED_MINUTES_PER_CONCEPT + (n_plain - in_sheet) * C.REVIEW_MINUTES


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

    def test_the_gate_compares_rounded_mastery(self):
        self.assertTrue(self.held(done(mastery=0.79995)))
        self.assertFalse(self.held(done(mastery=0.79994)))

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

    def test_attempted_is_completed_or_in_progress_by_rounded_mastery(self):
        state = make_state({"alg_001": done(mastery=0.8), "alg_002": done(mastery=0.79),
                            "alg_003": done(mastery=0.79995)})
        self.assertEqual(status(state, "alg_001")["status"], "completed")
        self.assertEqual(status(state, "alg_002")["status"], "in_progress")
        self.assertEqual(status(state, "alg_003")["status"], "completed")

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

    def test_a_newer_curriculum_with_more_prerequisites_never_locks_started_work(self):
        # alg_003 was quizzed under a curriculum where it needed nothing; the
        # new one puts two untouched concepts in front of it.
        newer = FakeCurriculum([("alg_001", "algebra", []), ("alg_009", "algebra", []),
                                ("alg_003", "algebra", ["alg_001", "alg_009"])])
        state = make_state({"alg_003": done(mastery=0.5, due_in=-30)})
        info = session.status(state, newer, "alg_003", TODAY)
        self.assertEqual((info["status"], info["blocked_by"]), ("in_progress", []))
        plan = session.build(state, newer, TODAY)
        self.assertIn(("alg_003", "review"), kinds(plan))

    def test_a_begun_lesson_never_locks(self):
        # "Started" is any recorded activity: a lesson opened counts, quizzed or not.
        for field in ("lesson_started", "lesson_done"):
            state = make_state({"alg_001": done(mastery=0.5), "alg_002": {field: days_ago(2)}})
            info = status(state, "alg_002")
            self.assertEqual((info["status"], info["blocked_by"]), ("in_progress", []), field)
            plan = session.build(state, CHAIN, TODAY)
            self.assertIn(("alg_002", "continue"), kinds(plan), field)
        # ... while a concept nobody has begun still waits for its prerequisite
        state = make_state({"alg_001": done(mastery=0.5)})
        self.assertEqual(status(state, "alg_002")["status"], "locked")

    def test_a_newer_curriculum_never_locks_a_begun_lesson(self):
        newer = FakeCurriculum([("alg_009", "algebra", []), ("alg_003", "algebra", ["alg_009"])])
        state = make_state({"alg_003": {"lesson_started": days_ago(1)}})
        self.assertEqual(session.status(state, newer, "alg_003", TODAY)["status"], "in_progress")
        self.assertEqual(session.next_up(state, newer, TODAY)["id"], "alg_003")

    def test_every_prerequisite_must_be_held(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("alg_003", "algebra", ["alg_001", "alg_002"])])
        state = make_state({"alg_001": done(), "alg_002": done(mastery=0.7)})
        self.assertEqual(status(state, "alg_003", cur)["blocked_by"], ["alg_002"])
        state["concepts"]["alg_002"] = done()
        self.assertEqual(status(state, "alg_003", cur)["status"], "available")

    def test_statuses_matches_status_for_every_concept(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
                              ("alg_003", "algebra", ["alg_002"]), ("alg_004", "algebra", [])])
        state = make_state({"alg_001": done(), "alg_002": done(mastery=0.5, due_in=0),
                            "alg_004": {"mastery": 0.85, "seeded": True}})
        every = session.statuses(state, cur, TODAY)
        self.assertEqual(sorted(every), cur.ids())
        for cid in cur.ids():
            self.assertEqual(every[cid], status(state, cid, cur), cid)
        self.assertEqual(sorted(session.statuses(state, cur, TODAY, ids=["alg_002"])), ["alg_002"])

    def test_unknown_ids_in_the_state_are_kept_and_ignored(self):
        state = make_state({"alg_001": done(), "zzz_999": done(due_in=-5),
                            "alg_002": {"lesson_started": days_ago(1)}})
        before = copy.deepcopy(state)
        totals = session.counts(state, CHAIN, TODAY)
        self.assertEqual(totals["total"], 3)
        plan = session.build(state, CHAIN, TODAY)
        self.assertNotIn("zzz_999", [item["id"] for item in plan["queue"]])
        self.assertEqual(plan["n_due_total"], 0)
        self.assertNotIn("zzz_999", session.due_reviews(state, CHAIN, TODAY))
        self.assertEqual(session.resume(state, CHAIN, TODAY)["id"], "alg_002")
        self.assertEqual(state, before)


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

    def test_a_long_interval_plays_out_in_full(self):
        # SPEC-2 2.2: FORCE_REVIEW_DAYS no longer cuts a scheduled interval short.
        long_ago = days_ago(C.FORCE_REVIEW_DAYS + 100)
        for due_in in (1, 30, 150):
            row = done(due_in=due_in, interval=C.INTERVAL_MAX, last_correct=long_ago,
                       last_attempt=long_ago)
            self.assertFalse(self.due(row), due_in)

    def test_force_review_days_only_matters_without_a_date(self):
        state = make_state({
            "old": done(due=None, last_correct=days_ago(C.FORCE_REVIEW_DAYS)),
            "recent": done(due=None, last_correct=days_ago(C.FORCE_REVIEW_DAYS - 1)),
            "never_right": done(due=None, last_correct=None, last_attempt=days_ago(70)),
        })
        cur = FakeCurriculum([("old", "algebra", []), ("recent", "algebra", []),
                              ("never_right", "algebra", [])])
        for cid in ("old", "recent", "never_right"):
            self.assertTrue(session.is_due(state, cid, TODAY), cid)
        why = dict((i["id"], i["why"]) for i in session.build(state, cur, TODAY, minutes=60)["queue"])
        self.assertEqual(why, {"old": "last correct %d days ago" % C.FORCE_REVIEW_DAYS,
                               "recent": "due now", "never_right": "last quizzed 70 days ago"})

    def test_fading_alone_is_not_due(self):
        # The scheduled date is trusted: a weak concept comes back on its date.
        row = done(mastery=0.5, due_in=1)
        self.assertFalse(self.due(row))

    def test_today_may_be_a_string(self):
        state = make_state({"x": done(due_in=0)})
        self.assertTrue(session.is_due(state, "x", TODAY.isoformat()))
        with self.assertRaises(ValueError):
            session.is_due(state, "x", "tomorrow")

    def test_a_retired_engine_profile_setting_is_ignored(self):
        # States written while a second engine profile existed still carry the setting.
        row = done(mastery=0.5, due_in=1)
        for old in ("exact", "etta2", "sm17"):
            state = make_state({"x": row}, engine_profile=old)
            self.assertFalse(session.is_due(state, "x", TODAY), old)


class BuildSlots(unittest.TestCase):

    def plan(self, goal, n_due, **state_args):
        cur, concepts = pool(n_due)
        state = make_state(concepts, goal=goal, **state_args)
        # A milestone taken today: with ten or more concepts completed one would otherwise be
        # due, and its minutes are priced in the plan (see MilestoneMinutes).
        state["milestones"] = {"last": TODAY.isoformat(), "count": 1}
        return session.build(state, cur, TODAY)

    def test_slots_for_each_goal(self):
        expected = {  # by goal: {number of plain reviews due: (review slots, new slots)}
            15: {0: (0, 1), 1: (1, 1), 2: (1, 1), 5: (1, 1)},
            30: {0: (0, 1), 1: (1, 1), 2: (2, 1), 3: (3, 1), 8: (3, 1)},
            45: {0: (0, 2), 1: (1, 1), 3: (3, 1), 5: (5, 1), 12: (5, 1)},
            60: {0: (0, 3), 1: (1, 2), 2: (2, 2), 4: (4, 2), 5: (5, 1), 6: (6, 1), 16: (6, 1)},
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
                                 review_minutes(n_review) + n_new * C.NEW_MINUTES, label)
                self.assertEqual(plan["goal_minutes"], goal, label)
                self.assertEqual(plan["over_goal_by"], max(0, plan["estimated_minutes"] - goal), label)
                self.assertLessEqual(plan["estimated_minutes"], goal + C.NEW_MINUTES, label)

    def test_reviews_come_before_new_material(self):
        plan = self.plan(60, 3)
        self.assertEqual([item["kind"] for item in plan["queue"]],
                         ["review", "review", "review", "new", "new"])
        self.assertEqual([item["est_minutes"] for item in plan["queue"]],
                         [C.MIXED_MINUTES_PER_CONCEPT] * 3 + [C.NEW_MINUTES] * 2)

    def test_a_short_goal_still_gets_one_new_concept(self):
        plan = self.plan(15, 0)
        self.assertEqual((plan["n_new"], plan["estimated_minutes"]), (1, C.NEW_MINUTES))
        self.assertEqual(plan["over_goal_by"], C.NEW_MINUTES - 15)

    def test_backlog_switches_to_catch_up(self):
        # goal: (fewest plain reviews due that make a backlog, reviews served from a big one)
        expected = {15: (6, 7), 30: (9, 9), 45: (13, 12), 60: (17, 14)}
        for goal, (n_due, n_served) in expected.items():
            label = "goal %d" % goal
            self.assertEqual(self.plan(goal, n_due - 1)["mode"], "normal", label)
            plan = self.plan(goal, n_due)
            self.assertEqual(plan["mode"], "catch_up", label)
            self.assertEqual(plan["n_new"], 0, label)
            self.assertEqual(plan["n_due_total"], n_due, label)
            big = self.plan(goal, 30)
            self.assertEqual((big["mode"], big["n_review"], big["n_new"]), ("catch_up", n_served, 0),
                             label)
            self.assertTrue(all(item["kind"] == "review" for item in big["queue"]), label)
            self.assertLessEqual(big["estimated_minutes"], goal + C.NEW_MINUTES, label)
            self.assertGreater(big["estimated_minutes"] + C.REVIEW_MINUTES, goal + C.NEW_MINUTES,
                               label)

    def test_a_week_away_with_one_review_due_is_a_normal_session(self):
        # A weekly learner keeping their rhythm is not catching up: time away counts
        # only with a real backlog, more than half the goal of review.
        plan = self.plan(30, 1, last_active=days_ago(C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["mode"], plan["days_away"]), ("normal", C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["n_review"], plan["n_new"]), (1, 1))

    def test_a_week_away_with_a_backlog_switches_to_catch_up(self):
        # four plain reviews: one mixed sheet of 4 x MIXED_MINUTES_PER_CONCEPT = 16 > 30 // 2
        plan = self.plan(30, 4, last_active=days_ago(C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["mode"], plan["days_away"]), ("catch_up", C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["n_review"], plan["n_new"]), (4, 0))
        plan = self.plan(30, 4, last_active=days_ago(C.CATCHUP_AWAY_DAYS - 1))
        self.assertEqual((plan["mode"], plan["n_new"]), ("normal", 1))
        # three plain reviews fit in half the goal (3 x 4 = 12): no catch-up after a week
        plan = self.plan(30, 3, last_active=days_ago(C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["mode"], plan["n_new"]), ("normal", 1))

    def test_catch_up_slots_never_exceed_what_is_due(self):
        # 7 plain reviews at goal 60: 4 x 4 on the sheet + 3 x 6 = 34 > 30
        plan = self.plan(60, 7, last_active=days_ago(20))
        self.assertEqual((plan["mode"], plan["n_review"], plan["n_new"]), ("catch_up", 7, 0))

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
        plan = session.build(make_state(concepts, goal=15), cur, TODAY, minutes=60)
        self.assertEqual((plan["n_review"], plan["n_new"], plan["goal_minutes"]), (3, 2, 60))
        short = session.build(make_state(concepts, goal=60), cur, TODAY, minutes=10)
        self.assertEqual((short["n_review"], short["n_new"], short["goal_minutes"]), (1, 0, 10))

    def test_reviews_fill_the_whole_goal_when_nothing_new_is_offered(self):
        cur, concepts = pool(7, n_new=0)
        plan = session.build(make_state(concepts, goal=30), cur, TODAY)
        self.assertEqual((plan["n_review"], plan["n_new"]), (6, 0))
        self.assertEqual(plan["estimated_minutes"], review_minutes(6))

    def test_build_does_not_change_the_state(self):
        cur, concepts = pool(3)
        state = make_state(concepts, goal=45, target="trigonometry", last_active=days_ago(1),
                           route="direct")
        before = copy.deepcopy(state)
        session.build(state, cur, TODAY)
        session.build(state, cur, TODAY, domain="trigonometry")
        session.forecast(state, cur, TODAY)
        session.counts(state, cur, TODAY)
        session.resume(state, cur, TODAY)
        session.milestone(state, cur, TODAY)
        self.assertEqual(state, before)


class Urgent(unittest.TestCase):
    """A due review that has already waited a sitting (or AGED_REVIEW_DAYS) may use the whole budget."""

    def plan(self, due_in, last_active, n_due=5, goal=30):
        cur, concepts = pool(n_due, row=lambda: solid(due_in=due_in))
        return session.build(make_state(concepts, goal=goal, last_active=last_active), cur, TODAY)

    def test_due_at_the_last_sitting_is_urgent(self):
        plan = self.plan(-1, days_ago(1))
        self.assertEqual((plan["mode"], plan["n_review"], plan["n_new"]), ("normal", 5, 0))
        self.assertLessEqual(plan["estimated_minutes"], 30 + C.NEW_MINUTES)

    def test_due_since_the_last_sitting_is_not_urgent_yet(self):
        plan = self.plan(-1, days_ago(2))
        self.assertEqual((plan["n_review"], plan["n_new"]), (3, 1))

    def test_aged_reviews_are_urgent(self):
        plan = self.plan(-C.AGED_REVIEW_DAYS, days_ago(C.AGED_REVIEW_DAYS + 1))
        self.assertEqual((plan["n_review"], plan["n_new"]), (5, 0))

    def test_second_sitting_of_the_day_counts_anything_overdue(self):
        self.assertEqual(self.plan(-1, days_ago(0))["n_review"], 5)
        self.assertEqual(self.plan(0, days_ago(0))["n_review"], 3)

    def test_urgent_reviews_still_respect_the_limit(self):
        plan = self.plan(-1, days_ago(1), n_due=12, goal=30)
        self.assertEqual(plan["mode"], "catch_up")
        self.assertLessEqual(plan["estimated_minutes"], 30 + C.NEW_MINUTES)
        plan = self.plan(-1, days_ago(1), n_due=8, goal=30)
        self.assertEqual(plan["mode"], "normal")
        self.assertEqual(plan["n_review"], 8)
        self.assertEqual(plan["estimated_minutes"], review_minutes(8))
        self.assertEqual(plan["over_goal_by"], review_minutes(8) - 30)


class BuildOrdering(unittest.TestCase):

    def test_due_reviews_urgent_then_blocking_then_most_faded_then_position(self):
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
        expected = ["alg_005", "alg_001", "alg_002", "alg_004", "alg_003"]
        plan = session.build(state, cur, TODAY)
        self.assertEqual([i["id"] for i in plan["queue"] if i["kind"] == "review"], expected)
        self.assertEqual(session.due_reviews(state, cur, TODAY), expected)

    def test_urgent_reviews_longest_waiting_first(self):
        # A completed concept that has waited three days must not wait behind concepts under
        # the gate that come back every day, however faded those are.
        cur = FakeCurriculum([("alg_%03d" % n, "algebra", []) for n in range(1, 6)])
        state = make_state({
            "alg_001": done(mastery=0.5, due_in=-2, interval=1),
            "alg_002": done(mastery=0.4, due_in=-2, interval=1),
            "alg_003": done(mastery=0.9, due_in=-3, interval=20),
            "alg_004": done(mastery=0.6, due_in=-1, interval=1),     # waited since the last sitting
            "alg_005": done(mastery=0.3, due_in=0, interval=1),      # due today: not urgent yet
        }, last_active=days_ago(1))
        self.assertEqual(session.due_reviews(state, cur, TODAY),
                         ["alg_003", "alg_002", "alg_001", "alg_004", "alg_005"])

    def test_the_longest_waiting_review_is_served_when_only_one_fits(self):
        # Catch-up at the shortest goal serves the first review in order at least: the one
        # that has waited longest, not the most faded.
        cur = FakeCurriculum([("alg_%03d" % n, "algebra", []) for n in range(1, 5)])
        rows = {"alg_%03d" % n: done(mastery=0.3, due_in=-2, interval=1, streak=0) for n in range(1, 4)}
        rows["alg_004"] = done(mastery=0.9, due_in=-5, interval=20)
        plan = session.build(make_state(rows, goal=15, last_active=days_ago(1)), cur, TODAY)
        self.assertEqual(plan["mode"], "catch_up")
        self.assertEqual(plan["queue"][0]["id"], "alg_004")

    def test_ties_follow_the_curriculum_position(self):
        concepts = [("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", [])]
        state = make_state({cid: done(due_in=0) for cid, _, _ in concepts})
        # without position(): the order of ids()
        self.assertEqual(session.due_reviews(state, FakeCurriculum(concepts), TODAY),
                         ["alg_001", "alg_002", "alg_003"])
        ranked = RankedCurriculum(concepts, ["alg_003", "alg_001", "alg_002"])
        self.assertEqual(session.due_reviews(state, ranked, TODAY), ["alg_003", "alg_001", "alg_002"])
        self.assertEqual(session.positions(ranked), {"alg_003": 0, "alg_001": 1, "alg_002": 2})
        self.assertEqual(session.positions(FakeCurriculum(concepts)),
                         {"alg_001": 0, "alg_002": 1, "alg_003": 2})

    def test_review_reasons(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("alg_003", "algebra", []), ("alg_004", "algebra", []),
                              ("alg_005", "algebra", []), ("alg_006", "algebra", ["alg_005"]),
                              ("alg_007", "algebra", []), ("alg_008", "algebra", ["alg_007"])])
        state = make_state({
            "alg_001": done(due_in=0),
            "alg_002": done(due_in=-1),
            "alg_003": done(due_in=-5),
            "alg_004": done(due=None, last_correct=days_ago(61)),
            "alg_005": done(mastery=0.7, due_in=0),    # not held, gates alg_006
            "alg_007": done(mastery=0.9, due_in=0),    # held (in grace): alg_008 is still open
        }, last_active=days_ago(1))
        why = dict((i["id"], i["why"]) for i in session.build(state, cur, TODAY, minutes=200)["queue"]
                   if i["kind"] == "review")
        self.assertEqual(why, {
            "alg_001": "due today",
            "alg_002": "1 day overdue",
            "alg_003": "5 days overdue",
            "alg_004": "last correct 61 days ago",
            "alg_005": "due today; blocks Title of alg_006",
            "alg_007": "due today",
        })

    def test_new_concepts_follow_domain_rank_then_position(self):
        concepts = [("trig_002", "trigonometry", []), ("trig_001", "trigonometry", []),
                    ("alg_002", "algebra", []), ("alg_001", "algebra", [])]
        plan = session.build(make_state(goal=60), FakeCurriculum(concepts), TODAY)
        self.assertEqual(kinds(plan), [("alg_002", "new"), ("alg_001", "new"), ("trig_002", "new")])
        self.assertEqual(plan["queue"][0]["why"], "next in Algebra")
        ranked = RankedCurriculum(concepts, ["alg_001", "alg_002", "trig_001", "trig_002"])
        plan = session.build(make_state(goal=60), ranked, TODAY)
        self.assertEqual(kinds(plan), [("alg_001", "new"), ("alg_002", "new"), ("trig_001", "new")])

    def test_full_route_is_the_default_and_ignores_the_target(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []),
            ("trig_001", "trigonometry", []),
            ("astr_001", "astrophysics", ["trig_001"]),
        ])
        self.assertEqual(C.ROUTE_DEFAULT, "full")
        for settings in ({}, {"route": "full"}):
            plan = session.build(make_state(goal=60, target="astrophysics", **settings), cur, TODAY)
            self.assertEqual([i["id"] for i in plan["queue"]], ["alg_001", "alg_002", "trig_001"])
            self.assertEqual(plan["queue"][2]["why"], "next in Trigonometry")

    def test_direct_route_puts_the_target_closure_first(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []),
            ("trig_001", "trigonometry", []),
            ("astr_001", "astrophysics", ["trig_001"]),
        ])
        plan = session.build(make_state(goal=60, target="astrophysics", route="direct"), cur, TODAY)
        self.assertEqual([i["id"] for i in plan["queue"]], ["trig_001", "alg_001", "alg_002"])
        self.assertEqual(plan["queue"][0]["why"], "next in Trigonometry, needed for Astrophysics")
        self.assertEqual(plan["queue"][1]["why"], "next in Algebra")

        # a target inside the concept's own domain needs no "needed for"
        plan = session.build(make_state(goal=60, target="trigonometry", route="direct"), cur, TODAY)
        self.assertEqual(plan["queue"][0]["id"], "trig_001")
        self.assertEqual(plan["queue"][0]["why"], "next in Trigonometry")

    def test_a_target_that_is_not_a_domain_is_ignored(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("trig_001", "trigonometry", [])])
        for target in (None, "", "become an astronaut"):
            plan = session.build(make_state(goal=60, target=target, route="direct"), cur, TODAY)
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
                                       ("alg_001", "new")])
        self.assertEqual([(i["est_minutes"], i["why"]) for i in plan["queue"]],
                         [(C.QUIZ_MINUTES, "lesson done; the quiz is next"),
                          (C.NEW_MINUTES, "lesson already started"),
                          (C.NEW_MINUTES, "next in Algebra")])
        self.assertEqual(plan["n_new"], 3)
        state["settings"]["route"] = "direct"
        self.assertEqual(kinds(session.build(state, cur, TODAY))[2], ("astr_001", "new"))

    def test_seeded_and_locked_concepts_are_never_offered_as_new(self):
        state = make_state({"alg_001": {"mastery": 0.85, "seeded": True}}, goal=60)
        plan = session.build(state, CHAIN, TODAY)
        # alg_001 is placed: it is checked (SPEC-2 3.6), never offered as new; alg_003 stays locked.
        self.assertEqual(kinds(plan), [("alg_001", "check"), ("alg_002", "new")])

    def test_queue_item_and_plan_shape(self):
        plan = session.build(make_state({"alg_001": done(due_in=0)}), CHAIN, TODAY)
        self.assertEqual(plan["queue"], [
            {"id": "alg_001", "title": "Title of alg_001", "domain": "algebra", "kind": "review",
             "est_minutes": C.REVIEW_MINUTES, "why": "due today", "refresh": False},
            {"id": "alg_002", "title": "Title of alg_002", "domain": "algebra", "kind": "new",
             "est_minutes": C.NEW_MINUTES, "why": "next in Algebra"},
        ])
        self.assertEqual(sorted(plan), ["date", "days_away", "estimated_minutes", "goal_minutes",
                                        "mode", "n_due_total", "n_new", "n_review",
                                        "over_goal_by", "queue"])
        self.assertEqual(plan["date"], TODAY.isoformat())
        self.assertEqual((plan["goal_minutes"], plan["over_goal_by"]), (30, 0))


class Checks(unittest.TestCase):
    """SPEC-2 3.6: a placed prerequisite is checked just before the first new concept built on it."""

    TREE = FakeCurriculum([
        ("alg_001", "algebra", []),
        ("alg_002", "algebra", []),
        ("alg_003", "algebra", ["alg_002", "alg_001"]),
        ("alg_004", "algebra", ["alg_001"]),
        ("alg_005", "algebra", []),
    ])

    def placed(self, **more):
        rows = {"alg_001": {"mastery": C.SEED_MASTERY, "seeded": True},
                "alg_002": {"mastery": C.SEED_MASTERY, "seeded": True}}
        rows.update(more)
        return rows

    def test_the_check_goes_just_before_what_builds_on_it(self):
        plan = session.build(make_state(self.placed(), goal=60), self.TREE, TODAY)
        self.assertEqual(kinds(plan), [("alg_001", "check"), ("alg_003", "new"), ("alg_004", "new"),
                                       ("alg_005", "new")][:len(plan["queue"])])
        check = plan["queue"][0]
        self.assertEqual((check["for"], check["est_minutes"]), ("alg_003", C.REVIEW_MINUTES))
        self.assertIn("before Title of alg_003", check["why"])
        self.assertEqual(plan["n_review"], 1, "a check is counted with the reviews")
        self.assertEqual(plan["estimated_minutes"], sum(i["est_minutes"] for i in plan["queue"]))

    def test_at_most_one_check_a_sitting(self):
        plan = session.build(make_state(self.placed(), goal=60, new_per_session=5), self.TREE, TODAY)
        self.assertEqual(sum(1 for item in plan["queue"] if item["kind"] == "check"), C.CHECKS_PER_SESSION)

    def test_no_check_when_nothing_today_builds_on_a_placed_concept(self):
        plan = session.build(make_state(self.placed(), goal=15, new_per_session=1), self.TREE, TODAY)
        self.assertEqual([kind for _, kind in kinds(plan)].count("check"), 1)
        lone = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", [])])
        plan = session.build(make_state({"alg_001": {"mastery": 0.85, "seeded": True}}, goal=60), lone, TODAY)
        self.assertEqual(kinds(plan), [("alg_002", "new")])

    def test_a_checked_concept_is_not_checked_again(self):
        quizzed = dict(done(due_in=20), seeded=True)
        plan = session.build(make_state(self.placed(alg_001=quizzed, alg_002=quizzed), goal=60),
                             self.TREE, TODAY)
        self.assertNotIn("check", [kind for _, kind in kinds(plan)])

    def test_no_checks_in_catch_up(self):
        rows = self.placed()
        plan = session.build(make_state(rows, goal=60, last_active=days_ago(30)), self.TREE, TODAY)
        self.assertIn("check", [kind for _, kind in kinds(plan)], "nothing due: no catch-up")
        rows["alg_005"] = done(due_in=-1)
        # a backlog: one review is more than half of a 10-minute goal
        plan = session.build(make_state(rows, goal=10, last_active=days_ago(30)), self.TREE, TODAY)
        self.assertEqual(plan["mode"], "catch_up")
        self.assertNotIn("check", [kind for _, kind in kinds(plan)])

    def test_a_new_concept_never_goes_without_its_check(self):
        # A new concept is never planned without its check. A 15-minute goal with one review
        # due: the check (6) and the new lesson (20) do not both fit, so the check comes
        # alone and the lesson waits.
        rows = self.placed(alg_005=solid(due_in=0))
        plan = session.build(make_state(rows, goal=15, new_per_session=1), self.TREE, TODAY)
        self.assertEqual(kinds(plan), [("alg_005", "review"), ("alg_001", "check")])
        check = plan["queue"][1]
        self.assertEqual((check["for"], check["alone"]), ("alg_003", True))
        self.assertIn("follows at the next sitting", check["why"])
        # once the review is done, what comes next is the check
        after = session.next_up(make_state(rows, goal=15, new_per_session=1), self.TREE, TODAY,
                                exclude="alg_005")
        self.assertEqual((after["id"], after["kind"]), ("alg_001", "check"))

    def test_no_plan_offers_a_new_concept_on_an_unchecked_placed_prerequisite(self):
        # Every goal, every number of reviews due: a new concept resting directly on a
        # placed, never-quizzed concept is always just after that concept's check.
        tree = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                               ("alg_003", "algebra", ["alg_002", "alg_001"]),
                               ("alg_004", "algebra", ["alg_001"])]
                              + [("trig_%03d" % n, "trigonometry", []) for n in range(1, 9)])
        for goal in (10, 15, 20, 30, 45, 60, 90):
            for n_due in range(0, 9):
                rows = self.placed(**{"trig_%03d" % n: solid(due_in=0) for n in range(1, n_due + 1)})
                plan = session.build(make_state(rows, goal=goal, new_per_session=3), tree, TODAY)
                queue = plan["queue"]
                for at, item in enumerate(queue):
                    placed = [pid for pid in tree.prereqs(item["id"]) if rows.get(pid, {}).get("seeded")]
                    if item["kind"] != "new" or not placed:
                        continue
                    # SPEC-2 3.6: one check, of a placed direct prerequisite, just before it
                    self.assertTrue(at > 0 and queue[at - 1]["kind"] == "check"
                                    and queue[at - 1]["id"] in placed
                                    and queue[at - 1]["for"] == item["id"],
                                    "goal %d, %d due: %s" % (goal, n_due, kinds(plan)))

    def test_a_check_taken_today_counts_against_the_daily_limit(self):
        # At most CHECKS_PER_SESSION checks a day, counting those already taken, not per plan. alg_002 was
        # checked today: alg_003 builds on it and had its one check (SPEC-2 3.6), so it goes
        # ahead; alg_004 rests only on unchecked alg_001 and waits for tomorrow's check;
        # alg_005 needs nothing.
        checked = dict(done(due_in=20), seeded=True,
                       recent=[{"date": TODAY.isoformat(), "kind": "check", "percent": 100}])
        plan = session.build(make_state(self.placed(alg_002=checked), goal=60), self.TREE, TODAY)
        self.assertEqual(kinds(plan), [("alg_003", "new"), ("alg_005", "new")])
        yesterday = dict(checked, recent=[{"date": days_ago(1), "kind": "check", "percent": 100}])
        plan = session.build(make_state(self.placed(alg_002=yesterday), goal=60), self.TREE, TODAY)
        self.assertEqual(kinds(plan)[:2], [("alg_001", "check"), ("alg_003", "new")])

    def test_a_lesson_begun_before_its_check_gets_the_check_first(self):
        # The learner skipped the check and started the lesson; the check is
        # still offered, just before the lesson continues.
        rows = self.placed(alg_003={"lesson_started": days_ago(1)})
        plan = session.build(make_state(rows, goal=30, new_per_session=1), self.TREE, TODAY)
        self.assertEqual(kinds(plan)[:2], [("alg_001", "check"), ("alg_003", "continue")])
        self.assertEqual(plan["queue"][0]["for"], "alg_003")


class ShortSittings(unittest.TestCase):

    def test_with_nothing_new_a_review_one_minute_over_is_still_taken(self):
        # Nothing new can be offered, and a plain review (6) and a refresh (10)
        # are due on a 15-minute goal: both are planned (16 <= 15 + REVIEW_MINUTES),
        # rather than a 6-minute sitting.
        cur = FakeCurriculum(flat(2)[1])
        state = make_state({"alg_001": done(due_in=0), "alg_002": done(due_in=0, streak=0)}, goal=15)
        plan = session.build(state, cur, TODAY)
        self.assertEqual(sorted(kinds(plan)), [("alg_001", "review"), ("alg_002", "review")])
        self.assertEqual(plan["estimated_minutes"], C.REVIEW_MINUTES + C.REFRESH_MINUTES)
        # but never past goal + REVIEW_MINUTES: a relearn (15) after the review (6) is 21 > 14 + 6
        state["concepts"]["alg_002"]["mastery"] = 0.2
        plan = session.build(state, cur, TODAY, minutes=14)
        self.assertEqual(len(plan["queue"]), 1)

    def test_a_weekly_learner_with_one_review_due_still_gets_new_material(self):
        # days_per_week 1 means seven days away every sitting; that alone is no backlog.
        cur, concepts = pool(1)
        plan = session.build(make_state(concepts, goal=30, last_active=days_ago(7), days_per_week=1),
                             cur, TODAY)
        self.assertEqual((plan["mode"], plan["n_review"], plan["n_new"]), ("normal", 1, 1))



class ReviewKinds(unittest.TestCase):

    def test_relearn_refresh_and_review(self):
        cur = FakeCurriculum(flat(4)[1])
        state = make_state({
            "alg_001": done(due_in=0),
            "alg_002": done(due_in=0, streak=0),
            "alg_003": done(mastery=0.2, due_in=0, streak=0),
            "alg_004": done(due_in=0, recent=[{"date": days_ago(3), "kind": "review", "percent": 60}]),
        })
        plan = session.build(state, cur, TODAY, minutes=60)
        items = dict((i["id"], i) for i in plan["queue"])
        self.assertEqual([i["id"] for i in plan["queue"]], ["alg_003", "alg_001", "alg_002", "alg_004"])
        self.assertEqual((items["alg_003"]["kind"], items["alg_003"]["est_minutes"]),
                         ("relearn", C.RELEARN_MINUTES))
        self.assertEqual(items["alg_003"]["why"], "due today; re-teach from the mistakes first")
        self.assertNotIn("refresh", items["alg_003"])
        self.assertEqual((items["alg_001"]["kind"], items["alg_001"]["refresh"],
                          items["alg_001"]["est_minutes"]), ("review", False, C.REVIEW_MINUTES))
        for cid in ("alg_002", "alg_004"):
            self.assertEqual((items[cid]["kind"], items[cid]["refresh"], items[cid]["est_minutes"]),
                             ("review", True, C.REFRESH_MINUTES), cid)
            self.assertEqual(items[cid]["why"], "due today; last quiz was not a pass")
        self.assertEqual(plan["n_review"], 4)    # relearn counts as a review
        self.assertEqual(session.plain_reviews(plan), ["alg_001"])
        self.assertNotIn("mixed_option", plan)

    def test_relearn_threshold_is_band_low_on_the_rounded_mastery(self):
        cur = FakeCurriculum(flat(2)[1])
        state = make_state({"alg_001": done(mastery=C.BAND_LOW, due_in=0, streak=0),
                            "alg_002": done(mastery=C.BAND_LOW - 0.01, due_in=0, streak=0)})
        got = dict(kinds(session.build(state, cur, TODAY, minutes=60)))
        self.assertEqual(got, {"alg_001": "review", "alg_002": "relearn"})


class MixedSheet(unittest.TestCase):

    def test_three_or_more_plain_reviews_share_a_sheet(self):
        cur = FakeCurriculum(flat(6)[1])
        state = make_state({"alg_001": solid(), "alg_002": solid(), "alg_003": solid(),
                            "alg_004": solid(streak=0), "alg_005": solid(), "alg_006": solid()})
        plan = session.build(state, cur, TODAY, minutes=60)
        sheet = ["alg_001", "alg_002", "alg_003", "alg_005"]
        self.assertEqual(plan["mixed_option"], {"concepts": sheet,
                                                "est_minutes": 4 * C.MIXED_MINUTES_PER_CONCEPT})
        self.assertEqual(session.plain_reviews(plan), sheet + ["alg_006"])
        minutes = dict((i["id"], (i["est_minutes"], i.get("in_mixed", False))) for i in plan["queue"])
        self.assertEqual(minutes, {
            "alg_001": (C.MIXED_MINUTES_PER_CONCEPT, True), "alg_002": (C.MIXED_MINUTES_PER_CONCEPT, True),
            "alg_003": (C.MIXED_MINUTES_PER_CONCEPT, True), "alg_005": (C.MIXED_MINUTES_PER_CONCEPT, True),
            "alg_004": (C.REFRESH_MINUTES, False), "alg_006": (C.REVIEW_MINUTES, False)})

    def test_fewer_than_the_minimum_get_no_sheet(self):
        cur = FakeCurriculum(flat(3)[1])
        state = make_state({"alg_001": solid(), "alg_002": solid(), "alg_003": solid(streak=0)})
        plan = session.build(state, cur, TODAY, minutes=60)
        self.assertNotIn("mixed_option", plan)
        self.assertFalse(any(i.get("in_mixed") for i in plan["queue"]))
        self.assertEqual(plan["estimated_minutes"], 2 * C.REVIEW_MINUTES + C.REFRESH_MINUTES)


class BuildModes(unittest.TestCase):

    def test_first_run_until_onboarding_is_complete(self):
        plan = session.build(make_state(onboarded=False), CHAIN, TODAY)
        self.assertEqual(plan["mode"], "first_run")
        self.assertEqual(plan["queue"], [])
        self.assertEqual((plan["n_review"], plan["n_new"], plan["estimated_minutes"]), (0, 0, 0))
        self.assertEqual((plan["goal_minutes"], plan["over_goal_by"]), (30, 0))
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

    def test_finished_when_every_concept_is_completed_and_nothing_is_due(self):
        state = make_state({"alg_001": {"mastery": 0.85, "seeded": True},
                            "alg_002": done(due_in=12), "alg_003": done(due_in=4)})
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual(plan["mode"], "finished")
        self.assertEqual(plan["queue"], [])
        self.assertEqual(plan["next_due"], days_ago(-4))

    def test_maintenance_when_everything_is_completed_and_reviews_are_due(self):
        state = make_state({"alg_001": done(), "alg_002": done(due_in=0), "alg_003": done()})
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual(plan["mode"], "maintenance")
        self.assertEqual(kinds(plan), [("alg_002", "review")])
        self.assertNotIn("next_due", plan)

    def test_maintenance_is_sized_like_any_other_plan(self):
        cur, concepts = pool(30, n_new=0)
        plan = session.build(make_state(concepts, goal=30, last_active=days_ago(10)), cur, TODAY)
        self.assertEqual(plan["mode"], "maintenance")
        self.assertLessEqual(plan["estimated_minutes"], 30 + C.NEW_MINUTES)
        self.assertGreater(plan["n_review"], 1)

    def test_in_progress_work_is_not_finished(self):
        state = make_state({"alg_001": done(), "alg_002": done(), "alg_003": done(mastery=0.7, due_in=0)})
        self.assertEqual(session.build(state, CHAIN, TODAY)["mode"], "normal")


class Consolidate(unittest.TestCase):
    """While concepts not yet solid would fill more than half a sitting with reviews,
    nothing new is started (a lesson already begun may be finished). A concept counts
    toward that load unless its mastery is EXPERT_MASTERY or more, or its last quiz
    passed with mastery THROTTLE_HELD_MASTERY or more (SPEC-2 2.3, final)."""

    CUR = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                          ("trig_001", "trigonometry", []), ("trig_002", "trigonometry", [])])
    BELOW = 0.7     # under THROTTLE_HELD_MASTERY: a pass this weak is not yet held

    def state(self, mastery=BELOW, failed=False, **settings):
        # two concepts quizzed yesterday, back tomorrow: each brings a review a day
        more = {"streak": 0, "recent": [{"date": days_ago(1), "kind": "review", "percent": 50}]} if failed else {}
        rows = {cid: done(mastery=mastery, interval=1, due_in=1, **more) for cid in ("alg_001", "alg_002")}
        return make_state(rows, goal=30, **settings)

    def test_the_threshold_sits_between_the_gate_band_and_expert(self):
        self.assertLess(C.BAND_MID, C.THROTTLE_HELD_MASTERY)
        self.assertLess(C.THROTTLE_HELD_MASTERY, C.EXPERT_MASTERY)

    def test_a_shaky_load_stops_new_material(self):
        # 2 concepts x REVIEW_MINUTES a day, spread over 4 sittings a week: 21 > 15
        plan = session.build(self.state(), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertEqual((plan["mode"], plan["queue"]), ("all_caught_up", []))
        self.assertEqual(plan["next_due"], days_ago(-1))

    def test_a_lesson_already_begun_may_still_be_finished(self):
        state = self.state()
        state["concepts"]["trig_002"] = {"lesson_started": days_ago(1)}
        plan = session.build(state, self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertEqual(kinds(plan), [("trig_002", "continue")])

    def test_studying_every_day_spreads_the_load(self):
        plan = session.build(self.state(days_per_week=7), self.CUR, TODAY)
        self.assertNotIn("consolidate", plan)
        self.assertEqual(kinds(plan), [("trig_001", "new")])

    def test_a_pass_just_under_the_held_mastery_still_loads_it(self):
        just_under = round(C.THROTTLE_HELD_MASTERY - 10 ** -C.MASTERY_DECIMALS, C.MASTERY_DECIMALS)
        plan = session.build(self.state(mastery=just_under), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])

    def test_a_comfortable_pass_is_held(self):
        for mastery in (C.THROTTLE_HELD_MASTERY, C.GATE, 0.85, 0.9):
            plan = session.build(self.state(mastery=mastery), self.CUR, TODAY)
            self.assertNotIn("consolidate", plan, mastery)
            self.assertEqual(plan["n_new"], 1, mastery)

    def test_a_failed_last_quiz_still_loads_it_whatever_the_mastery(self):
        for mastery in (self.BELOW, C.THROTTLE_HELD_MASTERY, 0.85, 0.9):
            plan = session.build(self.state(mastery=mastery, failed=True), self.CUR, TODAY)
            self.assertTrue(plan["consolidate"], mastery)
            self.assertEqual(plan["n_new"], 0, mastery)

    def test_a_mixed_share_that_failed_still_loads_it(self):
        state = self.state(mastery=0.85)
        for cid in ("alg_001", "alg_002"):
            state["concepts"][cid]["recent"] = [{"date": days_ago(1), "kind": "mixed", "percent": 67,
                                                 "passed": False}]
        self.assertTrue(session.build(state, self.CUR, TODAY)["consolidate"])

    def test_solid_concepts_bring_no_load(self):
        for failed in (False, True):
            plan = session.build(self.state(mastery=C.EXPERT_MASTERY, failed=failed), self.CUR, TODAY)
            self.assertNotIn("consolidate", plan, failed)
            self.assertEqual(plan["n_new"], 1, failed)


class WeeklyNewConcept(unittest.TestCase):
    """The weekly new-topic rule (the owner's decision): while weak concepts hold new
    material back, after WEEKLY_NEW_AFTER_DAYS days with no lesson started or finished,
    when the recent quizzes mostly pass (WEEKLY_NEW_PASS_SHARE of at least
    WEEKLY_NEW_MIN_QUIZZES) and every urgent review fits, one new concept is kept anyway.
    Never in catch-up; the new concept still needs mastery GATE like any other."""

    CUR = FakeCurriculum([("alg_%03d" % n, "algebra", []) for n in range(1, 9)]
                         + [("trig_001", "trigonometry", []), ("trig_002", "trigonometry", ["alg_003"])])
    PASSING = [{"date": days_ago(1), "kind": "review", "percent": 100},
               {"date": days_ago(2), "kind": "mixed", "percent": 67, "passed": True}]

    def weak(self, due_in=1, lesson_days=C.WEEKLY_NEW_AFTER_DAYS, recent=None):
        # passed last time but under THROTTLE_HELD_MASTERY, back daily: it loads the throttle
        return done(mastery=0.7, interval=1, due_in=due_in, lesson_done=days_ago(lesson_days),
                    recent=list(self.PASSING if recent is None else recent))

    def state(self, n_weak=2, goal=30, **row_args):
        rows = {"alg_%03d" % (n + 1): self.weak(**row_args) for n in range(n_weak)}
        return make_state(rows, goal=goal, last_active=days_ago(1))

    def test_it_fires_after_seven_days_with_nothing_new(self):
        plan = session.build(self.state(), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertEqual(plan["weekly_new"], "alg_003")              # the next concept in order
        self.assertEqual(kinds(plan), [("alg_003", "new")])
        why = plan["queue"][0]["why"]
        self.assertIn("nothing new for %d days" % C.WEEKLY_NEW_AFTER_DAYS, why)
        self.assertIn("most recent quizzes across all topics are passing", why)

    def test_not_before_seven_days(self):
        plan = session.build(self.state(lesson_days=C.WEEKLY_NEW_AFTER_DAYS - 1), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertNotIn("weekly_new", plan)
        self.assertEqual(plan["queue"], [])
        # a lesson started lately counts as much as one finished
        state = self.state(lesson_days=30)
        state["concepts"]["alg_001"]["lesson_started"] = days_ago(2)
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))
        # and a learner who never had a lesson is not in a week without one
        state = self.state()
        for row in state["concepts"].values():
            row.pop("lesson_done")
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))

    def test_not_with_a_low_pass_rate(self):
        failing = [{"date": days_ago(1), "kind": "review", "percent": 100},
                   {"date": days_ago(2), "kind": "review", "percent": 40}]          # half pass
        plan = session.build(self.state(recent=failing), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertNotIn("weekly_new", plan)
        # a mixed share that slipped twice did not pass, whatever its percent
        slipped = [{"date": days_ago(1), "kind": "review", "percent": 100},
                   {"date": days_ago(2), "kind": "mixed", "percent": 67, "passed": False}]
        self.assertNotIn("weekly_new", session.build(self.state(recent=slipped), self.CUR, TODAY))

    def test_the_pass_share_is_at_least_the_constant(self):
        def at(n_pass, n_fail):
            recent = ([{"date": days_ago(1), "kind": "review", "percent": 100}] * n_pass
                      + [{"date": days_ago(1), "kind": "review", "percent": 50}] * n_fail)
            state = self.state(n_weak=1)
            state["concepts"]["alg_002"] = self.weak(recent=[])
            state["concepts"]["alg_001"]["recent"] = recent
            return "weekly_new" in session.build(state, self.CUR, TODAY)
        self.assertGreaterEqual(2 / 3.0, C.WEEKLY_NEW_PASS_SHARE)
        self.assertTrue(at(2, 1))                       # 67%
        self.assertLess(1 / 2.0, C.WEEKLY_NEW_PASS_SHARE)
        self.assertFalse(at(1, 1))                      # 50%, and only two quizzes

    def test_not_with_fewer_than_three_quizzes(self):
        old = [{"date": days_ago(1), "kind": "review", "percent": 100},
               {"date": days_ago(C.WEEKLY_NEW_AFTER_DAYS + 1), "kind": "review", "percent": 100}]
        plan = session.build(self.state(recent=old), self.CUR, TODAY)          # two in the last week
        self.assertTrue(plan["consolidate"])
        self.assertNotIn("weekly_new", plan)
        # milestones, placements and test-outs measure something else and do not count
        others = [{"date": days_ago(1), "kind": kind, "percent": 100}
                  for kind in ("milestone", "placement", "testout")]
        state = self.state(recent=others)
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))

    def test_not_when_the_urgent_reviews_do_not_fit(self):
        # Seven weak concepts waiting since the last sitting: 4 x MIXED + 3 x REVIEW = 34
        # minutes, and with a new concept that is over goal + NEW_MINUTES.
        state = self.state(n_weak=7, due_in=-1)
        plan = session.build(state, self.CUR, TODAY)
        self.assertEqual(plan["mode"], "normal")
        self.assertTrue(plan["consolidate"])
        self.assertNotIn("weekly_new", plan)
        self.assertEqual(plan["n_review"], 7)
        # Five fit beside it (22 + 20 <= 50), and all five are still served.
        plan = session.build(self.state(n_weak=5, due_in=-1), self.CUR, TODAY)
        self.assertEqual(plan["weekly_new"], "alg_006")
        self.assertEqual((plan["n_review"], plan["n_new"]), (5, 1))
        self.assertLessEqual(plan["estimated_minutes"], 30 + C.NEW_MINUTES)

    def test_never_in_catch_up(self):
        # goal 15: six reviews due (28 minutes) are more than goal + half, so catch-up,
        # though everything else the rule asks for holds
        state = self.state(n_weak=6, goal=15, due_in=0)
        plan = session.build(state, self.CUR, TODAY)
        self.assertEqual(plan["mode"], "catch_up")
        self.assertNotIn("weekly_new", plan)
        self.assertEqual(plan["n_new"], 0)

    def test_not_while_a_begun_lesson_has_the_slot(self):
        state = self.state()
        state["concepts"]["trig_001"] = {"lesson_started": days_ago(C.WEEKLY_NEW_AFTER_DAYS)}
        plan = session.build(state, self.CUR, TODAY)
        self.assertNotIn("weekly_new", plan)
        self.assertEqual(kinds(plan), [("trig_001", "continue")])

    def test_the_new_concept_still_needs_the_gate(self):
        state = self.state()
        cid = session.build(state, self.CUR, TODAY)["weekly_new"]
        # its lesson and a first quiz that passes but leaves it short: 8 of 10, a transfer miss
        row = session.learner_row(state, cid)
        window = []
        for n in range(10):
            window = mastery_calc.push_window(window, n not in (0, 9), n >= 8)
        score = mastery_calc.composite(window)
        fields, _ = sm2.update_etta2(row, 8, 10, None, TODAY, score)
        row.update(fields, window=window, mastery=score, lesson_done=TODAY.isoformat(),
                   recent=[{"date": TODAY.isoformat(), "kind": "standard", "percent": 80}])
        state["concepts"][cid] = row
        self.assertLess(score, C.GATE)
        self.assertEqual(status(state, cid, self.CUR)["status"], "in_progress")
        self.assertEqual(status(state, "trig_002", self.CUR)["status"], "locked")
        self.assertEqual(row["due"], days_ago(-1), "back tomorrow, like any concept under the gate")
        state["streak"]["last_active"] = TODAY.isoformat()
        tomorrow = session.build(state, self.CUR, days_ago(-1))
        self.assertIn((cid, "review"), kinds(tomorrow))
        self.assertNotIn("weekly_new", tomorrow, "the next one waits another week")


class WeeklyNewConceptHoldsAllDay(unittest.TestCase):
    """The weekly new-topic rule decides from the evidence as it stood at the start of the
    learner's local day (quizzes before today, lessons started or finished before today),
    so the plan does not switch it on or off as the sitting goes on. A lesson started
    today still means the rule is not needed."""

    CUR = WeeklyNewConcept.CUR
    PASSING = WeeklyNewConcept.PASSING
    weak = WeeklyNewConcept.weak
    state = WeeklyNewConcept.state

    def quiz_today(self, state, cid, percent):
        row = dict(state["concepts"][cid])
        session.push_recent(row, {"date": TODAY.isoformat(), "kind": "review", "percent": percent})
        state["concepts"][cid] = row

    def test_a_quiz_today_does_not_switch_the_rule_on(self):
        # Two passing quizzes in the week before today: one short of the three it needs.
        state = self.state(recent=[{"date": days_ago(1), "kind": "review", "percent": 100}])
        self.assertTrue(session.build(state, self.CUR, TODAY)["consolidate"])
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))
        self.quiz_today(state, "alg_001", 100)          # a third pass, but today
        plan = session.build(state, self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertNotIn("weekly_new", plan, "the start of the day said nothing new")
        self.assertEqual(session.build(state, self.CUR, days_ago(-1)).get("weekly_new"), "alg_003",
                         "tomorrow today's quiz counts")

    def test_a_quiz_today_does_not_switch_the_rule_off(self):
        state = self.state()
        self.assertEqual(session.build(state, self.CUR, TODAY)["weekly_new"], "alg_003")
        self.quiz_today(state, "alg_001", 100)
        self.quiz_today(state, "alg_002", 100)
        self.assertEqual(session.build(state, self.CUR, TODAY)["weekly_new"], "alg_003")

    def test_a_quiz_that_pushes_an_older_one_out_of_recent_changes_nothing_today(self):
        # At the start of the day: 3 of 5 passing (60%), so nothing new.
        state = self.state(n_weak=2)
        state["concepts"]["alg_001"]["recent"] = [
            {"date": days_ago(1), "kind": "review", "percent": 100},
            {"date": days_ago(2), "kind": "review", "percent": 40},
            {"date": days_ago(3), "kind": "review", "percent": 40}]
        state["concepts"]["alg_002"]["recent"] = [
            {"date": days_ago(1), "kind": "review", "percent": 100},
            {"date": days_ago(2), "kind": "review", "percent": 100}]
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))
        # A quiz today pushes the oldest miss out of alg_001's three; read without the
        # start of the day, that would be 3 of 4 (75%) and switch the rule on.
        self.quiz_today(state, "alg_001", 100)
        row = state["concepts"]["alg_001"]
        self.assertEqual(len(row["recent"]), C.RECENT_QUIZZES_KEPT)
        self.assertEqual(row["recent_at_day_start"]["date"], TODAY.isoformat())
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))
        # the next day, the kept snapshot is from an earlier day and no longer read
        tomorrow = days_ago(-1)
        self.assertEqual(session.recent_before(row, tomorrow), row["recent"])

    def test_a_lesson_started_today_means_the_rule_is_not_needed(self):
        state = self.state()
        cid = session.build(state, self.CUR, TODAY)["weekly_new"]
        state["concepts"][cid] = {"lesson_started": TODAY.isoformat()}
        plan = session.build(state, self.CUR, TODAY)
        self.assertNotIn("weekly_new", plan)
        self.assertEqual(kinds(plan), [(cid, "continue")], "the begun lesson keeps its slot")
        state["concepts"][cid]["lesson_done"] = TODAY.isoformat()
        plan = session.build(state, self.CUR, TODAY)
        self.assertNotIn("weekly_new", plan, "the week's new concept has come in")
        self.assertEqual([item for item in plan["queue"] if item["kind"] == "new"], [])


class PushRecent(unittest.TestCase):
    """session.push_recent keeps the newest quizzes and, the first time a quiz today pushes
    one from an earlier day out, the list as it stood at the start of the day."""

    def entry(self, offset, percent=100):
        return {"date": days_ago(offset), "kind": "review", "percent": percent}

    def test_no_snapshot_while_nothing_from_an_earlier_day_is_pushed_out(self):
        row = {"recent": [self.entry(1)]}
        session.push_recent(row, self.entry(0))
        self.assertEqual(row["recent"], [self.entry(0), self.entry(1)])
        self.assertNotIn("recent_at_day_start", row)

    def test_the_first_push_out_today_keeps_the_start_and_later_ones_keep_it(self):
        start = [self.entry(1), self.entry(2), self.entry(3)]
        row = {"recent": list(start)}
        session.push_recent(row, self.entry(0, 50))
        self.assertEqual(row["recent_at_day_start"], {"date": TODAY.isoformat(), "recent": start})
        session.push_recent(row, self.entry(0, 60))
        session.push_recent(row, self.entry(0, 70))
        self.assertEqual(row["recent_at_day_start"]["recent"], start)
        self.assertEqual(session.recent_before(row, TODAY), start)
        self.assertEqual([quiz["date"] for quiz in row["recent"]], [TODAY.isoformat()] * 3)

    def test_a_snapshot_from_an_earlier_day_is_dropped(self):
        row = {"recent": [self.entry(1)], "recent_at_day_start": {"date": days_ago(1), "recent": []}}
        session.push_recent(row, self.entry(0))
        self.assertNotIn("recent_at_day_start", row)


class ContinueKeepsItsSlot(unittest.TestCase):
    """The throttles limit NEW concepts only: a lesson already begun always keeps its slot,
    priced like a review that has waited, so the plan may run to goal + NEW_MINUTES."""

    CUR = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                          ("alg_003", "algebra", []), ("trig_001", "trigonometry", []),
                          ("trig_002", "trigonometry", [])])

    def rows(self, due_in=0):
        # three reviews after a quiz that was not a pass: REFRESH_MINUTES each, more than half a goal
        rows = {cid: done(mastery=0.7, due_in=due_in, streak=0, interval=1) for cid in ("alg_001", "alg_002", "alg_003")}
        rows["trig_001"] = {"lesson_started": days_ago(1)}
        return rows

    def test_over_half_the_goal_of_reviews(self):
        plan = session.build(make_state(self.rows(), goal=30), self.CUR, TODAY)
        self.assertEqual(plan["mode"], "normal")
        self.assertIn(("trig_001", "continue"), kinds(plan))
        self.assertNotIn("trig_002", [item["id"] for item in plan["queue"]], "nothing NEW beyond the half")
        self.assertLessEqual(plan["estimated_minutes"], 30 + C.NEW_MINUTES)

    def test_in_catch_up(self):
        state = make_state(self.rows(due_in=-3), goal=15)
        state["activity"] = {"last_event_at": days_ago(C.CATCHUP_AWAY_DAYS) + "T12:00:00Z"}
        plan = session.build(state, self.CUR, TODAY)
        self.assertEqual(plan["mode"], "catch_up")
        self.assertIn(("trig_001", "continue"), kinds(plan))
        self.assertEqual([kind for _, kind in kinds(plan)].count("new"), 0)
        self.assertLessEqual(plan["estimated_minutes"], 15 + C.NEW_MINUTES)
        self.assertTrue([1 for _, kind in kinds(plan) if kind in ("review", "relearn")],
                        "a sitting with anything due serves at least one review")

    def test_at_the_shortest_goal(self):
        plan = session.build(make_state(self.rows(), goal=15), self.CUR, TODAY)
        self.assertIn(("trig_001", "continue"), kinds(plan))
        self.assertLessEqual(plan["estimated_minutes"], 15 + C.NEW_MINUTES)


class NextUpAfterThePlan(unittest.TestCase):

    def test_an_open_retry_is_named_when_nothing_else_is_left(self):
        state = make_state({"alg_001": done(mastery=0.6, due_in=1, streak=0)})
        self.assertEqual(session.build(state, CHAIN, TODAY)["queue"], [])
        item = session.next_up(state, CHAIN, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"]), ("alg_001", "retry"))

    def test_then_the_soonest_relearn_or_review_with_its_date(self):
        state = make_state({"alg_001": done(mastery=0.2, due_in=1, streak=0,
                                            retries={"date": TODAY.isoformat(), "n": C.RETRIES_OFFERED_PER_DAY})})
        item = session.next_up(state, CHAIN, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"], item["on"]), ("alg_001", "relearn", days_ago(-1)))

    def test_none_only_when_there_is_nothing_to_do(self):
        state = make_state({cid: done(mastery=0.9, due_in=5) for cid in CHAIN.ids()})
        self.assertIsNone(session.next_up(state, CHAIN, TODAY))


class DomainFilter(unittest.TestCase):

    CUR = FakeCurriculum([
        ("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
        ("trig_001", "trigonometry", ["alg_002"]), ("trig_002", "trigonometry", []),
        ("astr_001", "astrophysics", ["trig_001"]),
    ])

    def test_only_new_concepts_are_filtered(self):
        state = make_state({"alg_001": done(due_in=0)}, goal=60)
        plan = session.build(state, self.CUR, TODAY, domain="trigonometry")
        self.assertEqual(kinds(plan), [("alg_001", "review"), ("trig_002", "new")])
        self.assertEqual(plan["domain"], "trigonometry")
        self.assertNotIn("domain_blocked", plan)
        self.assertEqual(session.next_up(state, self.CUR, TODAY, exclude="alg_001",
                                         domain="trigonometry")["id"], "trig_002")

    def test_a_subject_with_nothing_open_says_what_it_needs(self):
        state = make_state({"alg_001": done(due_in=0)}, goal=60)
        plan = session.build(state, self.CUR, TODAY, domain="astrophysics")
        self.assertEqual(kinds(plan), [("alg_001", "review")])
        self.assertEqual(plan["domain_blocked"], {
            "id": "astr_001", "title": "Title of astr_001",
            "needs": [{"id": "trig_001", "title": "Title of trig_001"}]})

    def test_unknown_subject_is_an_etta_error(self):
        with self.assertRaises(EttaError) as caught:
            session.build(make_state(), self.CUR, TODAY, domain="alchemy")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_DOMAIN")
        self.assertIn("algebra, trigonometry, astrophysics", caught.exception.fix)
        with self.assertRaises(EttaError):
            session.next_up(make_state(), self.CUR, TODAY, domain="alchemy")


class Milestone(unittest.TestCase):

    def state(self, n_completed, last=None, seeded=0):
        ids, concepts = flat(n_completed + seeded + 1)
        rows = {cid: done() for cid in ids[:n_completed]}
        rows.update({cid: {"mastery": 0.85, "seeded": True} for cid in ids[n_completed:-1]})
        state = make_state(rows)
        if last is not None:
            state["milestones"] = {"last": last, "count": 1}
        return state, FakeCurriculum(concepts)

    def test_due_with_enough_completed_concepts_and_none_taken(self):
        state, cur = self.state(C.MILESTONE_MIN_COMPLETED)
        self.assertEqual(session.milestone(state, cur, TODAY),
                         {"due": True, "last": None, "completed": C.MILESTONE_MIN_COMPLETED,
                          "needed": C.MILESTONE_MIN_COMPLETED, "next_on": None})
        self.assertEqual(session.build(state, cur, TODAY)["milestone"],
                         {"due": True, "last": None, "est_minutes": MILESTONE_MINUTES, "counted": True})

    def test_placed_concepts_do_not_count(self):
        state, cur = self.state(C.MILESTONE_MIN_COMPLETED - 1, seeded=5)
        self.assertFalse(session.milestone(state, cur, TODAY)["due"])
        self.assertNotIn("milestone", session.build(state, cur, TODAY))

    def test_once_a_month(self):
        recent = days_ago(C.MILESTONE_EVERY_DAYS - 1)
        state, cur = self.state(C.MILESTONE_MIN_COMPLETED, last=recent)
        info = session.milestone(state, cur, TODAY)
        self.assertEqual((info["due"], info["last"], info["next_on"]), (False, recent, days_ago(-1)))
        state, cur = self.state(C.MILESTONE_MIN_COMPLETED, last=days_ago(C.MILESTONE_EVERY_DAYS))
        self.assertTrue(session.milestone(state, cur, TODAY)["due"])
        self.assertEqual(session.build(state, cur, TODAY)["milestone"],
                         {"due": True, "last": days_ago(C.MILESTONE_EVERY_DAYS),
                          "est_minutes": MILESTONE_MINUTES, "counted": True})


class MilestoneMinutes(unittest.TestCase):
    """The monthly milestone is priced in the plan's minutes when it is due: counted when the
    whole stays within goal + NEW_MINUTES, with nothing in the queue giving way for it;
    otherwise not counted (it can be taken as an extra, and it stays due)."""

    def state(self, goal, rows=None, n_new=2):
        ids, concepts = flat(C.MILESTONE_MIN_COMPLETED)
        new_ids, new_concepts = flat(n_new, "trig", "trigonometry")
        state = make_state(dict({cid: done() for cid in ids}, **(rows or {})), goal=goal)
        return state, FakeCurriculum(concepts + new_concepts), new_ids

    def test_the_minutes_cover_every_concept_the_sheet_asks_about(self):
        self.assertEqual(MILESTONE_MINUTES, C.MILESTONE_MINUTES_PER_CONCEPT
                         * min(C.MILESTONE_MIN_COMPLETED, C.MILESTONE_MAX_CONCEPTS))

    def test_counted_when_it_fits(self):
        state, cur, new_ids = self.state(goal=30)
        plan = session.build(state, cur, TODAY)
        self.assertEqual(kinds(plan), [(new_ids[0], "new")])
        self.assertEqual(plan["milestone"], {"due": True, "last": None, "est_minutes": MILESTONE_MINUTES,
                                             "counted": True})
        self.assertEqual(plan["estimated_minutes"], C.NEW_MINUTES + MILESTONE_MINUTES)
        self.assertEqual(plan["over_goal_by"], C.NEW_MINUTES + MILESTONE_MINUTES - 30)

    def test_not_counted_and_nothing_gives_way_when_it_does_not_fit(self):
        state, cur, new_ids = self.state(goal=15)
        plan = session.build(state, cur, TODAY)
        self.assertEqual(kinds(plan), [(new_ids[0], "new")])
        self.assertEqual(plan["milestone"], {"due": True, "last": None, "est_minutes": MILESTONE_MINUTES,
                                             "counted": False})
        self.assertEqual(plan["estimated_minutes"], C.NEW_MINUTES)

    def test_a_plan_with_only_the_milestone_still_has_something_to_do(self):
        state, cur, _ = self.state(goal=30, n_new=0)
        plan = session.build(state, cur, TODAY)
        self.assertEqual(plan["queue"], [])
        self.assertIs(plan["milestone"]["counted"], True)
        self.assertEqual((plan["mode"], plan["estimated_minutes"]), ("maintenance", MILESTONE_MINUTES))

    def test_never_over_the_limit_and_the_queue_is_the_plan_s_own(self):
        for goal in C.GOAL_CHOICES:
            for n_due in (0, 2, 5, 9):
                rows = {"alg_%03d" % (i + 1): done(due_in=0) for i in range(n_due)}
                state, cur, _ = self.state(goal=goal, rows=rows, n_new=4)
                plan = session.build(state, cur, TODAY)
                label = "goal %d, %d due" % (goal, n_due)
                self.assertLessEqual(plan["estimated_minutes"], goal + C.NEW_MINUTES, label)
                counted = plan["milestone"]["counted"]
                self.assertEqual(plan["estimated_minutes"],
                                 sum(item["est_minutes"] for item in plan["queue"])
                                 + (MILESTONE_MINUTES if counted else 0), label)
                state["milestones"] = {"last": TODAY.isoformat(), "count": 1}
                self.assertEqual(plan["queue"], session.build(state, cur, TODAY)["queue"], label)


class CountsNextUpForecast(unittest.TestCase):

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

    def test_forecast(self):
        ids = ["alg_%03d" % (i + 1) for i in range(12)]
        cur = FakeCurriculum([(cid, "algebra", []) for cid in ids])
        concepts = {cid: done(due_in=-2) for cid in ids[:6]}           # six overdue: counted on day 0
        concepts["alg_007"] = done(due_in=0)                           # due today: day 0
        concepts["alg_008"] = done(due_in=1)
        concepts["alg_009"] = done(due_in=3)
        concepts["alg_010"] = done(due_in=3)
        concepts["alg_011"] = done(due_in=50, last_correct=days_ago(55))  # its date is trusted
        concepts["alg_012"] = {"mastery": 0.85, "seeded": True, "due": days_ago(-2)}  # never queued
        state = make_state(concepts)

        days = session.forecast(state, cur, TODAY, days=7)
        self.assertEqual([d["date"] for d in days], [days_ago(-n) for n in range(7)])
        self.assertEqual([d["due"] for d in days], [7, 1, 0, 2, 0, 0, 0])
        self.assertEqual(days[0]["ids"], ids[:5])
        self.assertEqual(days[3]["ids"], ["alg_009", "alg_010"])

        self.assertEqual(len(session.forecast(state, cur, TODAY)), 14)
        self.assertEqual(sum(d["due"] for d in session.forecast(state, cur, TODAY, days=2)), 8)

    def test_forecast_day_zero_matches_the_plan(self):
        cur, concepts = pool(4)
        state = make_state(concepts)
        self.assertEqual(session.forecast(state, cur, TODAY, days=1)[0]["due"],
                         session.build(state, cur, TODAY)["n_due_total"])


class Struggling(unittest.TestCase):

    def flag(self, **row):
        state = make_state({"alg_002": row})
        return session.struggling(state, CHAIN, "alg_002", TODAY)["flag"]

    def test_flag_rests_on_evidence_not_on_quiz_count(self):
        enough = [0] * C.STRUGGLE_MIN_ANSWERS
        self.assertTrue(self.flag(attempts=1, window=enough, mastery=0.0, streak=0))
        self.assertFalse(self.flag(attempts=5, window=enough[1:], mastery=0.0, streak=0))
        self.assertFalse(self.flag(attempts=1, window=enough, mastery=C.STRUGGLE_MAX_MASTERY, streak=0))
        self.assertFalse(self.flag(attempts=1, window=enough, mastery=0.0, streak=1))
        self.assertFalse(session.struggling(make_state(), CHAIN, "alg_002", TODAY)["flag"])

    def test_a_first_quiz_that_goes_badly_flags_at_once(self):
        window = [0] * 8 + [3, 2]          # 1 of 10 right
        self.assertTrue(self.flag(attempts=1, window=window, mastery=0.1, streak=0))

    def test_detour_lists_unverified_then_weak_prerequisites(self):
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", []),
            ("alg_004", "algebra", []), ("alg_005", "algebra", []), ("alg_007", "algebra", []),
            ("alg_006", "algebra", ["alg_001", "alg_002", "alg_003", "alg_007", "alg_004", "alg_005"]),
        ])
        state = make_state({
            "alg_001": done(mastery=0.5),
            "alg_002": done(mastery=0.95),
            "alg_003": {"mastery": 0.85, "seeded": True},
            "alg_007": done(mastery=0.79995),            # rounds to the gate: not weak
            "alg_004": done(mastery=0.79),
            "alg_005": done(mastery=0.1),
            "alg_006": {"attempts": 4, "mastery": 0.2, "streak": 0, "window": [0] * 8},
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


class Resume(unittest.TestCase):

    CUR = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
                          ("alg_003", "algebra", []), ("alg_004", "algebra", [])])

    def test_nothing_to_resume(self):
        self.assertIsNone(session.resume(make_state(), self.CUR, TODAY))
        state = make_state({"alg_001": done(), "alg_003": {"mastery": 0.85, "seeded": True}})
        self.assertIsNone(session.resume(state, self.CUR, TODAY))

    def test_a_pending_quiz_comes_first(self):
        state = make_state({"alg_003": {"lesson_done": days_ago(0)}})
        waiting = {"pending": True, "quiz_id": "q1", "kind": "standard", "phase": "awaiting_answers",
                   "concept": {"id": "alg_001", "title": "Title of alg_001"}}
        self.assertEqual(session.resume(state, self.CUR, TODAY, pending=waiting),
                         {"id": "alg_001", "title": "Title of alg_001", "step": "finish_quiz",
                          "quiz_id": "q1",
                          "reason": "a quiz was started and is waiting for answers"})
        answered = dict(waiting, phase="awaiting_judgement")
        self.assertEqual(session.resume(state, self.CUR, TODAY, pending=answered)["step"], "grade_quiz")
        # the raw pending file has the concept as a bare id
        raw = {"quiz_id": "q2", "kind": "review", "concept": "alg_004", "title": "Title of alg_004",
               "answers": {"1": "x"}}
        self.assertEqual(session.resume(state, self.CUR, TODAY, pending=raw)["step"], "grade_quiz")
        placement = {"pending": True, "quiz_id": "q3", "kind": "placement", "concept": None}
        got = session.resume(state, self.CUR, TODAY, pending=placement)
        self.assertEqual((got["id"], got["title"], got["step"]), (None, "Placement check", "finish_quiz"))

    def test_no_quiz_pending_falls_through(self):
        state = make_state({"alg_003": {"lesson_done": days_ago(0)}})
        for pending in (None, {"pending": False}, {"pending": False, "expired": "q1"},
                        {"quiz_id": None, "closed": {"quiz_id": "q1"}}):
            self.assertEqual(session.resume(state, self.CUR, TODAY, pending=pending)["id"], "alg_003")

    def test_the_most_recent_lesson_without_a_quiz(self):
        state = make_state({"alg_003": {"lesson_started": days_ago(3)},
                            "alg_004": {"lesson_started": days_ago(1)},
                            "alg_001": done(mastery=0.6, last_attempt=days_ago(0))})
        self.assertEqual(session.resume(state, self.CUR, TODAY),
                         {"id": "alg_004", "title": "Title of alg_004", "step": "finish_lesson",
                          "reason": "lesson started yesterday, not finished"})
        state["concepts"]["alg_003"]["lesson_done"] = days_ago(1)
        self.assertEqual(session.resume(state, self.CUR, TODAY),
                         {"id": "alg_003", "title": "Title of alg_003", "step": "take_quiz",
                          "reason": "lesson finished yesterday; the quiz is next"})

    def test_a_begun_lesson_is_offered_even_when_its_prerequisite_slipped(self):
        # A begun lesson never locks (2.3), so the learner can pick it up again.
        state = make_state({"alg_001": done(mastery=0.5), "alg_002": {"lesson_started": days_ago(0)}})
        got = session.resume(state, self.CUR, TODAY)
        self.assertEqual((got["id"], got["step"]), ("alg_002", "finish_lesson"))

    def test_the_most_recently_quizzed_unfinished_concept(self):
        state = make_state({"alg_001": done(mastery=0.725, last_attempt=days_ago(2)),
                            "alg_003": done(mastery=0.6, last_attempt=days_ago(0), due_in=1),
                            "alg_004": done(mastery=0.9, last_attempt=days_ago(0))})
        self.assertEqual(session.resume(state, self.CUR, TODAY), {
            "id": "alg_003", "title": "Title of alg_003", "step": "retry",
            "reason": "not completed yet (mastery 60%, last quiz today); "
                      "a short retry is still available today"})
        state["concepts"]["alg_003"]["recent"] = [
            {"date": days_ago(0), "kind": "retry", "percent": 50}]
        self.assertEqual(session.resume(state, self.CUR, TODAY), {
            "id": "alg_003", "title": "Title of alg_003", "step": "review",
            "reason": "not completed yet (mastery 60%, last quiz today); "
                      "today's retry is used, so the review comes back tomorrow"})

    def test_a_retry_is_offered_only_on_the_day_of_the_quiz(self):
        # On a later day the step is the plan's review, not a retry.
        state = make_state({"alg_003": done(mastery=0.6, last_attempt=days_ago(2), due_in=0)})
        self.assertEqual(session.resume(state, self.CUR, TODAY), {
            "id": "alg_003", "title": "Title of alg_003", "step": "review",
            "reason": "not completed yet (mastery 60%, last quiz on 2026-12-18); its review is due"})
        state["concepts"]["alg_003"]["due"] = days_ago(-3)
        self.assertEqual(session.resume(state, self.CUR, TODAY)["step"], "review")


class Retries(unittest.TestCase):

    def test_retries_today_counts_retry_quizzes_on_this_local_day(self):
        recent = [{"date": days_ago(0), "kind": "retry", "percent": 75},
                  {"date": days_ago(0), "kind": "standard", "percent": 70},
                  {"date": days_ago(1), "kind": "retry", "percent": 60}]
        state = make_state({"alg_001": done(mastery=0.7, recent=recent)})
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), 1)
        self.assertEqual(session.retries_today(state, "alg_001", days_ago(1)), 1)
        self.assertEqual(session.retries_today(state, "alg_002", TODAY), 0)

    def test_retry_available(self):
        recent = [{"date": days_ago(0), "kind": "retry", "percent": 75}]
        state = make_state({"alg_001": done(mastery=0.7),
                            "alg_002": done(mastery=0.7, recent=recent),
                            "alg_003": done(mastery=0.9)})
        self.assertTrue(session.retry_available(state, CHAIN, "alg_001", TODAY))
        self.assertEqual(C.RETRIES_OFFERED_PER_DAY, 1)
        self.assertFalse(session.retry_available(state, CHAIN, "alg_002", TODAY))
        self.assertTrue(session.retry_available(state, CHAIN, "alg_002", days_ago(-1)))
        self.assertFalse(session.retry_available(state, CHAIN, "alg_003", TODAY))   # completed
        self.assertFalse(session.retry_available(make_state(), CHAIN, "alg_001", TODAY))

    def test_the_retries_field_counts_even_when_recent_has_moved_on(self):
        today = TODAY.isoformat()
        state = make_state({"alg_001": done(mastery=0.7, recent=[], retries={"date": today, "n": 1})})
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), 1)
        self.assertFalse(session.retry_available(state, CHAIN, "alg_001", TODAY))
        self.assertEqual(session.retries_today(state, "alg_001", days_ago(-1)), 0)
        self.assertEqual(session.count_retry({"date": today, "n": 1}, today), {"date": today, "n": 2})
        self.assertEqual(session.count_retry({"date": days_ago(1), "n": 4}, today), {"date": today, "n": 1})
        self.assertEqual(session.count_retry(None, today), {"date": today, "n": 1})
        self.assertEqual(session.count_retry("junk", today), {"date": today, "n": 1})

    def test_a_row_written_before_recent_existed_still_works(self):
        row = done(mastery=0.7)
        row.pop("recent", None)
        state = make_state({"alg_001": row})
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), 0)
        self.assertEqual(session.learner_row(state, "alg_001")["recent"], [])
        state["concepts"]["alg_001"]["recent"] = None
        self.assertTrue(session.retry_available(state, CHAIN, "alg_001", TODAY))


if __name__ == "__main__":
    unittest.main()
