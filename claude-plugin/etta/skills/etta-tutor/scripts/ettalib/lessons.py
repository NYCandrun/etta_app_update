"""Lesson bookkeeping and the tutor's notes about the learner.

The tutor teaches in chat; these functions record what happened, each with one store.commit. This module
owns the record of lessons (`lesson_started`, `lesson_done`, `explain` and `notes` on a concept's row), the
notes page a lesson may leave (lessons/<domain>/<id>-<title>.md), and the learner's notes and preferences.

What must always hold:
  - a lesson on a locked concept is refused (E_LOCKED) before anything is changed, unless the learner chose to
    begin it without its prerequisites (start's `skip_prerequisites`): once begun it is open, like any other;
  - lesson XP is granted once per concept, and never for one already quizzed and completed;
  - the notes page is written before the commit: if the save then fails, a stray page is
    harmless, while a record naming a page that was never written would not be.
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
STRATEGY_MAX_CHARS = 40
ELLIPSIS = "\u2026"


def start(home, state, cur, cid, now, skip_prerequisites=False):
    """Mark a lesson as begun. "first_lesson" is true while no concept has a finished lesson, so the tutor knows
    to explain how a lesson runs. A request for this lesson (`next`) is met, so it leaves the list.

    `skip_prerequisites` begins a locked concept because the learner asked for it now. The reply and the event
    then name the prerequisites not held ("skipped_prerequisites"); none of them is marked as known."""
    today = clock.today(state.get("settings"), now)
    meta = cur.meta(cid)
    skipped = _missing(state, cur, cid, today)
    if skipped and not skip_prerequisites:
        _refuse_if_locked(state, cur, meta, today)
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

    `rungs` is how many re-explanations the learner needed and `worked` the strategy that finally landed,
    stored only when rungs > 0. A lesson on a concept already quizzed and completed ("teach me again") is
    recorded but earns no lesson XP; "again" is true.

    The row's "notes" names the concept's page, or is "" when its lesson left none, so that an export can say
    when a page is missing (transfer.record_check). The event's "notes" is the page this command wrote, or ""
    when it wrote none (a lesson taught again without notes; the row then goes on naming the page it has). An
    event written by 1.15 has no "notes", also when it wrote a page, so only the "" says that none was
    written: the replay of a sitting goes by it (replay._mark_describing)."""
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

    # Before the commit (see the module's docstring).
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
    """Replace the notes page of a finished lesson with a corrected one, and record that it was replaced. The
    page keeps the day of the lesson in its header, with the day it was corrected under it. No mastery,
    schedule, streak, XP or badge changes. Refused (E_USAGE) when the concept has no finished lesson, or the
    page has no text.

    The correction is saved as one "lesson_notes" event, so that a folder linked to a shared record saves the
    page at once and another device learns of it. Its payload:

      {"concept": the concept's id,
       "notes": the page, relative to the home,
       "was": the SHA-256 (hex) of the page's bytes before, or null when there was no page,
       "now": the SHA-256 (hex) of the page's bytes as written}

    The page is written first. When the save then fails, the page is put back as it was, so that the command
    sent again names the page it replaced. A command that is killed between the two leaves the corrected page
    with no event ("was" then equals "now" when it is sent again).

    `was` is given only by the replay of a sitting (replay._Replay._do_lesson_notes), which takes the page's
    digest before it first runs this: run again after such a stop, its event still names the page the
    correction replaced, and not its own first pass."""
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
    """A page's bytes and its modification time in nanoseconds, or None when there is none. E_BAD_FILE for
    one that cannot be read: it could not be put back."""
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
    """Undo a page written for a save that failed (`before`, from _page_as_it_is). When the folder refuses
    this too, the page stays: the error to report is the save's."""
    try:
        if before is None:
            store.remove_file(home, rel)
        else:
            store.write_raw(home, rel, *before)
    except EttaError:
        pass


def _write_notes(home, cur, meta, cid, today_text, notes_text, corrected=None):
    """Write the lesson's notes page and return its path; None, and no file, when there are no notes. When
    `corrected` (a day) is given, `today_text` is the day of the lesson."""
    if not _has_text(notes_text):
        return None
    said = "*Corrected %s.*\n\n" % corrected if corrected else ""
    text = _notes_header(cur, cid, today_text) + said + _without_title(notes_text.strip()) + "\n"
    return store.write_text(home, _notes_place(meta, cid), text)


def _without_title(notes_text):
    """The tutor's notes without a title of their own, since the header has the title: a "# ..." first line that
    is the only one. Where there are more, they are sections and stay."""
    first, _, rest = notes_text.partition("\n")
    titled = first.startswith("# ") and rest.strip() and "\n# " not in "\n" + rest
    return rest.strip() if titled else notes_text


def _has_text(notes_text):
    return bool(notes_text and notes_text.strip())


def _notes_place(meta, cid):
    return "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))


def add_note(home, state, text, now, preference=False):
    """Keep one observation about the learner. Saying the same thing again moves it to the top.

    A `preference` is something the learner asked for ("no more than three questions at a time"). It is kept
    apart from the teaching notes, so that a run of notes never pushes it out; the reply's "dropped" names
    preferences the new one pushed out. Text over the limit is refused (E_NOTE_TOO_LONG), never cut: a cut note
    can lose the date or the next step it was written to keep."""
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
    # The oldest wish may be the one the learner cannot do without, so they hear of it, and how to keep it:
    # said together with the oldest one left, it pushes out only words it holds itself.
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


def _missing(state, cur, cid, today):
    """The prerequisites that keep this concept locked; none when it is open."""
    info = session.status(state, cur, cid, today)
    return info["blocked_by"] if info["status"] == "locked" else []


def _refuse_if_locked(state, cur, meta, today):
    missing = _missing(state, cur, meta["id"], today)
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
