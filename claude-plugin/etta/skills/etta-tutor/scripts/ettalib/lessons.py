"""Lesson bookkeeping and the tutor's notes about the learner.

The tutor (Claude) teaches in chat; these functions record what happened:
  start     the learner began a lesson on a concept (a lesson the learner asked for
            with `next` is then taken off the list of requests)
  done      the lesson finished: lesson XP (once per concept, and never for a
            concept already completed: "teach me again" earns nothing), the
            day streak, badges, how much re-explaining it took, and optionally
            a notes file the learner can keep (lessons/<domain>/<id>-<title>.md),
            which the concept's row and the event then name ("notes"), so that an
            export can say when the page is not in the folder (transfer.record_check)
  rewrite_notes  a finished lesson's page was replaced with a corrected one: the page,
            and one "lesson_notes" event that names it and records no lesson
  add_note  one short observation about the learner, kept for later briefs, or
            (preference=True) a preference the learner stated, kept apart so
            that teaching notes never push it out

Each function changes the state and saves it with one store.commit.

This module owns the record of lessons (`lesson_started`, `lesson_done`, `explain` and
`notes` on a concept's row), the notes file a lesson may leave, and the learner's notes and
preferences. It does not decide whether a concept is locked or completed (it asks
session) nor how much XP, which streak or which badges follow (it asks gamify).

What a reviewer should hold this module to:
  - a lesson on a locked concept is refused (E_LOCKED) before anything is changed;
  - lesson XP is granted once per concept, and never for a lesson on a concept already
    quizzed and completed;
  - in `done` the order is: the row, the XP, the streak and the badges in memory, then
    the notes file, then the one commit. The notes file comes before the commit on
    purpose: if the save fails, a stray notes file is harmless;
  - `rewrite_notes` keeps that order, and its event gives no credit of any kind: of the
    record's own fields it can change only the row's `notes`;
  - a note or preference over its limit is refused, never cut, and saying the same
    thing again moves it to the top instead of repeating it.

Reading order: `start`, `done` (with `_record_explaining`, `_write_notes` and
`_notes_header`), `rewrite_notes`, then `add_note`.
"""

import hashlib
import os

from . import clock
from . import constants as C
from . import gamify, requestlist, session, store
from .errors import EttaError

# The field of a concept's row that names the notes page a lesson saved, relative to the home,
# or holds "" for a lesson finished without a page. From 1.16; a lesson finished before has none.
NOTES_FIELD = "notes"

# Bounds on what `lesson done` records about re-explaining (words, not engine numbers).
EXPLAIN_RUNGS_MAX = 9          # more rungs than any explain ladder has
STRATEGY_MAX_CHARS = 40        # "analogy", "worked example", ...
ELLIPSIS = "\u2026"             # the single character "..."


def start(home, state, cur, cid, now):
    """Mark a lesson as begun. Refused (E_LOCKED) while the concept is locked.

    The result carries "first_lesson": true while no concept has a finished lesson
    (placement, test-outs and checks finish none), so the tutor knows to explain how a
    lesson runs. A request for this lesson (`next`) is met, so it leaves the list.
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
    """Mark a lesson as finished.

    `rungs` is how many re-explanations the learner needed and `worked` the
    strategy that finally landed ("analogy", "scaffold", ...); they are stored
    only when rungs > 0. `notes_text` is the tutor's lesson summary: it is
    written to a notes file under a small header.
    A lesson on a concept already quizzed and completed is a re-teach ("teach
    me again"): it is recorded, but earns no lesson XP; "again" is true.
    Returns {"concept", "xp", "notes_path", "dirty"}, plus "again", "level"
    when the XP reached a new level, and "badges" newly earned. When a notes file
    is written, the concept's row names it ("notes") and so does the event's payload.
    A lesson finished for the first time without one is recorded as having no page
    ("notes" is ""), so that an export never has to wonder whether one is missing.

    The event's "notes" is there every time: the page this command wrote, or "" when it
    wrote none (a lesson taught again without notes; the row then goes on naming the page
    the lesson has). An event written by 1.15.0 has no "notes", also when it wrote a page,
    so only the "" says that none was written: the replay of a sitting goes by it
    (replay._mark_describing).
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

    # etta.py refuses a number outside this range. Holding it here is for the replay of another
    # device's history, which hands in what that history holds and must not fail on it.
    rungs = max(0, min(EXPLAIN_RUNGS_MAX, int(rungs or 0)))
    strategy = clip(" ".join(str(worked or "").lower().split()), STRATEGY_MAX_CHARS)
    _record_explaining(row, rungs, strategy)
    page = _notes_place(meta, cid) if _has_text(notes_text) else None
    if page:
        row[NOTES_FIELD] = page         # the record names the page this lesson saves (below)
    elif first_time and NOTES_FIELD not in row:
        row[NOTES_FIELD] = ""           # and says when a lesson has none
    store.set_row(state, cid, row)

    level_before = gamify.level(_xp_total(state))["level"]
    grant = None
    if not again:
        grant = gamify.award_once_concept(state, cid, "l", C.LESSON_XP, "lesson:" + cid, today)
    earned = [grant] if grant else []
    gamify.touch_streak(state, today)
    badges = gamify.check_badges(state, cur, today, event={"type": "lesson", "concept": cid})

    # The notes file goes first: if the save below fails, a stray notes file is harmless.
    notes_path = _write_notes(home, cur, meta, cid, today_text, notes_text)

    payload = {"concept": cid, "rungs": rungs, "worked": strategy or None,
               "xp": sum(item["amount"] for item in earned)}
    if again:
        payload["again"] = True
    if badges:
        payload["badges"] = [badge["id"] for badge in badges]
    payload["notes"] = notes_path or ""         # "": this lesson wrote no page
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
    """Put on the row how much re-explaining the lesson took and the strategy that landed.
    Nothing is recorded for a lesson that needed none (rungs 0)."""
    if rungs > 0:
        explain = dict(row.get("explain") or {})   # keeps an earlier "worked" if none is given now
        explain["rungs"] = rungs
        if strategy:
            explain["worked"] = strategy
        row["explain"] = explain


_AS_FOUND = object()       # rewrite_notes: the page's bytes before are read from the folder


def rewrite_notes(home, state, cur, cid, now, notes_text, was=_AS_FOUND):
    """Replace the saved notes page of a finished lesson with a corrected one, and record
    that it was replaced. The page keeps the day of the lesson in its header, under it a
    line with the day it was corrected. It records no lesson: no mastery, schedule, streak,
    XP or badge changes (`lesson done` is for a lesson actually taught). Refused (E_USAGE)
    when the concept has no finished lesson, or the page has no text.

    The correction is saved as one event, "lesson_notes", so that a folder linked to a
    shared record saves the page at once and another device learns of it. Its payload:

      {"concept": the concept's id,
       "notes": the page, relative to the home,
       "was": the SHA-256 (hex) of the page's bytes before, or null when there was no page,
       "now": the SHA-256 (hex) of the page's bytes as written}

    "was" equals "now" when the same correction is sent again, as after a save that
    stopped once the page was written. The concept's row names the page ("notes"), as
    after `lesson done`; that is the only field of the record's own this can change, and
    only for a lesson that had no page or was finished before the record named its page.
    The page is written first, as `lesson done` writes it: if the save then fails, the
    page is the corrected one and no event says so, and the command sent again saves it.
    `was` is given only by the replay of a sitting (replay._Replay._do_lesson_notes), which
    notes the page's digest before it first runs this: run again after such a stop, its event
    still names the page the correction replaced, and not its own first pass.
    Returns {"concept", "notes_path", "lesson_done", "dirty"}.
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
    """The SHA-256 (hex) of the bytes of the file at `rel` in the home, or None when no file
    is there or it cannot be read."""
    try:
        with open(os.path.join(home, *rel.split("/")), "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def _write_notes(home, cur, meta, cid, today_text, notes_text, corrected=None):
    """Write the lesson's notes file under its header and return its path; None, and no
    file, when the tutor gave no notes. `corrected`: the day a page is corrected
    (rewrite_notes); `today_text` is then the day of the lesson."""
    if not _has_text(notes_text):
        return None
    said = "*Corrected %s.*\n\n" % corrected if corrected else ""
    text = _notes_header(cur, cid, today_text) + said + notes_text.strip() + "\n"
    return store.write_text(home, _notes_place(meta, cid), text)


def _has_text(notes_text):
    """Whether the tutor gave notes to save: text that is more than blank space."""
    return bool(notes_text and notes_text.strip())


def _notes_place(meta, cid):
    """Where a concept's notes page is kept, relative to the home."""
    return "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))


def add_note(home, state, text, now, preference=False):
    """Keep one observation about the learner (newest first, NOTES_KEPT at most).

    With `preference`, the text is something the learner asked for ("no more than three
    questions at a time"): it is kept in learner["preferences"] (newest first,
    PREFERENCES_KEPT at most), apart from the teaching notes, so that a run of notes
    never pushes it out. Text longer than the limit (NOTE_MAX_CHARS, or
    PREFERENCE_MAX_CHARS for a preference) is refused, never cut: a cut note can lose
    the date or the next step it was written to keep.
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
        out["dropped"] = [item.get("text") for item in dropped]   # the oldest, now forgotten
    return out


def _refuse_if_long(text, limit, what, fix):
    """Raise E_NOTE_TOO_LONG when the text is over `limit` characters (`what` names it in the
    message: "note" or "preference")."""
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
    """The learner's total XP (0 before any is earned)."""
    return (state.get("xp") or {}).get("total") or 0


def _refuse_if_locked(state, cur, meta, today):
    """Raise E_LOCKED when the concept is locked, naming the prerequisites the learner does
    not hold and whether a test-out is on offer instead."""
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
