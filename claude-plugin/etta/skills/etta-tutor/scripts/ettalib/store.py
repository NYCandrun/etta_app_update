"""The learner's data folder: the only code that writes state and history, and the code
every command reads them through. (Two places read history lines as bytes without it and
never write them: syncsave.tip_of and replayaside, which must hash and copy the lines exactly
as they are.)

Layout of an Etta home:
  etta.json            marker that says "this folder is an Etta home"
  state.json           current snapshot, with a checksum
  state.json.bak       the snapshot before the last write
  history/YYYY-MM/YYYY-MM-DD.jsonl   append-only log, one event per line
  backups/state-YYYY-MM-DD.json      the snapshot as it stood before each day's first write
  .etta-sync/                        only in a folder linked to the shared learner record:
                                     its sync state, written by the sync modules alone
  .etta-importing                    only while an import is replacing the folder's record
                                     (see "An import in progress" below)

How a change is saved (`commit`): the event is appended to history first, then
the snapshot is replaced. Every event carries a patch, so the history alone can
rebuild the state (a line that has lost its patch is a hole in it: `_tells_its_change`).
That gives `load` four places to recover from, tried in
order: state.json, state.json.bak, the newest backup, the history. Whatever it
starts from, `load` then replays any history events newer than the snapshot,
which heals a crash that happened between the two writes.

One command that writes at a time: a command that writes in the folder holds the
lock file .etta-lock there for its whole length (`writer`: made with exclusive
create before the command reads the record, removed after its last write), so two
commands cannot both read the record and then both write. A command that finds
the lock held waits a moment and is then refused (E_BUSY) with nothing read or
written. A save made outside such a command holds the lock for the length of the
save (`commit`). A lock left behind by a command that died is removed once it is
a minute old, and a folder where the lock file cannot be made at all is saved to
without one, so a learner is never locked out.

The data format: a record names the number of the format it is in
("schema_version", in the state and in etta.json). `load` refuses a higher
number than this skill writes (E_NEWER_SCHEMA) and a lower one than it reads
(E_OLDER_SCHEMA, constants.SCHEMA_OLDEST_READ), in both cases before anything
is written. Between the two it runs the steps of UPGRADES in memory, and the
next save records what they changed, with the new number, in its patch; the
marker follows the state then (`_update_marker`).

When the skill ships a different curriculum than the one the state was last
saved with, `load` keeps every concept row (ids it does not know included) and
marks the state; the next save records a "curriculum_upgrade" event first. A
state saved with a higher version of the same curriculum (by a newer skill on
another device) is left at that version: an older skill never moves it back.

Two tools serve the shared learner record (the sync modules), never the tutor's
own commands: `write_raw` and `remove_raw` copy files in or delete them whole,
engine-owned files included, keeping each file's exact modification time; and
inside `replay_origin(original_time)` every event `commit` writes carries
"replayed_from" in its payload, marking work from another sitting replayed here.

Every event carries "origin": an id for the action it records, which stays the same
wherever the event is copied. A new event's is made from where it was written (this
device's id in a linked folder's .etta-sync/link.json, else the state's "folder"), the
event's seq and its time (`_new_origin`). An event replayed from another sitting keeps
the origin of the event it repeats (`replay_origin`), which is how a later replay knows
that work is already in the record.
The sync state of a linked folder lives in .etta-sync/, which write_text refuses.

An import in progress: an import that replaces a folder's record (transfer.import_zip)
calls `begin_import` just before it removes the folder's own record, and `end_import`
once its own event is saved. In between the file .etta-importing is in the folder, and
`load` refuses the folder (E_IMPORT_UNFINISHED): an import whose process was killed
partway has left part of a record, which must never open as if it were whole. Running
the import again in the same folder starts it over and ends it.

Files a call deletes are reported, like the files it writes, so that a tutor
working on a copy of the folder can repeat the deletion: the functions that
delete return the paths, and `commit` returns them under "removed".

Keys of `state` that start with "_" are working notes for the running script
and are never written to disk.

Where a command meets the disk. The usual shape of a command is to read the
record with `load`, change the state it was given in memory, and save it with
`commit`. These are all the functions that write to or delete from a home:

  the record itself      init_home, commit, record_curriculum_upgrade (and `load`,
                         which writes only a missing marker)
  the quiz in progress   write_pending, clear_pending
  the learner's files    save_quiz_record, write_text, remove_file
  files copied in whole  write_raw, remove_raw (the shared record and the import
                         only; never a tutor's own command)
  an import in progress  begin_import, end_import, begin_import_journal, end_import_journal
                         (the import only)

Everything else reads. `probe` writes two test files and removes them again,
and `writer` (or, outside it, a save) makes the lock file and removes it when it ends.

Two functions say what a folder holds without judging it: `check_history` (the
history set against the record's last change) and `quiz_record_problem` (one
quiz's record file). The export and `doctor` both decide through them
(transfer.record_check), so they cannot disagree about whether a record is whole.
A quiz record is read by one check, `quiz_record_fault`: `load_quiz_record` hands
no reader a record that fails it, and `quiz_record_problem` calls such a file damage.

What a reviewer should hold this module to:

  - One save is one event (`_save_held`). What can refuse it is checked first,
    and then the writes come in a fixed order: the history line, the safety
    copies (state.json.bak and the day's backup, best effort), state.json, and
    a read-back of state.json. The appended history line is the point of no
    return: once it is written the change is saved, because `load` replays it
    onto an older snapshot if a later write failed.
  - A new home's marker is written last (`init_home`), so a folder only counts
    as an Etta home once its data is in place.
  - A folder that holds .etta-importing is never loaded by a command
    (`_refuse_unfinished_import`, the first thing `load` does). Only the import
    itself loads it, to save the event that ends the import.
  - Each event takes the next seq: `commit` adds one to the state's before it
    saves (a new home's first event, "init", is seq 0). A command that finds
    that seq already in the newest history file is refused (E_BUSY) before it
    writes the event (`_refuse_if_logged`). So is one that finds that file there
    but unreadable at the moment (E_WRITE_FAILED): the state it holds may have
    been loaded without that file's changes.
  - The one case in which a `commit` appends two history lines: when `load`
    marked the state as saved with another curriculum, the
    "curriculum_upgrade" event is appended first, with a seq of its own
    (`_log_curriculum_upgrade`), and then the event being committed.
  - A file of the record, and a learner-facing file, is replaced whole or not at
    all: it is written through `_write_file_at` (a temporary file, then a
    rename; a plain overwrite only where the folder refuses the rename). The
    history is the exception: it is only ever appended to (`_append_line`).
  - A snapshot is trusted only when its checksum matches (`_read_snapshot`),
    and a damaged state.json never replaces a good safety copy.
  - Working keys never reach the disk: every snapshot and checksum is taken
    through `_without_transient`.
  - A path that comes from outside is cleaned and kept inside the home
    (`_inside_home`), and the learner-facing writers refuse the files the
    engine owns (`_ENGINE_OWNED`).

Best read in this order: the layout above and `new_state`; then `commit`,
`_save_held`, `_keep_safety_copies` and `_write_file_at` (how a change is
saved); then `load` and the four steps it calls, with `_read_tail`,
`_replayable` and `rebuild` (how a record is recovered); then `writer`, `_save_lock`
and `_take_lock` (one command that writes at a time). The rest (finding a home, concept rows, the
quiz in progress, the learner's files, the raw writer, the mark of an import in
progress) can be read on its own.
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
# archive/ is kept for the engine (_ENGINE_OWNED) although nothing writes there since 1.15:
# the import of a one-file export, which is gone, put the history it carried in ARCHIVE_FILE.
# No command reads that file; transfer and the sync modules still carry one that is found.
ARCHIVE_DIR = partkeys.ARCHIVE_DIR
ARCHIVE_FILE = ARCHIVE_DIR + "/history.jsonl"
# Where a folder linked to the shared record keeps its sync state (the link, the base it
# last loaded, a save in progress). The engine alone writes there; it is never carried.
SYNC_DIR = partkeys.SYNC_DIR
# A load of the shared record that stopped while its files were being moved into the folder
# leaves this file in SYNC_DIR until `sync next` has finished the move. The name and the error
# code are the sync modules' own, written out here so that this module imports none of them
# (tests/test_review_syncsave.py checks they agree).
SYNC_APPLY_FILE = "apply.json"
SYNC_LOAD_UNFINISHED = "E_SYNC_LOAD_UNFINISHED"
# A linked folder's link to the shared record, in SYNC_DIR: its "device" is this device's own
# id, which the origin of every event written here starts with (_new_origin). The name is the
# sync modules' own as well (tests/test_store.py checks that the two agree).
SYNC_LINK_FILE = "link.json"
SLUG_MAX_CHARS = 60
# load() replays events newer than the snapshot from the newest day files, plus
# any day file changed after the snapshot was written.
TAIL_SCAN_DAY_FILES = 3
# The file a command that writes holds from before it reads the record to its last write
# (see writer; a save outside such a command holds it for the save, see _save_lock). A name
# starting with ".etta-" is never carried or exported (partkeys).
LOCK_FILE = ".etta-lock"
LOCK_WAIT_SECONDS = 2.0          # how long a command waits for another command to finish
LOCK_RETRY_SECONDS = 0.02        # how often it looks again while it waits
LOCK_ABANDONED_SECONDS = 60.0    # a lock older than this was left by a command that died
# The file an import keeps in the folder from just before it removes the folder's own record
# until its own event is saved (begin_import, end_import). While it is there the folder holds
# part of a record, and load refuses it. Like the lock file, it is never carried or exported.
IMPORT_MARK_FILE = ".etta-importing"
# The list an import keeps in the folder from before its first file arrives until its own event
# is saved (begin_import_journal, end_import_journal): which export it is bringing in and which
# of the learner's files it is the one to put there. A folder that holds it and no mark still
# holds a record whole, and loads; the list is what lets a later import of another export take
# those files out again. No other command removes a listed file: while the folder is fresh they
# are refused, and in one that holds progress the list stops nothing and is itself removed
# (transfer.beside_cut_import, transfer.end_cut_import). Never carried or exported.
IMPORT_JOURNAL_FILE = ".etta-import-journal"
QUIZ_LOOKBACK_DAYS = constants.QUIZ_LOOKBACK_DAYS     # quiz_ids_on: the days a record file is looked for by name
# unseal: the most a sealed text may unpack to. A quiz's answer key is some tens of kilobytes;
# a sealed text that unpacks past this was not written by seal, and is refused before it can
# fill the memory (a pending quiz arrives with an imported export, like any other file).
SEALED_MAX_BYTES = 16000000
# The events that record a quiz, each of which writes its record file first
# (quizzes/YYYY-MM/<quiz_id>.json) and names the quiz in its payload.
RECORDING_EVENTS = ("quiz_record", "testout_failed")

# The two settings that are words rather than numbers (numbers live in constants.py).
QUIZ_STYLE_DEFAULT = "sheet"
MATH_STYLE_DEFAULT = "latex"

# What a concept looks like before the learner has touched it. Rows equal to
# this are not stored at all, which keeps state.json small. Read from the one table of the
# row's fields (shape.ROW, the fields marked SPARSE), in its order.
ROW_DEFAULTS = shape.row_defaults(shape.SPARSE)

# How a record of an earlier data format is brought up to this skill's: UPGRADES[n] is a
# function that changes a state of format n, in place, into one of format n + 1. `load` runs
# the steps in order, in memory (_upgrade); the next save writes the result. There must be a
# step for every format from constants.SCHEMA_OLDEST_READ up to the one below
# constants.SCHEMA_VERSION, so the number cannot be raised without deciding what happens to
# the records already written: a load that finds no step fails. A step changes the state
# only. A change to the history's or a quiz record's own form needs more than a step here.
# Empty for now: format 2 is the oldest this skill reads, and the one it writes.
UPGRADES: Dict[int, Callable[[dict], None]] = {}

# These three are carried by the event itself (seq, at) or derived, so they
# never appear in a patch.
_NOT_IN_PATCH = ("seq", "updated_at", "checksum")

# write_text() is for learner-facing files; it may not touch what the engine owns.
# (write_raw() may: it copies a whole record in.)
_ENGINE_OWNED = (constants.MARKER_FILE, STATE_FILE, BAK_FILE, HISTORY_DIR, BACKUPS_DIR, "pending", ARCHIVE_DIR,
                 SYNC_DIR)

_QUIZ_ID = partkeys.QUIZ_ID
_BACKUP_NAME = re.compile(r"^state-\d{4}-\d{2}-\d{2}\.json$")
_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")


# --- finding and creating a home ----------------------------------------------

def discover(roots):
    """Etta homes in the given folders: each root, root/Etta, and one level of subfolders.

    Only when none of them holds a home, the folders among them in which an import was cut
    short (_cut_short_among): such a folder may hold no marker and no state at all, and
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

    Looks, in this order, and stops at the first place that holds a home:
      1 $ETTA_HOME (the folder itself, or its Etta subfolder),
      2 the current folder: itself, its Etta subfolder and one level of subfolders,
      3 ~/Etta.
    Returns {"homes": [as discover()], "looked_in": [folders, in order],
    "suggest_home": $ETTA_HOME when it is set, else ~/Etta}. Whether the
    suggestion is a safe place to keep a record (it is not inside a sandbox
    whose home folder is thrown away) is for the tutor to decide.

    When none of the three places holds a home, they are looked through once more, in the
    same order, for a folder in which an import was cut short (as discover() does).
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
    """discover() entries for the folders that hold the mark of an import cut short
    (IMPORT_MARK_FILE), skipping any already in `seen`. Nothing of such a folder is read: it
    holds part of a record, so the entry names no learner and says "import_unfinished": true.
    Opening it gives E_IMPORT_UNFINISHED, with the way to finish the import."""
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
    """Does this folder hold an Etta record? Its etta.json marker says so, or, when the
    marker went missing, any copy of the record load() can recover from: state.json or
    state.json.bak with a good checksum, a daily backup, or a history that reaches back to
    a starting point (load() then restores the marker)."""
    return _is_home(folder)


def _is_home(folder):
    """is_home's rule. A folder with a marker is a home unless the marker reads as some other
    program's; a folder without one is a home when a copy of the record survives."""
    path = os.path.join(folder, constants.MARKER_FILE)
    if not os.path.isfile(path):
        return _record_without_marker(folder) is not None
    marker = _read_json(path)
    # A damaged marker still counts; a readable one must say it is Etta's.
    return not isinstance(marker, dict) or marker.get("app") == "Etta"


def _record_without_marker(folder):
    """The record of a folder whose marker is missing, as its best surviving copy tells it, or None.

    The one rule for what counts as a record without its marker. It reads the copies load()
    recovers from, in load()'s order: state.json, state.json.bak, the daily backups (newest
    first), then the history itself. init_home refuses a folder in which this finds anything
    and load() opens it, so the two never disagree about the same folder.
    """
    for rel in [STATE_FILE, BAK_FILE] + _backup_paths(folder):
        snapshot = _read_snapshot(os.path.join(folder, rel))
        if snapshot is not None and isinstance(snapshot.get("schema_version"), int):
            return snapshot
    return _record_in_history(folder)


def _record_in_history(folder):
    """The state the history log alone rebuilds, when the log is Etta's own and reaches back
    to a starting point: it holds a whole-state event (as `init` writes, and every save after
    a recovery) that names a data format. None for anything else, such as another program's
    history/ folder, or a working copy that holds only the newest day file."""
    events, _ = _read_history(folder)
    if not any(event.get("full") and isinstance(_as_dict(event.get("patch")).get("schema_version"), int)
               for event in events):
        return None
    return _state_from(events)


def _marker_for(state):
    """What etta.json holds for a home whose record is `state`. The data format it names is
    the state's own: the marker follows the state, and never says more than the state holds."""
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
    """Write a missing etta.json from the surviving record (`snapshot`, when the caller has
    already read it with _record_without_marker). Returns True when it was written."""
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
    """Can we keep data in this folder? Tries a write, a rename and a read-back.

    Leaves nothing behind: the test files are removed, and so is the folder if
    this call created it.
    """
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
        # previous_active: the study day before last_active, so a greeting can say how long
        # the learner was away even after today's first change has moved last_active on.
        "streak": {"current": 0, "longest": 0, "last_active": None, "previous_active": None},
        "activity": {"seconds": {}, "last_event_at": None, "last_event_kind": None},
        "projects": {},
    }


def new_folder_id(now):
    """A value for the state's "folder": "f" and the time the folder's record was started
    there (by init or by an import), as 20261221T150000Z. It names the folder in the origin
    of every event written while the folder is not linked to a shared record (_new_origin),
    so that two folders holding copies of one record give their events different origins.
    It is worked out from the time alone, so the same commands at the same times write the
    same record."""
    return "f" + _compact_time(now)


def _compact_time(when):
    """A time as 20261221T150000Z (UTC, whole seconds)."""
    return clock.iso(when).replace("-", "").replace(":", "")


def init_home(home, settings, learner, now=None):
    """Create a new Etta home. Returns the fresh state; state["_dirty"] lists the files written."""
    now = now or clock.now()
    # A folder in which an import was cut short holds part of a record, whatever is left of
    # it: the refusal names the import, which is what there is to finish.
    _refuse_unfinished_import(home)
    marker_path = os.path.join(home, constants.MARKER_FILE)
    if os.path.exists(marker_path):
        raise EttaError("E_ALREADY_INITIALIZED", "This folder is already an Etta home.",
                        "Open it with `open --home` instead of running init again.")
    if _record_without_marker(home) is not None:
        # Never start over on top of someone's progress just because the marker went missing.
        # The same rule as load(), so the record this refusal points to does open.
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
    # Nothing has been written so far. First the record (its first event and state.json) ...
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

    One entry per error pattern: the newest example is kept, with "count" (when
    above 1) adding up every time the pattern was seen. A mistake without a
    pattern is its own entry. The first of a pattern among `new` is the example
    kept (the caller orders `new`). At most MISTAKES_KEPT entries,
    newest first: distinct patterns are kept before repeats of one habit crowd them out.

    An entry names every quiz answer it counts (mistake_sources): "source" is the answer
    shown as its example, and "also" lists the others, newest first. Two entries that
    become one keep all of them.
    """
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
    the one shown as its example ("source") first, then the others ("also"). The quiz flow
    writes them, so that a correction can take off a row exactly what its quiz put there. A
    mistake a project review noted names no quiz, so an entry can count more sightings
    ("count") than it lists here."""
    shown = mistake.get("source")
    return ([shown] if shown else []) + list(mistake.get("also") or [])


def mistake_key(mistake):
    """What makes two stored mistakes the same entry: their error pattern, compared without
    regard to case, spacing or underscores; a mistake with no pattern is only the same as itself
    (its question and date). The one place that says so: merge_mistakes counts by it, and the
    quiz flow finds by it the entry a correction takes an answer off."""
    pattern = " ".join(str(mistake.get("pattern") or "").replace("_", " ").lower().split())
    return ("pattern", pattern) if pattern else ("question", mistake.get("q"), mistake.get("date"))


def mistake_count(mistake):
    """How many times a stored mistake's pattern has been seen: its "count" when that is a
    whole number above 0, else 1. The one place that says so, as mistake_key is."""
    count = mistake.get("count")
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1


# --- loading and recovery -------------------------------------------------------

def load(home, finishing_import=False):
    """Read the learner's state, recovering from the best surviving copy if needed.

    A folder in which an import began and did not end is refused first (E_IMPORT_UNFINISHED):
    it holds part of a record. Only the import itself passes `finishing_import`, to load the
    record it has just written and save the event that ends the import.

    Then four steps: see that the folder is an Etta home (writing a missing marker again when the
    record survives); take the best copy of the state (_best_copy); fold in the history events
    that copy lacks (_events_after_snapshot); note on the state, in working keys that are never
    saved, what was recovered and what the next save has to make good (_note_recovery). The
    only file a load ever writes is a missing marker.

    A record in a data format this skill does not read is refused before any of that is
    written: a newer one with E_NEWER_SCHEMA, an older one with E_OLDER_SCHEMA. One in an
    earlier format that it does read is brought up to this skill's as the last step, in
    memory (_upgrade)."""
    if not finishing_import:
        _refuse_unfinished_import(home)
    marker_path = os.path.join(home, constants.MARKER_FILE)
    restored = _restore_missing_marker(home, marker_path)
    _refuse_newer_schema(_read_json(marker_path))

    state, source = _best_copy(home)
    _refuse_unread_schema(state)
    state.pop("checksum", None)
    state["seq"] = int(state.get("seq") or 0)

    # Events newer than the snapshot mean the last save was cut short after the
    # history line was written. Their patches finish the job.
    tail, last_logged_seq = _events_after_snapshot(home, state, source)
    for event in tail:
        _apply_event(state, event)
    _note_recovery(state, source, tail, last_logged_seq)
    _warn_if_history_unreadable(home, state)
    changed = _curriculum_change(state)
    if changed:
        # Every row is kept, including ids this curriculum does not know; the
        # next save records the change (see commit).
        state["_curriculum_changed"] = changed
    if restored:
        state["_marker_restored"] = True
    _refuse_newer_schema(state)     # a change replayed from the history may have raised the number
    # The starting point of the next save's patch is the state as the folder holds it, taken
    # before any step of UPGRADES runs: that patch then carries what the steps changed.
    base = copy.deepcopy(_without_transient(state))
    _upgrade(state)
    state["_base"] = base
    return state


def _refuse_unfinished_import(home):
    """E_IMPORT_UNFINISHED when an import into this folder began and did not end (its process
    was killed, or a write failed partway). The folder then holds part of the record it had or
    part of the imported one, and whatever of it opens would pass for the whole record.

    The advice is to run the import again in this folder with the same file, where that can
    work: the import takes only the export the mark names by its digest ("archive", from 1.16;
    transfer._cut_import), and only beside a list that agrees with the mark or beside none
    (_import_list_agrees). A mark that names no export, as a version before 1.16 wrote it or
    one that cannot be read, lets no export in, and neither does a list that cannot be read
    or is of another export: there only the new folder is advised."""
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
    go on: there is no list (a working copy made without it), or it reads as one this version
    wrote and is of that same export. This is how transfer._journal_files reads a list, less
    its rules for each path (a list whose paths were altered by hand is refused by the import
    alone)."""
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
    """See that the folder has its marker. Returns False when the marker is there, and True
    when it was missing and has been written again from the record's best surviving copy
    (reported as "marker_restored"). E_NO_HOME when the folder holds no record at all."""
    if os.path.isfile(marker_path):
        return False
    # A record whose marker went missing is still the learner's record.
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
    state.json.bak and the daily backups (newest first) that parses with a good checksum,
    named by its relative path; failing all of those, the state the history rebuilds, named
    "history". E_STATE_UNRECOVERABLE when the history cannot rebuild it either."""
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
    """(the history events to fold onto the copy just read, in seq order; the highest seq the
    history holds). `source` is where the copy came from (_best_copy), and state["seq"] the
    last change it holds."""
    if source == "history":
        return [], state["seq"]     # rebuild() has already read every event
    tail, last_logged_seq = _read_tail(home, state["seq"], _mtime(os.path.join(home, source)))
    if _first_gap(tail, state["seq"]) is not None:
        # The newest day files skip some changes: they may sit in an older file
        # (a restored backup, a copy that reset the files' times). Read every file.
        tail, last_logged_seq = _read_tail(home, state["seq"], None)
    return _replayable(state, tail), last_logged_seq


def _note_recovery(state, source, tail, last_logged_seq):
    """Note on a state just loaded, in working keys, how it was put together: `tail` is the
    events already folded in and `last_logged_seq` the highest seq the history holds. Sets
    "_log_gap" (and moves seq past the changes that could not be applied), "_recovered_from",
    "_replayed_events" and "_history_behind", which makes the next save record the whole state."""
    if last_logged_seq > state["seq"]:
        # Changes after a hole in the log cannot be folded onto this snapshot. They are
        # reported, and the next save records the whole state after the highest seq used.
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
        # The log has lost events; the next commit records the whole state so
        # the history can rebuild everything again.
        state["_history_behind"] = True


def _warn_if_history_unreadable(home, state):
    """Add a warning to state["_warnings"] when the newest day file is in the folder and cannot
    be read right now (_unreadable_day_file). A file that cannot be read gives no events, like
    one that is not there, so the state just loaded may lack the newest changes; the load goes
    on all the same, since refusing here would lock the learner out when only that file is at
    fault. The next save is refused instead (_refuse_if_logged)."""
    unreadable = _unreadable_day_file(home)
    if unreadable:
        state.setdefault("_warnings", []).append(
            "%s is in the folder but cannot be read right now (%s), so the record shown here may lack its "
            "newest changes, and nothing can be saved until that file reads again. Check the folder is "
            "still connected (a synced folder may still be bringing the file in), then run status again."
            % unreadable)


def _first_gap(events, after):
    """The seq just after which `events` (seq order) stop following on from `after`, or None
    when they run on without a hole. A repeated seq (two commands at once) is not a hole."""
    expected = after + 1
    for event in events:
        if event["seq"] > expected:
            return expected - 1
        expected = max(expected, event["seq"] + 1)
    return None


def _replayable(state, events):
    """The events that can be folded onto the snapshot at state["seq"]: those up to the first
    hole, or, when a whole-state ("full") event comes after that hole, the last such event and
    the events that follow it up to the next hole. A whole-state event holds everything up to
    its own change, so a hole before it loses nothing, and one after it is no reason to throw
    it away."""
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
    """The id and version of the curriculum this skill ships."""
    return {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}


def _curriculum_change(state):
    """{"from", "to"} when the state was last saved with another curriculum, else None.

    A higher version of this same curriculum is not a change to record. The record was
    saved by a newer skill (on another device sharing it, say): moving it back to this
    skill's older version would undo that device's upgrade, and the newer device would
    then record the upgrade again. So the state keeps the higher version, and every
    concept row, including ids this older curriculum does not know; this skill teaches
    and saves with what it has, and the newer device finds nothing to record.
    """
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
    """The state as the history log tells it, brought up to this skill's data format like a
    state that `load` returns (not saved). Unreadable lines are skipped."""
    state = _rebuilt(home)
    _upgrade(state)
    return state


def _rebuilt(home):
    """rebuild, in the data format the history itself is in: for `load`, which takes the
    starting point of the next save's patch before it runs the steps of UPGRADES."""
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
        # The newest lines carry a number and no patch (_tells_its_change): what they changed is
        # lost to the history, and their numbers are taken, so the next save goes after them.
        state["_log_missing"] = int(state.get("_log_missing") or 0) + highest - state["seq"]
        state["seq"] = highest
    return state


def _state_from(events):
    """The state a home's events (in seq order, at least one) fold into, as rebuild() returns it."""
    state = new_state({}, {}, clock.parse_iso(events[0].get("at")) or clock.now())
    for event in events:
        _apply_event(state, event)
    # Two working keys, never saved, for a log that cannot tell the whole story.
    missing, headless = _missing_events(events)
    if missing:
        state["_log_missing"] = missing
    if headless:
        state["_log_headless"] = True
    return state


def state_before(home, seq):
    """The state as the history log tells it just before the event numbered `seq` (not saved,
    and not to be saved), or None when the log here cannot tell it: events are missing, or it
    has no starting point (a working copy that holds only part of the history).

    For finishing a change whose event is in the log and whose files were never written
    (quizflow.amend): the change is worked out again from here, exactly as it was then."""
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
    """(how many events are absent between the log's last whole-state event and its end,
    whether the log has no starting point at all).

    Earlier holes do not matter: an event marked "full" carries everything before it. A log
    with no such event and without the first event of the home has nothing to build on.
    """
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
    """_refuse_newer_schema, and E_OLDER_SCHEMA when the state names a data format older than
    this skill reads (older_schema). Only the state is asked about an older format: the
    marker follows the state, and may be a save behind it."""
    _refuse_newer_schema(state)
    _refuse_older_schema(state)


def _refuse_older_schema(state):
    """E_OLDER_SCHEMA when the state of a folder names a data format older than this skill reads."""
    if older_schema(state):
        raise older_schema_error(
            "This Etta folder", state["schema_version"],
            "To go on, run init on a new, empty folder and start a new record there.",
            "Your Etta record in this folder was made by an earlier version of Etta, and this version cannot "
            "read it. I have not changed anything in the folder, so please keep it exactly as it is. To carry "
            "on, we can start a new record in a new folder.")


def refuse_older_schema(home):
    """E_OLDER_SCHEMA when the record in this folder is in a data format older than this skill
    reads, as `load` would refuse it. Nothing is loaded for a command and nothing is written.

    For the command line, which asks before every command: a command that never loads the
    state (`chart`, `quiz review`, most `sync` commands) would otherwise read such a record
    in part, or write a file into its folder. A folder that holds no record, or none that
    reads, passes: `load` says what is wrong with it.

    The marker is asked first, since it is small and the state is not: it names the state's
    own format (_marker_for) and is raised only after the state (_save_held), so a marker of
    a format this skill reads means the state is of one too, and the state is read here only
    when the marker says older or says nothing."""
    marker = _read_json(os.path.join(home, constants.MARKER_FILE))
    if isinstance(marker, dict) and _is_format(marker.get("schema_version")) and not older_schema(marker):
        return
    _refuse_older_schema(_record_without_marker(home))


def older_schema(record):
    """Whether a state (or anything else that names its data format under "schema_version")
    is in a format older than this skill reads: a number below constants.SCHEMA_OLDEST_READ.
    One that names no number is not: other checks deal with a damaged file."""
    version = record.get("schema_version") if isinstance(record, dict) else None
    return _is_format(version) and version < constants.SCHEMA_OLDEST_READ


def older_schema_error(what, version, go_on, say):
    """The E_OLDER_SCHEMA error (returned, for the caller to raise) for a record in data format
    `version`, older than this skill reads. `what` names the record at the start of a sentence
    ("This Etta folder"), `go_on` is the sentence of the advice that says how the learner
    starts again, and `say` the words for the learner.

    Such a record is refused whole and left exactly as it is: it is never read in part,
    converted or repaired. The one refusal serves the folder (`load`), an export (transfer)
    and the shared record (the sync modules), each with its own words."""
    return EttaError(
        "E_OLDER_SCHEMA",
        "%s was made by an earlier version of Etta (data format %d), and this version does not read it "
        "(it reads data format %s)." % (what, version, _formats_read()),
        "Nothing was changed, and nothing should be: do not write to it, and do not try to convert or "
        "repair it. Tell the learner what \"say\" holds. %s Placement and test-outs bring a learner back "
        "to where they were quickly." % go_on,
        say)


def _formats_read():
    """The data formats this skill reads, in words for a message: "2", or "2 to 4"."""
    oldest, newest = constants.SCHEMA_OLDEST_READ, constants.SCHEMA_VERSION
    return str(newest) if oldest >= newest else "%d to %d" % (oldest, newest)


def _is_format(version):
    """Whether `version` is a data format number: a whole number, not true or false."""
    return isinstance(version, int) and not isinstance(version, bool)


def _upgrade(state):
    """Bring a state in an earlier data format that this skill reads up to this skill's own, in
    place: the steps of UPGRADES in order, each followed by its number. Nothing is written;
    the working key "_format_raised" makes the save that writes the result move the marker's
    number too (_save_held).

    A state already in this skill's format, one in a format this skill does not read, and one
    that names no format are left as they are. A format this skill reads with no step in the
    table is a bug in the skill's scripts (constants.SCHEMA_VERSION was raised without one):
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
    """Every day file, oldest first (the names sort by date)."""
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
    """The usable events of one JSONL file, read a line at a time. A torn or damaged line is skipped."""
    for event in _lines_in(path):
        if event is not None:
            yield event


def _lines_in(path):
    """For each line of one JSONL file that is not blank, read a line at a time: the event it
    holds, or None for a torn or damaged line. A file that cannot be opened has no lines."""
    try:
        handle = open(path, "rb")
    except OSError:
        return
    with handle:
        for event in line_events(handle):
            yield event


def line_events(lines):
    """For each history line (bytes) that is not blank: the event it holds, or None for a torn
    or damaged line. The one rule for what counts as an event, whether the lines come from a
    day file here or from a part of the shared record."""
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):   # includes a line cut off part-way through a character
            event = None
        yield event if isinstance(event, dict) and type(event.get("seq")) is int else None


def _tells_its_change(event):
    """Whether a history event says what it changed: it carries a patch. Every event the
    engine writes does, one that changes no section too (_save_held, _log_curriculum_upgrade;
    shape.EVENT). A line that reads, carries its number and has no patch is damage: its number
    is taken (no save uses it again), and the change it recorded is lost to the history.

    The one rule for it. Whatever folds events into a state leaves such a line out
    (_read_history, _read_tail), so it is a hole to `load`, to a rebuild and to state_before;
    check_history counts it as a hole; and what goes by an event's number alone still sees it
    (_last_logged_seq, repeated_seqs)."""
    return isinstance(event.get("patch"), dict)


def check_history(home, seq):
    """What this folder's history log holds, set against the record's last change `seq`
    (state["seq"]). It reads every day file and changes nothing.

    {"events": the lines that read as events and say what they changed (_tells_its_change),
     "unreadable_lines": the lines that do not read. A save cut off while it wrote its line
                         leaves one, and the next save uses the number again, so such a line
                         alone does not mean that anything is missing,
     "missing": how many of the changes 0 to `seq` have no event here: a history that starts
                late or stops early (a working copy holds part of it), and holes,
     "holes": how many changes are lost between lines that are here, from the last whole-state
              ("full") event on: the numbers skipped between two events, and the numbers of
              the lines that carry a number and no patch, the newest line included. That is
              damage, not a partial copy: a line was lost, cut or changed.}

    `rebuild` asks another question (can this history rebuild the record: _missing_events),
    and so ignores everything before the last whole-state event; "missing" does not.

    Only each event's number, and whether it is a whole-state event, is kept while the files
    are read: the export runs this check every time, on a history of any length."""
    events, unreadable = _event_numbers(home)
    counts = history_counts(events, seq)
    return {"events": counts["events"], "unreadable_lines": unreadable, "missing": counts["missing"],
            "holes": counts["holes"]}


def history_holes(home):
    """The holes check_history counts, each as [the first number skipped, the last]: the
    changes whose entries are lost between two events the history holds, from its last
    whole-state event on, in order. An empty list when there is none.

    For `rebuild --apply`, which mends such a history by saving the record as it stands with
    "_history_behind" set (the save then writes a whole-state event) and names these numbers."""
    return _holes_in(_event_numbers(home)[0])


def _event_numbers(home):
    """([(seq, whether a whole-state event)] of every history line that reads as an event, in
    seq order, how many lines do not read), each as event_number gives it."""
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
    """(seq, whether a whole-state event) of one history line that reads as an event, as
    history_counts takes it. A line that carries its number and no patch (_tells_its_change)
    has None in place of the flag: the number is taken, and it is not an event. The one place
    that says so, for a folder's day files and for the history parts of the shared record."""
    return event["seq"], bool(event.get("full")) if _tells_its_change(event) else None


def _holes_in(events):
    """[[first number lost, last]] of each run of changes that `events` (_event_numbers, in seq
    order) does not tell, from the last whole-state event on: the numbers skipped between two
    neighbors, and the numbers of the lines that carry a number and no patch (None for the
    flag), the newest line included."""
    start = max([index for index, (_, full) in enumerate(events) if full], default=0)
    span = events[start:]
    if not span:
        return []
    told = sorted(set(number for number, full in span if full is not None))
    edges = [span[0][0] - 1] + told + [span[-1][0] + 1]
    return [[before + 1, after - 1] for before, after in zip(edges, edges[1:]) if after - before > 1]


def history_counts(events, seq):
    """{"events", "missing", "holes", "newest"} of a history given as [(an event's number,
    whether it is a whole-state event)], set against the record's last change `seq`, as
    check_history describes them. "newest" is the highest number held, -1 when there is none.
    The same counting serves a folder's day files and the history parts of the shared record."""
    events = sorted(events, key=lambda event: event[0])
    last = seq if type(seq) is int else -1
    # A line without its patch (None for the flag: _event_numbers) is no event: its change is missing.
    told = [number for number, full in events if full is not None]
    held = set(number for number in told if 0 <= number <= last)
    holes = sum(end - first + 1 for first, end in _holes_in(events))
    return {"events": len(told), "missing": last + 1 - len(held), "holes": holes,
            "newest": events[-1][0] if events else -1}


def _read_history(home):
    """Returns (every event that says what it changed, in seq order; the highest seq any line
    carries, -1 if there are none). A line without its patch is left out of the events
    (_tells_its_change), and its number still counts toward the highest."""
    events, highest = [], -1
    for path in _history_files(home):
        for event in _events_in(path):
            highest = max(highest, event["seq"])
            if _tells_its_change(event):
                events.append(event)
    events.sort(key=lambda e: e["seq"])
    return events, highest


def _read_tail(home, newer_than, snapshot_mtime):
    """Events after seq `newer_than` that a snapshot may lack: (events in seq order, highest seq
    seen, on any line that carries one).

    Reads the newest TAIL_SCAN_DAY_FILES day files and any day file modified after
    the snapshot was written (`snapshot_mtime`; None reads them all). Events are
    normally appended to the newest file, but a local date that moved, or a synced
    folder that delivered an older day's file late, can put one elsewhere.
    """
    files = _history_files(home)
    chosen = set(files[-TAIL_SCAN_DAY_FILES:])
    for path in files:
        mtime = _mtime(path)
        # A file whose time cannot be read (a link to nowhere, a file that has just gone) is
        # chosen too: reading it finds no events, where comparing no time would be an error.
        if snapshot_mtime is None or mtime is None or mtime > snapshot_mtime:
            chosen.add(path)
    events, highest = [], -1
    for path in files:
        if path not in chosen:
            continue
        for event in _events_in(path):
            highest = max(highest, event["seq"])
            # A line without its patch is no event to fold in: it leaves a hole (_tells_its_change).
            if event["seq"] > newer_than and _tells_its_change(event):
                events.append(event)
    events.sort(key=lambda e: e["seq"])
    return events, highest


def _mtime(path):
    """A file's modification time in seconds, or None when it cannot be read."""
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def iter_events(home, since=None):
    """The learner's history, one event at a time, oldest first.

    For reports that look back over time (the dashboard's progress series). Memory
    stays bounded: one day file is read at a time, and a torn or damaged line is
    skipped. An event marked "full": true carries the whole set of concept rows at
    that point.

    `since` narrows the walk: a date (or "YYYY-MM-DD") yields events dated on or after
    it; a whole number yields only the events with a higher seq.
    """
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
    """Fold one history event's patch into `state`."""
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
    """What changed between two snapshots.

    Sections are recorded whole when anything in them changed. The two maps
    that grow long are recorded entry by entry instead, with null for a removed
    entry: `concepts` (per concept row) and `activity.seconds` (per day).
    """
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
    """The entries of a map that differ between `old` and `new`, by key in sorted order: the
    new value, or None for an entry that was removed. What _merge_entries undoes."""
    old, new = _as_dict(old), _as_dict(new)
    changed = {}
    for key in sorted(set(old) | set(new)):
        if key not in new:
            changed[key] = None
        elif key not in old or old[key] != new[key]:
            changed[key] = copy.deepcopy(new[key])
    return changed


def _merge_entries(target, changes):
    """Fold a patch's changed entries into `target`: None removes an entry, anything else replaces it."""
    for key, value in changes.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value


# --- saving -----------------------------------------------------------------------

def commit(home, state, event_type, payload, now=None):
    """Save an already-changed `state`. The only way state changes reach disk.

    Returns {"seq": n, "dirty": [files written], "removed": [files deleted]}, paths
    relative to home. "removed" holds what clear_pending/remove_file deleted during
    this call when they were given the state. The safety copies (state.json.bak,
    backups/) are not listed: they need not be copied back from a sandbox.

    When load() found the state saved with another curriculum, a
    "curriculum_upgrade" event is logged first, with its own seq.

    Inside replay_origin(), the event's payload also carries "replayed_from" (the
    caller's payload is copied, not changed) and, when the block names them, the
    event takes the origin of the event it repeats and its payload carries
    "replayed_quiz". The curriculum_upgrade event logged ahead of it is this skill's
    own doing, not replayed work, so it carries none of them and has an origin of its
    own.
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


# The replays under way, innermost last: (the original time, the original event's origin
# or None, the original quiz id or None) of each (see replay_origin).
_REPLAY_ORIGIN: List[Tuple[str, Optional[str], Optional[str]]] = []


@contextlib.contextmanager
def replay_origin(original_time, origin=None, quiz_id=None):
    """Mark every event `commit` writes inside this block as replayed work.

    For the replay of a sitting that could not be saved to the shared record (the
    sync modules' replay): each action of that sitting is run again, through the
    engine's own commands, on top of the newer record, and stamped with a new time.
    Inside the block, commit adds "replayed_from": <the action's original time> to
    every payload it writes, so the history shows where each event came from.

    `origin` is the "origin" of the event being repeated. Every event written inside
    the block takes it in place of an origin of its own, so the action keeps one id
    wherever it is copied or replayed, and a later replay can tell an action that
    already landed from a new one by that id alone. One action may be repeated by
    more than one event (a quiz recorded again is started, answered and recorded);
    they share the origin and differ in their type. Without `origin` (the replayed
    work has no event of its own) each event gets a new one.

    `quiz_id` is the id the quiz had in the sitting being replayed, for the events of
    a quiz: commit adds it to every payload as "replayed_quiz". A quiz started again
    gets a new quiz id, and this is what ties the two together.

    `original_time` is a datetime (one without a time zone is taken as UTC), or ISO
    time text as an event's "at" holds it, kept as given apart from surrounding spaces
    so that it compares equal to that "at". Yields the text written. Blocks may nest;
    the innermost wins, and leaving a block restores the one around it. A replay of an
    event that was itself replayed should pass that event's own "replayed_from", so
    the time of the first sitting is kept; its origin is already the first sitting's.
    """
    stamp = _origin_text(original_time)
    _REPLAY_ORIGIN.append((stamp, origin, quiz_id))
    try:
        yield stamp
    finally:
        _REPLAY_ORIGIN.pop()


def replaying():
    """The original time "replayed_from" carries inside replay_origin(), else None."""
    return _REPLAY_ORIGIN[-1][0] if _REPLAY_ORIGIN else None


def _new_origin(home, state, now):
    """The origin of a new event: where it was written, its seq and its time, as
    d4k9x2m7pq-41-20261221T150000Z.

    Where it was written is this device's id when the folder is linked to a shared record
    (the "device" of .etta-sync/link.json: every device and every chat has its own), and
    otherwise the state's "folder". Two devices that go on from the same record write events
    with the same seq, and may write them in the same second; the first part is what keeps
    their origins apart. Two folders that are not linked and hold copies of one record made
    by hand (not by an import, which gives the new folder its own "folder") share that part:
    their events have the same origin only at the same seq in the same second."""
    link = _as_dict(_read_json(os.path.join(home, SYNC_DIR, SYNC_LINK_FILE)))
    device = link.get("device")
    source = device if isinstance(device, str) and device else state["folder"]
    return "%s-%d-%s" % (source, state["seq"], _compact_time(now))


def _origin_text(original_time):
    """The text replay_origin writes for an action's original time, or ValueError when it is
    neither a datetime nor ISO time text."""
    if hasattr(original_time, "astimezone") and hasattr(original_time, "isoformat"):
        when = original_time if original_time.tzinfo is not None \
            else original_time.replace(tzinfo=timezone.utc)
        return clock.iso(when)
    if isinstance(original_time, str) and clock.parse_iso(original_time.strip()) is not None:
        return original_time.strip()
    raise ValueError("replay_origin needs the replayed action's original time, as a datetime "
                     "or ISO time text, not %r" % (original_time,))


def record_curriculum_upgrade(home, state, now=None):
    """Save the curriculum change load() noticed, on its own (for `open`, which otherwise writes nothing).

    Returns None when there is nothing to record, else {"seq", "dirty", "removed",
    "from", "to", "concepts_kept"}.
    """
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
    """Append the curriculum_upgrade event ahead of the event being committed. Returns paths written.

    Only the history line is written here; the snapshot is saved by the commit that
    follows. If that save fails, load() replays this line like any other. The caller
    holds the save lock.
    """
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
    """Keep etta.json in step with the state: set each of `notes` (its "curriculum", its
    "schema_version") that the marker holds differently. Best effort; returns paths written."""
    path = os.path.join(home, constants.MARKER_FILE)
    marker = _read_json(path)
    if not isinstance(marker, dict) or all(marker.get(key) == value for key, value in notes.items()):
        return []
    marker.update(copy.deepcopy(notes))
    try:
        _write_file(path, _pretty_json(marker))
    except OSError:
        return []          # the marker's note is informational; the state is what counts
    return [constants.MARKER_FILE]


def _take_removed(state, dirty):
    """The files deleted during this call (collected in state["_removed"]), minus any written again."""
    removed = state.pop("_removed", None) or []
    return [rel for rel in removed if rel not in dirty]


WRONG_KINDS_NAMED = 3       # of the wrong values a refused save found, in its message
_PLACE_IN_A_LIST = re.compile(r"\[\d+\]")    # an entry's place in its list, in the name of a field


def wrong_kinds(state, breaking=False):
    """Plain sentences, one for each field of a state that holds the wrong kind of value by
    the record's declared shape (shape.problems): [] when all is well. With `breaking`, only
    those that stop commands. Working keys (those that start with "_") are not part of the
    record and are not looked at. For a save, for `doctor` and for the import."""
    return shape.problems(_without_transient(state), breaking=breaking)


def _refuse_wrong_kinds(state):
    """E_WRITE_FAILED when the state about to be saved holds the wrong kind of value in a
    field the record's shape declares (shape.problems), and the change being saved put it
    there. That is a bug in the engine, so the save is refused before its first write, and
    before anything reads the value to work the save out.

    A wrong value that was already in the record when it was loaded (it is in the working
    key "_base" too) is not this change's doing: it is left as it is, `doctor` reports it,
    and the save goes on, since the learner's next change may be the one that sets it right.
    That holds wherever the value now stands in its row or its section (_whatever_its_place):
    a quiz puts its entry first in a row's "recent", so the entries already there move along
    by one, and it may keep the list as it stood in the row's "recent_at_day_start".

    "Already in the record" means the same value, not one that a sentence names in the same
    words (_the_value_itself): a change from one wrong table to another is this change's doing."""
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
    """What tells one wrong value of a record from another, for _refuse_wrong_kinds: where it
    stands and what belongs there (_whatever_its_place), and the value in full. The sentence
    alone does not: shape names every table "a table", every list "a list", and a long text
    by its first characters. The value is written as JSON so that 1, 1.0 and true differ."""
    try:
        told = json.dumps(value, sort_keys=True, default=repr)
    except (TypeError, ValueError):     # nothing JSON could have given: this save put it there
        told = repr(value)
    return _whatever_its_place(problem), told


def _whatever_its_place(problem):
    """A sentence of wrong_kinds, cut down to what stays the same when a change moves or
    copies the value inside its concept's row (or, outside the rows, its section of the
    state): the row or section, the name of the field itself, and what it holds.
    "concepts.alg_001.recent[1].date holds 'soon', ..." and
    "concepts.alg_001.recent_at_day_start.recent[0].date holds 'soon', ..." both become
    "concepts.alg_001 date holds 'soon', ..."."""
    field, holds, rest = problem.partition(" holds ")
    names = _PLACE_IN_A_LIST.sub("", field).split(".")
    return "%s %s%s%s" % (".".join(names[:2 if names[0] == "concepts" else 1]), names[-1], holds, rest)


def _save(home, state, event_type, payload, now):
    """Append the event, keep the safety copies, replace state.json, check it: one save,
    with the folder's lock held from the check that nobody else has saved to the last write."""
    _refuse_wrong_kinds(state)
    with _save_lock(home):
        return _save_held(home, state, event_type, payload, now)


# What this process wrote in the lock file of each folder it holds for a whole command (writer).
_HELD_LOCKS: Set[bytes] = set()


@contextlib.contextmanager
def writer(home):
    """Hold the folder's lock file (LOCK_FILE) for the whole of a command that writes: taken
    before the command reads the record, released after its last write.

    A command that only took the lock for its save could read the record, write a file of its
    own (the quiz in progress, a quiz record, a lesson page, a review) and then be refused the
    save, because another command had saved meanwhile: "nothing was saved" was then untrue of
    that file. With the lock held from the start, a second command waits LOCK_WAIT_SECONDS
    and is refused (E_BUSY) before it has read or written anything, or runs after the first
    has ended and reads what it left.

    Inside the block the command's own saves and early checks go through (_save_lock,
    _wait_for_lock), and each save brings the lock's time up to date, so a command that saves
    many times (a replay) is not taken for one that died. A block inside another for the same
    folder takes nothing and releases nothing.

    No lock is taken where there is no folder yet (nothing is made for a command that will
    find no record there), and none where the folder will not take the lock file: the command
    then runs as every command did before there was a lock (see _save_lock).
    """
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
    """For a function whose first argument is the learner's folder: the same function, run with
    that folder's lock held for its whole length (writer). The join and the load of the shared
    record are marked with it (@store.as_writer): each checks the folder's files and then moves
    other files over them, and a save another command made in between would be written over
    with nothing said. So is the start of a sitting in a linked folder (sync._linked_start),
    which a chat runs with no --home, so that the command line holds no lock for it. Under a
    command that already holds the lock it changes nothing."""
    @functools.wraps(function)
    def held(home, *args, **kwargs):
        with writer(home):
            return function(home, *args, **kwargs)
    return held


def _holds_lock(home):
    """Whether the folder's lock file is one this process holds for a whole command (writer):
    the file holds what that command wrote in it. A lock that was taken for abandoned and
    replaced by another command's is not this process's any more."""
    if not _HELD_LOCKS:
        return False
    try:
        with open(os.path.join(home, LOCK_FILE), "rb") as handle:
            return handle.read() in _HELD_LOCKS
    except OSError:
        return False


@contextlib.contextmanager
def _save_lock(home):
    """Hold the folder's lock file (LOCK_FILE) for the length of one save.

    Without it, two commands that overlap can both find that nobody else has saved and then
    both write the same seq, and the later state.json lacks the other's change. The lock is a
    file made with exclusive create, which every platform Python runs on provides. A command
    that finds it held looks again for LOCK_WAIT_SECONDS and is then refused (E_BUSY) before
    it has written anything.

    A save made by a command that holds the lock for its whole length (writer) takes no
    second lock: it sets the lock's time to now and leaves the lock for the command to release.

    A learner is never locked out. A lock older than LOCK_ABANDONED_SECONDS was left by a
    command that died, and is removed. Where the lock file cannot be made, or an abandoned
    one cannot be removed (a folder that refuses it), the save goes ahead without a lock, as
    every save did before there was one: the check in _save_held still catches most overlaps
    and `doctor` reports the rest (repeated_seqs). A save whose own lock the folder would not
    let it remove dates that lock as abandoned (_date_as_abandoned), so the next save does not
    wait for it.
    """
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
    """The E_BUSY error for a command or a save refused because another command holds the
    folder's lock. A command that was killed leaves its lock behind, for LOCK_ABANDONED_SECONDS."""
    return EttaError("E_BUSY", "Another Etta command is saving to the learner's record right now, "
                     "so nothing was saved.",
                     "Run one Etta command at a time; run status, then repeat the last step. If no "
                     "other command is running, an earlier one was cut short: wait a "
                     "minute and repeat the step (the engine then clears that command's lock itself).")


def _lock_age(path):
    """Seconds between the lock file's time and now, or None when it has gone. A time in the
    future (a clock that was set back, a file server whose clock differs) counts as age too, so
    that no lock can outlast LOCK_ABANDONED_SECONDS by being dated ahead."""
    stamp = _mtime(path)
    return None if stamp is None else abs(time.time() - stamp)


def _release_lock(home, token):
    """Remove the lock file this save made (not one that replaced it after it was taken for abandoned)."""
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
    """For a lock that its own command made and the folder would not let it remove (a folder
    that lets files be made but not removed, or a removal that failed for the moment): set the
    lock's time back past LOCK_ABANDONED_SECONDS. The next save then does not wait for a lock
    that nobody holds: it removes the lock if it now can, and saves without one if it cannot.
    Only called when the removal itself was refused, so the file is still this command's own."""
    stamp = time.time() - 2 * LOCK_ABANDONED_SECONDS
    try:
        os.utime(path, (stamp, stamp))
    except OSError:
        pass


def refuse_if_stale(home, state):
    """Refuse (E_BUSY) when another command has saved since `state` was loaded or last saved.

    For a command that writes a file of its own before its commit, as the quiz commands write
    the pending quiz: called first, it stops a command whose save is going to be refused before
    that file is touched, so "nothing was saved" is true of the whole command. It is the check
    commit itself makes, made early; commit makes it again with the folder's lock held.

    A command run from the command line holds the folder's lock from before it read the record
    (writer), so there this check cannot fail. It still stands for a caller that holds no lock
    (a state read before another command saved), and in a folder that takes no lock file.

    A save another command is in the middle of is waited for first, as commit waits for it,
    and refused in the same words when the folder's lock is still held after that: the lock's
    E_BUSY, too, then comes before the command's own file is written.
    """
    _wait_for_lock(home)
    _refuse_if_logged(home, int(state.get("seq") or 0) + 1)


def _wait_for_lock(home):
    """Wait as _take_lock does while another command holds the folder's lock, and refuse (E_BUSY)
    as it does when the lock is still held after LOCK_WAIT_SECONDS. No lock is taken or removed:
    no lock, one left by a command that died, or the lock this command itself holds (writer)
    lets the caller go on."""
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
    """Whether a load of the shared record is half moved into this folder: .etta-sync/apply.json
    exists. Only the file is looked for; nothing of the sync modules is needed."""
    return os.path.lexists(os.path.join(home, SYNC_DIR, SYNC_APPLY_FILE))


def refuse_while_load_unfinished(home):
    """E_SYNC_LOAD_UNFINISHED while a load of the shared record is half moved into this folder
    (load_unfinished): the folder then holds some files of the record being loaded and some of
    what it had before. What a command recorded there would be written over when `sync next`
    finishes the move, with nothing said, or would stop the move from finishing at all.

    The command line asks this before most commands start (etta.refuse_while_load_unfinished).
    Every save asks it again before it writes a history line (_save_held and
    _log_curriculum_upgrade), so that a command which may run then, such as `open`, cannot
    save through a side door either."""
    if load_unfinished(home):
        raise EttaError(SYNC_LOAD_UNFINISHED,
                        "The shared record was being moved into this folder when a sync command was interrupted, "
                        "so the folder holds part of that record and part of what it had before.",
                        "Run `sync next` first: it finishes the move, and needs no call to the store for that. "
                        "Then run this command again. Nothing was changed.")


def _refuse_if_logged(home, seq):
    """E_BUSY when the history already holds an event numbered `seq`, the next this command would write.

    E_WRITE_FAILED when the newest day file is in the folder and cannot be read right now: the
    question cannot be answered then, and the state in hand may have been loaded without that
    file's changes, so a save could write an older record over a newer one."""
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
        # Another command saved since this one loaded: writing now would lose its change.
        raise EttaError("E_BUSY", "Another Etta command changed the learner's record while this one "
                        "was running, so nothing was saved.",
                        "Run one Etta command at a time; run status, then repeat the last step.")


def _save_held(home, state, event_type, payload, now, origin=None):
    """_save, for a caller that holds the save lock. `origin` is the origin the event takes
    when it repeats another (commit, inside replay_origin); without it the event gets a new
    one (_new_origin).

    Everything that can refuse the save comes before the first write: a state in which this
    change put the wrong kind of value (E_WRITE_FAILED, asked by `commit` and `_save` before
    they come here: _refuse_wrong_kinds), a state or an event that cannot be written as JSON
    (E_WRITE_FAILED), a load of the shared record that is half
    moved into the folder (E_SYNC_LOAD_UNFINISHED), a newest history file that cannot be read
    right now (E_WRITE_FAILED), and another command having saved first (E_BUSY). Then the
    writes, in this order: the event's line is appended to the history; the safety copies are
    kept (best effort); state.json is replaced, and read back. The appended line is the point
    of no return: from then on the change is saved, and if a later write fails the next load
    replays the line onto the older snapshot. The state is marked as saved ("_saved_seq") as
    soon as the line is written, so an error from a later step says so (_failed_after_save).
    A line the folder refuses has saved nothing; when the folder reports a failure, the day
    file is read back, and the line counts as written only if it is there whole (_holds_event)."""
    snapshot = copy.deepcopy(_without_transient(state))
    try:
        snapshot["checksum"] = checksum(snapshot)
    except (TypeError, ValueError) as exc:
        # Caught before anything is written, so the disk is untouched.
        raise EttaError("E_WRITE_FAILED", "The state holds a value that cannot be saved: %s" % exc,
                        "This is a bug in the skill's scripts. Nothing was written.")

    # Without a known starting point (a brand-new or rebuilt state), or when the
    # log is known to have gaps, the event records the whole state.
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
        # A number that is not finite in the event's own fields: not JSON, so not history.
        raise EttaError("E_WRITE_FAILED", "The event holds a value that cannot be saved: %s" % exc,
                        "This is a bug in the skill's scripts. Nothing was written.")
    data = _pretty_json(snapshot)

    history_rel = _day_file(home, local_date)
    state_path = os.path.join(home, STATE_FILE)
    refuse_while_load_unfinished(home)
    _warn_if_day_file_is_new(home, state, snapshot, history_rel)
    _refuse_if_logged(home, snapshot["seq"])
    # Nothing has been written so far. The history line goes first and is the point of no return.
    history_path = os.path.join(home, history_rel)
    try:
        _append_line(history_path, line)
    except OSError as exc:
        # The folder may have taken none of the line, part of it, or all of it before it
        # reported the failure, so the day file is read back. Only a line that is there whole
        # is an event to the next load; anything less has saved nothing.
        if not _holds_event(history_path, event):
            raise _write_failed(exc)
        state["_saved_seq"] = snapshot["seq"]
        raise _failed_after_save("the folder reported an error as its line was written to %s (%s), and the "
                                 "line is there whole" % (history_rel, exc))
    # A working key, never saved: this command has saved a change, and which one. It is set
    # here, as soon as the line is written, so that an error from any later step of this save
    # or of the command can say that the work itself is in the record.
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
    """Add a warning to state["_warnings"] when the save about to be made starts a new day file
    (`history_rel`) for a day on which the record has already changed. Nothing is written."""
    base = state.get("_base")
    before = _as_dict(_as_dict(base).get("activity")).get("last_event_at") if isinstance(base, dict) else None
    last_day = clock.parse_iso(before)
    if (last_day is not None and not os.path.exists(os.path.join(home, history_rel))
            and clock.today(snapshot.get("settings"), last_day).isoformat() == history_rel[-16:-6]):
        # The record changed earlier today, yet today's day file is not here: most likely
        # a working copy made without it. Copying this new file back would replace them.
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
    cannot be opened for reading, else None. A file that is not there at all, or a link to
    nowhere, is not this case: nothing is being kept from the reader."""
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

    The learner's date can move back (a new time zone, a corrected clock). Appending to an
    older file then would leave the files out of seq order, and load() reads only the newest
    file to find what the snapshot lacks. The event itself still carries its own date.
    """
    newest = None
    for path in reversed(_history_files(home)):
        name = os.path.basename(path)
        if _DAY_FILE.match(name):
            newest = name[:-len(".jsonl")]
            break
    day = max(local_date, newest or local_date)
    return "%s/%s/%s.jsonl" % (HISTORY_DIR, day[:7], day)


def _write_failed(detail):
    """The E_WRITE_FAILED error for a write the folder refused. Its advice holds whichever
    write failed: a change whose history line was written is restored by the next load."""
    return EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: %s" % detail,
                     "Check the folder is still connected and writable, then run `status` before "
                     "repeating the last step: a change already in the history log is restored on the next load.")


def _failed_after_save(what):
    """The E_WRITE_FAILED error for a save that the folder stopped after its history line was
    written (_save_held). The change is saved then, and the caller has marked it
    ("_saved_seq"), so the reply carries "saved": true; `what` says which later step failed."""
    return EttaError("E_WRITE_FAILED", "The change is saved, in the history log, but %s." % what,
                     "The learner's record holds this change (\"saved\": true): the next load restores it "
                     "from the history log. Check the folder is still connected and writable, then run "
                     "`status` and read back what was saved before you repeat anything.")


def _holds_event(path, event):
    """Whether the day file at `path` holds `event` as a whole line: one that reads as an event
    with its seq and its origin. Asked only when the folder reported a failure while that line
    was being appended. A file that cannot be read gives no: the error then does not say
    saved, and its advice (run `status`) shows what the next load finds."""
    return any(found["seq"] == event["seq"] and found.get("origin") == event["origin"]
               for found in _events_in(path))


def _keep_safety_copies(home, local_date, new_data):
    """The daily backup and state.json.bak. Best effort: a failure here never blocks a save,
    and one copy that cannot be written does not stop the other. Returns [(relative path, the
    error)] for each copy that could not be written, for the save to say so."""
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
    """What this folder holds of the copies a save keeps beside state.json, each read and
    checked; nothing is changed. For `doctor`, so that a safety net that is not there is said.

    {"previous_snapshot": "ok", "missing" or "damaged" (state.json.bak),
     "backups": how many daily backups the folder holds,
     "newest_backup": the date of the newest ("YYYY-MM-DD"), or None when there is none,
     "newest_backup_ok": whether that one reads with a good checksum (None when there is none),
     "usable": whether at least one of these copies could restore the record}

    A new folder has no state.json.bak before its second save, and a working copy holds
    neither kind, so a missing copy is no damage; copies that are there and all unreadable are."""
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
    """The bytes a save writes to state.json for this state as it was loaded or last saved: the
    state without its working keys, with its checksum. Nothing is written. The export uses it to
    carry a recovered state in place of a state.json that is damaged, missing or behind."""
    base = state.get("_base")
    snapshot = copy.deepcopy(_without_transient(base if isinstance(base, dict) else state))
    snapshot["checksum"] = checksum(snapshot)
    return _pretty_json(snapshot)


def _without_transient(state):
    """The state without its working keys (those that start with "_"): what is saved and checksummed."""
    return {key: value for key, value in state.items() if not key.startswith("_")}


def _pretty_json(obj):
    """The bytes Etta writes for a JSON file: sorted keys, one space of indent, a final
    newline. A value JSON cannot hold (NaN, infinity) raises ValueError."""
    text = json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
    return (text + "\n").encode("utf-8")


def _write_file(path, data):
    """Write bytes through a temporary file and a rename, so that a crash leaves either the old
    file or the new one. Where the folder refuses the rename the file is overwritten in place
    instead, and a crash during that write can leave part of it (see _write_file_at)."""
    _write_file_at(path, data, None)


def _temporary_path(path):
    """A name for the temporary file a write of `path` goes through, beside it and new every time.

    Two commands that overlap must never write through one temporary file: with a shared name
    one of them renamed the other's file away and failed, or put half of each into place. The
    name ends in ".tmp", which is never carried or exported (partkeys).

    One exception keeps the leftovers few in a folder that lets nothing be removed or renamed
    (see _write_file_at): when the fixed name "<path>.tmp" is there as a file and cannot be
    removed, the write goes through it again. Such a folder never renames the temporary file
    into place, so a shared name does no harm there.
    """
    fixed = path + ".tmp"
    if os.path.isfile(fixed) and not os.path.islink(fixed) and _remove(fixed) is False:
        return fixed
    return "%s.%d-%s.tmp" % (path, os.getpid(), os.urandom(4).hex())


def _append_line(path, line):
    """Append one line to a history day file (the only file Etta appends to), flushed to disk.
    A file whose last write was cut short gets a newline first."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = line.encode("utf-8") + b"\n"
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                # The last write was cut short. Start a new line so this event
                # is not glued onto the torn one.
                data = b"\n" + data
    with open(path, "ab") as handle:
        handle.write(data)
        _flush(handle)


def _flush(handle):
    """Push a file's bytes to disk before it is closed, where the folder supports that."""
    handle.flush()
    try:
        os.fsync(handle.fileno())
    except OSError:
        pass   # not every mounted folder supports fsync


def _remove(path):
    """Remove a file, without complaint. Returns False when the file is still there because the
    removal was refused, True when it is gone (or was never there)."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _read_json(path):
    """The JSON in a file, or None when the file is missing, unreadable or not JSON (which
    includes one nested too deeply to read)."""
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
    """Estimate study time from the gap since the previous script call.

    The gap is credited to today only when the previous call was on the same
    local day, and only up to a cap that depends on what the learner was doing
    since then: reading a lesson, sitting a quiz, or anything else.
    """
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
    """The most study time credited for the gap after an event of this kind: a lesson just
    opened and a quiz just handed out allow longer gaps than anything else."""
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
    """The in-flight quiz, or None when there is none (or its file is unreadable:
    pending_damaged tells the two apart)."""
    pending = _read_json(os.path.join(home, PENDING_FILE))
    return pending if isinstance(pending, dict) else None


def pending_damaged(home):
    """True when a pending quiz file exists but cannot be read as a quiz (a torn write,
    a sync conflict). Its answers are lost; the caller must say so, not report "no quiz"."""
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
    """Delete the pending quiz file. Returns the relative paths deleted ([] when there was none).

    With `state`, the deletion is also noted there, and the next commit returns it
    under "removed".
    """
    return _delete(home, PENDING_FILE, state)


def remove_file(home, relpath, state=None):
    """Delete a learner-facing file (same rules as write_text). Returns the relative paths deleted.

    With `state`, the deletion is also noted there for the next commit's "removed".
    """
    return _delete(home, _learner_path(home, relpath), state)


def _delete(home, rel, state):
    """Delete one file of the home by its relative path. Returns [the path], or [] when there
    was no such file; E_WRITE_FAILED when the folder refuses. With `state`, the deletion is
    noted in state["_removed"] for the next commit to report."""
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
    """Pack an object as base64(zlib(json)).

    This keeps a quiz's answer key from being read by accident when the pending
    file is opened or printed. It is not encryption.
    """
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")


def unseal(text):
    """What seal() packed, or E_PENDING_CORRUPT when the text is not something seal() wrote:
    not base64 of a whole zlib stream of JSON, or one that unpacks to more than
    SEALED_MAX_BYTES (no more than that is ever unpacked)."""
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
    """The bytes save_quiz_record writes for this record: for telling, before anything is
    written, whether a file already in the folder holds the same record."""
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

    An id is q-<date>-<time>-<name>, and a quiz opened in the second of a recorded one with
    the same name gets that id with a number after it: "-2", then "-3" (quizflow._new_quiz_id).
    The date and time have a fixed width, so the ids of different seconds sort as text. The
    number does not: as text "...-trig_001-10" comes before "...-trig_001-2", and as file
    names "...-trig_001-2.json" comes before "...-trig_001.json". So the key is the id
    without its number, then the number (1 for the id that has none). Two quizzes with
    different names opened in one second come out in the order of their names: their ids do
    not say which was first (quiz_ids_on asks the history for that)."""
    head, dash, last = quiz_id.rpartition("-")
    if dash and head.count("-") >= 3 and last.isascii() and last.isdigit():
        return (head, int(last))
    return (quiz_id, 1)


def quiz_ids_on(home, day):
    """Ids of the quizzes recorded on the local day `day` (a date), in the order they were
    opened (quiz_id_order).

    An id carries the day its quiz was opened, and a quiz may be recorded on a later day (a
    sitting that runs past midnight, answers judged at the next sitting). So the quizzes
    opened on `day` and on the QUIZ_LOOKBACK_DAYS before it are read, and each record's own
    "date", the day it was recorded, decides. A record without a date, or one that cannot be
    read, counts on the day in its id.

    Answers that were handed in never expire, so a quiz may be recorded any number of days
    after it was opened. One opened before the days read above is found through the history:
    the day's own recording events name it (_recorded_in_history; a placement check is found
    by its id, since its event names no quiz), and its record's "date" decides in the same way.

    The order is the ids' (quiz_id_order): by the second the quiz was opened in, and then by
    the number a second quiz with the same id carries. Quizzes with different names opened in
    one second (a sitting replayed just before midnight stamps all its events in one) are
    told apart by the day's recording events: one quiz is open at a time, so the order they
    were recorded in, which is their events' sequence numbers', is the order they were opened in.
    """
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
            continue            # opened on one of the days read below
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
        # By the ids, not by the file names: ".json" sorts after the "-2" of a second quiz (C419).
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
    """{quiz id: the sequence number of its recording event} for the quizzes that this home's
    own recording events (RECORDING_EVENTS) dated `wanted` ("YYYY-MM-DD") name. An event is
    in the day file of its own date, or in a later one when the learner's date moved back
    (_day_file), so the day files before that date are not read: for today that is one small
    file.

    A "placement" event records a placement check and is the one recording event that does
    not name its quiz. When the day holds one, every placement check on record is returned,
    with no sequence number (None): `quiz_ids_on` keeps the one whose record is dated that
    day."""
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
    """The ids of the placement checks this folder holds a record of
    (q-<date>-<time>-placement, or -placement-2 for a second one in the same second)."""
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
    """A recorded quiz by its id, or E_UNKNOWN_QUIZ when this folder holds no readable record of
    it: no file (the message says so, and names the file to copy in), or a file that does not
    pass the one read check (quiz_record_fault: the message says the record is damaged, names
    the file and what is wrong with it, and the fix says where a good copy may be). So a
    reader never meets a record that lacks what it reads, and never another quiz's."""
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


# What every reader of a quiz record takes for granted before it says anything of the quiz:
# these fields, each holding this kind of value (typed.QuizRecord declares the whole record,
# for a reader of the code; this is the part that is checked when a file is read). The log
# is not among them: quizlog alone reads it, and says by its own rule when a record has
# lost it (quizlog.has_log), which stops a correction and a replay and nothing else.
_QUIZ_RECORD_NEEDS = (("kind", str), ("title", str), ("date", str), ("questions", list), ("results", list),
                      ("score", dict), ("passed", bool), ("review", list))
_QUIZ_SCORE_NUMBERS = ("correct", "total", "percent")


def quiz_record_fault(record, quiz_id):
    """What stops `record` (what the record file of the quiz `quiz_id` holds, as JSON gave it)
    from being read as that quiz's record: a few words for a message, or None when nothing does.

    The one minimum read check of a quiz record. load_quiz_record refuses a record that fails
    it, so `quiz review`, a correction, the brief, the day's summary and the replay never
    work with one; quiz_record_problem calls it damage, so `doctor` says unhealthy and an
    export is not complete (transfer.record_check), and a save to the shared record holds
    its week back (syncsave.kept_shared).

    Checked: the record is a JSON object that names this quiz; it holds the fields of
    _QUIZ_RECORD_NEEDS, each of its kind; the score holds its three whole numbers, and they
    do not contradict one another (from 0 to the total right, and a percent within one of
    what those two give); every question has an id; every result has a verdict and a score
    and names a question of the record (the readers pair them by id); every entry of the
    review is an object. A field that is not named here is not looked at, so a field a newer
    engine adds, and the fields only some quizzes hold, pass.

    Not checked, on purpose: anything the engine would have to work out again to know. A
    score that is not the one the results give, a "passed" that the score does not earn and
    a question without its key still read: that is the grading's rule, and this is no second
    copy of it. A hand-edited file that still reads is an accepted limit (ARCHITECTURE.md,
    section 7)."""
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
    """What is wrong with this folder's record of a quiz: None when it is here and reads as
    that quiz's record; "missing" when there is no such file (a working copy holds only the
    records it needs, so that alone is not damage); "unreadable" when the file is here and
    does not pass the one read check, quiz_record_fault (cut short, damaged, another quiz's,
    or without a field its readers use). Something that is not a quiz id has no record:
    "missing"."""
    try:
        path = os.path.join(home, _quiz_record_path(quiz_id))
    except EttaError:
        return "missing"
    if not os.path.lexists(path):
        return "missing"
    return None if quiz_record_fault(_read_json(path), quiz_id) is None else "unreadable"


def quiz_ids_held(home):
    """The ids of the quizzes this folder holds a record file for, in order: every
    quizzes/YYYY-MM/<quiz id>.json whose month is the one its id names. The files are not
    read (quiz_record_problem reads one)."""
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
    """quiz_record_path's rule."""
    # The month folder comes from the id (q-YYYYMMDD-HHMMSS-<concept>), and the
    # strict pattern keeps an id from naming a file anywhere else.
    match = _QUIZ_ID.match(str(quiz_id))
    if not match:
        raise EttaError("E_UNKNOWN_QUIZ", "%r is not a quiz id." % (quiz_id,),
                        "Quiz ids look like q-20261220-153000-alg_026.")
    return "%s/%s-%s/%s.json" % (QUIZZES_DIR, match.group(1), match.group(2), quiz_id)


# --- learner-facing files -------------------------------------------------------------

def write_text(home, relpath, text):
    """Write a learner-facing file (notes, report, chart) inside the home. Returns its relative path.

    Refuses any path that leaves the home, and the files the engine itself owns.
    """
    rel = _learner_path(home, relpath)
    try:
        _write_file(os.path.join(home, *rel.split("/")), text.encode("utf-8"))
    except OSError as exc:
        raise _write_failed(exc)
    return rel


def _learner_path(home, relpath):
    """The cleaned relative path of a learner-facing file, or E_BAD_PATH."""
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
    """The E_BAD_PATH error for a path write_text and remove_file refuse."""
    return EttaError("E_BAD_PATH", "%r is not a place for a learner-facing file in the Etta folder." % (relpath,),
                     "Use a relative path such as lessons/algebra/notes.md.")


# --- the raw writer: files copied in whole, with their own times ------------------------

def write_raw(home, relpath, data_bytes, mtime_ns):
    """Write a file exactly as given, with its modification time set to `mtime_ns`. Returns its relative path.

    For copying a record in whole: applying a load from the shared record, and importing
    an export. The path rules are those of write_text (relative, no "..", nothing outside
    the home, no symbolic link out of it), except that the files the engine owns
    (state.json, history/, pending/, .etta-sync/ and the rest) may be written. Nothing
    is checked or changed in the bytes.

    The bytes go to a temporary file, which gets its time first and then replaces the target,
    so a crash leaves either the old file or the new one. Where the folder refuses that rename
    the target is overwritten in place instead, and a crash during that write can leave part
    of the file (see _write_file_at).
    `mtime_ns` is the modification time in whole nanoseconds since 1970 (an integer, or
    its decimal text as the shared record stores it); None leaves the time of writing.
    """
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
    """The cleaned relative path write_raw and remove_raw act on, or E_BAD_PATH when it leaves the home."""
    rel = _inside_home(home, relpath)
    if rel is None:
        raise EttaError("E_BAD_PATH", "%r is not a path inside the Etta folder." % (relpath,),
                        "Use a path relative to the Etta folder, such as quizzes/2026-12/"
                        "q-20261220-153000-alg_026.json, with no \"..\" in it. Nothing was changed.")
    return rel


def _nanoseconds(mtime_ns):
    """A modification time in whole nanoseconds, from an integer or its decimal text (None stays None)."""
    if mtime_ns is None:
        return None
    if isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool):
        return mtime_ns
    if isinstance(mtime_ns, str) and re.match(r"^-?\d+$", mtime_ns.strip()):
        return int(mtime_ns.strip())
    raise TypeError("a modification time must be whole nanoseconds, not %r" % (mtime_ns,))


def _write_file_at(path, data, mtime_ns):
    """_write_file, with the modification time (when one is given) set before the file takes
    its place. A write that fails takes its temporary file away with it. Where the folder lets
    the temporary file be neither renamed nor removed, it is emptied, and the fixed name
    "<path>.tmp" is left for every later write of this file to go through (_temporary_path):
    one or two empty leftovers for each file, not a full copy for each write."""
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
            # A plain overwrite still gets the data saved.
            with open(path, "wb") as handle:
                handle.write(data)
                _flush(handle)
            if mtime_ns is not None:
                os.utime(path, ns=(mtime_ns, mtime_ns))
    finally:
        if _remove(tmp) is False:    # gone already when the rename worked
            _keep_one_leftover(tmp, path + ".tmp")


def _keep_one_leftover(tmp, fixed):
    """Empty a temporary file that could not be removed, and see that the fixed name exists."""
    try:
        open(tmp, "wb").close()
        if not os.path.lexists(fixed):
            open(fixed, "wb").close()
    except OSError:
        pass


# --- an import in progress ----------------------------------------------------------------

def begin_import_journal(home, journal):
    """Keep the list of an import that is about to write its first file: write
    .etta-import-journal, with `journal` in it (transfer._journal_for: the export's file name,
    the digest that tells this export from every other, its learner, and the learner's files
    the import is the one to put in the folder, each with its SHA-256). The import calls this
    before any file of the export arrives, and end_import_journal once its own event is saved.
    The folder loads as before while only the list is there."""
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
    """Mark the folder as holding an import in progress: write .etta-importing, with `note` in
    it (the export's file name under "file", which the refusal then names; the moment its
    learner's record began under "created_at"; from 1.16 the digest that tells this export
    from every other under "archive", by which the import run again is known to be of the
    same file, and under "own_history" the SHA-256 of each history file the fresh folder held
    of its own when the mark was written). The import calls this just before
    it removes the folder's own record, and end_import once its own event is saved. Until
    then load refuses the folder."""
    try:
        _write_file(os.path.join(home, IMPORT_MARK_FILE),
                    _pretty_json(dict(note, app="Etta", kind="import-in-progress")))
    except OSError as exc:
        raise _write_failed(exc)


def unfinished_import(home):
    """The note begin_import left in a folder whose import has not ended, or None when no
    import is in progress there. A note that cannot be read gives an empty dict: the file
    being there is what says the import did not end."""
    path = os.path.join(home, IMPORT_MARK_FILE)
    if not os.path.lexists(path):
        return None
    return _as_dict(_read_json(path))


def end_import(home):
    """Remove .etta-importing: the import's own event is saved, so the folder holds one whole
    record again. E_WRITE_FAILED when the folder refuses, and load then still refuses it."""
    _delete(home, IMPORT_MARK_FILE, None)


def slug(text):
    """A short lowercase file-name-safe version of a title: "Slope & Intercept" -> "slope-intercept"."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    out = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    return out[:SLUG_MAX_CHARS].strip("-") or "untitled"
