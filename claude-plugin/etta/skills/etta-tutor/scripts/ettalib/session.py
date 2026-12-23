"""Where each concept stands today and what to study next.

This module owns two decisions. The first is where one concept stands on one day:
held, due, locked, in progress or completed (the `_View` class and the public functions
that ask it). The second is the day's study plan, built from those standings (`build`
and `_plan`). Other modules ask here instead of working out a standing or an order for
themselves. What they ask about one concept's row is a function of the row, stated once:
`why_not_held` and `overdue_days`, `last_quiz_passed` and `quiz_passed`, `counted_today`,
`checked_on`. `check_before` is the plan's rule for the check that comes before a lesson.
`_View` and the plan ask the same functions.

Everything here only READS the learner state; nothing is written. It reads no file and
never reads the clock: the day is always passed in as `today`. Two helpers the quiz flow
uses to keep a row's history work on what is handed to them and nothing else:
`push_recent` changes the row it is given, and `count_one_more` returns a new value. Saving
is the caller's work.

The faded mastery of an overdue review (mastery.decayed) is used only to order due
reviews that have waited equally long, a prerequisite keeps its
dependents open while its review is no more than OVERDUE_GRACE_DAYS late, and
reviews are served before new material inside an honest time budget (see
`build`).

A concept the learner has begun (any recorded activity: a lesson opened or
finished, or a quiz) never shows as locked, whatever prerequisites a newer
curriculum adds; ids in the state that the curriculum does not know are kept
and ignored.

`cur` is the curriculum (anything with ids, prereqs, dependents, domain,
domain_rank, closure and meta; `position` is used when it exists). `today` is
the learner's local date.

What a reviewer should hold this module to:
  - nothing here changes `state`;
  - the same arguments always give the same answer, with the keys of every dictionary
    in the same order: the command line prints them in the order they are built;
  - in a plan's queue the reviews come before the new material, and a review is never
    filtered by subject;
  - a lesson not yet begun is never planned without the check it needs, and at most
    CHECKS_PER_SESSION checks are planned for a day, counting those already taken;
  - requests change the order of new material only, never catch-up or consolidation;
  - a concept the learner has begun never shows as locked.
The plan's rules are written out once, as one table: PLAN_RULES below lists them in the
order they are applied, each with the function that applies it and the time ceiling it
answers to (`plan_ceilings`). docs/design/PLAN.md shows the same table with what the
simulations say about it.

Reading order: PLAN_RULES, then `_View` (one day's standing of each concept; everything
else asks it), then `build`, then `_plan` and the steps below it, in the order it calls them.
The public functions at the top are thin: most build a `_View` and ask it one question.
`pace` and the helpers after it only put numbers into words.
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
REVIEWS_LEFT_OUT_SHOWN = 3      # due reviews named in a plan's reviews_left_out, to keep the status payload small
HELD_BACK_TITLES = 3            # weak concepts named in a plan's held_back.settling
TESTOUT_MINUTES = C.TESTOUT_MINUTES
TESTOUT_KIND = "testout"        # the queue kind of a test-out the learner asked for (state["requests"])
REQUEST_KINDS = ("lesson", TESTOUT_KIND)   # what a request in state["requests"] may ask for
# The row's counter of a day's quizzes of one kind ({"date", "n"}), by the kind (counted_today).
DAY_COUNTERS = {"retry": "retries", TESTOUT_KIND: "testouts"}
# Why a concept does not count as known for what depends on it (why_not_held).
NOT_STARTED = "not started"     # never quizzed and not placed
UNDER_GATE = "under the gate"   # quizzed, with mastery under GATE
OVERDUE = "overdue"             # at the gate, its review more than OVERDUE_GRACE_DAYS late

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")

# The pace the engine's own simulations show (tests/test_engine_simulation.py, which checks
# every figure here, REAL_LEARNER_RANGE_30 included, against a fresh run). By daily minutes,
# then by "every_day" or "four_days" (a week): (years the learner who gets every answer right
# needs for the whole course, concepts the learner who gets four answers in five right
# completes in the first PACE_SIMULATED_DAYS days). Neither of those learners forgets.
SIMULATED_PACE = {
    15: {"every_day": (2.9, 70), "four_days": (7.4, 45)},
    30: {"every_day": (1.8, 115), "four_days": (3.9, 65)},
    45: {"every_day": (1.5, 150), "four_days": (2.8, 85)},
    60: {"every_day": (1.0, 175), "four_days": (2.1, 95)},
}
PACE_SIMULATED_DAYS = 300       # the days the four-in-five learner was simulated for
PACE_YEAR_DAYS = 365            # days in a year, for the always-right learner's years
PACE_FOUR_DAYS = 4              # the days a week of the "four_days" figures
# Concepts completed in the first PACE_SIMULATED_DAYS days by two simulated learners who also
# forget between sittings, a struggling one and a strong one, at REAL_LEARNER_GOAL minutes
# PACE_FOUR_DAYS days a week. How they forget is an assumption, stated with the learners in
# tests/test_engine_simulation.py (ForgettingLearners), which holds each end to its runs.
REAL_LEARNER_RANGE_30 = (5, 80)
REAL_LEARNER_GOAL = 30
PACE_ABOUT_YEARS = 0.1          # a year figure this close to a half year is "about" it, else just under or over
NUMBER_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven")

# What the plan reads of a row that was never written: the fields marked PLAN in the one table
# of a row's fields (shape.ROW), in its order.
ROW_DEFAULTS = shape.row_defaults(shape.PLAN)

# What a quiz in progress with no single concept is called when it is resumed.
SHEET_TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}

# Queue item kinds. "review" and "relearn" are due reviews; "check" is the
# first quiz on a placed concept just before something that builds on it
# (counted with the reviews); "continue" and "new" are concepts not yet quizzed;
# "testout" is a test-out the learner asked for (counted with the new material).
REVIEW_KINDS = ("review", "relearn", "check")
NEW_KINDS = ("continue", "new")
# The quizzes that tell whether the learner's recent work is passing, for the weekly
# new-concept rule (not milestones, placements or test-outs, which measure something else).
WEEKLY_NEW_QUIZ_KINDS = ("standard", "review", "mixed", "retry", "check")


# --- the plan's rules, as one table ----------------------------------------------------------

def plan_ceilings(goal):
    """The four time ceilings of a plan sized for `goal` minutes, by name. Every rule of
    PLAN_RULES that claims minutes of the sitting answers to one of them, to the learner's
    daily goal, or to none.

      half      the reviews' share of the goal while new material is on offer
      goal      the minutes the plan is sized for: the daily goal, or today's --minutes
      stretch   the goal and one plain review more
      limit     the goal and one new concept more: the furthest a rule may run a plan on
                purpose (a claim that answers to no ceiling can still pass it; see PLAN_RULES)
    """
    return {"half": goal // 2, "goal": goal, "stretch": goal + C.REVIEW_MINUTES,
            "limit": goal + C.NEW_MINUTES}


# The rules of the daily plan, in the order they are applied: (the rule, the function that
# applies it, the ceiling it answers to, what it claims). `_plan` calls the steps in this
# order and `build` applies the last one. A ceiling is a name from plan_ceilings; "daily goal"
# for a rule judged against the learner's setting whatever time today has; or "none" for a
# claim made whatever it costs. Three claims are made at any cost (the begun lesson, the
# first review and the begun lesson's check), and a check that comes alone is not counted
# against a ceiling either, so together they can take a short plan past the limit:
# docs/design/PLAN.md, "Where the rules contradict each other". That document shows this table
# (tests/test_engine_session.py holds the two to each other) and what the simulations pin.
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
     "What the learner asked for comes first among the new material, after a begun lesson. A "
     "request changes the order only, never catch-up or consolidation."),
    ("the begun lesson", "_new_material", "none",
     "The first lesson begun and not yet quizzed keeps its slot in every mode. Its minutes are "
     "set aside before any review is chosen."),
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
     "A new concept that builds on a placed concept never quizzed comes with that concept's "
     "check, counted with the reviews, when it still fits by the two rules above once the check "
     "is paid for. When it does not, the check comes alone and the concept waits; when today's "
     "check is used, the concept waits."),
    ("the next candidate", "_stand_in", "stretch",
     "When a concept waits for its check, the next candidate in order that needs no check "
     "takes the free slot when everything chosen and it stay within the ceiling (or, with "
     "nothing else new chosen, while everything chosen stays within half the goal)."),
    ("reviews again", "_reviews_again", "goal",
     "When new material was planned and none is left after the checks, outside catch-up, the "
     "reviews go on from where they stopped while the reviews and checks stay within the "
     "ceiling (an urgent one: within the limit); then one more review, by its rule above."),
    ("the milestone", "_room_for_milestone", "limit",
     "A due milestone sheet is counted in the plan's minutes when the total stays within the "
     "ceiling. Nothing gives way for it."),
)


def learner_row(state, cid):
    """The learner's row for one concept with defaults filled in (a copy).

    state["concepts"] is sparse: a concept never touched has no row at all.
    """
    return _filled((state.get("concepts") or {}).get(cid))


def _filled(stored):
    """A stored row (or None) with every default filled in: a copy whose lists the caller may
    change, with only well-formed entries kept in `recent`."""
    row = dict(ROW_DEFAULTS)
    row.update(stored or {})
    row["window"] = list(row["window"] or [])
    row["recent"] = [q for q in (row["recent"] or []) if isinstance(q, dict)]
    return row


def _read_only(stored):
    """_filled without the copies, for _View (which never changes a row)."""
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
    """True when this concept counts as known for unlocking what depends on it."""
    return _View(state, cur, today).held(cid)


def why_not_held(row, today):
    """Why the concept of this stored row does not count as known for unlocking what depends
    on it: NOT_STARTED, UNDER_GATE or OVERDUE, or None when it does count. A concept never
    quizzed is held only when it was placed; a quizzed one while its mastery is at the gate
    and its review is no more than OVERDUE_GRACE_DAYS late. `held` is this rule and no
    other; the brief asks here for the reason it gives the tutor."""
    return _why_not_held(_read_only(row), _as_date(today))


def _why_not_held(row, today):
    """why_not_held for a row _read_only has filled in and `today` as a date."""
    if row["attempts"] == 0:
        return None if row["seeded"] else NOT_STARTED
    if row["_mastery"] < C.GATE:
        return UNDER_GATE
    if _overdue_days(row, today) > C.OVERDUE_GRACE_DAYS:
        return OVERDUE
    return None


def overdue_days(row, today):
    """Whole days the review of this stored row is past its date on `today`; 0 when it is
    not overdue or was never scheduled."""
    return _overdue_days(_read_only(row), _as_date(today))


def _overdue_days(row, today):
    """overdue_days for a row _read_only has filled in and `today` as a date."""
    due = row["_due"]
    return max(0, (today - due).days) if due is not None else 0


def check_before(state, cur, cid, today):
    """The placed, never-quizzed direct prerequisites to check before new material `cid`, in
    course order; [] when there is none, or when one of its prerequisites was checked today
    (see _View.check_before). The plan, a request's standing and the brief all ask here."""
    return _View(state, cur, today).check_before(cid)


def effective(state, cid, today):
    """Mastery after forgetting: it fades only while a review is overdue."""
    return _View(state, None, today).effective(cid)


def is_due(state, cid, today):
    """True when an attempted concept should be reviewed today."""
    return _View(state, None, today).is_due(cid)


def status(state, cur, cid, today):
    """{"status": locked|available|in_progress|completed, "review_due", "unverified", "blocked_by"}.

    `unverified` marks a concept placed as known but never actually quizzed.
    `blocked_by` lists the prerequisites keeping a locked concept locked.
    """
    return _View(state, cur, today).status(cid)


def statuses(state, cur, today, ids=None):
    """status() for many concepts at once ({id: status}), sharing one day's view.

    Much cheaper than calling status() per concept on the whole curriculum.
    """
    view = _View(state, cur, today)
    return {cid: view.status(cid) for cid in (cur.ids() if ids is None else ids)}


def counts(state, cur, today):
    """How many concepts are in each status, over the whole curriculum."""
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


def build(state, cur, today, minutes=None, domain=None):
    """Today's study plan. PURE READ, for today or any later day (`session --tomorrow`
    builds the next day's plan this way).

    `minutes` overrides the daily goal for this one plan: it sizes the plan, but
    catch-up is still judged against the learner's daily goal, because a backlog is
    measured against the normal goal, not tonight's time. When the first item is
    longer than `minutes`, "too_short" is true. `domain` restricts the NEW concepts
    to one subject (reviews are never filtered).

    Returns {"date", "mode", "queue", "n_review", "n_new", "n_due_total",
    "estimated_minutes", "goal_minutes", "over_goal_by", "days_away"} plus,
    when they apply, "minutes_today", "too_short", "next_due", "mixed_option",
    "milestone", "consolidate", "held_back", "weekly_new", "reviews_left_out",
    "domain" and "domain_blocked". Modes: first_run, normal, catch_up,
    all_caught_up, maintenance (everything completed, reviews due) and finished
    (everything completed, nothing due).

    With no `minutes`, "minutes_today" is the time already studied today
    (store.minutes_on) and "over_goal_by" counts it with the plan's own minutes;
    the plan's contents do not depend on it. With `minutes`, it is left out.
    "reviews_left_out" names ({"id", "title"}) due reviews that did not fit in
    today's time, the first REVIEWS_LEFT_OUT_SHOWN of them. "held_back" says why no
    new topic comes while weak ones settle (see _held_back).

    Requests the learner agreed (state["requests"], see _requests) fill the
    new-material slots before course order: a lesson request as a "new" item (its
    check first, under the one-check-a-day rule), a test-out request as a
    "testout" item. Requests never override catch-up or consolidation.

    A milestone that is due is priced ("est_minutes") and counted in the plan's
    minutes when it fits within goal + NEW_MINUTES (see _room_for_milestone):
    "milestone" then has "counted": true and its minutes are in "estimated_minutes".
    """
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
    if not (state.get("onboarding") or {}).get("complete"):
        return plan

    new_per_session = int(settings.get("new_concepts_per_session") or C.NEW_PER_SESSION_DEFAULT)
    planned = _plan(view, goal, new_per_session, plan["days_away"], domain, daily_goal)
    catch_up = planned.pop("catch_up")
    plan.update(planned)

    mile = view.milestone()
    counted = False
    if mile["due"]:
        # Its own name: `minutes` is the caller's time for this sitting, which "too_short"
        # below still has to read.
        mile_minutes = C.MILESTONE_MINUTES_PER_CONCEPT * min(mile["completed"], C.MILESTONE_MAX_CONCEPTS)
        counted = _room_for_milestone(plan, mile_minutes, plan_ceilings(goal)["limit"])
        plan["milestone"] = {"due": True, "last": mile["last"], "est_minutes": mile_minutes,
                             "counted": counted}

    queue = plan["queue"]
    plan["n_review"] = sum(1 for item in queue if item["kind"] in REVIEW_KINDS)
    plan["n_new"] = len(queue) - plan["n_review"]
    plan["estimated_minutes"] = (sum(item["est_minutes"] for item in queue)
                                 + (plan["milestone"]["est_minutes"] if counted else 0))
    plan["over_goal_by"] = max(0, studied + plan["estimated_minutes"] - goal)
    if minutes and queue and queue[0]["est_minutes"] > minutes:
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
    """The mode of a plan for a learner past onboarding (before that it is "first_run").
    A milestone counted in the plan's minutes is something to do, like an item in the queue."""
    if view.all_completed():
        return "maintenance" if queue or milestone_counted else "finished"
    if not queue and not milestone_counted:
        return "all_caught_up"
    if catch_up:
        return "catch_up"
    return "normal"


def _room_for_milestone(plan, minutes, limit):
    """Is there room in `plan` for the milestone sheet's `minutes`? It is counted in the
    plan's minutes when the total stays within `limit` (goal + NEW_MINUTES); nothing in the
    queue gives way for it. Otherwise it is not counted: the tutor offers it as an extra,
    with its minutes said, or for a later sitting (it stays due)."""
    return sum(item["est_minutes"] for item in plan["queue"]) + minutes <= limit


def due_reviews(state, cur, today):
    """Ids of every review due today, in the order a plan would serve them:
    urgent first (the longest waiting first), then those holding back
    unstarted work, then the most faded, then canonical position.
    """
    return _View(state, cur, today).due_in_order()


def plain_due(state, cur, today):
    """Ids of every plain review due today (not a refresh after a quiz that was not a pass,
    not a relearn), in the order a plan serves them, whatever time the plan has.

    The plain reviews of any plan `build` can make for today, with any `minutes` or
    `domain`, are a leading part of this list, so a mixed sheet a plan offered can always
    be planned from it.
    """
    view = _View(state, cur, today)
    return [cid for cid in view.due_in_order() if _review_kind(view, cid)[0] == "review"]


def plain_reviews(plan):
    """Ids of the plain reviews in a plan: kind "review" and not a refresh.

    These are the concepts a mixed review sheet may cover.
    """
    return [item["id"] for item in plan.get("queue", [])
            if item["kind"] == "review" and not item.get("refresh")]


def next_up(state, cur, today, exclude=None, domain=None):
    """The first item of today's queue, skipping the concept id(s) in `exclude`.

    Never None while the learner has something to do. When today's plan holds
    nothing else (say a failed check has just locked again what was waiting on
    it, or today's one check is spent), it names the open retry ({"kind":
    "retry"}), else the concept not yet held that comes back soonest ("relearn"
    or "review", with "on": its date), else the first item of the next day's plan
    (see _after_the_plan).
    """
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
    """next_up when today's plan is used up: a retry open today (_View.retry_offered), then
    the soonest relearn or review of a started concept that is not complete. A concept whose
    check did not hold up gets no retry (a check is a measurement); when it was placed and
    never taught it needs its first lesson, and comes as a relearn marked after_check, as
    the plan shows it. When every started concept
    is complete, the first item of the next day's plan that is not in `first` (built as a
    pure read), with "on" set to that date and "; next sitting" added to its why; a
    check keeps its "for" and "alone". None only when that plan is empty too."""
    view = _View(state, cur, today)
    known = set(cur.ids())
    started = [cid for cid in first if cid in known]
    started += [cid for cid in cur.ids() if cid not in started]
    started = [cid for cid in started if view.row(cid)["attempts"] > 0]
    unheld = [cid for cid in started if view.status(cid)["status"] != "completed"]
    for cid in unheld:
        if view.retry_offered(cid):
            return _item(cur, cid, "retry", C.REVIEW_MINUTES,
                         "not complete yet; a short %d-question retry is open today"
                         % C.QUIZ_KINDS["retry"][0])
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
    item["why"] += "; it comes back on %s" % when
    return item


def struggling(state, cur, cid, today=None):
    """Is the learner stuck on this concept, and which prerequisites to revisit first.

    Two reasons raise the flag. The first rests on evidence, not on the number of
    quizzes: the window holds STRUGGLE_MIN_ANSWERS answers or more, mastery is under
    STRUGGLE_MAX_MASTERY and the last quiz was not a pass (streak 0). So a first quiz
    that goes badly can raise it at once. The second is a plateau, marked
    "reason": "plateau" with the number of "quizzes": PLATEAU_MIN_QUIZZES quizzes or
    more on a concept that has never been completed and is still under the gate, with
    PLATEAU_MIN_ANSWERS answers or more in the window. It is advice for the tutor
    only: the plan is the same with and without it.
    The detour lists direct prerequisites placed but never quizzed first, then
    those under the gate, at most C.DETOUR_MAX.
    """
    row = learner_row(state, cid)
    answers = len(row["window"][-C.WINDOW:])
    flag = (answers >= C.STRUGGLE_MIN_ANSWERS
            and row["mastery"] < C.STRUGGLE_MAX_MASTERY
            and row["streak"] == 0)
    plateau = (not flag and row["attempts"] >= C.PLATEAU_MIN_QUIZZES and answers >= C.PLATEAU_MIN_ANSWERS
               and not row.get("completed_on") and not mastery_calc.at_gate(row["mastery"]))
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
    """The one thing to pick up where the learner left off, or None.

    In this order: the quiz in progress (pass `pending`: the result of
    quizflow.status() or the pending quiz file, since this module reads only
    the state); the most recent lesson started or finished with no quiz yet;
    the most recently quizzed concept that is not completed (a retry when it
    was quizzed today and a retry is offered (retry_available), else its review, or for
    a placed concept whose check failed its first lesson). Returns {"id", "title", "reason",
    "step"}; step is one of finish_quiz, grade_quiz, finish_lesson, take_quiz,
    retry, review. A pending placement quiz has id None.
    """
    view = _View(state, cur, today)
    item = _pending_item(pending, cur, view.known)
    if item is not None:
        return item

    lessons, quizzed = [], []
    for cid in (state.get("concepts") or {}):
        if cid not in view.known:
            continue   # an id from another curriculum version: kept, ignored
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
        # Shown as the learner sees mastery elsewhere: never at the gate while not complete.
        standing = "not completed yet (mastery %d%%, last quiz %s)" % (
            mastery_calc.percent_shown(row["mastery"], False), _when(when, view.today))
        quizzed_today = _date_text(row["last_attempt"]) == view.today.isoformat()
        if quizzed_today and view.retry_offered(cid):
            # A retry belongs to the day of the quiz; on a later day the plan's review is the step.
            return _resume_item(cur, cid, "retry",
                                standing + "; a short retry is still available today")
        due = clock.parse_date(row["due"])
        waits = due is not None and due > view.today
        if failed_check(row):
            # As the plan shows it: a relearn marked after_check, the concept's first lesson.
            later = "its lesson comes " + _when(due.isoformat(), view.today) if waits else "its lesson is next"
            return _resume_item(cur, cid, "review", standing + "; placed, but its check showed it was "
                                "never learned, so " + later)
        later = "the review comes back " + _when(due.isoformat(), view.today) if waits else "its review is due"
        lead = "; "
        if quizzed_today:
            used = view.retries_today(cid) >= C.RETRIES_OFFERED_PER_DAY
            lead = "; today's retry is used, so " if used else "; a check has no retry, so "
        return _resume_item(cur, cid, "review", standing + lead + later)
    return None


def testout_outside(state, cur, cid, today):
    """Subjects other than this concept's own holding prerequisites the learner does not
    hold yet, in course order (empty when a test-out on it may be taken).

    A test-out on one concept vouches only for its own subject: a pass on a
    far-ahead concept is no evidence for calculus or for a subject the learner
    just failed. Another subject is placed by its capstone's test-out.
    """
    return _outside(_View(state, cur, today), cid)


def _outside(view, cid):
    """testout_outside on one day's view."""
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


def testout_offer(state, cur, cid, today):
    """The test-out half of an E_LOCKED fix, to follow "Teach or review the prerequisite
    first": an offer when one may be taken, else why not."""
    outside = testout_outside(state, cur, cid, today)
    opens = testout_reopens(state, cur, cid, today)
    if not outside and opens is not None:
        return "; a test-out on %s opens again %s." % (cid, _when(opens.isoformat(), today))
    if not outside:
        return ", or offer a test-out quiz: quiz new %s --kind testout." % cid
    first = outside[0]
    capstone = cur.capstone(first)
    text = ("; a test-out on %s is not offered: it rests on %s, which the learner does not hold yet"
            % (cid, _names_of(_domain_label(d) for d in outside)))
    if capstone:
        text += "; %s's capstone test-out places that subject (quiz new %s --kind testout)" % (
            _domain_label(first), capstone)
    return text + "."


def testout_reopens(state, cur, cid, today):
    """The first day a test-out on this concept is open again when that is after `today`,
    else None (see _View.testout_reopens): the wait after one that was not passed, without
    the day's limit. For saying when that wait ends; whether a test-out may be sat is
    testout_waits."""
    return _View(state, cur, today).testout_reopens(cid)


def testout_waits(state, cur, cid, today):
    """The first day another test-out on this concept may be sat when that is after `today`,
    else None (see _View.testout_waits). quiz new refuses on it, the plan leaves a test-out
    out on it, and the reply to a test-out that was not passed names it: one answer, so
    what the learner is told is what the next `quiz new` does."""
    return _View(state, cur, today).testout_waits(cid)


def _names_of(items):
    """"A", "A and B" or "A, B and C": the names as a sentence lists them."""
    items = list(items)
    return items[0] if len(items) == 1 else "%s and %s" % (", ".join(items[:-1]), items[-1])


def quiz_passed(entry):
    """Was this `recent` entry a pass? Its "passed" mark when it has one (a mixed sheet's
    share may pass with one slip), else its percent against PASS_FRACTION."""
    if isinstance(entry.get("passed"), bool):
        return entry["passed"]
    percent = entry.get("percent")
    return (isinstance(percent, (int, float)) and not isinstance(percent, bool)
            and percent >= C.PASS_FRACTION * PERCENT)


def last_quiz_passed(row):
    """Was the last quiz on this row's concept a pass? The newest `recent` entry says so when
    it carries "passed" (a mixed sheet's share may pass with one slip); otherwise streak 0
    means it was not, and neither was a newest entry under PASS_FRACTION. The plan and the
    brief both ask here."""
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
    """Has the learner left this recorded mistake behind? True once its concept (`row`) has
    had MISTAKE_SETTLED_AFTER passed quizzes on days after the day the mistake was last
    seen. A mistake seen again takes the new date, so "passed since" is "not made since".
    Read from the row's `recent` quizzes; a milestone's share carries no "passed" mark and
    does not count. The brief and the dashboard both ask here: a settled mistake is
    history, not a habit to re-test or to watch."""
    seen = _date_text(mistake.get("date"))
    if not seen:
        return False
    later = [quiz for quiz in row.get("recent") or []
             if isinstance(quiz, dict) and quiz.get("kind") != "milestone"
             and (_date_text(quiz.get("date")) or "") > seen and quiz_passed(quiz)]
    return len(later) >= C.MISTAKE_SETTLED_AFTER


def push_recent(row, entry):
    """Put a quiz's `recent` entry on the row, newest first, keeping RECENT_QUIZZES_KEPT. The
    quiz flow builds the entry ({"date", "kind", "percent", "quiz_id", "passed"}; "passed"
    is the passing score's verdict, which a mixed sheet's share may give with one slip) and the
    simulation builds a shorter one; both call this.

    The weekly new-topic rule reads the quizzes as they stood at the start of the
    learner's day, but a quiz today can push an older one out of `recent`. So the first
    time that happens on a day, the row keeps `recent_at_day_start` ({"date", "recent"}:
    the list just before), and the rule reads that for the rest of the day. A snapshot
    from an earlier day is dropped.
    """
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
    """The row's `recent` quizzes as they stood at the start of the learner's local `today`:
    those dated before today, read from `recent_at_day_start` when a quiz today pushed
    one out (see push_recent)."""
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    start = row.get("recent_at_day_start")
    entries = row.get("recent") or []
    if isinstance(start, dict) and start.get("date") == day and isinstance(start.get("recent"), list):
        entries = start["recent"]
    return [quiz for quiz in entries if isinstance(quiz, dict) and str(quiz.get("date"))[:10] < day]


def missed_twice_today(row, today):
    """The two newest quizzes on this concept were both missed, both on the learner's local
    `today` (a milestone, a look back rather than a test, does not count as a miss). The
    quiz result and the concept's briefs then carry advice: a different angle, a break, or
    something else for a while, with the choice left to the learner."""
    recent = [quiz for quiz in (row.get("recent") or []) if isinstance(quiz, dict)][:2]
    if len(recent) < 2:
        return False
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    return all(str(quiz.get("date"))[:10] == day and quiz.get("kind") != "milestone"
               and not quiz_passed(quiz) for quiz in recent)


def failed_check(row):
    """A placed concept whose only quizzes are a check it did not pass, and never taught:
    the learner showed they do not know it, so it needs a first lesson, pitched no higher
    than the check measured (not a refresh, and not one band up)."""
    recent = [quiz for quiz in (row.get("recent") or []) if isinstance(quiz, dict)]
    if not row.get("seeded") or row.get("attempts", 0) <= 0 or row.get("lesson_done") or not recent:
        return False
    if any(quiz.get("kind") != "check" for quiz in recent) or check_short(row):
        return False
    return not mastery_calc.at_gate(row.get("mastery") or 0.0)


def check_short(row):
    """The newest quiz on this concept is a check that was passed on the answers that counted,
    but fewer than MIN_EVIDENCE_ROWS answers are on record (a question was set aside, as a
    repeat or for a wrong key), so mastery is capped under the gate. The check is an answer short, not failed:
    a short retry settles it, and until then it is an ordinary concept not yet complete."""
    newest = _newest_quiz(row)
    return (newest.get("kind") == "check" and quiz_passed(newest)
            and len((row.get("window") or [])[-C.WINDOW:]) < C.MIN_EVIDENCE_ROWS)


def _newest_quiz(row):
    """The newest entry of the row's `recent` quizzes, or {} when it has none."""
    recent = row.get("recent") or []
    return recent[0] if recent and isinstance(recent[0], dict) else {}


def checked_on(row, day):
    """Was this concept's check recorded on `day` (an ISO date)? Read from the row's
    `checked_on` date, which the quiz flow keeps, so the one-check-a-day rule never depends
    on how many quizzes `recent` still remembers. A row written before that field existed
    is read from `recent` instead."""
    if row.get("checked_on") == day:
        return True
    return any(isinstance(quiz, dict) and quiz.get("kind") == "check" and str(quiz.get("date"))[:10] == day
               for quiz in row.get("recent") or [])


def retries_today(state, cid, today):
    """How many retry quizzes on this concept were recorded on the learner's local `today`.

    Read from the row's `retries` field ({"date", "n"}, kept by the quiz flow).
    A row written before that field existed is read from `recent` instead; the
    larger of the two counts. It decides whether a retry is still offered today;
    it never refuses a quiz.
    """
    return _View(state, None, today).retries_today(cid)


def counted_today(row, kind, today):
    """How many quizzes of `kind` ("retry" or "testout") on this row's concept were recorded
    on the learner's local `today`: the row's counter for that kind (DAY_COUNTERS: `retries`
    or `testouts`, kept by the quiz flow) or its `recent` quizzes, whichever says more. The
    plan, the retry offer and quiz new all ask here."""
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    remembered = sum(1 for quiz in row.get("recent") or []
                     if isinstance(quiz, dict) and quiz.get("kind") == kind
                     and str(quiz.get("date"))[:10] == day)
    return max(remembered, counted_on(row.get(DAY_COUNTERS[kind]), day))


def counted_on(stored, day):
    """n of a {"date", "n"} counter kept on a row (`retries`, `testouts`) when it is for `day`
    ("YYYY-MM-DD"); 0 when it is for another day or is not a counter."""
    if isinstance(stored, dict) and stored.get("date") == day:
        n = stored.get("n")
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            return n
    return 0


def count_one_more(stored, day):
    """A row's {"date", "n"} counter (`retries`, `testouts`) after one more on `day`
    ("YYYY-MM-DD")."""
    return {"date": day, "n": counted_on(stored, day) + 1}


def retry_available(state, cur, cid, today):
    """True when a short retry is offered today: the concept has been quizzed, is not
    completed, the RETRIES_OFFERED_PER_DAY offered today are not yet taken, and its newest
    quiz is not a check that did not hold up (that concept needs teaching, not another
    quiz; a check that is only an answer short, check_short, is settled by a retry).

    This is an offer, not a limit: a learner who wants to keep going may always quiz
    again (a second pass on the same day never pushes the review out). The quiz reply,
    next_up and resume all ask here, so they name a retry in the same cases.
    """
    return _View(state, cur, today).retry_offered(cid)


def milestone(state, cur, today):
    """Whether the monthly milestone review is due.

    {"due", "last", "completed", "needed", "next_on"}: due when at least
    MILESTONE_MIN_COMPLETED concepts are completed AND quizzed, and no
    milestone was recorded in the last MILESTONE_EVERY_DAYS days.
    `next_on` is the first date it can be due again (None when never taken).
    """
    return _View(state, cur, today).milestone()


def forecast(state, cur, today, days=C.FORECAST_DEFAULT_DAYS):
    """Reviews coming up: [{"date", "due", "ids", "titles"}] for today and the days after.

    Each attempted concept is counted once, on the first day it would be due
    if nothing were reviewed before then; anything already overdue lands on
    day 0. "ids" names the first FORECAST_IDS_SHOWN of them and "titles" their
    titles, in the same order (both empty on a day with none due).
    """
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
    """{id: canonical position} (cur.position() for every concept)."""
    return {cid: cur.position(cid) for cid in cur.ids()}


_POSITIONS = weakref.WeakKeyDictionary()   # by curriculum object: its positions(); they never change


def _cached_positions(cur):
    """positions(cur), worked out once for each curriculum object and remembered while it lives."""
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
    """A read-only look at the learner on one day.

    Answers are remembered per concept, because building a session asks about
    the same prerequisites many times.
    """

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
        # The learner's last study day before today when the record says so (see
        # _last_sitting), so the plan holds still for the whole day.
        self.last_sitting = _last_sitting(state, self.today)

    @property
    def known(self):
        """The ids the curriculum knows, as a set (worked out on first use)."""
        if self._known is None:
            self._known = set(self._order())
        return self._known

    def position(self, cid):
        """The concept's canonical position in the curriculum."""
        if self._positions is None:
            self._positions = _cached_positions(self.cur)
        return self._positions[cid]

    def _order(self):
        """The curriculum's ids, in the order of cur.ids()."""
        return _cached_positions(self.cur).keys()

    def row(self, cid):
        """The concept's row with defaults filled in. Read-only: rows may be shared."""
        found = self._rows.get(cid)
        if found is None:
            stored = self._stored.get(cid)
            found = _read_only(stored) if stored else _UNTOUCHED
            self._rows[cid] = found
        return found

    def touched(self):
        """Ids of the concepts the learner has a row for and the curriculum knows, in no order."""
        return [cid for cid in self._stored if cid in self.known]

    def mastery(self, cid):
        """Stored mastery, rounded as it is before any comparison with GATE."""
        return self.row(cid)["_mastery"]

    def completed_quizzed(self, cid):
        """Quizzed and completed (status "completed" with attempts > 0), cheaply."""
        if self.row(cid)["attempts"] <= 0:
            return False
        return self.mastery(cid) >= C.GATE

    def overdue_days(self, cid):
        """Whole days past the review date; 0 when not overdue or never scheduled."""
        return _overdue_days(self.row(cid), self.today)

    def effective(self, cid):
        """Mastery after forgetting (see the module's effective), remembered per concept."""
        if cid not in self._effective:
            row = self.row(cid)
            if row["seeded"] and row["attempts"] == 0:
                # A placement decision is not a memory: nothing to forget until
                # the learner really attempts the concept.
                days = None
            else:
                days = self.overdue_days(cid)
            self._effective[cid] = mastery_calc.decayed(row["mastery"], days, row["ease"])
        return self._effective[cid]

    def held(self, cid):
        """Does this concept count as known for unlocking what depends on it (the module's
        why_not_held gives no reason against)? Remembered per concept."""
        if cid not in self._held:
            self._held[cid] = _why_not_held(self.row(cid), self.today) is None
        return self._held[cid]

    def blocked_by(self, cid):
        """The direct prerequisites the learner does not hold, in the order the curriculum lists them."""
        return [pid for pid in self.cur.prereqs(cid) if not self.held(pid)]

    def is_due(self, cid):
        """Should this concept be reviewed today? Only a quizzed concept can be due: on or after
        its review date, or at once when it has none."""
        row = self.row(cid)
        if row["attempts"] == 0:
            return False
        due = row["_due"]
        # The scheduled date is trusted: long intervals play out in full.
        return due is None or due <= self.today

    def unscheduled_too_long(self, cid):
        """A quizzed concept with no review date whose last good quiz is FORCE_REVIEW_DAYS old."""
        row = self.row(cid)
        if row["_due"] is not None:
            return False
        since = clock.days_between(row["last_correct"] or row["last_attempt"], self.today)
        return since is not None and since >= C.FORCE_REVIEW_DAYS

    def aged(self, cid):
        """AGED_REVIEW_DAYS or more overdue (or unscheduled for FORCE_REVIEW_DAYS)."""
        return self.overdue_days(cid) >= C.AGED_REVIEW_DAYS or self.unscheduled_too_long(cid)

    def waited(self, cid):
        """Already due at the learner's last sitting: it has waited one sitting.

        The last sitting is the last study day before today, so the answer holds all
        day. In a record that does not keep the day before (no `previous_active`),
        later in a day the learner has already studied "overdue" stands in for it.
        """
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
        """How long a due review has waited, in days: since its review date, or for a
        quizzed concept with no review date, since its last good quiz (or last quiz)."""
        row = self.row(cid)
        if row["_due"] is not None:
            return max(0, (self.today - row["_due"]).days)
        since = clock.days_between(row["last_correct"] or row["last_attempt"], self.today)
        return max(0, since or 0)

    def due_in_order(self):
        """Due reviews in the order a plan serves them. Urgent reviews come first, the one
        that has waited longest first, so a completed concept cannot wait behind concepts
        that come back every day; then those that hold back work not yet started, then
        the most faded (mastery.decayed), then course order."""
        due = [cid for cid in self.touched() if self.is_due(cid)]

        def order(cid):
            urgent = self.urgent(cid)
            return (not urgent, -self.days_waiting(cid) if urgent else 0,
                    not self.waiting_dependents(cid), self.effective(cid), self.position(cid))
        due.sort(key=order)
        return due

    def shaky_load(self):
        """Review minutes an average sitting can expect from concepts not yet solid.

        Each quizzed concept below EXPERT_MASTERY brings its review's minutes to the
        share of sittings it is due at (see _shaky_loads), unless its last quiz passed
        with mastery at or above THROTTLE_HELD_MASTERY: a concept passed comfortably is
        consolidated, and the throttle is there for genuinely weak ones (counting every
        completed concept under EXPERT_MASTERY held back a learner who passes their
        reviews).
        """
        return sum(load for load, _ in self._shaky_loads())

    def _shaky_loads(self):
        """[(review minutes a sitting, id)] for every concept loading the throttle.

        The learner sits every DAYS_IN_WEEK / settings.days_per_week days on average, and
        a concept comes back once per interval, so it is due at that many days / interval
        of the sittings, and at no more than every one: a concept that returns daily is
        still reviewed once a sitting, however many days lie between two sittings.
        """
        days_between_sittings = DAYS_IN_WEEK / float(_days_per_week(self.state))
        out = []
        for cid in self.touched():
            row = self.row(cid)
            if row["attempts"] > 0 and self.shaky(cid):
                share = min(1.0, days_between_sittings / max(1, row["interval"]))
                out.append((_review_kind(self, cid)[1] * share, cid))
        return out

    def shaky_by_load(self):
        """Ids of the concepts loading the throttle, the most review a sitting first, then course order."""
        return [cid for _, cid in sorted(self._shaky_loads(),
                                         key=lambda pair: (-pair[0], self.position(pair[1])))]

    def shaky(self, cid):
        """Does this quizzed concept load the consolidation throttle (see shaky_load)?"""
        mastery = self.mastery(cid)
        if mastery >= C.EXPERT_MASTERY:
            return False
        return not (mastery >= C.THROTTLE_HELD_MASTERY and last_quiz_passed(self.row(cid)))

    def begun(self, cid):
        """Any recorded activity on the concept: a lesson opened or finished, or a quiz."""
        row = self.row(cid)
        return bool(row["attempts"] > 0 or row["lesson_started"] or row["lesson_done"]
                    or row["window"])

    def status(self, cid):
        """The dictionary the module's status() returns (its docstring describes it)."""
        row = self.row(cid)
        attempted = row["attempts"] > 0
        unverified = bool(row["seeded"]) and not attempted
        begun = self.begun(cid)
        # Begun work never locks, whatever a newer curriculum (or a failed
        # check of a prerequisite) requires first: abandoning half-taught work
        # costs the learner more than it protects.
        blocked = [] if begun else self.blocked_by(cid)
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
        """Is every concept of the curriculum completed (quizzed and at the gate, or placed)?"""
        # Only a concept quizzed or placed can be completed: count those first.
        placed_or_quizzed = sum(1 for cid in self.touched()
                                if self.row(cid)["attempts"] > 0 or self.row(cid)["seeded"])
        if placed_or_quizzed < len(self.known):
            return False
        return all(self.status(cid)["status"] == "completed" for cid in self.cur.ids())

    def is_new_candidate(self, cid):
        """Not yet quizzed or placed, and either open or already begun."""
        row = self.row(cid)
        return (row["attempts"] == 0 and not row["seeded"]
                and (self.begun(cid) or not self.blocked_by(cid)))

    def checked_today(self):
        """Ids of the concepts checked on the learner's local today (CHECKS_PER_SESSION counts them)."""
        day = self.today.isoformat()
        out = []
        for cid in (self.state.get("concepts") or {}):
            if checked_on(self.row(cid), day):
                out.append(cid)
        return out

    def unchecked_prerequisites(self, cid):
        """Direct prerequisites placed as known but never quizzed, in canonical order."""
        out = [pid for pid in self.cur.prereqs(cid)
               if pid in self.known and self.row(pid)["seeded"] and self.row(pid)["attempts"] == 0]
        return sorted(out, key=self.position)

    def check_before(self, cid):
        """The placed, never-quizzed direct prerequisites to check before new material `cid`,
        in course order: unchecked_prerequisites, or [] once one of its prerequisites was
        checked today. One check per new concept: one taken today on a prerequisite counts."""
        day = self.today.isoformat()
        if any(checked_on(self.row(pid), day) for pid in self.cur.prereqs(cid)):
            return []
        return self.unchecked_prerequisites(cid)

    def waiting_dependents(self, cid):
        """Direct dependents the learner has not started and was not placed past."""
        out = []
        for did in self.cur.dependents(cid):
            row = self.row(did)
            if row["attempts"] == 0 and not row["seeded"]:
                out.append(did)
        return out

    def next_due(self):
        """The earliest review date after today, or None."""
        upcoming = []
        for cid in self.touched():
            due = self.row(cid)["_due"]
            if self.row(cid)["attempts"] > 0 and due is not None and due > self.today:
                upcoming.append(due)
        return min(upcoming) if upcoming else None

    def new_lately(self):
        """A lesson was started or finished in the last WEEKLY_NEW_AFTER_DAYS days (True
        before any lesson, so the weekly rule never fires for a learner who has none).
        Lessons before today decide it, so the answer holds all day; a lesson started or
        finished today also counts, since new material has then come in today."""
        last = None
        for cid in self.touched():
            row = self.row(cid)
            for value in (row["lesson_started"], row["lesson_done"]):
                day = clock.parse_date(value)
                if day is not None and (last is None or day > last):
                    last = day
        return last is None or (self.today - last).days < C.WEEKLY_NEW_AFTER_DAYS

    def recent_quizzes_passing(self):
        """At least WEEKLY_NEW_PASS_SHARE of the learner's recent quizzes passed, out of
        WEEKLY_NEW_MIN_QUIZZES or more. It reads each concept's newest RECENT_QUIZZES_KEPT
        quizzes as they stood at the start of the learner's day (recent_before), those
        taken in the WEEKLY_NEW_AFTER_DAYS days before today, of the kinds in
        WEEKLY_NEW_QUIZ_KINDS; a mixed sheet's share is judged by the "passed" mark the
        quiz flow writes on it. Quizzes taken today do not count, so the day's answer
        does not change as the sitting goes on."""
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
        """Retry quizzes on this concept recorded on the learner's local today (counted_today)."""
        return counted_today(self.row(cid), "retry", self.today)

    def retry_offered(self, cid):
        """Is a short retry offered on this concept today (see the module's retry_available)?"""
        row = self.row(cid)
        if row["attempts"] <= 0 or self.status(cid)["status"] == "completed":
            return False
        if _newest_quiz(row).get("kind") == "check" and not check_short(row):
            return False
        return self.retries_today(cid) < C.RETRIES_OFFERED_PER_DAY

    def testout_reopens(self, cid):
        """The first day a test-out on this concept is open again when that is after today,
        else None: TESTOUT_WAIT_DAYS after the last test-out on it that did not become a
        quiz, the wait growing with how many of those there have been.

        Nothing more is stored for this. While a concept has never been quizzed, its
        `quiz_ids` are exactly those test-outs (the failed ones, and a pass on a capstone
        left for later), and its `testouts` counter holds the day of the last one. A
        test-out too short to count is in neither (quizflow._note_testout_sat). A row from
        before `quiz_ids` was kept is read as one such test-out.
        """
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
        """Test-outs on this concept recorded on the learner's local today (counted_today)."""
        return counted_today(self.row(cid), TESTOUT_KIND, self.today)

    def testout_waits(self, cid):
        """The first day another test-out on this concept may be sat when that is after
        today, else None, by the two rules that make a test-out wait: the growing wait after
        one that was not passed (testout_reopens), and TESTOUTS_PER_DAY, which leaves
        tomorrow at the earliest once today's are used (testouts_today). A test-out too
        short to count is in neither count, so nothing waits on it."""
        opens = self.testout_reopens(cid)
        if opens is None and self.testouts_today(cid) >= C.TESTOUTS_PER_DAY:
            opens = clock.add_days(self.today, 1)
        return opens

    def milestone(self):
        """The dictionary the module's milestone() returns (its docstring describes it)."""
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
        """The first concept of `domain` still to learn that is locked, and what it needs."""
        for cid in self.cur.ids():
            if self.cur.domain(cid) != domain:
                continue
            row = self.row(cid)
            if row["seeded"] or self.begun(cid):
                continue
            needs = self.blocked_by(cid)
            if not needs:
                return None   # something is open in this subject (or started today)
            return {"id": cid, "title": _title(self.cur, cid),
                    "needs": [{"id": pid, "title": _title(self.cur, pid)} for pid in needs]}
        return None


# --- the plan ----------------------------------------------------------------------

class _PlanFacts:
    """What every step of one plan reads: worked out once at the top of _plan, then only read.

    `needs_check` and `entry` live here because several steps ask them about the same
    concepts and must get the same answers.
    """

    def __init__(self, view, goal, new_per_session, due, sizes, catch_up, checked, asked):
        ceilings = plan_ceilings(goal)
        self.view = view
        self.goal = goal                            # the minutes this plan is sized for
        self.half = ceilings["half"]                # the reviews' share while new material is offered
        self.stretch = ceilings["stretch"]          # one more review, or the next candidate, may reach it
        self.limit = ceilings["limit"]              # urgent reviews, catch-up and the weekly new concept answer to it
        self.new_per_session = new_per_session
        self.due = due                              # every due review, in serving order
        self.sizes = sizes                          # {id: (kind, minutes)} for each of them
        self.catch_up = catch_up
        # `checked` are the concepts whose check was recorded today; each used one of the day's checks.
        self.allowed = max(0, C.CHECKS_PER_SESSION - len(checked))     # checks still open today
        self.asked = asked                          # the learner's requests: [(id, kind, date)]
        self.testouts = dict((cid, when) for cid, kind, when in asked if kind == TESTOUT_KIND)
        self.lessons_asked = dict((cid, when) for cid, kind, when in asked if kind != TESTOUT_KIND)

    def needs_check(self, cid):
        """The placed, never-quizzed prerequisite to check before new material `cid`, or None.

        One check per new concept: one taken today on a prerequisite counts. A test-out
        needs none: it is a measurement itself.
        """
        if cid in self.testouts:
            return None
        unchecked = self.view.check_before(cid)
        return unchecked[0] if unchecked else None

    def entry(self, cid):
        """The queue item for new material: a requested test-out, or a lesson."""
        if cid in self.testouts:
            return _testout_item(self.view, cid, self.testouts[cid])
        item = _new_item(self.view, cid)
        if cid in self.lessons_asked and item["kind"] == "new":
            item["why"] = _asked_why(self.view, self.lessons_asked[cid])
        return item


# What one step of _plan hands to the next. Each is built in one place and then only read.
#
# _NewMaterial (from _new_material): `kept` is the lesson that always keeps its slot (the
# first one begun, or the weekly new concept), or None; `kept_minutes` its minutes, with
# its check's when the weekly new concept needs one; `others` the remaining candidates in
# the order they are offered; `consolidate` whether weak concepts hold new lessons back;
# `weekly_new` the id the weekly rule let in, or None.
_NewMaterial = collections.namedtuple("_NewMaterial", "kept kept_minutes others consolidate weekly_new")
# _Picks (from _new_with_checks): `planned` is the new material that fit before any check
# was priced; `new_ids` what is offered in the end; `checks` {new id: the prerequisite to
# check before it}; `alone` the ids whose check comes without them; `waiting` the ids that
# wait for a later sitting (those, and any whose check could not be had today); `stand_in`
# the candidate that took a waiting concept's slot, or None.
_Picks = collections.namedtuple("_Picks", "planned new_ids checks alone waiting stand_in")


def _plan(view, goal, new_per_session, days_away, domain, daily_goal=None):
    """Reviews first, inside an honest time budget, then new concepts.

    The rules are the rows of PLAN_RULES, applied in that order; each row names the function
    below that carries it out, and that function's description gives the rule in full. The
    four ceilings are plan_ceilings(goal); catch-up and consolidation are judged against
    `daily_goal`, the learner's setting, whatever time `goal` gives today: a backlog is
    measured against the normal goal.

    Review minutes: relearn RELEARN_MINUTES, a review after a quiz that was not
    a pass REFRESH_MINUTES, a plain review REVIEW_MINUTES, except that once
    MIXED_MIN_DUE plain reviews are chosen the first MIXED_MAX_CONCEPTS of them
    are sized as one mixed sheet at MIXED_MINUTES_PER_CONCEPT each (_review_minutes).

    Why it is shaped this way (simulated on the whole curriculum, see
    tests/test_engine_simulation.py): a review that has already waited a
    sitting goes first and may use the time a new concept would have used, so
    no due review waits more than two sittings; new material is started only
    while recent concepts are secure, so a struggling learner's backlog stays
    small; and sizing plain reviews as the mixed sheet they can be given in is
    what lets a 15-minute learner keep the whole curriculum in rotation.

    The body is the steps in order, each in its own function: what new material may be
    offered and in what order (_new_material); which due reviews fit (_reviews_that_fit);
    which new material fits, with the checks it needs (_new_with_checks); the reviews
    taking the time back when none of it is left (_reviews_again); then the queue (_queue)
    and the facts that explain it (_plan_result). _PlanFacts carries what they all read.
    """
    due = view.due_in_order()
    sizes = {cid: _review_kind(view, cid) for cid in due}
    daily = goal if daily_goal is None else daily_goal
    catch_up = _catch_up(due, sizes, days_away, daily)
    checked = view.checked_today()
    facts = _PlanFacts(view, goal, new_per_session, due, sizes, catch_up, checked,
                       _requests(view, domain))

    offer = _new_material(facts, domain, daily // 2)
    chosen = _reviews_that_fit(facts, offer)
    picks = _new_with_checks(facts, offer, _review_minutes(chosen, sizes))
    if picks.planned and not picks.new_ids and not catch_up:
        _reviews_again(facts, chosen, C.REVIEW_MINUTES * len(picks.checks))
    queue = _queue(facts, offer, chosen, picks)
    return _plan_result(facts, offer, chosen, queue)


def _catch_up(due, sizes, days_away, daily):
    """Is this a catch-up day? Yes when anything is due and the due reviews would take more than
    the daily goal and a half, or more than half of it after CATCHUP_AWAY_DAYS or more away.
    `daily` is the learner's daily goal, whatever time today has: a backlog is measured against
    the normal goal. On a catch-up day the due reviews are served in order while the plan stays
    within the limit (always at least one), and nothing new comes beyond the begun lesson."""
    due_minutes = _review_minutes(due, sizes)
    daily_half = daily // 2
    # Time away alone is no backlog: a learner keeping a weekly rhythm with one review
    # due is not in catch-up. Away CATCHUP_AWAY_DAYS counts only with more than half the
    # daily goal of review waiting.
    return bool(due) and ((days_away >= C.CATCHUP_AWAY_DAYS and due_minutes > daily_half)
                          or due_minutes > daily + daily_half)


def _new_material(facts, domain, daily_half):
    """Which new material today's plan may offer, in the order it is offered (a _NewMaterial).

    The candidates are the open concepts not yet quizzed, requests first (_with_requests).
    The first lesson already begun is `kept`: it keeps its slot in every mode, its minutes
    are set aside before any review is chosen, and it is priced like a review that has
    waited (it may run the plan to the limit), because abandoning a half-taught concept for
    a day costs the learner more than it saves. Catch-up drops everything but that lesson.
    Consolidation (the weak concepts would bring more than half the daily goal of review to
    an average sitting, see shaky_load; the plan's held_back says which topics are settling,
    _held_back) drops every lesson not yet begun and every requested test-out, except the
    one concept the weekly new-concept rule lets in, which then takes the kept lesson's place.
    """
    view = facts.view
    candidates = _with_requests(view, _new_candidates(view, domain), facts.asked)
    begun = [cid for cid in candidates if _lesson_begun(view, cid)]
    kept = begun[0] if begun else None          # the lesson that always keeps its slot
    kept_minutes = _new_item(view, kept)["est_minutes"] if kept else 0
    if facts.catch_up:
        candidates = []
    # Like catch-up, judged against the daily goal: an average sitting, not tonight's time.
    consolidate = bool(candidates) and view.shaky_load() > daily_half
    weekly_new = None
    if consolidate:
        fresh = [cid for cid in candidates
                 if not _lesson_begun(view, cid) and cid not in facts.testouts]
        candidates = [cid for cid in candidates if _lesson_begun(view, cid)]
        if kept is None and fresh:
            weekly_new = _weekly_new(view, fresh[0], facts.due, facts.sizes, facts.limit,
                                     facts.needs_check(fresh[0]) is not None, facts.allowed)
        if weekly_new is not None:
            # It takes the slot a begun lesson would have; its check (when it needs one)
            # is counted with it, so the reviews that already waited still fit beside both.
            kept = weekly_new
            kept_minutes = (_new_item(view, kept)["est_minutes"]
                            + (C.REVIEW_MINUTES if facts.needs_check(kept) else 0))
            candidates = [kept]
    others = [cid for cid in candidates if cid != kept]
    return _NewMaterial(kept, kept_minutes, others, consolidate, weekly_new)


def _reviews_that_fit(facts, offer):
    """The due reviews today's plan serves, in serving order: a leading part of `facts.due`,
    always at least one when any is due.

    In catch-up, and for an urgent review, the test is the whole plan against the limit
    (the kept lesson's minutes set aside first); for the others it is the reviews alone
    against their cap: half the goal while new material is on offer, the whole goal when
    none is. With nothing new on offer, one more review may follow (_one_more_review).
    """
    view = facts.view
    something_new = offer.others or offer.kept
    # Half the goal is kept for new material only when there is some to offer.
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


def _new_with_checks(facts, offer, review_total):
    """The new material that fits after `review_total` minutes of review, with the checks
    it needs (a _Picks).

    A placed, never-quizzed direct prerequisite is checked just before the lesson that
    builds on it: a measurement priced as a review, counted with the reviews, at most
    CHECKS_PER_SESSION a day (checks already taken today count). A new concept is never
    offered without its check: when both do not fit, the check comes alone and the
    concept waits for the next sitting. A lesson begun before its check gets the check
    before it continues, or says that it went without one when today's check is used
    (_new_entry_explained).
    """
    kept = offer.kept

    def funded(checks):
        # What fits once the checks chosen so far are paid for.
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
    return _Picks(planned, new_ids, checks, alone, waiting, stand_in)


def _stand_in(facts, offer, review_total, checks, new_ids, waiting):
    """When a new concept waits for its check (the check came alone, or today's check is
    used), the next candidate in order that needs no check takes the free slot: its id, or
    None. It must fit beside the reviews, the checks and the new material already chosen
    within the stretch (goal + REVIEW_MINUTES), or come by the one-anyway rule of _new_slots.
    Its `why` names the concept that waits (_new_entry_explained)."""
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


def _reviews_again(facts, chosen, check_minutes):
    """The new material planned for today did not survive its check: the half of the goal
    kept for it goes back to the reviews (added to `chosen` in place), beside the checks
    already planned, which stay as they are.

    Only then: when nothing new was funded in the first place, the simulations show that
    giving the reviews that time instead bunches them, and a review in a later catch-up
    then waits three sittings.
    """
    for cid in facts.due[len(chosen):]:
        minutes = _review_minutes(chosen + [cid], facts.sizes) + check_minutes
        if facts.view.urgent(cid):
            if minutes > facts.limit:
                break
        elif minutes > facts.goal:
            break
        chosen.append(cid)
    _one_more_review(facts, chosen, check_minutes)


def _queue(facts, offer, chosen, picks):
    """The plan's items in the order they are studied: the reviews, then each new concept
    with its check just before it (a check may come alone, its concept waiting)."""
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
    """The queue item for new material `cid`, its `why` saying so when it goes without the
    check it needs or stands in for a concept that waits."""
    view = facts.view
    item = facts.entry(cid)
    if (cid == offer.kept and cid not in picks.checks and item["kind"] == "continue"
            and facts.needs_check(cid)):
        # The begun lesson keeps its slot although today's check is used: the plan
        # says so, and a spoken check stands in for the one it could not have.
        item["why"] += ("; %s is placed and not yet checked, and today's check is used: "
                        "give a quick spoken check first" % _title(view.cur, facts.needs_check(cid)))
    if cid == picks.stand_in:
        item["why"] += "; %s waits for its check" % _title(view.cur, picks.waiting[0])
    return item


def _plan_result(facts, offer, chosen, queue):
    """What _plan returns: the queue with the facts that explain it (which reviews did not
    fit, why nothing new comes, why the weekly new concept does)."""
    view, due = facts.view, facts.due
    out = {"queue": queue, "n_due_total": len(due), "catch_up": facts.catch_up}
    left = due[len(chosen):]
    if left:
        out["reviews_left_out"] = [{"id": cid, "title": _title(view.cur, cid)}
                                   for cid in left[:REVIEWS_LEFT_OUT_SHOWN]]
    if offer.consolidate:
        out["consolidate"] = True
        if not any(item["kind"] == "new" for item in queue):
            out["held_back"] = _held_back(view)
    if offer.weekly_new is not None:
        out["weekly_new"] = offer.weekly_new
        for item in queue:
            if item["id"] == offer.weekly_new and item["kind"] in NEW_KINDS:
                item["why"] += ("; added although weaker topics are still settling: nothing new for "
                                "%d days, and most recent quizzes across all topics are passing"
                                % C.WEEKLY_NEW_AFTER_DAYS)
    return out


def _one_more_review(facts, chosen, check_minutes):
    """Nothing new to offer and a short sitting: the next due review comes too (added to
    `chosen` in place), when reviews and checks take no more than half the goal and with it
    they stay within the stretch: over the goal by no more than one plain review's minutes."""
    due, sizes = facts.due, facts.sizes
    if len(chosen) >= len(due) or _review_minutes(chosen, sizes) + check_minutes > facts.half:
        return
    if _review_minutes(chosen + [due[len(chosen)]], sizes) + check_minutes <= facts.stretch:
        chosen.append(due[len(chosen)])


def _held_back(view):
    """Why no new topic comes today while weak ones settle: {"settling": up to
    HELD_BACK_TITLES titles of the weak concepts carrying the most review load, "say"}.
    The sentence follows the rules that release new material: consolidation ends when
    the weak concepts' reviews take no more than half the daily goal of a sitting
    (shaky_load). A pass shortens a concept's review, which may be enough, and a pass
    with mastery at THROTTLE_HELD_MASTERY takes the concept out of the count, which
    for the last weak concept always is. The weekly new-topic rule brings one in after
    WEEKLY_NEW_AFTER_DAYS days while most quizzes pass."""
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
           % (_names_of(names), "needs" if one else "need", release, week))
    return {"settling": settling, "say": say}


def _requests(view, domain):
    """The learner's agreed requests that today's plan may take, as [(id, kind, date)] in
    their order. state["requests"] holds [{"id", "kind": "lesson" or "testout", "date"}]
    (at most five, written by `ETTA next`).

    A lesson request is kept here whatever the concept's status: _with_requests offers it
    only when it is open, so a locked one is skipped today and stays in the list (the
    status payload names what it waits for). A test-out request is dropped when quiz new
    would refuse it (it rests on a subject the learner does not hold, the concept has been
    quizzed, or today's test-out on it is taken) or when its lesson is already begun (the
    begun lesson keeps its slot). With `domain`, only requests in that subject count.
    """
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

    "open": the plan serves it when its turn comes. "locked": it waits for `ids` (the
    subjects a test-out lies outside of, or the concepts a lesson needs first). "waiting
    for its check": a lesson whose placed prerequisites `ids` no quiz has checked yet, by
    the plan's own rule (check_before: one checked today is enough). NOT_IN_PLAN:
    the plan does not serve it as asked: a test-out of a concept whose lesson has begun
    or that has been quizzed, or a lesson on a concept already quizzed or placed.
    """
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
    """May a requested test-out on `cid` go in today's plan? Not when quiz new would refuse
    it (already quizzed, today's test-outs on it used, still waiting after one that was not
    passed, or outside the learner's subjects), nor once its lesson has begun."""
    row = view.row(cid)
    if row["attempts"] > 0 or _lesson_begun(view, cid):
        return False
    return view.testout_waits(cid) is None and not _outside(view, cid)


def _with_requests(view, candidates, asked):
    """The new-material candidates with the requests first: lessons already begun, then the
    requests in their order (a lesson request only while it is open), then course order. A
    lesson request is a new concept like any other (its check first), a test-out request a
    "testout" item (TESTOUT_MINUTES). Requests change the order only: catch-up and
    consolidation drop them like any other new material (_new_material)."""
    begun = [cid for cid in candidates if _lesson_begun(view, cid)]
    front = []
    for cid, kind, _ in asked:
        if kind == TESTOUT_KIND or (cid in candidates and cid not in begun):
            front.append(cid)
    return begun + front + [cid for cid in candidates if cid not in begun and cid not in front]


def _testout_item(view, cid, when):
    """A requested test-out: TESTOUT_MINUTES for a capstone or a single concept."""
    size = "capstone" if view.cur.kind(cid) == "capstone" else "concept"
    return _item(view.cur, cid, TESTOUT_KIND, TESTOUT_MINUTES[size], _asked_why(view, when))


def _asked_why(view, when):
    """The `why` of an item the learner asked for, naming the day they asked when the request
    carries a date that can be read."""
    day = clock.parse_date(when)
    if day is None:
        return "you asked for this"
    return "you asked for this on " + _day_text(day, view.today)


def _weekly_new(view, cid, due, sizes, limit, with_check, checks_allowed):
    """`cid` when the weekly new-concept rule offers it today, else None.

    Called only while weak concepts hold new material back (consolidate, never in
    catch-up) and no lesson is begun. A learner whose recent quizzes mostly pass is
    not failing to learn: the backlog is the schedule's, so after WEEKLY_NEW_AFTER_DAYS
    days with nothing new one new concept comes in. Never at the cost of a review that
    has already waited (every urgent one must fit beside it within the limit), never
    without its check, and never while the learner's quizzes are failing.
    """
    if with_check and checks_allowed <= 0:
        return None
    urgent = [each for each in due if view.urgent(each)]
    minutes = (_review_minutes(urgent, sizes) + _new_item(view, cid)["est_minutes"]
               + (C.REVIEW_MINUTES if with_check else 0))
    if minutes > limit or view.new_lately() or not view.recent_quizzes_passing():
        return None
    return cid


def _funded_new(view, kept, others, new_per_session, goal, half, review_total):
    """The new-kind ids that fit after `review_total` minutes of review and checks.

    The begun lesson (`kept`) always has its slot; the others share what is
    left of the goal, at most new_per_session in all.
    """
    if kept:
        spare = goal - review_total - _new_item(view, kept)["est_minutes"]
        extra = min(new_per_session - 1, max(0, spare) // C.NEW_MINUTES) if others else 0
        return [kept] + others[:max(0, extra)]
    return others[:_new_slots(others, new_per_session, goal, half, review_total)]


def _new_slots(candidates, new_per_session, goal, half, review_total):
    """How many new concepts fit after `review_total` minutes of review and checks: one for
    each NEW_MINUTES the goal has left, new_per_session at most, and one anyway when none fits
    while the reviews and checks take no more than half the goal."""
    if not candidates:
        return 0
    slots = min(new_per_session, max(0, goal - review_total) // C.NEW_MINUTES)
    if slots == 0 and review_total <= half:
        slots = 1
    return slots


def _check_item(view, pid, for_cid, alone=False):
    """A six-question check of placed concept `pid`, just before `for_cid` builds on it.
    `alone`: the check fits this sitting but `for_cid` does not; it waits for the next."""
    why = "placed, not yet checked; a quick check before " + _title(view.cur, for_cid)
    if alone:
        why += ", which follows at the next sitting"
    item = _item(view.cur, pid, "check", C.REVIEW_MINUTES, why)
    item["for"] = for_cid
    if alone:
        item["alone"] = True
    return item


def _review_kind(view, cid):
    """(kind, minutes) for a quizzed concept's next review: relearn, refresh or review.
    A placed concept that failed its check and was never taught is a relearn: it needs a
    lesson, not a ten-minute refresh."""
    if view.mastery(cid) < C.BAND_LOW or failed_check(view.row(cid)):
        return ("relearn", C.RELEARN_MINUTES)
    if not last_quiz_passed(view.row(cid)):
        return ("refresh", C.REFRESH_MINUTES)
    return ("review", C.REVIEW_MINUTES)


def _mixed_sheet(chosen, sizes):
    """The plain reviews among `chosen` that one mixed sheet covers (empty when too few)."""
    plain = [cid for cid in chosen if sizes[cid][0] == "review"]
    return plain[:C.MIXED_MAX_CONCEPTS] if len(plain) >= C.MIXED_MIN_DUE else []


def _review_minutes(ids, sizes):
    """The minutes these reviews take together: each at its own size, except that the plain
    reviews one mixed sheet covers (_mixed_sheet) take MIXED_MINUTES_PER_CONCEPT each."""
    sheet = set(_mixed_sheet(ids, sizes))
    return sum(C.MIXED_MINUTES_PER_CONCEPT if cid in sheet else sizes[cid][1] for cid in ids)


def _lesson_begun(view, cid):
    """Has a lesson on this concept been started or finished?"""
    row = view.row(cid)
    return bool(row["lesson_started"] or row["lesson_done"])


def _review_item(view, cid, kind_minutes):
    """The queue item for a due review. `kind_minutes` is _review_kind's answer. A refresh is
    shown as kind "review" with "refresh": true, and a relearn after a failed check carries
    "after_check": true."""
    kind, minutes = kind_minutes
    why = _review_reason(view, cid)
    waiting = view.waiting_dependents(cid)
    if waiting and not view.held(cid):
        why += "; %s waits until this is complete" % _title(view.cur, waiting[0])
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


def _route_targets(view):
    """(the concepts on the direct route to the learner's target subject, or None for the full
    route; the target)."""
    settings = view.state.get("settings") or {}
    route = settings.get("route") or C.ROUTE_DEFAULT
    target = (view.state.get("learner") or {}).get("target")
    if route != "direct" or not target or view.cur.domain_rank(target) <= 0:
        return None, target
    return set(view.cur.closure(target)), target


def pace(state, cur):
    """How far the learner's route runs and what the engine's simulations say about the pace.

    Returns {"route", "target", "to_target", "by_subject", "say"}. `target` is the learner's
    target subject (None without one, or when it is not a subject). `to_target` counts the
    concepts on the way to the end of the target: on the direct route the target's closure;
    on the full route every concept of the subjects up to and including the target in
    course order (and anything the target rests on beyond them); with no target, the whole
    curriculum. `by_subject` lists the subjects on that way in course order, as {"domain",
    "included", "total"}. `say` puts it in one or two plain sentences, with the
    SIMULATED_PACE figures for the learner's daily minutes and days a week. etta.py returns
    this from init, set and progress.
    """
    settings = state.get("settings") or {}
    route = settings.get("route") or C.ROUTE_DEFAULT
    target = (state.get("learner") or {}).get("target")
    subjects, totals = _subjects(cur)
    if target not in totals:
        target = None
    if target is None:
        included = set(cur.ids())
    elif route == "direct":
        included = set(cur.closure(target))
    else:
        rank = cur.domain_rank(target)
        included = set(cid for cid in cur.ids() if cur.domain_rank(cur.domain(cid)) <= rank)
        included.update(cur.closure(target))
    counts = {}
    for cid in included:
        counts[cur.domain(cid)] = counts.get(cur.domain(cid), 0) + 1
    by_subject = [{"domain": domain, "included": counts[domain], "total": totals[domain]}
                  for domain in subjects if counts.get(domain)]
    names = _subject_names(cur)
    if target is None:
        first = "The whole course is %d concepts in %d subjects, from %s to %s." % (
            len(included), len(subjects), names(subjects[0]), names(subjects[-1]))
    else:
        parts = []
        for entry in by_subject:
            name = names(entry["domain"])
            if entry["included"] == entry["total"]:
                parts.append("all %d of %s" % (entry["total"], name))
            else:
                parts.append("%d of %s %d" % (entry["included"], _possessive(name), entry["total"]))
        listed = parts[0] if len(parts) == 1 else "%s, then %s" % (_names_of(parts[:-1]), parts[-1])
        first = "The %s route to %s is %d concepts: %s" % (
            "direct" if route == "direct" else "full", names(target), len(included), listed)
        first += "; the rest of the course comes afterward." if len(included) < len(cur.ids()) else "."
    return {"route": route, "target": target, "to_target": len(included), "by_subject": by_subject,
            "say": first + " " + _simulated_pace_text(settings, whole_course=target is None)}


def _simulated_pace_text(settings, whole_course):
    """The sentence on SIMULATED_PACE for these settings (see pace)."""
    wanted = settings.get("daily_goal_minutes") or C.GOAL_DEFAULT
    minutes = min(sorted(SIMULATED_PACE), key=lambda key: abs(key - wanted))
    days = _days_per_week({"settings": settings})
    every_years, every_concepts = SIMULATED_PACE[minutes]["every_day"]
    four_years, four_concepts = SIMULATED_PACE[minutes]["four_days"]
    learner = "a learner who gets four answers in five right completed about %d concepts in the first %d days"
    right = "a learner who gets every answer right finished the whole course in %s"
    own = "%s a week" % _count_text(days, "day")
    if days == DAYS_IN_WEEK or days == PACE_FOUR_DAYS:
        every = days == DAYS_IN_WEEK
        text = "In the engine's simulations at %d minutes %s, " % (
            minutes, "every day" if every else "four days a week")
        if whole_course:
            text += right % _years_text(every_years if every else four_years) + ", and "
        text += learner % (every_concepts if every else four_concepts, PACE_SIMULATED_DAYS)
        if minutes == REAL_LEARNER_GOAL and not every:
            text += (", and learners who also forget between sittings completed roughly %d to %d"
                     % REAL_LEARNER_RANGE_30)
    elif days > PACE_FOUR_DAYS:
        text = "In the engine's simulations at %d minutes a day, " % minutes
        if whole_course:
            text += (right % _years_text(every_years) + " studying every day and %s four days a week, and "
                     % _years_text(four_years))
        text += (learner % (every_concepts, PACE_SIMULATED_DAYS)
                 + " studying every day and about %d four days a week, so at %s expect at least about %d"
                 % (four_concepts, own, four_concepts))
    else:
        text = "In the engine's simulations at %d minutes four days a week, " % minutes
        if whole_course:
            text += right % _years_text(four_years) + " (longer at %s), and " % own
        text += (learner % (four_concepts, PACE_SIMULATED_DAYS)
                 + ", so at %s expect fewer than %d" % (own, four_concepts))
    return text + "; after %s of study I can project a finish date from your own pace." % (
        _count_text(C.PACE_MIN_HISTORY_DAYS // DAYS_IN_WEEK, "week")
        if C.PACE_MIN_HISTORY_DAYS % DAYS_IN_WEEK == 0 else "%d days" % C.PACE_MIN_HISTORY_DAYS)


def _subjects(cur):
    """(the curriculum's subjects in course order, {subject: how many concepts})."""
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
    """A function giving a subject's display name (the curriculum's, else from its key)."""
    try:
        known = dict((entry["domain"], entry.get("display_name")) for entry in cur.domains())
    except AttributeError:
        known = {}
    return lambda domain: known.get(domain) or _domain_label(domain)


def _possessive(name):
    """"Algebra's", "Mechanics'": the name with its possessive ending."""
    return name + ("'" if name.endswith("s") else "'s")


def _count_text(n, unit):
    """"four days", "one week": a small count in words."""
    word = NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else str(n)
    return "%s %s%s" % (word, unit, "" if n == 1 else "s")


def _years_text(years):
    """A simulated number of years in words, to the nearest half year: "about 4 years",
    "just under 2 years", "about 7 and a half years"."""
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
    """Concepts to start, in order: lessons already begun, then (path rank, domain rank, position)."""
    cur = view.cur
    on_path, _ = _route_targets(view)
    candidates = [cid for cid in cur.ids()
                  if (domain is None or cur.domain(cid) == domain) and view.is_new_candidate(cid)]
    candidates.sort(key=lambda cid: (not _lesson_begun(view, cid),
                                     0 if on_path is None or cid in on_path else 1,
                                     cur.domain_rank(cur.domain(cid)), view.position(cid)))
    return candidates


def _new_item(view, cid):
    """The queue item for a concept not yet quizzed: "continue" when its lesson is begun (priced
    as a quiz once the lesson is finished), else "new" with why it comes next."""
    cur = view.cur
    row = view.row(cid)
    if row["lesson_done"]:
        return _item(cur, cid, "continue", C.QUIZ_MINUTES, "lesson done; the quiz is next")
    if row["lesson_started"]:
        return _item(cur, cid, "continue", C.NEW_MINUTES, "lesson already started")
    why = "next in " + _domain_label(cur.domain(cid))
    on_path, target = _route_targets(view)
    if on_path is not None and cid in on_path and cur.domain(cid) != target:
        why += ", needed for " + _domain_label(target)
    return _item(cur, cid, "new", C.NEW_MINUTES, why)


# --- small helpers ---------------------------------------------------------------------

def _as_date(value):
    """A date from a date, a datetime or "YYYY-MM-DD"; anything else is a ValueError."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = clock.parse_date(value)
    if parsed is None:
        raise ValueError("today must be a date or 'YYYY-MM-DD', got %r" % (value,))
    return parsed


def _check_domain(cur, domain):
    """`domain` must be a subject key of this curriculum (callers resolve display names first)."""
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
    """The learner's study days a week, within DAYS_PER_WEEK_RANGE."""
    per_week = (state.get("settings") or {}).get("days_per_week") or C.DAYS_PER_WEEK_DEFAULT
    low, high = C.DAYS_PER_WEEK_RANGE
    return max(low, min(high, int(per_week)))


def _last_sitting(state, today):
    """The learner's last study day before `today` when the record keeps it, so a plan holds
    still for the whole day: once the streak's last_active is today, the previous_active
    the streak saved when the day changed. Otherwise last_active itself (today, in a record
    written before previous_active existed; or None for a learner who never studied)."""
    streak = state.get("streak") or {}
    last = clock.parse_date(streak.get("last_active"))
    if last is not None and last == today:
        before = clock.parse_date(streak.get("previous_active"))
        if before is not None and before < today:
            return before
    return last


def _days_away(state, today):
    """Days since the learner last studied before `today` (see _last_sitting), so the answer
    and catch-up hold all day; 0 when they never have."""
    gap = clock.days_between(_last_sitting(state, _as_date(today)), today)
    return max(0, gap or 0)


def _title(cur, cid):
    return cur.meta(cid)["title"]


def _domain_label(domain):
    """A subject's key in words ("physics_mechanics" gives "Physics Mechanics"), for the places
    that do not look up the curriculum's display name."""
    return str(domain).replace("_", " ").title()


def _item(cur, cid, kind, minutes, why):
    """A queue item: the six fields every kind of item carries, in the order the plan prints them."""
    return {"id": cid, "title": _title(cur, cid), "domain": cur.domain(cid),
            "kind": kind, "est_minutes": minutes, "why": why}


def _review_reason(view, cid):
    """Why this review is due, in words, for the start of its item's `why`."""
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
    """The resume item for a quiz in progress (quizflow.status() shape or the pending file)."""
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
    """What resume() returns for a concept (a quiz in progress is built by _pending_item)."""
    return {"id": cid, "title": _title(cur, cid), "reason": reason, "step": step}


def _date_text(value):
    """The value as "YYYY-MM-DD", or "" when it is not a date, so that dates compare as text."""
    parsed = clock.parse_date(value)
    return parsed.isoformat() if parsed else ""


def _when(day_text, today):
    """"today", "yesterday", "tomorrow" or "on YYYY-MM-DD"."""
    gap = clock.days_between(day_text, today)
    if gap is None:
        return "earlier"
    return {0: "today", 1: "yesterday", -1: "tomorrow"}.get(gap, "on " + day_text)


def _day_text(day, today=None):
    """"Saturday, December 19", with the year when it is not the year of `today`."""
    text = "%s, %s %d" % (WEEKDAY_NAMES[day.weekday()], MONTH_NAMES[day.month - 1], day.day)
    if today is not None and day.year != today.year:
        text += ", %d" % day.year
    return text
