"""Lesson bookkeeping and the tutor's notes about the learner.

The tutor (Claude) teaches in chat; these functions record what happened. Each changes the state and saves
it with one store.commit. This module owns the record of lessons (`lesson_started`, `lesson_done`,
`explain` and `notes` on a concept's row), the notes page a lesson may leave
(lessons/<domain>/<id>-<title>.md), and the learner's notes and preferences. Whether a concept is locked
or completed is session's to say; how much XP, which streak and which badges follow is gamify's.

What must always hold:
  - a lesson on a locked concept is refused (E_LOCKED) before anything is changed;
  - lesson XP is granted once per concept, and never for one already quizzed and completed;
  - the notes page is written before the commit: if the save then fails, a stray page is
    harmless, while a record naming a page that was never written would not be;
  - a note or preference over its limit is refused, never cut.
"""

import hashlib
import os

from . import clock
from . import constants as C
from . import gamify, requestlist, session, store
from .errors import EttaError

# The field of a concept's row that names the notes page a lesson saved, relative to the home, or holds ""
# for a lesson finished without a page. A lesson finished under 1.15 has no such field.
NOTES_FIELD = "notes"

EXPLAIN_RUNGS_MAX = 9          # more rungs than any explain ladder has
STRATEGY_MAX_CHARS = 40        # "analogy", "worked example", ...
ELLIPSIS = "\u2026"


def start(home, state, cur, cid, now):
    """Mark a lesson as begun. Refused (E_LOCKED) while the concept is locked.

    The result carries "first_lesson": true while no concept has a finished lesson, so the tutor knows to
    explain how a lesson runs. A request for this lesson (`next`) is met, so it leaves the list.
    """
    today = clock.today(state.get("settings"), now)
    meta = cur.meta(cid)
    _refuse_if_locked(state, cur, meta, today)
    first = not any(isinstance(row, dict) and row.get("lesson_done")
                    for row in (state.get("concepts") or {}).values())
    row = store.row(state, cid)
    if not row.get("lesson_started"):
        row["lesson_started"] = today.isoformat()
        store.set_row(state, cid, row)
    requestlist.drop(state, cid, "lesson")
    saved = store.commit(home, state, "lesson_start", {"concept": cid}, now)
    out = {"concept": {"id": cid, "title": meta["title"]}, "dirty": saved["dirty"]}
    if first:
        out["first_lesson"] = True
    return out


def done(home, state, cur, cid, now, rungs=0, worked=None, notes_text=None):
    """Mark a lesson as finished: lesson XP, the day streak, badges, and the notes page when there is one.

    `rungs` is how many re-explanations the learner needed and `worked` the strategy that finally landed
    ("analogy", "scaffold", ...), stored only when rungs > 0. `notes_text` is the tutor's lesson summary,
    written to the notes page under a small header.

    A lesson on a concept already quizzed and completed ("teach me again") is recorded but earns no lesson
    XP; "again" is true. Returns {"concept", "xp", "notes_path", "dirty"}, plus "again", "level" when the
    XP reached a new level, and "badges" newly earned.

    The row's "notes" names the concept's page, or is "" when its lesson left none, so that an export can
    say when a page is missing (transfer.record_check). The event's "notes" is there every time: the page
    this command wrote, or "" when it wrote none (a lesson taught again without notes; the row then goes
    on naming the page it has). An event written by 1.15 has no "notes", also when it wrote a page, so
    only the "" says that none was written: the replay of a sitting goes by it (replay._mark_describing).
    """
    today = clock.today(state.get("settings"), now)
    today_text = today.isoformat()
    meta = cur.meta(cid)
    row = store.row(state, cid)
    again = (row["attempts"] > 0
             and session.status(state, cur, cid, today)["status"] == "completed")
    if not row.get("lesson_started"):
        # Finishing a lesson that was never started is fine, but not on a locked concept.
        _refuse_if_locked(state, cur, meta, today)
        row["lesson_started"] = today_text
    first_time = not row.get("lesson_done")
    row["lesson_done"] = today_text

    # The command line refuses a number outside this range. Holding it here is for the replay of another
    # device's history, which hands in what that history holds and must not fail on it.
    rungs = max(0, min(EXPLAIN_RUNGS_MAX, int(rungs or 0)))
    strategy = clip(" ".join(str(worked or "").lower().split()), STRATEGY_MAX_CHARS)
    _record_explaining(row, rungs, strategy)
    page = _notes_place(meta, cid) if _has_text(notes_text) else None
    if page:
        row[NOTES_FIELD] = page
    elif first_time and NOTES_FIELD not in row:
        row[NOTES_FIELD] = ""
    store.set_row(state, cid, row)

    level_before = gamify.level(_xp_total(state))["level"]
    grant = None
    if not again:
        grant = gamify.award_once_concept(state, cid, "l", C.LESSON_XP, "lesson:" + cid, today)
    earned = [grant] if grant else []
    gamify.touch_streak(state, today)
    badges = gamify.check_badges(state, cur, today, event={"type": "lesson", "concept": cid})

    # Before the commit: if the save fails, a stray notes page is harmless.
    notes_path = _write_notes(home, cur, meta, cid, today_text, notes_text)

    payload = {"concept": cid, "rungs": rungs, "worked": strategy or None,
               "xp": sum(item["amount"] for item in earned)}
    if again:
        payload["again"] = True
    if badges:
        payload["badges"] = [badge["id"] for badge in badges]
    payload["notes"] = notes_path or ""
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


def _record_explaining(row, rungs, strategy):
    if rungs > 0:
        explain = dict(row.get("explain") or {})   # keeps an earlier "worked" if none is given now
        explain["rungs"] = rungs
        if strategy:
            explain["worked"] = strategy
        row["explain"] = explain


_AS_FOUND = object()       # rewrite_notes: take the digest of the page now in the folder


def rewrite_notes(home, state, cur, cid, now, notes_text, was=_AS_FOUND):
    """Replace the saved notes page of a finished lesson with a corrected one, and record that it was
    replaced. The page keeps the day of the lesson in its header, under it a line with the day it was
    corrected. It gives no credit of any kind: no mastery, schedule, streak, XP or badge changes. Refused
    (E_USAGE) when the concept has no finished lesson, or the page has no text. Returns {"concept",
    "notes_path", "lesson_done", "dirty"}.

    The correction is saved as one "lesson_notes" event, so that a folder linked to a shared record saves
    the page at once and another device learns of it. Its payload:

      {"concept": the concept's id,
       "notes": the page, relative to the home,
       "was": the SHA-256 (hex) of the page's bytes before, or null when there was no page,
       "now": the SHA-256 (hex) of the page's bytes as written}

    The page is written first, as `done` writes it: if the save then fails, the page is the corrected one
    and no event says so, and the command sent again saves it ("was" then equals "now").

    `was` is given only by the replay of a sitting (replay._Replay._do_lesson_notes), which takes the
    page's digest before it first runs this: run again after such a stop, its event still names the page
    the correction replaced, and not its own first pass.
    """
    meta = cur.meta(cid)
    taught = store.row(state, cid).get("lesson_done")
    if not taught:
        raise EttaError("E_USAGE", "%s has no finished lesson, so it has no page to correct." % meta["title"],
                        "Finish the lesson first: lesson done %s --notes-file <page.md>." % cid)
    if not (notes_text and notes_text.strip()):
        raise EttaError("E_USAGE", "The notes file has no text.",
                        "Write the whole corrected page to a file and pass it: lesson notes %s --notes-file "
                        "<page.md>." % cid)
    corrected = clock.today(state.get("settings"), now).isoformat()
    row = store.row(state, cid)
    row[NOTES_FIELD] = _notes_place(meta, cid)
    store.set_row(state, cid, row)
    if was is _AS_FOUND:
        was = _page_digest(home, _notes_place(meta, cid))
    path = _write_notes(home, cur, meta, cid, str(taught)[:10], notes_text, corrected=corrected)
    saved = store.commit(home, state, "lesson_notes",
                         {"concept": cid, "notes": path, "was": was, "now": _page_digest(home, path)}, now)
    return {"concept": {"id": cid, "title": meta["title"]}, "notes_path": path,
            "lesson_done": str(taught)[:10], "dirty": saved["dirty"] + [path]}


def _page_digest(home, rel):
    """The SHA-256 (hex) of the file at `rel` in the home, or None when it is not there or cannot be
    read."""
    try:
        with open(os.path.join(home, *rel.split("/")), "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def _write_notes(home, cur, meta, cid, today_text, notes_text, corrected=None):
    """Write the lesson's notes page under its header and return its path; None, and no file, when the
    tutor gave no notes. `corrected`: the day a page is corrected; `today_text` is then the day of the
    lesson."""
    if not _has_text(notes_text):
        return None
    said = "*Corrected %s.*\n\n" % corrected if corrected else ""
    text = _notes_header(cur, cid, today_text) + said + notes_text.strip() + "\n"
    return store.write_text(home, _notes_place(meta, cid), text)


def _has_text(notes_text):
    return bool(notes_text and notes_text.strip())


def _notes_place(meta, cid):
    return "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))


def add_note(home, state, text, now, preference=False):
    """Keep one observation about the learner (newest first, NOTES_KEPT at most).

    With `preference`, the text is something the learner asked for ("no more than three questions at a
    time"): it is kept in learner["preferences"] (PREFERENCES_KEPT at most), apart from the teaching
    notes, so that a run of notes never pushes it out; the reply's "dropped" names preferences the new one
    pushed out. Text longer than the limit (NOTE_MAX_CHARS, PREFERENCE_MAX_CHARS) is refused
    (E_NOTE_TOO_LONG), never cut: a cut note can lose the date or the next step it was written to keep.
    """
    text = " ".join(str(text or "").split())
    if not text:
        raise EttaError("E_EMPTY_NOTE", "The note has no text.",
                        "Put one plain sentence about the learner in the file and run note again.")
    if preference:
        _refuse_if_long(text, C.PREFERENCE_MAX_CHARS, "preference",
                        "Shorten it to what the learner asked for, in their own words where you can, "
                        "then run note --preference again.")
        key, kept_at_most, event = "preferences", C.PREFERENCES_KEPT, "preference"
    else:
        _refuse_if_long(text, C.NOTE_MAX_CHARS, "note",
                        "Shorten it, with any date or agreed next step first, or split it into two "
                        "notes, then run note again.")
        key, kept_at_most, event = "notes", C.NOTES_KEPT, "note"
    today_text = clock.today(state.get("settings"), now).isoformat()
    learner = state.setdefault("learner", {})
    # Saying the same thing again moves it to the top instead of repeating it.
    earlier = [item for item in learner.get(key) or [] if isinstance(item, dict)]
    kept = [item for item in earlier if item.get("text") != text]
    entry = {"date": today_text, "text": text}
    learner[key] = ([entry] + kept)[:kept_at_most]
    dropped = ([entry] + kept)[kept_at_most:]
    saved = store.commit(home, state, event, {"text": text}, now)
    out = {event: entry, key: len(learner[key]), "dirty": saved["dirty"]}
    if preference and dropped:
        out["dropped"] = [item.get("text") for item in dropped]
    return out


def _refuse_if_long(text, limit, what, fix):
    if len(text) > limit:
        raise EttaError("E_NOTE_TOO_LONG",
                        "The %s is %d characters; at most %d are kept. Nothing was saved."
                        % (what, len(text), limit), fix)


def clip(text, limit):
    """`text` cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + ELLIPSIS


def _xp_total(state):
    return (state.get("xp") or {}).get("total") or 0


def _refuse_if_locked(state, cur, meta, today):
    """Raise E_LOCKED when the concept is locked, naming the prerequisites the learner does not hold
    and whether a test-out is on offer instead."""
    info = session.status(state, cur, meta["id"], today)
    if info["status"] != "locked":
        return
    needs = ", ".join(cur.meta(pid)["title"] for pid in info["blocked_by"])
    raise EttaError(
        "E_LOCKED",
        "%s is locked: the learner does not yet hold %s." % (meta["title"], needs),
        "Teach or review the prerequisite first (session shows what is next)"
        + session.testout_offer(state, cur, meta["id"], today))


def _notes_header(cur, cid, today_text):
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
