"""Where each concept stands today and what to study next.

This module owns two decisions: where one concept stands on one day (held, due, locked, in progress or
completed), and the day's study plan built from those standings. Other modules ask here instead of working
out either for themselves.

It only READS the learner state, except that `push_recent` changes the row it is given. It never reads the
clock: `today`, the learner's local date, is always passed in. `cur` is the curriculum
(curriculum.Curriculum). Ids in the state that the curriculum does not know are kept and ignored.

What must always hold:
  - the same arguments give the same answer, with dictionary keys in the same order (the command line
    prints them in that order);
  - in a plan's queue the reviews come before the new material, and are never filtered by subject;
  - a lesson not yet begun is never planned without the check it needs, and at most
    CHECKS_PER_SESSION checks are planned for a day, counting those already taken;
  - requests and the route decide which new material comes, never catch-up or consolidation;
  - a concept the learner has begun never shows as locked, whatever prerequisites a newer
    curriculum adds.

Read PLAN_RULES first (the plan's rules as one table), then `_View` (one day's standings), then `build`,
`_plan` and the steps below it.
"""

import collections
import math
import weakref
from datetime import date, datetime

from . import clock
from . import constants as C
from . import mastery as mastery_calc
from . import shape, store
from .errors import EttaError

FORECAST_IDS_SHOWN = 5
PERCENT = 100
DAYS_IN_WEEK = 7
REVIEWS_LEFT_OUT_SHOWN = 3      # due reviews named in a plan's reviews_left_out
REVIEWS_FIRST = ("Reviews come first today, and a new topic needs more time than is left. You can still start one "
                 "if you would rather.")
REVIEWS_BEFORE_THE_LESSON = ("Reviews come first today. %s, which you have begun, waits for a sitting with more "
                             "time; you can still go on with it if you would rather.")
HELD_BACK_TITLES = 3            # weak concepts named in a plan's held_back.settling
TESTOUT_MINUTES = C.TESTOUT_MINUTES
TESTOUT_KIND = "testout"        # the queue kind of a test-out the learner asked for (state["requests"])
REQUEST_KINDS = ("lesson", TESTOUT_KIND)
# The row's counter of a day's quizzes ({"date", "n"}), by their kind (counted_today).
DAY_COUNTERS = {"retry": "retries", TESTOUT_KIND: "testouts"}
# Why a concept does not count as known for what depends on it (why_not_held).
NOT_STARTED = "not started"     # never quizzed and not placed
UNDER_GATE = "under the gate"   # quizzed, with mastery under GATE
OVERDUE = "overdue"             # at the gate, its review more than OVERDUE_GRACE_DAYS late

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")

# The pace a learner is told to expect, by daily minutes and by days a week: (years the learner
# who gets every answer right needs for the whole course, concepts the learner who gets four answers in five
# right completes in the first PACE_SIMULATED_DAYS days). Neither of those learners forgets. Measure the
# figures again when the plan's rules change.
SIMULATED_PACE = {
    15: {"every_day": (2.7, 100), "four_days": (5.3, 60)},
    30: {"every_day": (1.8, 155), "four_days": (3.3, 85)},
    45: {"every_day": (1.5, 215), "four_days": (2.6, 125)},
    60: {"every_day": (1.0, 255), "four_days": (1.9, 145)},
}
PACE_SIMULATED_DAYS = 300
PACE_YEAR_DAYS = 365
PACE_FOUR_DAYS = 4
PACE_ABOUT_YEARS = 0.1          # a year figure this close to a half year is "about" it, else just under or over
NAMED_TIME_SLACK = 2            # minutes a plan may run over a time the learner named: estimates are rough
LESSON_MINUTES = C.NEW_MINUTES - C.QUIZ_MINUTES     # a lesson without its quiz; its quiz alone is as long
NAMES_SAID_MAX = 5              # names one sentence lists before "and N more"
NUMBER_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven")

# What the plan reads of a row that was never written: the fields marked PLAN in shape.ROW.
ROW_DEFAULTS = shape.row_defaults(shape.PLAN)

SHEET_TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}

# Queue item kinds. "review" and "relearn" are due reviews; "check" is the first quiz on a placed concept
# just before something that builds on it (counted with the reviews); "continue" and "new" are concepts
# not yet quizzed, their lesson begun or not; "testout" is a test-out the learner asked for (counted with
# the new material).
REVIEW_KINDS = ("review", "relearn", "check")
NEW_KINDS = ("continue", "new")
# The quizzes that tell whether the learner's recent work is passing, for the weekly new-concept rule.
# Milestones, placements and test-outs measure something else.
WEEKLY_NEW_QUIZ_KINDS = ("standard", "review", "mixed", "retry", "check")


# --- the plan's rules, as one table ----------------------------------------------------------

def plan_ceilings(goal, named=False):
    """The four time ceilings of a plan sized for `goal` minutes (the daily goal, or today's --minutes).
    "half" is the reviews' share while new material is on offer. "limit" is the furthest a rule may run a
    plan on purpose; a claim that answers to no ceiling can still pass it (see PLAN_RULES). A time the
    learner `named` for today is all there is: no rule runs more than NAMED_TIME_SLACK past it."""
    if named:
        most = goal + NAMED_TIME_SLACK
        return {"half": goal // 2, "goal": most, "stretch": most, "limit": most}
    return {"half": goal // 2, "goal": goal, "stretch": goal + C.REVIEW_MINUTES,
            "limit": goal + C.NEW_MINUTES}


# The rules of the daily plan, in the order they are applied: (the rule, the function that applies it, the
# ceiling it answers to, what it claims). A ceiling is a name from plan_ceilings; "daily goal" for a rule
# judged against the learner's setting whatever time today has; or "none" for a claim made whatever it
# costs. Three claims are made at any cost (the begun lesson, the first review and the begun lesson's
# check), and a check that comes alone is not counted against a ceiling either, so together they can take
# a short plan past the limit.
PLAN_RULES = (
    ("the order of the reviews", "_View.due_in_order", "none",
     "Every due review, in the order it is served: the urgent ones first (already due at the "
     "learner's last sitting, or AGED_REVIEW_DAYS overdue), the longest waiting first; then those "
     "that hold back work not yet started, then the most faded, then course order."),
    ("catch-up", "_catch_up", "daily goal",
     "A catch-up day: something is due and the due reviews take more than the daily goal and a "
     "half, or more than half of it after CATCHUP_AWAY_DAYS days away. Nothing new is then "
     "offered beyond the begun lesson, which still gets its check."),
    ("requests", "_with_requests", "none",
     "What the learner asked for comes first among the new material, after a begun lesson; a locked "
     "topic too, when they want it all the same. A request never changes catch-up or consolidation."),
    ("the begun lesson", "_new_material", "none",
     "The first lesson begun and not yet quizzed keeps its slot in every mode, a finished one before "
     "one that is not. Its minutes are set aside before any review is chosen."),
    ("consolidation", "_new_material", "daily goal",
     "While the weak concepts bring more than half the daily goal of review to an average "
     "sitting, no lesson is started and no requested test-out is offered. A lesson already "
     "begun still comes."),
    ("the weekly new concept", "_weekly_new", "limit",
     "During consolidation with no lesson begun, one new concept takes the begun lesson's slot "
     "when nothing new came for WEEKLY_NEW_AFTER_DAYS days, the recent quizzes mostly pass, and "
     "the urgent reviews, the concept and its check together stay within the ceiling."),
    ("the first review", "_reviews_that_fit", "none",
     "When any review is due, the first in order is served."),
    ("urgent reviews, and every review of a catch-up day", "_reviews_that_fit", "limit",
     "Each one after the first is served while the reviews and the begun lesson (or the weekly "
     "new concept with its check) together stay within the ceiling."),
    ("the other reviews, with new material on offer", "_reviews_that_fit", "half",
     "Each one after the first is served while the reviews stay within the ceiling."),
    ("the other reviews, with nothing new on offer", "_reviews_that_fit", "goal",
     "Each one after the first is served while the reviews stay within the ceiling."),
    ("one more review", "_one_more_review", "stretch",
     "With nothing new on offer and the reviews and checks within half the goal, the next due "
     "review comes too while the reviews and checks stay within the ceiling."),
    ("a waiting quiz in a short time", "_quiz_comes_first", "limit",
     "With --minutes, the quiz of a finished lesson comes before the reviews when it stays within the "
     "ceiling alone and not beside them; the reviews that still fit beside it come too."),
    ("the begun lesson's check", "_new_with_checks", "none",
     "A begun lesson (or the weekly new concept) that builds on a placed concept never quizzed "
     "gets that concept's check just before it, while a check is left today "
     "(CHECKS_PER_SESSION)."),
    ("new material", "_funded_new", "goal",
     "After the begun lesson, each further new concept needs NEW_MINUTES of what the ceiling "
     "leaves after the reviews, the checks and the begun lesson: new_concepts_per_session at "
     "most, the begun lesson included."),
    ("one new concept anyway", "_new_slots", "half",
     "With no begun lesson and no room for a new concept, one comes anyway while the reviews "
     "and checks stay within the ceiling."),
    ("the check before a new concept", "_new_with_checks", "goal",
     "A new concept that builds on a placed concept never quizzed, unless the learner takes it "
     "ready or not, comes with that concept's check, counted with the reviews, when it still "
     "fits by the two rules above once the check is paid for. When it does not, the check comes "
     "alone and the concept waits; when today's check is used, the concept waits."),
    ("the next candidate", "_stand_in", "stretch",
     "When a concept waits for its check, the next candidate in order that needs no check "
     "takes the free slot when everything chosen and it stay within the ceiling (or, with "
     "nothing else new chosen, while everything chosen stays within half the goal)."),
    ("a time named for today", "_within_named_time", "limit",
     "With --minutes, goal, stretch and limit are all the time named plus NAMED_TIME_SLACK. A lesson that "
     "would run past it leaves its quiz for the next sitting; what still does not fit waits, and the reviews "
     "go on by the next rule. The first item always stays."),
    ("reviews again", "_reviews_again", "goal",
     "When new material was planned and none is left after the checks, outside catch-up, the "
     "reviews go on from where they stopped while the reviews and checks stay within the "
     "ceiling (an urgent one: within the limit); then one more review, by its rule above. "
     "With --minutes they do so whenever the plan holds nothing new."),
    ("the milestone", "_room_for_milestone", "limit",
     "A due milestone sheet is counted in the plan's minutes when the total stays within the "
     "ceiling. Nothing gives way for it."),
)


def learner_row(state, cid):
    """The learner's row for one concept with defaults filled in (a copy). A concept never touched has no
    row in state["concepts"]."""
    return _filled((state.get("concepts") or {}).get(cid))


def _filled(stored):
    row = dict(ROW_DEFAULTS)
    row.update(stored or {})
    row["window"] = list(row["window"] or [])
    row["recent"] = [q for q in (row["recent"] or []) if isinstance(q, dict)]
    return row


def _read_only(stored):
    """_filled without the copies, for _View (which never changes a row), with the rounded mastery and
    the parsed review date added."""
    row = dict(ROW_DEFAULTS)
    row.update(stored)
    if not isinstance(row["recent"], list):
        row["recent"] = []
    row["_mastery"] = mastery_calc.round_mastery(row["mastery"] or 0.0)
    row["_due"] = clock.parse_date(row["due"])
    return row


_UNTOUCHED = _read_only({})   # shared by _View for concepts with no row; never changed


# --- public API ----------------------------------------------------------------

def held(state, cur, cid, today):
    return _View(state, cur, today).held(cid)


def why_not_held(row, today):
    """NOT_STARTED, UNDER_GATE or OVERDUE when the concept of this stored row does not count as known for
    unlocking what depends on it; None when it does."""
    return _why_not_held(_read_only(row), _as_date(today))


def _why_not_held(row, today):
    if row["attempts"] == 0:
        return None if row["seeded"] else NOT_STARTED
    if row["_mastery"] < C.GATE:
        return UNDER_GATE
    if _overdue_days(row, today) > C.OVERDUE_GRACE_DAYS:
        return OVERDUE
    return None


def overdue_days(row, today):
    return _overdue_days(_read_only(row), _as_date(today))


def _overdue_days(row, today):
    due = row["_due"]
    return max(0, (today - due).days) if due is not None else 0


def check_before(state, cur, cid, today):
    """The placed, never-quizzed direct prerequisites to check before new material `cid`, in course order.
    [] too when one of its prerequisites has been checked: one check per new concept is enough."""
    return _View(state, cur, today).check_before(cid)


def effective(state, cid, today):
    """Mastery after forgetting: it fades only while a review is overdue."""
    return _View(state, None, today).effective(cid)


def is_due(state, cid, today):
    return _View(state, None, today).is_due(cid)


def status(state, cur, cid, today):
    """{"status": locked|available|in_progress|completed, "review_due", "unverified", "blocked_by"}.
    `unverified` marks a concept placed as known but never quizzed."""
    return _View(state, cur, today).status(cid)


def skipped(state, cur, cid, today):
    """The prerequisites the learner does not hold of a concept they are about to begin, locked or not; none once
    it is begun."""
    view = _View(state, cur, today)
    return [] if view.begun(cid) else view.blocked_by(cid)


def statuses(state, cur, today, ids=None):
    """status() for many concepts at once ({id: status}), much cheaper than one call for each."""
    view = _View(state, cur, today)
    return {cid: view.status(cid) for cid in (cur.ids() if ids is None else ids)}


def counts(state, cur, today):
    view = _View(state, cur, today)
    out = {"completed": 0, "in_progress": 0, "available": 0, "locked": 0,
           "total": 0, "held": 0, "unverified": 0}
    for cid in cur.ids():
        info = view.status(cid)
        out[info["status"]] += 1
        out["total"] += 1
        out["held"] += 1 if view.held(cid) else 0
        out["unverified"] += 1 if info["unverified"] else 0
    return out


def onboarded(state):
    """Whether there is something to plan from: a placement, a skip or a passed test-out has finished setup,
    or a lesson or a quiz is on record without one, which would otherwise never be planned again."""
    if (state.get("onboarding") or {}).get("complete"):
        return True
    return any(row.get("attempts") or row.get("lesson_started") or row.get("lesson_done")
               for row in (state.get("concepts") or {}).values() if isinstance(row, dict))


def build(state, cur, today, minutes=None, domain=None):
    """The study plan for today or any later day.

    `minutes` replaces the daily goal for this one plan, but catch-up and consolidation are still judged
    against the daily goal: a backlog is measured against the normal goal, not tonight's time. `domain`
    restricts the NEW concepts to one subject.

    Besides the keys every plan has, these come when they apply:

      "minutes_today"     the time already studied today, counted in "over_goal_by"; left out with
                          `minutes`. The plan's contents do not depend on it
      "too_short"         the first item alone is longer than `minutes` (by more than NAMED_TIME_SLACK)
      "next_due"          the next review date, when the queue is empty
      "mixed_option"      the plain reviews that one mixed sheet could cover instead
      "milestone"         a due milestone; "counted" says whether its minutes are in the plan's
      "consolidate"       weak concepts hold new lessons back
      "held_back"         why nothing new is in the plan: those concepts (_held_back), or the reviews
      "weekly_new"        the concept the weekly rule let in all the same (_weekly_new)
      "next_new"          the lesson that comes next, when the plan holds nothing new: the learner may start it
                          all the same
      "go_on"             the next topic of the later subject the learner last had a lesson in (go_on)
      "reviews_left_out"  the first few due reviews that did not fit
      "domain", "domain_blocked"   the subject asked for, and what its next concept waits for"""
    view = _View(state, cur, today)
    settings = state.get("settings") or {}
    daily_goal = int(settings.get("daily_goal_minutes") or C.GOAL_DEFAULT)
    goal = int(minutes or daily_goal)
    plan = {"date": view.today.isoformat(), "mode": "first_run", "queue": [],
            "n_review": 0, "n_new": 0, "n_due_total": 0, "estimated_minutes": 0,
            "goal_minutes": goal, "over_goal_by": 0, "days_away": _days_away(state, view.today)}
    studied = 0
    if not minutes:
        studied = store.minutes_on(state, view.today.isoformat())
        plan["minutes_today"] = studied
    if domain is not None:
        _check_domain(cur, domain)
        plan["domain"] = domain
    if not onboarded(state):
        return plan

    new_per_session = int(settings.get("new_concepts_per_session") or C.NEW_PER_SESSION_DEFAULT)
    planned = _plan(view, goal, new_per_session, plan["days_away"], domain, daily_goal, bool(minutes))
    catch_up = planned.pop("catch_up")
    plan.update(planned)
    ahead = _go_on(view) if domain is None else None
    if ahead and all(item["id"] != ahead["id"] for item in plan["queue"]):
        plan["go_on"] = ahead

    limit = plan_ceilings(goal, bool(minutes))["limit"]
    mile = view.milestone()
    counted = False
    if mile["due"]:
        mile_minutes = C.MILESTONE_MINUTES_PER_CONCEPT * min(mile["completed"], C.MILESTONE_MAX_CONCEPTS)
        counted = _room_for_milestone(plan, mile_minutes, limit)
        plan["milestone"] = {"due": True, "last": mile["last"], "est_minutes": mile_minutes,
                             "counted": counted}

    queue = plan["queue"]
    plan["n_review"] = sum(1 for item in queue if item["kind"] in REVIEW_KINDS)
    plan["n_new"] = len(queue) - plan["n_review"]
    plan["estimated_minutes"] = (sum(item["est_minutes"] for item in queue)
                                 + (plan["milestone"]["est_minutes"] if counted else 0))
    plan["over_goal_by"] = max(0, studied + plan["estimated_minutes"] - goal)
    if minutes and queue and queue[0]["est_minutes"] > limit:
        plan["too_short"] = True

    plan["mode"] = _mode(view, queue, counted, catch_up)
    if not queue:
        next_due = view.next_due()
        if next_due is not None:
            plan["next_due"] = next_due.isoformat()

    plain = plain_reviews(plan)
    if len(plain) >= C.MIXED_MIN_DUE:
        chosen = plain[:C.MIXED_MAX_CONCEPTS]
        plan["mixed_option"] = {"concepts": chosen,
                                "est_minutes": len(chosen) * C.MIXED_MINUTES_PER_CONCEPT}
    if domain is not None and not any(item["kind"] in NEW_KINDS for item in queue):
        blocked = view.domain_blocked(domain)
        if blocked is not None:
            plan["domain_blocked"] = blocked
    return plan


def _mode(view, queue, milestone_counted, catch_up):
    if view.all_completed():
        return "maintenance" if queue or milestone_counted else "finished"
    if not queue and not milestone_counted:
        return "all_caught_up"
    if catch_up:
        return "catch_up"
    return "normal"


def _room_for_milestone(plan, minutes, limit):
    """Does the milestone sheet fit beside the queue within `limit`? When it does not, it stays due."""
    return sum(item["est_minutes"] for item in plan["queue"]) + minutes <= limit


def due_reviews(state, cur, today):
    return _View(state, cur, today).due_in_order()


def plain_due(state, cur, today):
    """Ids of every plain review due today (not a refresh, not a relearn), in the order a plan serves them.
    The plain reviews of any plan for today are a leading part of this list, so a mixed sheet a plan offered
    can always be planned from it."""
    view = _View(state, cur, today)
    return [cid for cid in view.due_in_order() if _review_kind(view, cid)[0] == "review"]


def plain_reviews(plan):
    """Ids of the plain reviews in a plan: the concepts a mixed review sheet may cover."""
    return [item["id"] for item in plan.get("queue", [])
            if item["kind"] == "review" and not item.get("refresh")]


def next_up(state, cur, today, exclude=None, domain=None):
    """The first item of today's queue that is not in `exclude` (an id or several). When there is none, what
    comes after the plan (_after_the_plan), which may be a concept in `exclude`: its retry, or its next
    review."""
    if exclude is None:
        skip = []
    elif isinstance(exclude, str):
        skip = [exclude]
    else:
        skip = list(exclude)
    for item in build(state, cur, today, domain=domain)["queue"]:
        if item["id"] not in skip:
            return item
    return _after_the_plan(state, cur, today, skip, domain)


def _after_the_plan(state, cur, today, first, domain=None):
    """next_up when today's plan is used up: a retry open today (the concepts of `first` before the others);
    else the started concept not complete that comes back soonest; else, when every started concept is
    complete, the first item of the next day's plan that is not in `first`. "on" is the date of an item that
    is not for today."""
    view = _View(state, cur, today)
    known = set(cur.ids())
    started = [cid for cid in first if cid in known]
    started += [cid for cid in cur.ids() if cid not in started]
    started = [cid for cid in started if view.row(cid)["attempts"] > 0]
    unheld = [cid for cid in started if view.status(cid)["status"] != "completed"]
    for cid in unheld:
        if view.retry_offered(cid):
            return _item(cur, cid, "retry", C.REVIEW_MINUTES, "not complete yet; a short retry is open today")
    if not unheld:
        tomorrow = clock.add_days(view.today, 1)
        for item in build(state, cur, tomorrow, domain=domain)["queue"]:
            if item["id"] not in first:
                item = dict(item)
                item["on"] = tomorrow.isoformat()
                item["why"] += "; next sitting"
                return item
        return None
    far = clock.add_days(today, C.INTERVAL_MAX).isoformat()
    cid = min(unheld, key=lambda key: (view.row(key)["due"] or far, cur.position(key)))
    row = view.row(cid)
    when = row["due"] or clock.add_days(today, 1).isoformat()
    if failed_check(row):
        item = _item(cur, cid, "relearn", C.RELEARN_MINUTES,
                     "placed, but its check showed it was never learned: teach it first")
        item["after_check"] = True
    elif row["mastery"] < C.BAND_LOW:
        item = _item(cur, cid, "relearn", C.RELEARN_MINUTES, "re-teach from the mistakes first")
    else:
        item = _item(cur, cid, "review", C.REFRESH_MINUTES, "not complete yet")
    item["on"] = when
    item["why"] += "; it comes back %s" % _when(when, view.today)
    return item


def struggling(state, cur, cid, today=None):
    """Is the learner stuck on this concept, and which prerequisites to revisit first: {"flag", "detour"},
    and for a plateau (never completed in many quizzes, or missed on two days since it was) "reason" and "quizzes".

    The low-mastery flag counts answers, not quizzes, so a first quiz that goes badly can raise it. The flag
    is advice for the tutor: the plan is the same with and without it."""
    row = learner_row(state, cid)
    answers = len(row["window"][-C.WINDOW:])
    flag = (answers >= C.STRUGGLE_MIN_ANSWERS
            and row["mastery"] < C.STRUGGLE_MAX_MASTERY
            and row["streak"] == 0)
    # Days, not quizzes: a review and its retry both missed are one bad day.
    completed = str(row.get("completed_on") or "")[:10]
    missed_days = {day for day in (str(quiz.get("date"))[:10] for quiz in row["recent"]
                                   if quiz.get("kind") != "milestone" and not quiz_passed(quiz)) if day > completed}
    plateau = (not flag and answers >= C.PLATEAU_MIN_ANSWERS
               and (len(missed_days) >= C.PLATEAU_MISSED_DAYS if completed
                    else row["attempts"] >= C.PLATEAU_MIN_QUIZZES)
               and not mastery_calc.at_gate(row["mastery"]))
    unverified, weak = [], []
    for pid in cur.prereqs(cid):
        prereq = learner_row(state, pid)
        if prereq["seeded"] and prereq["attempts"] == 0:
            unverified.append({"id": pid, "title": _title(cur, pid), "reason": "unverified"})
        elif not mastery_calc.at_gate(prereq["mastery"]):
            weak.append({"id": pid, "title": _title(cur, pid), "reason": "weak"})
    out = {"flag": flag or plateau}
    if plateau:
        out.update(reason="plateau", quizzes=row["attempts"])
    out["detour"] = (unverified + weak)[:C.DETOUR_MAX]
    return out


def resume(state, cur, today, pending=None):
    """The one thing to pick up where the learner left off, or None: the quiz in progress, else the most
    recent lesson with no quiz yet, else the most recently quizzed concept that is not completed.

    `pending` is the result of quizflow.status() or the pending quiz file. Returns {"id", "title", "reason",
    "step"}, and "quiz_id" for a quiz in progress; the id is None for a quiz on no single concept."""
    view = _View(state, cur, today)
    item = _pending_item(pending, cur, view.known)
    if item is not None:
        return item

    lessons, quizzed = [], []
    for cid in (state.get("concepts") or {}):
        if cid not in view.known:
            continue
        row = view.row(cid)
        if row["attempts"] == 0 and (row["lesson_started"] or row["lesson_done"]):
            if view.status(cid)["status"] != "locked":
                when = max(_date_text(row["lesson_started"]), _date_text(row["lesson_done"]))
                lessons.append((when, bool(row["lesson_done"]), -view.position(cid), cid))
        elif row["attempts"] > 0 and view.status(cid)["status"] != "completed":
            quizzed.append((_date_text(row["last_attempt"]), -view.position(cid), cid))

    if lessons:
        when, finished, _, cid = max(lessons)
        if finished:
            return _resume_item(cur, cid, "take_quiz", "lesson finished %s; the quiz is next"
                                % _when(when, view.today))
        return _resume_item(cur, cid, "finish_lesson", "lesson started %s, not finished"
                            % _when(when, view.today))
    if quizzed:
        when, _, cid = max(quizzed)
        row = view.row(cid)
        standing = "not completed yet (mastery %d%%, last quiz %s)" % (
            mastery_calc.percent_shown(row["mastery"], False), _when(when, view.today))
        quizzed_today = _date_text(row["last_attempt"]) == view.today.isoformat()
        if quizzed_today and view.retry_offered(cid):
            return _resume_item(cur, cid, "retry",
                                standing + "; a short retry is still available today")
        due = clock.parse_date(row["due"])
        waits = due is not None and due > view.today
        in_plan = waits or cid in [item["id"] for item in build(state, cur, today)["queue"]]
        after = "" if in_plan else ", after the reviews in today's plan"
        if failed_check(row):
            later = "its lesson comes " + _when(due.isoformat(), view.today) if waits else \
                "its lesson is next" + after
            return _resume_item(cur, cid, "review", standing + "; placed, but its check showed it was "
                                "never learned, so " + later)
        later = "the review comes back " + _when(due.isoformat(), view.today) if waits else \
            "its review is due" + after
        lead = "; "
        if quizzed_today:
            used = view.retries_today(cid) >= C.RETRIES_OFFERED_PER_DAY
            lead = "; today's retry is used, so " if used else "; a check has no retry, so "
        return _resume_item(cur, cid, "review", standing + lead + later)
    return None


def testout_outside(state, cur, cid, today):
    """Subjects other than this concept's own holding prerequisites the learner does not hold yet, in
    course order (empty when a test-out on it may be taken, and always for a capstone).

    A pass on a far-ahead concept is no evidence for the other subjects it rests on; each of those is placed
    by its own capstone's test-out."""
    return _outside(_View(state, cur, today), cid)


def _outside(view, cid):
    cur = view.cur
    if cur.kind(cid) == "capstone":
        return []
    home = cur.domain(cid)
    found = []
    for aid in cur.ancestors(cid):
        domain = cur.domain(aid)
        if domain != home and domain not in found and not view.held(aid):
            found.append(domain)
    return sorted(found, key=cur.domain_rank)


def subject_testout(state, cur, domain):
    """The capstone whose test-out can still place this subject, or None: one already quizzed can not. What is
    open in a subject whose test-out was passed is a topic that was missed on it, and that is taught."""
    capstone = cur.capstone(domain)
    return capstone if capstone and store.row(state, capstone)["attempts"] <= 0 else None


def testout_offer(state, cur, cid, today):
    """The test-out half of an E_LOCKED fix, to follow "Teach or review the prerequisite first"."""
    outside = testout_outside(state, cur, cid, today)
    opens = testout_reopens(state, cur, cid, today)
    if not outside and opens is not None:
        return "; a test-out on %s opens again %s." % (cid, _when(opens.isoformat(), today))
    if not outside:
        return ", or offer a test-out quiz: quiz new %s --kind testout." % cid
    return ("; a test-out on %s is not offered: it rests on %s, which the learner does not hold yet. %s."
            % (cid, names_of(_domain_label(d) for d in outside),
               testout_way_in(state, cur, cid, outside[0], today)))


def start_anyway(cid):
    """The last sentence of an E_LOCKED fix: the way past the lock, which is the learner's to choose."""
    return " If the learner wants it now all the same: lesson start %s --skip-prerequisites." % cid


def testout_way_in(state, cur, cid, domain, today):
    """What to do first about the subject `domain`, which a test-out on `cid` rests on and cannot vouch for:
    the topics of it that are missing, and its own test-out while that is open. That one alone when many are
    missing and none was begun, for it credits only what is untouched: what was learned is reviewed."""
    view = _View(state, cur, today)
    missing = [aid for aid in cur.ancestors(cid) if cur.domain(aid) == domain and not view.held(aid)]
    topics = "Teach, review or test out of %s first" % names_of([_title(cur, aid) for aid in missing], NAMES_SAID_MAX)
    capstone = subject_testout(state, cur, domain)
    if not capstone or view.testout_waits(capstone) is not None:
        return topics
    place = "%s with its capstone's test-out (quiz new %s --kind testout)" % (_domain_label(domain), capstone)
    many_new = len(missing) > NAMES_SAID_MAX and not any(view.begun(aid) for aid in missing)
    return "Place " + place if many_new else topics + ", or place " + place


def testout_reopens(state, cur, cid, today):
    """The first day after `today` on which a test-out on this concept is open again after one that was
    not passed, else None. It leaves out the day's limit: whether a test-out may be sat is testout_waits."""
    return _View(state, cur, today).testout_reopens(cid)


def testout_waits(state, cur, cid, today):
    """The first day another test-out on this concept may be sat when that is after `today`, else None. What
    the learner is told and what `quiz new` refuses both come from here, so they agree."""
    return _View(state, cur, today).testout_waits(cid)


def names_of(items, most=None):
    """"A, B and C"; beyond `most` names, "A, B and 4 more"."""
    items = list(items)
    if most is not None and len(items) > most:
        return "%s and %d more" % (", ".join(items[:most]), len(items) - most)
    return items[0] if len(items) == 1 else "%s and %s" % (", ".join(items[:-1]), items[-1])


def quiz_passed(entry):
    """Was this `recent` entry a pass? Its "passed" mark comes before its percent: a mixed sheet's share may
    pass with one slip."""
    if isinstance(entry.get("passed"), bool):
        return entry["passed"]
    percent = entry.get("percent")
    return (isinstance(percent, (int, float)) and not isinstance(percent, bool)
            and percent >= C.PASS_FRACTION * PERCENT)


def one_pass_completes(row):
    """Whether the next passed quiz completes this concept, whatever its last answers add up to: it was
    complete before, or its last quiz was a pass."""
    return bool(row.get("completed_on")) or row["streak"] > 0


def last_quiz_passed(row):
    """Was the last quiz on this row's concept a pass? A milestone's entry has no "passed" mark; then the
    streak and the percent decide."""
    newest = _newest_quiz(row)
    if isinstance(newest.get("passed"), bool):
        return newest["passed"]
    if row.get("streak", 0) == 0:
        return False
    percent = newest.get("percent")
    if isinstance(percent, (int, float)) and percent < C.PASS_FRACTION * PERCENT:
        return False
    return True


def mistake_settled(row, mistake):
    """Has the learner left this recorded mistake behind: MISTAKE_SETTLED_AFTER passed quizzes on its
    concept (`row`) on days after it was last seen? A mistake seen again takes the new date. A milestone's
    share answered all right counts too: `recent` is short, and it takes the place of an older pass."""
    seen = _date_text(mistake.get("date"))
    if not seen:
        return False
    later = [quiz for quiz in row.get("recent") or []
             if isinstance(quiz, dict) and (_date_text(quiz.get("date")) or "") > seen and quiz_passed(quiz)]
    return len(later) >= C.MISTAKE_SETTLED_AFTER


def push_recent(row, entry):
    """Put a quiz's `recent` entry on the row, newest first, keeping RECENT_QUIZZES_KEPT. The entry is
    {"date", "kind", "percent", "quiz_id", "passed"}; a milestone's share has no "passed".

    The weekly new-concept rule reads the quizzes as they stood at the start of the learner's day, but a
    quiz today can push an older one out. The first time that happens on a day, the row keeps
    `recent_at_day_start` ({"date", "recent"}: the list just before), which recent_before reads for the rest
    of the day."""
    day = str(entry.get("date"))[:10]
    earlier = [item for item in (row.get("recent") or []) if isinstance(item, dict)]
    row["recent"] = ([entry] + earlier)[:C.RECENT_QUIZZES_KEPT]
    start = row.get("recent_at_day_start")
    if isinstance(start, dict) and start.get("date") == day:
        return
    pushed_out = earlier[C.RECENT_QUIZZES_KEPT - 1:]
    if any(str(item.get("date"))[:10] < day for item in pushed_out):
        row["recent_at_day_start"] = {"date": day, "recent": earlier}
    else:
        row.pop("recent_at_day_start", None)


def recent_before(row, today):
    """The row's quizzes dated before `today`, with those a quiz today pushed out (see push_recent)."""
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    start = row.get("recent_at_day_start")
    entries = row.get("recent") or []
    if isinstance(start, dict) and start.get("date") == day and isinstance(start.get("recent"), list):
        entries = start["recent"]
    return [quiz for quiz in entries if isinstance(quiz, dict) and str(quiz.get("date"))[:10] < day]


def missed_twice_today(row, today):
    """Were the two newest quizzes on this concept both missed today? A milestone is a look back, not a
    test, so it does not count as a miss."""
    recent = [quiz for quiz in (row.get("recent") or []) if isinstance(quiz, dict)][:2]
    if len(recent) < 2:
        return False
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    return all(str(quiz.get("date"))[:10] == day and quiz.get("kind") != "milestone"
               and not quiz_passed(quiz) for quiz in recent)


def failed_check(row):
    """A placed concept whose only quizzes are a check it did not pass, and never taught: it needs a
    first lesson, not a refresh."""
    recent = [quiz for quiz in (row.get("recent") or []) if isinstance(quiz, dict)]
    if not row.get("seeded") or row.get("attempts", 0) <= 0 or row.get("lesson_done") or not recent:
        return False
    if any(quiz.get("kind") != "check" for quiz in recent) or check_short(row):
        return False
    return not mastery_calc.at_gate(row.get("mastery") or 0.0)


def check_short(row):
    """The newest quiz is a check that was passed on the answers that counted, but fewer than
    MIN_EVIDENCE_ROWS answers are on record (a question was set aside), so mastery is capped under the gate.
    The check is an answer short, not failed: a short retry settles it."""
    newest = _newest_quiz(row)
    return (newest.get("kind") == "check" and quiz_passed(newest)
            and len((row.get("window") or [])[-C.WINDOW:]) < C.MIN_EVIDENCE_ROWS)


def _newest_quiz(row):
    recent = row.get("recent") or []
    return recent[0] if recent and isinstance(recent[0], dict) else {}


def checked_on(row, day):
    """Was this concept's check recorded on `day` (an ISO date)? `checked_on` comes first, so the
    one-check-a-day rule does not depend on how many quizzes `recent` remembers."""
    if row.get("checked_on") == day:
        return True
    return any(isinstance(quiz, dict) and quiz.get("kind") == "check" and str(quiz.get("date"))[:10] == day
               for quiz in row.get("recent") or [])


def retries_today(state, cid, today):
    return _View(state, None, today).retries_today(cid)


def counted_today(row, kind, today):
    """How many quizzes of `kind` ("retry" or "testout") on this row's concept were recorded on `today`: by
    the row's counter for that kind or by its `recent` quizzes, whichever says more."""
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    remembered = sum(1 for quiz in row.get("recent") or []
                     if isinstance(quiz, dict) and quiz.get("kind") == kind
                     and str(quiz.get("date"))[:10] == day)
    return max(remembered, counted_on(row.get(DAY_COUNTERS[kind]), day))


def counted_on(stored, day):
    """n of a {"date", "n"} counter kept on a row when it is for `day` ("YYYY-MM-DD"), else 0."""
    if isinstance(stored, dict) and stored.get("date") == day:
        n = stored.get("n")
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            return n
    return 0


def count_one_more(stored, day):
    """A row's {"date", "n"} counter after one more on `day`, as a new value."""
    return {"date": day, "n": counted_on(stored, day) + 1}


def retry_available(state, cur, cid, today):
    """True when a short retry is offered today. A failed check gets none: that concept needs teaching, not
    another quiz. This is an offer, not a limit: the learner may always quiz again."""
    return _View(state, cur, today).retry_offered(cid)


def milestone(state, cur, today):
    """Whether the monthly milestone review is due: {"due", "last", "completed", "needed", "next_on"}.
    "completed" counts the concepts completed AND quizzed; one only placed does not count."""
    return _View(state, cur, today).milestone()


def forecast(state, cur, today, days=C.FORECAST_DEFAULT_DAYS):
    """Reviews coming up: [{"date", "due", "ids", "titles"}] for `days` days, today first. Each concept is
    counted once, on the first day it would be due if nothing were reviewed before then."""
    start = _as_date(today)
    views = [_View(state, cur, clock.add_days(start, n)) for n in range(days)]
    buckets = [[] for _ in views]
    for cid in cur.ids():
        for n, view in enumerate(views):
            if view.is_due(cid):
                buckets[n].append(cid)
                break
    out = []
    for view, ids in zip(views, buckets):
        shown = ids[:FORECAST_IDS_SHOWN]
        out.append({"date": view.today.isoformat(), "due": len(ids), "ids": shown,
                    "titles": [_title(cur, cid) for cid in shown]})
    return out


def positions(cur):
    return {cid: cur.position(cid) for cid in cur.ids()}


_POSITIONS = weakref.WeakKeyDictionary()   # by curriculum object; its positions never change


def _cached_positions(cur):
    try:
        found = _POSITIONS.get(cur)
    except TypeError:      # an object that cannot be weakly referenced: no cache
        return positions(cur)
    if found is None:
        found = positions(cur)
        _POSITIONS[cur] = found
    return found


# --- one day's view of the learner -------------------------------------------------

class _View:
    """A read-only look at the learner on one day. Answers are remembered per concept, because a plan asks
    about the same prerequisites many times."""

    def __init__(self, state, cur, today):
        self.state = state
        self.cur = cur
        self.today = _as_date(today)
        self._stored = state.get("concepts") or {}
        self._rows = {}
        self._effective = {}
        self._held = {}
        self._positions = None
        self._known = None
        self._wanted_now = None
        self.last_sitting = _last_sitting(state, self.today)

    @property
    def known(self):
        if self._known is None:
            self._known = set(self._order())
        return self._known

    def position(self, cid):
        if self._positions is None:
            self._positions = _cached_positions(self.cur)
        return self._positions[cid]

    def _order(self):
        return _cached_positions(self.cur).keys()

    def row(self, cid):
        """The concept's row with defaults filled in. Never change it: rows may be shared."""
        found = self._rows.get(cid)
        if found is None:
            stored = self._stored.get(cid)
            found = _read_only(stored) if stored else _UNTOUCHED
            self._rows[cid] = found
        return found

    def touched(self):
        return [cid for cid in self._stored if cid in self.known]

    def mastery(self, cid):
        return self.row(cid)["_mastery"]

    def completed_quizzed(self, cid):
        if self.row(cid)["attempts"] <= 0:
            return False
        return self.mastery(cid) >= C.GATE

    def overdue_days(self, cid):
        return _overdue_days(self.row(cid), self.today)

    def effective(self, cid):
        """Mastery after forgetting. The plan uses it only to order due reviews."""
        if cid not in self._effective:
            row = self.row(cid)
            if row["seeded"] and row["attempts"] == 0:
                # A placement is not a memory: nothing to forget until the learner really attempts the
                # concept.
                days = None
            else:
                days = self.overdue_days(cid)
            self._effective[cid] = mastery_calc.decayed(row["mastery"], days, row["ease"])
        return self._effective[cid]

    def held(self, cid):
        if cid not in self._held:
            self._held[cid] = _why_not_held(self.row(cid), self.today) is None
        return self._held[cid]

    def blocked_by(self, cid):
        return [pid for pid in self.cur.prereqs(cid) if not self.held(pid)]

    def is_due(self, cid):
        """Only a quizzed concept can be due: from its review date on, or at once when it has none."""
        row = self.row(cid)
        if row["attempts"] == 0:
            return False
        due = row["_due"]
        return due is None or due <= self.today

    def unscheduled_too_long(self, cid):
        row = self.row(cid)
        if row["_due"] is not None:
            return False
        since = clock.days_between(row["last_correct"] or row["last_attempt"], self.today)
        return since is not None and since >= C.FORCE_REVIEW_DAYS

    def aged(self, cid):
        return self.overdue_days(cid) >= C.AGED_REVIEW_DAYS or self.unscheduled_too_long(cid)

    def waited(self, cid):
        """Already due at the learner's last sitting. When the record names no sitting before today, being
        overdue stands in for it."""
        due = self.row(cid)["_due"]
        if due is None:
            return False
        last = self.last_sitting
        if last is None or last >= self.today:
            return due < self.today
        return due <= last

    def urgent(self, cid):
        """A due review served before anything else, even past the goal."""
        return self.waited(cid) or self.aged(cid)

    def days_waiting(self, cid):
        """Days since the review date, or for a quizzed concept with none, since its last good quiz."""
        row = self.row(cid)
        if row["_due"] is not None:
            return max(0, (self.today - row["_due"]).days)
        since = clock.days_between(row["last_correct"] or row["last_attempt"], self.today)
        return max(0, since or 0)

    def due_in_order(self):
        """Due reviews in the order a plan serves them. Among urgent ones the longest waiting comes first,
        so a completed concept cannot wait behind concepts that come back every day."""
        due = [cid for cid in self.touched() if self.is_due(cid)]

        def order(cid):
            urgent = self.urgent(cid)
            return (not urgent, -self.days_waiting(cid) if urgent else 0,
                    not self.waiting_dependents(cid), self.effective(cid), self.position(cid))
        due.sort(key=order)
        return due

    def shaky_load(self):
        """Review minutes an average sitting can expect from the weak concepts. Consolidation compares it with
        half the daily goal."""
        return sum(load for load, _ in self._shaky_loads())

    def _shaky_loads(self):
        """[(review minutes a sitting, id)] for every weak concept. A concept comes back once per interval, so
        it is due at (days between sittings / interval) of the sittings, and at no more than every one."""
        days_between_sittings = DAYS_IN_WEEK / float(_days_per_week(self.state))
        out = []
        for cid in self.touched():
            row = self.row(cid)
            if row["attempts"] > 0 and self.shaky(cid):
                share = min(1.0, days_between_sittings / max(1, row["interval"]))
                out.append((_review_kind(self, cid)[1] * share, cid))
        return out

    def shaky_by_load(self):
        return [cid for _, cid in sorted(self._shaky_loads(),
                                         key=lambda pair: (-pair[0], self.position(pair[1])))]

    def shaky(self, cid):
        """Is this quizzed concept weak, so that it counts toward holding new material back? One passed
        comfortably is not: counting it would hold back a learner who passes their reviews."""
        mastery = self.mastery(cid)
        if mastery >= C.EXPERT_MASTERY:
            return False
        return not (mastery >= C.THROTTLE_HELD_MASTERY and last_quiz_passed(self.row(cid)))

    def begun(self, cid):
        row = self.row(cid)
        return bool(row["attempts"] > 0 or row["lesson_started"] or row["lesson_done"]
                    or row["window"])

    def status(self, cid):
        row = self.row(cid)
        attempted = row["attempts"] > 0
        unverified = bool(row["seeded"]) and not attempted
        begun = self.begun(cid)
        blocked = self.locked_by(cid)
        if attempted:
            name = "completed" if self.completed_quizzed(cid) else "in_progress"
        elif unverified:
            name = "completed"
        elif begun:
            name = "in_progress"
        elif blocked:
            name = "locked"
        else:
            name = "available"
        return {"status": name, "review_due": self.is_due(cid), "unverified": unverified,
                "blocked_by": blocked if name == "locked" else []}

    def all_completed(self):
        # Only a concept quizzed or placed can be completed: count those first.
        placed_or_quizzed = sum(1 for cid in self.touched()
                                if self.row(cid)["attempts"] > 0 or self.row(cid)["seeded"])
        if placed_or_quizzed < len(self.known):
            return False
        return all(self.status(cid)["status"] == "completed" for cid in self.cur.ids())

    def locked_by(self, cid):
        """The prerequisites that keep the learner from starting this concept: none once it is begun, or when they
        have chosen it ahead of what it rests on. The lock keeps the course's order, which is theirs to leave.

        Begun work never locks, whatever a newer curriculum (or a failed check of a prerequisite) requires
        first: abandoning half-taught work costs the learner more than it protects."""
        return [] if self.begun(cid) or self.wanted_now(cid) else self.blocked_by(cid)

    def wanted_now(self, cid):
        """Whether the learner has chosen to take this concept whether or not they hold what it rests on: on the
        jump route every one of the target subject, and any asked for so (`next --skip-prerequisites`)."""
        if self._wanted_now is None:
            raw = self.state.get("requests")
            self._wanted_now = set(request.get("id") for request in (raw if isinstance(raw, list) else [])
                                   if isinstance(request, dict) and request.get("skip_prerequisites"))
            route, target = _route(self.state, self.cur)
            if route == "jump":
                self._wanted_now.update(cid for cid in self.known if self.cur.domain(cid) == target)
        return cid in self._wanted_now

    def is_new_candidate(self, cid):
        row = self.row(cid)
        return row["attempts"] == 0 and not row["seeded"] and not self.locked_by(cid)

    def checked_today(self):
        day = self.today.isoformat()
        out = []
        for cid in (self.state.get("concepts") or {}):
            if checked_on(self.row(cid), day):
                out.append(cid)
        return out

    def unchecked_prerequisites(self, cid):
        """Direct prerequisites placed as known but never quizzed, in course order."""
        out = [pid for pid in self.cur.prereqs(cid)
               if pid in self.known and self.row(pid)["seeded"] and self.row(pid)["attempts"] == 0]
        return sorted(out, key=self.position)

    def check_before(self, cid):
        """The placed prerequisites to check before this concept. None for one the learner takes ready or not."""
        if self.wanted_now(cid) or any(self.row(pid).get("checked_on") for pid in self.cur.prereqs(cid)):
            return []
        return self.unchecked_prerequisites(cid)

    def waiting_dependents(self, cid):
        out = []
        for did in self.cur.dependents(cid):
            row = self.row(did)
            if row["attempts"] == 0 and not row["seeded"]:
                out.append(did)
        return out

    def next_due(self):
        upcoming = []
        for cid in self.touched():
            due = self.row(cid)["_due"]
            if self.row(cid)["attempts"] > 0 and due is not None and due > self.today:
                upcoming.append(due)
        return min(upcoming) if upcoming else None

    def new_lately(self):
        """Was a lesson started or finished in the last WEEKLY_NEW_AFTER_DAYS days, today included? True
        before any lesson, so the weekly rule never fires for a learner who has had none."""
        last = None
        for cid in self.touched():
            row = self.row(cid)
            for value in (row["lesson_started"], row["lesson_done"]):
                day = clock.parse_date(value)
                if day is not None and (last is None or day > last):
                    last = day
        return last is None or (self.today - last).days < C.WEEKLY_NEW_AFTER_DAYS

    def recent_quizzes_passing(self):
        """Did enough of the quizzes in the WEEKLY_NEW_AFTER_DAYS days before today pass? Today's do not
        count, so the answer does not change as the sitting goes on."""
        since = clock.add_days(self.today, -C.WEEKLY_NEW_AFTER_DAYS).isoformat()
        seen = passed = 0
        for cid in self.touched():
            for quiz in recent_before(self.row(cid), self.today):
                if quiz.get("kind") not in WEEKLY_NEW_QUIZ_KINDS:
                    continue
                if str(quiz.get("date"))[:10] < since:
                    continue
                seen += 1
                passed += 1 if quiz_passed(quiz) else 0
        return seen >= C.WEEKLY_NEW_MIN_QUIZZES and passed >= C.WEEKLY_NEW_PASS_SHARE * seen

    def retries_today(self, cid):
        return counted_today(self.row(cid), "retry", self.today)

    def retry_offered(self, cid):
        row = self.row(cid)
        if row["attempts"] <= 0 or self.status(cid)["status"] == "completed":
            return False
        if _newest_quiz(row).get("kind") == "check" and not check_short(row):
            return False
        return self.retries_today(cid) < C.RETRIES_OFFERED_PER_DAY

    def testout_reopens(self, cid):
        """TESTOUT_WAIT_DAYS after the last test-out that did not become a quiz, the wait growing with how
        many of those there have been.

        Nothing more is stored for this. While a concept has never been quizzed, its `quiz_ids` are exactly
        those test-outs (the failed ones, and a pass on a capstone left for later), and its `testouts`
        counter holds the day of the last one. A test-out too short to count is in neither
        (quizflow._note_testout_sat). A row that has no `quiz_ids` list is read as one such test-out."""
        row = self.row(cid)
        kept = row.get("testouts")
        last = clock.parse_date(kept.get("date")) if isinstance(kept, dict) else None
        if row["attempts"] > 0 or last is None:
            return None
        ids = row.get("quiz_ids")
        sat = len([quiz_id for quiz_id in ids if isinstance(quiz_id, str) and quiz_id]) \
            if isinstance(ids, list) else 1
        wait = C.TESTOUT_WAIT_DAYS[min(max(sat, 1), len(C.TESTOUT_WAIT_DAYS)) - 1]
        opens = clock.add_days(last, wait)
        return opens if opens > self.today else None

    def testouts_today(self, cid):
        return counted_today(self.row(cid), TESTOUT_KIND, self.today)

    def testout_waits(self, cid):
        opens = self.testout_reopens(cid)
        if opens is None and self.testouts_today(cid) >= C.TESTOUTS_PER_DAY:
            opens = clock.add_days(self.today, 1)
        return opens

    def milestone(self):
        record = self.state.get("milestones") or {}
        last = clock.parse_date(record.get("last")) if isinstance(record, dict) else None
        completed = sum(1 for cid in self.touched() if self.completed_quizzed(cid))
        next_on = clock.add_days(last, C.MILESTONE_EVERY_DAYS) if last else None
        due = (completed >= C.MILESTONE_MIN_COMPLETED
               and (next_on is None or next_on <= self.today))
        return {"due": due, "last": last.isoformat() if last else None,
                "completed": completed, "needed": C.MILESTONE_MIN_COMPLETED,
                "next_on": next_on.isoformat() if next_on else None}

    def domain_blocked(self, domain):
        """The first concept of `domain` not begun and not placed, and what it needs; None when it is open."""
        for cid in self.cur.ids():
            if self.cur.domain(cid) != domain:
                continue
            row = self.row(cid)
            if row["seeded"] or self.begun(cid):
                continue
            needs = self.locked_by(cid)
            if not needs:
                return None
            return {"id": cid, "title": _title(self.cur, cid),
                    "needs": [{"id": pid, "title": _title(self.cur, pid)} for pid in needs]}
        return None


# --- the plan ----------------------------------------------------------------------

class _PlanFacts:
    """What every step of one plan reads. Worked out once at the top of _plan, then only read."""

    def __init__(self, view, goal, new_per_session, due, sizes, catch_up, checked, asked, named=False):
        ceilings = plan_ceilings(goal, named)
        self.view = view
        self.goal = ceilings["goal"]
        self.half = ceilings["half"]
        self.stretch = ceilings["stretch"]
        self.limit = ceilings["limit"]
        self.named = named                          # whether the minutes were named for today
        self.new_per_session = new_per_session
        self.due = due                              # every due review, in the order served
        self.sizes = sizes                          # {id: (kind, minutes)} for each of them
        self.catch_up = catch_up
        self.allowed = max(0, C.CHECKS_PER_SESSION - len(checked))     # checks still open today
        self.asked = asked                          # the learner's requests: [(id, kind, date)]
        self.testouts = dict((cid, when) for cid, kind, when in asked if kind == TESTOUT_KIND)
        self.lessons_asked = dict((cid, when) for cid, kind, when in asked if kind != TESTOUT_KIND)

    def needs_check(self, cid):
        """The prerequisite to check before new material `cid`, or None. A test-out needs none: it is a
        measurement itself."""
        if cid in self.testouts:
            return None
        unchecked = self.view.check_before(cid)
        return unchecked[0] if unchecked else None

    def entry(self, cid):
        if cid in self.testouts:
            return _testout_item(self.view, cid, self.testouts[cid])
        item = _new_item(self.view, cid)
        if cid in self.lessons_asked and item["kind"] == "new":
            item["why"] = _asked_why(self.view, self.lessons_asked[cid]) + _rests_on(self.view, cid)
        return item


# What _new_material hands on. `kept` is the lesson that always keeps its slot (the first one begun, or
# the weekly new concept), or None; `kept_minutes` its minutes, with its check's when the weekly new
# concept needs one; `others` the remaining candidates in the order they are offered; `consolidate`
# whether weak concepts hold new lessons back; `weekly_new` the id the weekly rule let in, or None; `first` the
# first lesson in that order whatever holds it back, or None.
_NewMaterial = collections.namedtuple("_NewMaterial", "kept kept_minutes others consolidate weekly_new first")
# What _new_with_checks hands on. `planned` is the new material that fit before any check was priced;
# `new_ids` what is offered in the end; `checks` {new id: the prerequisite to check before it}; `alone`
# the ids whose check comes without them; `waiting` the ids that wait for a later sitting (those, and any
# whose check could not be had today); `stand_in` the candidate that took a waiting concept's slot, or
# None; `lesson_only` the id whose quiz does not fit the time named for today, or None.
_Picks = collections.namedtuple("_Picks", "planned new_ids checks alone waiting stand_in lesson_only")


def _plan(view, goal, new_per_session, days_away, domain, daily_goal=None, named=False):
    """The queue and the facts that explain it, by the rules of PLAN_RULES.

    Why it is shaped this way: a review that has already waited a sitting may use the time a new concept
    would have used, so no due review waits more than two sittings; new material is started only while
    recent concepts are secure, so a struggling learner's backlog stays small; and pricing plain reviews as
    the mixed sheet they can be given in is what lets a 15-minute learner keep the whole curriculum in
    rotation."""
    due = view.due_in_order()
    sizes = {cid: _review_kind(view, cid) for cid in due}
    daily = goal if daily_goal is None else daily_goal
    catch_up = _catch_up(due, sizes, days_away, daily)
    checked = view.checked_today()
    facts = _PlanFacts(view, goal, new_per_session, due, sizes, catch_up, checked,
                       _requests(view, domain), named)

    offer = _new_material(facts, domain, daily // 2)
    chosen = _reviews_that_fit(facts, offer)
    quiz_first = named and _quiz_comes_first(facts, offer, chosen)
    if quiz_first:
        chosen = _reviews_within(facts, facts.limit - offer.kept_minutes)
    picks = _new_with_checks(facts, offer, _review_minutes(chosen, sizes))
    if named:
        picks = _within_named_time(facts, picks, _review_minutes(chosen, sizes))
    if not picks.new_ids and (named or (picks.planned and not catch_up)):
        _reviews_again(facts, chosen, C.REVIEW_MINUTES * len(picks.checks))
    queue = _queue(facts, offer, chosen, picks)
    for item in queue:
        if quiz_first and item["id"] == offer.kept:
            item["why"] += ("; it comes before a review that does not fit beside it today "
                            "(for reviews only, take those left out instead)")
    return _plan_result(facts, offer, chosen, queue)


def _catch_up(due, sizes, days_away, daily):
    due_minutes = _review_minutes(due, sizes)
    daily_half = daily // 2
    # Time away alone is no backlog: a learner may keep a weekly rhythm with one review due.
    return bool(due) and ((days_away >= C.CATCHUP_AWAY_DAYS and due_minutes > daily_half)
                          or due_minutes > daily + daily_half)


def _new_material(facts, domain, daily_half):
    """Which new material today's plan may offer, in the order it is offered (a _NewMaterial).

    The first lesson already begun is `kept` even in catch-up and consolidation, because abandoning a
    half-taught concept for a day costs the learner more than it saves."""
    view = facts.view
    candidates = _with_requests(view, _new_candidates(view, domain), facts.asked)
    begun = [cid for cid in candidates if _lesson_begun(view, cid)]
    kept = begun[0] if begun else None
    kept_minutes = _new_item(view, kept)["est_minutes"] if kept else 0
    first = next((cid for cid in candidates if cid not in facts.testouts), None)
    if facts.catch_up:
        candidates = []
    consolidate = bool(candidates) and view.shaky_load() > daily_half
    weekly_new = None
    if consolidate:
        fresh = [cid for cid in candidates
                 if not _lesson_begun(view, cid) and cid not in facts.testouts]
        candidates = [cid for cid in candidates if _lesson_begun(view, cid)]
        if kept is None and fresh:
            weekly_new = _weekly_new(facts, fresh[0])
        if weekly_new is not None:
            kept = weekly_new
            kept_minutes = (_new_item(view, kept)["est_minutes"]
                            + (C.REVIEW_MINUTES if facts.needs_check(kept) else 0))
            candidates = [kept]
    others = [cid for cid in candidates if cid != kept]
    return _NewMaterial(kept, kept_minutes, others, consolidate, weekly_new, first)


def _reviews_that_fit(facts, offer):
    """The due reviews today's plan serves: a leading part of `facts.due`, always at least one when any is
    due. In catch-up, and for an urgent review, the whole plan is held to the limit; otherwise the reviews
    alone are held to their share."""
    view = facts.view
    something_new = offer.others or offer.kept
    review_cap = facts.half if something_new else facts.goal
    chosen = []
    for cid in facts.due:
        if chosen:
            minutes = _review_minutes(chosen + [cid], facts.sizes)
            if facts.catch_up or view.urgent(cid):
                if minutes + offer.kept_minutes > facts.limit:
                    break
            elif minutes > review_cap:
                break
        chosen.append(cid)
    if not something_new:
        _one_more_review(facts, chosen, 0)
    return chosen


def _quiz_comes_first(facts, offer, chosen):
    """Whether the quiz of a finished lesson takes a short time named for today: it fits alone, and not
    beside the reviews. With a review due every day it would wait day after day while the lesson fades."""
    return (offer.kept is not None and bool(facts.view.row(offer.kept)["lesson_done"])
            and not facts.needs_check(offer.kept)
            and offer.kept_minutes <= facts.limit < _review_minutes(chosen, facts.sizes) + offer.kept_minutes)


def _reviews_within(facts, minutes):
    """The due reviews that fit in so many minutes, in their order: not always the first of them."""
    chosen = []
    for cid in facts.due:
        if _review_minutes(chosen + [cid], facts.sizes) <= minutes:
            chosen.append(cid)
    return chosen


def _not_chosen(facts, chosen):
    return [cid for cid in facts.due if cid not in chosen]


def _new_with_checks(facts, offer, review_total):
    """The new material that fits after `review_total` minutes of review, with the checks it needs (a
    _Picks). When a new concept and its check do not both fit, the check comes alone and the concept waits
    for the next sitting."""
    kept = offer.kept

    def funded(checks):
        return _funded_new(facts.view, kept, offer.others, facts.new_per_session, facts.goal,
                           facts.half, review_total + C.REVIEW_MINUTES * len(checks))

    checks, alone, waiting = {}, [], []
    if kept and facts.needs_check(kept) and len(checks) < facts.allowed:
        checks[kept] = facts.needs_check(kept)
    new_ids = funded(checks)
    planned = list(new_ids)
    for cid in planned:
        unchecked = facts.needs_check(cid)
        if cid == kept or cid not in new_ids or not unchecked:
            continue
        if len(checks) < facts.allowed:
            checks[cid] = unchecked
            with_check = funded(checks)
            if cid in with_check:
                new_ids = with_check
                continue
            alone.append(cid)
        waiting.append(cid)                     # its check came alone, or today's check is spent
        new_ids = [each for each in new_ids if each != cid]

    stand_in = _stand_in(facts, offer, review_total, checks, new_ids, waiting)
    if stand_in is not None:
        new_ids = new_ids + [stand_in]
    return _Picks(planned, new_ids, checks, alone, waiting, stand_in, None)


def _stand_in(facts, offer, review_total, checks, new_ids, waiting):
    """The next candidate that needs no check and can take the slot of a concept that waits for its own, or
    None."""
    if not waiting:
        return None
    spent = (review_total + C.REVIEW_MINUTES * len(checks)
             + sum(facts.entry(cid)["est_minutes"] for cid in new_ids))
    for cid in offer.others:
        if cid in new_ids or cid in waiting or facts.needs_check(cid) is not None:
            continue
        if (spent + facts.entry(cid)["est_minutes"] <= facts.stretch
                or (offer.kept is None and not new_ids and spent <= facts.half)):
            return cid
    return None


def _within_named_time(facts, picks, review_total):
    """`picks` held to the minutes the learner named for today. Only what is taken at any cost on other days
    runs past them, which is one new item with its check: a lesson leaves its quiz for another sitting, or it
    waits, and then its check does too. The plan's first item stays."""
    left = facts.limit - review_total - C.REVIEW_MINUTES * len(picks.checks)
    first = not review_total and not picks.checks
    if picks.new_ids and sum(facts.entry(cid)["est_minutes"] for cid in picks.new_ids) > left:
        cid = picks.new_ids[-1]
        lesson_and_quiz = cid not in facts.testouts and facts.entry(cid)["est_minutes"] > LESSON_MINUTES
        if lesson_and_quiz and (first or left >= LESSON_MINUTES):
            return picks._replace(lesson_only=cid)
        if not first:
            picks = picks._replace(new_ids=picks.new_ids[:-1], alone=picks.alone + [cid])
    if left < 0 and review_total:
        picks = picks._replace(checks={})
    return picks


def _reviews_again(facts, chosen, check_minutes):
    """The new material planned for today did not survive its check: its time goes back to the reviews
    (added to `chosen` in place).

    Only then: when nothing new was funded in the first place, giving the reviews that time bunches
    them, and a review in a later catch-up then waits three sittings. With a time the
    learner named, the reviews always get it: those minutes are all there are today."""
    for cid in _not_chosen(facts, chosen):
        minutes = _review_minutes(chosen + [cid], facts.sizes) + check_minutes
        if facts.view.urgent(cid):
            if minutes > facts.limit:
                break
        elif minutes > facts.goal:
            break
        chosen.append(cid)
    _one_more_review(facts, chosen, check_minutes)


def _queue(facts, offer, chosen, picks):
    view = facts.view
    queue = [_review_item(view, cid, facts.sizes[cid]) for cid in chosen]
    for cid in _mixed_sheet(chosen, facts.sizes):
        queue[chosen.index(cid)].update(est_minutes=C.MIXED_MINUTES_PER_CONCEPT, in_mixed=True)
    for cid in picks.planned + [each for each in picks.new_ids if each not in picks.planned]:
        if cid in picks.checks:
            queue.append(_check_item(view, picks.checks[cid], cid, alone=cid in picks.alone))
        if cid in picks.new_ids:
            queue.append(_new_entry_explained(facts, offer, picks, cid))
    return queue


def _new_entry_explained(facts, offer, picks, cid):
    view = facts.view
    item = facts.entry(cid)
    if (cid == offer.kept and cid not in picks.checks and item["kind"] == "continue"
            and facts.needs_check(cid)):
        item["why"] += ("; %s is placed and not yet checked, and today's check is used: "
                        "give a quick spoken check first" % _title(view.cur, facts.needs_check(cid)))
    if cid == picks.stand_in:
        item["why"] += "; %s waits for its check" % _title(view.cur, picks.waiting[0])
    if cid == picks.lesson_only:
        item["est_minutes"] = LESSON_MINUTES
        item["why"] += "; only the lesson fits today: its quiz waits for another sitting"
    return item


def _plan_result(facts, offer, chosen, queue):
    view, due = facts.view, facts.due
    out = {"queue": queue, "n_due_total": len(due), "catch_up": facts.catch_up}
    left = [cid for cid in due if cid not in chosen]
    if left:
        out["reviews_left_out"] = [{"id": cid, "title": _title(view.cur, cid), "est_minutes": facts.sizes[cid][1]}
                                   for cid in left[:REVIEWS_LEFT_OUT_SHOWN]]
    if offer.consolidate:
        out["consolidate"] = True
        if not any(item["kind"] == "new" for item in queue):
            out["held_back"] = _held_back(view)
    elif (offer.kept or offer.others) and queue and all(item["kind"] in ("review", "relearn") for item in queue):
        out["held_back"] = {"say": REVIEWS_BEFORE_THE_LESSON % _title(view.cur, offer.kept) if offer.kept
                            else REVIEWS_FIRST}
    if offer.first and not any(item["kind"] in NEW_KINDS for item in queue):
        out["next_new"] = {"id": offer.first, "title": _title(view.cur, offer.first)}
    for item in queue:
        if item["id"] == offer.weekly_new and item["kind"] in NEW_KINDS:
            out["weekly_new"] = offer.weekly_new
            item["why"] += ("; added although weaker topics are still settling: nothing new for "
                            "%d days, and most recent quizzes across all topics are passing"
                            % C.WEEKLY_NEW_AFTER_DAYS)
    return out


def _one_more_review(facts, chosen, check_minutes):
    """With nothing new to offer and a short sitting, the next due review comes too (added to `chosen` in
    place)."""
    left, sizes = _not_chosen(facts, chosen), facts.sizes
    if not left or _review_minutes(chosen, sizes) + check_minutes > facts.half:
        return
    if _review_minutes(chosen + left[:1], sizes) + check_minutes <= facts.stretch:
        chosen.append(left[0])


def _held_back(view):
    """Why no new topic comes today while weak ones settle: {"settling": titles, "say"}.

    `say` follows the rule that ends consolidation (shaky_load at most half the daily goal). A pass
    lengthens the time to a concept's next review and shortens that review, which may be enough; a pass at
    THROTTLE_HELD_MASTERY takes the concept out of the count, which for the last weak concept always is."""
    weak = view.shaky_by_load()
    settling = [_title(view.cur, cid) for cid in weak[:HELD_BACK_TITLES]]
    more = len(weak) - len(settling)
    names = settling + (["%d more topic%s" % (more, "" if more == 1 else "s")] if more else [])
    one = len(weak) == 1
    if C.WEEKLY_NEW_AFTER_DAYS == DAYS_IN_WEEK:
        week = "a week"
    else:
        week = "%d days" % C.WEEKLY_NEW_AFTER_DAYS
    held = int(C.THROTTLE_HELD_MASTERY * PERCENT + 0.5)
    if one:
        release = ("its reviews get shorter: passing its next quiz may be enough, and a pass with "
                   "mastery %d%% or more always is" % held)
    else:
        release = ("their reviews get shorter: passing their next quizzes may be enough, and a pass "
                   "with mastery %d%% or more takes a topic off this list" % held)
    say = ("No new topic today: %s still %s to settle. New topics come back as %s; or after %s with "
           "nothing new if most of your quizzes are passing."
           % (names_of(names), "needs" if one else "need", release, week))
    return {"settling": settling, "say": say}


def _requests(view, domain):
    """The learner's agreed requests that today's plan may take, as [(id, kind, date)] in their order. A
    lesson request is passed on even when its concept is locked: _with_requests offers it only once it is
    open."""
    raw = view.state.get("requests")
    out, seen = [], set()
    if not isinstance(raw, list):
        return out
    for request in raw:
        if not isinstance(request, dict):
            continue
        cid, kind = request.get("id"), request.get("kind") or "lesson"
        if kind not in REQUEST_KINDS or not isinstance(cid, str) or cid not in view.known or cid in seen:
            continue
        if domain is not None and view.cur.domain(cid) != domain:
            continue
        if kind == TESTOUT_KIND and not _testout_open(view, cid):
            continue
        seen.add(cid)
        out.append((cid, kind, request.get("date")))
    return out


NOT_IN_PLAN = "not in the plan"


def request_standing(state, cur, request, today):
    """Where one of the learner's requests ({"id", "kind"}) stands with the plan: (standing, ids).

    "open": the plan serves it when its turn comes. "locked": it waits for `ids` (the subjects a test-out
    lies outside of, or the concepts a lesson needs first). "waiting for its check": `ids` are the placed
    prerequisites no quiz has checked. NOT_IN_PLAN: the plan does not serve it: a test-out on a concept
    quizzed or with its lesson begun, or a lesson on one quizzed or placed."""
    view = _View(state, cur, today)
    cid = request["id"]
    row = view.row(cid)
    if request.get("kind") == TESTOUT_KIND:
        outside = _outside(view, cid)
        if outside:
            return "locked", outside
        if row["attempts"] > 0 or _lesson_begun(view, cid):
            return NOT_IN_PLAN, []
        return "open", []
    info = view.status(cid)
    if info["status"] == "locked":
        return "locked", list(info["blocked_by"])
    if row["attempts"] > 0 or row["seeded"]:
        return NOT_IN_PLAN, []
    if info["status"] == "available":
        unchecked = view.check_before(cid)
        if unchecked:
            return "waiting for its check", unchecked
    return "open", []


def _testout_open(view, cid):
    row = view.row(cid)
    if row["attempts"] > 0 or _lesson_begun(view, cid):
        return False
    return view.testout_waits(cid) is None and not _outside(view, cid)


def _with_requests(view, candidates, asked):
    """The candidates in the order they are offered: lessons already begun, the requests, then the rest."""
    begun = [cid for cid in candidates if _lesson_begun(view, cid)]
    front = []
    for cid, kind, _ in asked:
        if kind == TESTOUT_KIND or (cid in candidates and cid not in begun):
            front.append(cid)
    return begun + front + [cid for cid in candidates if cid not in begun and cid not in front]


def _testout_item(view, cid, when):
    size = "capstone" if view.cur.kind(cid) == "capstone" else "concept"
    return _item(view.cur, cid, TESTOUT_KIND, TESTOUT_MINUTES[size], _asked_why(view, when))


def _asked_why(view, when):
    day = clock.parse_date(when)
    if day is None:
        return "you asked for this"
    return "you asked for this on " + _day_text(day, view.today)


def _weekly_new(facts, cid):
    """`cid` when the weekly new-concept rule offers it today, else None.

    A learner whose recent quizzes mostly pass is not failing to learn: the backlog is the schedule's, so
    one new concept comes in all the same. Never at the cost of an urgent review, and never without its
    check. In a time named for today with no review due its lesson alone is enough (_within_named_time)."""
    view, with_check = facts.view, facts.needs_check(cid) is not None
    if with_check and facts.allowed <= 0:
        return None
    urgent = [each for each in facts.due if view.urgent(each)]
    minutes = (_review_minutes(urgent, facts.sizes) + (C.REVIEW_MINUTES if with_check else 0)
               + (LESSON_MINUTES if facts.named and not facts.due else _new_item(view, cid)["est_minutes"]))
    if minutes > facts.limit or view.new_lately() or not view.recent_quizzes_passing():
        return None
    return cid


def _funded_new(view, kept, others, new_per_session, goal, half, review_total):
    """The new material that fits after `review_total` minutes of review and checks. The begun lesson
    (`kept`) always has its slot and counts toward new_per_session."""
    if kept:
        spare = goal - review_total - _new_item(view, kept)["est_minutes"]
        extra = min(new_per_session - 1, max(0, spare) // C.NEW_MINUTES) if others else 0
        return [kept] + others[:max(0, extra)]
    return others[:_new_slots(others, new_per_session, goal, half, review_total)]


def _new_slots(candidates, new_per_session, goal, half, review_total):
    if not candidates:
        return 0
    slots = min(new_per_session, max(0, goal - review_total) // C.NEW_MINUTES)
    if slots == 0 and review_total <= half:
        slots = 1
    return slots


def _check_item(view, pid, for_cid, alone=False):
    """A check of placed concept `pid` before `for_cid`. `alone`: `for_cid` does not fit this sitting."""
    why = "placed, not yet checked; a quick check before " + _title(view.cur, for_cid)
    if alone:
        why += ", which follows at the next sitting"
    item = _item(view.cur, pid, "check", C.REVIEW_MINUTES, why)
    item["for"] = for_cid
    if alone:
        item["alone"] = True
    return item


def _review_kind(view, cid):
    """(kind, minutes) for a quizzed concept's next review. A placed concept that failed its check and was
    never taught needs a lesson, so it is a relearn."""
    if view.mastery(cid) < C.BAND_LOW or failed_check(view.row(cid)):
        return ("relearn", C.RELEARN_MINUTES)
    if not last_quiz_passed(view.row(cid)):
        return ("refresh", C.REFRESH_MINUTES)
    return ("review", C.REVIEW_MINUTES)


def _mixed_sheet(chosen, sizes):
    plain = [cid for cid in chosen if sizes[cid][0] == "review"]
    return plain[:C.MIXED_MAX_CONCEPTS] if len(plain) >= C.MIXED_MIN_DUE else []


def _review_minutes(ids, sizes):
    """The minutes these reviews take together, the plain ones priced as one mixed sheet where it covers
    them."""
    sheet = set(_mixed_sheet(ids, sizes))
    return sum(C.MIXED_MINUTES_PER_CONCEPT if cid in sheet else sizes[cid][1] for cid in ids)


def _lesson_begun(view, cid):
    row = view.row(cid)
    return bool(row["lesson_started"] or row["lesson_done"])


def _review_item(view, cid, kind_minutes):
    kind, minutes = kind_minutes
    why = _review_reason(view, cid)
    waiting = view.waiting_dependents(cid)
    if waiting and not view.held(cid):
        why += "; %s waits for this" % _title(view.cur, waiting[0])
    if kind == "relearn" and failed_check(view.row(cid)):
        item = _item(view.cur, cid, "relearn", minutes,
                     why + "; placed, but its check showed it was never learned: teach it first")
        item["after_check"] = True
    elif kind == "relearn":
        item = _item(view.cur, cid, "relearn", minutes, why + "; re-teach from the mistakes first")
    else:
        refresh = kind == "refresh"
        if refresh:
            why += "; last quiz was under the passing score"
        item = _item(view.cur, cid, "review", minutes, why)
        item["refresh"] = refresh
    return item


def _route(state, cur):
    """(the learner's route, their target subject). A route needs a subject to lead to: without one it is the
    full route."""
    route = (state.get("settings") or {}).get("route") or C.ROUTE_DEFAULT
    target = (state.get("learner") or {}).get("target")
    if not target or not cur.closure(target):
        return C.ROUTE_DEFAULT, None
    return route if route in C.ROUTES else C.ROUTE_DEFAULT, target


def path(state, cur):
    """The concepts on the way to the end of the learner's target subject, by their route: every subject up to and
    including it, with anything it rests on beyond them (full); only what it rests on, and its own (direct);
    or its own alone (jump). With no target, the whole curriculum."""
    route, target = _route(state, cur)
    if target is None:
        return set(cur.ids())
    if route == "jump":
        return set(cid for cid in cur.ids() if cur.domain(cid) == target)
    on_path = set(cur.closure(target))
    if route != "direct":
        rank = cur.domain_rank(target)
        on_path.update(cid for cid in cur.ids() if cur.domain_rank(cur.domain(cid)) <= rank)
    return on_path


def pace(state, cur):
    """How far the learner's route runs: {"route", "target", "to_target", "by_subject", "say"}. `to_target`
    counts the concepts on the way to the end of the target (path)."""
    settings = state.get("settings") or {}
    route, target = settings.get("route") or C.ROUTE_DEFAULT, _route(state, cur)[1]
    subjects, totals = _subjects(cur)
    included = path(state, cur)
    counts = {}
    for cid in included:
        counts[cur.domain(cid)] = counts.get(cur.domain(cid), 0) + 1
    by_subject = [{"domain": domain, "included": counts[domain], "total": totals[domain]}
                  for domain in subjects if counts.get(domain)]
    names = _subject_names(cur)
    if target is None:
        first = "The whole course is %d concepts in %d subjects, from %s to %s." % (
            len(included), len(subjects), names(subjects[0]), names(subjects[-1]))
    elif route == "jump":
        first = ("Straight through %s: all %d of its concepts, one after another, filling in what they rest on as "
                 "it comes up; the rest of the course comes afterward." % (names(target), len(included)))
    else:
        parts = []
        for entry in by_subject:
            name = names(entry["domain"])
            if entry["included"] == entry["total"]:
                parts.append("all %d of %s" % (entry["total"], name))
            else:
                parts.append("%d of %s %d" % (entry["included"], _possessive(name), entry["total"]))
        if len(parts) == 1:
            listed = parts[0]
        elif route == "direct":
            listed = "%s, with %s coming in as they open" % (names_of(parts[:-1]), parts[-1])
        else:
            listed = "%s, then %s" % (names_of(parts[:-1]), parts[-1])
        first = "The %s route to %s is %d concepts: %s" % (
            "direct" if route == "direct" else "full", names(target), len(included), listed)
        first += "; the rest of the course comes afterward." if len(included) < len(cur.ids()) else "."
    return {"route": route, "target": target, "to_target": len(included), "by_subject": by_subject,
            "say": first}


def how_long(state, cur):
    """What simulations of the engine say about the pace. Apart from `pace`, and only in the reply of
    `progress`: the figures are for a learner who asks, and told unasked they discourage."""
    return _simulated_pace_text(state.get("settings") or {}, whole_course=_route(state, cur)[1] is None)


def _simulated_pace_text(settings, whole_course):
    wanted = settings.get("daily_goal_minutes") or C.GOAL_DEFAULT
    minutes = min(sorted(SIMULATED_PACE), key=lambda key: abs(key - wanted))
    days = _days_per_week({"settings": settings})
    every_years, every_concepts = SIMULATED_PACE[minutes]["every_day"]
    four_years, four_concepts = SIMULATED_PACE[minutes]["four_days"]
    ran_over = (" (20 to 25 in practice, since a lesson alone takes %d)" % C.NEW_MINUTES
                if minutes == C.GOAL_CHOICES[0] else "")
    learner = "a learner who gets four answers in five right completed about %d concepts in the first %d days"
    right = "a learner who gets every answer right finished the whole course in %s"
    own = "%s a week" % _count_text(days, "day")
    if days == DAYS_IN_WEEK or days == PACE_FOUR_DAYS:
        every = days == DAYS_IN_WEEK
        text = "In simulations at %d minutes %s%s, " % (
            minutes, "every day" if every else "four days a week", ran_over)
        if whole_course:
            text += right % _years_text(every_years if every else four_years) + ", and "
        text += learner % (every_concepts if every else four_concepts, PACE_SIMULATED_DAYS)
    elif days > PACE_FOUR_DAYS:
        text = "In simulations at %d minutes a day%s, " % (minutes, ran_over)
        if whole_course:
            text += (right % _years_text(every_years) + " studying every day and %s four days a week, and "
                     % _years_text(four_years))
        text += (learner % (every_concepts, PACE_SIMULATED_DAYS)
                 + " studying every day and about %d four days a week, so %s falls between the two"
                 % (four_concepts, own))
    else:
        text = "In simulations at %d minutes four days a week%s, " % (minutes, ran_over)
        if whole_course:
            text += right % _years_text(four_years) + " (longer at %s), and " % own
        text += (learner % (four_concepts, PACE_SIMULATED_DAYS)
                 + ", so at %s expect fewer than %d" % (own, four_concepts))
    return text + (
        ". Those learners never forget between sittings; people do, and complete fewer, perhaps far fewer. "
        "After %s of study I can project a finish date from your own pace." % (
            _count_text(C.PACE_MIN_HISTORY_DAYS // DAYS_IN_WEEK, "week")
            if C.PACE_MIN_HISTORY_DAYS % DAYS_IN_WEEK == 0 else "%d days" % C.PACE_MIN_HISTORY_DAYS))


def _subjects(cur):
    totals, first_seen = {}, []
    for cid in cur.ids():
        domain = cur.domain(cid)
        if domain not in totals:
            totals[domain] = 0
            first_seen.append(domain)
        totals[domain] += 1
    order = sorted(first_seen, key=lambda domain: (cur.domain_rank(domain), first_seen.index(domain)))
    return order, totals


def _subject_names(cur):
    try:
        known = dict((entry["domain"], entry.get("display_name")) for entry in cur.domains())
    except AttributeError:
        known = {}
    return lambda domain: known.get(domain) or _domain_label(domain)


def _possessive(name):
    return name + ("'" if name.endswith("s") else "'s")


def _count_text(n, unit):
    word = NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else str(n)
    return "%s %s%s" % (word, unit, "" if n == 1 else "s")


def _years_text(years):
    """A simulated number of years in words, to the nearest half year ("just under 2 years")."""
    halves = math.floor(years * 2 + 0.5) / 2.0
    whole = int(halves)
    if halves < 0.5:
        return "under half a year"
    if halves == whole:
        amount = "1 year" if whole == 1 else "%d years" % whole
    else:
        amount = "half a year" if whole == 0 else "%d and a half years" % whole
    slack = PACE_ABOUT_YEARS + 1e-9
    if years < halves - slack:
        return "just under " + amount
    if years > halves + slack:
        return "just over " + amount
    return "about " + amount


def _new_candidates(view, domain):
    """The new material open now, in the order it is offered: begun lessons first (a finished one before one that
    is not), then course order. On the direct route the target subject's own topics come before that, as soon
    as they are open, then the other topics on the way to it. On the jump route the target's topics are all
    open, and go on from the one whose lesson was begun last; the ones passed over come after the last."""
    cur = view.cur
    route, target = _route(view.state, cur)
    toward = set(cur.closure(target)) if route != C.ROUTE_DEFAULT else None
    reached = -1
    if route == "jump":
        begun = [cid for cid in view.touched() if cur.domain(cid) == target and view.row(cid)["lesson_started"]]
        if begun:
            last = max(begun, key=lambda cid: (view.row(cid)["lesson_started"], view.position(cid)))
            reached = view.position(last)
    candidates = [cid for cid in cur.ids()
                  if (domain is None or cur.domain(cid) == domain) and view.is_new_candidate(cid)]
    candidates.sort(key=lambda cid: (not _lesson_begun(view, cid), not view.row(cid)["lesson_done"],
                                     toward is not None and cur.domain(cid) != target,
                                     toward is not None and cid not in toward,
                                     cur.domain(cid) == target and view.position(cid) < reached,
                                     cur.domain_rank(cur.domain(cid)), view.position(cid)))
    return candidates


def go_on(state, cur, today):
    """For a learner who had their last lesson in a later subject than the one the course order takes up next:
    the topic that comes next there, {"subject", "id", "title", "say"}. None when the plan leads there by itself
    (another route, or that subject's turn), or nothing is left there."""
    return _go_on(_View(state, cur, today))


def _go_on(view):
    cur, state = view.cur, view.state
    begun = [cid for cid in view.touched() if view.row(cid)["lesson_started"]]
    planned = _new_candidates(view, None)
    if not begun or not planned or _route(state, cur)[0] != C.ROUTE_DEFAULT:
        return None
    subject = cur.domain(max(begun, key=lambda cid: (view.row(cid)["lesson_started"], view.position(cid))))
    if cur.domain_rank(subject) <= cur.domain_rank(cur.domain(planned[0])):
        return None
    jumping = dict(state, learner=dict(state.get("learner") or {}, target=subject),
                   settings=dict(state.get("settings") or {}, route="jump"))
    left = _new_candidates(_View(jumping, cur, view.today), subject)
    if not left:
        return None
    title = _title(cur, left[0])
    return {"subject": subject, "id": left[0], "title": title,
            "say": "That is the course order. To go on in %s instead, %s is next there%s."
                   % (_domain_label(subject), title, _rests_on(view, left[0]))}


def _new_item(view, cid):
    cur = view.cur
    row = view.row(cid)
    if row["lesson_done"]:
        return _item(cur, cid, "continue", C.QUIZ_MINUTES, "lesson done; the quiz is next")
    if row["lesson_started"]:
        return _item(cur, cid, "continue", C.NEW_MINUTES, "lesson already started")
    why = "next in " + _domain_label(cur.domain(cid))
    route, target = _route(view.state, cur)
    if route != C.ROUTE_DEFAULT and cur.domain(cid) != target and cid in cur.closure(target):
        why += ", needed for " + _domain_label(target)
    return _item(cur, cid, "new", C.NEW_MINUTES, why + _rests_on(view, cid))


def _rests_on(view, cid):
    """The end of a plan item's `why` for a concept taken ahead of what it rests on, which it names."""
    missing = view.blocked_by(cid)
    if not missing:
        return ""
    return "; it rests on %s, not held yet" % names_of([_title(view.cur, pid) for pid in missing], NAMES_SAID_MAX)


# --- small helpers ---------------------------------------------------------------------

def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = clock.parse_date(value)
    if parsed is None:
        raise ValueError("today must be a date or 'YYYY-MM-DD', got %r" % (value,))
    return parsed


def _check_domain(cur, domain):
    """`domain` must be a subject key of this curriculum, not a display name; else E_UNKNOWN_DOMAIN."""
    known = []
    for cid in cur.ids():
        name = cur.domain(cid)
        if name == domain:
            return
        if name not in known:
            known.append(name)
    raise EttaError("E_UNKNOWN_DOMAIN", "There is no subject called %r." % (domain,),
                    "Use one of: %s." % ", ".join(known))


def _days_per_week(state):
    per_week = (state.get("settings") or {}).get("days_per_week") or C.DAYS_PER_WEEK_DEFAULT
    low, high = C.DAYS_PER_WEEK_RANGE
    return max(low, min(high, int(per_week)))


def _last_sitting(state, today):
    """The learner's last study day before `today`, so that a plan holds still for the whole day: once
    last_active is today, that is previous_active, which the streak saved when the day changed. On the
    learner's first study day there is none, and today is returned."""
    streak = state.get("streak") or {}
    last = clock.parse_date(streak.get("last_active"))
    if last is not None and last == today:
        before = clock.parse_date(streak.get("previous_active"))
        if before is not None and before < today:
            return before
    return last


def _days_away(state, today):
    gap = clock.days_between(_last_sitting(state, _as_date(today)), today)
    return max(0, gap or 0)


def _title(cur, cid):
    return cur.meta(cid)["title"]


def _domain_label(domain):
    return str(domain).replace("_", " ").title()


def _item(cur, cid, kind, minutes, why):
    return {"id": cid, "title": _title(cur, cid), "domain": cur.domain(cid),
            "kind": kind, "est_minutes": minutes, "why": why}


def _review_reason(view, cid):
    row = view.row(cid)
    due = clock.parse_date(row["due"])
    if due is None:
        if view.unscheduled_too_long(cid):
            since = clock.days_between(row["last_correct"] or row["last_attempt"], view.today)
            return "last correct %d days ago" % since if row["last_correct"] else \
                "last quizzed %d days ago" % since
        return "due now"
    late = (view.today - due).days
    if late == 0:
        return "due today"
    if late > 0:
        return "due since " + _day_text(due, view.today)
    since_correct = clock.days_between(row["last_correct"], view.today)
    if since_correct is not None and since_correct >= C.FORCE_REVIEW_DAYS:
        return "last correct %d days ago" % since_correct
    return "mastery is fading"


def _pending_item(pending, cur, known):
    if not isinstance(pending, dict) or pending.get("pending") is False or not pending.get("quiz_id"):
        return None
    concept = pending.get("concept")
    if isinstance(concept, dict):
        cid, title = concept.get("id"), concept.get("title")
    else:
        cid, title = concept, pending.get("title")
    if cid is not None and cid not in known:
        return None
    if cid is not None and not title:
        title = _title(cur, cid)
    answered = (pending.get("phase") == "awaiting_judgment"
                or pending.get("answers") is not None)
    if answered:
        step, reason = "grade_quiz", "the answers to the quiz are in; it still needs grading"
    else:
        step, reason = "finish_quiz", "a quiz was started and is waiting for answers"
    return {"id": cid, "title": title or SHEET_TITLES.get(pending.get("kind"), "Placement check"),
            "reason": reason, "step": step,
            "quiz_id": pending["quiz_id"]}


def _resume_item(cur, cid, step, reason):
    return {"id": cid, "title": _title(cur, cid), "reason": reason, "step": step}


def _date_text(value):
    """The value as "YYYY-MM-DD", or "" when it is not a date, so that dates compare as text."""
    parsed = clock.parse_date(value)
    return parsed.isoformat() if parsed else ""


def _when(day_text, today):
    gap = clock.days_between(day_text, today)
    if gap is None:
        return "earlier"
    return {0: "today", 1: "yesterday", -1: "tomorrow"}.get(
        gap, "on " + _day_text(clock.parse_date(day_text), clock.parse_date(today)))


def _day_text(day, today=None):
    text = "%s, %s %d" % (WEEKDAY_NAMES[day.weekday()], MONTH_NAMES[day.month - 1], day.day)
    if today is not None and day.year != today.year:
        text += ", %d" % day.year
    return text
