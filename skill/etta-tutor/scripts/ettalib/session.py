"""Where each concept stands today and what to study next.

Everything here only READS the learner state; nothing is written.

Two engine profiles answer the same questions differently:

"exact" - the desktop app's rules (adaptive/session.rs). Mastery fades from
          the day of the last attempt, a concept is locked whenever any
          prerequisite's faded mastery is under the gate (so started work can
          lock again), and the queue alternates new and review concepts.

"etta2" - the skill's default. Mastery only fades once a review is overdue,
          a prerequisite keeps its dependents open while its review is no
          more than OVERDUE_GRACE_DAYS late, a concept the learner has
          started never locks, and reviews are served before new material
          inside an honest time budget.

`cur` is the curriculum (anything with ids, prereqs, dependents, domain,
domain_rank, closure and meta). `today` is the learner's local date.
"""

from datetime import date, datetime

from . import clock
from . import constants as C
from . import mastery as mastery_calc

# exact profile: the app adds one new concept per 15 minutes of daily goal
# above a 15-minute floor (literals in session.rs, not in constants.py).
EXACT_GOAL_FLOOR_MINUTES = 15
EXACT_GOAL_STEP_MINUTES = 15
DETOUR_MAX = 3
FORECAST_IDS_SHOWN = 5

ROW_DEFAULTS = {
    "mastery": 0.0, "ease": C.EASE_DEFAULT, "interval": 1, "due": None,
    "last_correct": None, "last_attempt": None, "attempts": 0, "streak": 0,
    "seeded": False, "window": [], "lesson_started": None, "lesson_done": None,
}


def learner_row(state, cid):
    """The learner's row for one concept with defaults filled in (a copy).

    state["concepts"] is sparse: a concept never touched has no row at all.
    """
    row = dict(ROW_DEFAULTS)
    row.update((state.get("concepts") or {}).get(cid) or {})
    row["window"] = list(row["window"] or [])
    return row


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


def build(state, cur, today, profile=None, minutes=None):
    """Today's study plan. `minutes` overrides the daily goal for this one plan."""
    view = _View(state, cur, today, profile)
    plan = {"date": view.today.isoformat(), "mode": "first_run", "queue": [],
            "n_review": 0, "n_new": 0, "n_due_total": 0,
            "estimated_minutes": 0, "days_away": _days_away(state, view.today)}
    if not (state.get("onboarding") or {}).get("complete"):
        return plan

    settings = state.get("settings") or {}
    goal = int(minutes or settings.get("daily_goal_minutes") or C.GOAL_DEFAULT)
    new_per_session = int(settings.get("new_concepts_per_session") or C.NEW_PER_SESSION_DEFAULT)
    if view.profile == "exact":
        planned = _plan_exact(view, goal, new_per_session)
    else:
        planned = _plan_etta2(view, goal, new_per_session, plan["days_away"])
    catch_up = planned.pop("catch_up")
    plan.update(planned)

    queue = plan["queue"]
    plan["n_review"] = sum(1 for item in queue if item["kind"] == "review")
    plan["n_new"] = len(queue) - plan["n_review"]
    plan["estimated_minutes"] = sum(item["est_minutes"] for item in queue)

    if all(view.status(cid)["status"] == "completed" for cid in cur.ids()):
        plan["mode"] = "finished"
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
    return plan


def next_up(state, cur, today, profile=None, exclude=None):
    """The first item of today's queue, skipping the concept id(s) in `exclude`."""
    if exclude is None:
        skip = set()
    elif isinstance(exclude, str):
        skip = {exclude}
    else:
        skip = set(exclude)
    for item in build(state, cur, today, profile)["queue"]:
        if item["id"] not in skip:
            return item
    return None


def struggling(state, cur, cid, today=None, profile=None):
    """Is the learner stuck on this concept, and which prerequisites to revisit first.

    Uses stored values only, so `today` and `profile` do not change the answer;
    they are accepted to match the other functions.
    """
    row = learner_row(state, cid)
    flag = (row["attempts"] >= C.STRUGGLE_MIN_ATTEMPTS
            and row["mastery"] < C.STRUGGLE_MAX_MASTERY
            and row["streak"] == 0)
    unverified, weak = [], []
    for pid in cur.prereqs(cid):
        prereq = learner_row(state, pid)
        if prereq["seeded"] and prereq["attempts"] == 0:
            unverified.append({"id": pid, "title": _title(cur, pid), "reason": "unverified"})
        elif prereq["mastery"] < C.GATE:
            weak.append({"id": pid, "title": _title(cur, pid), "reason": "weak"})
    return {"flag": flag, "detour": (unverified + weak)[:DETOUR_MAX]}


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
        if profile is None:
            profile = (state.get("settings") or {}).get("engine_profile") or C.DEFAULT_PROFILE
        self.profile = mastery_calc.check_profile(profile)
        self._rows = {}
        self._effective = {}
        self._held = {}

    def row(self, cid):
        if cid not in self._rows:
            self._rows[cid] = learner_row(self.state, cid)
        return self._rows[cid]

    def overdue_days(self, cid):
        """Whole days past the review date; 0 when not overdue or never scheduled."""
        late = clock.days_between(self.row(cid)["due"], self.today)
        return max(0, late or 0)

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
                answer = (row["mastery"] >= C.GATE
                          and self.overdue_days(cid) <= C.OVERDUE_GRACE_DAYS)
            self._held[cid] = answer
        return self._held[cid]

    def blocked_by(self, cid):
        return [pid for pid in self.cur.prereqs(cid) if not self.held(pid)]

    def is_due(self, cid):
        row = self.row(cid)
        if row["attempts"] == 0:
            return False
        due = clock.parse_date(row["due"])
        if due is None or due <= self.today:
            return True
        since_correct = clock.days_between(row["last_correct"], self.today)
        if since_correct is not None and since_correct >= C.FORCE_REVIEW_DAYS:
            return True
        return self.profile == "exact" and self.effective(cid) < C.REENTRY

    def status(self, cid):
        row = self.row(cid)
        blocked = self.blocked_by(cid)
        attempted = row["attempts"] > 0
        unverified = bool(row["seeded"]) and not attempted
        if self.profile == "exact":
            if blocked:
                name = "locked"
            elif not attempted and not row["seeded"]:
                name = "available"
            else:
                name = "completed" if self.effective(cid) >= C.GATE else "in_progress"
        elif attempted:
            name = "completed" if row["mastery"] >= C.GATE else "in_progress"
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

    def is_new_candidate(self, cid):
        row = self.row(cid)
        return row["attempts"] == 0 and not row["seeded"] and not self.blocked_by(cid)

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
        for cid in self.cur.ids():
            due = clock.parse_date(self.row(cid)["due"])
            if self.row(cid)["attempts"] > 0 and due is not None and due > self.today:
                upcoming.append(due)
        return min(upcoming) if upcoming else None


# --- etta2 plan ----------------------------------------------------------------------

def _plan_etta2(view, goal, new_per_session, days_away):
    cur = view.cur
    due = [cid for cid in cur.ids() if view.is_due(cid)]
    # Reviews that gate unstarted material first, then the most faded.
    due.sort(key=lambda cid: (not view.waiting_dependents(cid), view.effective(cid), cid))

    base = max(1, (goal // 2) // C.REVIEW_MINUTES)
    catch_up = bool(due) and (days_away >= C.CATCHUP_AWAY_DAYS or len(due) > 2 * base + 2)
    if catch_up:
        review_slots = min(len(due), max(base, goal // C.REVIEW_MINUTES))
        new_slots = 0
    else:
        review_slots = min(len(due), base)
        minutes_left = goal - review_slots * C.REVIEW_MINUTES
        new_slots = min(new_per_session, max(1, minutes_left // C.NEW_MINUTES))

    target = (view.state.get("learner") or {}).get("target")
    on_path = set(cur.closure(target)) if target and cur.domain_rank(target) > 0 else set()

    def started(cid):
        row = view.row(cid)
        return bool(row["lesson_started"] or row["lesson_done"])

    candidates = [cid for cid in cur.ids() if view.is_new_candidate(cid)]
    candidates.sort(key=lambda cid: (not started(cid), cid not in on_path,
                                     cur.domain_rank(cur.domain(cid)), cid))

    queue = []
    for cid in due[:review_slots]:
        why = _review_reason(view, cid)
        waiting = view.waiting_dependents(cid)
        if waiting and not view.held(cid):
            why += "; blocks " + _title(cur, waiting[0])
        queue.append(_item(cur, cid, "review", C.REVIEW_MINUTES, why))
    for cid in candidates[:new_slots]:
        if started(cid):
            kind, why = "continue", "lesson already started"
        else:
            kind, why = "new", "next in " + _domain_label(cur.domain(cid))
            if cid in on_path and cur.domain(cid) != target:
                why += ", needed for " + _domain_label(target)
        queue.append(_item(cur, cid, kind, C.NEW_MINUTES, why))
    return {"queue": queue, "n_due_total": len(due), "catch_up": catch_up}


# --- exact plan (port of build_session in session.rs) -----------------------------

def _plan_exact(view, goal, new_per_session):
    cur = view.cur
    ids = sorted(cur.ids())  # the app reads its rows ORDER BY id

    def domain_key(cid):
        return (cur.domain_rank(cur.domain(cid)), cur.domain(cid))

    # Frontier: the furthest-along domain showing any sign of progress.
    progressed = [cid for cid in ids
                  if view.row(cid)["attempts"] > 0 or view.row(cid)["seeded"]
                  or view.row(cid)["mastery"] > 0.0]
    frontier = cur.domain(max(progressed, key=domain_key)) if progressed else None

    def new_order(cid):
        return (cur.domain(cid) != frontier, cur.domain_rank(cur.domain(cid)), cid)

    total_cap = exact_session_cap(goal)
    budget = min(exact_new_budget(new_per_session, goal), total_cap)
    concepts_new = sorted((cid for cid in ids if view.is_new_candidate(cid)), key=new_order)[:budget]

    # Reviews in the same domain as today's new work first, then the most faded.
    new_domains = set(cur.domain(cid) for cid in concepts_new)
    due = [cid for cid in ids if view.is_due(cid)]
    due.sort(key=lambda cid: (cur.domain(cid) not in new_domains, view.effective(cid)))
    concepts_review = due[:max(0, total_cap - len(concepts_new))]

    if not concepts_new and not concepts_review:
        # Never an empty session while unfinished, unlocked work exists - but
        # never re-present completed work as new either.
        unfinished = [cid for cid in ids
                      if not view.row(cid)["seeded"] and not view.blocked_by(cid)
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

def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = clock.parse_date(value)
    if parsed is None:
        raise ValueError("today must be a date or 'YYYY-MM-DD', got %r" % (value,))
    return parsed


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
