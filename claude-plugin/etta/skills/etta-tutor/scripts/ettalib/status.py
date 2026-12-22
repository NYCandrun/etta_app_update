"""What the record says of the learner, as the tutor reads it at the start and the end of a sitting.

  payload      the status reply of `open`, `init` and `status`
  done_today   what the learner did on their local today (the reply's "done_today")
  standing     completed and "placed, not yet checked" counts, overall and per subject
  first_quiz   whether the learner has still to take a first quiz of any kind
  mistakes     every kept mistake, newest first (the `mistakes` command)

Everything here only reads: the state, the quiz in progress and the day's quiz records. No
function saves anything or changes the state it is given. The numbers come from the modules
that own them (session for the plan and the statuses, gamify for XP, the streak and badges,
quizflow for the quiz in progress, requestlist for what the learner asked to do next); this
module owns which of them the status reply holds, under which key and in which order.

What a reviewer should hold this module to:
  - a reply's keys are printed in the order they are added, so the order `payload` builds
    its reply in is part of what the tutor reads: the part every status has, then each
    optional part, present only when it has something to say;
  - a quiz record that is listed for today and cannot be read is passed over, never an error
    (a working copy of the folder holds only the records it needs).

Reading order: `payload` and the three functions that fill it (`_learner_notes`,
`_review_outlook`, `_recovery_notes`), `first_quiz`, `done_today`, `standing`, then `mistakes`.
"""

from . import dashboard, gamify, placement, projects, quizflow, requestlist, session, settings, store
from . import constants as C
from .errors import EttaError

NEXT_REVIEW_TITLES_SHOWN = 5          # concepts named in the status payload's next_review_due
LEARNER_KEYS = settings.LEARNER_SETTINGS               # the learner fields the status payload shows


def payload(home, state, cur, today, now):
    """What the tutor reads at the start of every sitting, and again at its end (`done_today`).

    The reply is printed in the order the keys are added here: the part every status has,
    then each optional part, present only when it has something to say.
    """
    learner = state.get("learner") or {}
    first_run = not (state.get("onboarding") or {}).get("complete")
    pending = quizflow.status(home, state, now)
    # A stray copy of a quiz that is already recorded is shown, to be cleared, but it is not
    # something to pick up again.
    resume = None if first_run else session.resume(
        state, cur, today, pending=None if pending.get("already_recorded") else pending)
    if "questions" in pending:
        pending["n"] = len(pending.pop("questions"))   # `quiz status` returns the questions themselves
    out = {
        "home": home,
        "first_run": first_run,
        "learner": {key: learner.get(key) for key in LEARNER_KEYS},
        "today": today.isoformat(),
        "settings": {key: value for key, value in (state.get("settings") or {}).items()
                     if key not in settings.RETIRED_SETTINGS},
        "gamification": gamify.summary(state, today),
        "session": session.build(state, cur, today),
        "resume": resume,
        "pending_quiz": pending if pending["pending"] else None,
        "projects_available": [{"id": item["id"], "title": item["title"]}
                               for item in projects.available(state, cur, today)],
    }
    if pending.get("saved"):
        # An expired quiz is not one to pick up, but the answers saved for it are lost: said.
        out["expired_quiz"] = {key: value for key, value in pending.items() if key not in ("pending", "expired")}
        out["expired_quiz"]["quiz_id"] = pending["expired"]
    out.update(_learner_notes(learner))
    if not first_run:
        out["standing"] = standing(state, cur, today)
        out["milestone"] = session.milestone(state, cur, today)
    if first_quiz(state):
        out["first_quiz"] = True
    out.update(_review_outlook(state, cur, today))
    requests = requestlist.entries(state, cur, today)
    if requests:
        out["requests"] = requests
    done = done_today(home, state, cur, today)
    if done:
        out["done_today"] = done
    out.update(_recovery_notes(state))
    return out


def _learner_notes(learner):
    """The status payload's "notes" (the first C.NOTES_IN_STATUS, as text and date) and
    "preferences" (every one, as text). Each key is left out when there is nothing to show."""
    out = {}
    notes = [item for item in learner.get("notes") or [] if isinstance(item, dict)]
    if notes:
        out["notes"] = [{"text": item.get("text"), "date": item.get("date")}
                        for item in notes[:C.NOTES_IN_STATUS]]
    preferences = [item.get("text") for item in learner.get("preferences") or [] if isinstance(item, dict)]
    if preferences:
        out["preferences"] = preferences
    return out


def _review_outlook(state, cur, today):
    """The status payload's view of the review schedule, from the concepts quizzed at least once.

    "next_review": the first day after today with a review due, with the titles due then
    ("next_review_due", the first NEXT_REVIEW_TITLES_SHOWN in course order, and
    "next_review_due_more" for the rest); "due_now": how many reviews wait today. Each key
    is left out when there is nothing to show.
    """
    out = {}
    rows = {cid: row for cid, row in (state.get("concepts") or {}).items()
            if cur.has(cid) and isinstance(row, dict) and row.get("attempts") and row.get("due")}
    later = [str(row["due"]) for row in rows.values() if str(row["due"]) > today.isoformat()]
    if later:
        out["next_review"] = min(later)     # the first day after today with a review due
        due_then = sorted((cid for cid, row in rows.items() if str(row["due"]) == out["next_review"]),
                          key=cur.position)
        out["next_review_due"] = [cur.meta(cid)["title"] for cid in due_then[:NEXT_REVIEW_TITLES_SHOWN]]
        if len(due_then) > NEXT_REVIEW_TITLES_SHOWN:
            out["next_review_due_more"] = len(due_then) - NEXT_REVIEW_TITLES_SHOWN
    waiting = sum(1 for row in rows.values() if str(row["due"]) <= today.isoformat())
    if waiting:
        out["due_now"] = waiting            # reviews due today or earlier, not yet taken
    return out


def _recovery_notes(state):
    """What loading the state had to repair, for the status payload: each key only when set."""
    out = {}
    if state.get("_recovered_from"):
        out["recovered_from"] = state["_recovered_from"]
    if state.get("_log_gap"):
        out["log_gap"] = state["_log_gap"]     # changes the history holds but could not be applied
    if state.get("_log_missing"):
        # Rebuilt from a history with a hole in it: this many changes are in no copy read here.
        out["log_missing"] = state["_log_missing"]
    return out


def first_quiz(state):
    """True before the learner's first quiz of any kind: no concept quizzed, no test-out on
    record and no placement quiz taken (a skipped placement, or none yet, does not count).
    The tutor explains how to type math answers once, before that quiz."""
    if placement.placed(state):
        return False
    for row in (state.get("concepts") or {}).values():
        if not isinstance(row, dict):
            continue
        if row.get("attempts") or row.get("last_testout") or row.get("testouts"):
            return False
        if row.get("seeded_by") and row.get("seeded_by") != "placement":
            return False   # placed by a test-out that passed
    return True


def done_today(home, state, cur, today):
    """What the learner did on their local today, for the end of a sitting, or None.

    {"quizzes": [{"title", "kind", "score"}] in the order taken; "concepts": each concept a
    quiz touched today, with its mastery (a percentage) at the start of the day and now;
    "completed": concepts completed today; "lessons": lessons finished today; "xp": XP
    earned today; "badges": badges earned today}. Empty parts are left out.
    """
    day = today.isoformat()
    quizzes, start = [], {}
    for quiz_id in store.quiz_ids_on(home, today):
        try:
            record = store.load_quiz_record(home, quiz_id)
        except EttaError:
            continue     # listed but unreadable: a sandbox copy without that record
        taken = {"title": record.get("title"), "kind": record.get("kind")}
        score = record.get("score") if isinstance(record.get("score"), dict) else {}
        if isinstance(score.get("correct"), int) and isinstance(score.get("total"), int):
            taken["score"] = "%d of %d right" % (score["correct"], score["total"])
        quizzes.append(taken)
        parts = record.get("per_concept")
        if not isinstance(parts, dict):
            parts = {record["concept"]: record} if record.get("concept") else {}
        for cid, part in parts.items():
            before = part.get("before") if isinstance(part, dict) else None
            if cur.has(cid) and isinstance(before, dict) and cid not in start:
                start[cid] = before.get("mastery")    # the first quiz today shows the start of the day
    rows = state.get("concepts") or {}
    concepts = []
    for cid in sorted(start, key=cur.position):
        row = rows.get(cid) if isinstance(rows.get(cid), dict) else {}
        concepts.append({"title": cur.meta(cid)["title"],
                         "mastery_start": dashboard.mastery_percent(start[cid]),
                         "mastery_now": dashboard.mastery_percent(row.get("mastery"))})

    def titles_where(field):
        """Titles, in course order, of the concepts whose row carries today's date in `field`."""
        found = [cid for cid, row in rows.items()
                 if cur.has(cid) and isinstance(row, dict) and str(row.get(field) or "")[:10] == day]
        return [cur.meta(cid)["title"] for cid in sorted(found, key=cur.position)]

    out = {"quizzes": quizzes, "concepts": concepts, "completed": titles_where("completed_on"),
           "lessons": titles_where("lesson_done"), "xp": gamify.xp_on(state, today),
           "badges": [badge["name"] for badge in gamify.badges(state) if badge.get("earned") == day]}
    out = {key: value for key, value in out.items() if value}
    return out or None


def standing(state, cur, today):
    """Completed and "placed, not yet checked" counts, overall and per subject (SPEC-2 3.6).

    `completed` includes the placed concepts; `placed` is how many of them no quiz
    has checked yet. Subjects with nothing completed are left out of `by_subject`.
    """
    statuses = session.statuses(state, cur, today)
    out = {"completed": 0, "placed": 0, "total": 0, "by_subject": []}
    per = {}
    for cid, info in statuses.items():
        tally = per.setdefault(cur.domain(cid), [0, 0, 0])
        tally[2] += 1
        out["total"] += 1
        if info["status"] == "completed":
            tally[0] += 1
            out["completed"] += 1
            if info["unverified"]:
                tally[1] += 1
                out["placed"] += 1
    for entry in cur.domains():
        completed, placed, total = per.get(entry["domain"], (0, 0, 0))
        if completed:
            out["by_subject"].append({"domain": entry["domain"], "completed": completed,
                                      "placed": placed, "total": total})
    return out


def mistakes(state, cur, only=None):
    """Every kept mistake, newest first: {"mistakes": [...], "total"}. Each entry gives its
    date, concept, pattern, how often it happened and the tutor's note. A mistake with no
    pattern named shows its question, the answer given and the right answer instead, so it
    still reads as a mistake. `only`: one concept's mistakes."""
    found = []
    for cid, row in (state.get("concepts") or {}).items():
        if not cur.has(cid) or not isinstance(row, dict) or (only and cid != only):
            continue
        for mistake in row.get("mistakes") or []:
            if not isinstance(mistake, dict):
                continue
            count = mistake.get("count")
            entry = {"date": mistake.get("date"), "concept": cur.meta(cid)["title"], "id": cid,
                     "pattern": mistake.get("pattern"),
                     "count": count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1}
            if not entry["pattern"]:
                entry.update({key: mistake.get(key) for key in ("q", "a", "correct")})
            if mistake.get("note"):
                entry["note"] = mistake["note"]
            found.append(entry)
    found.sort(key=lambda entry: cur.position(entry["id"]))
    found.sort(key=lambda entry: str(entry["date"] or ""), reverse=True)
    return {"mistakes": found, "total": sum(entry["count"] for entry in found)}
