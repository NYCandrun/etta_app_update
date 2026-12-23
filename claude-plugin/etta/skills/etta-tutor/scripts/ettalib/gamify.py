"""XP, levels, badges, the day streak and the weekly rhythm.

XP enters the learner state through one function, `award`, which adds to state["xp"]["total"] and to the day's
entry in state["xp"]["by_day"]. What keeps a grant from being given twice is recorded in the state itself:
  - per concept, the row's `awards` string: "l" lesson XP given, "q" first-quiz XP given,
    "m" mastered XP given (`award_once_concept`), and the row's `review_xp_date` for review
    XP (once per concept per day, `award_review`);
  - per module and per subject, the lists state["xp"]["modules"] and state["xp"]["domains"]
    (`check_completions`); per project, state["xp"]["projects"] (projects.record).

`check_badges` stores the date each badge was first earned in state["badges"] ({badge id: date}).

Nothing here writes to disk; the caller commits the state. This module does not decide whether a quiz was
passed or a concept is completed: it reads the answers of session.

What must always hold:
  - XP is never taken back, and a badge's date, once stored, is never changed or removed;
  - every grant that could repeat is guarded by a mark kept in the state (listed above). Only a
    milestone's XP has none: the quiz flow gives it when the sheet is first recorded, not when
    it is graded again;
  - a concept placed as known and never quizzed counts toward a module or a subject being
    complete, and is never counted as "mastered".
"""

from datetime import timedelta

from . import clock
from . import constants as C
from . import session, store

AWARD_FLAGS = "lqm"   # lesson, first quiz, mastered - also the order they are stored in
# Review bonus: (days the concept was held since its last quiz, extra XP), largest first.
REVIEW_BONUSES = ((C.REVIEW_BONUS_30_DAYS, C.REVIEW_BONUS_30_XP), (C.REVIEW_BONUS_7_DAYS, C.REVIEW_BONUS_7_XP))
# The XP badges ask for 100 and 1000 times this, which keeps them in step with the level ladder.
XP_SCALE = C.LEVEL_STEP // 100


# --- XP ----------------------------------------------------------------------------

def award(state, amount, reason, day=None):
    """Add XP. Returns {"amount", "reason"}, or None when there is nothing to add.

    `day` (a date or "YYYY-MM-DD") is the learner's local day the XP is booked on; without it, today by
    the learner's clock. The caller decides whether a grant is due: this function does not check for
    repeats.
    """
    amount = int(amount)
    if amount <= 0:
        return None
    xp = state.setdefault("xp", {})
    xp["total"] = int(xp.get("total") or 0) + amount
    _book_day(xp, amount, _iso(day) if day is not None else _local_today(state))
    return {"amount": amount, "reason": reason}


def award_once_concept(state, cid, flag, amount, reason, day=None):
    """Award XP for a concept unless its row already carries `flag`. None if it does.

    This stores the concept's row, so a caller holding its own copy of that row must read it again
    afterward.
    """
    if flag not in AWARD_FLAGS or len(flag) != 1:
        raise ValueError("award flag must be one of %r, got %r" % (AWARD_FLAGS, flag))
    row = store.row(state, cid)
    given = row.get("awards") or ""
    if flag in given:
        return None
    row["awards"] = "".join(f for f in AWARD_FLAGS if f in given or f == flag)
    store.set_row(state, cid, row)
    return award(state, amount, reason, day)


def award_review(state, cid, before, passed, day):
    """XP for a passed review: REVIEW_XP plus the bonus for how long the concept was held
    (REVIEW_BONUSES).

    `before` is the concept's row as it stood before this quiz. None for a review that was not passed, and
    at most one grant per concept per local day. This stores the concept's row (see award_once_concept).
    """
    if not passed:
        return None
    day = _iso(day)
    row = store.row(state, cid)
    if row.get("review_xp_date") == day:
        return None
    row["review_xp_date"] = day
    store.set_row(state, cid, row)
    held = held_days(before, day)
    bonus = 0
    for days, extra in REVIEW_BONUSES:
        if held >= days:
            bonus = extra
            break
    return award(state, C.REVIEW_XP + bonus, "review:" + cid, day)


def held_days(before, day):
    """Days between a concept's last quiz and this review (0 if never quizzed). A row with no date for
    its last quiz falls back to its scheduled interval."""
    before = before or {}
    if int(before.get("attempts") or 0) <= 0:
        return 0
    gap = clock.days_between(before.get("last_attempt"), _iso(day))
    if gap is None:
        gap = int(before.get("interval") or 0)
    return max(0, gap)


def check_completions(state, cur, cid, today):
    """Module and subject bonuses that completing `cid` has just earned, each given once.

    A module or subject is complete when every concept in it has the status "completed", which a concept
    placed as known but not yet quizzed has too. So that the reply can say so, each grant tells how many
    of the group's concepts ("of") are only placed ("placed"). Returns [{"amount", "reason": "module:<id>"
    or "domain:<name>", "title", "placed", "of"}].
    """
    meta = cur.meta(cid)
    xp = state.setdefault("xp", {})
    earned = []

    def all_completed(ids):
        if not ids:
            return False
        found = session.statuses(state, cur, today, ids=ids)
        return all(found[each]["status"] == "completed" for each in ids)

    def placed_of(grant, ids):
        found = session.statuses(state, cur, today, ids=ids)
        grant["placed"] = sum(1 for each in ids if found[each]["unverified"])
        grant["of"] = len(ids)

    # A domain cannot be complete unless this concept's module is, so stop early.
    module_id = meta["module"]
    if not all_completed(cur.module_concepts(module_id)):
        return earned
    modules_done = xp.setdefault("modules", [])
    if module_id not in modules_done:
        modules_done.append(module_id)
        grant = award(state, C.MODULE_XP, "module:" + module_id, today)
        grant["title"] = meta["module_title"]
        placed_of(grant, cur.module_concepts(module_id))
        earned.append(grant)

    domain = meta["domain"]
    domains_done = xp.setdefault("domains", [])
    if domain not in domains_done and all_completed(cur.domain_concepts(domain)):
        domains_done.append(domain)
        grant = award(state, C.DOMAIN_XP, "domain:" + domain, today)
        grant["title"] = _domain_title(cur, domain)
        placed_of(grant, cur.domain_concepts(domain))
        earned.append(grant)
    return earned


def xp_words(grant, cur):
    """What an XP grant was for, in plain words ("Graphing Linear Functions module complete"), from its
    `reason`: one of the prefixes below, "milestone", or a project's own words, which are returned as
    they are."""
    reason = str(grant.get("reason") or "")
    kind, _, key = reason.partition(":")

    def title(cid):
        return cur.meta(cid)["title"] if cid and cur.has(cid) else cid

    if kind == "lesson":
        return "%s lesson finished" % title(key)
    if kind == "quiz":
        return "First quiz on %s" % title(key)
    if kind == "review":
        return "%s review passed" % title(key)
    if kind == "mastered":
        return "%s completed" % title(key)
    if kind == "module":
        return "%s module complete" % (grant.get("title") or _module_title(cur, key))
    if kind == "domain":
        return "%s complete" % (grant.get("title") or _domain_title(cur, key))
    if reason == "milestone":
        return "Monthly milestone review"
    return reason


def label_xp(items, cur):
    """Add "what" (xp_words) to each XP grant in a list, in place; other values are left alone."""
    if not isinstance(items, list):
        return
    for grant in items:
        if isinstance(grant, dict) and "reason" in grant and "what" not in grant:
            grant["what"] = xp_words(grant, cur)


def level(total_xp):
    """{"level", "title", "xp_into_level", "xp_for_next"} for an XP total.

    Level 1 starts at 0 XP. `xp_for_next` is the full cost of the current level (level * LEVEL_STEP), not
    what is left of it. Past the last title the level keeps counting and the title stays.
    """
    left = max(0, int(total_xp or 0))
    number = 1
    while left >= number * C.LEVEL_STEP:
        left -= number * C.LEVEL_STEP
        number += 1
    title = C.LEVEL_TITLES[min(number, len(C.LEVEL_TITLES)) - 1]
    return {"level": number, "title": title, "xp_into_level": left,
            "xp_for_next": number * C.LEVEL_STEP}


def xp_on(state, day):
    """XP booked on one local day (0 when none, or when that day is no longer kept)."""
    by_day = (state.get("xp") or {}).get("by_day")
    if not isinstance(by_day, dict):
        return 0
    value = by_day.get(_iso(day))
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def xp_average(state, today):
    """Average XP a day over the C.XP_AVERAGE_DAYS days before `today` (today not counted),
    rounded half up. Days with no XP count as 0."""
    start = clock.parse_date(_iso(today))
    total = sum(xp_on(state, start - timedelta(days=n)) for n in range(1, C.XP_AVERAGE_DAYS + 1))
    return int(total / float(C.XP_AVERAGE_DAYS) + 0.5)


def _book_day(xp, amount, day):
    """Add `amount` to xp.by_day[day] and keep only the newest XP_DAYS_KEPT days."""
    by_day = xp.get("by_day")
    if not isinstance(by_day, dict):
        by_day = {}
    by_day[day] = int(by_day.get(day) or 0) + amount
    newest = max(clock.parse_date(key) for key in by_day if clock.parse_date(key) is not None)
    oldest = newest - timedelta(days=C.XP_DAYS_KEPT - 1)
    xp["by_day"] = {key: value for key, value in sorted(by_day.items())
                    if clock.parse_date(key) is not None and clock.parse_date(key) >= oldest
                    and len(key) == len("YYYY-MM-DD")}


# --- badges --------------------------------------------------------------------------

def _badge(badge_id, name, requirement, category, rule, value):
    """One badge record. `rule` and `value` say what earns it (read by _BadgeFacts.met); their keys
    begin with "_" so that they stay out of the public list BADGES."""
    return {"id": badge_id, "name": name, "requirement": requirement, "category": category,
            "_rule": rule, "_value": value}


# {subject: (the badge's name, the subject in the requirement's words)}
_SUBJECT_BADGE_NAMES = {
    "algebra": ("Algebra Graduate", "algebra"),
    "precalculus": ("Precalculus Pro", "precalculus"),
    "trigonometry": ("Trig Titan", "trigonometry"),
    "single_variable_calculus": ("Calculus Graduate", "single-variable calculus"),
    "multivariable_calculus": ("Multivariable Master", "multivariable calculus"),
    "linear_algebra": ("Linear Algebra Graduate", "linear algebra"),
    "differential_equations": ("Differential Equations Graduate", "differential equations"),
    "classical_mechanics": ("Mechanics Graduate", "classical mechanics"),
    "electromagnetism": ("Electromagnetism Graduate", "electromagnetism"),
    "thermodynamics": ("Thermodynamics Graduate", "thermodynamics"),
    "quantum_mechanics": ("Quantum Graduate", "quantum mechanics"),
    "astrophysics": ("Astrophysics Graduate", "astrophysics"),
}


def _subject_badges():
    """One badge per subject in DOMAIN_ORDER, earned by completing every concept of the subject."""
    out = []
    for domain in C.DOMAIN_ORDER:
        words = domain.replace("_", " ")
        name, words = _SUBJECT_BADGE_NAMES.get(domain, (words.title() + " Graduate", words))
        out.append(_badge("domain_" + domain, name,
                          "Complete every %s concept (placed ones count until checked)" % words,
                          "mastery", "subject", domain))
    return out


_ALL_BADGES = [
    # A badge's id must never change: the learner's record stores the date it was earned under it.
    _badge("first_step", "First Step", "Complete your first quiz", "special", "quizzes", 1),
    _badge("streak_3", "Three-Day Streak", "Study for 3 days in a row", "streak", "streak", 3),
    _badge("streak_7", "Week Warrior", "Study for 7 days in a row", "streak", "streak", 7),
    _badge("streak_30", "Monthly Marathon", "Study for 30 days in a row", "streak", "streak", 30),
    _badge("xp_100", "Century Club", "Earn %d XP" % (100 * XP_SCALE), "exploration", "xp", 100 * XP_SCALE),
    _badge("xp_1000", "XP Master", "Earn %d XP" % (1000 * XP_SCALE), "exploration", "xp", 1000 * XP_SCALE),
    _badge("mastery_1", "First Mastery", "Master your first concept", "mastery", "mastered", 1),
    _badge("mastery_10", "Decathlon", "Master 10 concepts", "mastery", "mastered", 10),
    _badge("mastery_50", "Half Century", "Master 50 concepts", "mastery", "mastered", 50),
    _badge("attempts_100", "Persistent Learner", "Complete 100 quiz attempts", "special", "quizzes", 100),
    _badge("module_5", "Module Maven", "Complete 5 modules (placed concepts count)", "mastery", "modules", 5),
    _badge("module_15", "Curriculum Conqueror", "Complete 15 modules (placed concepts count)", "mastery",
           "modules", 15),
] + _subject_badges() + [
    _badge("first_project", "First Project", "Pass your first project", "project", "projects", 1),
    _badge("perfect_quiz", "Perfect Score", "Score 100% on a quiz", "special", "perfect", 1),
    _badge("capstone_1", "Capstone", "Complete a subject capstone", "mastery", "capstones", 1),
    _badge("milestone_1", "Look Back", "Complete your first milestone review", "special", "milestones", 1),
]

BADGES = [{key: value for key, value in badge.items() if not key.startswith("_")}
          for badge in _ALL_BADGES]


def check_badges(state, cur, today, event=None):
    """Badges earned for the first time. Stores each one's date in state["badges"].

    Called after a quiz is recorded, a lesson is done and a project is recorded. `event` may describe what
    just happened: a quiz result such as {"kind": "standard", "percent": 100} lets "Score 100% on a quiz"
    count a sheet that spans several concepts. Returns [{"id", "name", "requirement", "category",
    "earned"}] for the newly earned badges, in BADGES order. What each rule counts is said on the methods
    of _BadgeFacts.
    """
    earned = state.get("badges")
    if not isinstance(earned, dict):
        earned = {}
        state["badges"] = earned
    missing = [badge for badge in _ALL_BADGES if badge["id"] not in earned]
    if not missing:
        return []
    facts = _BadgeFacts(state, cur, today, event)
    day = _iso(today)
    new = []
    for badge in missing:
        if facts.met(badge["_rule"], badge["_value"]):
            earned[badge["id"]] = day
            new.append(_public(badge, day))
    return new


# Badges earned by reaching a count: a locked one can say how far along the learner is.
COUNTED_RULES = ("quizzes", "streak", "xp", "mastered", "modules", "projects", "capstones", "milestones")


def badges(state, cur=None, today=None):
    """Every badge in BADGES order with "earned": its first date, or None while still locked.

    Given the curriculum and the learner's `today`, each locked badge earned by a count of more than one
    also carries "progress" ("9 of 10").
    """
    earned = state.get("badges") if isinstance(state.get("badges"), dict) else {}
    out = [_public(badge, earned.get(badge["id"])) for badge in _ALL_BADGES]
    if cur is None or today is None:
        return out
    facts = _BadgeFacts(state, cur, today, None)
    for badge, shown in zip(_ALL_BADGES, out):
        if shown["earned"] is None and badge["_rule"] in COUNTED_RULES and badge["_value"] > 1:
            reached = min(int(facts.get(badge["_rule"])), badge["_value"])
            shown["progress"] = "%d of %d" % (reached, badge["_value"])
    return out


def _public(badge, day):
    out = {key: value for key, value in badge.items() if not key.startswith("_")}
    out["earned"] = day
    return out


class _BadgeFacts:
    """The numbers the badge rules read, worked out once and only when needed."""

    def __init__(self, state, cur, today, event):
        self.state = state
        self.cur = cur
        self.today = today
        self.event = event if isinstance(event, dict) else {}
        self._statuses = None
        self._cache = {}

    def met(self, rule, value):
        if rule == "subject":
            return value in self.get("subjects")
        if rule == "perfect":
            return bool(self.get("perfect"))
        return self.get(rule) >= value

    def get(self, name):
        """The fact called `name`, worked out by the method _<name> the first time it is asked for."""
        if name not in self._cache:
            self._cache[name] = getattr(self, "_" + name)()
        return self._cache[name]

    def rows(self):
        concepts = self.state.get("concepts")
        return concepts if isinstance(concepts, dict) else {}

    def known_quizzed(self):
        return [cid for cid, row in self.rows().items()
                if isinstance(row, dict) and self.cur.has(cid) and _attempts(row) > 0]

    def statuses(self, ids):
        """{concept id: status word} for `ids`, asking session about each concept only once."""
        if self._statuses is None:
            self._statuses = {}
        todo = [cid for cid in ids if cid not in self._statuses]
        if todo:
            self._statuses.update(session.statuses(self.state, self.cur, self.today,
                                                   ids=todo))
        return {cid: self._statuses[cid]["status"] for cid in ids}

    def _quizzes(self):
        """Quizzes recorded on concepts: the rows' attempts, summed."""
        return sum(_attempts(row) for row in self.rows().values() if isinstance(row, dict))

    def _streak(self):
        """The longest day streak so far, not the one running now."""
        return int((self.state.get("streak") or {}).get("longest") or 0)

    def _xp(self):
        return int((self.state.get("xp") or {}).get("total") or 0)

    def _mastered_ids(self):
        """Ids of the concepts quizzed and completed; a concept placed and never quizzed is not among them."""
        quizzed = self.known_quizzed()
        found = self.statuses(quizzed)
        return [cid for cid in quizzed if found[cid] == "completed"]

    def _mastered(self):
        return len(self.get("mastered_ids"))

    def _completed_groups(self, key):
        """Module ids (key "module") or subjects (key "domain") that are complete:
        every concept completed and at least one of them quizzed."""
        groups = []
        for cid in self.known_quizzed():
            group = self.cur.meta(cid)[key]
            if group not in groups:
                groups.append(group)
        done = []
        for group in groups:
            ids = (self.cur.module_concepts(group) if key == "module"
                   else self.cur.domain_concepts(group))
            if ids and all(status == "completed" for status in self.statuses(ids).values()):
                done.append(group)
        return done

    def _modules(self):
        return len(self._completed_groups("module"))

    def _subjects(self):
        return set(self._completed_groups("domain"))

    def _projects(self):
        records = self.state.get("projects")
        if not isinstance(records, dict):
            return 0
        return sum(1 for record in records.values()
                   if isinstance(record, dict) and record.get("status") == "passed")

    def _perfect(self):
        """True when a quiz scored 100%: the quiz just recorded (`event`), or a quiz on one concept
        kept in a row's `recent` list. A placement quiz never counts."""
        if self.event.get("kind") != "placement" and _number(self.event.get("percent")) >= 100:
            return True
        # One concept's part of a sheet across several concepts is not the quiz, so those kinds are passed
        # over here.
        for row in self.rows().values():
            for quiz in (row.get("recent") if isinstance(row, dict) else None) or []:
                if (isinstance(quiz, dict) and quiz.get("kind") not in ("mixed", "milestone", "placement")
                        and _number(quiz.get("percent")) >= 100):
                    return True
        return False

    def _capstones(self):
        return sum(1 for cid in self.get("mastered_ids") if _kind(self.cur, cid) == "capstone")

    def _milestones(self):
        """Milestone reviews completed: the stored count, or 1 when only the date of the last one is
        kept."""
        record = self.state.get("milestones")
        if not isinstance(record, dict):
            return 0
        count = _number(record.get("count"))
        return int(count) if count > 0 else (1 if record.get("last") else 0)


def _attempts(row):
    value = row.get("attempts")
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _kind(cur, cid):
    return cur.kind(cid)


# --- day streak ----------------------------------------------------------------------

def touch_streak(state, today):
    """Record study on `today` (a date or "YYYY-MM-DD"), advancing the day streak.

    A second call on the same day changes nothing, and neither does a date BEFORE the last active day (the
    clock moved back): it neither resets the streak nor rewinds the date. When the day moves on, the day
    it moves from is kept as "previous_active", which the plan reads (session.build).
    """
    today = _iso(today)
    streak = state.setdefault("streak", {})
    last = streak.get("last_active")
    if last == today:
        return
    gap = clock.days_between(last, today)   # None when there is no usable last date
    if gap is not None and gap < 0:
        return
    if gap == 1:
        streak["current"] = int(streak.get("current") or 0) + 1
    else:
        streak["current"] = 1
    streak["longest"] = max(int(streak.get("longest") or 0), streak["current"])
    streak["previous_active"] = last if gap is not None else None   # an unreadable date is not kept
    streak["last_active"] = today


def current_streak(state, today):
    """The day streak as it stands today: 0 once a whole day has been missed. The stored number changes
    only when the learner studies, so on its own it would keep showing a streak that has lapsed."""
    streak = state.get("streak") or {}
    gap = clock.days_between(streak.get("last_active"), _iso(today))
    if gap is None or gap > 1:
        return 0
    return int(streak.get("current") or 0)


# --- weekly rhythm -------------------------------------------------------------------

def week_summary(state, today):
    """How this week is going against the learner's days-per-week plan.

    Weeks start on Monday. A day is active when it has any estimated study time. `week_streak` counts the
    unbroken run of past weeks that met the plan, plus this week once it has met it too.
    """
    today = clock.parse_date(_iso(today))
    settings = state.get("settings") or {}
    planned = max(1, int(settings.get("days_per_week") or C.DAYS_PER_WEEK_DEFAULT))
    seconds = (state.get("activity") or {}).get("seconds") or {}
    monday = today - timedelta(days=today.weekday())

    def week_days(start):
        return [(start + timedelta(days=n)).isoformat() for n in range(7)]

    def active_days(start):
        return sum(1 for day in week_days(start) if int(seconds.get(day) or 0) > 0)

    this_week = active_days(monday)
    week_streak = 1 if this_week >= planned else 0
    start = monday - timedelta(days=7)
    # Activity older than ACTIVITY_DAYS_KEPT is pruned, so the run ends there at the latest.
    for _ in range(C.ACTIVITY_DAYS_KEPT // 7 + 1):
        if active_days(start) < planned:
            break
        week_streak += 1
        start -= timedelta(days=7)

    return {"active_days_this_week": this_week,
            "days_per_week": planned,
            "minutes_this_week": sum(store.minutes_on(state, day) for day in week_days(monday)),
            "week_streak": week_streak}


def summary(state, today):
    """The numbers shown at the top of a status report. Study minutes are estimates, from the gaps
    between commands."""
    settings = state.get("settings") or {}
    total = int((state.get("xp") or {}).get("total") or 0)
    minutes_today = store.minutes_on(state, _iso(today))
    return {"xp": total,
            "level": level(total),
            "xp_today": xp_on(state, today),
            "xp_7day_average": xp_average(state, today),
            "streak": {"current": current_streak(state, today),
                       "longest": int((state.get("streak") or {}).get("longest") or 0),
                       # the last day that counted for the streak (None before the first)
                       "last_study_day": (state.get("streak") or {}).get("last_active")},
            "week": week_summary(state, today),
            "minutes_today": minutes_today,
            "goal_minutes": int(settings.get("daily_goal_minutes") or C.GOAL_DEFAULT),
            "break_suggested": minutes_today >= C.BREAK_AFTER_MINUTES}


# --- helpers ---------------------------------------------------------------------------

def _iso(day):
    """'YYYY-MM-DD' for a date, a datetime or a date string."""
    text = day if isinstance(day, str) else day.isoformat()
    return text[:10]


def _local_today(state):
    return clock.today(state.get("settings")).isoformat()


def _domain_title(cur, domain):
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry["display_name"]
    return domain


def _module_title(cur, module_id):
    for entry in cur.domains():
        for module in entry.get("modules") or []:
            if module.get("id") == module_id:
                return module.get("title") or module_id
    return module_id
