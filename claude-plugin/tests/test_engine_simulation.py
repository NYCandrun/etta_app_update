"""SPEC-2 2.3: the session rule's five promises, simulated on the real curriculum.

For goals of 15, 30, 45 and 60 minutes, studying every day or four days a week,
two learners do everything in each day's plan for at least MIN_DAYS days
(SparseWeeks: also once and twice a week, for MIN_DAYS days):

  always right   every answer correct; runs on until the whole curriculum is done
  80% right      each answer correct with probability 0.8 (a fixed seed per run)

Each quiz is recorded the way quizflow records it: the answers go into the
window, mastery is recomputed, one SM-2 update, and the quiz is added to
`recent` (a mixed sheet's share with the "passed" mark quizflow writes on it,
since a share may pass with one slip). A review in the plan's mixed sheet is
MIXED_QUESTIONS_PER_CONCEPT plain questions; any other review is a review quiz
with one transfer question; a new concept is a lesson and then a standard quiz
with two transfer questions. The learner never takes the monthly milestone
(the plan prices it, and counts it only when it fits beside everything else, so
not taking it leaves every plan's queue as it is).

The promises, checked at every sitting:
  (a) no due review waits more than two sittings (three for the 80% learner):
      a review is counted from the first sitting at which it is due, so a
      wait of 1 means it was served at that sitting
  (b) a sitting with anything due serves at least one review
  (c) the always-right learner finishes the whole curriculum
  (d) estimated minutes never exceed goal + NEW_MINUTES
  (e) nothing the learner has started ever shows as locked

Only properties are asserted: the curriculum's size and content may change.

The same runs check session.SIMULATED_PACE, the figures pace() quotes to the learner
(years the always-right learner needs for the whole course, concepts the 80% learner
completes in MIN_DAYS days): each must stay within PACE_TOLERANCE of a fresh run, so the
figures cannot drift when the plan's rules change.
"""

import os
import random
import unittest
from datetime import date, timedelta

import _paths
from test_engine_support import make_state
from ettalib import constants as C
from ettalib import curriculum, mastery, session, sm2

START = date(2027, 1, 4)              # a Monday
MIN_DAYS = 300
# The always-right learner must finish well before this many days per concept;
# the slowest configuration (15 minutes, four days a week) needs about 5.
MAX_DAYS_PER_CONCEPT = 8
GOALS = (15, 30, 45, 60)
EVERY_DAY = (0, 1, 2, 3, 4, 5, 6)
FOUR_DAYS_A_WEEK = (0, 1, 3, 5)       # Mon, Tue, Thu, Sat
TWICE_A_WEEK = (1, 4)                 # Tue, Fri
ONCE_A_WEEK = (5,)                    # Sat
PASSING = 0.8                         # the imperfect learner's chance of a right answer

# (questions, of which transfer questions) per quiz the learner takes
STANDARD_QUIZ = (C.QUIZ_KINDS["standard"][0], 2)
REVIEW_QUIZ = (C.QUIZ_KINDS["review"][0], 1)
MIXED_SHARE = (C.MIXED_QUESTIONS_PER_CONCEPT, 0)
WAIT_LIMIT = {1.0: 2, PASSING: 3}
PACE_TOLERANCE = 0.15                 # how far a SIMULATED_PACE figure may be from a fresh run
PACE_WEEKS = {"every_day": EVERY_DAY, "four_days": FOUR_DAYS_A_WEEK}

_REAL = []
_RUNS = {}


def real_curriculum():
    """The shipped curriculum, loaded once for the whole module."""
    if not _REAL:
        _REAL.append(curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum")))
    return _REAL[0]


def answers(rng, p_right, shape):
    n, n_transfer = shape
    return [(p_right >= 1.0 or rng.random() < p_right, i >= n - n_transfer) for i in range(n)]


def record(state, cid, today, kind, given):
    row = session.learner_row(state, cid)
    window = row["window"]
    for correct, transfer in given:
        window = mastery.push_window(window, correct, transfer)
    score = mastery.composite(window)
    n_correct = sum(1 for correct, _ in given if correct)
    fields, _ = sm2.update_etta2(row, n_correct, len(given), None, today, score, share=kind == "mixed")
    row.update(fields)
    row["window"] = window
    row["mastery"] = score
    quiz = {"date": today.isoformat(), "kind": kind,
            "percent": int(100.0 * n_correct / len(given) + 0.5)}
    if kind == "mixed":
        quiz["passed"] = sm2.share_passed(n_correct, len(given))     # as quizflow writes it
    session.push_recent(row, quiz)                                    # as quizflow keeps it
    state["concepts"][cid] = row


def started(state):
    return [cid for cid, row in state["concepts"].items()
            if row.get("attempts", 0) > 0 or row.get("lesson_started") or row.get("lesson_done")]


def run(cur, goal, weekdays, p_right, seed, max_days=None):
    """simulate(), remembered for the whole module: the promise tests and the pace table
    read the same runs, so each schedule is simulated once."""
    key = (goal, tuple(weekdays), p_right, seed, max_days)
    if key not in _RUNS:
        _RUNS[key] = simulate(cur, goal, weekdays, p_right, seed, max_days)
    return _RUNS[key]


def simulate(cur, goal, weekdays, p_right, seed, max_days=None):
    rng = random.Random(seed)
    state = make_state(goal=goal, new_per_session=C.NEW_PER_SESSION_DEFAULT,
                       days_per_week=len(weekdays))
    total = len(cur.ids())
    max_days = max_days or max(MIN_DAYS, MAX_DAYS_PER_CONCEPT * total)
    first_due = {}          # by concept: index of the first sitting at which it was due
    log = {"longest_wait": 0, "no_review": [], "over_limit": [], "locked": [], "bad_count": [],
           "finished_on_day": None, "sittings": 0, "reviews": 0, "days": 0, "catch_up": 0,
           "new": 0}

    for n in range(max_days):
        if n >= MIN_DAYS and (p_right < 1.0 or log["finished_on_day"] is not None):
            break
        today = START + timedelta(days=n)
        log["days"] = n + 1
        if today.weekday() not in weekdays:
            continue
        index = log["sittings"]
        plan = session.build(state, cur, today)
        due = session.due_reviews(state, cur, today)
        for cid in due:
            first_due.setdefault(cid, index)
        served = [item for item in plan["queue"] if item["kind"] in session.REVIEW_KINDS]

        if due and not served:                                              # (b)
            log["no_review"].append(today.isoformat())
        if plan["estimated_minutes"] > goal + C.NEW_MINUTES:                # (d)
            log["over_limit"].append((today.isoformat(), plan["estimated_minutes"]))
        if plan["n_due_total"] != len(due) or plan["n_new"] > C.NEW_PER_SESSION_DEFAULT:
            log["bad_count"].append(today.isoformat())
        for cid, info in session.statuses(state, cur, today, ids=started(state)).items():
            if info["status"] == "locked":                                  # (e)
                log["locked"].append((today.isoformat(), cid))
        log["catch_up"] += plan["mode"] == "catch_up"
        log["new"] += plan["n_new"]
        if log["finished_on_day"] is None and plan["mode"] in ("finished", "maintenance"):
            log["finished_on_day"] = n                                      # (c)

        for item in plan["queue"]:
            cid = item["id"]
            if item["kind"] in session.REVIEW_KINDS:
                log["longest_wait"] = max(log["longest_wait"], index - first_due.pop(cid) + 1)
                log["reviews"] += 1
                if item.get("in_mixed"):
                    record(state, cid, today, "mixed", answers(rng, p_right, MIXED_SHARE))
                else:
                    record(state, cid, today, "review", answers(rng, p_right, REVIEW_QUIZ))
            else:
                state["concepts"].setdefault(cid, {})["lesson_done"] = today.isoformat()
                record(state, cid, today, "standard", answers(rng, p_right, STANDARD_QUIZ))
        state["streak"]["last_active"] = today.isoformat()
        # a review still waiting after this sitting has waited through it
        for since in first_due.values():
            log["longest_wait"] = max(log["longest_wait"], index - since + 2)
        log["sittings"] += 1

    last = START + timedelta(days=log["days"] - 1)
    log["completed"] = sum(1 for info in session.statuses(state, cur, last).values()
                           if info["status"] == "completed")
    log["total"] = total
    return log


class Properties(unittest.TestCase):
    """One test per learner, goal and week; each simulates one learner end to end."""

    def check(self, goal, weekdays, p_right):
        cur = real_curriculum()
        seed = goal * 10 + len(weekdays)
        log = run(cur, goal, weekdays, p_right, seed)
        label = "goal %d, %d days a week, %d%% right (seed %d)" % (
            goal, len(weekdays), int(p_right * 100), seed)
        self.assertGreaterEqual(log["days"], MIN_DAYS, label)
        self.assertLessEqual(log["longest_wait"], WAIT_LIMIT[p_right],
                             label + ": (a) a due review waited too many sittings")
        self.assertEqual(log["no_review"], [], label + ": (b) sittings with reviews due but none served")
        self.assertEqual(log["over_limit"], [], label + ": (d) plans longer than goal + NEW_MINUTES")
        self.assertEqual(log["locked"], [], label + ": (e) started concepts shown as locked")
        self.assertEqual(log["bad_count"], [], label + ": plan counts disagree with the due list")
        self.assertGreater(log["reviews"], 0, label)
        if p_right >= 1.0:
            self.assertIsNotNone(log["finished_on_day"],
                                 label + ": (c) did not finish in %d days" % log["days"])
            self.assertEqual(log["completed"], log["total"], label + ": (c) not everything completed")
        else:
            self.assertGreater(log["completed"], 0, label + ": learned nothing")
        return log


class SimulatedPaceTable(unittest.TestCase):
    """Every figure in session.SIMULATED_PACE is within PACE_TOLERANCE of a fresh run of the
    same schedule (the runs the promise tests above use)."""

    def test_the_table_covers_every_schedule(self):
        self.assertEqual(sorted(session.SIMULATED_PACE), list(GOALS))
        for goal in GOALS:
            self.assertEqual(sorted(session.SIMULATED_PACE[goal]), sorted(PACE_WEEKS), goal)
        self.assertEqual(session.PACE_SIMULATED_DAYS, MIN_DAYS)

    def test_every_figure_matches_the_simulation(self):
        cur = real_curriculum()
        for goal in GOALS:
            for week, weekdays in sorted(PACE_WEEKS.items()):
                years, concepts = session.SIMULATED_PACE[goal][week]
                seed = goal * 10 + len(weekdays)
                with self.subTest(goal=goal, week=week):
                    right = run(cur, goal, weekdays, 1.0, seed)
                    simulated_years = right["finished_on_day"] / float(session.PACE_YEAR_DAYS)
                    self.assertLessEqual(abs(years - simulated_years), PACE_TOLERANCE * simulated_years,
                                         "always right: the table says %s years, the run %.2f"
                                         % (years, simulated_years))
                    completed = run(cur, goal, weekdays, PASSING, seed)["completed"]
                    self.assertLessEqual(abs(concepts - completed), PACE_TOLERANCE * completed,
                                         "four in five right: the table says %d concepts, the run %d"
                                         % (concepts, completed))


class SparseWeeks(unittest.TestCase):
    """Once or twice a week (days_per_week 1 and 2, accepted settings): the same promises
    (a), (b), (d), (e) over MIN_DAYS, and a learner keeping that rhythm is not treated as
    returning from a break: the always-right learner starts new material at least every
    other sitting, and from 30 minutes up is never in catch-up and starts something new
    every sitting. (c) is not asserted: the whole curriculum takes years."""

    def check(self, goal, weekdays, p_right):
        cur = real_curriculum()
        seed = goal * 10 + len(weekdays)
        log = run(cur, goal, weekdays, p_right, seed, max_days=MIN_DAYS)
        label = "goal %d, %d days a week, %d%% right (seed %d)" % (
            goal, len(weekdays), int(p_right * 100), seed)
        self.assertLessEqual(log["longest_wait"], WAIT_LIMIT[p_right],
                             label + ": (a) a due review waited too many sittings")
        self.assertEqual(log["no_review"], [], label + ": (b) sittings with reviews due but none served")
        self.assertEqual(log["over_limit"], [], label + ": (d) plans longer than goal + NEW_MINUTES")
        self.assertEqual(log["locked"], [], label + ": (e) started concepts shown as locked")
        self.assertEqual(log["bad_count"], [], label + ": plan counts disagree with the due list")
        if p_right >= 1.0:
            # at 15 minutes two reviews are a real backlog; from 30 minutes up, a week's
            # reviews never are for this learner
            self.assertGreaterEqual(log["new"], log["sittings"] // 2, label + ": too little new material")
            if goal >= 30:
                self.assertEqual(log["catch_up"], 0, label + ": catch-up while keeping the chosen rhythm")
                self.assertGreaterEqual(log["new"], log["sittings"], label + ": too little new material")
        else:
            self.assertGreater(log["completed"], 0, label + ": learned nothing")
        return log


def _add_tests():
    for goal in GOALS:
        for weekdays, week in ((EVERY_DAY, "daily"), (FOUR_DAYS_A_WEEK, "four_days_a_week")):
            for p_right, who in ((1.0, "always_right"), (PASSING, "eighty_percent")):
                def test(self, goal=goal, weekdays=weekdays, p_right=p_right):
                    self.check(goal, weekdays, p_right)
                name = "test_%s_goal_%d_%s" % (who, goal, week)
                test.__name__ = name
                setattr(Properties, name, test)
        for weekdays, week in ((TWICE_A_WEEK, "twice_a_week"), (ONCE_A_WEEK, "once_a_week")):
            for p_right, who in ((1.0, "always_right"), (PASSING, "eighty_percent")):
                def test(self, goal=goal, weekdays=weekdays, p_right=p_right):
                    self.check(goal, weekdays, p_right)
                name = "test_%s_goal_%d_%s" % (who, goal, week)
                test.__name__ = name
                setattr(SparseWeeks, name, test)


_add_tests()


if __name__ == "__main__":
    unittest.main()
