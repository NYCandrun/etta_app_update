"""session.py: gating, review dates, decay, the plan (SPEC-2 2.2-2.3).

The slot counts below assume the shipped minutes (REVIEW 6, REFRESH 10,
RELEARN 15, NEW 20, QUIZ 10, a mixed sheet 4 a concept for 3 to 4 plain
reviews); the curricula are small fakes built here, never the real one.
"""

import itertools
import copy
import math
from datetime import timedelta
import os
import unittest
from unittest import mock

import _paths
from test_engine_support import TODAY, FakeCurriculum, RankedCurriculum, days_ago, make_state
from ettalib import constants as C
from ettalib import curriculum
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


class FactsOfOneRow(unittest.TestCase):
    """C028: what other modules ask about one concept is a function of its stored row, stated
    once here, so the plan, the brief and the quiz flow cannot each read the row their own
    way. The rows are given as they are stored: a field the record does not hold is missing,
    not filled in."""

    def test_why_a_concept_is_not_held_and_held_itself_are_one_rule(self):
        cases = (({}, session.NOT_STARTED),
                 ({"mastery": 0.85, "seeded": True, "due": days_ago(200)}, None),
                 (done(mastery=C.GATE), None),
                 (done(mastery=0.79995), None),
                 (done(mastery=0.79994), session.UNDER_GATE),
                 (done(mastery=0.5, seeded=True), session.UNDER_GATE),
                 (done(due_in=-C.OVERDUE_GRACE_DAYS), None),
                 (done(due_in=-C.OVERDUE_GRACE_DAYS - 1), session.OVERDUE),
                 (done(mastery=0.5, due_in=-30), session.UNDER_GATE),
                 (done(due=None), None))
        for row, why in cases:
            with self.subTest(row=row):
                self.assertEqual(session.why_not_held(row, TODAY), why)
                self.assertEqual(session.why_not_held(row, TODAY.isoformat()), why, "a date as text is read too")
                held = session.held(make_state({"alg_001": row}), CHAIN, "alg_001", TODAY)
                self.assertIs(held, why is None)

    def test_overdue_days_counts_whole_days_past_the_review_date(self):
        self.assertEqual(session.overdue_days(done(due_in=-9), TODAY), 9)
        self.assertEqual(session.overdue_days(done(due_in=0), TODAY), 0)
        self.assertEqual(session.overdue_days(done(due_in=4), TODAY), 0)
        self.assertEqual(session.overdue_days(done(due=None), TODAY), 0)
        self.assertEqual(session.overdue_days({}, TODAY), 0)

    def test_the_last_quiz_passed_is_read_from_a_row_as_it_is_stored(self):
        day = days_ago(1)
        cases = (({}, False),
                 ({"streak": 2}, True),
                 ({"streak": 2, "recent": None}, True),
                 ({"streak": 2, "recent": ["junk"]}, True),
                 ({"streak": 2, "recent": [{"date": day, "kind": "review", "percent": 100}]}, True),
                 ({"streak": 2, "recent": [{"date": day, "kind": "review", "percent": 79}]}, False),
                 ({"streak": 0, "recent": [{"date": day, "kind": "review", "percent": 100}]}, False),
                 ({"streak": 0, "recent": [{"date": day, "kind": "mixed", "percent": 67, "passed": True}]}, True),
                 ({"streak": 3, "recent": [{"date": day, "kind": "check", "percent": 100, "passed": False}]}, False),
                 # only the newest entry is asked
                 ({"streak": 1, "recent": [{"date": day, "kind": "review", "percent": 100, "passed": True},
                                           {"date": days_ago(2), "kind": "review", "percent": 20, "passed": False}]},
                  True))
        for row, passed in cases:
            with self.subTest(row=row):
                self.assertIs(session.last_quiz_passed(row), passed)

    def test_the_days_count_is_the_counter_or_the_rows_quizzes_whichever_says_more(self):
        today = TODAY.isoformat()
        for kind, field in (("retry", "retries"), (session.TESTOUT_KIND, "testouts")):
            with self.subTest(kind=kind):
                self.assertEqual(session.DAY_COUNTERS[kind], field)
                quiz = {"date": today, "kind": kind, "percent": 50}
                other = {"date": today, "kind": "standard", "percent": 50}
                earlier = {"date": days_ago(1), "kind": kind, "percent": 50}
                self.assertEqual(session.counted_today({}, kind, TODAY), 0)
                self.assertEqual(session.counted_today({"recent": [quiz, other, earlier]}, kind, TODAY), 1)
                self.assertEqual(session.counted_today({field: {"date": today, "n": 2}}, kind, TODAY), 2)
                self.assertEqual(session.counted_today({"recent": [quiz], field: {"date": today, "n": 3}}, kind,
                                                       TODAY), 3)
                self.assertEqual(session.counted_today({"recent": [quiz, quiz], field: {"date": today, "n": 1}},
                                                       kind, TODAY), 2)
                # Another day's counter and another day's quizzes count nothing today.
                self.assertEqual(session.counted_today({"recent": [earlier], field: {"date": days_ago(1), "n": 4}},
                                                       kind, TODAY), 0)
                self.assertEqual(session.counted_today({"recent": [earlier]}, kind, days_ago(1)), 1)
                # A counter that is not one counts nothing, and the day may be given as text.
                for junk in (None, "junk", {"date": today, "n": True}, {"date": today, "n": -2}, {"n": 3}):
                    self.assertEqual(session.counted_today({field: junk}, kind, today), 0, junk)
                self.assertEqual(session.counted_today({"recent": None, field: {"date": today, "n": 1}}, kind,
                                                       today), 1)

    def test_a_counter_is_read_for_its_own_day_only(self):
        today = TODAY.isoformat()
        self.assertEqual(session.counted_on({"date": today, "n": 2}, today), 2)
        self.assertEqual(session.counted_on({"date": days_ago(1), "n": 2}, today), 0)
        for junk in (None, "junk", [], {"date": today}, {"date": today, "n": 0}, {"date": today, "n": "2"},
                     {"date": today, "n": True}):
            self.assertEqual(session.counted_on(junk, today), 0, junk)
        # count_one_more is counted_on plus one, for the retry and the test-out counters alike.
        self.assertEqual(session.count_one_more({"date": today, "n": 2}, today),
                         {"date": today, "n": session.counted_on({"date": today, "n": 2}, today) + 1})

    def test_the_plan_asks_the_same_functions(self):
        today = TODAY.isoformat()
        retry = {"date": today, "kind": "retry", "percent": 75}
        testout = {"date": today, "kind": session.TESTOUT_KIND, "percent": 40, "passed": False}
        row = done(mastery=0.7, recent=[retry, testout], retries={"date": today, "n": 2})
        state = make_state({"alg_001": row})
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), session.counted_today(row, "retry", TODAY))
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), 2)
        with mock.patch.object(session, "counted_today", return_value=7) as asked:
            self.assertEqual(session.retries_today(state, "alg_001", TODAY), 7)
            self.assertEqual(session._View(state, CHAIN, TODAY).testouts_today("alg_001"), 7)
        self.assertEqual([call.args[1] for call in asked.call_args_list], ["retry", session.TESTOUT_KIND])
        with mock.patch.object(session, "_why_not_held", return_value=session.OVERDUE):
            self.assertFalse(session.held(make_state({"alg_001": done()}), CHAIN, "alg_001", TODAY))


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

    def test_a_weekly_learner_with_four_reviews_due_is_not_back_from_a_break(self):
        # At 7 days every one of their sittings was "away", so a mixed sheet of four due was catch-up:
        # half of a weekly learner's sittings held nothing new. A day or two late is the same rhythm.
        for away in (7, 8, 9):
            plan = self.plan(30, 4, last_active=days_ago(away))
            self.assertEqual((plan["mode"], plan["n_review"], plan["n_new"]), ("normal", 3, 1), away)

    def test_time_away_with_a_backlog_switches_to_catch_up(self):
        # four plain reviews: one mixed sheet of 4 x MIXED_MINUTES_PER_CONCEPT = 16 > 30 // 2
        plan = self.plan(30, 4, last_active=days_ago(C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["mode"], plan["days_away"]), ("catch_up", C.CATCHUP_AWAY_DAYS))
        self.assertEqual((plan["n_review"], plan["n_new"]), (4, 0))
        plan = self.plan(30, 4, last_active=days_ago(C.CATCHUP_AWAY_DAYS - 1))
        self.assertEqual((plan["mode"], plan["n_new"]), ("normal", 1))
        # three plain reviews fit in half the goal (3 x 4 = 12): no catch-up after a break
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
        self.assertEqual((short["n_review"], short["n_new"], short["goal_minutes"]), (3, 0, 10))   # one sheet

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
        # In plain days too: with only the name above, any other number of days passed every test.
        self.assertEqual(self.plan(-2, days_ago(3))["n_review"], 5)
        self.assertEqual(self.plan(-1, days_ago(3))["n_review"], 3)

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
            "alg_002": "due since Saturday, December 19",
            "alg_003": "due since Tuesday, December 15",
            "alg_004": "last correct 61 days ago",
            "alg_005": "due today; Title of alg_006 waits for this",
            "alg_007": "due today",
        })

    def test_an_overdue_review_names_the_day_it_fell_due(self):
        # Due on a Saturday, planned on the Monday: the day is named, not a count of days late.
        cur = FakeCurriculum([("alg_001", "algebra", [])])
        saturday, monday = days_ago(1), days_ago(-1)
        plan = session.build(make_state({"alg_001": done(due=saturday)}), cur, monday)
        self.assertEqual(plan["queue"][0]["why"], "due since Saturday, December 19")
        # a date in another year says the year
        plan = session.build(make_state({"alg_001": done(due="2025-12-27")}), cur, TODAY)
        self.assertEqual(plan["queue"][0]["why"], "due since Saturday, December 27, 2025")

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

    def test_the_direct_route_serves_the_target_subject_as_soon_as_a_topic_of_it_is_open(self):
        # 1.22 (the owner's decision): a learner who had reached quantum mechanics and came for it was given
        # the leftovers of calculus first, for they come earlier in the course.
        cur = FakeCurriculum([
            ("alg_001", "algebra", []), ("trig_001", "trigonometry", []), ("trig_002", "trigonometry", []),
            ("astr_001", "astrophysics", []), ("astr_002", "astrophysics", ["trig_001"]),
        ])
        def order(route, rows=None):
            state = make_state(rows or {}, goal=60, target="astrophysics", route=route, new_per_session=5)
            return [item["id"] for item in session.build(state, cur, TODAY)["queue"]]
        self.assertEqual(order("direct"), ["astr_001", "trig_001", "alg_001"])     # then what the target rests on
        self.assertEqual(order("full"), ["alg_001", "trig_001", "trig_002"])
        begun = {"alg_001": {"lesson_started": days_ago(1)}}
        self.assertEqual(order("direct", begun)[:2], ["alg_001", "astr_001"])       # a begun lesson still leads

    # The jump route (1.23, the owner's decision): a learner who does not want to follow the course order goes
    # straight through their subject. A jump used to last one topic: after Coulomb's Law the plan went back to
    # precalculus, and the next topic had to be asked for past its lock again.
    JUMP = FakeCurriculum([
        ("alg_001", "algebra", []), ("trig_001", "trigonometry", ["alg_001"]),
        ("astr_001", "astrophysics", ["trig_001"]), ("astr_002", "astrophysics", ["astr_001"]),
        ("astr_003", "astrophysics", ["trig_001"]), ("astr_004", "astrophysics", ["astr_003"]),
    ])

    def jumping(self, rows=None, target="astrophysics", new_per_session=1, **more):
        return make_state(rows or {}, goal=60, target=target, route="jump", new_per_session=new_per_session, **more)

    def test_the_jump_route_goes_straight_through_the_subject(self):
        def order(rows=None):
            return [item["id"] for item in session.build(self.jumping(rows, new_per_session=2), self.JUMP,
                                                         TODAY)["queue"]]
        self.assertEqual(order(), ["astr_001", "astr_002"])
        passed = done(due_in=5)
        self.assertEqual(order({"astr_001": passed}), ["astr_002", "astr_003"])
        begun = {"astr_001": passed, "alg_001": {"lesson_started": days_ago(1)}}
        self.assertEqual(order(begun), ["alg_001", "astr_002"], "a begun lesson still leads")
        every = dict((cid, passed) for cid in self.JUMP.ids() if cid.startswith("astr"))
        self.assertEqual(order(every), ["alg_001"], "then what the subject rests on, once it is open")

    def test_the_jump_route_goes_on_from_the_topic_the_learner_jumped_to(self):
        rows = {"astr_003": done(due_in=5, lesson_started=days_ago(2), lesson_done=days_ago(2))}
        first = session.build(self.jumping(rows), self.JUMP, TODAY)["queue"][0]
        self.assertEqual(first["id"], "astr_004")
        rows["astr_004"] = done(due_in=6, lesson_started=days_ago(1), lesson_done=days_ago(1))
        first = session.build(self.jumping(rows), self.JUMP, TODAY)["queue"][0]
        self.assertEqual(first["id"], "astr_001", "the ones passed over come after the last")

    def test_the_plan_names_where_a_learner_who_works_ahead_can_go_on(self):
        # 1.23: four testers came for a later subject, had its lesson, and were offered limits the next day.
        def studied(cid, days):
            return done(due_in=5, lesson_started=days_ago(days), lesson_done=days_ago(days))

        def go_on(rows, **more):
            state = make_state(rows, goal=60, new_per_session=1, **more)
            found = session.build(state, self.JUMP, TODAY).get("go_on")
            self.assertEqual(found, session.go_on(state, self.JUMP, TODAY))
            return found
        ahead = {"astr_003": studied("astr_003", 1)}
        self.assertEqual(go_on(ahead), {
            "subject": "astrophysics", "id": "astr_004", "title": "Title of astr_004",
            "say": "That is the course order. To go on in Astrophysics instead, Title of astr_004 is next there."})
        self.assertEqual(go_on(dict(ahead, astr_001=studied("astr_001", 3), astr_002=studied("astr_002", 0)))["say"],
                         "That is the course order. To go on in Astrophysics instead, Title of astr_004 is next "
                         "there.", "from the lesson begun last, past those already studied")
        self.assertIn("astr_002 is next there; it rests on", go_on({"astr_001": {
            "attempts": 1, "mastery": 0.4, "lesson_started": days_ago(1), "due": days_ago(-1)}})["say"])
        self.assertIsNone(go_on({}), "nothing begun")
        self.assertIsNone(go_on({"alg_001": studied("alg_001", 1)}), "in course order")
        self.assertIsNone(go_on(dict(ahead, alg_001=studied("alg_001", 0))), "back in course order since")
        self.assertIsNone(go_on(ahead, target="astrophysics", route="jump"), "the route goes on by itself")
        every = {cid: studied(cid, 1) for cid in self.JUMP.ids() if cid.startswith("astr")}
        self.assertIsNone(go_on(every), "nothing left there")
        asked = session.build(make_state(ahead, goal=60), self.JUMP, TODAY, domain="algebra")
        self.assertNotIn("go_on", asked)
        both = session.build(make_state(ahead, goal=60, new_per_session=2), self.JUMP, TODAY)
        self.assertEqual([item["id"] for item in both["queue"]], ["alg_001", "astr_004"])
        self.assertNotIn("go_on", both, "the plan has it already")

    def test_a_topic_taken_ahead_says_what_it_rests_on_and_needs_no_check(self):
        placed = {"alg_001": {"mastery": C.SEED_MASTERY, "seeded": True},
                  "trig_001": {"mastery": C.SEED_MASTERY, "seeded": True}}
        plan = session.build(self.jumping(), self.JUMP, TODAY)
        self.assertEqual(plan["queue"][0]["why"],
                         "next in Astrophysics; it rests on Title of trig_001, not held yet")
        ready = session.build(self.jumping(placed), self.JUMP, TODAY)
        self.assertEqual([(item["id"], item["kind"], item["why"]) for item in ready["queue"]],
                         [("astr_001", "new", "next in Astrophysics")])

    def test_the_jump_lifts_the_lock_in_the_target_subject_only(self):
        state = self.jumping()
        statuses = session.statuses(state, self.JUMP, TODAY)
        self.assertEqual([statuses[cid]["status"] for cid in self.JUMP.ids()],
                         ["available", "locked", "available", "available", "available", "available"])
        self.assertNotIn("domain_blocked", session.build(state, self.JUMP, TODAY, domain="astrophysics"))
        self.assertEqual(session.build(state, self.JUMP, TODAY, domain="trigonometry")["domain_blocked"]["id"],
                         "trig_001")
        # without a subject to go through there is nothing to jump to
        for target in (None, "become an astronaut"):
            plan = session.build(self.jumping(target=target), self.JUMP, TODAY)
            self.assertEqual([item["id"] for item in plan["queue"]], ["alg_001"])

    def test_reviews_still_come_first_on_the_jump_route(self):
        plan = session.build(self.jumping({"astr_001": done(due_in=0)}), self.JUMP, TODAY)
        self.assertEqual(kinds(plan), [("astr_001", "review"), ("astr_002", "new")])

    def test_a_topic_passed_and_not_complete_does_not_hold_the_next_one_back(self):
        short = done(mastery=0.73, due_in=1, interval=1,
                     recent=[{"date": TODAY.isoformat(), "kind": "standard", "percent": 80}])
        plan = session.build(self.jumping({"astr_001": short}), self.JUMP, TODAY)
        self.assertEqual(kinds(plan), [("astr_002", "new")])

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
                                        "minutes_today", "mode", "n_due_total", "n_new", "n_review",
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
        # alg_004 also rests on unchecked alg_001 but today's one check is for alg_003, so it
        # waits a day and alg_005, which needs no check, takes its slot.
        self.assertEqual(kinds(plan), [("alg_001", "check"), ("alg_003", "new"), ("alg_005", "new")])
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
        checked = dict(done(due_in=20), seeded=True, checked_on=TODAY.isoformat())
        plan = session.build(make_state(self.placed(alg_002=checked), goal=60), self.TREE, TODAY)
        self.assertEqual(kinds(plan), [("alg_003", "new"), ("alg_005", "new")])
        yesterday = dict(checked, checked_on=days_ago(1))
        plan = session.build(make_state(self.placed(alg_002=yesterday), goal=60), self.TREE, TODAY)
        self.assertEqual(kinds(plan)[:2], [("alg_003", "new"), ("alg_001", "check")])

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
            self.assertEqual(items[cid]["why"], "due today; last quiz was under the passing score")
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

    def test_work_begun_before_setup_was_finished_is_planned_all_the_same(self):
        # Taught the first topic with neither a placement nor a skip: before 1.20.0 the plan stayed empty.
        state = make_state({"alg_001": done(due_in=0)}, onboarded=False)
        plan = session.build(state, CHAIN, TODAY)
        self.assertEqual((plan["mode"], [(item["kind"], item["id"]) for item in plan["queue"]]),
                         ("normal", [("review", "alg_001"), ("new", "alg_002")]))
        begun = make_state({"alg_001": {"lesson_started": days_ago(1)}}, onboarded=False)
        self.assertEqual([item["kind"] for item in session.build(begun, CHAIN, TODAY)["queue"]], ["continue"])
        mistake = {"date": days_ago(1), "q": "x", "a": "7"}
        missed = make_state({"alg_001": {"mistakes": [mistake]}}, onboarded=False)
        self.assertEqual(session.build(missed, CHAIN, TODAY)["mode"], "first_run",
                         "a test-out that was not passed begins nothing")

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

    CUR = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", []),
                          ("trig_001", "trigonometry", []), ("trig_002", "trigonometry", [])])
    BELOW = 0.7     # under THROTTLE_HELD_MASTERY: a pass this weak is not yet held
    WEAK = ("alg_001", "alg_002", "alg_003")

    def state(self, mastery=BELOW, failed=False, interval=1, **settings):
        # C091: three concepts quizzed yesterday, back tomorrow: each brings a review to every
        # sitting (two were enough while a sitting was counted as 7 / days_per_week days of them)
        more = {"streak": 0, "recent": [{"date": days_ago(1), "kind": "review", "percent": 50}]} if failed else {}
        rows = {cid: done(mastery=mastery, interval=interval, due_in=1, **more) for cid in self.WEAK}
        return make_state(rows, goal=30, **settings)

    def test_the_threshold_sits_between_the_gate_band_and_expert(self):
        self.assertLess(C.BAND_MID, C.THROTTLE_HELD_MASTERY)
        self.assertLess(C.THROTTLE_HELD_MASTERY, C.EXPERT_MASTERY)

    def test_a_shaky_load_stops_new_material(self):
        # C091: 3 concepts x REVIEW_MINUTES, each back at every sitting: 18 > 15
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
        # C091: this pinned the old count, in which concepts back daily weighed 7 / days_per_week
        # times as much for a learner with fewer study days. What more study days spread is a
        # concept that comes back less often than the learner sits: back every 3 days it is due
        # at a third of a daily learner's sittings (3 x 6 / 3 = 6 minutes), and at every sitting
        # of a learner who studies twice a week (18 > 15).
        plan = session.build(self.state(interval=3, days_per_week=7), self.CUR, TODAY)
        self.assertNotIn("consolidate", plan)
        self.assertEqual(kinds(plan), [("trig_001", "new")])
        self.assertTrue(session.build(self.state(interval=3, days_per_week=2), self.CUR, TODAY)["consolidate"])

    def test_a_concept_back_daily_counts_once_a_sitting_whatever_the_study_days(self):
        # C091: a concept is reviewed once a sitting however many days lie between sittings, so
        # two plain reviews (12 minutes) and one refresh (10) stay under half of 30 on any
        # schedule; they used to count 7 / days_per_week times over (21 and 17.5 at four days).
        for days in range(C.DAYS_PER_WEEK_RANGE[0], C.DAYS_PER_WEEK_RANGE[1] + 1):
            two = self.state(days_per_week=days)
            del two["concepts"]["alg_003"]
            one = self.state(failed=True, days_per_week=days)
            del one["concepts"]["alg_002"], one["concepts"]["alg_003"]
            for state in (two, one):
                plan = session.build(state, self.CUR, TODAY)
                self.assertNotIn("consolidate", plan, days)
                self.assertEqual(plan["n_new"], 1, days)
            # and three plain reviews are over half on every schedule alike
            self.assertTrue(session.build(self.state(days_per_week=days), self.CUR, TODAY)["consolidate"], days)

    def test_the_load_is_the_share_of_sittings_each_weak_concept_is_due_at(self):
        # C091: review minutes x min(1, days between sittings / interval), summed
        def load(interval, days):
            state = self.state(interval=interval, days_per_week=days)
            return session._View(state, self.CUR, TODAY).shaky_load()
        self.assertAlmostEqual(load(1, 7), 3 * C.REVIEW_MINUTES)
        self.assertAlmostEqual(load(1, 4), 3 * C.REVIEW_MINUTES)
        self.assertAlmostEqual(load(1, 1), 3 * C.REVIEW_MINUTES)
        self.assertAlmostEqual(load(6, 7), 3 * C.REVIEW_MINUTES / 6.0)
        self.assertAlmostEqual(load(6, 4), 3 * C.REVIEW_MINUTES * (7 / 4.0) / 6.0)
        self.assertAlmostEqual(load(6, 1), 3 * C.REVIEW_MINUTES)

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
        for cid in self.WEAK:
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
                         + [("trig_001", "trigonometry", []), ("trig_002", "trigonometry", ["alg_004"])])
    PASSING = [{"date": days_ago(1), "kind": "review", "percent": 100},
               {"date": days_ago(2), "kind": "mixed", "percent": 67, "passed": True}]

    def weak(self, due_in=1, lesson_days=C.WEEKLY_NEW_AFTER_DAYS, recent=None):
        # passed last time but under THROTTLE_HELD_MASTERY, back daily: it loads the throttle
        return done(mastery=0.7, interval=1, due_in=due_in, lesson_done=days_ago(lesson_days),
                    recent=list(self.PASSING if recent is None else recent))

    def state(self, n_weak=3, goal=30, **row_args):
        # C091: three weak concepts by default (two plain reviews, 12 minutes, no longer hold
        # anything back at 30 minutes), so the next concept in order is alg_004
        rows = {"alg_%03d" % (n + 1): self.weak(**row_args) for n in range(n_weak)}
        return make_state(rows, goal=goal, last_active=days_ago(1))

    def test_it_fires_after_seven_days_with_nothing_new(self):
        plan = session.build(self.state(), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertEqual(plan["weekly_new"], "alg_004")              # the next concept in order
        self.assertEqual(kinds(plan), [("alg_004", "new")])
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
            state["concepts"]["alg_003"] = self.weak(recent=[])
            state["concepts"]["alg_001"]["recent"] = recent
            return "weekly_new" in session.build(state, self.CUR, TODAY)
        self.assertGreaterEqual(2 / 3.0, C.WEEKLY_NEW_PASS_SHARE)
        self.assertTrue(at(2, 1))                       # 67%
        self.assertLess(1 / 2.0, C.WEEKLY_NEW_PASS_SHARE)
        self.assertFalse(at(1, 1))                      # 50%, and only two quizzes

    def test_not_with_fewer_than_three_quizzes(self):
        old = [{"date": days_ago(1), "kind": "review", "percent": 100},
               {"date": days_ago(C.WEEKLY_NEW_AFTER_DAYS + 1), "kind": "review", "percent": 100}]
        state = self.state(recent=old)
        state["concepts"]["alg_003"]["recent"] = []     # C091: the third weak concept brings no quiz
        plan = session.build(state, self.CUR, TODAY)                           # two in the last week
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
        state["concepts"]["alg_003"]["recent"] = []     # C091: the third weak concept brings no quiz
        self.assertTrue(session.build(state, self.CUR, TODAY)["consolidate"])
        self.assertNotIn("weekly_new", session.build(state, self.CUR, TODAY))
        self.quiz_today(state, "alg_001", 100)          # a third pass, but today
        plan = session.build(state, self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertNotIn("weekly_new", plan, "the start of the day said nothing new")
        self.assertEqual(session.build(state, self.CUR, days_ago(-1)).get("weekly_new"), "alg_004",
                         "tomorrow today's quiz counts")

    def test_a_quiz_today_does_not_switch_the_rule_off(self):
        state = self.state()
        self.assertEqual(session.build(state, self.CUR, TODAY)["weekly_new"], "alg_004")
        self.quiz_today(state, "alg_001", 100)
        self.quiz_today(state, "alg_002", 100)
        self.assertEqual(session.build(state, self.CUR, TODAY)["weekly_new"], "alg_004")

    def test_a_quiz_that_pushes_an_older_one_out_of_recent_changes_nothing_today(self):
        # At the start of the day: 3 of 5 passing (60%), so nothing new.
        state = self.state(n_weak=3)
        state["concepts"]["alg_003"]["recent"] = []     # C091: the third weak concept brings no quiz
        self.assertTrue(session.build(state, self.CUR, TODAY)["consolidate"])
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

    def test_a_failed_check_is_followed_by_its_lesson_not_a_retry(self):
        # A check has no retry: the placed concept it showed was never learned needs its
        # first lesson, which the plan shows as a relearn marked after_check.
        checked = done(mastery=0.6, due_in=1, streak=0, attempts=1, seeded=True,
                       last_attempt=days_ago(0), recent=[{"date": days_ago(0), "kind": "check", "percent": 67}])
        state = make_state({"alg_001": checked})
        self.assertTrue(session.failed_check(checked))
        item = session.next_up(state, CHAIN, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"], item["on"]), ("alg_001", "relearn", days_ago(-1)))
        self.assertTrue(item["after_check"])
        self.assertEqual(session.build(state, CHAIN, days_ago(-1))["queue"][0]["kind"], "relearn")

    def checked(self, percent, mastery, passed=None, **more):
        """A placed concept whose check was recorded today."""
        entry = {"date": days_ago(0), "kind": "check", "percent": percent}
        if passed is not None:
            entry["passed"] = passed
        return done(mastery=mastery, due_in=1, streak=0, attempts=1, seeded=True, interval=1,
                    last_attempt=days_ago(0), recent=[entry], **more)

    def test_a_failed_check_of_a_concept_already_taught_is_not_followed_by_a_retry(self):
        # C382: the lesson had been given before the check failed, so this is not the "never
        # taught" case, but a check that did not hold up still has no retry.
        row = self.checked(0, 0.0, passed=False, lesson_done=days_ago(3), window=[0] * 6)
        state = make_state({"alg_001": row})
        self.assertFalse(session.failed_check(row))
        item = session.next_up(state, CHAIN, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"], item["on"]), ("alg_001", "relearn", days_ago(-1)))
        self.assertNotIn("after_check", item)

    def test_a_check_one_answer_short_is_followed_by_the_retry_that_settles_it(self):
        # C087: five counted answers, all right (one was set aside as a repeat): mastery is
        # capped under the gate for want of a sixth answer. That is not a failed check.
        row = self.checked(100, C.MIN_EVIDENCE_CAP, passed=True, window=[1] * 5)
        state = make_state({"alg_001": row})
        self.assertTrue(session.check_short(row))
        self.assertFalse(session.failed_check(row))
        item = session.next_up(state, CHAIN, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"]), ("alg_001", "retry"))
        tomorrow = session.build(state, CHAIN, days_ago(-1))["queue"][0]
        self.assertEqual((tomorrow["id"], tomorrow["kind"], tomorrow["refresh"]), ("alg_001", "review", False))
        self.assertNotIn("after_check", tomorrow)
        # a check that was not passed, or that has its six answers, is not "short"
        self.assertFalse(session.check_short(self.checked(67, 0.6, passed=False, window=[1, 1, 1, 1, 0, 0])))
        self.assertFalse(session.check_short(self.checked(60, 0.6, passed=False, window=[1, 1, 1, 0, 0])))
        self.assertTrue(session.failed_check(self.checked(60, 0.6, passed=False, window=[1, 1, 1, 0, 0])))
        self.assertFalse(session.check_short(self.checked(83, 0.83, passed=True, window=[1] * 5 + [0])))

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
        # each day names its concepts beside their ids, in the same order
        self.assertEqual(sorted(days[0]), ["date", "due", "ids", "titles"])
        for day in days:
            self.assertEqual(day["titles"], ["Title of " + cid for cid in day["ids"]], day["date"])
        self.assertEqual((days[2]["ids"], days[2]["titles"]), ([], []))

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

    def test_a_plateau_is_reported_with_its_reason(self):
        # C092: a learner who sat between 30% and 80% on one concept for dozens of quizzes got
        # the same review every sitting and nothing in the engine's replies marked it. Advice
        # only: the plan does not change.
        def struggle(**row):
            return session.struggling(make_state({"alg_001": done(mastery=0.9), "alg_002": row}),
                                      CHAIN, "alg_002", TODAY)
        mixed = [1, 0, 1, 1, 0, 1, 1, 0, 1, 1]
        stuck = dict(attempts=C.PLATEAU_MIN_QUIZZES, window=mixed, mastery=0.7, streak=1)
        self.assertEqual((C.PLATEAU_MIN_QUIZZES, C.PLATEAU_MIN_ANSWERS), (6, 10))
        self.assertEqual(struggle(**stuck), {"flag": True, "reason": "plateau", "quizzes": 6, "detour": []})
        self.assertEqual(list(struggle(**stuck)), ["flag", "reason", "quizzes", "detour"])
        # not yet: fewer quizzes, or fewer answers on record
        self.assertEqual(struggle(**dict(stuck, attempts=5)), {"flag": False, "detour": []})
        self.assertEqual(struggle(**dict(stuck, window=mixed[1:])), {"flag": False, "detour": []})
        # not a plateau: at the gate
        self.assertFalse(struggle(**dict(stuck, mastery=C.GATE))["flag"])
        # mastery under 0.3 with the last quiz missed stays the first reason, as before
        low = struggle(**dict(stuck, mastery=0.2, streak=0))
        self.assertEqual(low, {"flag": True, "detour": []})
        # the detour is the same list
        weak = session.struggling(make_state({"alg_001": done(mastery=0.5), "alg_002": stuck}),
                                  CHAIN, "alg_002", TODAY)
        self.assertEqual((weak["reason"], [step["id"] for step in weak["detour"]]), ("plateau", ["alg_001"]))

    def test_a_completed_concept_that_keeps_slipping_is_a_plateau_too(self):
        # A concept that reached 80% once was never called stuck again, however often it was missed since.
        def struggle(*recent, **row):
            quizzes = [{"date": days_ago(day), "kind": kind, "percent": 100 if ok else 40, "passed": ok}
                       for day, kind, ok in recent]
            slipped = dict(attempts=8, window=[1, 0, 1, 1, 0, 1, 1, 0, 1, 1], mastery=0.7, streak=1,
                           completed_on=days_ago(60), recent=quizzes)
            state = make_state({"alg_001": done(mastery=0.9), "alg_002": dict(slipped, **row)})
            return session.struggling(state, CHAIN, "alg_002", TODAY)
        stuck = {"flag": True, "reason": "plateau", "quizzes": 8, "detour": []}
        self.assertEqual(struggle((0, "review", False), (1, "review", True), (3, "review", False)), stuck)
        self.assertEqual(struggle((0, "review", False), (2, "retry", False), (2, "review", False)), stuck)
        # one bad day is not a plateau, though its review and its retry were both missed
        self.assertFalse(struggle((0, "retry", False), (0, "review", False), (6, "review", True))["flag"])
        self.assertFalse(struggle((1, "review", True), (2, "retry", False), (2, "review", False))["flag"])
        # nor is a slip on a milestone sheet, which holds one or two questions on the concept
        self.assertFalse(struggle((0, "review", False), (1, "review", True), (3, "milestone", False))["flag"])
        # Passing again after one slip is the ordinary way back to 80%, not a plateau.
        self.assertFalse(struggle((0, "review", True), (1, "review", True), (2, "review", True))["flag"])
        # back at 80%, or never complete and with few quizzes: not one either
        missed = (0, "review", False), (1, "review", False), (2, "review", False)
        self.assertFalse(struggle(*missed, mastery=C.GATE)["flag"])
        self.assertFalse(struggle(*missed, attempts=5, completed_on=None)["flag"])
        # A first quiz that was missed came before the concept was complete, and is no slip.
        self.assertFalse(struggle((0, "review", False), (5, "review", True), (6, "standard", False),
                                  completed_on=days_ago(5))["flag"])
        # One completed by its first quiz is stuck on the second missed day, not after six quizzes.
        self.assertEqual(struggle(*missed[:2], attempts=3)["reason"], "plateau")

    def test_a_plateau_changes_nothing_in_the_plan(self):
        # C092: the same queue with and without the flag.
        row = done(mastery=0.7, due_in=0, streak=0, attempts=C.PLATEAU_MIN_QUIZZES - 1, window=[1, 0] * 5)
        before = session.build(make_state({"alg_001": done(mastery=0.9), "alg_002": row}), CHAIN, TODAY)
        flagged = make_state({"alg_001": done(mastery=0.9), "alg_002": dict(row, attempts=40)})
        self.assertEqual(session.struggling(flagged, CHAIN, "alg_002", TODAY)["reason"], "plateau")
        self.assertEqual(session.build(flagged, CHAIN, TODAY), before)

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
        answered = dict(waiting, phase="awaiting_judgment")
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

    def test_after_a_failed_check_the_step_is_its_lesson_not_a_retry(self):
        # C382: `quiz record` says a failed check has no retry and the concept comes back as
        # a lesson; the resume line used to offer "a short retry ... today", and the next day
        # called it a review while the plan called it a lesson to teach.
        checked = done(mastery=0.0, due_in=1, streak=0, attempts=1, seeded=True, interval=1, window=[0] * 6,
                       last_attempt=days_ago(0),
                       recent=[{"date": days_ago(0), "kind": "check", "percent": 0, "passed": False}])
        state = make_state({"alg_003": checked})
        self.assertEqual(session.resume(state, self.CUR, TODAY), {
            "id": "alg_003", "title": "Title of alg_003", "step": "review",
            "reason": "not completed yet (mastery 0%, last quiz today); placed, but its check showed it "
                      "was never learned, so its lesson comes tomorrow"})
        tomorrow = days_ago(-1)
        self.assertEqual(session.resume(state, self.CUR, tomorrow)["reason"],
                         "not completed yet (mastery 0%, last quiz yesterday); placed, but its check showed "
                         "it was never learned, so its lesson is next")
        plan = session.build(state, self.CUR, tomorrow)
        self.assertEqual((plan["queue"][0]["kind"], plan["queue"][0]["after_check"]), ("relearn", True))
        # the lesson had already been given: still no retry after a check
        state["concepts"]["alg_003"]["lesson_done"] = days_ago(2)
        self.assertEqual(session.resume(state, self.CUR, TODAY), {
            "id": "alg_003", "title": "Title of alg_003", "step": "review",
            "reason": "not completed yet (mastery 0%, last quiz today); a check has no retry, so the "
                      "review comes back tomorrow"})

    def test_mastery_under_the_gate_never_shows_as_the_gate(self):
        # 0.7955 rounds to 80%, but the concept is not complete: it shows as 79%.
        state = make_state({"alg_003": done(mastery=0.7955, last_attempt=days_ago(1), due_in=0)})
        self.assertEqual(session.resume(state, self.CUR, TODAY)["reason"],
                         "not completed yet (mastery 79%, last quiz yesterday); its review is due")

    def test_a_due_review_the_plan_leaves_for_later_is_not_offered_for_today(self):
        # `open` named it as the thing to pick up beside a plan that does not hold it.
        rows = {"alg_%03d" % n: done(mastery=0.9, last_attempt=days_ago(8), due_in=-3)
                for n in (1, 2, 4, 5, 6, 7)}
        rows["alg_003"] = done(mastery=0.6, last_attempt=days_ago(1), due_in=0)
        state = make_state(rows, goal=15)
        self.assertNotIn("alg_003", [item["id"] for item in session.build(state, self.CUR, TODAY)["queue"]])
        self.assertEqual(session.resume(state, self.CUR, TODAY)["reason"],
                         "not completed yet (mastery 60%, last quiz yesterday); its review is due, after the "
                         "reviews in today's plan")
        # the same for the lesson of a placed concept that failed its check, here at a 30-minute goal
        check = {"date": days_ago(1), "kind": "check", "percent": 33, "passed": False}
        state = make_state({"alg_001": done(mastery=0.9, last_attempt=days_ago(8), due_in=-3),
                            "alg_003": done(mastery=0.33, last_attempt=days_ago(1), due_in=0, streak=0,
                                            attempts=1, seeded=True, recent=[check])})
        self.assertEqual(kinds(session.build(state, self.CUR, TODAY)),
                         [("alg_001", "review"), ("alg_002", "new")])
        self.assertEqual(session.resume(state, self.CUR, TODAY)["reason"],
                         "not completed yet (mastery 33%, last quiz yesterday); placed, but its check showed "
                         "it was never learned, so its lesson is next, after the reviews in today's plan")

    def test_a_retry_is_offered_only_on_the_day_of_the_quiz(self):
        # On a later day the step is the plan's review, not a retry.
        state = make_state({"alg_003": done(mastery=0.6, last_attempt=days_ago(2), due_in=0)})
        self.assertEqual(session.resume(state, self.CUR, TODAY), {
            "id": "alg_003", "title": "Title of alg_003", "step": "review",
            "reason": "not completed yet (mastery 60%, last quiz on Friday, December 18); its review is due"})
        state["concepts"]["alg_003"]["due"] = days_ago(-3)
        self.assertEqual(session.resume(state, self.CUR, TODAY)["step"], "review")


class SettledMistakes(unittest.TestCase):
    """C352: a recorded mistake is settled once enough passed quizzes on its concept came
    after the day it was last seen."""

    def row(self, *recent):
        return done(recent=[dict({"kind": "review", "percent": 100, "passed": True}, **entry) for entry in recent])

    def test_two_later_passes_settle_it(self):
        mistake = {"date": days_ago(10), "pattern": "sign error"}
        self.assertEqual(C.MISTAKE_SETTLED_AFTER, 2)
        self.assertFalse(session.mistake_settled(self.row(), mistake))
        self.assertFalse(session.mistake_settled(self.row({"date": days_ago(3)}), mistake))
        self.assertTrue(session.mistake_settled(self.row({"date": days_ago(3)}, {"date": days_ago(8)}), mistake))

    def test_milestones_answered_all_right_never_bring_a_settled_mistake_back(self):
        # `recent` keeps three quizzes: two perfect milestones used to push out the passes that settled it.
        mistake = {"date": days_ago(90), "pattern": "sign error"}
        row = self.row({"date": days_ago(70)}, {"date": days_ago(80)})
        self.assertTrue(session.mistake_settled(row, mistake))
        for ago in (60, 30):
            session.push_recent(row, {"date": days_ago(ago), "kind": "milestone", "percent": 100})
            self.assertTrue(session.mistake_settled(row, mistake), ago)

    def test_only_passed_quizzes_after_that_day_count(self):
        mistake = {"date": days_ago(10), "pattern": "sign error"}
        later = {"date": days_ago(3)}
        for other in ({"date": days_ago(10)},                               # the same day
                      {"date": days_ago(12)},                               # before it
                      {"date": days_ago(5), "passed": False, "percent": 60},
                      {"date": days_ago(5), "kind": "milestone", "percent": 50, "passed": None},     # a slip
                      "junk"):
            row = done(recent=[dict({"kind": "review", "percent": 100, "passed": True}, **later), other
                               if not isinstance(other, dict)
                               else dict({"kind": "review", "percent": 100, "passed": True}, **other)])
            self.assertFalse(session.mistake_settled(row, mistake), other)
        # a mistake with no date that can be read is never settled
        both = self.row({"date": days_ago(3)}, {"date": days_ago(8)})
        self.assertFalse(session.mistake_settled(both, {"pattern": "sign error"}))
        self.assertFalse(session.mistake_settled({}, mistake))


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

    def test_no_retry_is_offered_after_a_check_that_did_not_hold_up(self):
        # C382: one rule for the quiz reply, the resume line and next_up.
        failed = [{"date": days_ago(0), "kind": "check", "percent": 50, "passed": False}]
        row = done(mastery=0.5, attempts=1, seeded=True, streak=0, window=[1, 1, 1, 0, 0, 0],
                   last_attempt=days_ago(0), recent=failed)
        state = make_state({"alg_001": row, "alg_002": dict(row, lesson_done=days_ago(4))})
        self.assertFalse(session.retry_available(state, CHAIN, "alg_001", TODAY))
        self.assertFalse(session.retry_available(state, CHAIN, "alg_002", TODAY))
        # a quiz taken after the check is an ordinary quiz again
        later = [{"date": days_ago(-1), "kind": "review", "percent": 60, "passed": False}] + failed
        state = make_state({"alg_002": dict(row, lesson_done=days_ago(4), recent=later, attempts=2)})
        self.assertTrue(session.retry_available(state, CHAIN, "alg_002", days_ago(-1)))
        # C087: a passed check one answer short of the six it needs is settled by a retry
        short = dict(row, mastery=C.MIN_EVIDENCE_CAP, window=[1] * 5,
                     recent=[{"date": days_ago(0), "kind": "check", "percent": 100, "passed": True}])
        self.assertTrue(session.retry_available(make_state({"alg_001": short}), CHAIN, "alg_001", TODAY))

    def test_the_retries_field_counts_even_when_recent_has_moved_on(self):
        today = TODAY.isoformat()
        state = make_state({"alg_001": done(mastery=0.7, recent=[], retries={"date": today, "n": 1})})
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), 1)
        self.assertFalse(session.retry_available(state, CHAIN, "alg_001", TODAY))
        self.assertEqual(session.retries_today(state, "alg_001", days_ago(-1)), 0)
        self.assertEqual(session.count_one_more({"date": today, "n": 1}, today), {"date": today, "n": 2})
        self.assertEqual(session.count_one_more({"date": days_ago(1), "n": 4}, today), {"date": today, "n": 1})
        self.assertEqual(session.count_one_more(None, today), {"date": today, "n": 1})
        self.assertEqual(session.count_one_more("junk", today), {"date": today, "n": 1})

    def test_a_row_written_before_recent_existed_still_works(self):
        row = done(mastery=0.7)
        row.pop("recent", None)
        state = make_state({"alg_001": row})
        self.assertEqual(session.retries_today(state, "alg_001", TODAY), 0)
        self.assertEqual(session.learner_row(state, "alg_001")["recent"], [])
        state["concepts"]["alg_001"]["recent"] = None
        self.assertTrue(session.retry_available(state, CHAIN, "alg_001", TODAY))


class ReviewsLeftOut(unittest.TestCase):
    """Due reviews that did not fit in today's time are named, so the tutor can say so."""

    def test_five_due_with_room_for_three_lists_two(self):
        cur, concepts = pool(5)
        plan = session.build(make_state(concepts, goal=30), cur, TODAY)
        self.assertEqual((plan["n_review"], plan["n_new"]), (3, 1))
        self.assertEqual(plan["reviews_left_out"], [{"id": cid, "title": "Title of " + cid, "est_minutes": 6}
                                                    for cid in ("alg_004", "alg_005")])

    def test_nothing_left_out_means_no_list(self):
        cur, concepts = pool(3)
        self.assertNotIn("reviews_left_out", session.build(make_state(concepts, goal=30), cur, TODAY))

    def test_the_list_stays_short(self):
        cur, concepts = pool(30)
        plan = session.build(make_state(concepts, goal=15), cur, TODAY)
        self.assertEqual(len(plan["reviews_left_out"]), session.REVIEWS_LEFT_OUT_SHOWN)


class NextUpAfterTodaysPlan(unittest.TestCase):
    """When today's plan is used up and every started concept is complete, next_up names
    the first item of the next day's plan rather than nothing."""

    CUR = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                          ("alg_003", "algebra", ["alg_002"])])

    def state(self, due_in=6, goal=30):
        # alg_001's check was taken today and passed: the only started concept, just completed.
        # alg_003 is open but rests on alg_002, placed and not yet checked: today's one check
        # is spent, so it waits for tomorrow.
        checked = dict(done(due_in=due_in, last_attempt=days_ago(0), last_correct=days_ago(0)),
                       seeded=True, recent=[{"date": days_ago(0), "kind": "check", "percent": 100}])
        return make_state({"alg_001": checked,
                           "alg_002": {"mastery": C.SEED_MASTERY, "seeded": True}}, goal=goal)

    def test_tomorrow_s_first_item_with_its_date(self):
        state = self.state()
        self.assertEqual(session.build(state, self.CUR, TODAY)["queue"], [])
        self.assertEqual(session.status(state, self.CUR, "alg_003", TODAY)["status"], "available")
        tomorrow = session.build(state, self.CUR, days_ago(-1))["queue"][0]
        item = session.next_up(state, self.CUR, TODAY, exclude="alg_001")
        self.assertIsNotNone(item)
        self.assertEqual((item["id"], item["kind"], item["on"]), (tomorrow["id"], tomorrow["kind"], days_ago(-1)))
        self.assertEqual(item["why"], tomorrow["why"] + "; next sitting")

    def test_a_lesson_that_needs_a_check_is_named_through_its_check(self):
        item = session.next_up(self.state(), self.CUR, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"], item["for"]), ("alg_002", "check", "alg_003"))
        self.assertNotIn("alone", item)
        # At 15 minutes, with alg_001 back for review tomorrow, the check comes alone then.
        item = session.next_up(self.state(due_in=1, goal=15), self.CUR, TODAY, exclude="alg_001")
        self.assertEqual((item["id"], item["kind"], item["for"], item["alone"]),
                         ("alg_002", "check", "alg_003", True))

    def test_building_tomorrow_s_plan_changes_nothing(self):
        state = self.state()
        before = copy.deepcopy(state)
        session.next_up(state, self.CUR, TODAY, exclude="alg_001")
        self.assertEqual(state, before)


class ReviewsFillTheGoalWhenTheNewConceptWaits(unittest.TestCase):
    """When the new concept planned for today does not survive its check, the half of the
    goal kept for it goes back to the reviews; the check stays as planned."""

    def test_four_reviews_and_a_lone_check(self):
        cur = FakeCurriculum([("alg_%03d" % n, "algebra", []) for n in range(1, 5)]
                             + [("trig_001", "trigonometry", []), ("trig_002", "trigonometry", ["trig_001"])])
        rows = {"alg_%03d" % n: solid() for n in range(1, 5)}
        rows["trig_001"] = {"mastery": C.SEED_MASTERY, "seeded": True}
        plan = session.build(make_state(rows, goal=30), cur, TODAY)
        self.assertEqual(kinds(plan), [("alg_%03d" % n, "review") for n in range(1, 5)] + [("trig_001", "check")])
        self.assertTrue(all(item.get("in_mixed") for item in plan["queue"][:4]), "sized as one mixed sheet")
        self.assertTrue(plan["queue"][4]["alone"])
        self.assertEqual(plan["n_new"], 0)
        self.assertEqual(plan["estimated_minutes"], review_minutes(4) + C.REVIEW_MINUTES)
        self.assertLessEqual(plan["estimated_minutes"], 30)
        self.assertNotIn("reviews_left_out", plan)

    def test_a_concept_that_slips_under_the_bar_comes_back_the_next_day(self):
        # alg_004 was completed and drops to 0.79 today: it is due tomorrow, beside three
        # reviews that hold back unstarted work (so they come first) and a check that comes
        # alone. It is not left out of tomorrow's 30-minute plan.
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", []),
                              ("alg_004", "algebra", []), ("alg_005", "algebra", []),
                              ("alg_006", "algebra", ["alg_005"]),
                              ("alg_007", "algebra", ["alg_001", "alg_002", "alg_003", "alg_006"])])
        rows = {cid: done(due_in=1) for cid in ("alg_001", "alg_002", "alg_003")}
        rows["alg_004"] = done(mastery=0.79, due_in=1, interval=1, last_attempt=days_ago(0),
                               recent=[{"date": days_ago(0), "kind": "review", "percent": 80}])
        rows["alg_005"] = {"mastery": C.SEED_MASTERY, "seeded": True}
        tomorrow = days_ago(-1)
        plan = session.build(make_state(rows, goal=30, last_active=days_ago(0)), cur, tomorrow)
        self.assertEqual(session.due_reviews(make_state(rows), cur, tomorrow)[-1], "alg_004")
        self.assertEqual(kinds(plan), [("alg_001", "review"), ("alg_002", "review"), ("alg_003", "review"),
                                       ("alg_004", "review"), ("alg_005", "check")])
        self.assertEqual((plan["queue"][-1]["for"], plan["queue"][-1]["alone"]), ("alg_006", True))
        self.assertLessEqual(plan["estimated_minutes"], 30)


class TheNextCandidateTakesTheFreeSlot(unittest.TestCase):
    """When the first new concept waits for its check, the next one in course order that
    needs no check takes its slot, if it fits within the goal plus one review's minutes."""

    CUR = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", []),
                          ("alg_003", "algebra", ["alg_002"]), ("alg_004", "algebra", [])])

    def test_the_lone_check_stays_and_the_next_candidate_comes(self):
        # One refresh review (10) and the check (6) leave no room for alg_003 (20) within 30,
        # so the check comes alone; alg_004 needs no check and fits within 30 + 6.
        rows = {"alg_001": done(due_in=0, streak=0), "alg_002": {"mastery": C.SEED_MASTERY, "seeded": True}}
        plan = session.build(make_state(rows, goal=30), self.CUR, TODAY)
        self.assertEqual(kinds(plan), [("alg_001", "review"), ("alg_002", "check"), ("alg_004", "new")])
        check, new = plan["queue"][1], plan["queue"][2]
        self.assertEqual((check["for"], check["alone"]), ("alg_003", True))
        self.assertEqual(new["why"], "next in Algebra; Title of alg_003 waits for its check")
        self.assertEqual(plan["estimated_minutes"], C.REFRESH_MINUTES + C.REVIEW_MINUTES + C.NEW_MINUTES)
        self.assertLessEqual(plan["estimated_minutes"], 30 + C.REVIEW_MINUTES)

    def test_nothing_comes_when_it_does_not_fit(self):
        # Two plain reviews (12) and the check (6): a lesson would run to 38, past 30 + 6.
        cur = FakeCurriculum([("alg_000", "algebra", []), ("alg_001", "algebra", []), ("alg_002", "algebra", []),
                              ("alg_003", "algebra", ["alg_002"]), ("alg_004", "algebra", [])])
        rows = {"alg_000": done(due_in=0), "alg_001": done(due_in=0),
                "alg_002": {"mastery": C.SEED_MASTERY, "seeded": True}}
        plan = session.build(make_state(rows, goal=30), cur, TODAY)
        self.assertEqual(kinds(plan), [("alg_000", "review"), ("alg_001", "review"), ("alg_002", "check")])
        self.assertTrue(plan["queue"][-1]["alone"])


class Requests(unittest.TestCase):
    """What the learner agreed comes next (state["requests"], written by `ETTA next`) fills
    the new-material slots before course order, but never overrides catch-up or consolidation."""

    class Capstones(FakeCurriculum):
        def kind(self, cid):
            return "capstone" if cid.endswith("_cap") else "concept"

    CUR = Capstones([("alg_001", "algebra", []), ("alg_002", "algebra", []), ("alg_003", "algebra", []),
                     ("alg_004", "algebra", ["alg_003"]),
                     ("alg_cap", "algebra", ["alg_001", "alg_002", "alg_004"]),
                     ("trig_001", "trigonometry", ["alg_cap"]), ("trig_cap", "trigonometry", ["trig_001"])])
    ASKED = days_ago(1)          # Saturday, December 19

    def state(self, *requests, **args):
        args.setdefault("new_per_session", 1)
        state = make_state(args.pop("rows", None), **args)
        state["requests"] = [{"id": cid, "kind": kind, "date": self.ASKED} for cid, kind in requests]
        return state

    def test_a_lesson_request_comes_before_course_order(self):
        plan = session.build(self.state(("alg_003", "lesson")), self.CUR, TODAY)
        self.assertEqual(kinds(plan), [("alg_003", "new")])
        self.assertEqual(plan["queue"][0]["why"], "you asked for this on Saturday, December 19")
        self.assertEqual(kinds(session.build(self.state(), self.CUR, TODAY)), [("alg_001", "new")])

    def test_a_lesson_request_gets_its_check_first(self):
        rows = {"alg_003": {"mastery": C.SEED_MASTERY, "seeded": True}}
        plan = session.build(self.state(("alg_004", "lesson"), rows=rows), self.CUR, TODAY)
        self.assertEqual(kinds(plan), [("alg_003", "check"), ("alg_004", "new")])

    def standing(self, state, cid, kind, day=TODAY):
        return session.request_standing(state, self.CUR, {"id": cid, "kind": kind}, day)

    def test_a_lesson_waits_for_its_check_only_while_the_plan_would_ask_for_one(self):
        # C093: on the day one placed prerequisite was checked, `status` said the requested
        # lesson was "waiting for its check" of the other while the plan in the same reply
        # offered the lesson. One check per new concept: one taken today is enough.
        placed = {"mastery": C.SEED_MASTERY, "seeded": True}
        state = self.state(("alg_cap", "lesson"), rows={"alg_001": placed, "alg_002": placed, "alg_004": placed})
        self.assertEqual(self.standing(state, "alg_cap", "lesson"),
                         ("waiting for its check", ["alg_001", "alg_002", "alg_004"]))
        self.assertEqual(kinds(session.build(state, self.CUR, TODAY))[:2], [("alg_001", "check"), ("alg_cap", "new")])
        state["concepts"]["alg_001"] = done(mastery=0.9, seeded=True, attempts=1, last_attempt=days_ago(0),
                                            checked_on=TODAY.isoformat())
        self.assertEqual(self.standing(state, "alg_cap", "lesson"), ("open", []))
        self.assertEqual(kinds(session.build(state, self.CUR, TODAY)), [("alg_cap", "new")])
        # The next day too. The plan used to ask for the next check then: with a goal of 15 minutes, "a quick
        # check before X, which follows at the next sitting" came again and again, and X did not.
        self.assertEqual(self.standing(state, "alg_cap", "lesson", TODAY + timedelta(days=1)), ("open", []))

    def test_the_other_standings(self):
        state = self.state()
        self.assertEqual(self.standing(state, "alg_003", "lesson"), ("open", []))
        self.assertEqual(self.standing(state, "alg_004", "lesson"), ("locked", ["alg_003"]))
        self.assertEqual(self.standing(state, "alg_003", "testout"), ("open", []))
        # C093: a request the plan does not serve is not called open
        begun = self.state(rows={"alg_003": {"lesson_started": days_ago(0)}})
        self.assertEqual(self.standing(begun, "alg_003", "testout"), ("not in the plan", []))
        self.assertEqual(self.standing(begun, "alg_003", "lesson"), ("open", []))
        self.assertNotIn(("alg_003", "testout"), kinds(session.build(
            self.state(("alg_003", "testout"), rows=begun["concepts"]), self.CUR, TODAY)))
        for row in (done(mastery=0.9), done(mastery=0.5), {"mastery": C.SEED_MASTERY, "seeded": True}):
            quizzed = self.state(("alg_003", "lesson"), rows={"alg_003": row})
            self.assertEqual(self.standing(quizzed, "alg_003", "lesson"), ("not in the plan", []))
            self.assertNotIn(("alg_003", "new"), kinds(session.build(quizzed, self.CUR, TODAY)))

    def test_a_capstone_test_out_request_is_a_testout_item(self):
        plan = session.build(self.state(("trig_cap", "testout")), self.CUR, TODAY)
        self.assertEqual(plan["queue"], [{
            "id": "trig_cap", "title": "Title of trig_cap", "domain": "trigonometry", "kind": "testout",
            "est_minutes": session.TESTOUT_MINUTES["capstone"],
            "why": "you asked for this on Saturday, December 19"}])
        self.assertEqual((plan["n_review"], plan["n_new"], plan["mode"]), (0, 1, "normal"))
        # a single concept's test-out is shorter, and takes the place of its lesson
        plan = session.build(self.state(("alg_002", "testout")), self.CUR, TODAY)
        self.assertEqual([(item["id"], item["kind"], item["est_minutes"]) for item in plan["queue"]],
                         [("alg_002", "testout", session.TESTOUT_MINUTES["concept"])])

    def test_a_test_out_that_would_be_refused_is_skipped(self):
        # trig_001 rests on algebra, which the learner does not hold: quiz new would refuse it
        self.assertEqual(kinds(session.build(self.state(("trig_001", "testout")), self.CUR, TODAY)),
                         [("alg_001", "new")])
        # already quizzed, or already tested out of today
        for row in (done(), {"testouts": {"date": days_ago(0), "n": 1}},
                    {"recent": [{"date": days_ago(0), "kind": "testout", "percent": 50}]}):
            plan = session.build(self.state(("alg_002", "testout"), rows={"alg_002": row}), self.CUR, TODAY)
            self.assertNotIn(("alg_002", "testout"), kinds(plan), row)
        # one taken yesterday does not stop it today
        rows = {"alg_002": {"testouts": {"date": days_ago(1), "n": 1}}}
        plan = session.build(self.state(("alg_002", "testout"), rows=rows), self.CUR, TODAY)
        self.assertEqual(kinds(plan), [("alg_002", "testout")])

    def test_a_test_out_waits_longer_after_each_one_that_was_not_passed(self):
        # C090: 1 day after the first, 3 after the second, 7 from the third; read from the
        # row's own fields (its quiz ids while it has never been quizzed, and the day of the
        # last test-out).
        def reopens(n_failed, last, **more):
            row = dict({"testouts": {"date": days_ago(last), "n": 1},
                        "quiz_ids": ["q-%d" % n for n in range(n_failed)]}, **more)
            state = self.state(("alg_002", "testout"), rows={"alg_002": row})
            offered = ("alg_002", "testout") in kinds(session.build(state, self.CUR, TODAY))
            opens = session.testout_reopens(state, self.CUR, "alg_002", TODAY)
            self.assertEqual(offered, opens is None, (n_failed, last))
            return opens
        self.assertEqual(reopens(1, 0), TODAY + timedelta(days=1))
        self.assertIsNone(reopens(1, 1))
        self.assertEqual(reopens(2, 1), TODAY + timedelta(days=2))
        self.assertEqual(reopens(2, 2), TODAY + timedelta(days=1))
        self.assertIsNone(reopens(2, 3))
        self.assertEqual(reopens(3, 6), TODAY + timedelta(days=1))
        self.assertIsNone(reopens(3, 7))
        self.assertEqual(reopens(6, 6), TODAY + timedelta(days=1), "seven days from the third on")
        # a row from before the list of quiz ids was kept: one is known of
        row = {"testouts": {"date": days_ago(0), "n": 1}, "last_testout": "q-old"}
        state = self.state(rows={"alg_002": row})
        self.assertEqual(session.testout_reopens(state, self.CUR, "alg_002", TODAY), TODAY + timedelta(days=1))
        # never tested out of, or quizzed since: no wait
        self.assertIsNone(session.testout_reopens(self.state(), self.CUR, "alg_002", TODAY))
        quizzed = self.state(rows={"alg_002": done(testouts={"date": days_ago(0), "n": 1}, quiz_ids=["q-1"])})
        self.assertIsNone(session.testout_reopens(quizzed, self.CUR, "alg_002", TODAY))

    def test_a_locked_lessons_fix_says_when_the_test_out_opens(self):
        # C090: the E_LOCKED fix offered "quiz new ... --kind testout" while quiz new refused it.
        row = {"testouts": {"date": days_ago(1), "n": 1}, "quiz_ids": ["q-1", "q-2"]}
        state = self.state(rows={"alg_004": row})
        self.assertEqual(session.testout_offer(state, self.CUR, "alg_004", TODAY),
                         "; a test-out on alg_004 opens again on Tuesday, December 22.")
        self.assertEqual(session.testout_offer(self.state(), self.CUR, "alg_004", TODAY),
                         ", or offer a test-out quiz: quiz new alg_004 --kind testout.")

    def test_a_locked_request_is_skipped_and_kept(self):
        state = self.state(("alg_004", "lesson"), ("alg_002", "lesson"))
        plan = session.build(state, self.CUR, TODAY)
        self.assertEqual(kinds(plan), [("alg_002", "new")])
        self.assertEqual([request["id"] for request in state["requests"]], ["alg_004", "alg_002"])

    def test_a_locked_topic_wanted_all_the_same_is_served(self):
        # 1.23: "next time I want X" was kept and passed over until everything X rests on was held.
        state = self.state(("alg_004", "lesson"), ("alg_002", "lesson"))
        state["requests"][0]["skip_prerequisites"] = True
        plan = session.build(state, self.CUR, TODAY)
        self.assertEqual(kinds(plan), [("alg_004", "new")])
        self.assertEqual(plan["queue"][0]["why"], "you asked for this on Saturday, December 19; it rests on "
                                                  "Title of alg_003, not held yet")
        self.assertEqual(self.standing(state, "alg_004", "lesson"), ("open", []))
        self.assertEqual(session.status(state, self.CUR, "trig_001", TODAY)["status"], "locked")

    def test_requests_wait_in_catch_up(self):
        rows = {"alg_001": done(due_in=-1), "alg_002": done(due_in=-1)}
        state = self.state(("alg_003", "lesson"), ("trig_cap", "testout"), rows=rows, goal=15,
                           last_active=days_ago(10))
        plan = session.build(state, self.CUR, TODAY)
        self.assertEqual(plan["mode"], "catch_up")
        self.assertEqual(kinds(plan), [("alg_001", "review"), ("alg_002", "review")])

    def test_requests_wait_while_weak_topics_settle(self):
        weak = done(mastery=0.7, interval=1, due_in=1, streak=0,
                    recent=[{"date": days_ago(1), "kind": "review", "percent": 50}])
        # C091: two refreshes, 20 minutes a sitting (one no longer holds anything back at 30)
        state = self.state(("alg_003", "lesson"), ("trig_cap", "testout"),
                           rows={"alg_001": weak, "alg_002": dict(weak)})
        plan = session.build(state, self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertEqual(plan["queue"], [])

    def test_a_plan_with_nothing_new_names_what_the_learner_may_start_all_the_same(self):
        # 1.23: "they may still start one" named none, and nothing in the reply said which comes next.
        weak = done(mastery=0.7, interval=1, due_in=1, streak=0,
                    recent=[{"date": days_ago(1), "kind": "review", "percent": 50}])
        settling = {"alg_001": weak, "alg_002": dict(weak)}
        plan = session.build(self.state(rows=settling), self.CUR, TODAY)
        self.assertEqual((plan["consolidate"], plan["next_new"]),
                         (True, {"id": "alg_003", "title": "Title of alg_003"}))
        state = self.state(("trig_cap", "testout"), rows=settling, target="trigonometry", route="jump")
        self.assertEqual(session.build(state, self.CUR, TODAY)["next_new"]["id"], "trig_001")
        behind = {"alg_001": done(due_in=-1), "alg_002": done(due_in=-1)}
        plan = session.build(self.state(rows=behind, goal=15, last_active=days_ago(10)), self.CUR, TODAY)
        self.assertEqual((plan["mode"], plan["next_new"]["id"]), ("catch_up", "alg_003"))
        self.assertNotIn("next_new", session.build(self.state(), self.CUR, TODAY), "the plan offers it itself")


class TimeBudget(unittest.TestCase):
    """--minutes sizes tonight's plan; catch-up is still judged against the daily goal."""

    def test_a_short_evening_is_not_a_backlog(self):
        cur = FakeCurriculum(flat(1)[1] + flat(3, "trig", "trigonometry")[1])
        state = make_state({"alg_001": done(due_in=0, streak=0)}, goal=15)
        plan = session.build(state, cur, TODAY, minutes=5)
        self.assertEqual(plan["mode"], "normal")
        self.assertEqual(kinds(plan), [("alg_001", "review")])
        self.assertEqual(plan["queue"][0]["est_minutes"], C.REFRESH_MINUTES)
        self.assertIs(plan["too_short"], True)
        self.assertNotIn("consolidate", plan, "weak topics are weighed against the daily goal too")
        self.assertNotIn("too_short", session.build(state, cur, TODAY, minutes=10))
        self.assertNotIn("too_short", session.build(state, cur, TODAY))

    def test_a_real_backlog_is_still_catch_up(self):
        cur, concepts = pool(10)
        for minutes in (10, 30, 60):
            plan = session.build(make_state(concepts, goal=30), cur, TODAY, minutes=minutes)
            self.assertEqual(plan["mode"], "catch_up", minutes)
            self.assertEqual(plan["n_new"], 0, minutes)


class ATimeNamedForToday(unittest.TestCase):
    """`session --minutes N` is all the time there is: the daily goal may be passed, a time the learner
    named may not. Before 1.20 ten minutes gave a review and a whole lesson (26), fifteen up to 34."""

    ONE_DUE = {"alg_001": solid()}
    CUR = FakeCurriculum(flat(1)[1] + flat(3, "trig", "trigonometry")[1])

    def plan(self, minutes, rows=None, cur=None, **state):
        state.setdefault("goal", 30)
        return session.build(make_state(rows, **state), cur or self.CUR, TODAY, minutes=minutes)

    def items(self, plan):
        return [(item["id"], item["kind"], item["est_minutes"]) for item in plan["queue"]]

    def test_ten_minutes_with_a_review_due_is_the_review(self):
        plan = self.plan(10, self.ONE_DUE)
        self.assertEqual(self.items(plan), [("alg_001", "review", C.REVIEW_MINUTES)])
        self.assertNotIn("too_short", plan)

    def test_fifteen_minutes_hold_the_review_and_the_lesson_without_its_quiz(self):
        plan = self.plan(15, self.ONE_DUE)
        self.assertEqual(self.items(plan), [("alg_001", "review", C.REVIEW_MINUTES), ("trig_001", "new", 10)])
        self.assertTrue(plan["queue"][1]["why"].endswith(
            "; only the lesson fits today: its quiz waits for another sitting"))
        # the usual day, with the same goal, is as it was
        self.assertEqual(self.items(self.plan(None, self.ONE_DUE, goal=15)),
                         [("alg_001", "review", C.REVIEW_MINUTES), ("trig_001", "new", C.NEW_MINUTES)])

    def test_a_lesson_keeps_its_quiz_when_the_two_minutes_do_not_matter(self):
        rows = {"alg_%03d" % n: solid() for n in (1, 2)}
        cur = FakeCurriculum(flat(2)[1] + flat(3, "trig", "trigonometry")[1])
        plan = self.plan(30, rows, cur)
        self.assertEqual([item["est_minutes"] for item in plan["queue"]], [6, 6, C.NEW_MINUTES])
        self.assertEqual(plan["over_goal_by"], session.NAMED_TIME_SLACK)

    def test_a_first_lesson_in_ten_minutes(self):
        plan = self.plan(10)
        self.assertEqual(self.items(plan), [("alg_001", "new", 10)])
        self.assertNotIn("too_short", plan)

    def test_a_begun_lesson_waits_when_the_review_takes_the_time(self):
        rows = dict(self.ONE_DUE, trig_001={"lesson_started": days_ago(1)})
        self.assertEqual(self.items(self.plan(10, rows)), [("alg_001", "review", C.REVIEW_MINUTES)])
        self.assertEqual(self.items(self.plan(15, rows))[1:], [("trig_001", "continue", 10)])
        self.assertEqual(self.items(self.plan(30, rows))[1:], [("trig_001", "continue", C.NEW_MINUTES)])
        rows["trig_001"]["lesson_done"] = days_ago(1)          # only the quiz is left: nothing to say of it
        quiz = self.plan(15, rows)["queue"][1]
        self.assertEqual((quiz["est_minutes"], "only the lesson" in quiz["why"]), (C.QUIZ_MINUTES, False))

    def test_the_quiz_of_a_finished_lesson_comes_before_the_reviews_when_both_do_not_fit(self):
        # With a review due every day, "I have ten minutes" put the quiz off day after day.
        rows = dict(self.ONE_DUE, trig_001={"lesson_started": days_ago(1), "lesson_done": days_ago(1)})
        quiz = [("trig_001", "continue", C.QUIZ_MINUTES)]
        for minutes in (8, 10, 13):
            plan = self.plan(minutes, rows)
            self.assertEqual(self.items(plan), quiz, minutes)
            self.assertEqual([item["id"] for item in plan["reviews_left_out"]], ["alg_001"])
            self.assertIn("for reviews only, take those left out instead", plan["queue"][0]["why"])
        both = [("alg_001", "review", C.REVIEW_MINUTES)] + quiz
        self.assertEqual(self.items(self.plan(14, rows)), both)
        self.assertNotIn("reviews only", self.plan(14, rows)["queue"][1]["why"])
        self.assertEqual(self.items(self.plan(None, rows, goal=15)), both, "the usual day is as it was")
        # Too short for the quiz as well: the review, as before.
        self.assertEqual(self.items(self.plan(5, rows)), both[:1])
        # After a break too: one sitting of ten minutes, and the reviews go on at the next.
        cur, concepts = pool(12)
        begun = [cid for cid in cur.ids() if cid not in concepts][0]
        concepts[begun] = dict(rows["trig_001"])
        plan = self.plan(10, concepts, cur, last_active=days_ago(40))
        self.assertEqual((plan["mode"], kinds(plan)), ("catch_up", [(begun, "continue")]))

    def test_beside_a_waiting_quiz_come_the_reviews_that_still_fit(self):
        # A refresh is first and does not fit beside the quiz; the plain review after it does.
        cur = FakeCurriculum(flat(3)[1] + flat(1, "trig", "trigonometry")[1])
        rows = {"alg_001": done(due_in=-3, streak=0), "alg_002": solid(), "alg_003": solid(),
                "trig_001": {"lesson_started": days_ago(1), "lesson_done": days_ago(1)}}
        plan = self.plan(15, rows, cur)
        self.assertEqual([kind for _, kind, _ in self.items(plan)], ["review", "continue"])
        self.assertEqual(plan["estimated_minutes"], C.REVIEW_MINUTES + C.QUIZ_MINUTES)
        taken = plan["queue"][0]["id"]
        self.assertNotEqual(taken, "alg_001")
        self.assertEqual(sorted([item["id"] for item in plan["reviews_left_out"]] + [taken]),
                         ["alg_001", "alg_002", "alg_003"])

    def test_a_failed_topic_is_not_put_off_for_shorter_reviews(self):
        # 1.20.0 served what fits a short day instead: a failed topic waited as long as any other review was
        # due, and was only named as left out. It comes first, and the minutes of the others are given, so
        # that the learner can choose a shorter one.
        cur = FakeCurriculum(flat(3)[1])
        failed = done(mastery=0.2, due_in=-1, streak=0, attempts=1, last_correct=None)
        for minutes in (5, 10):
            plan = self.plan(minutes, {"alg_001": failed, "alg_002": solid()}, cur)
            self.assertEqual(([item["id"] for item in plan["queue"]], plan["too_short"]), (["alg_001"], True))
            self.assertEqual([(item["id"], item["est_minutes"]) for item in plan["reviews_left_out"]],
                             [("alg_002", C.REVIEW_MINUTES)])

    def test_no_named_time_puts_a_review_in_the_plan_twice(self):
        # 1.20.0 listed the only review that fits twice when an earlier one was too long for the day.
        cur = FakeCurriculum(flat(4)[1])
        due = {"relearn": done(due_in=-3, streak=0), "review": solid(), "late": done(due_in=-9),
               "failed": done(mastery=0.2, due_in=-1, streak=0, attempts=1, last_correct=None),
               "finished": {"lesson_started": days_ago(1), "lesson_done": days_ago(1)}, "new": None}
        for kinds in itertools.product(sorted(due), repeat=4):
            rows = {"alg_%03d" % (n + 1): dict(due[kind]) for n, kind in enumerate(kinds) if due[kind]}
            for minutes in (5, 6, 8, 10, 12, 15, 20, 30, None):
                plan = self.plan(minutes, rows, cur)
                ids = [item["id"] for item in plan["queue"]]
                left = [item["id"] for item in plan.get("reviews_left_out", [])]
                self.assertEqual(len(ids + left), len(set(ids + left)), (kinds, minutes, ids, left))

    def test_a_plan_of_reviews_alone_says_why_nothing_new_is_in_it(self):
        plan = self.plan(10, self.ONE_DUE)
        self.assertEqual([item["kind"] for item in plan["queue"]], ["review"])
        self.assertIn("a new topic needs more time than is left", plan["held_back"]["say"])
        for minutes in (None, 30):      # a new topic is in the plan
            self.assertNotIn("held_back", self.plan(minutes, self.ONE_DUE))

    def test_a_lesson_begun_that_does_not_fit_is_named(self):
        # The learner was pointed to a new topic, and the half-done lesson was not mentioned.
        begun = dict(self.ONE_DUE, trig_001={"lesson_started": days_ago(1)})
        self.assertEqual(self.plan(10, begun)["held_back"]["say"],
                         "Reviews come first today. %s, which you have begun, waits for a sitting with more time; "
                         "you can still go on with it if you would rather." % self.CUR.meta("trig_001")["title"])

    def test_the_weekly_new_topic_can_be_its_lesson_alone(self):
        # Ten minutes gave an empty plan, "all caught up", though the week without anything new was over.
        passing = [{"date": days_ago(day), "kind": "review", "percent": 100, "passed": True} for day in (1, 2, 3)]
        weak = done(mastery=0.7, interval=1, due_in=1, lesson_done=days_ago(9), recent=passing)
        cur = FakeCurriculum(flat(5)[1])
        rows = {"alg_%03d" % n: dict(weak) for n in (1, 2, 3)}
        self.assertEqual(self.plan(None, rows, cur)["weekly_new"], "alg_004")
        plan = self.plan(10, rows, cur)
        self.assertEqual((plan["weekly_new"], self.items(plan)), ("alg_004", [("alg_004", "new", 10)]))

    def test_of_two_lessons_begun_the_finished_one_comes_first(self):
        rows = dict(self.ONE_DUE, trig_001={"lesson_started": days_ago(9)},
                    trig_002={"lesson_started": days_ago(1), "lesson_done": days_ago(1)})
        self.assertEqual(self.items(self.plan(10, rows)), [("trig_002", "continue", C.QUIZ_MINUTES)])
        self.assertEqual(self.items(self.plan(None, rows))[1], ("trig_002", "continue", C.QUIZ_MINUTES))

    def test_a_quiz_that_waits_for_a_check_gives_the_reviews_their_time(self):
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
                              ("alg_003", "algebra", [])])
        rows = {"alg_001": {"mastery": C.SEED_MASTERY, "seeded": True}, "alg_003": solid(),
                "alg_002": {"lesson_started": days_ago(1), "lesson_done": days_ago(1)}}
        self.assertEqual(kinds(self.plan(10, rows, cur))[0], ("alg_003", "review"))

    def test_the_time_of_what_waits_goes_to_the_reviews(self):
        rows = {"alg_001": solid(), "alg_002": solid(), "trig_001": {"lesson_started": days_ago(1)}}
        cur = FakeCurriculum(flat(2)[1] + flat(3, "trig", "trigonometry")[1])
        self.assertEqual(kinds(self.plan(10, rows, cur)), [("alg_001", "review"), ("alg_002", "review")])
        del rows["trig_001"]                # nothing begun, and no room for a lesson beside a review
        self.assertEqual(kinds(self.plan(10, rows, cur)), [("alg_001", "review"), ("alg_002", "review")])

    def test_a_requested_test_out_that_does_not_fit_waits(self):
        rows = {"alg_003": solid()}
        state = make_state(rows, goal=30)
        state["requests"] = [{"id": "alg_cap", "kind": "testout", "date": days_ago(1)}]
        cur = Requests.CUR
        self.assertEqual(kinds(session.build(state, cur, TODAY, minutes=30)),
                         [("alg_003", "review"), ("alg_cap", "testout")])
        self.assertEqual(kinds(session.build(state, cur, TODAY, minutes=15)), [("alg_003", "review")])

    def test_a_check_left_behind_says_what_it_waits_for(self):
        rows = {"alg_001": {"mastery": C.SEED_MASTERY, "seeded": True}, "alg_003": solid()}
        cur = FakeCurriculum([("alg_001", "algebra", []), ("alg_002", "algebra", ["alg_001"]),
                              ("alg_003", "algebra", [])])
        plan = self.plan(12, rows, cur)
        self.assertEqual([(item["id"], item["kind"], item.get("alone")) for item in plan["queue"]],
                         [("alg_003", "review", None), ("alg_001", "check", True)])
        self.assertTrue(plan["queue"][1]["why"].endswith("which follows at the next sitting"))

    def test_after_a_break_the_reviews_stay_within_the_time(self):
        cur, concepts = pool(12)
        for minutes in (10, 15, 20, 30, 45):
            plan = self.plan(minutes, concepts, cur, last_active=days_ago(40))
            self.assertEqual(plan["mode"], "catch_up")
            self.assertTrue(plan["queue"])
            self.assertLessEqual(plan["estimated_minutes"], minutes + session.NAMED_TIME_SLACK)

    def test_a_weekly_new_topic_that_does_not_fit_is_not_announced(self):
        state = WeeklyNewConcept().state()
        self.assertIn("weekly_new", session.build(state, WeeklyNewConcept.CUR, TODAY))
        short = session.build(state, WeeklyNewConcept.CUR, TODAY, minutes=5)
        self.assertEqual((short["n_new"], "weekly_new" in short), (0, False))
        self.assertIn("held_back", short)

    def test_the_weekly_new_topic_takes_no_place_from_a_review(self):
        # With 20 minutes and two reviews due, its lesson pushed the second review out.
        passing = [{"date": days_ago(d), "kind": "review", "percent": 100, "passed": True} for d in (3, 4, 5)]
        weak = done(mastery=0.7, interval=1, due_in=1, lesson_done=days_ago(9), recent=passing)
        rows = {"alg_%03d" % n: dict(weak) for n in (1, 2, 3)}
        rows["alg_004"] = done(due_in=-3, streak=0, recent=passing, lesson_done=days_ago(20))
        rows["alg_005"] = solid(due_in=-1, recent=passing, lesson_done=days_ago(20))
        plan = self.plan(20, rows, FakeCurriculum(flat(8)[1]), goal=15, last_active=days_ago(1))
        self.assertEqual([item["id"] for item in plan["queue"]], ["alg_004", "alg_005"])
        self.assertNotIn("weekly_new", plan)

    def test_a_milestone_is_counted_only_when_it_fits(self):
        rows = {"alg_%03d" % n: done(due_in=20) for n in range(1, 13)}
        cur = FakeCurriculum(flat(12)[1])
        self.assertIs(self.plan(None, rows, cur, goal=15)["milestone"]["counted"], True)
        self.assertIs(self.plan(15, rows, cur, goal=15)["milestone"]["counted"], False)
        self.assertIs(self.plan(20, rows, cur, goal=15)["milestone"]["counted"], True)


class ThePlanAsOneTable(unittest.TestCase):
    """C345: the plan's rules are written down once, in session.PLAN_RULES, in the order they
    are applied, each with the function that applies it and the ceiling it answers to."""

    DOCUMENT = os.path.join(_paths.DESIGN_DIR, "PLAN.md")

    def test_the_four_ceilings(self):
        for goal in C.GOAL_CHOICES + (5, 7):
            self.assertEqual(session.plan_ceilings(goal),
                             {"half": goal // 2, "goal": goal, "stretch": goal + C.REVIEW_MINUTES,
                              "limit": goal + C.NEW_MINUTES}, goal)
            self.assertEqual(session.plan_ceilings(goal, named=True),
                             {"half": goal // 2, "goal": goal + 2, "stretch": goal + 2, "limit": goal + 2},
                             "a time the learner named: %d" % goal)
        self.assertEqual(list(session.plan_ceilings(30)), ["half", "goal", "stretch", "limit"])

    def test_every_row_names_a_function_and_a_ceiling_that_exist(self):
        ceilings = tuple(session.plan_ceilings(30)) + ("daily goal", "none")
        self.assertEqual(len(set(rule for rule, _, _, _ in session.PLAN_RULES)), len(session.PLAN_RULES))
        for rule, function, ceiling, claim in session.PLAN_RULES:
            found = session
            for part in function.split("."):
                found = getattr(found, part, None)
            self.assertTrue(callable(found), "%s: session has no %s" % (rule, function))
            self.assertIn(ceiling, ceilings, rule)
            self.assertTrue(claim.endswith("."), rule)

    def test_the_rows_are_in_the_order_the_plan_applies_them(self):
        # The order of the functions in the table is the order _plan (and then build) reaches them.
        order = ["_View.due_in_order", "_catch_up", "_with_requests", "_new_material", "_weekly_new",
                 "_reviews_that_fit", "_one_more_review", "_quiz_comes_first", "_new_with_checks",
                 "_funded_new", "_new_slots", "_stand_in", "_within_named_time", "_reviews_again", "_room_for_milestone"]
        seen = []
        for _, function, _, _ in session.PLAN_RULES:
            if function not in seen:
                seen.append(function)
        self.assertEqual(seen, order)

    def test_the_steps_read_their_ceilings_from_the_table(self):
        # A ceiling moved in plan_ceilings moves the plan. Two refreshes due and nothing new: the
        # second is over the goal, and one more review needs the first within half the goal.
        cur, concepts = pool(2, n_new=0, row=lambda: done(due_in=0, streak=0))
        state = make_state(concepts, goal=15)
        self.assertEqual(len(session.build(state, cur, TODAY)["queue"]), 1)
        wider = dict(session.plan_ceilings(15), half=C.REFRESH_MINUTES)
        with mock.patch.object(session, "plan_ceilings", return_value=wider):
            self.assertEqual(len(session.build(state, cur, TODAY)["queue"]), 2)
        tighter = dict(session.plan_ceilings(15), half=C.REFRESH_MINUTES, stretch=15)
        with mock.patch.object(session, "plan_ceilings", return_value=tighter):
            self.assertEqual(len(session.build(state, cur, TODAY)["queue"]), 1)

    def test_the_design_document_shows_the_same_table(self):
        with open(self.DOCUMENT, encoding="utf-8") as handle:
            text = handle.read()
        rows = ["| %d | %s | `%s` | %s | %s |" % (number, rule, function, ceiling, claim)
                for number, (rule, function, ceiling, claim) in enumerate(session.PLAN_RULES, 1)]
        self.assertIn("\n".join(rows) + "\n", text,
                      "docs/design/PLAN.md, section 2, is not session.PLAN_RULES row for row")

    def test_claims_with_no_ceiling_can_take_a_short_plan_past_the_limit(self):
        # Found while writing the table, and reported to the owner, who has not decided which
        # rule gives way; nothing was changed. Three rules claim their minutes whatever they
        # cost (the first review, the begun lesson, the begun lesson's check), so at a
        # 15-minute goal they can add up to more than goal + NEW_MINUTES, which SPEC-2 2.3 (d)
        # and references/engine.md say no plan exceeds. docs/design/PLAN.md, "Where the rules
        # contradict each other". Whoever settles it changes this test with the rule.
        rows = {"alg_001": {"mastery": C.SEED_MASTERY, "seeded": True},
                "alg_002": {"mastery": C.SEED_MASTERY, "seeded": True},
                "alg_003": {"lesson_started": days_ago(1)},
                "alg_005": done(due_in=0, streak=0)}                # due today, last quiz not a pass
        plan = session.build(make_state(rows, goal=15, last_active=days_ago(1)), Checks.TREE, TODAY)
        self.assertEqual([(item["id"], item["kind"], item["est_minutes"]) for item in plan["queue"]],
                         [("alg_005", "review", C.REFRESH_MINUTES), ("alg_001", "check", C.REVIEW_MINUTES),
                          ("alg_003", "continue", C.NEW_MINUTES)])
        limit = session.plan_ceilings(15)["limit"]
        self.assertEqual((plan["estimated_minutes"], limit), (36, 35))
        self.assertEqual(plan["over_goal_by"], 21)
        rows["alg_005"] = done(mastery=0.2, due_in=0, streak=0)     # a relearn: the most it can be over
        plan = session.build(make_state(rows, goal=15, last_active=days_ago(1)), Checks.TREE, TODAY)
        self.assertEqual(plan["estimated_minutes"], limit + C.REVIEW_MINUTES)
        # from a 30-minute goal up the three always fit
        plan = session.build(make_state(rows, goal=30, last_active=days_ago(1)), Checks.TREE, TODAY)
        self.assertLessEqual(plan["estimated_minutes"], session.plan_ceilings(30)["limit"])


class HeldBack(unittest.TestCase):
    """While weak topics hold new material back, the plan says which, and what releases it."""

    class Titled(FakeCurriculum):
        def meta(self, cid):
            out = FakeCurriculum.meta(self, cid)
            if cid == "alg_001":
                out["title"] = "Multiplying Polynomials"
            return out

    CUR = Titled([("alg_001", "algebra", []), ("alg_002", "algebra", []), ("trig_001", "trigonometry", [])])
    PASSING = WeeklyNewConcept.PASSING
    weak = WeeklyNewConcept.weak
    weekly_state = WeeklyNewConcept.state

    def test_the_settling_topic_is_named(self):
        # C091: one refresh (10 minutes a sitting) holds new topics back at a 15-minute goal
        # only. C355: the sentence used to say new topics come back "once it passes a quiz
        # with mastery 75% or more", which is not the rule that releases them.
        plan = session.build(make_state({"alg_001": self.one_weak()}, goal=15), self.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertEqual(kinds(plan), [("alg_001", "review")])
        self.assertTrue(plan["queue"][0]["refresh"])
        self.assertEqual(plan["held_back"]["settling"], ["Multiplying Polynomials"])
        self.assertEqual(plan["held_back"]["say"],
                         "No new topic today: Multiplying Polynomials still needs to settle. New topics "
                         "come back as its reviews get shorter: passing its next quiz may be enough, and "
                         "a pass with mastery %d%% or more always is; or after a week with nothing new "
                         "if most of your quizzes are passing."
                         % int(C.THROTTLE_HELD_MASTERY * 100 + 0.5))

    def one_weak(self, **more):
        row = done(mastery=0.7, interval=1, due_in=0, streak=0,
                   recent=[{"date": days_ago(1), "kind": "review", "percent": 50}])
        row.update(more)
        return row

    def test_what_the_sentence_names_does_release_new_topics(self):
        # C355: a pass that leaves the topic under 75% shortens its review (6 minutes, not 10),
        # which is enough here; a pass at 75% takes it out of the count on any goal.
        passed = [{"date": days_ago(0), "kind": "review", "percent": 80}]
        for goal in C.GOAL_CHOICES:
            for row in (self.one_weak(streak=1, recent=passed),
                        self.one_weak(streak=1, recent=passed, mastery=C.THROTTLE_HELD_MASTERY)):
                plan = session.build(make_state({"alg_001": dict(row, due=days_ago(-1))}, goal=goal),
                                     self.CUR, TODAY)
                self.assertNotIn("consolidate", plan, (goal, row["mastery"]))
                self.assertGreaterEqual(plan["n_new"], 1, (goal, row["mastery"]))
        # one weak topic holds nothing back at 30 minutes or more, whatever the study days
        for days in (1, 4, 7):
            state = make_state({"alg_001": self.one_weak()}, goal=30, days_per_week=days)
            self.assertNotIn("held_back", session.build(state, self.CUR, TODAY), days)

    def test_several_settling_topics_heaviest_first(self):
        cur = FakeCurriculum([("alg_%03d" % n, "algebra", []) for n in range(1, 7)])
        rows = {"alg_%03d" % n: done(mastery=0.7, interval=1, due_in=1) for n in range(1, 5)}
        rows["alg_003"] = done(mastery=0.7, interval=1, due_in=1, streak=0)      # a refresh: the most load
        plan = session.build(make_state(rows, goal=30), cur, TODAY)
        held = plan["held_back"]
        self.assertEqual(held["settling"], ["Title of alg_003", "Title of alg_001", "Title of alg_002"])
        self.assertIn("Title of alg_003, Title of alg_001, Title of alg_002 and 1 more topic still need "
                      "to settle", held["say"])
        # C355: was "once enough of them pass a quiz with mastery 75% or more"
        self.assertTrue(held["say"].endswith(
            "New topics come back as their reviews get shorter: passing their next quizzes may be "
            "enough, and a pass with mastery 75% or more takes a topic off this list; or after a week "
            "with nothing new if most of your quizzes are passing."), held["say"])

    def test_no_hold_when_the_weekly_rule_adds_a_concept(self):
        plan = session.build(self.weekly_state(), WeeklyNewConcept.CUR, TODAY)
        self.assertTrue(plan["consolidate"])
        self.assertIn("weekly_new", plan)
        self.assertNotIn("held_back", plan)

    def test_no_hold_without_consolidation(self):
        self.assertNotIn("held_back", session.build(make_state(goal=30), self.CUR, TODAY))


class TheDayHoldsStill(unittest.TestCase):
    """A plan built later in a day the learner has already studied keeps the morning's order,
    sheet and days away: the streak keeps the study day before today (previous_active)."""

    def state(self):
        cur, concepts = pool(5, n_new=0)
        for cid in ("alg_001", "alg_002", "alg_003", "alg_004"):
            concepts[cid] = done(due_in=0)
        concepts["alg_005"] = solid(due_in=-1)     # a day overdue, but due after the last sitting
        return cur, make_state(concepts, goal=30, last_active=days_ago(2))

    def after_a_review(self, state, keep_previous=True):
        later = copy.deepcopy(state)
        later["concepts"]["alg_001"] = done(due_in=6, last_attempt=days_ago(0), last_correct=days_ago(0))
        later["streak"]["last_active"] = days_ago(0)
        if keep_previous:
            later["streak"]["previous_active"] = days_ago(2)
        return later

    def test_the_plan_is_the_same_after_a_review_today(self):
        cur, state = self.state()
        morning = session.build(state, cur, TODAY)
        self.assertEqual([item["id"] for item in morning["queue"]],
                         ["alg_001", "alg_002", "alg_003", "alg_004", "alg_005"])
        later = session.build(self.after_a_review(state), cur, TODAY)
        self.assertEqual([item["id"] for item in later["queue"]],
                         [item["id"] for item in morning["queue"]][1:])
        self.assertEqual(later["mixed_option"]["concepts"], ["alg_002", "alg_003", "alg_004", "alg_005"])
        self.assertEqual((later["days_away"], later["mode"]), (morning["days_away"], morning["mode"]))
        self.assertEqual(later["days_away"], 2)

    def test_an_older_record_falls_back_to_the_rule_before(self):
        # Without previous_active, anything overdue counts as having waited later in the day.
        cur, state = self.state()
        later = session.build(self.after_a_review(state, keep_previous=False), cur, TODAY)
        self.assertEqual(later["queue"][0]["id"], "alg_005")
        self.assertEqual(later["days_away"], 0)

    def test_catch_up_holds_all_day(self):
        cur, concepts = pool(8, n_new=3)
        state = make_state(concepts, goal=30, last_active=days_ago(20))
        self.assertEqual(session.build(state, cur, TODAY)["mode"], "catch_up")
        for cid in ("alg_001", "alg_002", "alg_003", "alg_004"):
            state["concepts"][cid] = done(due_in=6, last_attempt=days_ago(0))
        state["streak"].update(last_active=days_ago(0), previous_active=days_ago(20))
        plan = session.build(state, cur, TODAY)
        self.assertEqual((plan["mode"], plan["days_away"]), ("catch_up", 20))


class MinutesToday(unittest.TestCase):
    """Time already studied today counts toward the goal; it never changes the plan itself."""

    def state(self, seconds):
        cur, concepts = pool(1)
        state = make_state(concepts, goal=30)
        state["activity"] = {"seconds": {days_ago(0): seconds, days_ago(1): 3000}}
        return cur, state

    def test_studied_minutes_count_in_over_goal_by(self):
        cur, state = self.state(600)
        plan = session.build(state, cur, TODAY)
        self.assertEqual((plan["minutes_today"], plan["estimated_minutes"]), (10, C.REVIEW_MINUTES + C.NEW_MINUTES))
        self.assertEqual(plan["over_goal_by"], 10 + 26 - 30)
        _, quiet = self.state(0)
        self.assertEqual(plan["queue"], session.build(quiet, cur, TODAY)["queue"], "the plan itself is the same")
        self.assertEqual(session.build(quiet, cur, TODAY)["over_goal_by"], 0)

    def test_an_evening_s_minutes_ignore_them(self):
        cur, state = self.state(600)
        plan = session.build(state, cur, TODAY, minutes=20)
        self.assertNotIn("minutes_today", plan)
        self.assertEqual((plan["estimated_minutes"], plan["over_goal_by"]), (16, 0))


class Pace(unittest.TestCase):
    """session.pace: how far the route runs, with the simulated pace figures."""

    CUR = None

    @classmethod
    def setUpClass(cls):
        cls.CUR = curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum"))

    def pace(self, route=None, target=None, goal=30, days=4):
        settings = {"days_per_week": days}
        if route:
            settings["route"] = route
        state = make_state(goal=goal, target=target, **settings)
        return dict(session.pace(state, self.CUR), how_long=session.how_long(state, self.CUR))

    def test_full_and_direct_route_to_calculus(self):
        cur = self.CUR
        calculus = "single_variable_calculus"
        rank = C.DOMAIN_ORDER.index(calculus)
        upto = [cid for cid in cur.ids() if C.DOMAIN_ORDER.index(cur.domain(cid)) <= rank]
        full = self.pace("full", calculus)
        self.assertEqual((full["route"], full["target"], full["to_target"]), ("full", calculus, len(upto)))
        direct = self.pace("direct", calculus)
        self.assertEqual(direct["to_target"], len(cur.closure(calculus)))
        self.assertLess(direct["to_target"], full["to_target"])
        self.assertTrue(direct["say"].startswith("The direct route to Single-Variable Calculus is %d concepts: "
                                                 % direct["to_target"]))
        # the direct route teaches the target's own topics as soon as they are open, not after the rest
        everything = "all %d of Single-Variable Calculus" % len(cur.domain_concepts(calculus))
        self.assertIn(", with %s coming in as they open; the rest of the course comes afterward." % everything,
                      direct["say"])
        self.assertIn(", then %s; the rest of the course comes afterward." % everything, full["say"])

    def test_the_jump_route_is_the_subject_alone(self):
        got = self.pace("jump", "electromagnetism")
        n = len(self.CUR.domain_concepts("electromagnetism"))
        self.assertEqual((got["route"], got["to_target"]), ("jump", n))
        self.assertEqual(got["say"], "Straight through Electromagnetism: all %d of its concepts, one after another, "
                                     "filling in what they rest on as it comes up; the rest of the course comes "
                                     "afterward." % n)

    def test_by_subject_is_in_course_order_and_within_each_total(self):
        for route, target in (("full", "single_variable_calculus"), ("direct", "single_variable_calculus"),
                              ("jump", "electromagnetism"),
                              ("direct", "electromagnetism"), ("full", None), ("direct", "astrophysics")):
            got = self.pace(route, target)
            ranks = [C.DOMAIN_ORDER.index(entry["domain"]) for entry in got["by_subject"]]
            self.assertEqual(ranks, sorted(ranks), (route, target))
            for entry in got["by_subject"]:
                self.assertLessEqual(entry["included"], entry["total"], (route, target, entry))
                self.assertEqual(entry["total"], len(self.CUR.domain_concepts(entry["domain"])))
            self.assertEqual(sum(entry["included"] for entry in got["by_subject"]), got["to_target"])

    def test_mechanics_comes_before_electromagnetism_on_the_direct_route(self):
        subjects = [entry["domain"] for entry in self.pace("direct", "electromagnetism")["by_subject"]]
        self.assertLess(subjects.index("classical_mechanics"), subjects.index("electromagnetism"))
        self.assertEqual(subjects[-1], "electromagnetism")

    def test_the_whole_course_without_a_target(self):
        for target in (None, "become an astronaut"):
            got = self.pace("direct", target)
            self.assertEqual((got["target"], got["to_target"]), (None, len(self.CUR.ids())))
            self.assertIn("finished the whole course in just under 3 and a half years", got["how_long"])
            # Told to a new learner who had not asked, the figures put her off: they stand apart from `say`.
            self.assertEqual(got["say"], "The whole course is %d concepts in 12 subjects, from Algebra to "
                                         "Astrophysics." % len(self.CUR.ids()))

    def test_the_figures_follow_the_learner_s_minutes_and_days(self):
        four_years, four = session.SIMULATED_PACE[30]["four_days"]
        every_years, every = session.SIMULATED_PACE[30]["every_day"]
        how_long = self.pace(days=4)["how_long"]
        self.assertIn("at 30 minutes four days a week", how_long)
        # The tutor relays this line, and never speaks of the engine to a learner.
        for days in (2, 4, 5, 7):
            self.assertNotIn("engine", self.pace(days=days)["how_long"])
            self.assertIn("Those learners never forget between sittings; people do, and complete fewer",
                          self.pace(days=days)["how_long"])
        self.assertIn("completed about %d concepts in the first %d days" % (four, session.PACE_SIMULATED_DAYS),
                      how_long)
        self.assertIn("After two weeks of study I can project a finish date from your own pace.", how_long)
        self.assertIn("completed about %d concepts" % every, self.pace(days=7)["how_long"])
        self.assertIn("so five days a week falls between the two", self.pace(days=5)["how_long"])
        self.assertNotIn("at least", self.pace(days=5)["how_long"])
        self.assertIn("expect fewer than %d" % four, self.pace(days=2)["how_long"])
        self.assertIn("at 15 minutes", self.pace(goal=15)["how_long"])

    def test_the_shortest_goal_says_how_long_its_sittings_run(self):
        for days in range(1, 8):
            self.assertIn("(20 to 25 in practice, since a lesson alone takes 20)",
                          self.pace(goal=15, days=days)["how_long"])
        self.assertNotIn("in practice", self.pace(goal=30)["how_long"])

    def test_years_in_words(self):
        self.assertEqual(session._years_text(1.0), "about 1 year")
        self.assertEqual(session._years_text(1.8), "just under 2 years")
        self.assertEqual(session._years_text(2.9), "about 3 years")
        self.assertEqual(session._years_text(7.4), "about 7 and a half years")
        self.assertEqual(session._years_text(2.15), "just over 2 years")

    def test_testout_minutes_cover_both_kinds(self):
        self.assertEqual(sorted(session.TESTOUT_MINUTES), ["capstone", "concept"])


if __name__ == "__main__":
    unittest.main()
