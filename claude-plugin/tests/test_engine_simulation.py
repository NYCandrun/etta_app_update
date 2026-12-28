"""Five promises of the daily plan, simulated on the real curriculum.

An always-right learner and one right 80% of the time do everything in each day's plan, at several goals and weeks.
PlacedLearner and ForgettingLearners add two more kinds of learner. The monthly milestone is never taken, which leaves
every plan's queue as it is. At every sitting:
  (a) no due review waits more than WAIT_LIMIT sittings (1: served at the first sitting at which it is due)
  (b) a sitting with anything due serves at least one review
  (c) the always-right learner finishes the whole curriculum
  (d) estimated minutes never exceed goal + NEW_MINUTES
  (e) nothing the learner has started ever shows as locked

The same runs check session.SIMULATED_PACE, the figures pace() quotes to the learner.
"""

import collections
import os
import random
import unittest
from datetime import date, timedelta

import _paths
from test_engine_support import make_state
from ettalib import constants as C
from ettalib import curriculum, mastery, placement, session, sm2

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
CHECK_QUIZ = (C.QUIZ_KINDS["check"][0], C.CHECK_TRANSFER_MAX)
TESTOUT_QUIZ = (C.QUIZ_KINDS["testout"][0], 2)
PLACED_SUBJECT = "algebra"            # the placed learner passed a test-out on this subject's capstone

# A learner who forgets. The model and its numbers are assumed, not measured.
#   chance = FORGET_FLOOR + (fresh - FORGET_FLOOR) * FORGET_HOLD ** (days since the last quiz / interval)
Forgetting = collections.namedtuple("Forgetting", "fresh")     # fresh: the chance on the day of a quiz
FORGET_FLOOR = 0.3                    # the chance of a right answer on something wholly forgotten
FORGET_HOLD = 0.9                     # the share still known one scheduled interval after the last quiz
STRONG = Forgetting(0.9)
STRUGGLING = Forgetting(0.7)
FORGET_GOAL, FORGET_WEEK = 30, FOUR_DAYS_A_WEEK      # the forgetting learners' schedule
FORGET_SEEDS = (1, 2, 3, 4, 5, 6)

WAIT_LIMIT = {1.0: 3, PASSING: 3, STRONG: 3, STRUGGLING: 3}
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


def chance(learner, state, cid, today):
    """The chance of a right answer on `cid` today; `learner` is that chance itself, or a Forgetting."""
    if not isinstance(learner, Forgetting):
        return learner
    row = state["concepts"].get(cid) or {}
    if not row.get("last_attempt"):
        return learner.fresh
    days = (today - date.fromisoformat(row["last_attempt"])).days
    held = FORGET_HOLD ** (days / float(max(1, row.get("interval") or 1)))
    return FORGET_FLOOR + (learner.fresh - FORGET_FLOOR) * held


def place(state, cur, rng):
    """Start with a passed test-out on PLACED_SUBJECT's capstone, which places every concept of the subject."""
    capstone = [cid for cid in cur.ids()
                if cur.domain(cid) == PLACED_SUBJECT and cur.kind(cid) == "capstone"][0]
    placement.credit_subject(state, cur, capstone, START)
    record(state, capstone, START, "testout", answers(rng, 1.0, TESTOUT_QUIZ))


def record(state, cid, today, kind, given):
    row = session.learner_row(state, cid)
    window = row["window"]
    for correct, transfer in given:
        window = mastery.push_window(window, correct, transfer)
    score = mastery.composite(window)
    n_correct = sum(1 for correct, _ in given if correct)
    if session.one_pass_completes(row) and sm2.is_pass(n_correct, len(given), share=kind == "mixed"):
        score = max(score, C.GATE)                                    # as quizflow keeps it
    if mastery.at_gate(score):
        row["completed_on"] = row.get("completed_on") or today.isoformat()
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


def run(cur, goal, weekdays, p_right, seed, max_days=None, placed=False):
    """simulate(), with each schedule run once for the whole module."""
    key = (goal, tuple(weekdays), p_right, seed, max_days, placed)
    if key not in _RUNS:
        _RUNS[key] = simulate(cur, goal, weekdays, p_right, seed, max_days, placed)
    return _RUNS[key]


def simulate(cur, goal, weekdays, p_right, seed, max_days=None, placed=False):
    """One learner, day by day. `p_right` is the chance of a right answer, or a Forgetting."""
    rng = random.Random(seed)
    state = make_state(goal=goal, new_per_session=C.NEW_PER_SESSION_DEFAULT,
                       days_per_week=len(weekdays))
    if placed:
        place(state, cur, rng)
    always_right = p_right == 1.0
    total = len(cur.ids())
    max_days = max_days or max(MIN_DAYS, MAX_DAYS_PER_CONCEPT * total)
    first_due = {}          # by concept: index of the first sitting at which it was due
    log = {"longest_wait": 0, "no_review": [], "over_limit": [], "over_with_check": [], "locked": [],
           "bad_count": [], "finished_on_day": None, "sittings": 0, "reviews": 0, "days": 0,
           "catch_up": 0, "new": 0, "consolidate": 0, "weekly_new": 0, "checks": 0,
           "checks_alone": 0, "stand_ins": 0, "reviews_fill": 0}

    for n in range(max_days):
        if n >= MIN_DAYS and (not always_right or log["finished_on_day"] is not None):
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
        checks = [item for item in plan["queue"] if item["kind"] == "check"]
        served = [item for item in plan["queue"]
                  if item["kind"] in session.REVIEW_KINDS and item["kind"] != "check"]

        if due and not served:                                              # (b)
            log["no_review"].append(today.isoformat())
        if plan["estimated_minutes"] > goal + C.NEW_MINUTES:                # (d)
            log["over_with_check" if checks else "over_limit"].append(
                (today.isoformat(), plan["estimated_minutes"]))
        if plan["n_due_total"] != len(due) or plan["n_new"] > C.NEW_PER_SESSION_DEFAULT:
            log["bad_count"].append(today.isoformat())
        for cid, info in session.statuses(state, cur, today, ids=started(state)).items():
            if info["status"] == "locked":                                  # (e)
                log["locked"].append((today.isoformat(), cid))
        log["catch_up"] += plan["mode"] == "catch_up"
        log["new"] += plan["n_new"]
        log["consolidate"] += bool(plan.get("consolidate"))
        log["weekly_new"] += "weekly_new" in plan
        log["checks"] += len(checks)
        alone = any(item.get("alone") for item in checks)
        log["checks_alone"] += alone
        log["stand_ins"] += any("waits for its check" in item["why"] for item in plan["queue"])
        log["reviews_fill"] += alone and plan["n_new"] == 0 and plan["mode"] != "catch_up"
        if log["finished_on_day"] is None and plan["mode"] in ("finished", "maintenance"):
            log["finished_on_day"] = n                                      # (c)

        for item in plan["queue"]:
            cid = item["id"]
            p_today = chance(p_right, state, cid, today)
            if item["kind"] == "check":
                record(state, cid, today, "check", answers(rng, p_today, CHECK_QUIZ))
                state["concepts"][cid]["checked_on"] = today.isoformat()   # as quizflow keeps it
            elif item["kind"] in session.REVIEW_KINDS:
                log["longest_wait"] = max(log["longest_wait"], index - first_due.pop(cid) + 1)
                log["reviews"] += 1
                if item.get("in_mixed"):
                    record(state, cid, today, "mixed", answers(rng, p_today, MIXED_SHARE))
                else:
                    record(state, cid, today, "review", answers(rng, p_today, REVIEW_QUIZ))
            else:
                state["concepts"].setdefault(cid, {})["lesson_done"] = today.isoformat()
                record(state, cid, today, "standard", answers(rng, p_today, STANDARD_QUIZ))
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
        self.assertEqual(log["over_limit"] + log["over_with_check"], [],
                         label + ": (d) plans longer than goal + NEW_MINUTES")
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
    """Once or twice a week: the promises except (c), since the whole curriculum would take years, and a learner who
    keeps that rhythm is not treated as returning from a break."""

    def check(self, goal, weekdays, p_right):
        cur = real_curriculum()
        seed = goal * 10 + len(weekdays)
        log = run(cur, goal, weekdays, p_right, seed, max_days=MIN_DAYS)
        label = "goal %d, %d days a week, %d%% right (seed %d)" % (
            goal, len(weekdays), int(p_right * 100), seed)
        self.assertLessEqual(log["longest_wait"], WAIT_LIMIT[p_right],
                             label + ": (a) a due review waited too many sittings")
        self.assertEqual(log["no_review"], [], label + ": (b) sittings with reviews due but none served")
        self.assertEqual(log["over_limit"] + log["over_with_check"], [],
                         label + ": (d) plans longer than goal + NEW_MINUTES")
        self.assertEqual(log["locked"], [], label + ": (e) started concepts shown as locked")
        self.assertEqual(log["bad_count"], [], label + ": plan counts disagree with the due list")
        if p_right >= 1.0:
            # Two reviews are a backlog at 15 minutes; a week's reviews never are from 30 minutes up.
            self.assertGreaterEqual(log["new"], log["sittings"] // 2, label + ": too little new material")
            if goal >= 30:
                self.assertEqual(log["catch_up"], 0, label + ": catch-up while keeping the chosen rhythm")
                self.assertGreaterEqual(log["new"], log["sittings"], label + ": too little new material")
        else:
            self.assertGreater(log["completed"], 0, label + ": learned nothing")
        return log


# Lessons the placed learner takes in MIN_DAYS days, by goal and week: (always right, 80% right).
# From this file's own runs; each must stay within PACE_TOLERANCE.
PLACED_LESSONS = {
    15: {"every_day": (163, 82), "four_days": (93, 46)},
    30: {"every_day": (282, 143), "four_days": (155, 75)},
    45: {"every_day": (302, 217), "four_days": (183, 118)},
    60: {"every_day": (471, 241), "four_days": (251, 141)},
}
# Counts in simulate's log that must be above zero in at least one of the placed learner's runs.
RULES_REACHED = ("checks", "checks_alone", "stand_ins", "reviews_fill", "consolidate", "weekly_new",
                 "catch_up")


class PlacedLearner(unittest.TestCase):
    """Only a learner with placed concepts ever gets a check.

    Promise (d) does not always hold for them: a plan with a check may run over by that check's minutes."""

    def log(self, goal, week, p_right):
        weekdays = PACE_WEEKS[week]
        return run(real_curriculum(), goal, weekdays, p_right, goal * 10 + len(weekdays),
                   max_days=MIN_DAYS, placed=True)

    def check(self, goal, week, p_right):
        log = self.log(goal, week, p_right)
        label = "placed learner, goal %d, %s, %d%% right" % (goal, week, int(p_right * 100))
        self.assertLessEqual(log["longest_wait"], WAIT_LIMIT[p_right],
                             label + ": (a) a due review waited too many sittings")
        self.assertEqual(log["no_review"], [], label + ": (b) sittings with reviews due but none served")
        self.assertEqual(log["over_limit"], [],
                         label + ": (d) plans without a check longer than goal + NEW_MINUTES")
        self.assertEqual([entry for entry in log["over_with_check"]
                          if entry[1] > goal + C.NEW_MINUTES + C.REVIEW_MINUTES], [],
                         label + ": plans with a check more than the check's minutes over the limit")
        self.assertEqual(log["locked"], [], label + ": (e) started concepts shown as locked")
        self.assertEqual(log["bad_count"], [], label + ": plan counts disagree with the due list")
        self.assertGreater(log["checks"], 0, label + ": no placed concept was ever checked")
        pinned = PLACED_LESSONS[goal][week][0 if p_right >= 1.0 else 1]
        self.assertLessEqual(abs(pinned - log["new"]), PACE_TOLERANCE * log["new"],
                             label + ": PLACED_LESSONS says %d lessons, the run %d" % (pinned, log["new"]))

    def test_every_rule_about_checks_is_reached(self):
        reached = dict.fromkeys(RULES_REACHED, 0)
        for goal in GOALS:
            for week in sorted(PACE_WEEKS):
                for p_right in (1.0, PASSING):
                    log = self.log(goal, week, p_right)
                    for rule in RULES_REACHED:
                        reached[rule] += log[rule]
        self.assertEqual([rule for rule in RULES_REACHED if not reached[rule]], [],
                         "rules of the plan that no placed learner's run reached")

    def test_a_learner_with_nothing_placed_never_meets_a_check(self):
        log = run(real_curriculum(), 30, FOUR_DAYS_A_WEEK, PASSING, 304)
        self.assertEqual((log["checks"], log["checks_alone"], log["stand_ins"], log["reviews_fill"]),
                         (0, 0, 0, 0))


class ForgettingLearners(unittest.TestCase):

    def logs(self, learner):
        return [run(real_curriculum(), FORGET_GOAL, FORGET_WEEK, learner, seed, max_days=MIN_DAYS)
                for seed in FORGET_SEEDS]

    def test_forgetting_costs_concepts(self):
        never_forgets = run(real_curriculum(), FORGET_GOAL, FORGET_WEEK, PASSING,
                            FORGET_GOAL * 10 + len(FORGET_WEEK))["completed"]
        for log in self.logs(STRUGGLING):
            self.assertLess(log["completed"], never_forgets)

    def test_the_promises_hold_for_learners_who_forget(self):
        for learner in (STRONG, STRUGGLING):
            for seed, log in zip(FORGET_SEEDS, self.logs(learner)):
                label = "%r, seed %d" % (learner, seed)
                self.assertLessEqual(log["longest_wait"], WAIT_LIMIT[learner],
                                     label + ": (a) a due review waited too many sittings")
                self.assertEqual(log["no_review"], [], label + ": (b)")
                self.assertEqual(log["over_limit"] + log["over_with_check"], [], label + ": (d)")
                self.assertEqual(log["locked"], [], label + ": (e)")
                self.assertEqual(log["bad_count"], [], label)


def _add_tests():
    for week in sorted(PACE_WEEKS):
        for goal in GOALS:
            for p_right, who in ((1.0, "always_right"), (PASSING, "eighty_percent")):
                def test(self, goal=goal, week=week, p_right=p_right):
                    self.check(goal, week, p_right)
                name = "test_%s_goal_%d_%s" % (who, goal, week)
                test.__name__ = name
                setattr(PlacedLearner, name, test)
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
