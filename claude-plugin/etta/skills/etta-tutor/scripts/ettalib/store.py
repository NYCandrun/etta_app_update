"""The learner's data folder (an "Etta home"): the only code that writes the record, and the code
every command reads it through. (syncsave.tip_of and replayaside read history lines without it,
because they hash and copy the exact bytes; they write none.)

Layout of a home:
  etta.json            marker that says "this folder is an Etta home"
  state.json           current snapshot, with a checksum
  state.json.bak       the snapshot before the last write
  history/YYYY-MM/YYYY-MM-DD.jsonl   append-only log, one event per line
  backups/state-YYYY-MM-DD.json      the snapshot as it stood before each day's first write
  pending/quiz.json, quizzes/YYYY-MM/<quiz id>.json   the quiz in progress; the recorded quizzes
  .etta-sync/          only in a folder linked to the shared learner record: its sync state
  .etta-lock           only while a command writes (writer)
  .etta-import-journal, .etta-importing   only while an import is unfinished (IMPORT_MARK_FILE)

The usual shape of a command: read the record with `load`, change the state in memory, save it
with `commit`. Rules that must always hold:

  - One save is one event, and its history line is the point of no return: every event carries a
    patch, so `load` replays it onto an older snapshot when a later write failed (`_save_held`
    gives the checks and the order of the writes). Only a change of curriculum adds a second
    event, logged first with a seq of its own (`_log_curriculum_upgrade`).
  - Each event takes the next seq, and a seq the history already holds is refused (E_BUSY).
  - One command writes at a time: it holds the lock file from before it reads the record to its
    last write (`writer`).
  - History is only appended to. Every other file is replaced whole (`_write_file_at`), and a
    damaged state.json never replaces a good safety copy.
  - A new home's marker is written last (`init_home`), so a folder counts as a home only once its
    data is in place.
  - A folder that holds .etta-importing holds part of a record and is loaded by no command.
  - A path from outside is kept inside the home (`_inside_home`). write_text and remove_file also
    refuse the files the engine owns (_ENGINE_OWNED); write_raw and remove_raw, which copy files
    in or delete them whole for the sync modules, an import, an export's zip and a sitting set
    aside, do not.
  - Keys of `state` that start with "_" are working notes and are never written to disk.
  - Functions that delete return the paths, and `commit` reports them under "removed", so that a
    tutor working on a copy of the folder can repeat the deletion in the learner's own.

Reading order: `new_state`; `commit`, `_save_held` and `_write_file_at` (saving); `load` and the
steps it calls (recovery); `writer`, `_save_lock` and `_take_lock` (the lock). The rest can be read
on its own.
"""

import base64
import contextlib
import copy
import functools
import hashlib
import json
import os
import re
import time
import unicodedata
import zlib
from datetime import timedelta, timezone
from typing import Callable, Dict, List, Optional, Set, Tuple, cast

from . import clock, constants, partkeys, shape, typed
from .errors import EttaError

STATE_FILE = "state.json"
BAK_FILE = "state.json.bak"
HISTORY_DIR = partkeys.HISTORY_DIR
BACKUPS_DIR = partkeys.BACKUPS_DIR
QUIZZES_DIR = partkeys.QUIZZES_DIR
PENDING_FILE = partkeys.PENDING_DIR + "/quiz.json"
# The engine writes nothing in archive/. A record begun by an earlier version may hold
# ARCHIVE_FILE there: no command reads it, and transfer and the sync modules carry it.
ARCHIVE_DIR = partkeys.ARCHIVE_DIR
ARCHIVE_FILE = ARCHIVE_DIR + "/history.jsonl"
# Where a linked folder keeps its sync state. Written by the sync modules alone, never carried.
SYNC_DIR = partkeys.SYNC_DIR
# In SYNC_DIR while a load of the shared record is half moved into the folder; `sync next`
# finishes the move. The name and the error code repeat the sync modules' own, so that this
# module imports none of them.
SYNC_APPLY_FILE = "apply.json"
SYNC_LOAD_UNFINISHED = "E_SYNC_LOAD_UNFINISHED"
# A linked folder's link, in SYNC_DIR (the name is the sync modules' own as well): its "device"
# is this device's id, which begins the origin of every event written here (_new_origin).
SYNC_LINK_FILE = "link.json"
SLUG_MAX_CHARS = 60
# How many of the newest day files load() always looks in for events newer than the snapshot (_read_tail).
TAIL_SCAN_DAY_FILES = 3
# The file a command that writes holds for its whole length (writer). A name that starts with
# ".etta-" is never carried or exported (partkeys).
LOCK_FILE = ".etta-lock"
LOCK_WAIT_SECONDS = 2.0          # how long a command waits for another command to finish
LOCK_RETRY_SECONDS = 0.02        # how often it looks again while it waits
LOCK_ABANDONED_SECONDS = 60.0    # a lock older than this was left by a command that died
# In the folder from just before an import removes the folder's own record until the import's
# own event is saved. While it is there the folder holds part of a record, and load refuses it.
IMPORT_MARK_FILE = ".etta-importing"
# In the folder from before an import's first file arrives until its own event is saved: which
# export is coming in, and which of the learner's files the import is the one to put there. A
# folder that holds this list and no mark still holds its own record whole, and loads; the list
# lets a later import of another export take those files out again (transfer._cut_import).
IMPORT_JOURNAL_FILE = ".etta-import-journal"
QUIZ_LOOKBACK_DAYS = constants.QUIZ_LOOKBACK_DAYS     # quiz_ids_on: the days a record file is looked for by name
# The most a sealed text may unpack to (unseal). An answer key is some tens of kilobytes; more
# than this was not written by seal, and is refused before it can fill the memory (a pending
# quiz may arrive with an imported export).
SEALED_MAX_BYTES = 16000000
# The events that record a quiz. Each names the quiz in its payload, and the quiz's record file
# is written before the event.
RECORDING_EVENTS = ("quiz_record", "testout_failed")

# The defaults of the two style settings (the other defaults are in constants.py).
QUIZ_STYLE_DEFAULT = "sheet"
MATH_STYLE_DEFAULT = "latex"

# A concept's row before the learner has touched it. Fields equal to these are not stored.
ROW_DEFAULTS = shape.row_defaults(shape.SPARSE)

# How a record of an earlier data format is brought up to this one: UPGRADES[n] changes a state
# of format n, in place, into one of format n + 1 (_upgrade). There must be a step for every
# format from constants.SCHEMA_OLDEST_READ up to the one below constants.SCHEMA_VERSION: a load
# that finds none fails. A step changes the state only; a change to the form of the history or of
# a quiz record needs more. Empty, because format 2 is both the oldest read and the one written.
UPGRADES: Dict[int, Callable[[dict], None]] = {}

# Carried by the event itself (seq, at) or worked out again, so never in a patch.
_NOT_IN_PATCH = ("seq", "updated_at", "checksum")

# What write_text() and remove_file() may not touch, by the first part of the path.
_ENGINE_OWNED = (constants.MARKER_FILE, STATE_FILE, BAK_FILE, HISTORY_DIR, BACKUPS_DIR, "pending", ARCHIVE_DIR,
                 SYNC_DIR)

_QUIZ_ID = partkeys.QUIZ_ID
_BACKUP_NAME = re.compile(r"^state-\d{4}-\d{2}-\d{2}\.json$")
_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")


# --- finding and creating a home ----------------------------------------------

def discover(roots):
    """Etta homes in the given folders: each root, root/Etta, and one level of subfolders.

    Only when there is none, the folders in which an import was cut short (_cut_short_among):
    saying that nothing was found would send the tutor to start a new record there."""
    homes = []
    seen = set()
    for root in roots:
        homes.extend(_homes_among(_candidate_folders(root), seen))
    if not homes:
        for root in roots:
            homes.extend(_cut_short_among(_candidate_folders(root), seen))
    return homes


def find_homes(environ=None, cwd=None, user_home=None):
    """Where the learner's record is when no folder was named (`open` with no --root/--home).

    Looks in this order, and stops at the first place that holds a home:
      1 $ETTA_HOME (the folder itself, or its Etta subfolder),
      2 the current folder: itself, its Etta subfolder and one level of subfolders,
      3 ~/Etta.
    When none does, the same places are searched for an import cut short, as discover() does.
    Returns {"homes": [as discover()], "looked_in": [folders, in order],
    "suggest_home": $ETTA_HOME when it is set, else ~/Etta}. The tutor decides whether the
    suggestion is safe: a sandbox's home folder is thrown away.
    """
    environ = os.environ if environ is None else environ
    if cwd is None:
        try:
            cwd = os.getcwd()
        except OSError:          # the current folder was deleted under us
            cwd = None
    user_home = os.path.expanduser("~") if user_home is None else user_home
    default_home = os.path.abspath(os.path.join(user_home, constants.HOME_DIR_NAME))
    named = str(environ.get(constants.DEFAULT_HOME_ENV) or "").strip()
    named = os.path.abspath(os.path.expanduser(named)) if named else None

    places = []
    if named:
        places.append((named, [named, os.path.join(named, constants.HOME_DIR_NAME)]))
    if cwd:
        cwd = os.path.abspath(cwd)
        places.append((cwd, _candidate_folders(cwd)))
    places.append((default_home, [default_home]))

    looked_in, seen = [], set()
    homes = []
    for root, folders in places:
        if root not in looked_in:
            looked_in.append(root)
        homes = _homes_among(folders, seen)
        if homes:
            break
    if not homes:
        for root, folders in places:
            homes = _cut_short_among(folders, seen)
            if homes:
                break
    return {"homes": homes, "looked_in": looked_in, "suggest_home": named or default_home}


def _homes_among(folders, seen):
    """discover() entries for the folders that are Etta homes, skipping any already in `seen`."""
    homes = []
    for folder in folders:
        real = os.path.realpath(folder)
        if real in seen or not _is_home(folder):
            continue
        seen.add(real)
        marker = _as_dict(_read_json(os.path.join(folder, constants.MARKER_FILE)))
        state = _as_dict(_read_json(os.path.join(folder, STATE_FILE)))
        homes.append({
            "home": folder,
            "learner": _as_dict(state.get("learner")).get("name"),
            "last_active": _as_dict(state.get("streak")).get("last_active"),
            "schema_version": marker.get("schema_version"),
        })
    return homes


def _cut_short_among(folders, seen):
    """discover() entries for the folders that hold the mark of an import cut short, skipping
    any already in `seen`. Such a folder holds part of a record, so nothing of it is read: the
    entry names no learner and says "import_unfinished": true."""
    found = []
    for folder in folders:
        real = os.path.realpath(folder)
        if real in seen or not os.path.lexists(os.path.join(folder, IMPORT_MARK_FILE)):
            continue
        seen.add(real)
        found.append({"home": folder, "learner": None, "last_active": None, "schema_version": None,
                      "import_unfinished": True})
    return found


def _candidate_folders(root):
    """The folders discover() looks at for one root: the root, its Etta subfolder, and each of
    its subfolders by name (hidden ones left out). A root that cannot be listed gives the first two."""
    folders = [root, os.path.join(root, constants.HOME_DIR_NAME)]
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return folders
    for name in names:
        path = os.path.join(root, name)
        if not name.startswith(".") and os.path.isdir(path):
            folders.append(path)
    return folders


def is_home(folder):
    """Does this folder hold an Etta record? Its marker says so, or, when the marker went
    missing, any copy of the record load() can recover from (load() then restores the marker)."""
    return _is_home(folder)


def _is_home(folder):
    path = os.path.join(folder, constants.MARKER_FILE)
    if not os.path.isfile(path):
        return _record_without_marker(folder) is not None
    marker = _read_json(path)
    # A damaged marker still counts; a readable one must say it is Etta's.
    return not isinstance(marker, dict) or marker.get("app") == "Etta"


def _record_without_marker(folder):
    """The record of a folder whose marker is missing, from its best surviving copy, or None.

    It tries the copies load() recovers from, in load()'s order. init_home refuses a folder in
    which this finds anything and load() opens it, so the two never disagree about a folder."""
    for rel in [STATE_FILE, BAK_FILE] + _backup_paths(folder):
        snapshot = _read_snapshot(os.path.join(folder, rel))
        if snapshot is not None and isinstance(snapshot.get("schema_version"), int):
            return snapshot
    return _record_in_history(folder)


def _record_in_history(folder):
    """The state the history alone rebuilds, or None unless the log is Etta's own and holds a
    whole-state event that names a data format. That rules out another program's history/
    folder, and a working copy that holds only the newest day file."""
    events, _ = _read_history(folder)
    if not any(event.get("full") and isinstance(_as_dict(event.get("patch")).get("schema_version"), int)
               for event in events):
        return None
    return _state_from(events)


def _marker_for(state):
    """What etta.json holds for a home whose record is `state`, whose data format it names."""
    return {
        "app": "Etta",
        "kind": "learner-home",
        "schema_version": state["schema_version"] if _is_format(state.get("schema_version"))
        else constants.SCHEMA_VERSION,
        "curriculum": state.get("curriculum") if isinstance(state.get("curriculum"), dict)
        else _current_curriculum(),
        "created_at": state.get("created_at"),
    }


def _restore_marker(home, snapshot=None):
    """Write a missing etta.json from the surviving record. Returns True when it was written."""
    if snapshot is None:
        snapshot = _record_without_marker(home)
    if snapshot is None:
        return False
    try:
        _write_file(os.path.join(home, constants.MARKER_FILE), _pretty_json(_marker_for(snapshot)))
    except OSError as exc:
        raise _write_failed(exc)
    return True


def probe(home):
    """Can we keep data in this folder? Tries a write, a rename and a read-back, and removes
    the test files again, and the folder if this call created it."""
    result = {"writable": False, "atomic_rename": False, "detail": ""}
    created = not os.path.isdir(home)
    tmp = os.path.join(home, ".etta-probe.tmp")
    final = os.path.join(home, ".etta-probe")
    token = b"etta probe\n"
    try:
        os.makedirs(home, exist_ok=True)
        with open(tmp, "wb") as handle:
            handle.write(token)
        try:
            os.replace(tmp, final)
            result["atomic_rename"] = True
            result["detail"] = "write, rename and read-back all work"
        except OSError as exc:
            with open(final, "wb") as handle:
                handle.write(token)
            result["detail"] = "rename is refused here (%s); files will be overwritten in place" % exc
        with open(final, "rb") as handle:
            result["writable"] = handle.read() == token
        if not result["writable"]:
            result["detail"] = "a file written here did not read back the same"
    except OSError as exc:
        result["detail"] = "cannot write in this folder: %s" % exc
    finally:
        _remove(tmp)
        _remove(final)
        if created:
            try:
                os.rmdir(home)
            except OSError:
                pass
    return result


def new_state(settings, learner, now):
    """A blank learner state. `settings` and `learner` override the defaults key by key."""
    merged_settings = {
        "daily_goal_minutes": constants.GOAL_DEFAULT,
        "new_concepts_per_session": constants.NEW_PER_SESSION_DEFAULT,
        "days_per_week": constants.DAYS_PER_WEEK_DEFAULT,
        "tz": None,
        "utc_offset_minutes": 0,
        "quiz_style": QUIZ_STYLE_DEFAULT,
        "math_style": MATH_STYLE_DEFAULT,
    }
    merged_learner = {"name": None, "goal": None, "target": None, "interests": [], "notes": []}
    for defaults, given in ((merged_settings, settings), (merged_learner, learner)):
        for key, value in (given or {}).items():
            if value is not None:
                defaults[key] = copy.deepcopy(value)
    stamp = clock.iso(now)
    return {
        "schema_version": constants.SCHEMA_VERSION,
        "skill_version": constants.SKILL_VERSION,
        "curriculum": {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION},
        "created_at": stamp,
        "updated_at": stamp,
        "seq": 0,
        "folder": new_folder_id(now),
        "settings": merged_settings,
        "learner": merged_learner,
        "onboarding": {"complete": False, "placement": None},
        "concepts": {},
        "xp": {"total": 0, "modules": [], "domains": [], "projects": []},
        # previous_active: the study day before last_active, so a greeting can say how long the
        # learner was away even after today's first change has moved last_active on.
        "streak": {"current": 0, "longest": 0, "last_active": None, "previous_active": None},
        "activity": {"seconds": {}, "last_event_at": None, "last_event_kind": None},
        "projects": {},
    }


def new_folder_id(now):
    """A value for the state's "folder": "f" and the time the record was started in this folder,
    as f20261221T150000Z. It keeps the origins of events written in two folders that hold copies
    of one record apart (_new_origin). Made from the time alone, so that the same commands at the
    same times write the same record."""
    return "f" + _compact_time(now)


def _compact_time(when):
    return clock.iso(when).replace("-", "").replace(":", "")


def init_home(home, settings, learner, now=None):
    """Create a new Etta home. Returns the fresh state; state["_dirty"] lists the files written.
    E_ALREADY_INITIALIZED when the folder holds a record, or what is left of one."""
    now = now or clock.now()
    _refuse_unfinished_import(home)
    marker_path = os.path.join(home, constants.MARKER_FILE)
    if os.path.exists(marker_path):
        raise EttaError("E_ALREADY_INITIALIZED", "This folder is already an Etta home.",
                        "Open it with `open --home` instead of running init again.")
    if _record_without_marker(home) is not None:
        # Never start over on top of someone's progress just because the marker went missing.
        raise EttaError("E_ALREADY_INITIALIZED",
                        "This folder holds Etta learner data but its %s marker is missing." % constants.MARKER_FILE,
                        "Open it with: open --home %s (the engine restores the marker). Never run init "
                        "over an existing record." % home)
    if os.path.exists(os.path.join(home, STATE_FILE)) or os.path.isdir(os.path.join(home, HISTORY_DIR)):
        # What is left cannot be opened, and is still not ours to write over.
        raise EttaError("E_ALREADY_INITIALIZED",
                        "This folder holds what is left of an Etta record, but not enough to open it: no "
                        "intact state.json or backup, and no history that reaches back to its start.",
                        "Restore the folder from the learner's own backup or an export file; or, to start a "
                        "new record, run init on another, empty folder. Never run init over what is left "
                        "of a record.")
    # The record first ...
    state = new_state(settings, learner, now)
    touch_activity(state, "init", now)
    payload = {"skill_version": state["skill_version"], "curriculum": state["curriculum"]}
    dirty = _save(home, state, "init", payload, now)
    marker = _marker_for(state)
    # ... and the marker last: a folder only counts as a home once its data is in place.
    try:
        _write_file(marker_path, _pretty_json(marker))
    except OSError as exc:
        raise _write_failed(exc)
    state["_dirty"] = [constants.MARKER_FILE] + dirty
    return state


# --- concept rows ---------------------------------------------------------------

def row(state, cid):
    """The concept's row with every default filled in. A copy: change it, then call set_row."""
    out = copy.deepcopy(ROW_DEFAULTS)
    out.update(copy.deepcopy(_as_dict(_as_dict(state.get("concepts")).get(cid))))
    return out


def set_row(state, cid, row):
    """Store a row, leaving out everything that is unset or equal to the default."""
    kept = {}
    for key, value in row.items():
        if value is None or (key in ROW_DEFAULTS and value == ROW_DEFAULTS[key]):
            continue
        kept[key] = copy.deepcopy(value)
    concepts = state.setdefault("concepts", {})
    if kept:
        concepts[cid] = kept
    else:
        concepts.pop(cid, None)


def merge_mistakes(new, old):
    """A concept's stored mistakes after adding `new` (newest first) to `old`.

    One entry per error pattern (mistake_key): the first example met is kept, and "count" adds
    up how often the pattern was seen. At most MISTAKES_KEPT entries, newest first. "source" is
    the quiz answer shown as the example, and "also" lists the others an entry counts."""
    fresh = [dict(m) for m in new if isinstance(m, dict)]
    out, index = [], {}
    for mistake in fresh + [dict(m) for m in old if isinstance(m, dict)]:
        key = mistake_key(mistake)
        if key in index:
            kept = out[index[key]]
            kept["count"] = mistake_count(kept) + mistake_count(mistake)
            also = list(kept.get("also") or []) + mistake_sources(mistake)
            if also:
                kept["also"] = also
            continue
        index[key] = len(out)
        out.append(mistake)
    return out[:constants.MISTAKES_KEPT]


def mistake_sources(mistake):
    """The quiz answers a stored mistake counts, each as {"quiz": quiz id, "q": question id}:
    the example's first, then the others. A correction uses them to take off a row exactly what
    its quiz put there. A mistake noted by a project review names no quiz, so an entry's "count"
    can be higher than the number listed here."""
    shown = mistake.get("source")
    return ([shown] if shown else []) + list(mistake.get("also") or [])


def mistake_key(mistake):
    """What makes two stored mistakes the same entry: their error pattern, without regard to
    case, spacing or underscores. One with no pattern is the same only as itself (its question
    and date)."""
    pattern = " ".join(str(mistake.get("pattern") or "").replace("_", " ").lower().split())
    return ("pattern", pattern) if pattern else ("question", mistake.get("q"), mistake.get("date"))


def mistake_count(mistake):
    """How many times a stored mistake's pattern has been seen (1 when it does not say)."""
    count = mistake.get("count")
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1


# --- loading and recovery -------------------------------------------------------

def load(home, finishing_import=False):
    """Read the learner's state, recovering from the best surviving copy if needed.

    The best copy (_best_copy) is brought up to date with the history events it lacks, and
    working keys on the state say what was recovered and what the next save has to make good
    (_note_recovery). An earlier data format this skill reads is brought up to its own in
    memory (_upgrade). The only file a load ever writes is a missing marker.

    Refused before anything is written: a folder in which an import did not end
    (E_IMPORT_UNFINISHED; only the import passes `finishing_import`, to save the event that ends
    it), no record (E_NO_HOME), a newer data format (E_NEWER_SCHEMA), and one older than this
    skill reads (E_OLDER_SCHEMA). E_STATE_UNRECOVERABLE when no copy can be read or rebuilt."""
    if not finishing_import:
        _refuse_unfinished_import(home)
    marker_path = os.path.join(home, constants.MARKER_FILE)
    restored = _restore_missing_marker(home, marker_path)
    _refuse_newer_schema(_read_json(marker_path))

    state, source = _best_copy(home)
    _refuse_unread_schema(state)
    state.pop("checksum", None)
    state["seq"] = int(state.get("seq") or 0)

    # Events newer than the snapshot mean the last save was cut short after its history line
    # was written. Their patches finish the job.
    tail, last_logged_seq = _events_after_snapshot(home, state, source)
    for event in tail:
        _apply_event(state, event)
    _note_recovery(state, source, tail, last_logged_seq)
    _warn_if_history_unreadable(home, state)
    changed = _curriculum_change(state)
    if changed:
        # The next save records the change (see commit). Every concept row stays, those of ids
        # this curriculum does not know too: they are the learner's work.
        state["_curriculum_changed"] = changed
    if restored:
        state["_marker_restored"] = True
    _refuse_newer_schema(state)     # a change replayed from the history may have raised the number
    # Taken before any step of UPGRADES runs, so that the next save's patch carries what the
    # steps changed.
    base = copy.deepcopy(_without_transient(state))
    _upgrade(state)
    state["_base"] = base
    return state


def _refuse_unfinished_import(home):
    """E_IMPORT_UNFINISHED when an import into this folder began and did not end: the folder
    holds part of a record, which would otherwise pass for the whole of one.

    The advice is to run the import again here with the same file only where that can work. A
    mark that does not name its export by digest (one written before 1.16, or damaged) lets no
    export in, and neither does a list that cannot be read or is of another export
    (_import_list_agrees): there only a new folder is advised."""
    note = unfinished_import(home)
    if note is None:
        return
    name = note.get("file")
    what = "The import of %s" % name if isinstance(name, str) and name else "An import"
    digest = note.get("archive")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest, re.A):
        fix = ("Run init on a new, empty folder and import the export file there. The import cannot be "
               "finished in this folder: the note it left (%s) does not say which export file it was (a "
               "version of Etta before 1.16 wrote it, or it cannot be read). Do not study in this folder. "
               "The export file itself is unchanged." % IMPORT_MARK_FILE)
    elif not _import_list_agrees(home, digest):
        fix = ("Run init on a new, empty folder and import the export file there. The import cannot be "
               "finished in this folder: the list it kept of its files (%s) cannot be read or is of another "
               "export file than the note it left (%s) names. Do not study in this folder. The export file "
               "itself is unchanged." % (IMPORT_JOURNAL_FILE, IMPORT_MARK_FILE))
    else:
        fix = ("Run the import again in this folder with the same export file (import <file> --apply): "
               "it starts over and finishes. Or run init on a new, empty folder and import the file "
               "there. Do not study in this folder until then. The export file itself is unchanged.")
    raise EttaError("E_IMPORT_UNFINISHED",
                    "%s into this folder was cut short, so the folder holds only part of a record." % what, fix)


def _import_list_agrees(home, digest):
    """Whether the list beside the mark of a cut import lets the import of the export `digest`
    go on: there is no list, or it reads as a list of that same export. transfer._journal_files
    also checks each path, so the import itself may still refuse."""
    journal = import_journal(home)
    if journal is None:
        return True
    files = journal.get("files")
    return (journal.get("archive") == digest and isinstance(files, list)
            and isinstance(_as_dict(journal.get("learner")).get("created_at"), str)
            and all(isinstance(entry, dict) and isinstance(entry.get("path"), str)
                    and isinstance(entry.get("sha256"), str)
                    and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"], re.A) is not None for entry in files))


def _restore_missing_marker(home, marker_path):
    """Write the marker again when it is missing and the record survives. Returns whether it was
    written. E_NO_HOME when the folder holds no record at all."""
    if os.path.isfile(marker_path):
        return False
    restored = False
    found = _record_without_marker(home)
    if found is not None:
        _refuse_unread_schema(found)
        restored = _restore_marker(home, found)
    if not restored:
        raise EttaError("E_NO_HOME", "There is no Etta home at %s." % home,
                        "Run `open` to find the learner's folder, or `init` to create one.")
    return restored


def _best_copy(home):
    """(the state from the best surviving copy, where it came from): the first of state.json,
    state.json.bak and the daily backups (newest first) with a good checksum, else the state the
    history rebuilds, named "history". E_STATE_UNRECOVERABLE when that fails too."""
    for rel in [STATE_FILE, BAK_FILE] + _backup_paths(home):
        state = _read_snapshot(os.path.join(home, rel))
        if state is not None:
            return state, rel
    state = _rebuilt(home)
    if state.get("_log_headless"):
        # Patches folded onto nothing would look like a learner who never started.
        raise EttaError("E_STATE_UNRECOVERABLE",
                        "state.json and its backups are missing or damaged, and the history log "
                        "here does not reach back to a point the record can be rebuilt from.",
                        "If this is a working copy, copy the learner's whole history/ folder (and "
                        "state.json.bak and backups/ if present) into it and run the command again; "
                        "never init over an existing record. Otherwise restore the Etta folder from "
                        "the learner's own backup or an export file.")
    return state, "history"


def _events_after_snapshot(home, state, source):
    """(the history events to fold onto the copy just read from `source`, in seq order; the
    highest seq the history holds)."""
    if source == "history":
        return [], state["seq"]     # _rebuilt has already read every event
    tail, last_logged_seq = _read_tail(home, state["seq"], _mtime(os.path.join(home, source)))
    if _first_gap(tail, state["seq"]) is not None:
        # The newest day files skip some changes, which may sit in an older file (a restored
        # backup, a copy that reset the files' times). Read every file.
        tail, last_logged_seq = _read_tail(home, state["seq"], None)
    return _replayable(state, tail), last_logged_seq


def _note_recovery(state, source, tail, last_logged_seq):
    """Note on a state just loaded, in working keys, how it was put together: "_recovered_from",
    "_replayed_events", "_log_gap" (changes after a hole, which could not be applied) and
    "_history_behind", which makes the next save record the whole state."""
    if last_logged_seq > state["seq"]:
        # Changes after a hole in the log cannot be folded onto this snapshot. They are
        # reported, and the next save goes after the highest seq used.
        state["_log_gap"] = {"after_seq": state["seq"], "unapplied": last_logged_seq - state["seq"]}
        state["seq"] = last_logged_seq
        state["_history_behind"] = True

    if source != STATE_FILE:
        state["_recovered_from"] = source
    elif tail:
        state["_recovered_from"] = "history-tail"
    if tail:
        state["_replayed_events"] = len(tail)
    if last_logged_seq < state["seq"] or state.get("_log_missing"):
        # The log has lost events: a whole-state event lets it rebuild everything again.
        state["_history_behind"] = True


def _warn_if_history_unreadable(home, state):
    """Warn when the newest day file is in the folder and cannot be read right now: the state
    just loaded may lack its changes. The load goes on, since refusing would lock the learner
    out over one file; the next save is refused instead (_refuse_if_logged)."""
    unreadable = _unreadable_day_file(home)
    if unreadable:
        state.setdefault("_warnings", []).append(
            "%s is in the folder but cannot be read right now (%s), so the record shown here may lack its "
            "newest changes, and nothing can be saved until that file reads again. Check the folder is "
            "still connected (a synced folder may still be bringing the file in), then run status again."
            % unreadable)


def _first_gap(events, after):
    """The seq just after which `events` (seq order) stop following on from `after`, or None
    when there is no hole. A repeated seq is not a hole."""
    expected = after + 1
    for event in events:
        if event["seq"] > expected:
            return expected - 1
        expected = max(expected, event["seq"] + 1)
    return None


def _replayable(state, events):
    """The events that can be folded onto the snapshot at state["seq"]: those up to the first
    hole. When a whole-state ("full") event comes after that hole, the last such event and what
    follows it up to the next hole, since it holds everything before it."""
    gap = _first_gap(events, state["seq"])
    if gap is None:
        return events
    fulls = [index for index, event in enumerate(events) if event.get("full") and event["seq"] > gap]
    if not fulls:
        return [event for event in events if event["seq"] <= gap]
    start, later = events[fulls[-1]], events[fulls[-1] + 1:]
    gap = _first_gap(later, start["seq"])
    return [start] + [event for event in later if gap is None or event["seq"] <= gap]


def _current_curriculum():
    return {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}


def _curriculum_change(state):
    """{"from", "to"} when the state was last saved with another curriculum, else None.

    A higher version of this same curriculum, saved by a newer skill on another device, is left
    as it is: moving it back would make the two devices undo each other's upgrade in turn."""
    stored = state.get("curriculum")
    current = _current_curriculum()
    if isinstance(stored, dict) and stored.get("id") == current["id"]:
        version = stored.get("version")
        if version == current["version"]:
            return None
        if isinstance(version, int) and not isinstance(version, bool) and version > current["version"]:
            return None
    return {"from": copy.deepcopy(stored) if isinstance(stored, dict) else None, "to": current}


def rebuild(home):
    """The state as the history alone tells it, in this skill's data format (not saved)."""
    state = _rebuilt(home)
    _upgrade(state)
    return state


def _rebuilt(home):
    """rebuild, in the data format the history itself is in, which `load` needs for the next
    save's patch. E_STATE_UNRECOVERABLE when the history holds no usable event."""
    events, highest = _read_history(home)
    if not events:
        raise EttaError("E_STATE_UNRECOVERABLE",
                        "state.json, its backups and the history log are all missing or damaged.",
                        "If this is a working copy, copy the learner's whole history/ folder (and "
                        "state.json.bak and backups/ if present) into it and run the command again; "
                        "never init over an existing record. Otherwise restore the Etta folder from "
                        "the learner's own backup or an export file.")
    state = _state_from(events)
    if highest > state["seq"]:
        # The newest lines carry a number and no patch: their changes are lost, and their
        # numbers are taken, so the next save goes after them.
        state["_log_missing"] = int(state.get("_log_missing") or 0) + highest - state["seq"]
        state["seq"] = highest
    return state


def _state_from(events):
    """The state a home's events (in seq order, at least one) fold into."""
    state = new_state({}, {}, clock.parse_iso(events[0].get("at")) or clock.now())
    for event in events:
        _apply_event(state, event)
    # Working keys for a log that cannot tell the whole story.
    missing, headless = _missing_events(events)
    if missing:
        state["_log_missing"] = missing
    if headless:
        state["_log_headless"] = True
    return state


def state_before(home, seq):
    """The state as the history tells it just before the event numbered `seq` (never to be
    saved), or None when the log here cannot tell it: events are missing, or it has no starting
    point. For finishing a correction whose event was logged and whose files were not written
    (quizflow.amend), and for asking whether an imported history is whole (transfer)."""
    events, _ = _read_history(home)
    earlier = [event for event in events if event["seq"] < seq]
    if not earlier or earlier[-1]["seq"] != seq - 1:
        return None
    missing, headless = _missing_events(earlier)
    if missing or headless:
        return None
    state = new_state({}, {}, clock.parse_iso(earlier[0].get("at")) or clock.now())
    for event in earlier:
        _apply_event(state, event)
    state.pop("checksum", None)
    _upgrade(state)
    return state


def _missing_events(events):
    """(how many events are absent between the log's last whole-state event and its end, whether
    the log has no starting point at all: neither a whole-state event nor the home's first).
    Holes before the last whole-state event do not matter, since it holds all that came before."""
    start = None
    for index, event in enumerate(events):
        if event.get("full"):
            start = index
    first = 0 if start is None else start
    missing = max(0, events[0]["seq"]) if start is None else 0
    headless = start is None and missing > 0
    for before, after in zip(events[first:], events[first + 1:]):
        missing += max(0, after["seq"] - before["seq"] - 1)
    return missing, headless


def _refuse_newer_schema(record):
    """E_NEWER_SCHEMA when a marker or state names a data format newer than this skill reads.
    Anything unreadable passes: other checks deal with a damaged file."""
    version = record.get("schema_version") if isinstance(record, dict) else None
    if isinstance(version, int) and version > constants.SCHEMA_VERSION:
        raise EttaError("E_NEWER_SCHEMA",
                        "This Etta folder was written by a newer version of Etta "
                        "(data format %d; this version reads up to %d)." % (version, constants.SCHEMA_VERSION),
                        "Update the Etta tutor skill, then try again. Nothing was changed.")


def _refuse_unread_schema(state):
    """Refuse a state in a newer data format than this skill reads, or an older one. A folder is
    never refused for an older number in its marker, which may be a save behind the state."""
    _refuse_newer_schema(state)
    _refuse_older_schema(state)


def _refuse_older_schema(state):
    if older_schema(state):
        raise older_schema_error(
            "This Etta folder", state["schema_version"],
            "To go on, run init on a new, empty folder and start a new record there.",
            "Your Etta record in this folder was made by an earlier version of Etta, and this version cannot "
            "read it. I have not changed anything in the folder, so please keep it exactly as it is. To carry "
            "on, we can start a new record in a new folder.")


def refuse_older_schema(home):
    """E_OLDER_SCHEMA when the record in this folder is in a data format older than this skill
    reads, as `load` would refuse it. Nothing is written.

    The command line asks this before every command, because one that never loads the state
    (`chart`, `quiz review`, most `sync` commands) would otherwise read such a record in part, or
    write into its folder. A folder with no readable record passes: `load` says what is wrong.

    The small marker is asked first. It is raised only after the state (_save_held), so when it
    names a format this skill reads, the state is of one too and need not be read."""
    marker = _read_json(os.path.join(home, constants.MARKER_FILE))
    if isinstance(marker, dict) and _is_format(marker.get("schema_version")) and not older_schema(marker):
        return
    _refuse_older_schema(_record_without_marker(home))


def older_schema(record):
    """Whether a state (or a marker) names a data format older than this skill reads. One that
    names no number does not: other checks deal with a damaged file."""
    version = record.get("schema_version") if isinstance(record, dict) else None
    return _is_format(version) and version < constants.SCHEMA_OLDEST_READ


def older_schema_error(what, version, go_on, say):
    """The E_OLDER_SCHEMA error (returned, for the caller to raise) for a record in data format
    `version`. `what` names the record at the start of a sentence, `go_on` says how the learner
    starts again, and `say` is for the learner. Such a record is never read in part, converted
    or repaired, whether it is a folder, an export or the shared record."""
    return EttaError(
        "E_OLDER_SCHEMA",
        "%s was made by an earlier version of Etta (data format %d), and this version does not read it "
        "(it reads data format %s)." % (what, version, _formats_read()),
        "Nothing was changed, and nothing should be: do not write to it, and do not try to convert or "
        "repair it. Tell the learner what \"say\" holds. %s Placement and test-outs bring a learner back "
        "to where they were quickly." % go_on,
        say)


def _formats_read():
    oldest, newest = constants.SCHEMA_OLDEST_READ, constants.SCHEMA_VERSION
    return str(newest) if oldest >= newest else "%d to %d" % (oldest, newest)


def _is_format(version):
    return isinstance(version, int) and not isinstance(version, bool)


def _upgrade(state):
    """Bring a state in an earlier data format that this skill reads up to its own, in place and
    in memory, by the steps of UPGRADES. The working key "_format_raised" makes the next save
    move the marker's number too. Any other state is left as it is. A missing step is a bug, and
    the load fails instead of calling data converted that is not."""
    version = state.get("schema_version")
    if not _is_format(version) or not constants.SCHEMA_OLDEST_READ <= version < constants.SCHEMA_VERSION:
        return
    while version < constants.SCHEMA_VERSION:
        step = UPGRADES.get(version)
        if step is None:
            raise RuntimeError("no step in store.UPGRADES brings data format %d up to %d: the record was "
                               "not changed" % (version, version + 1))
        step(state)
        version += 1
        state["schema_version"] = version
    state["_format_raised"] = True


def _read_snapshot(path):
    """A snapshot file's content if it parses and its checksum matches, else None."""
    snapshot = _read_json(path)
    if not isinstance(snapshot, dict):
        return None
    try:
        good = snapshot.get("checksum") == checksum(snapshot)
    except (TypeError, ValueError):
        good = False
    return snapshot if good else None


def _backup_paths(home):
    """Relative paths of the daily backups, newest first."""
    try:
        names = os.listdir(os.path.join(home, BACKUPS_DIR))
    except OSError:
        return []
    names = sorted((n for n in names if _BACKUP_NAME.match(n)), reverse=True)
    return [BACKUPS_DIR + "/" + name for name in names]


# --- history ----------------------------------------------------------------------

def history_paths(home):
    """Every history day file, oldest first."""
    return _history_files(home)


def events_in(path):
    """The usable events of one history file (a torn or damaged line is skipped)."""
    return _events_in(path)


def _history_files(home):
    root = os.path.join(home, HISTORY_DIR)
    files = []
    try:
        months = sorted(os.listdir(root))
    except OSError:
        return files
    for month in months:
        try:
            names = sorted(os.listdir(os.path.join(root, month)))
        except OSError:
            continue
        files.extend(os.path.join(root, month, name) for name in names if name.endswith(".jsonl"))
    return files


def _events_in(path):
    for event in _lines_in(path):
        if event is not None:
            yield event


def _lines_in(path):
    """For each line of one JSONL file that is not blank: the event it holds, or None for a torn
    or damaged line. A file that cannot be opened has no lines."""
    try:
        handle = open(path, "rb")
    except OSError:
        return
    with handle:
        for event in line_events(handle):
            yield event


def line_events(lines):
    """For each history line (bytes) that is not blank: the event it holds, or None for a torn
    or damaged line. Also used for the history parts of the shared record and of an export."""
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):   # includes a line cut off part-way through a character
            event = None
        yield event if isinstance(event, dict) and type(event.get("seq")) is int else None


def _tells_its_change(event):
    """Whether a history event says what it changed: it carries a patch, as every event the
    engine writes does. A line that has a number and no patch is damage: its change is lost, so
    whatever folds events treats it as a hole, but its number is taken and is not used again."""
    return isinstance(event.get("patch"), dict)


def check_history(home, seq):
    """What this folder's history holds, set against the record's last change `seq`. It reads
    every day file, keeps only the events' numbers, and changes nothing.

    {"events": the lines that read as events and say what they changed (_tells_its_change),
     "unreadable_lines": the lines that do not read. A save cut off while it wrote its line
                         leaves one, and the next save uses the number again, so such a line
                         alone does not mean that anything is missing,
     "missing": how many of the changes 0 to `seq` have no event here: a history that starts
                late or stops early (a working copy holds part of it), and holes,
     "holes": how many changes are lost between lines that are here, from the last whole-state
              ("full") event on (_holes_in). That is damage, not a partial copy.}

    Unlike _missing_events, which asks whether the history can rebuild the record, "missing"
    also counts what is absent before the last whole-state event."""
    events, unreadable = _event_numbers(home)
    counts = history_counts(events, seq)
    return {"events": counts["events"], "unreadable_lines": unreadable, "missing": counts["missing"],
            "holes": counts["holes"]}


def history_holes(home):
    """The holes check_history counts, each as [the first number lost, the last], in order. For
    `rebuild --apply`, which mends such a history by saving a whole-state event."""
    return _holes_in(_event_numbers(home)[0])


def _event_numbers(home):
    """(event_number of every history line that reads as an event, in seq order; how many lines
    do not read)."""
    events, unreadable = [], 0
    for path in _history_files(home):
        for event in _lines_in(path):
            if event is None:
                unreadable += 1
            else:
                events.append(event_number(event))
    events.sort(key=lambda event: event[0])
    return events, unreadable


def event_number(event):
    """(seq, whether a whole-state event) of one history line that reads as an event. The flag
    is None for a line without a patch: the number is taken, and it is not an event."""
    return event["seq"], bool(event.get("full")) if _tells_its_change(event) else None


def _holes_in(events):
    """[[first number lost, last]] of each run of changes that `events` (_event_numbers) does
    not tell, from the last whole-state event on: the numbers skipped between two neighbors, and
    those of lines without a patch, the newest line included."""
    start = max([index for index, (_, full) in enumerate(events) if full], default=0)
    span = events[start:]
    if not span:
        return []
    told = sorted(set(number for number, full in span if full is not None))
    edges = [span[0][0] - 1] + told + [span[-1][0] + 1]
    return [[before + 1, after - 1] for before, after in zip(edges, edges[1:]) if after - before > 1]


def history_counts(events, seq):
    """{"events", "missing", "holes", "newest"} of a history given as event_number pairs, as
    check_history describes them. "newest" is the highest number held, -1 when there is none.
    Used for a folder's day files and for the history parts of the shared record."""
    events = sorted(events, key=lambda event: event[0])
    last = seq if type(seq) is int else -1
    told = [number for number, full in events if full is not None]
    held = set(number for number in told if 0 <= number <= last)
    holes = sum(end - first + 1 for first, end in _holes_in(events))
    return {"events": len(told), "missing": last + 1 - len(held), "holes": holes,
            "newest": events[-1][0] if events else -1}


def _read_history(home):
    """(every event that says what it changed, in seq order; the highest seq any line carries,
    -1 if there are none)."""
    events, highest = [], -1
    for path in _history_files(home):
        for event in _events_in(path):
            highest = max(highest, event["seq"])
            if _tells_its_change(event):
                events.append(event)
    events.sort(key=lambda e: e["seq"])
    return events, highest


def _read_tail(home, newer_than, snapshot_mtime):
    """(events after seq `newer_than` that a snapshot may lack, in seq order; the highest seq
    seen on any line).

    Reads the newest TAIL_SCAN_DAY_FILES day files and any day file modified after the snapshot
    was written (`snapshot_mtime`; None reads them all). A local date that moved back, or a
    synced folder that delivered an older day's file late, can put an event in an older file.
    """
    files = _history_files(home)
    chosen = set(files[-TAIL_SCAN_DAY_FILES:])
    for path in files:
        mtime = _mtime(path)
        # A file whose time cannot be read is chosen too: it may have just gone, and then it
        # simply holds no events.
        if snapshot_mtime is None or mtime is None or mtime > snapshot_mtime:
            chosen.add(path)
    events, highest = [], -1
    for path in files:
        if path not in chosen:
            continue
        for event in _events_in(path):
            highest = max(highest, event["seq"])
            if event["seq"] > newer_than and _tells_its_change(event):
                events.append(event)
    events.sort(key=lambda e: e["seq"])
    return events, highest


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def iter_events(home, since=None):
    """The learner's history, one event at a time, oldest first, reading one day file at a time.

    `since` narrows the walk: a date (or "YYYY-MM-DD") yields events dated on or after it; a
    whole number yields only the events with a higher seq. An event marked "full" carries every
    concept row as it stood then."""
    since_date, since_seq = _since(since)
    last = None
    for path in _history_files(home):
        day = os.path.basename(path)[:10]
        if since_date is not None and _DAY_FILE.match(os.path.basename(path)) and day < since_date:
            continue         # a day file only holds events dated on or before its own date
        events = sorted(_events_in(path), key=lambda e: e["seq"])
        for event in events:
            if last is not None and event["seq"] <= last:
                continue     # a duplicated or out-of-place line: the log moves forward only
            last = event["seq"]
            if since_seq is not None and event["seq"] <= since_seq:
                continue
            if since_date is not None and str(event.get("date") or "") < since_date:
                continue
            yield event


def _since(since):
    """(date text or None, seq or None) for iter_events' `since`."""
    if since is None:
        return None, None
    if isinstance(since, bool):
        raise ValueError("since must be a date or a seq number")
    if isinstance(since, int):
        return None, since
    text = since.isoformat()[:10] if hasattr(since, "isoformat") else str(since)
    if clock.parse_date(text) is None:
        raise ValueError("since must be a date or a seq number, not %r" % (since,))
    return text[:10], None


def _apply_event(state, event):
    """Fold one history event's patch (_make_patch) into `state`."""
    patch = _as_dict(event.get("patch"))
    if event.get("full"):
        state.clear()
    for key, value in patch.items():
        if key == "concepts":
            _merge_entries(state.setdefault("concepts", {}), _as_dict(value))
        elif key == "activity" and isinstance(value, dict):
            seconds = dict(_as_dict(_as_dict(state.get("activity")).get("seconds")))
            _merge_entries(seconds, _as_dict(value.get("seconds")))
            state["activity"] = dict(value, seconds=seconds)
        else:
            state[key] = value
    state.setdefault("concepts", {})
    state["seq"] = event["seq"]
    state["updated_at"] = event.get("at")


def _make_patch(base, new):
    """What changed between two snapshots. A section is recorded whole when anything in it
    changed. The two maps that grow long, `concepts` and `activity.seconds`, are recorded entry by
    entry, with null for a removed entry."""
    patch = {"concepts": _changed_entries(base.get("concepts"), new.get("concepts"))}
    for key in sorted(set(base) | set(new)):
        if key in _NOT_IN_PATCH or key == "concepts":
            continue
        if base.get(key) != new.get(key):
            patch[key] = copy.deepcopy(new.get(key))
    if isinstance(patch.get("activity"), dict):
        patch["activity"]["seconds"] = _changed_entries(
            _as_dict(base.get("activity")).get("seconds"), new["activity"].get("seconds"))
    return patch


def _changed_entries(old, new):
    """The entries of a map that differ between `old` and `new`: the new value, or None for an
    entry that was removed. _merge_entries folds them in."""
    old, new = _as_dict(old), _as_dict(new)
    changed = {}
    for key in sorted(set(old) | set(new)):
        if key not in new:
            changed[key] = None
        elif key not in old or old[key] != new[key]:
            changed[key] = copy.deepcopy(new[key])
    return changed


def _merge_entries(target, changes):
    for key, value in changes.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value


# --- saving -----------------------------------------------------------------------

def commit(home, state, event_type, payload, now=None):
    """Save an already-changed `state`. The only way a command's changes to the state reach disk.

    Returns {"seq": n, "dirty": [files written], "removed": [files deleted]}, paths relative to
    home. "removed" holds what clear_pending and remove_file deleted when they were given the
    state. The safety copies are not listed: they need not be copied back from a sandbox.

    When load() found the state saved with another curriculum, a "curriculum_upgrade" event is
    logged first, with its own seq. Inside replay_origin() the event being saved is marked as
    replayed work, and that upgrade event is not: it is this skill's own doing.
    """
    now = now or clock.now()
    dirty = []
    origin = None
    _refuse_wrong_kinds(state)
    with _save_lock(home):
        if state.get("_curriculum_changed"):
            dirty.extend(_log_curriculum_upgrade(home, state, now))
        if _REPLAY_ORIGIN:
            replayed_from, origin, quiz_id = _REPLAY_ORIGIN[-1]
            payload = dict(payload or {}, replayed_from=replayed_from)
            if quiz_id is not None:
                payload["replayed_quiz"] = quiz_id
        touch_activity(state, event_type, now)
        state["seq"] = int(state.get("seq") or 0) + 1
        state["updated_at"] = clock.iso(now)
        for rel in _save_held(home, state, event_type, payload, now, origin):
            if rel not in dirty:
                dirty.append(rel)
    return {"seq": state["seq"], "dirty": dirty, "removed": _take_removed(state, dirty)}


# The replays under way, innermost last: (the original time, origin and quiz id) of each.
_REPLAY_ORIGIN: List[Tuple[str, Optional[str], Optional[str]]] = []


@contextlib.contextmanager
def replay_origin(original_time, origin=None, quiz_id=None):
    """Mark every event `commit` writes inside this block as replayed work: an action of a
    sitting that could not be saved to the shared record, run again on top of the newer record.

    `original_time` goes into every payload as "replayed_from". It is a datetime (UTC when it
    names no zone) or ISO time text, which is kept as given so that it compares equal to the
    original event's "at". For an event that was itself a replay, pass its own "replayed_from".

    `origin` is the "origin" of the event being repeated, and the events written here take it.
    An action therefore keeps one id wherever it is copied, and a later replay can tell whether it
    has already landed. Several events that repeat one action share it and differ in their type.
    Without `origin` each event gets a new one.

    `quiz_id` is the id the quiz had in the original sitting. It goes into every payload as
    "replayed_quiz", which ties it to the new id the quiz gets here.

    Yields the time text written. Blocks may nest, and the innermost wins."""
    stamp = _origin_text(original_time)
    _REPLAY_ORIGIN.append((stamp, origin, quiz_id))
    try:
        yield stamp
    finally:
        _REPLAY_ORIGIN.pop()


def replaying():
    """The original time given to the replay_origin() block around this call, or None."""
    return _REPLAY_ORIGIN[-1][0] if _REPLAY_ORIGIN else None


def _new_origin(home, state, now):
    """The origin of a new event, an id for the action it records that stays the same wherever
    the event is copied: where it was written, its seq and its time, as
    d4k9x2m7pq-41-20261221T150000Z.

    The first part is this device's id in a linked folder, else the state's "folder". It keeps
    the events of two devices that go on from the same record apart, which may have the same seq
    and second. Two unlinked folders copied by hand (not by an import) share it, so their events
    get the same origin only at the same seq in the same second."""
    link = _as_dict(_read_json(os.path.join(home, SYNC_DIR, SYNC_LINK_FILE)))
    device = link.get("device")
    source = device if isinstance(device, str) and device else state["folder"]
    return "%s-%d-%s" % (source, state["seq"], _compact_time(now))


def _origin_text(original_time):
    if hasattr(original_time, "astimezone") and hasattr(original_time, "isoformat"):
        when = original_time if original_time.tzinfo is not None \
            else original_time.replace(tzinfo=timezone.utc)
        return clock.iso(when)
    if isinstance(original_time, str) and clock.parse_iso(original_time.strip()) is not None:
        return original_time.strip()
    raise ValueError("replay_origin needs the replayed action's original time, as a datetime "
                     "or ISO time text, not %r" % (original_time,))


def record_curriculum_upgrade(home, state, now=None):
    """Save the curriculum change load() noticed, on its own (for `open`, which otherwise writes
    nothing). None when there is nothing to record, else {"seq", "dirty", "removed", "from", "to",
    "concepts_kept"}."""
    if not state.get("_curriculum_changed"):
        return None
    now = now or clock.now()
    payload = _take_curriculum_change(state)
    state["seq"] = int(state.get("seq") or 0) + 1
    state["updated_at"] = clock.iso(now)
    dirty = _save(home, state, "curriculum_upgrade", payload, now)
    dirty.extend(rel for rel in _update_marker(home, curriculum=_current_curriculum()) if rel not in dirty)
    out = {"seq": state["seq"], "dirty": dirty, "removed": _take_removed(state, dirty)}
    out.update(payload)
    return out


def _take_curriculum_change(state):
    """Point the state at the current curriculum. Returns the event payload."""
    change = state.pop("_curriculum_changed", None) or _curriculum_change(state) or {}
    state["curriculum"] = _current_curriculum()
    return {"from": change.get("from"), "to": _current_curriculum(),
            "concepts_kept": len(_as_dict(state.get("concepts")))}


def _log_curriculum_upgrade(home, state, now):
    """Append the curriculum_upgrade event ahead of the event being committed. Returns the paths
    written. The commit that follows saves the snapshot; if that fails, load() replays this line
    like any other. The caller holds the save lock."""
    refuse_while_load_unfinished(home)
    _refuse_if_logged(home, int(state.get("seq") or 0) + 1)
    payload = _take_curriculum_change(state)
    state["seq"] = int(state.get("seq") or 0) + 1
    local_date = clock.today(state.get("settings"), now).isoformat()
    event = {"seq": state["seq"], "at": clock.iso(now), "date": local_date,
             "engine": constants.SKILL_VERSION, "origin": _new_origin(home, state, now),
             "type": "curriculum_upgrade", "payload": payload,
             "patch": {"concepts": {}, "curriculum": _current_curriculum()}}
    history_rel = _day_file(home, local_date)
    try:
        _append_line(os.path.join(home, history_rel),
                     json.dumps(event, ensure_ascii=False, separators=(",", ":")))
    except OSError as exc:
        raise _write_failed(exc)
    base = state.get("_base")
    if isinstance(base, dict):
        # The next event's patch is measured from the state as this event left it.
        base["curriculum"] = _current_curriculum()
        base["seq"] = state["seq"]
    return [history_rel] + _update_marker(home, curriculum=_current_curriculum())


def _update_marker(home, **notes):
    """Set each of `notes` in etta.json that the marker holds differently. Best effort, since the
    state is what counts; returns the paths written."""
    path = os.path.join(home, constants.MARKER_FILE)
    marker = _read_json(path)
    if not isinstance(marker, dict) or all(marker.get(key) == value for key, value in notes.items()):
        return []
    marker.update(copy.deepcopy(notes))
    try:
        _write_file(path, _pretty_json(marker))
    except OSError:
        return []
    return [constants.MARKER_FILE]


def _take_removed(state, dirty):
    removed = state.pop("_removed", None) or []
    return [rel for rel in removed if rel not in dirty]


WRONG_KINDS_NAMED = 3       # of the wrong values a refused save found, in its message
_PLACE_IN_A_LIST = re.compile(r"\[\d+\]")    # an entry's place in its list, in the name of a field


def wrong_kinds(state, breaking=False):
    """Plain sentences, one for each field of a state that holds the wrong kind of value by the
    record's declared shape: [] when all is well. With `breaking`, only those that stop commands."""
    return shape.problems(_without_transient(state), breaking=breaking)


def _refuse_wrong_kinds(state):
    """E_WRITE_FAILED when the change about to be saved put the wrong kind of value in a field
    the record's shape declares. That is a bug in the engine, so nothing is written.

    A wrong value that was already in the record when it was loaded (in "_base") does not stop
    the save, since the learner's next change may be the one that sets it right; `doctor` reports
    it. It is known by its value, not by the sentence alone (_the_value_itself), and wherever it
    now stands in its row (_whatever_its_place): recording a quiz moves the older entries of
    "recent" along by one."""
    found = shape.wrong_values(_without_transient(state))
    if not found:
        return
    base = state.get("_base")
    known = ({_the_value_itself(problem, value) for problem, value in shape.wrong_values(_without_transient(base))}
             if isinstance(base, dict) else ())
    new = [problem for problem, value in found if _the_value_itself(problem, value) not in known]
    if not new:
        return
    more = len(new) - WRONG_KINDS_NAMED
    raise EttaError("E_WRITE_FAILED",
                    "The change to be saved puts the wrong kind of value in the record: %s%s."
                    % ("; ".join(new[:WRONG_KINDS_NAMED]), "; and %d more" % more if more > 0 else ""),
                    "This is a bug in the skill's scripts. Nothing was written.")


def _the_value_itself(problem, value):
    """What tells one wrong value of a record from another: where it stands and what belongs
    there, and the value in full. shape's sentence alone names every table "a table" and a long
    text by its first characters. As JSON, 1, 1.0 and true differ."""
    try:
        told = json.dumps(value, sort_keys=True, default=repr)
    except (TypeError, ValueError):     # nothing JSON could have given: this save put it there
        told = repr(value)
    return _whatever_its_place(problem), told


def _whatever_its_place(problem):
    """A sentence of wrong_kinds, cut down to what stays the same when a change moves or copies
    the value inside its concept's row or its section: "concepts.alg_001.recent[1].date holds
    'soon', ..." becomes "concepts.alg_001 date holds 'soon', ..."."""
    field, holds, rest = problem.partition(" holds ")
    names = _PLACE_IN_A_LIST.sub("", field).split(".")
    return "%s %s%s%s" % (".".join(names[:2 if names[0] == "concepts" else 1]), names[-1], holds, rest)


def _save(home, state, event_type, payload, now):
    _refuse_wrong_kinds(state)
    with _save_lock(home):
        return _save_held(home, state, event_type, payload, now)


# What this process wrote in each lock file it holds for a whole command (writer).
_HELD_LOCKS: Set[bytes] = set()


@contextlib.contextmanager
def writer(home):
    """Hold the folder's lock file for the whole of a command that writes: taken before the
    command reads the record, released after its last write.

    A command that took the lock only for its save could write a file of its own (a quiz
    record, a lesson page) and then be refused the save because another command had saved
    meanwhile. With the lock held from the start, a second command waits LOCK_WAIT_SECONDS and is
    refused (E_BUSY) before it has read or written anything, or runs after the first has ended.

    Each save inside the block brings the lock's time up to date, so a command that saves many
    times (a replay) is not taken for one that died. A block inside another for the same folder
    does nothing. No lock is taken where there is no folder yet, or where the folder will not
    take the file (_save_lock says why the command then goes on)."""
    if not isinstance(home, str) or not os.path.isdir(home) or _holds_lock(home):
        yield
        return
    token = _take_lock(home)
    if token is not None:
        _HELD_LOCKS.add(token)
    try:
        yield
    finally:
        _HELD_LOCKS.discard(token)
        _release_lock(home, token)


def as_writer(function):
    """Decorator for a function whose first argument is the learner's folder: it runs with that
    folder's lock held (writer). For the join and the load of the shared record, which check the
    folder's files and then move others over them, so that a save made in between would be lost;
    and for the start of a sitting in a linked folder, which a chat runs with no --home, so that
    the command line holds no lock for it."""
    @functools.wraps(function)
    def held(home, *args, **kwargs):
        with writer(home):
            return function(home, *args, **kwargs)
    return held


def _holds_lock(home):
    """Whether the folder's lock file is one this process holds for a whole command. A lock that
    was taken for abandoned and replaced by another command's is not this process's any more."""
    if not _HELD_LOCKS:
        return False
    try:
        with open(os.path.join(home, LOCK_FILE), "rb") as handle:
            return handle.read() in _HELD_LOCKS
    except OSError:
        return False


@contextlib.contextmanager
def _save_lock(home):
    """Hold the folder's lock file for the length of one save, or, inside a command that holds it
    already (writer), only bring its time up to date.

    Without it, two commands that overlap could both find that nobody else has saved and then
    write the same seq, and the later state.json would lack the other's change. A command that
    finds the lock held waits LOCK_WAIT_SECONDS and is then refused (E_BUSY).

    A learner is never locked out. A lock older than LOCK_ABANDONED_SECONDS was left by a command
    that died, and is removed. Where the lock file cannot be made, or an abandoned one cannot be
    removed, the save goes ahead without a lock: the check in _save_held still catches most
    overlaps, and `doctor` reports the rest (repeated_seqs)."""
    if _holds_lock(home):
        try:
            os.utime(os.path.join(home, LOCK_FILE), None)
        except OSError:
            pass
        yield
        return
    token = _take_lock(home)
    try:
        yield
    finally:
        _release_lock(home, token)


def _take_lock(home):
    """Make the lock file. Returns the text written in it, or None when the save goes ahead without one."""
    path = os.path.join(home, LOCK_FILE)
    token = ("%d %s\n" % (os.getpid(), os.urandom(8).hex())).encode("ascii")
    try:
        os.makedirs(home, exist_ok=True)
    except OSError:
        return None                  # the write that follows reports a folder that cannot be used
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            pass
        except OSError:
            # Windows answers "permission denied" while a lock just removed is still going away.
            if not os.path.lexists(path):
                return None          # no lock file can be made in this folder
        else:
            try:
                os.write(handle, token)
            except OSError:
                token = None
            finally:
                os.close(handle)
            if token is None and _remove(path) is False:
                _date_as_abandoned(path)     # an empty lock would not be known as ours when the save ends
            return token
        age = _lock_age(path)
        if age is not None and age > LOCK_ABANDONED_SECONDS:
            _remove(path)
            if os.path.lexists(path):
                return None          # it cannot be cleared: saving without a lock beats never saving
            continue
        if time.monotonic() >= deadline:
            raise _busy_saving()
        time.sleep(LOCK_RETRY_SECONDS)


def _busy_saving():
    return EttaError("E_BUSY", "Another Etta command is saving to the learner's record right now, "
                     "so nothing was saved.",
                     "Run one Etta command at a time; run status, then repeat the last step. If no "
                     "other command is running, an earlier one was cut short: wait a "
                     "minute and repeat the step (the engine then clears that command's lock itself).")


def _lock_age(path):
    """Seconds between the lock file's time and now, or None when it has gone. A time in the
    future counts as age too, so that a lock dated ahead by a wrong clock does not stay forever."""
    stamp = _mtime(path)
    return None if stamp is None else abs(time.time() - stamp)


def _release_lock(home, token):
    """Remove the lock file this command made, unless another command has replaced it since."""
    if token is None:
        return
    path = os.path.join(home, LOCK_FILE)
    try:
        with open(path, "rb") as handle:
            ours = handle.read() == token
    except OSError:
        return
    if ours and _remove(path) is False:
        _date_as_abandoned(path)


def _date_as_abandoned(path):
    """Set back the time of this command's own lock, which the folder would not let it remove, so
    that the next save does not wait for a lock that nobody holds."""
    stamp = time.time() - 2 * LOCK_ABANDONED_SECONDS
    try:
        os.utime(path, (stamp, stamp))
    except OSError:
        pass


def refuse_if_stale(home, state):
    """Refuse (E_BUSY) when another command has saved since `state` was loaded or last saved.

    For a command that writes a file of its own before its commit: called first, it stops a
    command whose save is going to be refused before that file is touched. commit makes the same
    check again. It matters for a caller that holds no lock and in a folder that takes no lock
    file; a command run from the command line holds the lock from before it read the record."""
    _wait_for_lock(home)
    _refuse_if_logged(home, int(state.get("seq") or 0) + 1)


def _wait_for_lock(home):
    """Wait while another command holds the folder's lock, and refuse (E_BUSY) as _take_lock does
    when it is still held after LOCK_WAIT_SECONDS. No lock is taken or removed."""
    if _holds_lock(home):
        return
    path = os.path.join(home, LOCK_FILE)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        age = _lock_age(path)
        if age is None or age > LOCK_ABANDONED_SECONDS:
            return
        if time.monotonic() >= deadline:
            raise _busy_saving()
        time.sleep(LOCK_RETRY_SECONDS)


def load_unfinished(home):
    """Whether a load of the shared record is half moved into this folder."""
    return os.path.lexists(os.path.join(home, SYNC_DIR, SYNC_APPLY_FILE))


def refuse_while_load_unfinished(home):
    """E_SYNC_LOAD_UNFINISHED while a load of the shared record is half moved into this folder,
    which then holds some files of that record and some of its own. What a command recorded here
    would be written over when `sync next` finishes the move, or would stop it from finishing.

    The command line asks this before most commands start. Every save asks it again, for a
    command that may run then, such as `open`."""
    if load_unfinished(home):
        raise EttaError(SYNC_LOAD_UNFINISHED,
                        "The shared record was being moved into this folder when a sync command was interrupted, "
                        "so the folder holds part of that record and part of what it had before.",
                        "Run `sync next` first: it finishes the move, and needs no call to the store for that. "
                        "Then run this command again. Nothing was changed.")


def _refuse_if_logged(home, seq):
    """E_BUSY when the history already holds an event numbered `seq`, the next this command would
    write. E_WRITE_FAILED when the newest day file is in the folder and cannot be read right now:
    the state in hand may lack that file's changes, and a save could write over them."""
    unreadable = _unreadable_day_file(home)
    if unreadable:
        raise EttaError("E_WRITE_FAILED",
                        "%s is in the learner's folder but cannot be read right now (%s), so nothing was saved: "
                        "that file holds the record's newest changes, and a save made without reading it "
                        "could write an older record over them." % unreadable,
                        "Check the folder is still connected (a synced folder may still be bringing the file "
                        "in), then run `status` and repeat the last step. Do not delete or replace the file. "
                        "If it stays unreadable, put back a copy of it from the learner's own backup or "
                        "another device; only when there is none, move it out of the Etta folder (the changes "
                        "it alone holds are then lost) and run doctor.")
    if _last_logged_seq(home) >= seq:
        # Another command has saved since this one loaded: writing would lose its change.
        raise EttaError("E_BUSY", "Another Etta command changed the learner's record while this one "
                        "was running, so nothing was saved.",
                        "Run one Etta command at a time; run status, then repeat the last step.")


def _save_held(home, state, event_type, payload, now, origin=None):
    """_save, for a caller that holds the save lock and has asked _refuse_wrong_kinds. `origin`
    is the origin the event takes when it repeats another; without it the event gets a new one.
    Returns the paths written.

    Everything that can refuse the save comes before the first write: a state that cannot be
    written as JSON, or a number in the event that JSON does not allow (E_WRITE_FAILED); a load of
    the shared record that is half moved in (E_SYNC_LOAD_UNFINISHED); a newest history file that
    cannot be read (E_WRITE_FAILED); and another command having saved first (E_BUSY).

    Then the writes, in this order: the event's line is appended to the history; the safety copies
    are kept (best effort); state.json is replaced, and read back. The history line is the point
    of no return: from then on the change is saved, because the next load replays the line onto
    the older snapshot. "_saved_seq" is set as soon as it is written, so that an error from a
    later step can say so (_failed_after_save)."""
    snapshot = copy.deepcopy(_without_transient(state))
    try:
        snapshot["checksum"] = checksum(snapshot)
    except (TypeError, ValueError) as exc:
        raise EttaError("E_WRITE_FAILED", "The state holds a value that cannot be saved: %s" % exc,
                        "This is a bug in the skill's scripts. Nothing was written.")

    # Without a known starting point (a new or rebuilt state), or when the log is known to have
    # gaps, the event records the whole state.
    base = state.get("_base")
    full = not isinstance(base, dict) or bool(state.get("_history_behind"))
    local_date = clock.today(snapshot.get("settings"), now).isoformat()
    event = {
        "seq": snapshot["seq"],
        "at": clock.iso(now),
        "date": local_date,
        "engine": constants.SKILL_VERSION,       # the version of the engine that wrote this event
        "origin": origin or _new_origin(home, snapshot, now),
        "type": event_type,
        "payload": payload or {},
        "patch": _make_patch({} if full else base, snapshot),
    }
    if full:
        event["full"] = True

    try:
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except ValueError as exc:
        # A number that is not finite in the event's own fields is not JSON.
        raise EttaError("E_WRITE_FAILED", "The event holds a value that cannot be saved: %s" % exc,
                        "This is a bug in the skill's scripts. Nothing was written.")
    data = _pretty_json(snapshot)

    history_rel = _day_file(home, local_date)
    state_path = os.path.join(home, STATE_FILE)
    refuse_while_load_unfinished(home)
    _warn_if_day_file_is_new(home, state, snapshot, history_rel)
    _refuse_if_logged(home, snapshot["seq"])
    # Nothing has been written so far. The history line is the point of no return.
    history_path = os.path.join(home, history_rel)
    try:
        _append_line(history_path, line)
    except OSError as exc:
        # The folder may have taken all of the line before it reported the failure, so the day
        # file is read back. Only a line that is there whole is an event to the next load.
        if not _holds_event(history_path, event):
            raise _write_failed(exc)
        state["_saved_seq"] = snapshot["seq"]
        raise _failed_after_save("the folder reported an error as its line was written to %s (%s), and the "
                                 "line is there whole" % (history_rel, exc))
    # A working key: which change this command has saved. Set before any later step can fail.
    state["_saved_seq"] = snapshot["seq"]
    try:
        not_kept = _keep_safety_copies(home, local_date, data)
        _write_file(state_path, data)
    except OSError as exc:
        raise _failed_after_save("state.json could not be written: %s" % exc)
    if not_kept:
        # The save stands without them, but nobody should rely on a copy that is not there.
        state.setdefault("_warnings", []).append(
            "The change was saved, but a safety copy of the record could not be written: %s. The history "
            "still holds every change. Run doctor, and check the folder if this happens again."
            % "; ".join("%s (%s)" % item for item in not_kept))
    written = _read_snapshot(state_path)
    if written is None or written["checksum"] != snapshot["checksum"]:
        raise _failed_after_save("state.json did not read back as it was written")

    state["_base"] = snapshot
    state.pop("_history_behind", None)
    written = [history_rel, STATE_FILE]
    if state.pop("_format_raised", None):
        # This save wrote what the steps of UPGRADES changed: the marker follows the state.
        written.extend(_update_marker(home, schema_version=snapshot.get("schema_version")))
    return written


def _warn_if_day_file_is_new(home, state, snapshot, history_rel):
    """Warn when the save about to be made starts a new day file for a day on which the record
    has already changed."""
    base = state.get("_base")
    before = _as_dict(_as_dict(base).get("activity")).get("last_event_at") if isinstance(base, dict) else None
    last_day = clock.parse_iso(before)
    if (last_day is not None and not os.path.exists(os.path.join(home, history_rel))
            and clock.today(snapshot.get("settings"), last_day).isoformat() == history_rel[-16:-6]):
        # Most likely a working copy made without today's file. Copying the new file back would
        # replace the day's earlier events.
        state.setdefault("_warnings", []).append(
            "%s was started new, but the record already changed earlier on %s: if this is a working "
            "copy, add this file's new lines to the end of the learner's own %s instead of copying "
            "it over (that file holds the day's earlier events)." % (history_rel, history_rel[-16:-6],
                                                                     history_rel))


def repeated_seqs(home):
    """Seqs that more than one history event carries, in order (two commands saved at once)."""
    seen, repeated = set(), []
    for path in _history_files(home):
        for event in _events_in(path):
            if event["seq"] in seen and event["seq"] not in repeated:
                repeated.append(event["seq"])
            seen.add(event["seq"])
    return sorted(repeated)


def _last_logged_seq(home):
    """The highest seq in the newest day file (-1 when there is none)."""
    newest = _newest_day_file(home)
    if newest is None:
        return -1
    return max((event["seq"] for event in _events_in(newest)), default=-1)


def _newest_day_file(home):
    """The path of the newest history day file, or None when the folder holds none."""
    files = [path for path in _history_files(home) if _DAY_FILE.match(os.path.basename(path))]
    return files[-1] if files else None


def _unreadable_day_file(home):
    """(the newest day file's relative path, the error) when that file is in the folder and
    cannot be opened for reading, else None (also for a link to nowhere)."""
    newest = _newest_day_file(home)
    if newest is None or not os.path.isfile(newest):
        return None
    try:
        open(newest, "rb").close()
    except OSError as exc:
        return os.path.relpath(newest, home).replace(os.sep, "/"), exc
    return None


def _day_file(home, local_date):
    """The day file the next event goes in: today's, or the newest one if that is later.

    The learner's date can move back (a new time zone, a corrected clock). Appending to an older
    file then would leave the files out of seq order, and the check that nobody else has saved
    (_last_logged_seq) reads only the newest file. The event still carries its own date."""
    newest = None
    for path in reversed(_history_files(home)):
        name = os.path.basename(path)
        if _DAY_FILE.match(name):
            newest = name[:-len(".jsonl")]
            break
    day = max(local_date, newest or local_date)
    return "%s/%s/%s.jsonl" % (HISTORY_DIR, day[:7], day)


def _write_failed(detail):
    """The E_WRITE_FAILED error for a write the folder refused. Its advice holds whichever write
    failed: a change whose history line was written is restored by the next load."""
    return EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: %s" % detail,
                     "Check the folder is still connected and writable, then run `status` before "
                     "repeating the last step: a change already in the history log is restored on the next load.")


def _failed_after_save(what):
    """The E_WRITE_FAILED error for a save stopped after its history line was written: the change
    is saved, and `what` says which later step failed."""
    return EttaError("E_WRITE_FAILED", "The change is saved, in the history log, but %s." % what,
                     "The learner's record holds this change (\"saved\": true): the next load restores it "
                     "from the history log. Check the folder is still connected and writable, then run "
                     "`status` and read back what was saved before you repeat anything.")


def _holds_event(path, event):
    """Whether the day file at `path` holds `event` as a whole line, known by its seq and origin.
    A file that cannot be read gives no: the error then does not say "saved"."""
    return any(found["seq"] == event["seq"] and found.get("origin") == event["origin"]
               for found in _events_in(path))


def _keep_safety_copies(home, local_date, new_data):
    """Write the daily backup and state.json.bak. Best effort: a failure here never blocks a
    save. Returns [(relative path, the error)] for each copy that could not be written."""
    old_data = None
    state_path = os.path.join(home, STATE_FILE)
    if _read_snapshot(state_path) is not None:   # never let a damaged file replace a good copy
        try:
            with open(state_path, "rb") as handle:
                old_data = handle.read()
        except OSError:
            old_data = None
    not_kept = []
    backup_rel = "%s/state-%s.json" % (BACKUPS_DIR, local_date)
    try:
        backup = os.path.join(home, *backup_rel.split("/"))
        if not os.path.exists(backup):
            _write_file(backup, old_data if old_data is not None else new_data)
            for rel in _backup_paths(home)[constants.BACKUPS_KEPT:]:
                _remove(os.path.join(home, rel))
    except OSError as exc:
        not_kept.append((backup_rel, exc))
    try:
        if old_data is not None:
            _write_file(os.path.join(home, BAK_FILE), old_data)
    except OSError as exc:
        not_kept.append((BAK_FILE, exc))
    return not_kept


def safety_copies(home):
    """What this folder holds of the copies a save keeps beside state.json, for `doctor`:

    {"previous_snapshot": "ok", "missing" or "damaged" (state.json.bak),
     "backups": how many daily backups the folder holds,
     "newest_backup": the date of the newest ("YYYY-MM-DD"), or None when there is none,
     "newest_backup_ok": whether that one reads with a good checksum (None when there is none),
     "usable": whether at least one of these copies could restore the record}

    A missing copy is no damage: a new folder has no state.json.bak before its second save, and
    a working copy may hold neither kind."""
    bak = os.path.join(home, BAK_FILE)
    previous = "missing" if not os.path.lexists(bak) else "ok" if _read_snapshot(bak) is not None else "damaged"
    backups = _backup_paths(home)
    good = [rel for rel in backups if _read_snapshot(os.path.join(home, rel)) is not None]
    return {"previous_snapshot": previous, "backups": len(backups),
            "newest_backup": backups[0][len(BACKUPS_DIR) + len("/state-"):-len(".json")] if backups else None,
            "newest_backup_ok": (backups[0] in good) if backups else None,
            "usable": previous == "ok" or bool(good)}


def checksum(state):
    """sha256 of the canonical JSON of the state, leaving out `checksum` and transient keys."""
    body = _without_transient(state)
    body.pop("checksum", None)
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def snapshot_bytes(state):
    """The bytes a save writes to state.json for this state as it was loaded or last saved. The
    export carries them in place of a state.json that is damaged, missing or behind."""
    base = state.get("_base")
    snapshot = copy.deepcopy(_without_transient(base if isinstance(base, dict) else state))
    snapshot["checksum"] = checksum(snapshot)
    return _pretty_json(snapshot)


def _without_transient(state):
    return {key: value for key, value in state.items() if not key.startswith("_")}


def _pretty_json(obj):
    text = json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
    return (text + "\n").encode("utf-8")


def _write_file(path, data):
    _write_file_at(path, data, None)


def _temporary_path(path):
    """A name for the temporary file a write of `path` goes through, beside it. It is new every
    time, because two commands that overlap must never write through one temporary file. It ends
    in ".tmp", which is never carried or exported (partkeys).

    The exception is a folder that lets nothing be removed or renamed: when "<path>.tmp" is there
    and cannot be removed, it is used again, to keep the leftovers few. Such a folder never
    renames the file into place, so sharing the name does no harm (_write_file_at)."""
    fixed = path + ".tmp"
    if os.path.isfile(fixed) and not os.path.islink(fixed) and _remove(fixed) is False:
        return fixed
    return "%s.%d-%s.tmp" % (path, os.getpid(), os.urandom(4).hex())


def _append_line(path, line):
    """Append one line to a history day file, flushed to disk."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = line.encode("utf-8") + b"\n"
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                # The last write was cut short. A new line keeps this event off the torn one.
                data = b"\n" + data
    with open(path, "ab") as handle:
        handle.write(data)
        _flush(handle)


def _flush(handle):
    handle.flush()
    try:
        os.fsync(handle.fileno())
    except OSError:
        pass   # not every mounted folder supports fsync


def _remove(path):
    """Remove a file. Returns False when the file is still there because the removal was refused,
    True when it is gone (or was never there)."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _read_json(path):
    """The JSON in a file, or None when the file is missing, unreadable or not JSON."""
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def _as_dict(value):
    """The value when it is a dict, else an empty dict: for reading data that may be damaged."""
    return value if isinstance(value, dict) else {}


# --- study time ---------------------------------------------------------------------

def touch_activity(state, kind, now):
    """Estimate study time from the gap since the previous command. The gap is credited to today
    only when that command was on the same local day, and only up to a cap that depends on what
    the learner was doing (_gap_cap_seconds)."""
    activity = state.setdefault("activity", {})
    seconds = activity.setdefault("seconds", {})
    settings = state.get("settings")
    today = clock.today(settings, now)
    previous = clock.parse_iso(activity.get("last_event_at"))
    if previous is not None and clock.today(settings, previous) == today:
        gap = int((now - previous).total_seconds())
        credit = min(gap, _gap_cap_seconds(activity.get("last_event_kind")))
        if credit > 0:
            key = today.isoformat()
            seconds[key] = int(seconds.get(key, 0)) + credit
    activity["last_event_at"] = clock.iso(now)
    activity["last_event_kind"] = kind
    for day in sorted(seconds)[:-constants.ACTIVITY_DAYS_KEPT]:
        del seconds[day]


def _gap_cap_seconds(previous_kind):
    if previous_kind == "lesson_start":
        minutes = constants.GAP_CAP_LESSON_MIN
    elif previous_kind == "quiz_new":
        minutes = constants.GAP_CAP_QUIZ_MIN
    else:
        minutes = constants.GAP_CAP_DEFAULT_MIN
    return minutes * 60


def minutes_on(state, date_str):
    """Estimated study minutes on a local date, rounded to the nearest minute."""
    seconds = _as_dict(_as_dict(state.get("activity")).get("seconds")).get(str(date_str), 0)
    return (int(seconds) + 30) // 60


# --- the pending quiz and quiz records ----------------------------------------------

def read_pending(home):
    """The quiz in progress, or None when there is none or its file is unreadable
    (pending_damaged tells the two apart)."""
    pending = _read_json(os.path.join(home, PENDING_FILE))
    return pending if isinstance(pending, dict) else None


def pending_damaged(home):
    """True when a pending quiz file exists but cannot be read as a quiz (a torn write, a sync
    conflict). Its answers are lost; the caller must say so, not report "no quiz"."""
    path = os.path.join(home, PENDING_FILE)
    if not os.path.isfile(path):
        return False
    return not isinstance(_read_json(path), dict)


def write_pending(home, obj):
    """Write the quiz in progress to pending/quiz.json. Returns its relative path."""
    try:
        _write_file(os.path.join(home, PENDING_FILE), _pretty_json(obj))
    except OSError as exc:
        raise _write_failed(exc)
    return PENDING_FILE


def clear_pending(home, state=None):
    """Delete the pending quiz file. Returns the relative paths deleted. With `state`, the
    deletion is also noted there, and the next commit returns it under "removed"."""
    return _delete(home, PENDING_FILE, state)


def remove_file(home, relpath, state=None):
    """Delete a learner-facing file (same rules as write_text). Returns the relative paths
    deleted. With `state`, the deletion is also noted there for the next commit's "removed"."""
    return _delete(home, _learner_path(home, relpath), state)


def _delete(home, rel, state):
    """Delete one file of the home. Returns [its path], or [] when there was none; E_WRITE_FAILED
    when the folder refuses."""
    path = os.path.join(home, *rel.split("/"))
    try:
        os.remove(path)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise EttaError("E_WRITE_FAILED", "Could not delete %s in the learner's folder: %s" % (rel, exc),
                        "Check the folder is still connected and writable, then run `status` "
                        "before repeating the last step.")
    if state is not None:
        noted = state.setdefault("_removed", [])
        if rel not in noted:
            noted.append(rel)
    return [rel]


def seal(obj):
    """Pack an object as base64(zlib(json)), so that a quiz's answer key is not read by accident
    when the pending file is opened or printed. It is not encryption."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")


def unseal(text):
    """What seal() packed, or E_PENDING_CORRUPT when the text is not something seal() wrote or
    unpacks to more than SEALED_MAX_BYTES (no more than that is ever unpacked)."""
    try:
        unpacker = zlib.decompressobj()
        data = unpacker.decompress(base64.b64decode(text), SEALED_MAX_BYTES + 1)
        if len(data) > SEALED_MAX_BYTES or not unpacker.eof:
            raise ValueError("too large, or cut short")     # a stream read this way ends early in silence
        return json.loads(data.decode("utf-8"))
    except (TypeError, ValueError, zlib.error):
        raise EttaError("E_PENDING_CORRUPT", "The pending quiz's sealed answer key cannot be read.",
                        "Discard it with `quiz discard` and write a fresh quiz.")


def quiz_record_bytes(record: typed.QuizRecord) -> bytes:
    """The bytes save_quiz_record writes for this record, for telling whether a file already in
    the folder holds the same one."""
    return _pretty_json(record)


def save_quiz_record(home, record: typed.QuizRecord):
    """Write quizzes/YYYY-MM/<quiz_id>.json. Returns the relative paths written."""
    rel = _quiz_record_path(record.get("quiz_id"))
    try:
        _write_file(os.path.join(home, rel), quiz_record_bytes(record))
    except OSError as exc:
        raise _write_failed(exc)
    return [rel]


def quiz_id_order(quiz_id):
    """The key that sorts quiz ids into the order their quizzes were opened.

    An id is q-<date>-<time>-<name>, and a second quiz with the same id gets "-2" after it, then
    "-3" (quizflow._new_quiz_id). As text "-10" comes before "-2", so the key is the id without
    its number, then the number (1 for the id that has none). Quizzes with different names opened
    in one second sort by name: their ids do not say which was first (quiz_ids_on asks the history)."""
    head, dash, last = quiz_id.rpartition("-")
    if dash and head.count("-") >= 3 and last.isascii() and last.isdigit():
        return (head, int(last))
    return (quiz_id, 1)


def quiz_ids_on(home, day):
    """Ids of the quizzes recorded on the local day `day` (a date), in the order they were opened.

    An id carries the day its quiz was opened, and a quiz may be recorded on a later day (a
    sitting past midnight, answers judged at the next sitting). So the records of quizzes opened
    on `day` and on the QUIZ_LOOKBACK_DAYS before it are read, and each record's own "date"
    decides; one without a date, or unreadable, counts on the day in its id. A quiz opened
    earlier than that is found through the day's recording events (_recorded_in_history). One
    whose id carries a later day than `day` (the learner's date moved back in between) is not found.

    The order is by the second the quiz was opened in. Quizzes opened in the same second (a
    replayed sitting stamps all its events in one) are told apart by the seq of their recording
    events, since one quiz is open at a time, and then by quiz_id_order."""
    wanted = day.isoformat()
    first_read = (day - timedelta(days=QUIZ_LOOKBACK_DAYS)).strftime("q-%Y%m%d-")
    seqs = _recorded_in_history(home, wanted)

    def order(quiz_id):
        seq = seqs.get(quiz_id)
        known = type(seq) is int
        return (quiz_id[:len("q-YYYYMMDD-HHMMSS")], not known, seq if known else 0, quiz_id_order(quiz_id))
    out = []
    for quiz_id in sorted(seqs, key=order):
        if quiz_id[:len(first_read)] >= first_read:
            continue            # opened on or after the first day read below
        record = _read_json(os.path.join(home, _quiz_record_path(quiz_id)))
        if isinstance(record, dict) and record.get("date") == wanted:
            out.append(quiz_id)
    for back in range(QUIZ_LOOKBACK_DAYS, -1, -1):
        opened = day - timedelta(days=back)
        stamp = opened.strftime("%Y%m%d")
        folder = os.path.join(home, QUIZZES_DIR, "%s-%s" % (stamp[:4], stamp[4:6]))
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        ids = [name[:-len(".json")] for name in names if name.endswith(".json")]
        # By the ids, not by the file names: ".json" sorts after the "-2" of a second quiz.
        for quiz_id in sorted((quiz_id for quiz_id in ids
                               if quiz_id.startswith("q-%s-" % stamp) and _QUIZ_ID.match(quiz_id)),
                              key=order):
            name = quiz_id + ".json"
            record = _read_json(os.path.join(folder, name))
            recorded = record.get("date") if isinstance(record, dict) else None
            if (recorded if isinstance(recorded, str) else opened.isoformat()) == wanted:
                out.append(quiz_id)
    return out


def _recorded_in_history(home, wanted):
    """{quiz id: the seq of its recording event} for the quizzes that the recording events dated
    `wanted` ("YYYY-MM-DD") name. Day files before that date are not read: an event is in the
    file of its own date or a later one (_day_file).

    A "placement" event does not name its quiz. When the day holds one, every placement check on
    record is returned with None for its seq, and quiz_ids_on keeps the one dated that day."""
    ids, placed = {}, False
    for path in _history_files(home):
        name = os.path.basename(path)
        if _DAY_FILE.match(name) and name[:len(wanted)] < wanted:
            continue
        for event in _events_in(path):
            if event.get("date") != wanted:
                continue
            placed = placed or event.get("type") == "placement"
            quiz_id = _as_dict(event.get("payload")).get("quiz_id")
            if event.get("type") in RECORDING_EVENTS and isinstance(quiz_id, str) and _QUIZ_ID.match(quiz_id):
                ids.setdefault(quiz_id, event.get("seq"))
    if placed:
        for quiz_id in _placement_record_ids(home):
            ids.setdefault(quiz_id, None)
    return ids


def _placement_record_ids(home):
    """The ids of the placement checks this folder holds a record of."""
    ids = set()
    root = os.path.join(home, QUIZZES_DIR)
    for month in _names_in(root):
        for name in _names_in(os.path.join(root, month)):
            quiz_id = name[:-len(".json")]
            if name.endswith(".json") and _QUIZ_ID.match(quiz_id) and quiz_id.split("-", 3)[3].startswith("placement"):
                ids.add(quiz_id)
    return ids


def _names_in(folder):
    try:
        return sorted(os.listdir(folder))
    except OSError:
        return []


def load_quiz_record(home, quiz_id) -> typed.QuizRecord:
    """A recorded quiz by its id. E_UNKNOWN_QUIZ when this folder holds no record of it, or one
    that fails the read check (quiz_record_fault); the message says which. So a reader never meets
    a record that lacks what it reads, and never another quiz's."""
    rel = _quiz_record_path(quiz_id)
    path = os.path.join(home, rel)
    record = _read_json(path)
    fault = quiz_record_fault(record, quiz_id)
    if fault is None:
        return cast(typed.QuizRecord, record)
    if not os.path.lexists(path):
        raise EttaError("E_UNKNOWN_QUIZ", "No recorded quiz with the id %s in this folder." % quiz_id,
                        "Use the quiz_id returned by `quiz record`; if you are working on a copy, copy "
                        "that quiz's record (%s) from the learner's folder first." % rel)
    raise EttaError("E_UNKNOWN_QUIZ",
                    "The record of the quiz %s in this folder (%s) is damaged: %s." % (quiz_id, rel, fault),
                    "Put a good copy of that one file in its place, from an earlier complete export (unzip "
                    "the export and copy the file) or from another device, then run doctor. Until then "
                    "this quiz cannot be reviewed or corrected; the learner's progress and schedule are "
                    "not affected. Do not edit the file by hand. Nothing was changed.")


# The fields every reader of a quiz record takes for granted, each with its kind of value. The
# log is not among them: a record that has lost it only cannot be corrected or replayed
# (quizlog.has_log).
_QUIZ_RECORD_NEEDS = (("kind", str), ("title", str), ("date", str), ("questions", list), ("results", list),
                      ("score", dict), ("passed", bool), ("review", list))
_QUIZ_SCORE_NUMBERS = ("correct", "total", "percent")


def quiz_record_fault(record, quiz_id):
    """What stops `record` (the content of the record file of the quiz `quiz_id`) from being read
    as that quiz's record: a few words for a message, or None when nothing does.

    This is the one read check of a quiz record. load_quiz_record refuses a record that fails it,
    `doctor` and the export call it damage (quiz_record_problem), and a save to the shared record
    holds its week back (syncsave.kept_shared).

    Checked: the record names this quiz; the fields of _QUIZ_RECORD_NEEDS are there, each of its
    kind; the score's three numbers do not contradict one another; every question has an id;
    every result has a verdict and a score and names a question of the record; every entry of the
    review is an object. Other fields are not looked at, so what a newer engine adds passes.

    Not checked, on purpose: whether the results give that score, or the score earns "passed".
    That is the grading's rule, and this is no second copy of it, so a record edited by hand can
    still read."""
    if not isinstance(record, dict):
        return "the file is cut short or does not hold a quiz record"
    if record.get("quiz_id") != quiz_id:
        return "it does not name this quiz: it holds another quiz's record, or no quiz's"
    for name, kind in _QUIZ_RECORD_NEEDS:
        if name not in record:
            return 'its "%s" is missing' % name
        if not isinstance(record[name], kind):
            return 'its "%s" holds the wrong kind of value' % name
    numbers = [record["score"].get(name) for name in _QUIZ_SCORE_NUMBERS]
    if any(type(number) is not int for number in numbers):
        return 'its "score" does not hold three whole numbers ("correct", "total" and "percent")'
    correct, total, percent = numbers
    if not (0 <= correct <= total and 0 <= percent <= 100 and abs(percent * total - 100 * correct) <= total):
        return 'the numbers of its "score" contradict one another'
    ids = set()
    for question in record["questions"]:
        if not isinstance(question, dict) or not isinstance(question.get("id"), str):
            return 'an entry of its "questions" is not a question with an id'
        ids.add(question["id"])
    for result in record["results"]:
        if not isinstance(result, dict) or result.get("id") not in ids:
            return 'an entry of its "results" names no question of the quiz'
        score = result.get("score", "")
        if not isinstance(result.get("verdict"), str) or isinstance(score, bool) \
                or not (score is None or isinstance(score, (int, float))):
            return 'an entry of its "results" lacks its verdict or its score'
    if not all(isinstance(entry, dict) for entry in record["review"]):
        return 'an entry of its "review" is not an entry for a question'
    return None


def quiz_record_problem(home, quiz_id):
    """What is wrong with this folder's record of a quiz: None when it reads as that quiz's
    record; "missing" when there is no such file, or `quiz_id` is not a quiz id (a working copy
    holds only the records it needs, so that alone is not damage); "unreadable" when the file
    fails quiz_record_fault."""
    try:
        path = os.path.join(home, _quiz_record_path(quiz_id))
    except EttaError:
        return "missing"
    if not os.path.lexists(path):
        return "missing"
    return None if quiz_record_fault(_read_json(path), quiz_id) is None else "unreadable"


def quiz_ids_held(home):
    """The ids of the quizzes this folder holds a record file for, in order. The files are not
    read, and one in another month's folder than its id names is left out."""
    root = os.path.join(home, QUIZZES_DIR)
    ids = []
    try:
        months = sorted(os.listdir(root))
    except OSError:
        return ids
    for month in months:
        try:
            names = sorted(os.listdir(os.path.join(root, month)))
        except OSError:
            continue
        for name in names:
            match = _QUIZ_ID.match(name[:-len(".json")]) if name.endswith(".json") else None
            if match and "%s-%s" % match.group(1, 2) == month:
                ids.append(name[:-len(".json")])
    return ids


def quiz_record_path(quiz_id):
    """Where a quiz's record is kept, relative to the home: quizzes/YYYY-MM/<quiz_id>.json
    (E_UNKNOWN_QUIZ for anything that is not a quiz id)."""
    return _quiz_record_path(quiz_id)


def _quiz_record_path(quiz_id):
    # The strict pattern keeps an id from naming a file anywhere else.
    match = _QUIZ_ID.match(str(quiz_id))
    if not match:
        raise EttaError("E_UNKNOWN_QUIZ", "%r is not a quiz id." % (quiz_id,),
                        "Quiz ids look like q-20261220-153000-alg_026.")
    return "%s/%s-%s/%s.json" % (QUIZZES_DIR, match.group(1), match.group(2), quiz_id)


# --- learner-facing files -------------------------------------------------------------

def write_text(home, relpath, text):
    """Write a learner-facing file (notes, report, chart) inside the home. Returns its relative
    path. E_BAD_PATH for a path that leaves the home, and for one in _ENGINE_OWNED."""
    rel = _learner_path(home, relpath)
    try:
        _write_file(os.path.join(home, *rel.split("/")), text.encode("utf-8"))
    except OSError as exc:
        raise _write_failed(exc)
    return rel


def _learner_path(home, relpath):
    rel = _inside_home(home, relpath)
    if rel is None or rel.split("/")[0].lower() in _ENGINE_OWNED:
        raise _bad_path(relpath)
    return rel


def _inside_home(home, relpath):
    """The cleaned relative path ("a/b.md") of a place inside the home, or None when `relpath`
    is empty, absolute, climbs out with "..", or reaches outside through a symbolic link."""
    rel = str(relpath).replace("\\", "/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    absolute = rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) is not None
    if absolute or not parts or ".." in parts:
        return None
    target = os.path.join(home, *parts)
    # realpath also catches a symlink inside the home that points out of it.
    real_home = os.path.realpath(home)
    if os.path.commonpath([real_home, os.path.realpath(target)]) != real_home:
        return None
    return "/".join(parts)


def _bad_path(relpath):
    return EttaError("E_BAD_PATH", "%r is not a place for a learner-facing file in the Etta folder." % (relpath,),
                     "Use a relative path such as lessons/algebra/notes.md.")


# --- the raw writer: files copied in whole, with their own times ------------------------

def write_raw(home, relpath, data_bytes, mtime_ns):
    """Write a file exactly as given, with its modification time set to `mtime_ns`: whole
    nanoseconds since 1970, as an integer or its decimal text, or None for the time of writing.
    Returns its relative path.

    For writing a file whole: a load from the shared record, an import, an export's zip, a sitting
    set aside. The path must stay inside the home, as for write_text, but the files the engine
    owns may be written. The bytes are not checked."""
    rel = _raw_path(home, relpath)
    if not isinstance(data_bytes, (bytes, bytearray, memoryview)):
        raise TypeError("write_raw needs the file's bytes, not %s" % type(data_bytes).__name__)
    stamp = _nanoseconds(mtime_ns)
    path = os.path.join(home, *rel.split("/"))
    try:
        _write_file_at(path, bytes(data_bytes), stamp)
    except OSError as exc:
        raise _write_failed(exc)
    return rel


def remove_raw(home, relpath):
    """Delete one file, with the path rules of write_raw. Returns [relative path], or [] when
    there was no such file. Folders are left in place, even when this empties them."""
    rel = _raw_path(home, relpath)
    path = os.path.join(home, *rel.split("/"))
    if not os.path.lexists(path):
        return []           # also when a folder on the way is missing, or is a file
    if os.path.isdir(path) and not os.path.islink(path):
        raise EttaError("E_BAD_PATH", "%r is a folder in the Etta folder, not a file." % (relpath,),
                        "Name each file to delete; a folder is never deleted in one step.")
    return _delete(home, rel, None)


def _raw_path(home, relpath):
    rel = _inside_home(home, relpath)
    if rel is None:
        raise EttaError("E_BAD_PATH", "%r is not a path inside the Etta folder." % (relpath,),
                        "Use a path relative to the Etta folder, such as quizzes/2026-12/"
                        "q-20261220-153000-alg_026.json, with no \"..\" in it. Nothing was changed.")
    return rel


def _nanoseconds(mtime_ns):
    if mtime_ns is None:
        return None
    if isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool):
        return mtime_ns
    if isinstance(mtime_ns, str) and re.match(r"^-?\d+$", mtime_ns.strip()):
        return int(mtime_ns.strip())
    raise TypeError("a modification time must be whole nanoseconds, not %r" % (mtime_ns,))


def _write_file_at(path, data, mtime_ns):
    """Write bytes through a temporary file and a rename, so that a crash leaves either the old
    file or the new one. The modification time, when one is given, is set before the file takes
    its place. Where the folder refuses the rename the file is overwritten in place instead, and
    a crash during that write can leave part of it.

    A folder that also refuses to remove the temporary file keeps one or two empty leftovers for
    each file, not a full copy for each write (_temporary_path)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = _temporary_path(path)
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            _flush(handle)
        if mtime_ns is not None:
            os.utime(tmp, ns=(mtime_ns, mtime_ns))
        try:
            os.replace(tmp, path)
        except OSError:
            # Some synced or bridged folders refuse a rename over an existing file.
            with open(path, "wb") as handle:
                handle.write(data)
                _flush(handle)
            if mtime_ns is not None:
                os.utime(path, ns=(mtime_ns, mtime_ns))
    finally:
        if _remove(tmp) is False:    # gone already when the rename worked
            _keep_one_leftover(tmp, path + ".tmp")


def _keep_one_leftover(tmp, fixed):
    try:
        open(tmp, "wb").close()
        if not os.path.lexists(fixed):
            open(fixed, "wb").close()
    except OSError:
        pass


# --- an import in progress ----------------------------------------------------------------

def begin_import_journal(home, journal):
    """Write .etta-import-journal, the list of an import that is about to write its first file.
    transfer._journal_for says what `journal` holds. The folder still loads while only the list
    is there."""
    try:
        _write_file(os.path.join(home, IMPORT_JOURNAL_FILE),
                    _pretty_json(dict(journal, app="Etta", kind="import-journal")))
    except OSError as exc:
        raise _write_failed(exc)


def import_journal(home):
    """The list begin_import_journal left in the folder, or None when there is none. A list that
    cannot be read gives an empty dict: the file being there says that an import began."""
    path = os.path.join(home, IMPORT_JOURNAL_FILE)
    if not os.path.lexists(path):
        return None
    return _as_dict(_read_json(path))


def end_import_journal(home):
    """Remove .etta-import-journal. Returns [its name], or [] when there was none;
    E_WRITE_FAILED when the folder refuses."""
    return _delete(home, IMPORT_JOURNAL_FILE, None)


def begin_import(home, note):
    """Mark the folder as holding an import in progress: write .etta-importing. Called just before
    the import removes the folder's own record; until end_import, load refuses the folder.

    `note` holds "file" (the export's file name), "created_at" (when its learner's record began)
    and, from 1.16, "archive" (the digest that tells this export from every other) and
    "own_history" (the SHA-256 of each history file the fresh folder held of its own)."""
    try:
        _write_file(os.path.join(home, IMPORT_MARK_FILE),
                    _pretty_json(dict(note, app="Etta", kind="import-in-progress")))
    except OSError as exc:
        raise _write_failed(exc)


def unfinished_import(home):
    """The note begin_import left in a folder whose import has not ended, or None when no import
    is in progress there. A note that cannot be read gives an empty dict."""
    path = os.path.join(home, IMPORT_MARK_FILE)
    if not os.path.lexists(path):
        return None
    return _as_dict(_read_json(path))


def end_import(home):
    """Remove .etta-importing, once the import's own event is saved. E_WRITE_FAILED when the
    folder refuses, and load then still refuses the folder."""
    _delete(home, IMPORT_MARK_FILE, None)


def slug(text):
    """A short lowercase file-name-safe version of a title: "Slope & Intercept" -> "slope-intercept"."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    out = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    return out[:SLUG_MAX_CHARS].strip("-") or "untitled"
