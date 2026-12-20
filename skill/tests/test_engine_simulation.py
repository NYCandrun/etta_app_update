"""180 simulated days of an idealised learner on a 30-concept curriculum (etta2).

The learner studies on fixed weekdays, does everything in the day's plan and
answers every question correctly. Each quiz is recorded the way quizflow
does it: push the answers into the window, recompute mastery, one SM-2 update.
"""

import unittest
from datetime import date, timedelta

from test_engine_support import FakeCurriculum, make_state
from ettalib import constants as C
from ettalib import mastery, session, sm2

START = date(2027, 1, 4)          # a Monday
DAYS = 180
EVERY_DAY = (0, 1, 2, 3, 4, 5, 6)
FOUR_DAYS_A_WEEK = (0, 1, 3, 5)   # Mon, Tue, Thu, Sat - the default days_per_week

RIGHT, WRONG, RIGHT_TRANSFER = (True, False), (False, False), (True, True)
PERFECT_FIRST_QUIZ = [RIGHT] * 8 + [RIGHT_TRANSFER] * 2
PERFECT_REVIEW = [RIGHT] * 4 + [RIGHT_TRANSFER]
EIGHT_OF_TEN = [RIGHT] * 6 + [WRONG] * 2 + [RIGHT_TRANSFER] * 2


def thirty_concept_dag():
    """Three domains of ten concepts: chains with branches and joins, linked across domains."""
    cross_links = {"trig_001": ["alg_004"], "trig_006": ["alg_008"],
                   "precalc_001": ["alg_010", "trig_005"], "precalc_007": ["trig_010"]}
    concepts = []
    for prefix, domain in (("alg", "algebra"), ("trig", "trigonometry"), ("precalc", "precalculus")):
        for i in range(1, 11):
            if i == 1:
                before = []
            elif i in (4, 7):
                before = [i - 2]          # a branch
            elif i in (6, 10):
                before = [i - 1, i - 3]   # a join
            else:
                before = [i - 1]
            cid = "%s_%03d" % (prefix, i)
            prereqs = ["%s_%03d" % (prefix, n) for n in before] + cross_links.get(cid, [])
            concepts.append((cid, domain, prereqs))
    return FakeCurriculum(concepts)


def record_quiz(state, cid, today, answers):
    row = session.learner_row(state, cid)
    window = row["window"]
    for correct, transfer in answers:
        window = mastery.push_window(window, correct, transfer)
    score = mastery.composite(window, "etta2")
    n_correct = sum(1 for correct, _ in answers if correct)
    fields, _ = sm2.update_etta2(row, n_correct, len(answers), None, today, score)
    row.update(fields)
    row["window"] = window
    row["mastery"] = score
    state["concepts"][cid] = row


def simulate(goal, weekdays, first_quiz=PERFECT_FIRST_QUIZ, review_quiz=PERFECT_REVIEW):
    cur = thirty_concept_dag()
    state = make_state(goal=goal, target="precalculus")
    first_due_at = {}      # concept -> index of the first session at which its review was due
    opened = set()         # concepts seen unlocked so far
    log = {"relocked": [], "unheld_completed": [], "longest_wait": 0, "reviews_served": 0,
           "sessions": 0, "finished_on_day": None, "over_budget_sessions": 0}

    for n in range(DAYS):
        today = START + timedelta(days=n)

        # Checked every calendar day, study day or not.
        for cid in cur.ids():
            info = session.status(state, cur, cid, today)
            if info["status"] == "locked" and cid in opened:
                log["relocked"].append((n, cid))
            if info["status"] != "locked":
                opened.add(cid)
            if (info["status"] == "completed" and not session.held(state, cur, cid, today)):
                log["unheld_completed"].append((n, cid))

        if today.weekday() not in weekdays:
            continue
        index = log["sessions"]
        plan = session.build(state, cur, today)
        for cid in cur.ids():
            if session.is_due(state, cid, today):
                first_due_at.setdefault(cid, index)
        if plan["n_new"] > state["settings"]["new_concepts_per_session"]:
            log["over_budget_sessions"] += 1

        for item in plan["queue"]:
            cid = item["id"]
            if item["kind"] == "review":
                log["longest_wait"] = max(log["longest_wait"], index - first_due_at.pop(cid) + 1)
                log["reviews_served"] += 1
                record_quiz(state, cid, today, review_quiz)
            else:
                state["concepts"].setdefault(cid, {})["lesson_done"] = today.isoformat()
                record_quiz(state, cid, today, first_quiz)
        state["streak"]["last_active"] = today.isoformat()

        # A review still waiting after this session has waited through it.
        for waiting_since in first_due_at.values():
            log["longest_wait"] = max(log["longest_wait"], index - waiting_since + 2)

        totals = session.counts(state, cur, today)
        if log["finished_on_day"] is None and totals["completed"] == totals["total"]:
            log["finished_on_day"] = n
        log["sessions"] += 1

    log["still_waiting"] = sorted(first_due_at)
    log["final_counts"] = session.counts(state, cur, START + timedelta(days=DAYS - 1))
    log["final_mode"] = session.build(state, cur, START + timedelta(days=DAYS))["mode"]
    return log


class IdealisedLearner(unittest.TestCase):
    """`longest_wait` counts sessions: 1 = served in the first session it was due."""

    def check(self, goal, weekdays):
        log = simulate(goal, weekdays)
        label = "goal %d, %d days a week" % (goal, len(weekdays))
        self.assertLessEqual(log["longest_wait"], 2, label + ": a due review waited too long")
        self.assertEqual(log["relocked"], [], label)
        self.assertEqual(log["unheld_completed"], [], label)
        self.assertIsNotNone(log["finished_on_day"], label + ": did not finish in 180 days")
        self.assertEqual(log["final_counts"]["completed"], 30, label)
        self.assertEqual(log["final_counts"]["locked"], 0, label)
        self.assertEqual(log["final_mode"], "finished", label)
        self.assertEqual(log["over_budget_sessions"], 0, label)
        # Reviews keep coming after the last new concept (every concept is
        # reviewed about four times in the period), and none is left hanging.
        self.assertGreaterEqual(log["reviews_served"], 3 * 30, label)
        self.assertEqual(log["still_waiting"], [], label)
        return log

    def test_default_goal_studying_every_day(self):
        log = self.check(30, EVERY_DAY)
        self.assertEqual(log["longest_wait"], 1)       # every review on the day it is due
        self.assertLessEqual(log["finished_on_day"], 35)

    def test_default_goal_four_days_a_week(self):
        log = self.check(30, FOUR_DAYS_A_WEEK)
        self.assertLessEqual(log["finished_on_day"], 60)

    def test_longer_goals(self):
        for goal in (45, 60):
            for weekdays in (EVERY_DAY, FOUR_DAYS_A_WEEK):
                self.check(goal, weekdays)

    def test_fifteen_minute_goal_finishes_without_relocking(self):
        # One review slot a session is not enough to serve every review within
        # two sessions (the backlog is cleared in catch-up bursts instead), so
        # only the outcomes that protect the learner are asserted here.
        for weekdays in (EVERY_DAY, FOUR_DAYS_A_WEEK):
            log = simulate(15, weekdays)
            self.assertEqual(log["relocked"], [])
            self.assertIsNotNone(log["finished_on_day"])
            self.assertEqual(log["final_counts"]["completed"], 30)
            self.assertGreater(log["longest_wait"], 2)


class GoodButImperfectLearner(unittest.TestCase):
    """8 of 10 on every first quiz: under the gate, so each concept returns next day."""

    def test_first_quiz_at_eight_of_ten_is_not_yet_held(self):
        self.assertLess(mastery.composite([mastery.entry(*a) for a in EIGHT_OF_TEN]), C.GATE)

    def test_still_finishes_and_nothing_relocks(self):
        for weekdays in (EVERY_DAY, FOUR_DAYS_A_WEEK):
            log = simulate(30, weekdays, first_quiz=EIGHT_OF_TEN)
            self.assertEqual(log["relocked"], [])
            self.assertIsNotNone(log["finished_on_day"])
            self.assertEqual(log["final_counts"]["completed"], 30)
            self.assertEqual(log["still_waiting"], [])


if __name__ == "__main__":
    unittest.main()
