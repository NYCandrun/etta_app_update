"""Lesson bookkeeping and the tutor's notes about the learner.

The tutor (Claude) teaches in chat; these functions record what happened:
  start     the learner began a lesson on a concept
  done      the lesson finished: lesson XP (once per concept, and never for a
            concept already completed: "teach me again" earns nothing), the
            day streak, badges, how much re-explaining it took, and optionally
            a notes file the learner can keep (lessons/<domain>/<id>-<title>.md)
  add_note  one short observation about the learner, kept for later briefs

Each function changes the state and saves it with one store.commit.
"""

from . import clock
from . import constants as C
from . import gamify, session, store
from .errors import EttaError

# Bounds on what `lesson done` records about re-explaining (words, not engine numbers).
EXPLAIN_RUNGS_MAX = 9          # more rungs than any explain ladder has
STRATEGY_MAX_CHARS = 40        # "analogy", "worked example", ...
ELLIPSIS = "\u2026"             # the single character "..."


def start(home, state, cur, cid, now):
    """Mark a lesson as begun. Refused (E_LOCKED) while the concept is locked."""
    today = clock.today(state.get("settings"), now)
    meta = cur.meta(cid)
    _refuse_if_locked(state, cur, meta, today)
    row = store.row(state, cid)
    if not row.get("lesson_started"):
        row["lesson_started"] = today.isoformat()
        store.set_row(state, cid, row)
    saved = store.commit(home, state, "lesson_start", {"concept": cid}, now)
    return {"concept": {"id": cid, "title": meta["title"]}, "dirty": saved["dirty"]}


def done(home, state, cur, cid, now, rungs=0, worked=None, notes_text=None):
    """Mark a lesson as finished.

    `rungs` is how many re-explanations the learner needed and `worked` the
    strategy that finally landed ("analogy", "scaffold", ...); they are stored
    only when rungs > 0. `notes_text` is the tutor's lesson summary: it is
    written to a notes file under a small header.
    A lesson on a concept already quizzed and completed is a re-teach ("teach
    me again"): it is recorded, but earns no lesson XP; "again" is true.
    Returns {"concept", "xp", "notes_path", "dirty"}, plus "again", "level"
    when the XP reached a new level, and "badges" newly earned.
    """
    today = clock.today(state.get("settings"), now)
    today_text = today.isoformat()
    meta = cur.meta(cid)
    profile = (state.get("settings") or {}).get("engine_profile")
    row = store.row(state, cid)
    again = (row["attempts"] > 0
             and session.status(state, cur, cid, today, profile)["status"] == "completed")
    if not row.get("lesson_started"):
        # Finishing a lesson that was never started is fine, but not on a locked concept.
        _refuse_if_locked(state, cur, meta, today)
        row["lesson_started"] = today_text
    row["lesson_done"] = today_text

    rungs = max(0, min(EXPLAIN_RUNGS_MAX, int(rungs or 0)))
    strategy = clip(" ".join(str(worked or "").lower().split()), STRATEGY_MAX_CHARS)
    if rungs > 0:
        explain = dict(row.get("explain") or {})   # keeps an earlier "worked" if none is given now
        explain["rungs"] = rungs
        if strategy:
            explain["worked"] = strategy
        row["explain"] = explain
    store.set_row(state, cid, row)

    level_before = gamify.level(_xp_total(state))["level"]
    grant = None
    if not again:
        grant = gamify.award_once_concept(state, cid, "l", C.LESSON_XP, "lesson:" + cid, today)
    earned = [grant] if grant else []
    gamify.touch_streak(state, today)
    badges = gamify.check_badges(state, cur, today, profile, event={"type": "lesson", "concept": cid})

    # The notes file goes first: if the save below fails, a stray notes file is harmless.
    notes_path = None
    if notes_text and notes_text.strip():
        relpath = "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))
        text = _notes_header(cur, cid, today_text) + notes_text.strip() + "\n"
        notes_path = store.write_text(home, relpath, text)

    payload = {"concept": cid, "rungs": rungs, "worked": strategy or None,
               "xp": sum(item["amount"] for item in earned)}
    if again:
        payload["again"] = True
    if badges:
        payload["badges"] = [badge["id"] for badge in badges]
    saved = store.commit(home, state, "lesson_done", payload, now)

    out = {"concept": {"id": cid, "title": meta["title"]},
           "xp": earned,
           "notes_path": notes_path,
           "dirty": saved["dirty"] + ([notes_path] if notes_path else [])}
    if again:
        out["again"] = True
    level_now = gamify.level(_xp_total(state))
    if level_now["level"] != level_before:
        out["level"] = level_now
    if badges:
        out["badges"] = badges
    return out


def add_note(home, state, text, now):
    """Keep one observation about the learner (newest first, NOTES_KEPT at most)."""
    text = clip(" ".join(str(text or "").split()), C.NOTE_MAX_CHARS)
    if not text:
        raise EttaError("E_EMPTY_NOTE", "The note has no text.",
                        "Put one plain sentence about the learner in the file and run note again.")
    today_text = clock.today(state.get("settings"), now).isoformat()
    learner = state.setdefault("learner", {})
    # Saying the same thing again moves the note to the top instead of repeating it.
    kept = [note for note in learner.get("notes") or [] if note.get("text") != text]
    note = {"date": today_text, "text": text}
    learner["notes"] = ([note] + kept)[:C.NOTES_KEPT]
    saved = store.commit(home, state, "note", {"text": text}, now)
    return {"note": note, "notes": len(learner["notes"]), "dirty": saved["dirty"]}


def clip(text, limit):
    """`text` cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + ELLIPSIS


def _xp_total(state):
    return (state.get("xp") or {}).get("total") or 0


def _refuse_if_locked(state, cur, meta, today):
    info = session.status(state, cur, meta["id"], today)
    if info["status"] != "locked":
        return
    needs = ", ".join(cur.meta(pid)["title"] for pid in info["blocked_by"])
    raise EttaError(
        "E_LOCKED",
        "%s is locked: the learner does not yet hold %s." % (meta["title"], needs),
        "Teach or review the prerequisite first (session shows what is next), "
        "or offer a test-out quiz: quiz new %s --kind testout." % meta["id"])


def _notes_header(cur, cid, today_text):
    """Title, where the concept sits, the date and its learning objectives."""
    concept = cur.concept(cid)
    domain_title = concept["domain"]
    for entry in cur.domains():
        if entry["domain"] == concept["domain"]:
            domain_title = entry["display_name"]
    lines = ["# " + concept["title"], "",
             "%s \u00b7 %s \u00b7 %s \u00b7 %s" % (domain_title, concept["module_title"], cid, today_text),
             "", "**You will be able to:**"]
    lines.extend("- " + objective for objective in concept["learning_objectives"])
    lines.extend(["", "---", "", ""])
    return "\n".join(lines)
