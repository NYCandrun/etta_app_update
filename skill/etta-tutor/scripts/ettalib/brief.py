"""The tutoring brief: what the tutor reads before teaching or quizzing one concept.

One small JSON object gathers what the desktop app used to paste into its
prompts: the concept's objectives and known error patterns, where the learner
stands on it, the mistakes they ACTUALLY made (never the generic list alone),
which prerequisites are shaky, which explanation style has worked for them,
and a plan for the lesson or quiz that fits their level.

`build` only reads. Empty fields are left out to keep the brief short.
"""

import math

from . import clock
from . import constants as C
from . import mastery, session, store
from .errors import EttaError

PURPOSES = ("lesson", "quiz", "review", "retry", "explain", "testout")
QUIZ_KIND_FOR = {"quiz": "standard", "review": "review", "retry": "retry", "testout": "testout"}

# How each kind of quiz is made up. The counts add up to the kind's target
# length in constants.QUIZ_KINDS (a test checks this).
QUIZ_MIX = {
    "standard": {"at_level": 4, "below": 2, "above": 2, "transfer": 2},
    "review": {"at_level": 2, "below": 1, "above": 1, "transfer": 1},
    "retry": {"targeted": 4},
    "testout": {"at_level": 3, "above": 2, "below": 1, "transfer": 2},
}
# Question difficulty (1..5) and lesson depth, by mastery band.
DIFFICULTY_BY_BAND = {"low": [1, 2], "mid": [2, 3], "high": [3, 5]}
DEPTH_BY_BAND = {"low": "fundamentals", "mid": "standard", "high": "advanced"}

MISTAKE_FIELDS = ("date", "q", "a", "correct", "pattern", "note")
RECURRING_MIN_COUNT = 2     # a pattern seen this often is "recurring"
UNLOCKS_SHOWN = 6
NOTES_IN_BRIEF = 5
STRATEGIES_SHOWN = 3


def build(state, cur, cid, purpose, today, profile=None, home=None):
    """The brief for one concept and one purpose (see PURPOSES).

    `home` is optional: with it, the score of the learner's last quiz on the
    concept is read from its quiz record.
    """
    if purpose not in PURPOSES:
        raise EttaError("E_BAD_PURPOSE", "Unknown brief purpose %r." % (purpose,),
                        "Use one of: %s." % ", ".join(PURPOSES))
    concept = cur.concept(cid)
    row = store.row(state, cid)
    info = session.status(state, cur, cid, today, profile)
    band = mastery.band(row["mastery"])
    # Rebuilt key by key so the question reads before the answer (saved JSON is alphabetical).
    mistakes = [{field: mistake.get(field) for field in MISTAKE_FIELDS}
                for mistake in row["mistakes"][:C.MISTAKES_IN_BRIEF]]
    shaky = _shaky_prerequisites(state, cur, cid, today, profile)
    struggle = session.struggling(state, cur, cid, today, profile)

    brief = {
        "purpose": purpose,
        "concept": {
            "id": cid,
            "title": concept["title"],
            "domain": concept["domain"],
            "module": concept["module_title"],
            "tier": concept["tier"],
            "objectives": concept["learning_objectives"],
            "error_patterns": concept["error_patterns"],
            "prerequisites": [_prerequisite(state, cur, pid, today, profile)
                              for pid in concept["prerequisites"]],
            "unlocks": [cur.meta(did)["title"] for did in cur.dependents(cid)[:UNLOCKS_SHOWN]],
        },
        "learner": _learner(state, cur, row, info, band, today, home),
        "mistakes": mistakes,
        "recurring_patterns": _recurring_patterns(state, cur, cid),
        "shaky_prerequisites": shaky,
        "what_worked": _what_worked(state, cid),
        "profile": _profile(state),
        "struggle": struggle if struggle["flag"] else None,
        "plan": _plan(state, cur, cid, purpose, band, row, info, mistakes, shaky),
    }
    return _without_empty(brief)


# --- sections --------------------------------------------------------------------------

def _prerequisite(state, cur, pid, today, profile):
    return {"id": pid, "title": cur.meta(pid)["title"],
            "status": session.status(state, cur, pid, today, profile)["status"],
            "mastery": _two_places(store.row(state, pid)["mastery"])}


def _learner(state, cur, row, info, band, today, home):
    attempted = row["attempts"] > 0
    out = {"status": info["status"],
           "unverified": True if info["unverified"] else None,
           "review_due": True if info["review_due"] else None,
           "blocked_by": [cur.meta(pid)["title"] for pid in info["blocked_by"]],
           "mastery": _two_places(row["mastery"]),
           "band": band,
           "attempts": row["attempts"]}
    if attempted:
        out["streak"] = row["streak"]
        out["ease"] = _two_places(row["ease"])
        out["days_since_last"] = clock.days_between(row["last_attempt"], today)
    if attempted or row["seeded"]:
        out["next_review"] = row["due"]
    out["last_quiz"] = _last_quiz(home, row.get("last_quiz"))
    return out


def _last_quiz(home, quiz_id):
    """{"date", "percent"} of the last recorded quiz, as far as it can be found."""
    if not quiz_id:
        return None
    # Quiz ids start q-YYYYMMDD-, so the date is known even without the record.
    stamp = str(quiz_id)[2:10]
    out = {"date": "%s-%s-%s" % (stamp[:4], stamp[4:6], stamp[6:8]) if stamp.isdigit() else None}
    if home:
        try:
            record = store.load_quiz_record(home, quiz_id)
        except EttaError:
            record = {}
        score = record.get("score") if isinstance(record.get("score"), dict) else {}
        out["date"] = record.get("date") or out["date"]
        out["percent"] = score.get("percent", record.get("percent"))
    return out


def _recurring_patterns(state, cur, cid):
    """Error patterns seen at least twice across this concept and its direct prerequisites."""
    counts = {}
    shown = {}
    for rid in [cid] + cur.prereqs(cid):
        for mistake in store.row(state, rid)["mistakes"]:
            pattern = " ".join(str(mistake.get("pattern") or "").split())
            if pattern:
                key = pattern.lower()
                counts[key] = counts.get(key, 0) + 1
                shown.setdefault(key, pattern)
    often = [key for key in counts if counts[key] >= RECURRING_MIN_COUNT]
    often.sort(key=lambda key: -counts[key])     # most frequent first; ties keep first-seen order
    return [shown[key] for key in often]


def _shaky_prerequisites(state, cur, cid, today, profile):
    """Direct prerequisites the tutor should not take for granted, with the reason."""
    out = []
    for pid in cur.prereqs(cid):
        row = store.row(state, pid)
        overdue = max(0, clock.days_between(row["due"], today) or 0)
        if row["attempts"] == 0:
            reason = "unverified placement" if row["seeded"] else "not started"
        elif row["mastery"] < C.GATE:
            reason = "mastery %.2f" % _two_places(row["mastery"])
        elif overdue > C.OVERDUE_GRACE_DAYS:
            reason = "review overdue %d days" % overdue
        elif not session.held(state, cur, pid, today, profile):
            # exact profile only: mastery fades from the last attempt, not from the due date
            reason = "mastery faded to %.2f" % _two_places(session.effective(state, pid, today, profile))
        else:
            continue
        out.append({"id": pid, "title": cur.meta(pid)["title"], "reason": reason})
    return out


def _what_worked(state, cid):
    """Explanation strategies that landed: for this concept, and lately on any concept."""
    rows = state.get("concepts") or {}
    used = []
    for rid, row in rows.items():
        strategy = (row.get("explain") or {}).get("worked")
        if strategy:
            used.append((row.get("lesson_done") or "", rid, strategy))
    used.sort(reverse=True)     # newest lesson first
    recent = []
    for _, _, strategy in used:
        if strategy not in recent:
            recent.append(strategy)
    return {"this_concept": ((rows.get(cid) or {}).get("explain") or {}).get("worked"),
            "recent": recent[:STRATEGIES_SHOWN]}


def _profile(state):
    learner = state.get("learner") or {}
    return {"goal": learner.get("goal"),
            "target": learner.get("target"),
            "interests": learner.get("interests"),
            "notes": [note.get("text") for note in (learner.get("notes") or [])[:NOTES_IN_BRIEF]]}


def _plan(state, cur, cid, purpose, band, row, info, mistakes, shaky):
    notes = []
    if info["status"] == "locked" and purpose != "testout":
        notes.append("Locked: teach or review the prerequisites under blocked_by first, or offer a test-out.")

    if purpose in ("lesson", "explain"):
        plan = {"depth": DEPTH_BY_BAND[band], "reinforce": True if mistakes else None}
        if purpose == "explain":
            plan["rungs_used"] = (row.get("explain") or {}).get("rungs")
        plan["notes"] = notes
        return plan

    kind = QUIZ_KIND_FOR[purpose]
    difficulty = DIFFICULTY_BY_BAND[band]
    attempted = row["attempts"] > 0
    if purpose == "testout":
        # A test-out claims the concept is already known, so it is never pitched
        # at beginner level, whatever the (empty) record says.
        if band == "low":
            difficulty = DIFFICULTY_BY_BAND["mid"]
        if attempted:
            notes.append("Already quizzed: a test-out is only for a concept never attempted. "
                         "Use a standard quiz or a review.")
        else:
            unstarted = [aid for aid in cur.ancestors(cid)
                         if store.row(state, aid)["attempts"] == 0 and not store.row(state, aid)["seeded"]]
            if unstarted:
                notes.append("A pass (%d%% or more) also marks %d unstarted prerequisites as placed, unverified."
                             % (_percent(C.PASS_FRACTION), len(unstarted)))
    elif purpose in ("review", "retry") and not attempted:
        notes.append("Never quizzed: quiz new refuses kind %s here. Use a standard quiz." % kind)
    if purpose == "retry":
        if mistakes:
            notes.append("One question per listed mistake, with fresh numbers; a transfer question is not required.")
        elif attempted:
            notes.append("No mistakes on record to target. Use a review instead.")
    elif mistakes:
        notes.append("Re-test the listed mistakes with fresh numbers.")
    if shaky and "below" in QUIZ_MIX[kind]:
        notes.append("Aim the 'below' questions at the shaky prerequisites.")
    if row.get("last_quiz"):
        notes.append("Write new questions: a repeat of the last quiz is rejected.")
    return {"kind": kind, "n_questions": C.QUIZ_KINDS[kind][0], "mix": dict(QUIZ_MIX[kind]),
            "difficulty": list(difficulty), "notes": notes}


# --- helpers ---------------------------------------------------------------------------

def _two_places(x):
    """Round half up to two decimals, for display."""
    return math.floor(float(x) * 100 + 0.5) / 100


def _percent(fraction):
    return int(math.floor(fraction * 100 + 0.5))


def _without_empty(value):
    """A copy with None, "", [] and {} removed at every depth. 0 and False are kept."""
    if isinstance(value, dict):
        cleaned = {key: _without_empty(item) for key, item in value.items()}
        return {key: item for key, item in cleaned.items() if item not in (None, "", [], {})}
    if isinstance(value, list):
        cleaned = [_without_empty(item) for item in value]
        return [item for item in cleaned if item not in (None, "", [], {})]
    return value
