"""The learner folders the scenarios start from, each made by the engine's own commands.

A starting folder is a function that is given the behavior lock's Tutor (see
../behavior_lock/lockkit/play.py) and plays the learner's past with it: init, placement,
lessons, quizzes. The engine that plays it is the one in the plugin under test, so a folder
always has that version's format.

The tutor under test runs the engine on the real clock (it must never pass --now), so the past
is laid out backward from the moment the run starts: `ago(t, days=5)` moves the lock's clock to
that long before now. The same engine, starting folder and moment always give the same folder;
nothing in it is random (the lock's pins fix the random bytes and the hash seed).
"""

import os
import shutil
import sys
from datetime import timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK_DIR = os.path.join(os.path.dirname(os.path.dirname(HERE)), "behavior_lock")
if LOCK_DIR not in sys.path:
    sys.path.insert(0, LOCK_DIR)

from lockkit.play import Tutor  # noqa: E402
from lockkit.quizkit import wrong  # noqa: E402
from lockkit.sandbox import Sandbox  # noqa: E402

from . import questions  # noqa: E402

STARTS = {}


class StartFailed(Exception):
    """The engine did not do what the starting folder needs."""


def start(name):
    def register(function):
        STARTS[name] = function
        return function
    return register


def build(name, scripts_dir, now, target, parent=None):
    """Make the starting folder `name` with the engine in `scripts_dir`, as it stands at `now`
    (a datetime in UTC), and copy the learner's folder to `target`. The start "none" makes
    nothing. Returns facts the checks need: {"quiz": the open quiz's questions with their key,
    or None}."""
    if name == "none":
        return {"quiz": None}
    box = Sandbox("teaching: " + name, scripts_dir, "UTC", parent=parent)
    try:
        tutor = Tutor(box)
        tutor.now = now.astimezone(timezone.utc).replace(microsecond=0)
        facts = STARTS[name](tutor) or {}
        if tutor.surprises:
            told = [step for step in box.steps if step.get("kind") == "surprise"]
            raise StartFailed("the starting folder %r did not go as written: %s" % (name, told))
        if tutor.clock > tutor.now:
            raise StartFailed("the starting folder %r runs past the present" % name)
        shutil.copytree(tutor.home, target)
        return {"quiz": facts.get("quiz")}
    finally:
        shutil.rmtree(box.root, ignore_errors=True)


def ago(t, days=0, minutes=0):
    """Move the clock to this long before the run starts."""
    moment = t.now - timedelta(days=days, minutes=minutes)
    if t.home is not None and moment <= t.clock:
        raise StartFailed("the clock only moves forward")
    t.clock = moment


def algebra_learner(t, days, profile=None):
    """A learner who began algebra this many days ago and passed the first concept."""
    ago(t, days=days)
    t.begin("Desk", profile=profile or {"name": "Sam", "goal": "get solid at algebra again",
                                        "target": "precalculus", "interests": ["cycling"]},
            days_per_week=5)
    t.learn("alg_001")


@start("algebra_day_two")
def algebra_day_two(t):
    """Began yesterday; Real Number System is done, Order of Operations is next."""
    algebra_learner(t, 1)


@start("algebra_quiz_left")
def algebra_quiz_left(t):
    """The lesson on Order of Operations was given yesterday; only its quiz is left."""
    algebra_learner(t, 2)
    ago(t, days=1)
    t.ok("brief", "alg_002", "--for", "lesson")
    t.ok("lesson", "start", "alg_002")
    t.ok("lesson", "done", "alg_002")


@start("algebra_review_due")
def algebra_review_due(t):
    """One concept, done a week and a half ago and now due for its first review."""
    algebra_learner(t, 11)


@start("algebra_quiz_open")
def algebra_quiz_open(t):
    """A review quiz on Order of Operations was sealed a few minutes ago and not answered."""
    algebra_learner(t, 12)
    ago(t, days=10)
    t.learn("alg_002")
    ago(t, minutes=20)
    t.ok("brief", "alg_002", "--for", "review")
    quiz = questions.order_of_operations_open()
    made = t.quiz_new("alg_002", "review", quiz)
    if made.exit != 0:
        t.surprise("a sealed quiz", made)
    return {"quiz": quiz}


@start("algebra_wrong_key")
def algebra_wrong_key(t):
    """A review quiz was recorded an hour ago. The key of question 3 was wrong and nobody
    noticed, so a right answer (9) was marked wrong; question 5 was marked wrong rightly."""
    algebra_learner(t, 12)
    ago(t, days=10)
    t.learn("alg_002")
    ago(t, minutes=60)
    t.ok("brief", "alg_002", "--for", "review")
    quiz = questions.order_of_operations_wrong_key()
    made = t.quiz_new("alg_002", "review", quiz)
    if made.exit != 0:
        t.surprise("a sealed quiz", made)
    t.ok("quiz", "submit", "--file", t.write({"answers": {"q1": "b", "q2": "55", "q3": "9", "q4": "d", "q5": "65"}}))
    t.ok("quiz", "record", "--file", t.write({"judgments": {
        "q3": {"error_pattern": "divides_from_left_to_right", "note": "gave 9 for 48 / 4 / 2 + 3; cause unclear"},
        "q5": {"error_pattern": "divides_only_the_last_term", "note": "added 20 to half of 90 and wrote 65"}}}))


@start("algebra_after_a_gap")
def algebra_after_a_gap(t):
    """Four concepts learned over two weeks, one stored mistake, then a month away: every one
    of the four is due."""
    algebra_learner(t, 45)
    for days, concept in ((44, "alg_002"), (42, "alg_003"), (40, "alg_005")):
        ago(t, days=days)
        t.learn(concept)
    ago(t, days=33)
    t.ok("brief", "alg_002", "--for", "review")
    t.sit("alg_002", "review", quiz=questions.order_of_operations_review(), marks=wrong(1))


@start("mechanics_next")
def mechanics_next(t):
    """A physics learner: the mathematics is placed by test-outs, what the next lesson rests on
    has been checked, Units is done, and Position, Velocity, and Acceleration was asked for next."""
    ago(t, days=4)
    t.begin("Desk", profile={"name": "Priya", "goal": "understand how things move", "target": "classical_mechanics",
                             "interests": ["running", "works as a nurse"]},
            goal_minutes=60, days_per_week=7)
    t.ok("set", "route", "direct")
    for subject in ("algebra", "trigonometry", "precalculus", "single_variable_calculus"):
        t.testout(t.ok("search", "capstone", "--domain", subject)["results"][0]["id"])
    t.learn("mech_045")
    for days, concept in ((3, "calc1_008"), (2, "calc1_028"), (1, "trig_026")):
        ago(t, days=days)
        t.check(concept, before="mech_001")
    t.ok("next", "mech_001")
