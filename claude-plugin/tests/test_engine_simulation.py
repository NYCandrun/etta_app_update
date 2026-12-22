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

Two more kinds of learner, added with the audit of 1.14:

  placed (PlacedLearner, C345): the same two learners after a passed test-out on the algebra
      capstone, which places all of algebra. Only a learner with placed concepts ever needs a
      check, so only these runs reach the plan's rules about checks (the check before a new
      concept, the check that comes alone, the next candidate that takes the free slot, the
      reviews that fill the goal when the new concept waits). The promises are checked for
      them too, and PLACED_LESSONS pins how many lessons each takes in MIN_DAYS days.
      session.PLAN_RULES is the table of those rules; docs/design/PLAN.md says what these
      runs found.
  forgetting (ForgettingLearners, C353): the two learners above answer as well after a month
      as after a day. A forgetting learner's chance of a right answer falls with the time
      since the concept was last quizzed (`chance`; the model and its three numbers are
      ASSUMED, not measured on real learners). The strong and the struggling one give the two
      ends of session.REAL_LEARNER_RANGE_30, the range pace() quotes beside the 80% figure.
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

# A learner who forgets. ASSUMED, not measured: what is known fades by the same share over
# each scheduled interval, down to the chance of a right answer on something wholly forgotten.
#   chance = FORGET_FLOOR + (fresh - FORGET_FLOOR) * FORGET_HOLD ** (days since the last quiz / interval)
Forgetting = collections.namedtuple("Forgetting", "fresh")     # fresh: the chance on the day of a quiz
FORGET_FLOOR = 0.3                    # the chance of a right answer on something wholly forgotten
FORGET_HOLD = 0.9                     # the share still known one scheduled interval after the last quiz
STRONG = Forgetting(0.9)
STRUGGLING = Forgetting(0.7)
RANGE_GOAL, RANGE_WEEK = 30, FOUR_DAYS_A_WEEK     # the schedule session.REAL_LEARNER_RANGE_30 is quoted for
RANGE_SEEDS = (1, 2, 3, 4, 5, 6)      # each end of the range is the mean over these runs
RANGE_SLACK = 2                       # concepts an end may differ by, where PACE_TOLERANCE of it is less

WAIT_LIMIT = {1.0: 2, PASSING: 3, STRONG: 3, STRUGGLING: 3}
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
    """This learner's chance of a right answer on `cid` today: the number itself for a learner
    who never forgets, and for a Forgetting one the model above."""
    if not isinstance(learner, Forgetting):
        return learner
    row = state["concepts"].get(cid) or {}
    if not row.get("last_attempt"):
        return learner.fresh
    days = (today - date.fromisoformat(row["last_attempt"])).days
    held = FORGET_HOLD ** (days / float(max(1, row.get("interval") or 1)))
    return FORGET_FLOOR + (learner.fresh - FORGET_FLOOR) * held


def place(state, cur, rng):
    """The placed learner's start: a passed test-out on PLACED_SUBJECT's capstone, which places
    every concept of the subject (placement.credit_subject), recorded on the first day."""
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
    """simulate(), remembered for the whole module: the promise tests and the pace table
    read the same runs, so each schedule is simulated once."""
    key = (goal, tuple(weekdays), p_right, seed, max_days, placed)
    if key not in _RUNS:
        _RUNS[key] = simulate(cur, goal, weekdays, p_right, seed, max_days, placed)
    return _RUNS[key]


def simulate(cur, goal, weekdays, p_right, seed, max_days=None, placed=False):
    """One learner, day by day. `p_right` is the chance of a right answer, or a Forgetting
    learner; `placed` starts the learner with a whole subject placed (see `place`)."""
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
        self.assertEqual(log["over_limit"] + log["over_with_check"], [],
                         label + ": (d) plans longer than goal + NEW_MINUTES")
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


# Lessons the placed learner takes in MIN_DAYS days, by goal and week: (always right, 80% right),
# from this file's own runs. A change to a rule of the plan that moves one of them by more than
# PACE_TOLERANCE fails PlacedLearner, as SIMULATED_PACE does for the learner who starts from nothing.
PLACED_LESSONS = {
    15: {"every_day": (163, 54), "four_days": (90, 40)},
    30: {"every_day": (277, 87), "four_days": (150, 49)},
    45: {"every_day": (301, 153), "four_days": (184, 85)},
    60: {"every_day": (470, 153), "four_days": (249, 78)},
}
# What the plan's rules about checks leave in a plan, and the rules a struggling learner meets:
# each must show in at least one of the placed learner's runs (the keys are simulate's counts).
RULES_REACHED = ("checks", "checks_alone", "stand_ins", "reviews_fill", "consolidate", "weekly_new",
                 "catch_up")


class PlacedLearner(unittest.TestCase):
    """C345: the same promises for a learner who starts with a subject placed, the only kind of
    learner the plan's rules about checks apply to, and the lessons such a learner takes.

    Promise (d) is checked as far as it holds. These runs found that it does not always hold:
    a plan that holds a check can be longer than goal + NEW_MINUTES (docs/design/PLAN.md,
    "Where the rules contradict each other"; tests/test_engine_session.py pins the smallest
    case). The owner has not decided which rule gives way, so nothing was changed, and this
    test holds such a plan to one check's minutes over the limit.
    """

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
        # Why the placed learner is needed: without one, the rules about checks are never run.
        log = run(real_curriculum(), 30, FOUR_DAYS_A_WEEK, PASSING, 304)
        self.assertEqual((log["checks"], log["checks_alone"], log["stand_ins"], log["reviews_fill"]),
                         (0, 0, 0, 0))


class ForgettingLearners(unittest.TestCase):
    """C353: the range pace() quotes for learners who forget between sittings
    (session.REAL_LEARNER_RANGE_30) is what this file's forgetting learners give, and the
    scheduling promises hold for them too."""

    def logs(self, learner):
        return [run(real_curriculum(), RANGE_GOAL, RANGE_WEEK, learner, seed, max_days=MIN_DAYS)
                for seed in RANGE_SEEDS]

    def test_the_quoted_range_is_what_the_two_learners_complete(self):
        self.assertEqual((RANGE_GOAL, len(RANGE_WEEK)),
                         (session.REAL_LEARNER_GOAL, session.PACE_FOUR_DAYS))
        low, high = session.REAL_LEARNER_RANGE_30
        for learner, quoted in ((STRUGGLING, low), (STRONG, high)):
            runs = [log["completed"] for log in self.logs(learner)]
            mean = sum(runs) / float(len(runs))
            self.assertLessEqual(abs(quoted - mean), max(RANGE_SLACK, PACE_TOLERANCE * mean),
                                 "%r: pace() says %d concepts, the runs %r (mean %.1f)"
                                 % (learner, quoted, runs, mean))

    def test_forgetting_costs_concepts(self):
        # The model does something: the struggling learner completes fewer concepts than the
        # learner who is right four times in five and never forgets, in every run.
        never_forgets = run(real_curriculum(), RANGE_GOAL, RANGE_WEEK, PASSING,
                            RANGE_GOAL * 10 + len(RANGE_WEEK))["completed"]
        for log in self.logs(STRUGGLING):
            self.assertLess(log["completed"], never_forgets)

    def test_the_promises_hold_for_learners_who_forget(self):
        for learner in (STRONG, STRUGGLING):
            for seed, log in zip(RANGE_SEEDS, self.logs(learner)):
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
