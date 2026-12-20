"""XP, levels, the day streak and the weekly rhythm.

XP enters the learner state through one function, `award`, which adds to
state["xp"]["total"]. What keeps a grant from being given twice is recorded in
the state itself:
  - per concept, the row's `awards` string: "l" lesson XP given, "q" first-quiz
    XP given, "m" mastered XP given (`award_once_concept`);
  - per module and per domain, the lists state["xp"]["modules"] and
    state["xp"]["domains"] (`check_completions`).
XP is never taken back.

`touch_streak` is the desktop app's rule (gamification.rs) without streak
freezes, which the app never granted. Levels follow the older app's ladder:
level N to N+1 costs N * LEVEL_STEP XP.

Nothing here writes to disk; the caller commits the state.
"""

from datetime import timedelta

from . import clock
from . import constants as C
from . import session, store

AWARD_FLAGS = "lqm"   # lesson, first quiz, mastered - also the order they are stored in


# --- XP ----------------------------------------------------------------------------

def award(state, amount, reason):
    """Add XP. Returns {"amount", "reason"}, or None when there is nothing to add.

    Callers decide whether a grant is due; this function does not check for repeats.
    """
    amount = int(amount)
    if amount <= 0:
        return None
    xp = state.setdefault("xp", {})
    xp["total"] = int(xp.get("total") or 0) + amount
    return {"amount": amount, "reason": reason}


def award_once_concept(state, cid, flag, amount, reason):
    """Award XP for a concept unless its row already carries `flag`. None if it does.

    This stores the concept's row. A caller holding its own copy of that row
    must read it again afterwards (or call this after its own set_row).
    """
    if flag not in AWARD_FLAGS or len(flag) != 1:
        raise ValueError("award flag must be one of %r, got %r" % (AWARD_FLAGS, flag))
    row = store.row(state, cid)
    given = row.get("awards") or ""
    if flag in given:
        return None
    row["awards"] = "".join(f for f in AWARD_FLAGS if f in given or f == flag)
    store.set_row(state, cid, row)
    return award(state, amount, reason)


def check_completions(state, cur, cid, today, profile=None):
    """Module and domain bonuses that completing `cid` has just earned, each given once.

    A module or domain is complete when every concept in it has the status
    "completed"; a concept placed as known but not yet quizzed counts.
    Returns [{"amount", "reason": "module:<id>" or "domain:<name>", "title"}].
    """
    meta = cur.meta(cid)
    xp = state.setdefault("xp", {})
    earned = []

    def all_completed(ids):
        return bool(ids) and all(
            session.status(state, cur, each, today, profile)["status"] == "completed"
            for each in ids)

    # A domain cannot be complete unless this concept's module is, so stop early.
    module_id = meta["module"]
    if not all_completed(cur.module_concepts(module_id)):
        return earned
    modules_done = xp.setdefault("modules", [])
    if module_id not in modules_done:
        modules_done.append(module_id)
        grant = award(state, C.MODULE_XP, "module:" + module_id)
        grant["title"] = meta["module_title"]
        earned.append(grant)

    domain = meta["domain"]
    domains_done = xp.setdefault("domains", [])
    if domain not in domains_done and all_completed(cur.domain_concepts(domain)):
        domains_done.append(domain)
        grant = award(state, C.DOMAIN_XP, "domain:" + domain)
        grant["title"] = _domain_title(cur, domain)
        earned.append(grant)
    return earned


def level(total_xp):
    """{"level", "title", "xp_into_level", "xp_for_next"} for an XP total.

    Level 1 starts at 0 XP. `xp_for_next` is the full cost of the current level
    (level * LEVEL_STEP), so progress through it is xp_into_level / xp_for_next.
    Past the last title the level keeps counting and the title stays.
    """
    left = max(0, int(total_xp or 0))
    number = 1
    while left >= number * C.LEVEL_STEP:
        left -= number * C.LEVEL_STEP
        number += 1
    title = C.LEVEL_TITLES[min(number, len(C.LEVEL_TITLES)) - 1]
    return {"level": number, "title": title, "xp_into_level": left,
            "xp_for_next": number * C.LEVEL_STEP}


# --- day streak ----------------------------------------------------------------------

def touch_streak(state, today):
    """Record study on `today` (a date or "YYYY-MM-DD"), advancing the day streak.

    A second call on the same day changes nothing. The day after the last
    active day adds one. A date BEFORE the last active day (the clock moved
    back) changes nothing: it neither resets the streak nor rewinds the date.
    Anything else, including the first study day ever, starts the streak at 1.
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
    streak["last_active"] = today


def current_streak(state, today):
    """The day streak as it stands today: 0 once a whole day has been missed.

    The stored number only changes when the learner studies, so on its own it
    would keep showing a streak that has already lapsed.
    """
    streak = state.get("streak") or {}
    gap = clock.days_between(streak.get("last_active"), _iso(today))
    if gap is None or gap > 1:
        return 0
    return int(streak.get("current") or 0)


# --- weekly rhythm -------------------------------------------------------------------

def week_summary(state, today):
    """How this week is going against the learner's days-per-week plan.

    Weeks start on Monday. A day is active when it has any estimated study
    time. `week_streak` counts the unbroken run of past weeks that met the
    plan, plus this week once it has met it too.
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
    """The numbers shown at the top of a status report."""
    settings = state.get("settings") or {}
    total = int((state.get("xp") or {}).get("total") or 0)
    return {"xp": total,
            "level": level(total),
            "streak": {"current": current_streak(state, today),
                       "longest": int((state.get("streak") or {}).get("longest") or 0)},
            "week": week_summary(state, today),
            "minutes_today": store.minutes_on(state, _iso(today)),
            "goal_minutes": int(settings.get("daily_goal_minutes") or C.GOAL_DEFAULT)}


# --- helpers ---------------------------------------------------------------------------

def _iso(day):
    """'YYYY-MM-DD' for a date, a datetime or a date string."""
    text = day if isinstance(day, str) else day.isoformat()
    return text[:10]


def _domain_title(cur, domain):
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry["display_name"]
    return domain
