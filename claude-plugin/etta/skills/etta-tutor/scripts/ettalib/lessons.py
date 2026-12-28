"""Lesson bookkeeping and the tutor's notes about the learner.

The tutor teaches in chat; these functions record what happened.
"""

import hashlib
import os

from . import clock
from . import constants as C
from . import gamify, requestlist, session, store
from .errors import EttaError

# In a concept's row: the lesson's notes page, relative to the home, or "" for a lesson that left none. An old
# row may lack the field.
NOTES_FIELD = "notes"

EXPLAIN_RUNGS_MAX = 9          # more rungs than any explain ladder has
STRATEGY_MAX_CHARS = 40
ELLIPSIS = "\u2026"


def start(home, state, cur, cid, now, skip_prerequisites=False):
    """Mark a lesson as begun. `skip_prerequisites` allows a locked concept, because the learner asked for it. One
    the learner chose to jump to earlier (session._View.wanted_now) is not locked and does not need it."""
    today = clock.today(state.get("settings"), now)
    meta = cur.meta(cid)
    if not skip_prerequisites:
        _refuse_if_locked(state, cur, meta, today)
    skipped = session.skipped(state, cur, cid, today)
    first = not any(isinstance(row, dict) and row.get("lesson_done")
                    for row in (state.get("concepts") or {}).values())
    row = store.row(state, cid)
    if not row.get("lesson_started"):
        row["lesson_started"] = today.isoformat()
        store.set_row(state, cid, row)
    requestlist.drop(state, cid, "lesson")
    payload = {"concept": cid}
    if skipped:
        payload["skipped_prerequisites"] = skipped
    saved = store.commit(home, state, "lesson_start", payload, now)
    out = {"concept": {"id": cid, "title": meta["title"]}, "dirty": saved["dirty"]}
    if skipped:
        out["skipped_prerequisites"] = [{"id": pid, "title": cur.meta(pid)["title"]} for pid in skipped]
    if first:
        out["first_lesson"] = True
    return out


def done(home, state, cur, cid, now, rungs=0, worked=None, notes_text=None):
    """Mark a lesson as finished: lesson XP, the day streak, badges, and the notes page when there is one.

    `rungs` is how many re-explanations the learner needed and `worked` the strategy that finally landed. A
    lesson on a concept already quizzed and completed earns no XP ("again").

    The event's "notes" is the page this command wrote, or "" for none; a replay of the sitting reads it. The row
    keeps naming its earlier page when no new one is written."""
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
    requestlist.drop(state, cid, "lesson")

    # The command line refuses a number outside this range, but the replay of a history may hand one in.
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

    # Before the commit: a stray page is harmless, a record naming a page never written is not.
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
        explain = dict(row.get("explain") or {})   # keeps an earlier "worked"
        explain["rungs"] = rungs
        if strategy:
            explain["worked"] = strategy
        row["explain"] = explain


_AS_FOUND = object()       # rewrite_notes: take the digest of the page now in the folder


def rewrite_notes(home, state, cur, cid, now, notes_text, was=_AS_FOUND):
    """Replace the notes page of a finished lesson with a corrected one, and record that it was replaced.

    The event's "was" and "now" are the SHA-256 (hex) of the page's bytes before and after; "was" is null when
    there was no page. The page is written before the save. If the save fails, the old page is put back, so that
    a second try records the right "was".

    Only a replay passes `was`. It takes the digest before its first try, so that running it again after an
    interruption still names the page that was replaced."""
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
    row[NOTES_FIELD] = place = _notes_place(meta, cid)
    store.set_row(state, cid, row)
    before, seq = _page_as_it_is(home, place), state["seq"]
    if was is _AS_FOUND:
        was = hashlib.sha256(before[0]).hexdigest() if before else None
    path = _write_notes(home, cur, meta, cid, str(taught)[:10], notes_text, corrected=corrected)
    try:
        saved = store.commit(home, state, "lesson_notes",
                             {"concept": cid, "notes": path, "was": was, "now": _page_digest(home, path)}, now)
    except EttaError:
        if state["seq"] == seq or state.get("_saved_seq") != state["seq"]:      # the event was not saved
            _put_back(home, place, before)
        raise
    return {"concept": {"id": cid, "title": meta["title"]}, "notes_path": path,
            "lesson_done": str(taught)[:10], "dirty": saved["dirty"] + [path]}


def _page_digest(home, rel):
    try:
        with open(os.path.join(home, *rel.split("/")), "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def _page_as_it_is(home, rel):
    """A page's bytes and its modification time in nanoseconds, or None when there is no page. Raises when it
    cannot be read, since it could not be put back later."""
    try:
        with open(os.path.join(home, *rel.split("/")), "rb") as handle:
            return handle.read(), os.fstat(handle.fileno()).st_mtime_ns
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise EttaError("E_BAD_FILE", "Cannot read %s: %s." % (rel, exc),
                        "Check the folder is still connected and the file can be read, then send the "
                        "correction again. Nothing was changed.")


def _put_back(home, rel, before):
    """Undo a page written for a save that failed. An error here is dropped: the one to report is the save's."""
    try:
        if before is None:
            store.remove_file(home, rel)
        else:
            store.write_raw(home, rel, *before)
    except EttaError:
        pass


def _write_notes(home, cur, meta, cid, today_text, notes_text, corrected=None):
    """Write the lesson's notes page and return its path, or None when there are no notes. `corrected` is the day
    of a correction; `today_text` is then still the day of the lesson."""
    if not _has_text(notes_text):
        return None
    said = "*Corrected %s.*\n\n" % corrected if corrected else ""
    text = _notes_header(cur, cid, today_text) + said + _without_title(notes_text.strip()) + "\n"
    return store.write_text(home, _notes_place(meta, cid), text)


def _without_title(notes_text):
    """The notes without their first "# ..." title line, since the header has one. With more than one such line
    they are section headings, and all stay."""
    first, _, rest = notes_text.partition("\n")
    titled = first.startswith("# ") and rest.strip() and "\n# " not in "\n" + rest
    return rest.strip() if titled else notes_text


def _has_text(notes_text):
    return bool(notes_text and notes_text.strip())


def _notes_place(meta, cid):
    return "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))


def add_note(home, state, text, now, preference=False):
    """Keep one observation about the learner. Saying the same thing again moves it to the top. A `preference` is
    something the learner asked for, kept in its own list so that notes never push it out."""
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
    earlier = [item for item in learner.get(key) or [] if isinstance(item, dict)]
    kept = [item for item in earlier if item.get("text") != text]
    entry = {"date": today_text, "text": text}
    listed = [entry] + kept
    learner[key], dropped = listed[:kept_at_most], listed[kept_at_most:]
    saved = store.commit(home, state, event, {"text": text}, now)
    out = {event: entry, key: len(learner[key]), "dirty": saved["dirty"]}
    # A dropped wish whose words are part of the new one is not lost.
    gone = [item.get("text") for item in dropped
            if str(item.get("text") or "").rstrip(".").casefold() not in text.casefold()]
    if preference and gone:
        out["dropped"] = gone
        out["say"] = ('I keep your %d newest wishes. "%s" was the oldest, so it was let go. If you still want '
                      'it, say so and I will save it together with "%s", as one wish, shortened if it is long.'
                      % (kept_at_most, '", "'.join(gone), learner[key][-1].get("text")))
    return out


def _refuse_if_long(text, limit, what, fix):
    if len(text) > limit:
        raise EttaError("E_NOTE_TOO_LONG",
                        "The %s is %d characters; at most %d are kept. Nothing was saved."
                        % (what, len(text), limit), fix)


def clip(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + ELLIPSIS


def _xp_total(state):
    return (state.get("xp") or {}).get("total") or 0


def _refuse_if_locked(state, cur, meta, today):
    missing = session.status(state, cur, meta["id"], today)["blocked_by"]
    if not missing:
        return
    needs = ", ".join(cur.meta(pid)["title"] for pid in missing)
    raise EttaError(
        "E_LOCKED",
        "%s is locked: the learner does not yet hold %s." % (meta["title"], needs),
        "Teach or review the prerequisite first (session shows what is next)"
        + session.testout_offer(state, cur, meta["id"], today) + session.start_anyway(meta["id"]))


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
