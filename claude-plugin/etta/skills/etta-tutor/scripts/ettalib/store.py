"""The learner's data folder (an "Etta home"), and the only code that writes the record in it.

  etta.json            marks the folder as an Etta home
  state.json           the current state, with a checksum
  state.json.bak       the state before the last save
  history/YYYY-MM/YYYY-MM-DD.jsonl    append-only log, one event per line
  backups/state-YYYY-MM-DD.json       the state before each day's first save
  pending/quiz.json, quizzes/YYYY-MM/<quiz id>.json    the quiz in progress; the recorded quizzes

Every event carries a patch, so `load` can finish a save that was cut short after its history line. Keys of the
state that start with "_" are working notes and are never saved.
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
# The engine neither creates nor reads this file. The export, the import and the sync modules carry it.
ARCHIVE_DIR = partkeys.ARCHIVE_DIR
ARCHIVE_FILE = ARCHIVE_DIR + "/history.jsonl"
SYNC_DIR = partkeys.SYNC_DIR
# In SYNC_DIR while a load of the shared record is half moved into the folder. Must match syncstate.
SYNC_APPLY_FILE = "apply.json"
SYNC_LOAD_UNFINISHED = "E_SYNC_LOAD_UNFINISHED"
# In SYNC_DIR. Must match syncids.
SYNC_LINK_FILE = "link.json"
SLUG_MAX_CHARS = 60
# How many of the newest day files a load always reads.
TAIL_SCAN_DAY_FILES = 3
# partkeys keeps files whose names start with ".etta-" out of the shared record and the export.
LOCK_FILE = ".etta-lock"
LOCK_WAIT_SECONDS = 2.0
LOCK_RETRY_SECONDS = 0.02
LOCK_ABANDONED_SECONDS = 60.0    # a lock older than this was left by a command that died
# While this file exists, the folder holds only part of a record and load refuses it (begin_import).
IMPORT_MARK_FILE = ".etta-importing"
# Lists the files an unfinished import is adding (begin_import_journal).
IMPORT_JOURNAL_FILE = ".etta-import-journal"
QUIZ_LOOKBACK_DAYS = constants.QUIZ_LOOKBACK_DAYS
# The most a sealed text may unpack to. A pending quiz can come from an imported export, so it is not trusted.
SEALED_MAX_BYTES = 16000000
# The events that record a quiz and carry its id. A "placement" event records one without its id.
RECORDING_EVENTS = ("quiz_record", "testout_failed")

QUIZ_STYLE_DEFAULT = "sheet"
MATH_STYLE_DEFAULT = "latex"

ROW_DEFAULTS = shape.row_defaults(shape.SPARSE)

# UPGRADES[n] changes a state of data format n, in place, into format n + 1. Every format from SCHEMA_OLDEST_READ up
# to the one below SCHEMA_VERSION needs a step.
UPGRADES: Dict[int, Callable[[dict], None]] = {}

# Carried by the event itself or worked out again, so never in a patch.
_NOT_IN_PATCH = ("seq", "updated_at", "checksum")

_ENGINE_OWNED = (constants.MARKER_FILE, STATE_FILE, BAK_FILE, HISTORY_DIR, BACKUPS_DIR, "pending", ARCHIVE_DIR,
                 SYNC_DIR)

_QUIZ_ID = partkeys.QUIZ_ID
_BACKUP_NAME = re.compile(r"^state-\d{4}-\d{2}-\d{2}\.json$")
_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")


# --- finding and creating a home ----------------------------------------------

def discover(roots):
    """The Etta homes among each root, root/Etta and the root's subfolders. When there are none, the folders with an
    unfinished import instead, so that the tutor does not start a new record there."""
    homes = []
    seen = set()
    for root in roots:
        homes.extend(_homes_among(_candidate_folders(root), seen))
    if not homes:
        for root in roots:
            homes.extend(_cut_short_among(_candidate_folders(root), seen))
    return homes


def find_homes(environ=None, cwd=None, user_home=None):
    """Look for homes in $ETTA_HOME, the current folder and ~/Etta, and stop at the first of them that has any. When
    none has, look for folders with an unfinished import in the same order (discover() says why)."""
    environ = os.environ if environ is None else environ
    if cwd is None:
        try:
            cwd = os.getcwd()
        except OSError:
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
    """The folders with an unfinished import. They hold only part of a record, so no details are read from them."""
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
    return _is_home(folder)


def _is_home(folder):
    path = os.path.join(folder, constants.MARKER_FILE)
    if not os.path.isfile(path):
        return _record_without_marker(folder) is not None
    marker = _read_json(path)
    # A damaged marker still counts.
    return not isinstance(marker, dict) or marker.get("app") == "Etta"


def _record_without_marker(folder):
    """The best surviving copy of the record, or None. The order must match load()'s: init_home refuses a folder
    where this finds a copy, so load() must be able to open it."""
    for rel in [STATE_FILE, BAK_FILE] + _backup_paths(folder):
        snapshot = _read_snapshot(os.path.join(folder, rel))
        if snapshot is not None and isinstance(snapshot.get("schema_version"), int):
            return snapshot
    return _record_in_history(folder)


def _record_in_history(folder):
    """The state rebuilt from the history alone, or None when it has no whole-state ("full") event. That test rules out
    another program's history/ folder, and a working copy with only the newest day file."""
    events, _ = _read_history(folder)
    if not any(event.get("full") and isinstance(_as_dict(event.get("patch")).get("schema_version"), int)
               for event in events):
        return None
    return _state_from(events)


def _marker_for(state):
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
    """Try a write, a rename and a read-back in this folder, and leave nothing behind."""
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
        # previous_active: the study day before last_active, for a greeting after today's first change.
        "streak": {"current": 0, "longest": 0, "last_active": None, "previous_active": None},
        "activity": {"seconds": {}, "last_event_at": None, "last_event_kind": None},
        "projects": {},
    }


def new_folder_id(now):
    """An id that tells apart the events written in two copies of one record (_new_origin). It is made from the time
    alone, so that a run with a fixed clock (ETTA_NOW) can be repeated exactly."""
    return "f" + _compact_time(now)


def _compact_time(when):
    return clock.iso(when).replace("-", "").replace(":", "")


def init_home(home, settings, learner, now=None):
    """Returns the fresh state; state["_dirty"] lists the files written."""
    now = now or clock.now()
    _refuse_unfinished_import(home)
    marker_path = os.path.join(home, constants.MARKER_FILE)
    if os.path.exists(marker_path):
        raise EttaError("E_ALREADY_INITIALIZED", "This folder is already an Etta home.",
                        "Open it with `open --home` instead of running init again. For a different learner, "
                        "give init a folder of its own beside this one, such as Etta-<name>.")
    if _record_without_marker(home) is not None:
        raise EttaError("E_ALREADY_INITIALIZED",
                        "This folder holds Etta learner data but its %s marker is missing." % constants.MARKER_FILE,
                        "Open it with: open --home %s (the engine restores the marker). Never run init "
                        "over an existing record." % home)
    if os.path.exists(os.path.join(home, STATE_FILE)) or os.path.isdir(os.path.join(home, HISTORY_DIR)):
        raise EttaError("E_ALREADY_INITIALIZED",
                        "This folder holds what is left of an Etta record, but not enough to open it: no "
                        "intact state.json or backup, and no history that reaches back to its start.",
                        "Restore the folder from the learner's own backup or an export file; or, to start a "
                        "new record, run init on another, empty folder. Never run init over what is left "
                        "of a record.")
    state = new_state(settings, learner, now)
    touch_activity(state, "init", now)
    payload = {"skill_version": state["skill_version"], "curriculum": state["curriculum"]}
    dirty = _save(home, state, "init", payload, now)
    marker = _marker_for(state)
    # The marker last: a folder only counts as a home once its data is in place.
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
    """Both lists as one, newest first, with one entry per error pattern: its latest example with that quiz answer
    ("source"), the other quiz answers ("also") and how often it was seen ("count")."""
    both = [dict(m) for m in list(new) + list(old) if isinstance(m, dict)]
    out, index = [], {}
    # By date, since an old quiz's mistake can be relabeled into a pattern seen again later.
    for mistake in sorted(both, key=lambda m: str(m.get("date") or ""), reverse=True):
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
    """The quiz answers this mistake was seen in, the example's first. A mistake from a project review has none."""
    shown = mistake.get("source")
    return ([shown] if shown else []) + list(mistake.get("also") or [])


def mistake_key(mistake):
    pattern = " ".join(str(mistake.get("pattern") or "").replace("_", " ").lower().split())
    return ("pattern", pattern) if pattern else ("question", mistake.get("q"), mistake.get("date"))


def mistake_count(mistake):
    count = mistake.get("count")
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1


# --- loading and recovery -------------------------------------------------------

def load(home, finishing_import=False):
    """The learner's state: the best surviving copy, brought up to date with the history events it lacks.

    Keys that start with "_" say what was recovered and what the next save must repair. The only file a load writes is
    a missing marker. Only the import passes `finishing_import`: it must load the unfinished folder to complete it."""
    if not finishing_import:
        _refuse_unfinished_import(home)
    marker_path = os.path.join(home, constants.MARKER_FILE)
    restored = _restore_missing_marker(home, marker_path)
    _refuse_newer_schema(_read_json(marker_path))

    state, source = _best_copy(home)
    _refuse_unread_schema(state)
    state.pop("checksum", None)
    state["seq"] = int(state.get("seq") or 0)

    # Events newer than the snapshot: the last save was cut short after its history line was written.
    tail, last_logged_seq = _events_after_snapshot(home, state, source)
    for event in tail:
        _apply_event(state, event)
    _note_recovery(state, source, tail, last_logged_seq)
    _warn_if_history_unreadable(home, state)
    changed = _curriculum_change(state)
    if changed:
        state["_curriculum_changed"] = changed
    if restored:
        state["_marker_restored"] = True
    _refuse_newer_schema(state)     # a change replayed from the history may have raised the number
    # Before _upgrade, so that the next save's patch carries what the upgrade changed.
    base = copy.deepcopy(_without_transient(state))
    _upgrade(state)
    state["_base"] = base
    return state


def _refuse_unfinished_import(home):
    """Raise E_IMPORT_UNFINISHED when an import into this folder was cut short. The advice is to run it again here only
    when that can work."""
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
    """Whether the cut import left no list of its files, or a readable one for the export with this digest."""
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
    """(state, the file it came from or "history")."""
    for rel in [STATE_FILE, BAK_FILE] + _backup_paths(home):
        state = _read_snapshot(os.path.join(home, rel))
        if state is not None:
            return state, rel
    state = _rebuilt(home)
    if state.get("_log_headless"):
        # Patches applied to an empty state would look like a learner who never started.
        raise EttaError("E_STATE_UNRECOVERABLE",
                        "state.json and its backups are missing or damaged, and the history log "
                        "here does not reach back to a point the record can be rebuilt from.",
                        "If this is a working copy, copy the learner's whole history/ folder (and "
                        "state.json.bak and backups/ if present) into it and run the command again; "
                        "never init over an existing record. Otherwise restore the Etta folder from "
                        "the learner's own backup or an export file.")
    return state, "history"


def _events_after_snapshot(home, state, source):
    """(the events to apply to the copy read from `source`, the highest seq found in the history)."""
    if source == "history":
        return [], state["seq"]     # _rebuilt has already read every event
    tail, last_logged_seq = _read_tail(home, state["seq"], _mtime(os.path.join(home, source)))
    if _first_gap(tail, state["seq"]) is not None:
        # The missing changes may sit in an older file (a restored backup, a copy that reset the files' times).
        tail, last_logged_seq = _read_tail(home, state["seq"], None)
    return _replayable(state, tail), last_logged_seq


def _note_recovery(state, source, tail, last_logged_seq):
    """Note in the state's "_" keys what the load recovered. "_history_behind" makes the next save record the whole
    state, so that the history can rebuild it again."""
    if last_logged_seq > state["seq"]:
        # Changes after a gap in the log cannot be applied, but the next save must take a seq above theirs.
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
        state["_history_behind"] = True


def _warn_if_history_unreadable(home, state):
    """Warn when the newest day file cannot be read. The load goes on, since refusing would lock the learner out over
    one file, but _refuse_if_logged refuses the next save."""
    unreadable = _unreadable_day_file(home)
    if unreadable:
        state.setdefault("_warnings", []).append(
            "%s is in the folder but cannot be read right now (%s), so the record shown here may lack its "
            "newest changes, and nothing can be saved until that file reads again. Check the folder is "
            "still connected (a synced folder may still be bringing the file in), then run status again."
            % unreadable)


def _first_gap(events, after):
    """The last seq before the first gap in `events`, or None without a gap. They are in seq order and should go on
    from `after`. A repeated seq is not a gap."""
    expected = after + 1
    for event in events:
        if event["seq"] > expected:
            return expected - 1
        expected = max(expected, event["seq"] + 1)
    return None


def _replayable(state, events):
    """The events that can be applied to `state`: those before the first gap or, when a whole-state ("full") event comes
    after that gap, the last such event and those that follow it without a gap."""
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
    """{"from", "to"} when the state was last saved with another curriculum, else None. A newer version of the same
    curriculum gives None, or two devices would keep undoing each other's upgrade."""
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
    state = _rebuilt(home)
    _upgrade(state)
    return state


def _rebuilt(home):
    """The state rebuilt from the history alone, still in the data format the history was written in."""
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
        # The newest lines have no patch: their changes are lost, but their numbers are taken.
        state["_log_missing"] = int(state.get("_log_missing") or 0) + highest - state["seq"]
        state["seq"] = highest
    return state


def _state_from(events):
    state = new_state({}, {}, clock.parse_iso(events[0].get("at")) or clock.now())
    for event in events:
        _apply_event(state, event)
    missing, headless = _missing_events(events)
    if missing:
        state["_log_missing"] = missing
    if headless:
        state["_log_headless"] = True
    return state


def state_before(home, seq):
    """The state just before event `seq`, or None when the history here cannot tell it."""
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
    """(how many events are absent since the last whole-state event, whether the log has no starting point)."""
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
    """Raise E_NEWER_SCHEMA for a record in a newer data format. A record that cannot be read passes: other checks deal
    with damage."""
    version = record.get("schema_version") if isinstance(record, dict) else None
    if isinstance(version, int) and version > constants.SCHEMA_VERSION:
        raise EttaError("E_NEWER_SCHEMA",
                        "This Etta folder was written by a newer version of Etta "
                        "(data format %d; this version reads up to %d)." % (version, constants.SCHEMA_VERSION),
                        "Update the Etta tutor skill, then try again. Nothing was changed.")


def _refuse_unread_schema(state):
    """Raise for a state in a data format this version does not read. Not for the marker: it is written after the
    state, so its format may be older."""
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
    """Raise E_OLDER_SCHEMA for a home in an older data format. Called for every command but doctor and selfcheck,
    because some never load the state."""
    marker = _read_json(os.path.join(home, constants.MARKER_FILE))
    if isinstance(marker, dict) and _is_format(marker.get("schema_version")) and not older_schema(marker):
        return
    _refuse_older_schema(_record_without_marker(home))


def older_schema(record):
    version = record.get("schema_version") if isinstance(record, dict) else None
    return _is_format(version) and version < constants.SCHEMA_OLDEST_READ


def older_schema_error(what, version, go_on, say):
    """`what` names the record at the start of a sentence, `go_on` says how to start again, `say` is for the learner."""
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
    """Bring an older state up to this data format, in memory. "_format_raised" makes the next save raise the marker."""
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
    snapshot = _read_json(path)
    if not isinstance(snapshot, dict):
        return None
    try:
        good = snapshot.get("checksum") == checksum(snapshot)
    except (TypeError, ValueError):
        good = False
    return snapshot if good else None


def _backup_paths(home):
    """Newest first."""
    try:
        names = os.listdir(os.path.join(home, BACKUPS_DIR))
    except OSError:
        return []
    names = sorted((n for n in names if _BACKUP_NAME.match(n)), reverse=True)
    return [BACKUPS_DIR + "/" + name for name in names]


# --- history ----------------------------------------------------------------------

def history_paths(home):
    """Oldest first."""
    return _history_files(home)


def events_in(path):
    """A torn or damaged line is skipped."""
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
    try:
        handle = open(path, "rb")
    except OSError:
        return
    with handle:
        for event in line_events(handle):
            yield event


def line_events(lines):
    """For each line (bytes) that is not blank: its event, or None when it is torn or damaged."""
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            event = None
        yield event if isinstance(event, dict) and type(event.get("seq")) is int else None


def _tells_its_change(event):
    """Whether the event has its patch. A line without one is damaged: its change is lost, but its seq stays taken."""
    return isinstance(event.get("patch"), dict)


def check_history(home, seq):
    """Compare the folder's history with `seq`, the record's last change.

    {"events": usable events,
     "unreadable_lines": damaged lines; a save cut short leaves one, so one alone does not mean a loss,
     "missing": how many of the changes 0 to `seq` have no event here (normal in a working copy),
     "holes": how many changes are lost between lines that are here, from the last whole-state event on: damage}"""
    events, unreadable = _event_numbers(home)
    counts = history_counts(events, seq)
    return {"events": counts["events"], "unreadable_lines": unreadable, "missing": counts["missing"],
            "holes": counts["holes"]}


def history_holes(home):
    """The gaps in the history: [[first seq lost, last], ...]. `rebuild --apply` repairs them by saving a whole-state
    event."""
    return _holes_in(_event_numbers(home)[0])


def _event_numbers(home):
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
    """(seq, whether a whole-state event). The flag is None for a line without a patch."""
    return event["seq"], bool(event.get("full")) if _tells_its_change(event) else None


def _holes_in(events):
    """[[first number lost, last], ...] from the last whole-state event on. `events` are event_number pairs."""
    start = max([index for index, (_, full) in enumerate(events) if full], default=0)
    span = events[start:]
    if not span:
        return []
    told = sorted(set(number for number, full in span if full is not None))
    edges = [span[0][0] - 1] + told + [span[-1][0] + 1]
    return [[before + 1, after - 1] for before, after in zip(edges, edges[1:]) if after - before > 1]


def history_counts(events, seq):
    """check_history's counts for event_number pairs, and "newest", the highest number held (-1 for none)."""
    events = sorted(events, key=lambda event: event[0])
    last = seq if type(seq) is int else -1
    told = [number for number, full in events if full is not None]
    held = set(number for number in told if 0 <= number <= last)
    holes = sum(end - first + 1 for first, end in _holes_in(events))
    return {"events": len(told), "missing": last + 1 - len(held), "holes": holes,
            "newest": events[-1][0] if events else -1}


def _read_history(home):
    events, highest = [], -1
    for path in _history_files(home):
        for event in _events_in(path):
            highest = max(highest, event["seq"])
            if _tells_its_change(event):
                events.append(event)
    events.sort(key=lambda e: e["seq"])
    return events, highest


def _read_tail(home, newer_than, snapshot_mtime):
    """(events after seq `newer_than`, in seq order; the highest seq seen).

    Reads the newest day files and any modified after `snapshot_mtime`, or every file when that is None: a date that
    moved back or a slow synced folder can put a new event in an older file."""
    files = _history_files(home)
    chosen = set(files[-TAIL_SCAN_DAY_FILES:])
    for path in files:
        mtime = _mtime(path)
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
    """The history, oldest first. `since` is a date (events dated on or after it) or a seq (events after it)."""
    since_date, since_seq = _since(since)
    last = None
    for path in _history_files(home):
        day = os.path.basename(path)[:10]
        if since_date is not None and _DAY_FILE.match(os.path.basename(path)) and day < since_date:
            continue         # a day file only holds events dated on or before its own date
        events = sorted(_events_in(path), key=lambda e: e["seq"])
        for event in events:
            if last is not None and event["seq"] <= last:
                continue     # a duplicated or out-of-place line
            last = event["seq"]
            if since_seq is not None and event["seq"] <= since_seq:
                continue
            if since_date is not None and str(event.get("date") or "") < since_date:
                continue
            yield event


def _since(since):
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
    """The changes from `base` to `new`, for _apply_event. A section with any change is recorded whole, except
    "concepts" and the activity's "seconds", which grow long: only their changed entries are recorded, with None for a
    removed one."""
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
    """Save an already-changed `state`.

    Returns {"seq": n, "dirty": [files written], "removed": [files deleted]}, paths relative to home. state.json.bak
    and the backups are not listed: they need not be copied back from a sandbox."""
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


_REPLAY_ORIGIN: List[Tuple[str, Optional[str], Optional[str]]] = []


@contextlib.contextmanager
def replay_origin(original_time, origin=None, quiz_id=None):
    """Mark every event `commit` writes in this block as an action of an earlier sitting, run again on a newer record.

    `original_time` becomes "replayed_from"; ISO text is kept as given, to equal the original event's "at". `origin`
    is the original event's, so that a later replay can tell whether the action is already saved. `quiz_id` is the
    quiz's id in the original sitting."""
    stamp = _origin_text(original_time)
    _REPLAY_ORIGIN.append((stamp, origin, quiz_id))
    try:
        yield stamp
    finally:
        _REPLAY_ORIGIN.pop()


def replaying():
    return _REPLAY_ORIGIN[-1][0] if _REPLAY_ORIGIN else None


def _new_origin(home, state, now):
    """An id that stays the same wherever the event is copied, such as d4k9x2m7pq-41-20261221T150000Z. It begins with
    the device's or folder's id, because two copies of one record may write the same seq in the same second."""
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
    """Save the curriculum change load() noticed, as a separate event. For `open`, which otherwise writes nothing."""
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
    change = state.pop("_curriculum_changed", None) or _curriculum_change(state) or {}
    state["curriculum"] = _current_curriculum()
    return {"from": change.get("from"), "to": _current_curriculum(),
            "concepts_kept": len(_as_dict(state.get("concepts")))}


def _log_curriculum_upgrade(home, state, now):
    """Append a curriculum_upgrade event to the history, ahead of the event being committed. The save of that event
    then writes state.json. The caller holds the lock."""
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
    """Set `notes` in the marker file. A failed write is ignored, since the state is what counts. Returns the paths
    written."""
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


WRONG_KINDS_NAMED = 3
_PLACE_IN_A_LIST = re.compile(r"\[\d+\]")


def wrong_kinds(state, breaking=False):
    return shape.problems(_without_transient(state), breaking=breaking)


def _refuse_wrong_kinds(state):
    """Raise when a change puts a value of the wrong kind in the state. One that was there when the record was loaded
    does not stop the save, since a later change may repair it."""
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
    """A key that tells two wrong values apart. The problem sentence from shape cannot: it calls every table "a table"
    and cuts long text."""
    try:
        told = json.dumps(value, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        told = repr(value)
    return _whatever_its_place(problem), told


def _whatever_its_place(problem):
    """The problem sentence without the value's place in a list, which moves when a quiz is recorded:
    "concepts.alg_001.recent[1].date holds 'soon'" becomes "concepts.alg_001 date holds 'soon'"."""
    field, holds, rest = problem.partition(" holds ")
    names = _PLACE_IN_A_LIST.sub("", field).split(".")
    return "%s %s%s%s" % (".".join(names[:2 if names[0] == "concepts" else 1]), names[-1], holds, rest)


def _save(home, state, event_type, payload, now):
    _refuse_wrong_kinds(state)
    with _save_lock(home):
        return _save_held(home, state, event_type, payload, now)


# The tokens in the lock files this process holds for a whole command (writer).
_HELD_LOCKS: Set[bytes] = set()


@contextlib.contextmanager
def writer(home):
    """Hold the folder's lock for a whole command, from before it reads the record. With a lock around the save alone,
    a command could write another file (a quiz record, a lesson page) and then have its save refused."""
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
    """Decorator: run a function whose first argument is the home inside `writer`."""
    @functools.wraps(function)
    def held(home, *args, **kwargs):
        with writer(home):
            return function(home, *args, **kwargs)
    return held


def _holds_lock(home):
    """Whether the lock file is still this process's: another command may have replaced it as abandoned."""
    if not _HELD_LOCKS:
        return False
    try:
        with open(os.path.join(home, LOCK_FILE), "rb") as handle:
            return handle.read() in _HELD_LOCKS
    except OSError:
        return False


@contextlib.contextmanager
def _save_lock(home):
    """Hold the lock for one save. Inside `writer`, only renew its time, so that a long command is not taken for dead.
    A learner is never locked out: where the lock cannot be made or cleared, the save goes ahead without one."""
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
    """Returns the text written in the lock file, or None when the save goes ahead without one."""
    path = os.path.join(home, LOCK_FILE)
    token = ("%d %s\n" % (os.getpid(), os.urandom(8).hex())).encode("ascii")
    try:
        os.makedirs(home, exist_ok=True)
    except OSError:
        return None
    # Without O_BINARY, Windows writes "\r\n" and the token would never read back as this command's own.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            handle = os.open(path, flags)
        except FileExistsError:
            pass
        except OSError:
            # Windows answers "permission denied" while a lock just removed is still going away.
            if not os.path.lexists(path):
                return None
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
    """The lock's age in seconds, or None when it is gone. A time in the future counts as age too, or a lock made under
    a wrong clock would stay forever."""
    stamp = _mtime(path)
    return None if stamp is None else abs(time.time() - stamp)


def _release_lock(home, token):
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
    """Set the lock file's time back, so that the next save takes it for abandoned and does not wait. For our own lock,
    when the folder does not let it be removed."""
    stamp = time.time() - 2 * LOCK_ABANDONED_SECONDS
    try:
        os.utime(path, (stamp, stamp))
    except OSError:
        pass


def refuse_if_stale(home, state):
    """Raise E_BUSY when another command has saved since `state` was loaded. For a command that writes another file
    before its commit, in case `writer` could not take the lock."""
    _wait_for_lock(home)
    _refuse_if_logged(home, int(state.get("seq") or 0) + 1)


def _wait_for_lock(home):
    """Wait until no other command holds the lock, without taking it."""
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
    return os.path.lexists(os.path.join(home, SYNC_DIR, SYNC_APPLY_FILE))


def refuse_while_load_unfinished(home):
    """Raise when a load of the shared record is only partly moved into the folder. A change saved now would be lost
    when `sync next` finishes the move, or would stop it from finishing."""
    if load_unfinished(home):
        raise EttaError(SYNC_LOAD_UNFINISHED,
                        "The shared record was being moved into this folder when a sync command was interrupted, "
                        "so the folder holds part of that record and part of what it had before.",
                        "Run `sync next` first: it finishes the move, and needs no call to the store for that. "
                        "Then run this command again. Nothing was changed.")


def _refuse_if_logged(home, seq):
    """Raise E_BUSY when the history already holds event `seq`, the next one this command would write."""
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
        raise EttaError("E_BUSY", "Another Etta command changed the learner's record while this one "
                        "was running, so nothing was saved.",
                        "Run one Etta command at a time; run status, then repeat the last step.")


def _save_held(home, state, event_type, payload, now, origin=None):
    """Save the state. The caller holds the lock and has called _refuse_wrong_kinds. `origin` is given when the event
    repeats an earlier one. Returns the paths written.

    Once the history line is written the change is saved: the next load applies it to the older state.json. So every
    check that can refuse the save comes before that line, and state.json is written after it."""
    snapshot = copy.deepcopy(_without_transient(state))
    try:
        snapshot["checksum"] = checksum(snapshot)
    except (TypeError, ValueError) as exc:
        raise EttaError("E_WRITE_FAILED", "The state holds a value that cannot be saved: %s" % exc,
                        "This is a bug in the skill's scripts. Nothing was written.")

    # A new or rebuilt state, or a log with gaps, needs an event that records the whole state.
    base = state.get("_base")
    full = not isinstance(base, dict) or bool(state.get("_history_behind"))
    local_date = clock.today(snapshot.get("settings"), now).isoformat()
    event = {
        "seq": snapshot["seq"],
        "at": clock.iso(now),
        "date": local_date,
        "engine": constants.SKILL_VERSION,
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
        raise EttaError("E_WRITE_FAILED", "The event holds a value that cannot be saved: %s" % exc,
                        "This is a bug in the skill's scripts. Nothing was written.")
    data = _pretty_json(snapshot)

    history_rel = _day_file(home, local_date)
    state_path = os.path.join(home, STATE_FILE)
    refuse_while_load_unfinished(home)
    _warn_if_day_file_is_new(home, state, snapshot, history_rel)
    _refuse_if_logged(home, snapshot["seq"])
    # Nothing has been written so far.
    history_path = os.path.join(home, history_rel)
    try:
        _append_line(history_path, line)
    except OSError as exc:
        # The folder may have taken the whole line before it reported the failure. Then the change is saved.
        if not _holds_event(history_path, event):
            raise _write_failed(exc)
        state["_saved_seq"] = snapshot["seq"]
        raise _failed_after_save("the folder reported an error as its line was written to %s (%s), and the "
                                 "line is there whole" % (history_rel, exc))
    # Set before any later step can fail, so that its error can say the change is saved.
    state["_saved_seq"] = snapshot["seq"]
    try:
        not_kept = _keep_safety_copies(home, local_date, data)
        _write_file(state_path, data)
    except OSError as exc:
        raise _failed_after_save("state.json could not be written: %s" % exc)
    if not_kept:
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
        # Update the marker only after the state is saved: refuse_older_schema relies on it never being ahead.
        written.extend(_update_marker(home, schema_version=snapshot.get("schema_version")))
    return written


def _warn_if_day_file_is_new(home, state, snapshot, history_rel):
    """Warn when the record already changed today but the folder has no history file for today. It is most likely a
    working copy made without that file, and copying the new one back would replace the day's earlier events."""
    base = state.get("_base")
    before = _as_dict(_as_dict(base).get("activity")).get("last_event_at") if isinstance(base, dict) else None
    last_day = clock.parse_iso(before)
    if (last_day is not None and not os.path.exists(os.path.join(home, history_rel))
            and clock.today(snapshot.get("settings"), last_day).isoformat() == history_rel[-16:-6]):
        state.setdefault("_warnings", []).append(
            "%s was started new, but the record already changed earlier on %s: if this is a working "
            "copy, add this file's new lines to the end of the learner's own %s instead of copying "
            "it over (that file holds the day's earlier events)." % (history_rel, history_rel[-16:-6],
                                                                     history_rel))


def repeated_seqs(home):
    """Seqs that more than one event carries: two commands saved at once."""
    seen, repeated = set(), []
    for path in _history_files(home):
        for event in _events_in(path):
            if event["seq"] in seen and event["seq"] not in repeated:
                repeated.append(event["seq"])
            seen.add(event["seq"])
    return sorted(repeated)


def _last_logged_seq(home):
    newest = _newest_day_file(home)
    if newest is None:
        return -1
    return max((event["seq"] for event in _events_in(newest)), default=-1)


def _newest_day_file(home):
    files = [path for path in _history_files(home) if _DAY_FILE.match(os.path.basename(path))]
    return files[-1] if files else None


def _unreadable_day_file(home):
    """(the newest day file's relative path, the error) when it is there and cannot be opened, else None."""
    newest = _newest_day_file(home)
    if newest is None or not os.path.isfile(newest):
        return None
    try:
        open(newest, "rb").close()
    except OSError as exc:
        return os.path.relpath(newest, home).replace(os.sep, "/"), exc
    return None


def _day_file(home, local_date):
    """The history file for the next event: today's, or the newest one when that is later. The learner's date can move
    back, and _last_logged_seq reads only the newest file."""
    newest = None
    for path in reversed(_history_files(home)):
        name = os.path.basename(path)
        if _DAY_FILE.match(name):
            newest = name[:-len(".jsonl")]
            break
    day = max(local_date, newest or local_date)
    return "%s/%s/%s.jsonl" % (HISTORY_DIR, day[:7], day)


def _write_failed(detail):
    return EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: %s" % detail,
                     "Check the folder is still connected and writable, then run `status` before "
                     "repeating the last step: a change already in the history log is restored on the next load.")


def _failed_after_save(what):
    return EttaError("E_WRITE_FAILED", "The change is saved, in the history log, but %s." % what,
                     "The learner's record holds this change (\"saved\": true): the next load restores it "
                     "from the history log. Check the folder is still connected and writable, then run "
                     "`status` and read back what was saved before you repeat anything.")


def _holds_event(path, event):
    return any(found["seq"] == event["seq"] and found.get("origin") == event["origin"]
               for found in _events_in(path))


def _keep_safety_copies(home, local_date, new_data):
    """Write state.json.bak and, when there is none yet, the day's backup. A failure does not stop the save: returns
    [(relative path, the error)] for each copy not written."""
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
    """The condition of state.json.bak and the backups, for `doctor`. A missing copy is not damage: a new folder or a
    working copy may have none."""
    bak = os.path.join(home, BAK_FILE)
    previous = "missing" if not os.path.lexists(bak) else "ok" if _read_snapshot(bak) is not None else "damaged"
    backups = _backup_paths(home)
    good = [rel for rel in backups if _read_snapshot(os.path.join(home, rel)) is not None]
    return {"previous_snapshot": previous, "backups": len(backups),
            "newest_backup": backups[0][len(BACKUPS_DIR) + len("/state-"):-len(".json")] if backups else None,
            "newest_backup_ok": (backups[0] in good) if backups else None,
            "usable": previous == "ok" or bool(good)}


def checksum(state):
    body = _without_transient(state)
    body.pop("checksum", None)
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def snapshot_bytes(state):
    """The bytes a save writes to state.json for this state as it was loaded or last saved."""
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
    """A name for the temporary file, new each time so that two overlapping commands never write to the same one.
    partkeys keeps ".tmp" files out of the shared record and the export.

    In a folder that refuses removal, an existing "<path>.tmp" is used again, to keep the leftovers few. Sharing it does
    no harm: renames fail there too, so it never becomes the real file."""
    fixed = path + ".tmp"
    if os.path.isfile(fixed) and not os.path.islink(fixed) and _remove(fixed) is False:
        return fixed
    return "%s.%d-%s.tmp" % (path, os.getpid(), os.urandom(4).hex())


def _append_line(path, line):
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
    """False when the removal was refused, else True."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _read_json(path):
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def _as_dict(value):
    return value if isinstance(value, dict) else {}


# --- study time ---------------------------------------------------------------------

def touch_activity(state, kind, now):
    """Credit today with the time since the previous command, if that was today too, up to a cap that depends on what
    the learner was doing."""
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
    seconds = _as_dict(_as_dict(state.get("activity")).get("seconds")).get(str(date_str), 0)
    return (int(seconds) + 30) // 60


# --- the pending quiz and quiz records ----------------------------------------------

def read_pending(home):
    """The quiz in progress, or None when there is none or its file is unreadable (pending_damaged tells the two
    apart)."""
    pending = _read_json(os.path.join(home, PENDING_FILE))
    return pending if isinstance(pending, dict) else None


def pending_damaged(home):
    """Whether the file exists but cannot be read. Its answers are lost, and the caller must not report "no quiz"."""
    path = os.path.join(home, PENDING_FILE)
    if not os.path.isfile(path):
        return False
    return not isinstance(_read_json(path), dict)


def write_pending(home, obj):
    try:
        _write_file(os.path.join(home, PENDING_FILE), _pretty_json(obj))
    except OSError as exc:
        raise _write_failed(exc)
    return PENDING_FILE


def clear_pending(home, state=None):
    """Returns the paths deleted. With `state`, the next commit also returns them under "removed"."""
    return _delete(home, PENDING_FILE, state)


def remove_file(home, relpath, state=None):
    """Delete a learner-facing file, with the path rules of write_text and the reply of clear_pending."""
    return _delete(home, _learner_path(home, relpath), state)


def _delete(home, rel, state):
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
    """Pack an object so that a quiz's answer key is not read by accident. It is not encryption."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")


def unseal(text):
    try:
        unpacker = zlib.decompressobj()
        data = unpacker.decompress(base64.b64decode(text), SEALED_MAX_BYTES + 1)
        if len(data) > SEALED_MAX_BYTES or not unpacker.eof:
            raise ValueError("too large, or cut short")     # decompressobj gives no error for a stream cut short
        return json.loads(data.decode("utf-8"))
    except (TypeError, ValueError, zlib.error):
        raise EttaError("E_PENDING_CORRUPT", "The pending quiz's sealed answer key cannot be read.",
                        "Discard it with `quiz discard` and write a fresh quiz.")


def quiz_record_bytes(record: typed.QuizRecord) -> bytes:
    return _pretty_json(record)


def save_quiz_record(home, record: typed.QuizRecord):
    rel = _quiz_record_path(record.get("quiz_id"))
    try:
        _write_file(os.path.join(home, rel), quiz_record_bytes(record))
    except OSError as exc:
        raise _write_failed(exc)
    return [rel]


def quiz_id_order(quiz_id):
    """The sort key for the order quizzes were opened in. A second quiz with the same id ends in "-2", and as text
    "-10" comes before "-2"."""
    head, dash, last = quiz_id.rpartition("-")
    if dash and head.count("-") >= 3 and last.isascii() and last.isdigit():
        return (head, int(last))
    return (quiz_id, 1)


def quiz_ids_on(home, day):
    """Ids of the quizzes recorded on the local day `day` (a date), in the order they were opened.

    A quiz may be recorded on a later day than the one in its id, so each record's own "date" decides. Quizzes opened
    more than QUIZ_LOOKBACK_DAYS earlier are found through the day's recording events. Quizzes opened in the same second
    (a replayed sitting) are ordered by the seq of those events."""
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
    """{quiz id: the seq of its recording event} for the day `wanted`. A "placement" event does not name its quiz, so a
    day with one adds every placement check on record (seq None), and quiz_ids_on keeps the one of that day."""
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


# The log is not listed: a record without one can be read, but not corrected or replayed (quizlog.has_log).
_QUIZ_RECORD_NEEDS = (("kind", str), ("title", str), ("date", str), ("questions", list), ("results", list),
                      ("score", dict), ("passed", bool), ("review", list))
_QUIZ_SCORE_NUMBERS = ("correct", "total", "percent")


def quiz_record_fault(record, quiz_id):
    """What is wrong with this record, in a few words, or None. Unknown fields are allowed, since a newer engine may add
    some."""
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
    """None, "missing" (no damage by itself: a working copy holds only the records it needs) or "unreadable"."""
    try:
        path = os.path.join(home, _quiz_record_path(quiz_id))
    except EttaError:
        return "missing"
    if not os.path.lexists(path):
        return "missing"
    return None if quiz_record_fault(_read_json(path), quiz_id) is None else "unreadable"


def quiz_ids_held(home):
    """The files are not read."""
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
    """Relative to the home. E_UNKNOWN_QUIZ for anything that is not a quiz id."""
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
    """For a learner-facing file (notes, report, chart). Returns its relative path."""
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
    """The cleaned relative path, or None when it is empty, absolute, climbs out with ".." or leaves through a link."""
    rel = str(relpath).replace("\\", "/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    absolute = rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) is not None
    if absolute or not parts or ".." in parts:
        return None
    target = os.path.join(home, *parts)
    real_home = os.path.realpath(home)
    if os.path.commonpath([real_home, os.path.realpath(target)]) != real_home:
        return None
    return "/".join(parts)


def _bad_path(relpath):
    return EttaError("E_BAD_PATH", "%r is not a place for a learner-facing file in the Etta folder." % (relpath,),
                     "Use a relative path such as lessons/algebra/notes.md.")


# --- the raw writer: files copied in whole, with their own times ------------------------

def write_raw(home, relpath, data_bytes, mtime_ns):
    """Write a file exactly as given, the engine's own included. `mtime_ns` is whole nanoseconds since 1970 (an integer
    or its text), or None for the time of writing. Returns the relative path."""
    rel = _raw_path(home, relpath)
    if not isinstance(data_bytes, (bytes, bytearray, memoryview)):
        raise TypeError("write_raw needs the file's bytes, not %s" % type(data_bytes).__name__)
    stamp = _nanoseconds(mtime_ns)
    path = os.path.join(home, *rel.split("/"))
    if os.name == "nt" and re.search(r'[<>:"|?*]', rel):
        # With a ":" in the name, Windows would write to a hidden place.
        raise _write_failed('Windows takes no file name with < > : " | ? or * in it: rename %s on the device it '
                            "came from, then export or save again there" % rel)
    try:
        _write_file_at(path, bytes(data_bytes), stamp)
    except OSError as exc:
        raise _write_failed(exc)
    return rel


def remove_raw(home, relpath):
    """Delete one file, with the path rules of write_raw. An emptied folder stays."""
    rel = _raw_path(home, relpath)
    path = os.path.join(home, *rel.split("/"))
    if not os.path.lexists(path):
        return []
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
    """Write through a temporary file and a rename, so that a crash leaves the old file or the new one. Where the folder
    refuses the rename the file is overwritten in place, and a crash can leave part of it."""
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
        if _remove(tmp) is False:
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
    """Write the list of files an import is about to add. The folder still loads while only the list is there."""
    try:
        _write_file(os.path.join(home, IMPORT_JOURNAL_FILE),
                    _pretty_json(dict(journal, app="Etta", kind="import-journal")))
    except OSError as exc:
        raise _write_failed(exc)


def import_journal(home):
    """The list begin_import_journal wrote, or None when there is none. {} when it cannot be read, since the file still
    shows that an import began."""
    path = os.path.join(home, IMPORT_JOURNAL_FILE)
    if not os.path.lexists(path):
        return None
    return _as_dict(_read_json(path))


def end_import_journal(home):
    return _delete(home, IMPORT_JOURNAL_FILE, None)


def begin_import(home, note):
    """Mark the folder as holding part of a record: load refuses it until end_import.

    `note` holds "file" (the export's name), "created_at" (when its learner's record began), "archive" (the export's
    digest) and "own_history" (the SHA-256 of each history file the folder had of its own)."""
    try:
        _write_file(os.path.join(home, IMPORT_MARK_FILE),
                    _pretty_json(dict(note, app="Etta", kind="import-in-progress")))
    except OSError as exc:
        raise _write_failed(exc)


def unfinished_import(home):
    """The note begin_import left, None when there is none, or {} when it cannot be read."""
    path = os.path.join(home, IMPORT_MARK_FILE)
    if not os.path.lexists(path):
        return None
    return _as_dict(_read_json(path))


def end_import(home):
    """Remove the mark begin_import left. Call this only after the import's own event is saved."""
    _delete(home, IMPORT_MARK_FILE, None)


def slug(text):
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    out = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    return out[:SLUG_MAX_CHARS].strip("-") or "untitled"
