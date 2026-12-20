"""Where each concept stands today and what to study next.

Everything here only READS the learner state; nothing is written.

Two engine profiles answer the same questions differently:

"exact" - the desktop app's rules (adaptive/session.rs). Mastery fades from
          the day of the last attempt, a concept nobody has started is locked
          whenever any prerequisite's faded mastery is under the gate, and the
          queue alternates new and review concepts.

"etta2" - the skill's default. Mastery only fades once a review is overdue,
          a prerequisite keeps its dependents open while its review is no
          more than OVERDUE_GRACE_DAYS late, and reviews are served before new
          material inside an honest time budget (see `build`).

In both profiles a concept the learner has quizzed never shows as locked,
whatever prerequisites a newer curriculum adds; ids in the state that the
curriculum does not know are kept and ignored.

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

# exact profile: the app adds one new concept per 15 minutes of daily goal
# above a 15-minute floor (literals in session.rs, not in constants.py).
EXACT_GOAL_FLOOR_MINUTES = 15
EXACT_GOAL_STEP_MINUTES = 15
DETOUR_MAX = 3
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

def held(state, cur, cid, today, profile=None):
    """True when this concept counts as known for unlocking what depends on it."""
    return _View(state, cur, today, profile).held(cid)


def effective(state, cid, today, profile=None):
    """Mastery after forgetting (see the profile notes at the top of the file)."""
    return _View(state, None, today, profile).effective(cid)


def is_due(state, cid, today, profile=None):
    """True when an attempted concept should be reviewed today."""
    return _View(state, None, today, profile).is_due(cid)


def status(state, cur, cid, today, profile=None):
    """{"status": locked|available|in_progress|completed, "review_due", "unverified", "blocked_by"}.

    `unverified` marks a concept placed as known but never actually quizzed.
    `blocked_by` lists the prerequisites keeping a locked concept locked.
    """
    return _View(state, cur, today, profile).status(cid)


def statuses(state, cur, today, profile=None, ids=None):
    """status() for many concepts at once ({id: status}), sharing one day's view.

    Much cheaper than calling status() per concept on the whole curriculum.
    """
    view = _View(state, cur, today, profile)
    return {cid: view.status(cid) for cid in (cur.ids() if ids is None else ids)}


def counts(state, cur, today, profile=None):
    """How many concepts are in each status, over the whole curriculum."""
    view = _View(state, cur, today, profile)
    out = {"completed": 0, "in_progress": 0, "available": 0, "locked": 0,
           "total": 0, "held": 0, "unverified": 0}
    for cid in cur.ids():
        info = view.status(cid)
        out[info["status"]] += 1
        out["total"] += 1
        out["held"] += 1 if view.held(cid) else 0
        out["unverified"] += 1 if info["unverified"] else 0
    return out


def build(state, cur, today, profile=None, minutes=None, domain=None):
    """Today's study plan. PURE READ.

    `minutes` overrides the daily goal for this one plan. `domain` restricts
    the NEW concepts to one subject (reviews are never filtered).

    Returns {"date", "mode", "queue", "n_review", "n_new", "n_due_total",
    "estimated_minutes", "goal_minutes", "over_goal_by", "days_away"} plus,
    when they apply, "next_due", "mixed_option", "milestone", "domain" and
    "domain_blocked". Modes: first_run, normal, catch_up, all_caught_up,
    maintenance (everything completed, reviews due) and finished (everything
    completed, nothing due).
    """
    view = _View(state, cur, today, profile)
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
    if view.profile == "exact":
        planned = _plan_exact(view, goal, new_per_session, domain)
    else:
        planned = _plan_etta2(view, goal, new_per_session, plan["days_away"], domain)
    catch_up = planned.pop("catch_up")
    plan.update(planned)

    queue = plan["queue"]
    plan["n_review"] = sum(1 for item in queue if item["kind"] in REVIEW_KINDS)
    plan["n_new"] = len(queue) - plan["n_review"]
    plan["estimated_minutes"] = sum(item["est_minutes"] for item in queue)
    plan["over_goal_by"] = max(0, plan["estimated_minutes"] - goal)

    if view.all_completed():
        plan["mode"] = "maintenance" if queue else "finished"
    elif not queue:
        plan["mode"] = "all_caught_up"
    elif catch_up:
        plan["mode"] = "catch_up"
    else:
        plan["mode"] = "normal"
    if not queue:
        next_due = view.next_due()
        if next_due is not None:
            plan["next_due"] = next_due.isoformat()

    if view.profile == "etta2":
        plain = plain_reviews(plan)
        if len(plain) >= C.MIXED_MIN_DUE:
            chosen = plain[:C.MIXED_MAX_CONCEPTS]
            plan["mixed_option"] = {"concepts": chosen,
                                    "est_minutes": len(chosen) * C.MIXED_MINUTES_PER_CONCEPT}
        mile = view.milestone()
        if mile["due"]:
            plan["milestone"] = {"due": True, "last": mile["last"]}
    if domain is not None and not any(item["kind"] in NEW_KINDS for item in queue):
        blocked = view.domain_blocked(domain)
        if blocked is not None:
            plan["domain_blocked"] = blocked
    return plan


def due_reviews(state, cur, today, profile=None):
    """Ids of every review due today, in the order a plan would serve them.

    etta2: urgent first, then those holding back unstarted work, then the most
    faded, then canonical position. exact: canonical position.
    """
    view = _View(state, cur, today, profile)
    if view.profile == "exact":
        return sorted((cid for cid in view.touched() if view.is_due(cid)), key=view.position)
    return view.due_in_order()


def plain_reviews(plan):
    """Ids of the plain reviews in a plan: kind "review" and not a refresh.

    These are the concepts a mixed review sheet may cover.
    """
    return [item["id"] for item in plan.get("queue", [])
            if item["kind"] == "review" and not item.get("refresh")]


def next_up(state, cur, today, profile=None, exclude=None, domain=None):
    """The first item of today's queue, skipping the concept id(s) in `exclude`."""
    if exclude is None:
        skip = set()
    elif isinstance(exclude, str):
        skip = {exclude}
    else:
        skip = set(exclude)
    for item in build(state, cur, today, profile, domain=domain)["queue"]:
        if item["id"] not in skip:
            return item
    return None


def struggling(state, cur, cid, today=None, profile=None):
    """Is the learner stuck on this concept, and which prerequisites to revisit first.

    The flag rests on evidence, not on the number of quizzes: the window holds
    STRUGGLE_MIN_ANSWERS answers or more (STRUGGLE_MIN_ANSWERS_EXACT under
    "exact"), mastery is under STRUGGLE_MAX_MASTERY and the last quiz was not
    a pass (streak 0). So a first quiz that goes badly can raise it at once.
    The detour lists direct prerequisites placed but never quizzed first, then
    those under the gate, at most DETOUR_MAX.
    """
    profile = _profile_of(state, profile)
    row = learner_row(state, cid)
    needed = C.STRUGGLE_MIN_ANSWERS_EXACT if profile == "exact" else C.STRUGGLE_MIN_ANSWERS
    flag = (len(row["window"][-C.WINDOW:]) >= needed
            and row["mastery"] < C.STRUGGLE_MAX_MASTERY
            and row["streak"] == 0)
    unverified, weak = [], []
    for pid in cur.prereqs(cid):
        prereq = learner_row(state, pid)
        if prereq["seeded"] and prereq["attempts"] == 0:
            unverified.append({"id": pid, "title": _title(cur, pid), "reason": "unverified"})
        elif not mastery_calc.at_gate(prereq["mastery"]):
            weak.append({"id": pid, "title": _title(cur, pid), "reason": "weak"})
    return {"flag": flag, "detour": (unverified + weak)[:DETOUR_MAX]}


def resume(state, cur, today, profile=None, pending=None):
    """The one thing to pick up where the learner left off, or None.

    In this order: the quiz in progress (pass `pending`: the result of
    quizflow.status() or the pending quiz file, since this module reads only
    the state); the most recent lesson started or finished with no quiz yet;
    the most recently quizzed concept that is not completed (whether today's
    retry is still available is said). Returns {"id", "title", "reason",
    "step"}; step is one of finish_quiz, grade_quiz, finish_lesson, take_quiz,
    retry, review. A pending placement quiz has id None.
    """
    view = _View(state, cur, today, profile)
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
        if view.retries_today(cid) < C.RETRIES_PER_DAY:
            return _resume_item(cur, cid, "retry",
                                standing + "; a short retry is still available today")
        due = clock.parse_date(row["due"])
        if due is None or due <= view.today:
            later = "its review is due"
        else:
            later = "the review comes back " + _when(due.isoformat(), view.today)
        return _resume_item(cur, cid, "review", standing + "; today's retry is used, so " + later)
    return None


def retries_today(state, cid, today):
    """How many retry quizzes on this concept were recorded on the learner's local `today`.

    Read from the row's `recent` list (newest RECENT_QUIZZES_KEPT quizzes).
    """
    return _View(state, None, today, None).retries_today(cid)


def retry_available(state, cur, cid, today, profile=None):
    """True when a short retry quiz may be taken today: the concept has been
    quizzed, is not completed, and today's RETRIES_PER_DAY are not used up.

    quizflow raises E_RETRY_LIMIT when this is false because of the daily limit.
    """
    view = _View(state, cur, today, profile)
    row = view.row(cid)
    return (row["attempts"] > 0 and view.status(cid)["status"] != "completed"
            and view.retries_today(cid) < C.RETRIES_PER_DAY)


def milestone(state, cur, today, profile=None):
    """Whether the monthly milestone review is due.

    {"due", "last", "completed", "needed", "next_on"}: due when at least
    MILESTONE_MIN_COMPLETED concepts are completed AND quizzed, and no
    milestone was recorded in the last MILESTONE_EVERY_DAYS days.
    `next_on` is the first date it can be due again (None when never taken).
    """
    return _View(state, cur, today, profile).milestone()


def forecast(state, cur, today, days=14, profile=None):
    """Reviews coming up: [{"date", "due", "ids"}] for today and the days after.

    Each attempted concept is counted once, on the first day it would be due
    if nothing were reviewed before then; anything already overdue lands on
    day 0.
    """
    start = _as_date(today)
    views = [_View(state, cur, clock.add_days(start, n), profile) for n in range(days)]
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


_POSITIONS = weakref.WeakKeyDictionary()   # curriculum object -> positions(); it never changes


def _cached_positions(cur):
    try:
        found = _POSITIONS.get(cur)
    except TypeError:      # an object that cannot be weakly referenced: no cache
        return positions(cur)
    if found is None:
        found = positions(cur)
        _POSITIONS[cur] = found
    return found


# --- exact-profile sizing (public so the app's test fixtures can be checked) -----

def exact_session_cap(daily_goal_minutes):
    """exact: total queue length, about 8 minutes a concept, kept between 3 and 12."""
    low, high = C.SESSION_CAP_RANGE
    return max(low, min(high, daily_goal_minutes // C.MINUTES_PER_CONCEPT))


def exact_new_budget(new_per_session, daily_goal_minutes):
    """exact: new concepts per session: the setting, plus one per extra 15 minutes of goal."""
    low, high = C.NEW_PER_SESSION_RANGE
    base = max(low, min(high, new_per_session))
    bonus = max(daily_goal_minutes - EXACT_GOAL_FLOOR_MINUTES, 0) // EXACT_GOAL_STEP_MINUTES
    return min(max(base + bonus, 1), C.SESSION_CAP_RANGE[1])


def interleave(new, review):
    """exact: alternate new and review ids, then append whatever is left over."""
    out = []
    for i in range(max(len(new), len(review))):
        if i < len(new):
            out.append(new[i])
        if i < len(review):
            out.append(review[i])
    return out


# --- one day's view of the learner -------------------------------------------------

class _View:
    """A read-only look at the learner on one day under one profile.

    Answers are remembered per concept, because building a session asks about
    the same prerequisites many times.
    """

    def __init__(self, state, cur, today, profile):
        self.state = state
        self.cur = cur
        self.today = _as_date(today)
        self.profile = _profile_of(state, profile)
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
        """Stored mastery; under etta2 rounded as it is before any comparison with GATE."""
        row = self.row(cid)
        return row["_mastery"] if self.profile == "etta2" else row["mastery"]

    def completed_quizzed(self, cid):
        """Quizzed and completed (status "completed" with attempts > 0), cheaply."""
        if self.row(cid)["attempts"] <= 0:
            return False
        if self.profile == "exact":
            return self.effective(cid) >= C.GATE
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
                # the learner really attempts the concept. (Both profiles.)
                days = None
            elif self.profile == "exact":
                # The app's clock runs from the latest activity, right or wrong.
                seen = [d for d in (row["last_correct"], row["last_attempt"]) if d]
                days = clock.days_between(max(seen), self.today) if seen else None
            else:
                days = self.overdue_days(cid)
            self._effective[cid] = mastery_calc.effective_exact(row["mastery"], days, row["ease"])
        return self._effective[cid]

    def held(self, cid):
        if cid not in self._held:
            row = self.row(cid)
            if self.profile == "exact":
                answer = self.effective(cid) >= C.GATE
            elif row["attempts"] == 0:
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
        if due is None or due <= self.today:
            return True
        if self.profile != "exact":
            # etta2 trusts the scheduled date: long intervals play out in full.
            return False
        since_correct = clock.days_between(row["last_correct"], self.today)
        if since_correct is not None and since_correct >= C.FORCE_REVIEW_DAYS:
            return True
        return self.effective(cid) < C.REENTRY

    def unscheduled_too_long(self, cid):
        """etta2: a quizzed concept with no review date whose last good quiz is FORCE_REVIEW_DAYS old."""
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

    def due_in_order(self):
        """Due reviews in the order a plan serves them (see _plan_etta2)."""
        due = [cid for cid in self.touched() if self.is_due(cid)]
        due.sort(key=lambda cid: (not self.urgent(cid), not self.waiting_dependents(cid),
                                  self.effective(cid), self.position(cid)))
        return due

    def shaky_load(self):
        """Review minutes an average sitting can expect from concepts not yet solid.

        Each quizzed concept below EXPERT_MASTERY brings its review's minutes
        once per interval, spread over settings.days_per_week sittings a week.
        """
        settings = self.state.get("settings") or {}
        per_week = settings.get("days_per_week") or C.DAYS_PER_WEEK_DEFAULT
        per_week = max(1, min(DAYS_IN_WEEK, int(per_week)))
        per_day = 0.0
        for cid in self.touched():
            row = self.row(cid)
            if row["attempts"] > 0 and self.mastery(cid) < C.EXPERT_MASTERY:
                per_day += _review_kind(self, cid)[1] / float(max(1, row["interval"]))
        return per_day * DAYS_IN_WEEK / per_week

    def status(self, cid):
        row = self.row(cid)
        attempted = row["attempts"] > 0
        unverified = bool(row["seeded"]) and not attempted
        blocked = [] if attempted else self.blocked_by(cid)
        if attempted:
            # Started work never locks, whatever a newer curriculum requires first.
            name = "completed" if self.completed_quizzed(cid) else "in_progress"
        elif self.profile == "exact":
            if blocked:
                name = "locked"
            elif not row["seeded"]:
                name = "available"
            else:
                name = "completed" if self.effective(cid) >= C.GATE else "in_progress"
        elif unverified:
            name = "completed"
        elif blocked:
            name = "locked"
        elif row["lesson_started"] or row["lesson_done"]:
            name = "in_progress"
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
        row = self.row(cid)
        return row["attempts"] == 0 and not row["seeded"] and not self.blocked_by(cid)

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
        """etta2: was the last quiz on this concept a pass? (streak 0 means it was not;
        a newest `recent` entry under PASS_FRACTION cannot have been one either)."""
        row = self.row(cid)
        if row["streak"] == 0:
            return False
        if row["recent"] and isinstance(row["recent"][0], dict):
            percent = row["recent"][0].get("percent")
            if isinstance(percent, (int, float)) and percent < C.PASS_FRACTION * PERCENT:
                return False
        return True

    def retries_today(self, cid):
        day = self.today.isoformat()
        return sum(1 for quiz in self.row(cid)["recent"]
                   if isinstance(quiz, dict) and quiz.get("kind") == "retry"
                   and str(quiz.get("date"))[:10] == day)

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
            if row["attempts"] > 0 or row["seeded"]:
                continue
            needs = self.blocked_by(cid)
            if not needs:
                return None   # something is open in this subject (or started today)
            return {"id": cid, "title": _title(self.cur, cid),
                    "needs": [{"id": pid, "title": _title(self.cur, pid)} for pid in needs]}
        return None


# --- etta2 plan ----------------------------------------------------------------------

def _plan_etta2(view, goal, new_per_session, days_away, domain):
    """Reviews first, inside an honest time budget, then new concepts.

        half = goal // 2 ; limit = goal + NEW_MINUTES (no plan is ever longer)
        due reviews in order: URGENT first (already due at the learner's last
            sitting, or AGED_REVIEW_DAYS overdue), then those holding back
            unstarted work, then the most faded, then canonical position
        catch_up when anything is due and (away CATCHUP_AWAY_DAYS or more, or
            the due reviews would take more than goal + half):
            due reviews in order while the total stays within the limit
            (always at least one); nothing new
        otherwise: in the same order, urgent reviews while the total stays
            within the limit, the others while it stays within half the goal
            (within the whole goal when nothing new will be offered; always at
            least one); then new concepts in the time left
            (new_concepts_per_session at most), and one anyway while reviews
            take no more than half
        consolidate: while the concepts below EXPERT_MASTERY would bring more
            than half the goal of review to an average sitting, nothing new
            is started (a lesson already begun may still be finished)
        check: when the first new concept that has one builds directly on a
            concept placed but never quizzed, a "check" of that concept
            (REVIEW_MINUTES, counted with the reviews) goes just before it;
            at most CHECKS_PER_SESSION a sitting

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
    catch_up = bool(due) and (days_away >= C.CATCHUP_AWAY_DAYS
                              or _review_minutes(due, sizes) > goal + half)

    candidates = [] if catch_up else _new_candidates(view, domain)
    consolidate = bool(candidates) and view.shaky_load() > half
    if consolidate:
        candidates = [cid for cid in candidates if _lesson_begun(view, cid)]
    # Half the goal is kept for new material only when there is some to offer.
    review_cap = half if candidates else goal

    chosen = []
    for cid in due:
        if chosen:
            cap = limit if catch_up or view.urgent(cid) else review_cap
            if _review_minutes(chosen + [cid], sizes) > cap:
                break
        chosen.append(cid)
    review_total = _review_minutes(chosen, sizes)

    new_slots = _new_slots(candidates, new_per_session, goal, half, review_total)
    # A placed prerequisite of today's first new concept is checked just before its
    # lesson (SPEC-2 3.6): a measurement priced as a review, counted with the reviews.
    # A lesson already begun is not interrupted.
    checks = {}
    for cid in candidates[:new_slots]:
        if _lesson_begun(view, cid):
            continue
        unchecked = view.unchecked_prerequisites(cid)
        if unchecked and len(checks) < C.CHECKS_PER_SESSION:
            slots = _new_slots(candidates, new_per_session, goal, half,
                               review_total + C.REVIEW_MINUTES)
            if cid in candidates[:slots]:
                checks[cid] = unchecked[0]
                new_slots = slots
            break

    queue = [_review_item(view, cid, sizes[cid]) for cid in chosen]
    for cid in _mixed_sheet(chosen, sizes):
        queue[chosen.index(cid)].update(est_minutes=C.MIXED_MINUTES_PER_CONCEPT, in_mixed=True)
    for cid in candidates[:new_slots]:
        if cid in checks:
            queue.append(_check_item(view, checks[cid], cid))
        queue.append(_new_item(view, cid))
    out = {"queue": queue, "n_due_total": len(due), "catch_up": catch_up}
    if consolidate:
        out["consolidate"] = True
    return out


def _new_slots(candidates, new_per_session, goal, half, review_total):
    """How many new concepts fit after `review_total` minutes of review."""
    if not candidates:
        return 0
    slots = min(new_per_session, max(0, goal - review_total) // C.NEW_MINUTES)
    if slots == 0 and review_total <= half:
        slots = 1
    return slots


def _check_item(view, pid, for_cid):
    """A six-question check of placed concept `pid`, just before `for_cid` builds on it."""
    item = _item(view.cur, pid, "check", C.REVIEW_MINUTES,
                 "placed, not yet checked; a quick check before " + _title(view.cur, for_cid))
    item["for"] = for_cid
    return item


def _review_kind(view, cid):
    """(kind, minutes) for a quizzed concept's next review: relearn, refresh or review."""
    if view.mastery(cid) < C.BAND_LOW:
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
    if kind == "relearn":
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


# --- exact plan (port of build_session in session.rs) -----------------------------

def _plan_exact(view, goal, new_per_session, domain):
    cur = view.cur
    # The app reads its rows ORDER BY id; its ids follow its curriculum's order,
    # so here that order is the canonical position.
    ids = sorted(cur.ids(), key=view.position)

    def domain_key(cid):
        return (cur.domain_rank(cur.domain(cid)), cur.domain(cid))

    # Frontier: the furthest-along domain showing any sign of progress.
    progressed = [cid for cid in ids
                  if view.row(cid)["attempts"] > 0 or view.row(cid)["seeded"]
                  or view.row(cid)["mastery"] > 0.0]
    frontier = cur.domain(max(progressed, key=domain_key)) if progressed else None

    def new_order(cid):
        return (cur.domain(cid) != frontier, cur.domain_rank(cur.domain(cid)), view.position(cid))

    def in_scope(cid):
        return domain is None or cur.domain(cid) == domain

    total_cap = exact_session_cap(goal)
    budget = min(exact_new_budget(new_per_session, goal), total_cap)
    concepts_new = sorted((cid for cid in ids if in_scope(cid) and view.is_new_candidate(cid)),
                          key=new_order)[:budget]

    # Reviews in the same domain as today's new work first, then the most faded.
    new_domains = set(cur.domain(cid) for cid in concepts_new)
    due = [cid for cid in ids if view.is_due(cid)]
    due.sort(key=lambda cid: (cur.domain(cid) not in new_domains, view.effective(cid)))
    concepts_review = due[:max(0, total_cap - len(concepts_new))]

    if not concepts_new and not concepts_review:
        # Never an empty session while unfinished, unlocked work exists - but
        # never re-present completed work as new either.
        unfinished = [cid for cid in ids
                      if in_scope(cid) and not view.row(cid)["seeded"] and not view.blocked_by(cid)
                      and view.status(cid)["status"] != "completed"]
        if unfinished:
            concepts_new = [min(unfinished, key=new_order)]

    interleaved = interleave(concepts_new, concepts_review)
    queue = []
    for cid in interleaved:
        row = view.row(cid)
        if row["attempts"] > 0:
            kind = "review"
            why = _review_reason(view, cid) if view.is_due(cid) else "still in progress"
        elif row["lesson_started"] or row["lesson_done"]:
            kind, why = "continue", "lesson already started"
        else:
            kind, why = "new", "next in " + _domain_label(cur.domain(cid))
        queue.append(_item(cur, cid, kind, C.MINUTES_PER_CONCEPT, why))
    return {"queue": queue, "n_due_total": len(due), "catch_up": False,
            "concepts_new": concepts_new, "concepts_review": concepts_review,
            "interleaved_set": interleaved}


# --- small helpers ---------------------------------------------------------------------

def _profile_of(state, profile):
    if profile is None:
        profile = (state.get("settings") or {}).get("engine_profile") or C.DEFAULT_PROFILE
    return mastery_calc.check_profile(profile)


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
        if view.profile != "exact" and view.unscheduled_too_long(cid):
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
