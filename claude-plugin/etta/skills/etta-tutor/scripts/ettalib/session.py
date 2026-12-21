"""Where each concept stands today and what to study next.

Everything here only READS the learner state; nothing is written.

Mastery only fades once a review is overdue, a prerequisite keeps its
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
"""

import weakref
from datetime import date, datetime

from . import clock
from . import constants as C
from . import mastery as mastery_calc
from .errors import EttaError

FORECAST_IDS_SHOWN = 5
PERCENT = 100
DAYS_IN_WEEK = 7

ROW_DEFAULTS = {
    "mastery": 0.0, "ease": C.EASE_DEFAULT, "interval": 1, "due": None,
    "last_correct": None, "last_attempt": None, "attempts": 0, "streak": 0,
    "seeded": False, "window": [], "lesson_started": None, "lesson_done": None,
    "recent": [],
}

# What a quiz in progress with no single concept is called when it is resumed.
SHEET_TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}

# Queue item kinds. "review" and "relearn" are due reviews; "check" is the
# first quiz on a placed concept just before something that builds on it
# (counted with the reviews); "continue" and "new" are concepts not yet quizzed.
REVIEW_KINDS = ("review", "relearn", "check")
NEW_KINDS = ("continue", "new")
# The quizzes that tell whether the learner's recent work is passing, for the weekly
# new-concept rule (not milestones, placements or test-outs, which measure something else).
WEEKLY_NEW_QUIZ_KINDS = ("standard", "review", "mixed", "retry", "check")


def learner_row(state, cid):
    """The learner's row for one concept with defaults filled in (a copy).

    state["concepts"] is sparse: a concept never touched has no row at all.
    """
    return _filled((state.get("concepts") or {}).get(cid))


def _filled(stored):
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
    """Today's study plan. PURE READ.

    `minutes` overrides the daily goal for this one plan. `domain` restricts
    the NEW concepts to one subject (reviews are never filtered).

    Returns {"date", "mode", "queue", "n_review", "n_new", "n_due_total",
    "estimated_minutes", "goal_minutes", "over_goal_by", "days_away"} plus,
    when they apply, "next_due", "mixed_option", "milestone", "consolidate",
    "weekly_new", "domain" and "domain_blocked". Modes: first_run, normal,
    catch_up, all_caught_up, maintenance (everything completed, reviews due)
    and finished (everything completed, nothing due).

    A milestone that is due is priced ("est_minutes") and counted in the plan's
    minutes when it fits within goal + NEW_MINUTES (see _room_for_milestone):
    "milestone" then has "counted": true and its minutes are in "estimated_minutes".
    """
    view = _View(state, cur, today)
    settings = state.get("settings") or {}
    goal = int(minutes or settings.get("daily_goal_minutes") or C.GOAL_DEFAULT)
    plan = {"date": view.today.isoformat(), "mode": "first_run", "queue": [],
            "n_review": 0, "n_new": 0, "n_due_total": 0, "estimated_minutes": 0,
            "goal_minutes": goal, "over_goal_by": 0, "days_away": _days_away(state, view.today)}
    if domain is not None:
        _check_domain(cur, domain)
        plan["domain"] = domain
    if not (state.get("onboarding") or {}).get("complete"):
        return plan

    new_per_session = int(settings.get("new_concepts_per_session") or C.NEW_PER_SESSION_DEFAULT)
    planned = _plan(view, goal, new_per_session, plan["days_away"], domain)
    catch_up = planned.pop("catch_up")
    plan.update(planned)

    mile = view.milestone()
    counted = False
    if mile["due"]:
        minutes = C.MILESTONE_MINUTES_PER_CONCEPT * min(mile["completed"], C.MILESTONE_MAX_CONCEPTS)
        counted = _room_for_milestone(plan, minutes, goal + C.NEW_MINUTES)
        plan["milestone"] = {"due": True, "last": mile["last"], "est_minutes": minutes,
                             "counted": counted}

    queue = plan["queue"]
    plan["n_review"] = sum(1 for item in queue if item["kind"] in REVIEW_KINDS)
    plan["n_new"] = len(queue) - plan["n_review"]
    plan["estimated_minutes"] = (sum(item["est_minutes"] for item in queue)
                                 + (plan["milestone"]["est_minutes"] if counted else 0))
    plan["over_goal_by"] = max(0, plan["estimated_minutes"] - goal)

    if view.all_completed():
        plan["mode"] = "maintenance" if queue or counted else "finished"
    elif not queue and not counted:
        plan["mode"] = "all_caught_up"
    elif catch_up:
        plan["mode"] = "catch_up"
    else:
        plan["mode"] = "normal"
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
    it), it names the open retry ({"kind": "retry"}), else the concept not yet
    held that comes back soonest ("relearn" or "review", with "on": its date).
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
    return _after_the_plan(state, cur, today, skip)


def _after_the_plan(state, cur, today, first):
    """next_up when today's plan is used up: a retry open today, then the soonest relearn or review."""
    view = _View(state, cur, today)
    known = set(cur.ids())
    started = [cid for cid in first if cid in known]
    started += [cid for cid in cur.ids() if cid not in started]
    started = [cid for cid in started if view.row(cid)["attempts"] > 0]
    unheld = [cid for cid in started if view.status(cid)["status"] != "completed"]
    for cid in unheld:
        if view.retries_today(cid) < C.RETRIES_OFFERED_PER_DAY:
            return _item(cur, cid, "retry", C.REVIEW_MINUTES,
                         "not complete yet; a short %d-question retry is open today"
                         % C.QUIZ_KINDS["retry"][0])
    if not unheld:
        return None
    far = clock.add_days(today, C.INTERVAL_MAX).isoformat()
    cid = min(unheld, key=lambda key: (view.row(key)["due"] or far, cur.position(key)))
    row = view.row(cid)
    when = row["due"] or clock.add_days(today, 1).isoformat()
    if row["mastery"] < C.BAND_LOW:
        item = _item(cur, cid, "relearn", C.RELEARN_MINUTES, "re-teach from the mistakes first")
    else:
        item = _item(cur, cid, "review", C.REFRESH_MINUTES, "not complete yet")
    item["on"] = when
    item["why"] += "; it comes back on %s" % when
    return item


def struggling(state, cur, cid, today=None):
    """Is the learner stuck on this concept, and which prerequisites to revisit first.

    The flag rests on evidence, not on the number of quizzes: the window holds
    STRUGGLE_MIN_ANSWERS answers or more, mastery is under STRUGGLE_MAX_MASTERY
    and the last quiz was not a pass (streak 0). So a first quiz that goes badly can raise it at once.
    The detour lists direct prerequisites placed but never quizzed first, then
    those under the gate, at most C.DETOUR_MAX.
    """
    row = learner_row(state, cid)
    flag = (len(row["window"][-C.WINDOW:]) >= C.STRUGGLE_MIN_ANSWERS
            and row["mastery"] < C.STRUGGLE_MAX_MASTERY
            and row["streak"] == 0)
    unverified, weak = [], []
    for pid in cur.prereqs(cid):
        prereq = learner_row(state, pid)
        if prereq["seeded"] and prereq["attempts"] == 0:
            unverified.append({"id": pid, "title": _title(cur, pid), "reason": "unverified"})
        elif not mastery_calc.at_gate(prereq["mastery"]):
            weak.append({"id": pid, "title": _title(cur, pid), "reason": "weak"})
    return {"flag": flag, "detour": (unverified + weak)[:C.DETOUR_MAX]}


def resume(state, cur, today, pending=None):
    """The one thing to pick up where the learner left off, or None.

    In this order: the quiz in progress (pass `pending`: the result of
    quizflow.status() or the pending quiz file, since this module reads only
    the state); the most recent lesson started or finished with no quiz yet;
    the most recently quizzed concept that is not completed (a retry when it
    was quizzed today and the retry offered today is not yet taken, else its review). Returns {"id", "title", "reason",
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
        standing = "not completed yet (mastery %d%%, last quiz %s)" % (
            _percent(row["mastery"]), _when(when, view.today))
        quizzed_today = _date_text(row["last_attempt"]) == view.today.isoformat()
        if quizzed_today and view.retries_today(cid) < C.RETRIES_OFFERED_PER_DAY:
            # A retry belongs to the day of the quiz; on a later day the plan's review is the step.
            return _resume_item(cur, cid, "retry",
                                standing + "; a short retry is still available today")
        due = clock.parse_date(row["due"])
        if due is None or due <= view.today:
            later = "its review is due"
        else:
            later = "the review comes back " + _when(due.isoformat(), view.today)
        lead = "; today's retry is used, so " if quizzed_today else "; "
        return _resume_item(cur, cid, "review", standing + lead + later)
    return None


def testout_outside(state, cur, cid, today):
    """Subjects other than this concept's own holding prerequisites the learner does not
    hold yet, in course order (empty when a test-out on it may be taken).

    A test-out on one concept vouches only for its own subject: a pass on a
    far-ahead concept is no evidence for calculus or for a subject the learner
    just failed. Another subject is placed by its capstone's test-out.
    """
    if cur.kind(cid) == "capstone":
        return []
    view = _View(state, cur, today)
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


def _names_of(items):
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


def push_recent(row, entry):
    """Put a quiz's `recent` entry ({"date", "kind", "percent"}, newest first) on the row,
    keeping RECENT_QUIZZES_KEPT. The quiz flow and the simulation both call this.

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
    if any(quiz.get("kind") != "check" for quiz in recent):
        return False
    return not mastery_calc.at_gate(row.get("mastery") or 0.0)


def retries_today(state, cid, today):
    """How many retry quizzes on this concept were recorded on the learner's local `today`.

    Read from the row's `retries` field ({"date", "n"}, kept by the quiz flow).
    A row written before that field existed is read from `recent` instead; the
    larger of the two counts. It decides whether a retry is still offered today;
    it never refuses a quiz.
    """
    return _View(state, None, today).retries_today(cid)


def count_retry(stored, day):
    """The row's `retries` field after one more retry quiz on `day` ("YYYY-MM-DD")."""
    if isinstance(stored, dict) and stored.get("date") == day:
        n = stored.get("n")
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            return {"date": day, "n": n + 1}
    return {"date": day, "n": 1}


def retry_available(state, cur, cid, today):
    """True when the plan offers a short retry today: the concept has been quizzed,
    is not completed, and the RETRIES_OFFERED_PER_DAY offered today are not yet taken.

    This is an offer, not a limit: a learner who wants to keep going may always quiz
    again (a second pass on the same day never pushes the review out).
    """
    view = _View(state, cur, today)
    row = view.row(cid)
    return (row["attempts"] > 0 and view.status(cid)["status"] != "completed"
            and view.retries_today(cid) < C.RETRIES_OFFERED_PER_DAY)


def milestone(state, cur, today):
    """Whether the monthly milestone review is due.

    {"due", "last", "completed", "needed", "next_on"}: due when at least
    MILESTONE_MIN_COMPLETED concepts are completed AND quizzed, and no
    milestone was recorded in the last MILESTONE_EVERY_DAYS days.
    `next_on` is the first date it can be due again (None when never taken).
    """
    return _View(state, cur, today).milestone()


def forecast(state, cur, today, days=C.FORECAST_DEFAULT_DAYS):
    """Reviews coming up: [{"date", "due", "ids"}] for today and the days after.

    Each attempted concept is counted once, on the first day it would be due
    if nothing were reviewed before then; anything already overdue lands on
    day 0.
    """
    start = _as_date(today)
    views = [_View(state, cur, clock.add_days(start, n)) for n in range(days)]
    buckets = [[] for _ in views]
    for cid in cur.ids():
        for n, view in enumerate(views):
            if view.is_due(cid):
                buckets[n].append(cid)
                break
    return [{"date": view.today.isoformat(), "due": len(ids), "ids": ids[:FORECAST_IDS_SHOWN]}
            for view, ids in zip(views, buckets)]


def positions(cur):
    """{id: canonical position} (cur.position() for every concept)."""
    return {cid: cur.position(cid) for cid in cur.ids()}


_POSITIONS = weakref.WeakKeyDictionary()   # by curriculum object: its positions(); they never change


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
        self.last_active = clock.parse_date((state.get("streak") or {}).get("last_active"))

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
        due = self.row(cid)["_due"]
        return max(0, (self.today - due).days) if due is not None else 0

    def effective(self, cid):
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
        if cid not in self._held:
            row = self.row(cid)
            if row["attempts"] == 0:
                answer = bool(row["seeded"])
            else:
                answer = (self.mastery(cid) >= C.GATE
                          and self.overdue_days(cid) <= C.OVERDUE_GRACE_DAYS)
            self._held[cid] = answer
        return self._held[cid]

    def blocked_by(self, cid):
        return [pid for pid in self.cur.prereqs(cid) if not self.held(pid)]

    def is_due(self, cid):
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

        Later in a day the learner has already studied, "overdue" stands in
        for it (the sitting before that one is not recorded).
        """
        due = self.row(cid)["_due"]
        if due is None:
            return False
        last = self.last_active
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
        """Due reviews in the order a plan serves them (see _plan). Urgent reviews come
        first, the one that has waited longest first, so a completed concept cannot wait
        behind concepts that come back every day."""
        due = [cid for cid in self.touched() if self.is_due(cid)]

        def order(cid):
            urgent = self.urgent(cid)
            return (not urgent, -self.days_waiting(cid) if urgent else 0,
                    not self.waiting_dependents(cid), self.effective(cid), self.position(cid))
        due.sort(key=order)
        return due

    def shaky_load(self):
        """Review minutes an average sitting can expect from concepts not yet solid.

        Each quizzed concept below EXPERT_MASTERY brings its review's minutes
        once per interval, spread over settings.days_per_week sittings a week,
        unless its last quiz passed with mastery at or above THROTTLE_HELD_MASTERY:
        a concept passed comfortably is consolidated, and the throttle is there for
        genuinely weak ones (counting every completed concept under EXPERT_MASTERY
        held back a learner who passes their reviews).
        """
        settings = self.state.get("settings") or {}
        per_week = settings.get("days_per_week") or C.DAYS_PER_WEEK_DEFAULT
        low, high = C.DAYS_PER_WEEK_RANGE
        per_week = max(low, min(high, int(per_week)))
        per_day = 0.0
        for cid in self.touched():
            row = self.row(cid)
            if row["attempts"] > 0 and self.shaky(cid):
                per_day += _review_kind(self, cid)[1] / float(max(1, row["interval"]))
        return per_day * DAYS_IN_WEEK / per_week

    def shaky(self, cid):
        """Does this quizzed concept load the consolidation throttle (see shaky_load)?"""
        mastery = self.mastery(cid)
        if mastery >= C.EXPERT_MASTERY:
            return False
        return not (mastery >= C.THROTTLE_HELD_MASTERY and self.last_quiz_passed(cid))

    def begun(self, cid):
        """Any recorded activity on the concept: a lesson opened or finished, or a quiz."""
        row = self.row(cid)
        return bool(row["attempts"] > 0 or row["lesson_started"] or row["lesson_done"]
                    or row["window"])

    def status(self, cid):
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
            if any(isinstance(quiz, dict) and quiz.get("kind") == "check" and str(quiz.get("date"))[:10] == day
                   for quiz in self.row(cid)["recent"]):
                out.append(cid)
        return out

    def unchecked_prerequisites(self, cid):
        """Direct prerequisites placed as known but never quizzed, in canonical order."""
        out = [pid for pid in self.cur.prereqs(cid)
               if pid in self.known and self.row(pid)["seeded"] and self.row(pid)["attempts"] == 0]
        return sorted(out, key=self.position)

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

    def last_quiz_passed(self, cid):
        """Was the last quiz on this concept a pass? The newest `recent` entry says so when
        it carries "passed" (a mixed sheet's share may pass with one slip); otherwise streak
        0 means it was not, and neither was a newest entry under PASS_FRACTION."""
        row = self.row(cid)
        newest = row["recent"][0] if row["recent"] and isinstance(row["recent"][0], dict) else {}
        if isinstance(newest.get("passed"), bool):
            return newest["passed"]
        if row["streak"] == 0:
            return False
        if row["recent"] and isinstance(row["recent"][0], dict):
            percent = row["recent"][0].get("percent")
            if isinstance(percent, (int, float)) and percent < C.PASS_FRACTION * PERCENT:
                return False
        return True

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
        day = self.today.isoformat()
        row = self.row(cid)
        remembered = sum(1 for quiz in row["recent"]
                         if isinstance(quiz, dict) and quiz.get("kind") == "retry"
                         and str(quiz.get("date"))[:10] == day)
        kept = row.get("retries")
        counted = 0
        if isinstance(kept, dict) and kept.get("date") == day:
            n = kept.get("n")
            counted = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0
        return max(remembered, counted)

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

def _plan(view, goal, new_per_session, days_away, domain):
    """Reviews first, inside an honest time budget, then new concepts.

        half = goal // 2 ; limit = goal + NEW_MINUTES (no plan is ever longer)
        continue: the first lesson the learner has begun and not yet been
            quizzed on always keeps its slot, in every mode: its minutes are
            set aside first and it is priced like a review that has waited
            (it may run the plan to the limit). Abandoning a half-taught
            concept for a day costs the learner more than it saves.
        due reviews in order: URGENT first (already due at the learner's last
            sitting, or AGED_REVIEW_DAYS overdue), the longest waiting first,
            then those holding back unstarted work, then the most faded, then
            canonical position
        catch_up when anything is due and (away CATCHUP_AWAY_DAYS or more with
            more than half the goal of review due, or the due reviews would
            take more than goal + half):
            due reviews in order while the total stays within the limit
            (always at least one); nothing new beyond the begun lesson
        otherwise: in the same order, urgent reviews while the total stays
            within the limit, the others while the reviews stay within half
            the goal (within the whole goal when nothing new will be offered;
            always at least one; and when nothing new is offered and the
            reviews take no more than half, one more while the total stays
            within goal + REVIEW_MINUTES); then new concepts in the time left
            (new_concepts_per_session at most, the begun lesson included),
            and one anyway while reviews take no more than half
        consolidate: while the weak concepts (see shaky_load) would bring more
            than half the goal of review to an average sitting, no NEW concept
            is started (lessons already begun are still offered)
        weekly new concept: in consolidate (never in catch-up), with no lesson
            begun, when no lesson was started or finished in the last
            WEEKLY_NEW_AFTER_DAYS days, the recent quizzes mostly pass
            (recent_quizzes_passing) and every urgent review fits beside it
            (with its check, when it needs one) within the limit, the first
            new concept takes the slot a begun lesson would have
        check: when a new concept builds directly on a concept placed but
            never quizzed, a "check" of that concept (REVIEW_MINUTES, counted
            with the reviews) goes just before it; when the two do not both
            fit, the check comes alone ("alone": true) and the new concept
            waits for the next sitting; a new concept is never planned
            without its check. A lesson begun before its check gets the check
            before it continues. At most CHECKS_PER_SESSION a day, counting
            checks already recorded today; a concept one of whose
            prerequisites was checked today needs no second check

    Review minutes: relearn RELEARN_MINUTES, a review after a quiz that was not
    a pass REFRESH_MINUTES, a plain review REVIEW_MINUTES, except that once
    MIXED_MIN_DUE plain reviews are chosen the first MIXED_MAX_CONCEPTS of them
    are sized as one mixed sheet at MIXED_MINUTES_PER_CONCEPT each.

    Why it is shaped this way (simulated on the whole curriculum, see
    tests/test_engine_simulation.py): a review that has already waited a
    sitting goes first and may use the time a new concept would have used, so
    no due review waits more than two sittings; new material is started only
    while recent concepts are secure, so a struggling learner's backlog stays
    small; and sizing plain reviews as the mixed sheet they can be given in is
    what lets a 15-minute learner keep the whole curriculum in rotation.
    """
    due = view.due_in_order()
    sizes = {cid: _review_kind(view, cid) for cid in due}
    half = goal // 2
    limit = goal + C.NEW_MINUTES
    due_minutes = _review_minutes(due, sizes)
    # Time away alone is no backlog: a learner keeping a weekly rhythm with one review
    # due is not in catch-up. Away CATCHUP_AWAY_DAYS counts only with more than half the
    # goal of review waiting.
    catch_up = bool(due) and ((days_away >= C.CATCHUP_AWAY_DAYS and due_minutes > half)
                              or due_minutes > goal + half)

    # A placed, never-quizzed direct prerequisite is checked just before the lesson that
    # builds on it (SPEC-2 3.6): a measurement priced as a review, counted with the reviews,
    # at most CHECKS_PER_SESSION a day (checks already taken today count). A new concept
    # is never offered without its check: when both do not fit, the check comes alone and
    # the concept waits for the next sitting. A lesson begun before its check gets the
    # check before it continues.
    checked = view.checked_today()
    allowed = max(0, C.CHECKS_PER_SESSION - len(checked))

    def needs_check(cid):
        # One check per new concept (SPEC-2 3.6): one taken today on a prerequisite counts.
        unchecked = view.unchecked_prerequisites(cid)
        if not unchecked or any(pid in checked for pid in view.cur.prereqs(cid)):
            return None
        return unchecked[0]

    candidates = _new_candidates(view, domain)
    begun = [cid for cid in candidates if _lesson_begun(view, cid)]
    kept = begun[0] if begun else None          # the lesson that always keeps its slot
    kept_minutes = _new_item(view, kept)["est_minutes"] if kept else 0
    if catch_up:
        candidates = []
    consolidate = bool(candidates) and view.shaky_load() > half
    weekly_new = None
    if consolidate:
        fresh = [cid for cid in candidates if not _lesson_begun(view, cid)]
        candidates = [cid for cid in candidates if _lesson_begun(view, cid)]
        if kept is None and fresh:
            weekly_new = _weekly_new(view, fresh[0], due, sizes, limit,
                                     needs_check(fresh[0]) is not None, allowed)
        if weekly_new is not None:
            # It takes the slot a begun lesson would have; its check (when it needs one)
            # is counted with it, so the reviews that already waited still fit beside both.
            kept = weekly_new
            kept_minutes = (_new_item(view, kept)["est_minutes"]
                            + (C.REVIEW_MINUTES if needs_check(kept) else 0))
            candidates = [kept]
    others = [cid for cid in candidates if cid != kept]
    # Half the goal is kept for new material only when there is some to offer.
    review_cap = half if (others or kept) else goal

    chosen = []
    for cid in due:
        if chosen:
            minutes = _review_minutes(chosen + [cid], sizes)
            if catch_up or view.urgent(cid):
                if minutes + kept_minutes > limit:
                    break
            elif minutes > review_cap:
                break
        chosen.append(cid)
    if not (others or kept) and len(chosen) < len(due) and _review_minutes(chosen, sizes) <= half:
        # Nothing new to offer and a short sitting: the next review comes too, when it
        # runs over the goal by no more than one plain review's minutes.
        if _review_minutes(chosen + [due[len(chosen)]], sizes) <= goal + C.REVIEW_MINUTES:
            chosen.append(due[len(chosen)])
    review_total = _review_minutes(chosen, sizes)

    checks, alone = {}, []
    if kept and needs_check(kept) and len(checks) < allowed:
        checks[kept] = needs_check(kept)
    new_ids = _funded_new(view, kept, others, new_per_session, goal, half,
                          review_total + C.REVIEW_MINUTES * len(checks))
    planned = list(new_ids)
    for cid in planned:
        unchecked = [needs_check(cid)] if needs_check(cid) else []
        if cid == kept or cid not in new_ids or not unchecked:
            continue
        if len(checks) < allowed:
            checks[cid] = unchecked[0]
            with_check = _funded_new(view, kept, others, new_per_session, goal, half,
                                     review_total + C.REVIEW_MINUTES * len(checks))
            if cid in with_check:
                new_ids = with_check
                continue
            alone.append(cid)
        new_ids = [each for each in new_ids if each != cid]

    queue = [_review_item(view, cid, sizes[cid]) for cid in chosen]
    for cid in _mixed_sheet(chosen, sizes):
        queue[chosen.index(cid)].update(est_minutes=C.MIXED_MINUTES_PER_CONCEPT, in_mixed=True)
    for cid in planned + [each for each in new_ids if each not in planned]:
        if cid in checks:
            queue.append(_check_item(view, checks[cid], cid, alone=cid in alone))
        if cid in new_ids:
            queue.append(_new_item(view, cid))
    out = {"queue": queue, "n_due_total": len(due), "catch_up": catch_up}
    if consolidate:
        out["consolidate"] = True
    if weekly_new is not None:
        out["weekly_new"] = weekly_new
        for item in queue:
            if item["id"] == weekly_new and item["kind"] in NEW_KINDS:
                item["why"] += ("; added although weaker topics are still settling: nothing new for "
                                "%d days, and most recent quizzes across all topics are passing"
                                % C.WEEKLY_NEW_AFTER_DAYS)
    return out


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
    """How many new concepts fit after `review_total` minutes of review."""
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
    if not view.last_quiz_passed(cid):
        return ("refresh", C.REFRESH_MINUTES)
    return ("review", C.REVIEW_MINUTES)


def _mixed_sheet(chosen, sizes):
    """The plain reviews among `chosen` that one mixed sheet covers (empty when too few)."""
    plain = [cid for cid in chosen if sizes[cid][0] == "review"]
    return plain[:C.MIXED_MAX_CONCEPTS] if len(plain) >= C.MIXED_MIN_DUE else []


def _review_minutes(ids, sizes):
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
        why += "; blocks " + _title(view.cur, waiting[0])
    if kind == "relearn" and failed_check(view.row(cid)):
        item = _item(view.cur, cid, "relearn", minutes,
                     why + "; placed, but its check showed it was never learned: teach it first")
        item["after_check"] = True
    elif kind == "relearn":
        item = _item(view.cur, cid, "relearn", minutes, why + "; re-teach from the mistakes first")
    else:
        refresh = kind == "refresh"
        if refresh:
            why += "; last quiz was not a pass"
        item = _item(view.cur, cid, "review", minutes, why)
        item["refresh"] = refresh
    return item


def _route_targets(view):
    """Concepts on the direct route to the learner's target subject, or None for the full route."""
    settings = view.state.get("settings") or {}
    route = settings.get("route") or C.ROUTE_DEFAULT
    target = (view.state.get("learner") or {}).get("target")
    if route != "direct" or not target or view.cur.domain_rank(target) <= 0:
        return None, target
    return set(view.cur.closure(target)), target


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


def _days_away(state, today):
    """Days since the learner last studied; 0 when they never have."""
    gap = clock.days_between((state.get("streak") or {}).get("last_active"), today)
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
    if late == 1:
        return "1 day overdue"
    if late > 1:
        return "%d days overdue" % late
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
    answered = (pending.get("phase") == "awaiting_judgement"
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
    parsed = clock.parse_date(value)
    return parsed.isoformat() if parsed else ""


def _when(day_text, today):
    """"today", "yesterday", "tomorrow" or "on YYYY-MM-DD"."""
    gap = clock.days_between(day_text, today)
    if gap is None:
        return "earlier"
    return {0: "today", 1: "yesterday", -1: "tomorrow"}.get(gap, "on " + day_text)


def _percent(value):
    return int(mastery_calc.round_mastery(value) * PERCENT + 0.5)
