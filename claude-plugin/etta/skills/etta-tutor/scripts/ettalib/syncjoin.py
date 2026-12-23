"""Joining a folder that has history to a shared record that has history, or to an export of the
same learner.

The other record is a whole copy held as an ordinary Etta folder: the shared record loaded into
this folder's .etta-sync/incoming/, or an export unpacked there (stage_export). compare says
which of the CASES applies and writes nothing; join applies the outcome (one of the MODES), and
finish completes a join that was interrupted. After a join the caller replays the sitting that
was set aside (for a combine) and saves the folder.

Two learners' histories are never combined, and nothing here touches the store.

Before any file of the folder is written or removed, in this order:
  1. exports/etta-before-link-<date>.zip is written, a full copy of the folder with every file as
     it is on disk. An earlier copy is never replaced (-2, -3 and so on are added to the name).
  2. The zip is read back and checked whole.
  3. Every file about to be overwritten or removed is hashed again and must be the file in the
     zip, byte for byte (_cover). A file changed since gives E_BUSY with nothing moved. A file
     the zip does not hold is kept, not overwritten or removed, and named.
  4. The half-applied marker (.etta-sync/apply.json) is written. It records the mode, so finish
     works the plan out again from the two folders and ends the same way. Saves are refused
     while it is there.
A file the folder holds but never carries (too large for the shared record, or a link) is never
overwritten, whatever the other record holds at that path.

The state and the marker file etta.json are written last (_WRITE_ORDER), so a move cut short
leaves the folder's old record readable. _plan decides and never writes; _cover may only take
work out of a plan, never add to it; _move does exactly what the plan then says.

Read compare, _compare and _case_of first, then join, _plan with its helpers, _cover, _move,
finish and stage_export. _Words, at the end, decides nothing and only chooses sentences.
"""

import hashlib
import json
import os

from . import clock, partkeys, replayaside, store, syncpack, syncstate, transfer
from . import constants as C
from .errors import EttaError

# --- names --------------------------------------------------------------------------------

DIFFERENT_LEARNERS = "different-learners"
SAME_HISTORY = "same-history"
FOLDER_BEHIND = "folder-behind"
FOLDER_AHEAD = "folder-ahead"
BOTH_HAVE_WORK = "both-have-work"
NO_SHARED_HISTORY = "no-shared-history"
CASES = (DIFFERENT_LEARNERS, SAME_HISTORY, FOLDER_BEHIND, FOLDER_AHEAD, BOTH_HAVE_WORK, NO_SHARED_HISTORY)

# The learner's choices, as `sync link --choose` takes them. COMBINE sets this folder's work after
# the common point aside, takes the other record, and has the caller replay that work on top.
COMBINE = "combine"
KEEP_SHARED = "keep-shared"
KEEP_FOLDER = "keep-folder"
CHOICES = (COMBINE, KEEP_SHARED, KEEP_FOLDER)
_CHOICES_FOR = {BOTH_HAVE_WORK: (COMBINE, KEEP_SHARED, KEEP_FOLDER),
                NO_SHARED_HISTORY: (KEEP_SHARED, KEEP_FOLDER)}
_RECOMMENDED = {BOTH_HAVE_WORK: COMBINE}

# What the other record is.
SOURCE_SHARED = "shared record"     # the shared record, loaded whole into .etta-sync/incoming/
SOURCE_EXPORT = "export"            # an export zip of the same learner, unpacked there (stage_export)
SOURCES = (SOURCE_SHARED, SOURCE_EXPORT)

# Events that carry no study, and so do not count as work when the histories are compared.
NOT_WORK = ("import",)

# The copies kept in exports/ before a join changes anything.
EXPORTS_DIR = transfer.EXPORTS_DIR
BEFORE_LINK_NAME = "etta-before-link-%s"            # %s: the learner's local date; ".zip" follows
SHARED_BEFORE_LINK_NAME = "etta-shared-before-link-%s"
ZIP_SUFFIX = ".zip"

# How a join changes the folder.
MODE_ADD = "add"            # the folder's record stays; the learner's files only the other holds come in
MODE_UPDATE = "update"      # the folder takes the other record; files only in the folder are kept
MODE_REPLACE = "replace"    # the folder's carried files become exactly the other record's
MODE_KEEP = "keep"          # nothing in the folder moves; a shared record is replaced at the next save
MODES = (MODE_ADD, MODE_UPDATE, MODE_REPLACE, MODE_KEEP)

JOIN_DETAIL = "join"        # the key this module owns in the details of syncstate's half-applied marker
PHASE_SET_ASIDE = "set-aside"     # the marker's phase while the folder's own work is being set aside ...
PHASE_MOVING = "moving"           # ... and while files are being moved into the folder

KEPT_NO_COPY = ("the copy of this folder made first does not hold this file, so it was not overwritten "
                "or removed")
KEPT_NOT_CARRIED = ("this folder keeps a file at this path that the shared record does not carry (too "
                    "large, or not an ordinary file), so it was not overwritten")

# The kinds of carried file, by part key.
_RECORD = "record"          # the core (state, marker, quiz in progress), the history and the archive
_VIEW = "view"              # dashboard.html and PROGRESS.md, worked out from the record
_FILE = "file"              # everything else: quiz records and reports, lesson notes, charts, projects, others

# The files written last, in this order (_write_rank).
_WRITE_ORDER = {"pending": 3, store.BAK_FILE: 4, store.STATE_FILE: 5, C.MARKER_FILE: 6}

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")

# What each kind of event counts as, in the summary of a side's work.
_COUNTED = {"quiz_record": "quizzes", "testout_failed": "quizzes", "quiz_amend": "corrections",
            "lesson_done": "lessons", "lesson_notes": "pages_corrected", "note": "notes", "setting": "settings",
            "project_record": "projects",
            "placement": "placements", "placement_skip": "placements"}
_QUIZ_ENDS = ("quiz_record", "testout_failed", "quiz_discard", "quiz_expired")
_UNNAMED = ("quiz_new", "quiz_submit", "quiz_discard", "quiz_expired", "lesson_start", "init")  # steps, or the start
_THINGS = (("quizzes", "a quiz", "quizzes"),
           ("corrections", "a quiz correction", "quiz corrections"),
           ("lessons", "a lesson", "lessons"),
           ("lessons_started", "a lesson begun", "lessons begun"),
           ("pages_corrected", "a corrected lesson page", "corrected lesson pages"),
           ("quizzes_in_progress", "a quiz in progress", "quizzes in progress"),
           ("notes", "a note", "notes"),
           ("settings", "a change of settings", "changes of settings"),
           ("projects", "a project review", "project reviews"),
           ("placements", "a placement", "placements"),
           ("other", "a change of another kind", "changes of other kinds"))
# The counts in the order a reply gives them: the order of the words, with these at the end.
_COUNTED_LATER = ("pages_corrected",)
COUNT_FIELDS = tuple(field for field, _one, _many in _THINGS if field not in _COUNTED_LATER) + _COUNTED_LATER

_HASH_CHUNK = 1 << 20


# --- comparing -------------------------------------------------------------------------------

def compare(home, incoming=None, head=None, source=SOURCE_SHARED, now=None):
    """Compare the Etta folder `home` with the whole record held in `incoming` (by default
    `home`/.etta-sync/incoming/). Nothing is written, whatever the outcome.

    `head` is the shared record's head, when it has been read: its chain is tried first when
    looking for the common point, the newest sequence number at which both histories hold the
    identical event line. `source` (SOURCE_SHARED or SOURCE_EXPORT) changes only the words.

    Returns {
      "case":           one of CASES,
      "source":         `source`,
      "learner":        this folder's learner, {"created_at", "name"},
      "other_learner":  the other record's learner, {"created_at", "name"},
      "common_point":   {"seq", "at", "date"}, or None,
      "folder":         this folder's work after that point (summary_of_work),
      "record":         the other record's work after that point,
      "ask":            whether the learner must choose,
      "choices":        [{"choice", "words", "recommended"}] when asking, else [],
      "recommended":    the choice recommended, or None,
      "files_to_copy_in": for same-history and folder-ahead, the learner's files only the other
                        record holds, which join copies in (found by path; nothing is hashed), else [],
      "say":            what to tell the learner, or ask them, in plain words,
      "refused":        for different learners only: the error join raises ({"code",
                        "message", "fix"})
    }
    A folder that is not an Etta home raises E_NO_HOME; no copy in `incoming` raises E_USAGE;
    a copy that is not a whole record raises E_SYNC_DAMAGED; a record written by a newer Etta
    raises E_NEWER_SCHEMA, and one in a data format older than this Etta reads E_OLDER_SCHEMA."""
    home, incoming = _places(home, incoming, source)
    return _compare(home, incoming, head, source, _now(now))


def _compare(home, incoming, head, source, now):
    mine = _learner_of(home)
    if mine is None:
        raise _no_learner(home)
    theirs = _learner_of(incoming)
    if theirs is None:
        raise _not_whole(source)
    if _newer_schema(theirs):
        raise _newer(source, theirs["schema_version"])
    if store.older_schema(theirs):
        raise _older(source, theirs["schema_version"])
    words = _Words(source, mine["settings"], now)
    out = {"source": source, "learner": _who(mine), "other_learner": _who(theirs), "common_point": None,
           "folder": None, "record": None, "ask": False, "choices": [], "recommended": None,
           "files_to_copy_in": []}
    if mine["created_at"] != theirs["created_at"]:
        error = _wrong_learner(mine, theirs, words)
        out.update({"case": DIFFERENT_LEARNERS, "say": words.different_learners(mine, theirs),
                    "refused": error.to_dict()})
        return out

    point = replayaside.find_common_point(home, incoming, head)
    seq = None if point is None else point["seq"]
    folder_after = [event for event in _history(home) if seq is None or event["seq"] > seq]
    record_after = [event for event in _history(incoming) if seq is None or event["seq"] > seq]
    folder_work = summary_of_work(folder_after, words)
    record_work = summary_of_work(record_after, words)
    case = _case_of(point, folder_after, record_after, folder_work, record_work)
    if point is not None:
        out["common_point"] = {"seq": point["seq"], "at": point["at"],
                               "date": _date_text(point["at"], mine["settings"])}
    choices = _CHOICES_FOR.get(case, ())
    recommended = _RECOMMENDED.get(case)
    out.update({"case": case, "folder": folder_work, "record": record_work, "ask": bool(choices),
                "choices": [{"choice": choice, "words": words.choice(choice, out["common_point"]),
                             "recommended": choice == recommended} for choice in choices],
                "recommended": recommended})
    copied_in = _files_to_copy_in(home, incoming, case)
    out["files_to_copy_in"] = copied_in
    out["say"] = words.before(case, folder_work, record_work, copied_in)
    return out


def _case_of(point, folder_after, record_after, folder_work, record_work):
    """Which case one learner's two histories are in (_compare settles DIFFERENT_LEARNERS first).
    `folder_after` and `record_after` are each side's events after the common point; the "events" of
    `folder_work` and `record_work` count only those that are work."""
    if point is None:
        return NO_SHARED_HISTORY
    if not folder_after and not record_after:
        return SAME_HISTORY
    if folder_work["events"] and record_work["events"]:
        return BOTH_HAVE_WORK
    if folder_work["events"]:
        return FOLDER_AHEAD
    if record_work["events"]:
        return FOLDER_BEHIND
    # Only import events after the point: no work on either side, so the lines decide.
    return FOLDER_AHEAD if not record_after else FOLDER_BEHIND


def _files_to_copy_in(home, incoming, case):
    if case not in (SAME_HISTORY, FOLDER_AHEAD):
        return []
    mine = _carried(home)
    return sorted(path for path, entry in _carried(incoming).items()
                  if path not in mine and _kind_of(entry["key"]) == _FILE
                  and not os.path.lexists(_join(home, path)))


def summary_of_work(events, words=None):
    """What a run of history events holds, in counts, dates and words. `events` are the events after
    the common point, in sequence order. Returns {
      "events": how many count as work (every event but an import),
      "imports": how many import events there were (they carry no study),
      "first_date", "last_date": the learner's local dates of the first and last work, or None,
      one count for each of COUNT_FIELDS: "quizzes" includes failed test-outs, "lessons" are
          those finished, "lessons_started" those begun and not finished, "quizzes_in_progress"
          those started and neither recorded nor dropped, "other" work of any other kind (the
          steps of a quiz or a lesson, and the record's own start, are not counted),
      "words": all of it in plain words, as "4 quizzes and a note from December 10 to 12"
    }"""
    words = words or _Words(SOURCE_SHARED, {}, clock.now())
    counts = dict((field, 0) for field in COUNT_FIELDS)
    open_quizzes, open_lessons = [], []
    work, imports, dates = 0, 0, []
    for event in events:
        kind = event.get("type")
        if kind in NOT_WORK:
            imports += 1
            continue
        work += 1
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if kind in _COUNTED:
            counts[_COUNTED[kind]] += 1
        elif kind not in _UNNAMED:
            counts["other"] += 1
        quiz_id, concept = payload.get("quiz_id"), payload.get("concept")
        if kind == "quiz_new" and quiz_id not in open_quizzes:
            open_quizzes.append(quiz_id)
        elif kind in _QUIZ_ENDS and quiz_id in open_quizzes:
            open_quizzes.remove(quiz_id)
        if kind == "lesson_start" and concept not in open_lessons:
            open_lessons.append(concept)
        elif kind == "lesson_done" and concept in open_lessons:
            open_lessons.remove(concept)
        day = _event_date(event, words.settings)
        if day is not None:
            dates.append(day)
    counts["quizzes_in_progress"] = len(open_quizzes)
    counts["lessons_started"] = len(open_lessons)
    dates.sort()
    out = {"events": work, "imports": imports,
           "first_date": dates[0].isoformat() if dates else None,
           "last_date": dates[-1].isoformat() if dates else None}
    out.update(counts)
    out["words"] = words.work(out, dates)
    return out


# --- joining -------------------------------------------------------------------------------

@store.as_writer
def join(home, choice=None, incoming=None, head=None, source=SOURCE_SHARED, now=None, details=None,
         keep_marker=False):
    """Join the folder `home` to the whole record held in `incoming` (by default its
    .etta-sync/incoming/): compare them again, then apply the outcome.

    `choice` (COMBINE, KEEP_SHARED or KEEP_FOLDER) is needed exactly when the comparison asks;
    otherwise E_USAGE. Different learners are refused with E_SYNC_WRONG_RECORD. Nothing is written
    in either case.

    `details` (a dict) is kept in the half-applied marker beside this module's own entry, for
    what the caller needs to finish. With `keep_marker` the marker stays when the move is done:
    the caller writes base.json and index.json, then removes it with syncstate.end_apply.

    Returns {
      "case", "choice", "source", "mode", "common_point", "folder", "record" (as compare),
      "before_link":        "exports/etta-before-link-<date>.zip" when one was written, else None,
      "shared_before_link": "exports/etta-shared-before-link-<date>.zip" when one was written,
      "aside":              the set-aside sitting to replay (combine), an absolute path, or None,
      "written", "removed": the paths of the folder written and removed by the move,
      "added":              files only the other record held, copied in while the folder's record
                            stays (MODE_ADD; in other modes they are named in "written" alone),
      "replaced":           the learner's files that took the other record's version,
      "dropped":            the learner's files only in this folder, removed (keep-shared and
                            combine; each is in the before-link zip),
      "differ":             the learner's files that differ, this folder's version kept,
      "kept":               [{"path", "reason"}] files kept where the outcome would have changed
                            them, because nothing could keep a copy of them first,
      "unsaved":            whether the folder now holds anything the other record lacks, so a
                            save should follow,
      "replay":             the same as "aside": a sitting the caller must replay, or None,
      "dirty":              every file written (the zips included),
      "details":            `details`, as given,
      "say":                what to tell the learner, in plain words
    }"""
    home, incoming = _places(home, incoming, source)
    _check_details(details)
    now = _now(now)
    pending = syncstate.apply_pending(home)
    if pending is not None:
        raise syncstate.load_unfinished(pending)
    comparison = _compare(home, incoming, head, source, now)
    case = comparison["case"]
    words = _Words(source, _learner_of(home)["settings"], now)
    if case == DIFFERENT_LEARNERS:
        raise _wrong_learner(_learner_of(home), _learner_of(incoming), words)
    choice = _checked_choice(comparison, choice, words)
    mode = _mode_of(case, choice)

    plan = _plan(home, incoming, mode)
    job = {"case": case, "choice": choice, "mode": mode, "source": source,
           "incoming": _stored_path(home, incoming), "point": None, "before_link": None,
           "shared_before_link": None, "aside": None, "keep_marker": bool(keep_marker),
           "started_at": clock.iso(now), "comparison": _brief(comparison)}
    if comparison["common_point"] is not None:
        job["point"] = comparison["common_point"]["seq"]
    dirty = []
    day = clock.today(words.settings, now).isoformat()

    if source == SOURCE_SHARED and (mode == MODE_KEEP or plan.differ):
        # The shared record's version of what this folder keeps is kept first.
        job["shared_before_link"] = _write_copy(home, incoming, SHARED_BEFORE_LINK_NAME % day, now)
        dirty.append(job["shared_before_link"])
    changes = mode == MODE_REPLACE or plan.writes or plan.removes
    if not changes:
        return _result(home, job, plan, comparison, [], [], dirty, details, words)

    # From here on the folder's own files change, so the safety steps the module's docstring
    # lists come first, in that order.
    job["before_link"] = _write_copy(home, home, BEFORE_LINK_NAME % day, now)
    dirty.append(job["before_link"])
    _cover(home, plan, _zip_hashes(home, job["before_link"]), job["before_link"])
    job.update({"replaced": plan.replaced, "dropped": plan.dropped, "added": plan.added,
                "differ": plan.differ, "kept": plan.kept})

    marker_details = dict(details or {})
    if choice == COMBINE:
        _set_own_work_aside(home, incoming, job, marker_details, now)
    job["phase"] = PHASE_MOVING
    marker_details[JOIN_DETAIL] = job
    syncstate.begin_apply(home, marker_details, now)
    written, removed = _move(home, incoming, plan)
    if not keep_marker:
        syncstate.end_apply(home)
    return _result(home, job, plan, comparison, written, removed, dirty + written, details, words)


def _check_details(details):
    if details is not None and not isinstance(details, dict):
        raise ValueError("the details kept for finishing are a dict, not %r" % (details,))
    if details and JOIN_DETAIL in details:
        raise ValueError("the details kept for finishing may not use the name %r" % JOIN_DETAIL)


def _set_own_work_aside(home, incoming, job, marker_details, now):
    """Set this folder's work after the common point aside for replay, under the half-applied marker
    in its set-aside phase. `job` gains "aside" and "phase", and `marker_details` gains the job."""
    aside = syncstate.new_aside_dir(home, now)
    job["aside"] = _stored_path(home, aside)
    job["phase"] = PHASE_SET_ASIDE
    marker_details[JOIN_DETAIL] = job
    syncstate.begin_apply(home, marker_details, now)
    try:
        replayaside.set_aside(home, job["point"], aside, store_home=incoming, now=now)
    except BaseException:
        syncstate.end_apply(home)       # nothing of the folder was moved: it is not half applied
        raise


@store.as_writer
def finish(home, now=None):
    """Finish a join that was interrupted while it changed the folder. Returns join's reply (with
    "finished": True, and "written" and "removed" holding only what this call moved), or None when
    no join is half applied (no marker, or the marker of a load).

    A join interrupted while setting the folder's own work aside sets it aside again; one
    interrupted while moving files moves what is left. Every file still to be overwritten or
    removed must be the one in the before-link zip (E_BUSY otherwise)."""
    home = _checked_home(home)
    pending = syncstate.apply_pending(home)
    details = pending.get("details") if isinstance(pending, dict) else None
    if not isinstance(details, dict) or not isinstance(details.get(JOIN_DETAIL), dict):
        return None
    job = dict(details[JOIN_DETAIL])
    mode, source = job.get("mode"), job.get("source")
    if mode not in MODES or source not in SOURCES or not isinstance(job.get("before_link"), str):
        raise _bad_marker()
    incoming = _absolute(home, job.get("incoming"))
    if not os.path.isdir(incoming):
        raise _bad_marker()
    now = _now(now)
    words = _Words(source, (_learner_of(home) or {}).get("settings") or {}, now)
    if job.get("phase") == PHASE_SET_ASIDE:
        aside = _absolute(home, job.get("aside"))
        if not _aside_whole(aside):
            replayaside.set_aside(home, job["point"], aside, store_home=incoming, now=now)
        job["phase"] = PHASE_MOVING
        details = dict(details)
        details[JOIN_DETAIL] = job
        syncstate.begin_apply(home, details, now)
    elif job.get("aside") and not _aside_whole(_absolute(home, job["aside"])):
        raise _aside_lost(job["aside"])
    plan = _plan(home, incoming, mode)
    _cover(home, plan, _zip_hashes(home, job["before_link"]), job["before_link"])
    written, removed = _move(home, incoming, plan)
    if not job.get("keep_marker"):
        syncstate.end_apply(home)
    for name in ("replaced", "dropped", "added", "differ", "kept"):
        stored = job.get(name)
        setattr(plan, name, list(stored) if isinstance(stored, list) else getattr(plan, name))
    comparison = job.get("comparison") if isinstance(job.get("comparison"), dict) else {}
    caller = dict((key, value) for key, value in details.items() if key != JOIN_DETAIL)
    out = _result(home, job, plan, comparison, written, removed, written, caller, words)
    out["finished"] = True
    return out


def _result(home, job, plan, comparison, written, removed, dirty, details, words):
    """The reply of join and of finish. `job` is the join as the marker records it. `comparison` may
    lack any of its values: finish has only the part the marker kept."""
    aside = _absolute(home, job["aside"]) if job.get("aside") else None
    out = {"case": job["case"], "choice": job["choice"], "source": job["source"], "mode": job["mode"],
           "common_point": comparison.get("common_point"), "folder": comparison.get("folder"),
           "record": comparison.get("record"), "before_link": job.get("before_link"),
           "shared_before_link": job.get("shared_before_link"), "aside": aside,
           "written": written, "removed": removed, "added": list(plan.added), "replaced": list(plan.replaced),
           "dropped": list(plan.dropped), "differ": list(plan.differ), "kept": list(plan.kept),
           "unsaved": bool(plan.remaining), "replay": aside, "dirty": list(dirty), "details": details}
    out["say"] = words.after(out)
    return out


def _checked_choice(comparison, choice, words):
    """The learner's choice, or None when the case needs none. A choice that is missing, not needed or
    not allowed here raises E_USAGE; nothing has been written yet."""
    case = comparison["case"]
    allowed = _CHOICES_FOR.get(case, ())
    if choice is not None and choice not in CHOICES:
        raise EttaError("E_USAGE", "Wrong command line: %r is not a choice for joining; the choices are %s."
                        % (choice, ", ".join(CHOICES)),
                        "Relay the question the comparison asked and give `--choose` one of the choices it "
                        "lists. Nothing was changed.")
    if not allowed:
        if choice is None:
            return None
        raise EttaError("E_USAGE", "Wrong command line: no choice is needed here, because %s." % words.case(case),
                        "%s without `--choose`; it says what it will do. Nothing was changed." % words.again)
    if choice is None:
        raise EttaError("E_USAGE", "Wrong command line: joining needs the learner's choice here, because %s."
                        % words.case(case),
                        "Relay the question the comparison asks (its `say`), then run the same command with "
                        "`--choose` and one of %s. Nothing was changed." % ", ".join(allowed))
    if choice not in allowed:
        raise EttaError("E_USAGE", "Wrong command line: %r is not one of the choices here, because %s."
                        % (choice, words.case(case)),
                        "Give `--choose` one of %s. Nothing was changed." % ", ".join(allowed))
    return choice


def _mode_of(case, choice):
    if choice in (COMBINE, KEEP_SHARED):
        return MODE_REPLACE
    if choice == KEEP_FOLDER:
        return MODE_KEEP
    if case == FOLDER_BEHIND:
        return MODE_UPDATE
    return MODE_ADD


def _brief(comparison):
    return dict((key, comparison.get(key)) for key in ("common_point", "folder", "record"))


# --- the plan of a join ----------------------------------------------------------------------

class _Plan(object):
    """What a join does to the folder's carried files.

      writes      paths copied from the other record into the folder
      replace     those of them the folder already holds (each must be in the before-link zip)
      removes     paths of the folder removed (each must be in the before-link zip)
      added       files only the other record held, copied in (add)
      replaced    the learner's files whose content takes the other record's version
      dropped     the learner's files only in this folder, removed
      differ      the learner's files that differ, this folder's version kept (add)
      kept        [{"path", "reason"}] files kept where the outcome would have changed them
      remaining   paths where the folder still differs from the other record afterward
    """

    def __init__(self):
        self.writes, self.replace, self.removes = [], set(), []
        self.added, self.replaced, self.dropped, self.differ = [], [], [], []
        self.kept, self.remaining = [], []
        self.theirs = {}


def _plan(home, incoming, mode):
    """What a join in `mode` does to every carried file of the two folders. Nothing is written. Files
    of the same size are hashed to tell whether they differ; files of different sizes are not."""
    mine, theirs = _carried(home), _carried(incoming)
    plan = _Plan()
    plan.theirs = theirs
    hashes = {}
    for path in sorted(theirs):
        entry, kind = theirs[path], _kind_of(theirs[path]["key"])
        have = mine.get(path)
        if have is None:
            _plan_only_there(plan, home, mode, path, kind)
            continue
        same = have["size"] == entry["size"] and \
            _cached_hash(hashes, home, path) == _cached_hash(hashes, incoming, path)
        if same and have["mtime_ns"] == entry["mtime_ns"]:
            continue
        _plan_differing(plan, mode, path, kind, same)
    for path in sorted(mine):
        if path not in theirs:
            _plan_only_here(plan, mode, path, _kind_of(mine[path]["key"]))
    return plan


def _plan_only_there(plan, home, mode, path, kind):
    """Plan one file only the other record carries: it comes in when the folder takes the other record
    (update, replace), or when it is one of the learner's files and the folder's record stays (add)."""
    comes_in = mode in (MODE_UPDATE, MODE_REPLACE) or (mode == MODE_ADD and kind == _FILE)
    if not comes_in:
        plan.remaining.append(path)
    elif os.path.lexists(_join(home, path)):
        # The folder holds something at this path that it never carries (too large, or a link).
        plan.kept.append({"path": path, "reason": KEPT_NOT_CARRIED})
        plan.remaining.append(path)
    else:
        plan.writes.append(path)
        if mode == MODE_ADD:
            plan.added.append(path)


def _plan_differing(plan, mode, path, kind, same_content):
    """Plan one file both carry that is not the same on both sides. With `same_content` only the
    modification times differ: the file is still written where the folder takes the other record,
    since the record keeps times exactly, but it is not named to the learner."""
    if mode in (MODE_UPDATE, MODE_REPLACE):
        plan.writes.append(path)
        plan.replace.add(path)
        if not same_content and kind == _FILE:
            plan.replaced.append(path)
    else:
        plan.remaining.append(path)
        if not same_content and kind == _FILE and mode == MODE_ADD:
            plan.differ.append(path)


def _plan_only_here(plan, mode, path, kind):
    """Plan one file only this folder carries: removed when the folder becomes exactly the other record
    (replace), or when it is a file of the record itself and the folder takes the other record
    (update); otherwise kept."""
    if mode == MODE_REPLACE or (mode == MODE_UPDATE and kind == _RECORD):
        plan.removes.append(path)
        if kind == _FILE:
            plan.dropped.append(path)
    else:
        plan.remaining.append(path)


def _cover(home, plan, copies, copy_path):
    """Check that every file the plan overwrites or removes is in the before-link zip `copy_path`
    (`copies`: {path: SHA-256}) exactly as it is now. A file the zip does not hold (an export leaves
    some out) is taken out of the plan, kept and named; a file that changed since the zip was
    written raises E_BUSY, before this call moves anything."""
    uncovered = []
    for path in sorted(plan.replace | set(plan.removes)):
        copy = copies.get(path)
        if copy is None:
            uncovered.append(path)
            continue
        now = _file_hash(home, path, missing_ok=True)
        if now is not None and now != copy:
            raise EttaError("E_BUSY", "%s changed after the copy of this folder was made, so the join "
                            "stopped before moving anything." % path,
                            "Run one Etta command at a time, then run the join again. Not one of the learner's "
                            "files was changed; the copy made is %s." % copy_path)
    for path in uncovered:
        plan.replace.discard(path)
        if path in plan.writes:
            plan.writes.remove(path)
        if path in plan.removes:
            plan.removes.remove(path)
        for named in (plan.replaced, plan.dropped):
            if path in named:
                named.remove(path)
        plan.kept.append({"path": path, "reason": KEPT_NO_COPY})
        plan.remaining.append(path)
    plan.kept.sort(key=lambda item: item["path"])


def _move(home, incoming, plan):
    """Write and remove what the plan says, in the order of _write_rank. Returns (written, removed),
    relative paths."""
    written, removed = [], []
    for path in sorted(plan.writes, key=_write_rank):
        entry = plan.theirs[path]
        try:
            with open(_join(incoming, path), "rb") as handle:
                data = handle.read()
        except OSError as exc:
            raise EttaError("E_BAD_FILE", "Cannot read %s in the copy of the other record: %s." % (path, exc),
                            "Run `sync next`: it finishes the join from the copies it holds. The learner's "
                            "files that were not yet moved are as they were.")
        store.write_raw(home, path, data, entry["mtime_ns"])
        written.append(path)
    for path in sorted(plan.removes, key=_write_rank):
        removed.extend(store.remove_raw(home, path))
    return written, removed


def _write_rank(path):
    """The sort key of the moves: the learner's files, then the history and the archive, then the quiz
    in progress, the state's backup copy, the state and the marker file last (_WRITE_ORDER)."""
    top = path.split("/", 1)[0]
    rank = _WRITE_ORDER.get(path, _WRITE_ORDER.get(top))
    if rank is None:
        rank = 2 if top in (store.HISTORY_DIR, store.ARCHIVE_DIR) else 0
    return (rank, path)


def _kind_of(key):
    if key in (partkeys.CORE, partkeys.ARCHIVE) or key.startswith(partkeys.LOG + "-"):
        return _RECORD
    if key == partkeys.VIEWS:
        return _VIEW
    return _FILE


def _carried(folder):
    out = {}
    for key, items in partkeys.carried_files(folder)["parts"].items():
        for item in items:
            out[item["path"]] = dict(item, key=key)
    return out


# --- the copies kept first ---------------------------------------------------------------------

def _write_copy(home, folder, stem, now):
    """Write an export zip of `folder` into `home`/exports/, under a name not yet taken. Returns its
    path relative to `home`. The zip is not read back here (_zip_hashes does that for the
    folder's own copy)."""
    rel = _free_name(home, stem)
    target = _join(home, rel)
    if folder == home:
        # Every file as it is on disk, a damaged or stale state.json included: _cover compares
        # the folder with this copy file by file before anything is overwritten or removed.
        transfer.export_zip(home, rel, now=now, verbatim=True)
    else:
        transfer.export_zip(folder, target, now=now)
    return rel


def _zip_hashes(home, rel):
    """{path: SHA-256} of every file in the zip `rel`, which is read and checked whole."""
    try:
        checked = transfer.check_zip(_join(home, rel))
    except EttaError as exc:
        raise EttaError("E_BAD_FILE", "The copy of this folder made before joining (%s) cannot be read back: "
                        "%s" % (rel, exc.message),
                        "Nothing more was changed. Check the folder can be written and read, then run the "
                        "join again (`sync next` if it had begun); the learner's files that were not yet "
                        "moved are as they were.")
    return dict((entry["path"], entry["sha256"]) for entry in checked["files"])


def _free_name(home, stem):
    number = 1
    while True:
        name = stem if number == 1 else "%s-%d" % (stem, number)
        rel = "%s/%s%s" % (EXPORTS_DIR, name, ZIP_SUFFIX)
        if not os.path.lexists(_join(home, rel)):
            return rel
        number += 1


# --- an export of the same learner ---------------------------------------------------------------

def stage_export(home, zip_path):
    """Check an export zip and, when it is this learner's, unpack its record into .etta-sync/incoming/
    so that compare and join (with source SOURCE_EXPORT) treat it as they treat the shared record.

    The zip is checked whole first (transfer.check_zip: E_BAD_IMPORT, E_NEWER_SCHEMA or
    E_OLDER_SCHEMA). Another learner's export raises E_SYNC_WRONG_RECORD, and a load being moved into
    the folder E_SYNC_LOAD_UNFINISHED; nothing is written in any of these cases. Whatever incoming/
    held before is replaced. Returns {"incoming", "source", "exported_at", "learner", "files",
    "bytes", "complete", "left_out"}."""
    home = _checked_home(home)
    if not store.is_home(home):
        raise _no_home(home)
    checked = transfer.check_zip(zip_path)
    mine = _learner_of(home)
    if mine is None:
        raise _no_learner(home)
    theirs = {"created_at": checked["learner"]["created_at"], "name": checked["learner"].get("name"),
              "settings": {}}
    words = _Words(SOURCE_EXPORT, mine["settings"], clock.now())
    if theirs["created_at"] != mine["created_at"]:
        raise _wrong_learner(mine, theirs, words)
    pending = syncstate.apply_pending(home)
    if pending is not None:
        raise syncstate.load_unfinished(pending)
    incoming = syncstate.incoming_dir(home)
    _check_inside(home, incoming)
    syncstate.clear_incoming(home)
    try:
        transfer.unpack_zip(zip_path, incoming)
    except BaseException:
        syncstate.clear_incoming(home)      # a part-written copy must never be compared
        raise
    return {"incoming": incoming, "source": SOURCE_EXPORT, "exported_at": checked["exported_at"],
            "learner": _who(theirs), "files": len(checked["files"]), "bytes": checked["bytes"],
            "complete": checked["complete"], "left_out": checked["left_out"]}


# --- reading a folder without changing it ------------------------------------------------------------

def _learner_of(folder):
    """{"created_at", "name", "settings", "schema_version"} of a folder's learner, read from state.json
    or state.json.bak (whichever first passes its checksum), else from the marker; None when none of
    them names a learner. store.load may restore a marker, so it is not used here: a comparison
    writes nothing."""
    for name in (store.STATE_FILE, store.BAK_FILE):
        state = _snapshot(_join(folder, name))
        if state is not None and _is_text(state.get("created_at")):
            learner = state.get("learner") if isinstance(state.get("learner"), dict) else {}
            settings = state.get("settings") if isinstance(state.get("settings"), dict) else {}
            return {"created_at": state["created_at"],
                    "name": learner.get("name") if _is_text(learner.get("name")) else None,
                    "settings": {"tz": settings.get("tz"),
                                 "utc_offset_minutes": settings.get("utc_offset_minutes")},
                    "schema_version": state.get("schema_version")}
    marker = _json_file(_join(folder, C.MARKER_FILE))
    if isinstance(marker, dict) and marker.get("app") == "Etta" and _is_text(marker.get("created_at")):
        return {"created_at": marker["created_at"], "name": None, "settings": {},
                "schema_version": marker.get("schema_version")}
    return None


def _snapshot(path):
    """The state held in a state.json or state.json.bak, or None when it is missing, damaged or fails
    its checksum."""
    state = _json_file(path)
    if not isinstance(state, dict):
        return None
    try:
        return state if state.get("checksum") == store.checksum(state) else None
    except (TypeError, ValueError):
        return None


def _json_file(path):
    """The parsed file, or None when it is missing or not readable JSON."""
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def _newer_schema(learner):
    version = learner.get("schema_version")
    return type(version) is int and version > C.SCHEMA_VERSION


def _history(folder):
    """Every usable event of a folder's history, in sequence order. Torn lines are skipped."""
    events = []
    for path in store.history_paths(folder):
        events.extend(store.events_in(path))
    events.sort(key=lambda event: event["seq"])
    return events


def _event_date(event, settings):
    """The learner's local date of an event: its own "date", else worked out from its time."""
    day = clock.parse_date(event.get("date")) if isinstance(event.get("date"), str) else None
    if day is not None:
        return day
    when = clock.parse_iso(event.get("at")) if isinstance(event.get("at"), str) else None
    return clock.today(settings, when) if when is not None else None


def _date_text(at, settings):
    when = clock.parse_iso(at) if isinstance(at, str) else None
    return clock.today(settings, when).isoformat() if when is not None else None


def _file_hash(folder, path, missing_ok=False):
    """The SHA-256 (hex) of a file of the folder. A file that cannot be read raises E_BAD_FILE;
    a missing one does too, unless `missing_ok`, which gives None."""
    digest = hashlib.sha256()
    try:
        with open(_join(folder, path), "rb") as handle:
            for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
                digest.update(chunk)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise _unreadable(path, "it is not there")
    except OSError as exc:
        raise _unreadable(path, exc)
    return digest.hexdigest()


def _cached_hash(cache, folder, path):
    key = (folder, path)
    if key not in cache:
        cache[key] = _file_hash(folder, path)
    return cache[key]


def _aside_whole(aside):
    try:
        replayaside.read_aside(aside)
    except (EttaError, ValueError, OSError):
        return False
    return True


# --- places ----------------------------------------------------------------------------------------

def _places(home, incoming, source):
    """(home, incoming) as absolute paths, checked: `home` is an Etta home, and `incoming` another
    folder that exists (E_USAGE when it does not)."""
    home = _checked_home(home)
    if source not in SOURCES:
        raise ValueError("the other record is the shared record or an export, not %r" % (source,))
    if not store.is_home(home):
        raise _no_home(home)
    incoming = syncstate.incoming_dir(home) if incoming is None else incoming
    if not isinstance(incoming, str) or not incoming:
        raise ValueError("the other record's copy is a folder, not %r" % (incoming,))
    incoming = os.path.abspath(incoming)
    if incoming == home:
        raise ValueError("a folder cannot be joined to itself")
    if not os.path.isdir(incoming):
        raise _nothing_incoming(source)
    return home, incoming


def _check_inside(home, path):
    """Refuse to write through a link: `path` must lead to a place inside the Etta folder."""
    real_home = os.path.realpath(home)
    for place in (os.path.dirname(path), path):
        real = os.path.realpath(place)
        if os.path.islink(place) or os.path.commonpath([real_home, real]) != real_home or real == real_home:
            raise EttaError("E_BAD_PATH", "The sync folder of %s leads outside the Etta folder through a link."
                            % home, "Replace the .etta-sync link with an ordinary folder, or run `sync unlink`. "
                            "Nothing was changed.")


def _checked_home(home):
    if not isinstance(home, str) or not home:
        raise ValueError("an Etta folder is a path, not %r" % (home,))
    return os.path.abspath(home)


def _join(folder, rel):
    return os.path.join(folder, *rel.split("/"))


def _stored_path(home, path):
    """A path as the marker keeps it: relative to the folder (with "/") when inside it, so the
    marker still holds if the folder is moved, else absolute."""
    path = os.path.abspath(path)
    inside = os.path.relpath(path, home)
    if inside == os.curdir or inside.startswith(os.pardir):
        return path
    return inside.replace(os.sep, "/")


def _absolute(home, stored):
    """The opposite of _stored_path. A marker that holds no path there cannot be used (E_BAD_FILE)."""
    if not _is_text(stored):
        raise _bad_marker()
    return stored if os.path.isabs(stored) else _join(home, stored)


def _now(now):
    if now is None:
        return clock.now()
    if isinstance(now, str):
        parsed = clock.parse_iso(now.strip())
        if parsed is None:
            raise ValueError("the time is ISO text or a datetime, not %r" % (now,))
        return parsed
    return now


def _is_text(value):
    return isinstance(value, str) and value != ""


def _who(learner):
    return {"created_at": learner["created_at"], "name": learner.get("name")}


# --- errors ----------------------------------------------------------------------------------------

def _wrong_learner(mine, theirs, words):
    return EttaError(syncpack.WRONG_RECORD, words.wrong_learner_message(mine, theirs),
                     words.wrong_learner_fix())


def _no_home(home):
    return EttaError("E_NO_HOME", "There is no Etta home at %s to join." % home,
                     "Join the learner's Etta folder (the one `open` finds). Nothing was changed.")


def _no_learner(home):
    return EttaError("E_STATE_UNRECOVERABLE",
                     "The learner's record in %s does not say when it was created, so it cannot be told apart "
                     "from another learner's." % home,
                     "Run doctor on this folder and follow what it says. Nothing was changed.")


def _nothing_incoming(source):
    if source == SOURCE_EXPORT:
        return EttaError("E_USAGE", "Wrong command line: there is no export in this folder's sync state to "
                         "compare with.", "Bring the export in again with `sync adopt --file <the export file>`. "
                         "Nothing was changed.")
    return EttaError("E_USAGE", "Wrong command line: there is no copy of the shared record in this folder's "
                     "sync state to compare with.",
                     "Run `sync link --slug <slug> --record <record id>` again without `--choose`: it loads the "
                     "shared record and compares it with this folder first. Nothing was changed.")


def _not_whole(source):
    if source == SOURCE_EXPORT:
        return EttaError(syncpack.DAMAGED, "The export brought into this folder's sync state does not hold a "
                         "learner's record.", "Bring the export in again with `sync adopt --file <the export "
                         "file>`. Nothing in the learner's folder was changed.")
    return EttaError(syncpack.DAMAGED, "The copy of the shared record loaded into this folder's sync state does "
                     "not hold a whole learner's record.",
                     "Run `sync link --slug <slug> --record <record id>` again: it loads the shared record afresh. "
                     "Nothing in the learner's folder was changed.")


def _newer(source, version):
    what = "The export" if source == SOURCE_EXPORT else "The shared record"
    return EttaError("E_NEWER_SCHEMA", "%s was written by a newer version of Etta (data format %d; this version "
                     "reads up to %d), so it cannot be joined here." % (what, version, C.SCHEMA_VERSION),
                     "Update the Etta skill on this device, then try again. Nothing was changed.")


def _older(source, version):
    if source == SOURCE_EXPORT:
        return transfer.older_export("The export", version)
    return syncpack.older_record(version)


def _unreadable(path, why):
    return EttaError("E_BAD_FILE", "Cannot read %s: %s." % (path, why),
                     "Make it readable, or move it out of the Etta folder, then run the command again. Nothing "
                     "was changed.")


def _bad_marker():
    return EttaError("E_BAD_FILE", "The note of a join being moved into this folder (.etta-sync/apply.json) "
                     "cannot be used.",
                     "Do not study in this folder yet. The folder as it was before the join is in its "
                     "exports/etta-before-link zip; run `sync link` again to compare it with the shared "
                     "record afresh.")


def _aside_lost(rel):
    return EttaError("E_BAD_FILE", "The work this folder set aside before joining (%s) is missing, so the join "
                     "cannot be finished." % rel,
                     "Do not study in this folder yet. Everything the folder held before the join is in its "
                     "exports/etta-before-link zip: tell the learner, and bring that work back with `sync adopt "
                     "--file` on the zip.")


# --- words ------------------------------------------------------------------------------------------

class _Words(object):
    """Every sentence the tutor relays about a join, for the shared record or for an export. Nothing
    here decides what a join does. `settings` (the learner's time zone) and `now` only place dates."""

    def __init__(self, source, settings, now):
        self.source = source
        self.settings = settings or {}
        self.this_year = clock.today(self.settings, now).year
        if source == SOURCE_EXPORT:
            self.other, self.yours, self.others = "the export", "the export", "the export's"
            self.again = "Run `sync adopt --file <the export file>` again"
        else:
            self.other, self.yours, self.others = "the shared record", "your shared record", "the shared record's"
            self.again = "Run `sync link --slug <slug> --record <record id>` again"

    # -- work and dates --

    def work(self, summary, dates):
        """A side's work in words: "4 quizzes and a note from December 10 to 12". `summary` holds the
        counts of summary_of_work and `dates` the sorted dates of the work."""
        parts = []
        for field, one, many in _THINGS:
            count = summary[field]
            if count:
                parts.append(one if count == 1 else "%d %s" % (count, many))
        if not parts:
            return "nothing that counts as study" if summary["events"] else "nothing"
        return "%s %s" % (_and(parts), self.span(dates[0], dates[-1])) if dates else _and(parts)

    def span(self, first, last):
        """Two dates as "on December 10" or "from December 10 to 12", naming the year only when it is not
        this year."""
        with_year = first.year != last.year or last.year != self.this_year
        if first == last:
            return "on " + _day(first, with_year)
        if (first.year, first.month) == (last.year, last.month):
            return "from %s to %d%s" % (_day(first, False), last.day, ", %d" % last.year if with_year else "")
        if first.year == last.year:
            return "from %s to %s" % (_day(first, False), _day(last, with_year))
        return "from %s to %s" % (_day(first, True), _day(last, True))

    def started(self, learner):
        when = clock.parse_iso(learner.get("created_at"))
        if when is None:
            return "at an unknown time"
        return "on " + _day(clock.today(self.settings, when), True)

    def named(self, learner):
        return " (%s)" % learner["name"] if learner.get("name") else ""

    # -- the cases --

    def case(self, case):
        return {
            SAME_HISTORY: "this folder and %s hold the same history" % self.other,
            FOLDER_BEHIND: "%s has work this folder lacks, and this folder has none that %s lacks"
                           % (self.other, self.other),
            FOLDER_AHEAD: "this folder has work %s lacks, and %s has none that this folder lacks"
                          % (self.other, self.other),
            BOTH_HAVE_WORK: "this folder and %s both have work the other lacks" % self.other,
            NO_SHARED_HISTORY: "this folder and %s share no history" % self.other,
        }.get(case, "the two records belong to different learners")

    def choice(self, choice, point):
        since = ""
        if point and point.get("date"):
            since = " since %s" % _day(clock.parse_date(point["date"]), False)
        if choice == COMBINE:
            if self.source == SOURCE_EXPORT:
                return ("Combine them (recommended): this folder takes the export's record, and its own work%s is "
                        "added on top. A full copy of this folder is kept first, and anything that cannot be "
                        "carried is named." % since)
            return ("Add this folder's work%s on top of the shared record (recommended). A full copy of this "
                    "folder is kept first, and anything that cannot be carried is named." % since)
        if choice == KEEP_SHARED:
            return ("Keep %s: this folder is replaced by it. A full copy of this folder as it is now is kept "
                    "first, in its exports folder." % self.other)
        if self.source == SOURCE_EXPORT:
            return "Keep this folder as it is: the export is not used."
        return ("Keep this folder: the shared record is replaced by it at the next save. A full copy of the "
                "shared record as it is now is kept first, in this folder's exports folder.")

    def before(self, case, folder, record, incoming_files):
        files = ""
        if incoming_files:
            files = " I'll also copy in %s that only %s has." % (_files(len(incoming_files)), self.other)
        if case == SAME_HISTORY:
            return "This folder and %s hold the same history, so nothing needs to move.%s" % (self.yours, files)
        if case == FOLDER_BEHIND:
            if record["events"]:
                has = "%s has %s that this folder doesn't." % (_capital(self.yours), record["words"])
            else:
                has = ("%s holds everything this folder holds, and besides only an import, which carries no "
                       "study." % _capital(self.yours))
            return ("%s I'll bring this folder up to date from it, after keeping a full copy of this folder; files "
                    "only in this folder are kept." % has)
        if case == FOLDER_AHEAD:
            if folder["events"]:
                has = "This folder has %s that %s doesn't" % (folder["words"], self.other)
            else:
                has = ("This folder holds everything %s holds, and besides only an import, which carries no study"
                       % self.other)
            if self.source == SOURCE_EXPORT:
                return "%s, so nothing needs to come in from the export.%s" % (has, files)
            return "%s, so I'll save it to the shared record.%s" % (has, files)
        if case == BOTH_HAVE_WORK:
            if self.source == SOURCE_EXPORT:
                advice = ("I recommend combining them: this folder takes the export's work and its own work is "
                          "added on top; anything that can't be carried I'll name.")
            else:
                advice = ("I recommend adding this folder's work on top of the shared record; anything that "
                          "can't be carried I'll name.")
            return ("This folder and %s both have work the other lacks: this folder has %s that %s doesn't, and "
                    "%s has %s that this folder doesn't. %s Either way I'll keep a full copy of this folder "
                    "first. Should I go ahead?"
                    % (self.yours, folder["words"], self.other, self.other, record["words"], advice))
        if self.source == SOURCE_EXPORT:
            keep_folder = "keep this folder as it is (the export is not used)"
        else:
            keep_folder = "keep this folder (the shared record is replaced by it)"
        return ("This folder and %s don't share any history, so they can't be lined up safely: this folder has "
                "%s, and %s has %s. You can keep %s (this folder is replaced by it) or %s. Either way I'll keep "
                "a full copy of what is replaced first. Which would you like?"
                % (self.yours, folder["words"], self.other, record["words"], self.other, keep_folder))

    def different_learners(self, mine, theirs):
        if self.source == SOURCE_EXPORT:
            return ("This export belongs to a different learner: its learner%s started %s, and this folder's "
                    "learner%s %s. I haven't touched either. Bring the export back in the folder of the "
                    "learner who made it." % (self.named(theirs), self.started(theirs), self.named(mine),
                                              self.started(mine)))
        return ("This folder belongs to a different learner from the shared record: this folder's learner%s "
                "started %s, and the shared record's learner%s %s. I haven't touched either. I can keep them "
                "separate, with this folder as a second learner in the same page, or put the shared record into "
                "a new folder and leave this one as it is."
                % (self.named(mine), self.started(mine), self.named(theirs), self.started(theirs)))

    def wrong_learner_message(self, mine, theirs):
        if self.source == SOURCE_EXPORT:
            return ("This export belongs to a different learner: its learner started %s, and this folder's "
                    "learner %s." % (self.started(theirs), self.started(mine)))
        return ("This folder belongs to a different learner from the shared record: its learner started %s, and "
                "the shared record's learner %s." % (self.started(mine), self.started(theirs)))

    def wrong_learner_fix(self):
        if self.source == SOURCE_EXPORT:
            return ("Nothing was written: two learners' records are never combined. Bring the export back only in "
                    "the folder of the learner who made it; `open` lists every learner it finds.")
        return ("Nothing was written: two learners' records are never combined. Ask the learner which they want: "
                "keep them separate, with this folder as a second learner in the same page (`sync link --slug "
                "<slug> --new`), or put the shared record into a new, empty folder (`sync link --slug <slug> "
                "--record <record id> --home <the new folder>`) and leave this one as it is.")

    # -- after a join --

    def after(self, out):
        folder, record = out.get("folder") or {}, out.get("record") or {}
        sentences = [self._outcome(out, folder, record)]
        sentences.extend(self._file_sentences(out))
        sentences.extend(self._copy_sentences(out, record))
        return " ".join(sentences)

    def _outcome(self, out, folder, record):
        own = "this folder's own work (%s)" % folder["words"] if folder.get("words") else "this folder's own work"
        case, choice = out["case"], out["choice"]
        if choice == COMBINE:
            return ("%s is set aside; next it is added on top of %s, and I'll name anything that can't be "
                    "carried." % (_capital(own), self.other))
        if choice == KEEP_SHARED:
            return "This folder now holds %s; %s is not in it." % (self.other, own)
        if choice == KEEP_FOLDER:
            if self.source == SOURCE_EXPORT:
                return "This folder is kept as it was; the export was not used."
            return "This folder is kept as it is, and it will replace the shared record at the next save."
        if case == FOLDER_BEHIND:
            if record.get("events"):
                return "This folder is now up to date with %s, which had %s." % (self.yours, record["words"])
            return "This folder is now up to date with %s." % self.yours
        if case == FOLDER_AHEAD:
            if self.source == SOURCE_EXPORT:
                return "This folder already held everything in the export, so its record is unchanged."
            if folder.get("events"):
                return ("This folder has %s that your shared record doesn't; it will be saved to the "
                        "shared record." % folder["words"])
            return ("This folder holds everything your shared record holds; it will be saved to the "
                    "shared record.")
        if out["added"]:
            return "This folder and %s hold the same history." % self.yours
        return "This folder and %s hold the same history, so nothing needed to move." % self.yours

    def _file_sentences(self, out):
        sentences = []
        choice = out["choice"]
        if out["added"]:
            sentences.append("I copied in %s that only %s had: %s."
                             % (_files(len(out["added"])), self.other, _list(out["added"])))
        if out["replaced"]:
            sentences.append("%s different in %s, so %s version is now in this folder; this folder's copy is in "
                             "%s." % (_the_files(out["replaced"]), self.other, self.others, out["before_link"]))
        if out["dropped"] and choice != COMBINE:     # a combine copies them back where the record lacks them
            sentences.append("%s only in this folder and %s taken out of it; %s in %s."
                             % (_the_files(out["dropped"]), _it_is(out["dropped"], "was", "were"),
                                _it_is(out["dropped"], "it is", "they are"), out["before_link"]))
        if out["differ"]:
            where = ""
            if out["shared_before_link"]:
                where = "; the shared record's version is in %s" % out["shared_before_link"]
            sentences.append("%s different in %s, and this folder's version is kept%s."
                             % (_the_files(out["differ"]), self.other, where))
        no_copy = [item["path"] for item in out["kept"] if item["reason"] == KEPT_NO_COPY]
        not_carried = [item["path"] for item in out["kept"] if item["reason"] != KEPT_NO_COPY]
        if no_copy:
            sentences.append("%s kept as %s, because the copy of this folder made first could not hold %s."
                             % (_the_files(no_copy), _it_is(no_copy, "it was", "they were"),
                                _it_is(no_copy, "it", "them")))
        if not_carried:
            sentences.append("%s kept as %s: %s on this device only, and %s has another file at the same place."
                             % (_the_files(not_carried), _it_is(not_carried, "it was", "they were"),
                                _it_is(not_carried, "it is kept", "they are kept"), self.other))
        return sentences

    def _copy_sentences(self, out, record):
        sentences = []
        if out["before_link"]:
            sentences.append("A full copy of this folder as it was is in %s." % out["before_link"])
        if out["choice"] == KEEP_FOLDER and out["shared_before_link"]:
            sentences.append("A full copy of the shared record as it was, including its own work (%s), is in %s."
                             % (record.get("words", "work"), out["shared_before_link"]))
        return sentences


def _day(day, with_year):
    text = "%s %d" % (_MONTHS[day.month - 1], day.day)
    return "%s, %d" % (text, day.year) if with_year else text


def _and(parts):
    if len(parts) == 1:
        return parts[0]
    return "%s and %s" % (", ".join(parts[:-1]), parts[-1])


def _capital(text):
    return text[:1].upper() + text[1:]


def _files(count):
    return "a file" if count == 1 else "%d files" % count


def _list(paths, shown=5):
    paths = list(paths)
    if len(paths) <= shown:
        return _and(paths)
    return "%s and %d more" % (", ".join(paths[:shown]), len(paths) - shown)


def _it_is(paths, one, many):
    return one if len(paths) == 1 else many


def _the_files(paths):
    """"The file a.md was" or "The files a.md and b.md were"."""
    if len(paths) == 1:
        return "The file %s was" % paths[0]
    return "The files %s were" % _list(paths)
