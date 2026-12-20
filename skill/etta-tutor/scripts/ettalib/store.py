"""The learner's data folder: the only code that reads or writes state and history.

Layout of an Etta home:
  etta.json            marker that says "this folder is an Etta home"
  state.json           current snapshot, with a checksum
  state.json.bak       the snapshot before the last write
  history/YYYY-MM/YYYY-MM-DD.jsonl   append-only log, one event per line
  backups/state-YYYY-MM-DD.json      the snapshot as it stood before each day's first write

How a change is saved (`commit`): the event is appended to history first, then
the snapshot is replaced. Every event carries a patch, so the history alone can
rebuild the state. That gives `load` four places to recover from, tried in
order: state.json, state.json.bak, the newest backup, the history. Whatever it
starts from, `load` then replays any history events newer than the snapshot,
which heals a crash that happened between the two writes.

Keys of `state` that start with "_" are working notes for the running script
and are never written to disk.
"""

import base64
import copy
import hashlib
import json
import os
import re
import unicodedata
import zlib

from . import clock, constants
from .errors import EttaError

STATE_FILE = "state.json"
BAK_FILE = "state.json.bak"
HISTORY_DIR = "history"
BACKUPS_DIR = "backups"
QUIZZES_DIR = "quizzes"
PENDING_FILE = "pending/quiz.json"
SLUG_MAX_CHARS = 60

# The two settings that are words rather than numbers (numbers live in constants.py).
QUIZ_STYLE_DEFAULT = "sheet"
MATH_STYLE_DEFAULT = "latex"

# What a concept looks like before the learner has touched it. Rows equal to
# this are not stored at all, which keeps state.json small.
ROW_DEFAULTS = {
    "mastery": 0.0,
    "ease": constants.EASE_DEFAULT,
    "interval": constants.INTERVAL_MIN,
    "due": None,
    "last_correct": None,
    "last_attempt": None,
    "attempts": 0,
    "streak": 0,
    "seeded": False,
    "window": [],
    "mistakes": [],
    "awards": "",
}

# These three are carried by the event itself (seq, at) or derived, so they
# never appear in a patch.
_NOT_IN_PATCH = ("seq", "updated_at", "checksum")

# write_text() is for learner-facing files; it may not touch what the engine owns.
_ENGINE_OWNED = (constants.MARKER_FILE, STATE_FILE, BAK_FILE, HISTORY_DIR, BACKUPS_DIR, "pending")

_QUIZ_ID = re.compile(r"^q-(\d{4})(\d{2})\d{2}-\d{6}-[A-Za-z0-9_-]+$")
_BACKUP_NAME = re.compile(r"^state-\d{4}-\d{2}-\d{2}\.json$")
_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")


# --- finding and creating a home ----------------------------------------------

def discover(roots):
    """Etta homes in the given folders: each root, root/Etta, and one level of subfolders."""
    homes = []
    seen = set()
    for root in roots:
        for folder in _candidate_folders(root):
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


def _is_home(folder):
    path = os.path.join(folder, constants.MARKER_FILE)
    if not os.path.isfile(path):
        return False
    marker = _read_json(path)
    # A damaged marker still counts; a readable one must say it is Etta's.
    return not isinstance(marker, dict) or marker.get("app") == "Etta"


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
        "engine_profile": constants.DEFAULT_PROFILE,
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
        "settings": merged_settings,
        "learner": merged_learner,
        "onboarding": {"complete": False, "placement": None},
        "concepts": {},
        "xp": {"total": 0, "modules": [], "domains": [], "projects": []},
        "streak": {"current": 0, "longest": 0, "last_active": None},
        "activity": {"seconds": {}, "last_event_at": None, "last_event_kind": None},
        "projects": {},
    }


def init_home(home, settings, learner, now=None):
    """Create a new Etta home. Returns the fresh state; state["_dirty"] lists the files written."""
    now = now or clock.now()
    marker_path = os.path.join(home, constants.MARKER_FILE)
    if os.path.exists(marker_path):
        raise EttaError("E_ALREADY_INITIALISED", "This folder is already an Etta home.",
                        "Open it with `open --home` instead of running init again.")
    if os.path.exists(os.path.join(home, STATE_FILE)) or os.path.isdir(os.path.join(home, HISTORY_DIR)):
        # Never start over on top of someone's progress just because the marker went missing.
        raise EttaError("E_ALREADY_INITIALISED",
                        "This folder holds Etta learner data but its %s marker is missing." % constants.MARKER_FILE,
                        "Choose a different folder, or move the old state.json and history folder away first.")
    state = new_state(settings, learner, now)
    touch_activity(state, "init", now)
    payload = {"skill_version": state["skill_version"], "curriculum": state["curriculum"]}
    dirty = _save(home, state, "init", payload, now)
    marker = {
        "app": "Etta",
        "kind": "learner-home",
        "schema_version": constants.SCHEMA_VERSION,
        "curriculum": state["curriculum"],
        "created_at": state["created_at"],
    }
    # The marker goes last: a folder only counts as a home once its data is in place.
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


# --- loading and recovery -------------------------------------------------------

def load(home):
    """Read the learner's state, recovering from the best surviving copy if needed."""
    marker_path = os.path.join(home, constants.MARKER_FILE)
    if not os.path.isfile(marker_path):
        raise EttaError("E_NO_HOME", "There is no Etta home at %s." % home,
                        "Run `open` to find the learner's folder, or `init` to create one.")
    _refuse_newer_schema(_read_json(marker_path))

    state = None
    source = None
    for rel in [STATE_FILE, BAK_FILE] + _backup_paths(home):
        state = _read_snapshot(os.path.join(home, rel))
        if state is not None:
            source = rel
            break
    if state is None:
        state = rebuild(home)
        source = "history"
        if state.get("_log_headless"):
            # Patches folded onto nothing would look like a learner who never started.
            raise EttaError("E_STATE_UNRECOVERABLE",
                            "state.json and its backups are missing or damaged, and the history log "
                            "here does not reach back to a point the record can be rebuilt from.",
                            "If this is a working copy, copy state.json from the learner's folder "
                            "again. Otherwise restore the Etta folder from the learner's own backup "
                            "or an export file.")
    _refuse_newer_schema(state)
    state.pop("checksum", None)
    state["seq"] = int(state.get("seq") or 0)

    # Events newer than the snapshot mean the last save was cut short after the
    # history line was written. Their patches finish the job.
    tail, last_logged_seq = _read_history(home, newer_than=state["seq"])
    for event in tail:
        _apply_event(state, event)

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
    state["_base"] = copy.deepcopy(_without_transient(state))
    return state


def rebuild(home):
    """The state as the history log tells it (not saved). Unreadable lines are skipped."""
    events, _ = _read_history(home)
    if not events:
        raise EttaError("E_STATE_UNRECOVERABLE",
                        "state.json, its backups and the history log are all missing or damaged.",
                        "Restore the Etta folder from the learner's own backup or an export file; "
                        "otherwise start again in a new folder with init.")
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
    version = record.get("schema_version") if isinstance(record, dict) else None
    if isinstance(version, int) and version > constants.SCHEMA_VERSION:
        raise EttaError("E_NEWER_SCHEMA",
                        "This Etta folder was written by a newer version of the skill "
                        "(data format %d; this version reads up to %d)." % (version, constants.SCHEMA_VERSION),
                        "Update the Etta tutor skill, then try again. Nothing was changed.")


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


def _read_events(path):
    """The usable events in one day file. A torn or damaged line is skipped."""
    try:
        with open(path, "rb") as handle:
            lines = handle.read().split(b"\n")
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            event = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(event, dict) and type(event.get("seq")) is int:
            events.append(event)
    return events


def _read_history(home, newer_than=None):
    """Returns (events in seq order, highest seq seen; -1 if there are none).

    With `newer_than`, only events after that seq are returned, and the day
    files are read newest first, stopping at the first file that holds an event
    that old. A normal load() therefore opens one file, not the whole log.
    """
    per_file = []
    for path in reversed(_history_files(home)):
        events = _read_events(path)
        per_file.append(events)
        if newer_than is not None and any(e["seq"] <= newer_than for e in events):
            break
    events = [event for file_events in reversed(per_file) for event in file_events]
    highest = max([e["seq"] for e in events], default=-1)
    if newer_than is not None:
        events = [e for e in events if e["seq"] > newer_than]
    events.sort(key=lambda e: e["seq"])
    return events, highest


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
    """Save an already-changed `state`. The only way state changes reach disk.

    Returns {"seq": n, "dirty": [files written, relative to home]}. The safety
    copies (state.json.bak, backups/) are not listed: they need not be copied
    back from a sandbox.
    """
    now = now or clock.now()
    touch_activity(state, event_type, now)
    state["seq"] = int(state.get("seq") or 0) + 1
    state["updated_at"] = clock.iso(now)
    dirty = _save(home, state, event_type, payload, now)
    return {"seq": state["seq"], "dirty": dirty}


def _save(home, state, event_type, payload, now):
    """Append the event, keep the safety copies, replace state.json, check it."""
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
        "type": event_type,
        "payload": payload or {},
        "patch": _make_patch({} if full else base, snapshot),
    }
    if full:
        event["full"] = True

    line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    data = _pretty_json(snapshot)

    history_rel = _day_file(home, local_date)
    state_path = os.path.join(home, STATE_FILE)
    try:
        _append_line(os.path.join(home, history_rel), line)
        _keep_safety_copies(home, local_date, data)
        _write_file(state_path, data)
    except OSError as exc:
        raise _write_failed(exc)
    written = _read_snapshot(state_path)
    if written is None or written["checksum"] != snapshot["checksum"]:
        raise _write_failed("state.json did not read back as it was written")

    state["_base"] = snapshot
    state.pop("_history_behind", None)
    return [history_rel, STATE_FILE]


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
    return EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: %s" % detail,
                     "Check the folder is still connected and writable, then run `status` before "
                     "repeating the last step: a change already in the history log is restored on the next load.")


def _keep_safety_copies(home, local_date, new_data):
    """The daily backup and state.json.bak. Best effort: a failure here never blocks a save."""
    old_data = None
    state_path = os.path.join(home, STATE_FILE)
    if _read_snapshot(state_path) is not None:   # never let a damaged file replace a good copy
        try:
            with open(state_path, "rb") as handle:
                old_data = handle.read()
        except OSError:
            old_data = None
    try:
        backup = os.path.join(home, BACKUPS_DIR, "state-%s.json" % local_date)
        if not os.path.exists(backup):
            _write_file(backup, old_data if old_data is not None else new_data)
            for rel in _backup_paths(home)[constants.BACKUPS_KEPT:]:
                _remove(os.path.join(home, rel))
        if old_data is not None:
            _write_file(os.path.join(home, BAK_FILE), old_data)
    except OSError:
        pass


def checksum(state):
    """sha256 of the canonical JSON of the state, leaving out `checksum` and transient keys."""
    body = _without_transient(state)
    body.pop("checksum", None)
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _without_transient(state):
    return {key: value for key, value in state.items() if not key.startswith("_")}


def _pretty_json(obj):
    text = json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False)
    return (text + "\n").encode("utf-8")


def _write_file(path, data):
    """Write bytes so that a crash leaves either the old file or the new one."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(data)
        _flush(handle)
    try:
        os.replace(tmp, path)
    except OSError:
        # Some synced or bridged folders refuse a rename over an existing file.
        # A plain overwrite still gets the data saved.
        with open(path, "wb") as handle:
            handle.write(data)
            _flush(handle)
        _remove(tmp)


def _append_line(path, line):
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
    handle.flush()
    try:
        os.fsync(handle.fileno())
    except OSError:
        pass   # not every mounted folder supports fsync


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _read_json(path):
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def _as_dict(value):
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
    """The in-flight quiz, or None when there is none (or its file is unreadable)."""
    pending = _read_json(os.path.join(home, PENDING_FILE))
    return pending if isinstance(pending, dict) else None


def write_pending(home, obj):
    try:
        _write_file(os.path.join(home, PENDING_FILE), _pretty_json(obj))
    except OSError as exc:
        raise _write_failed(exc)
    return PENDING_FILE


def clear_pending(home):
    _remove(os.path.join(home, PENDING_FILE))


def seal(obj):
    """Pack an object as base64(zlib(json)).

    This keeps a quiz's answer key from being read by accident when the pending
    file is opened or printed. It is not encryption.
    """
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")


def unseal(text):
    try:
        return json.loads(zlib.decompress(base64.b64decode(text)).decode("utf-8"))
    except (TypeError, ValueError, zlib.error):
        raise EttaError("E_PENDING_CORRUPT", "The pending quiz's sealed answer key cannot be read.",
                        "Discard it with `quiz discard` and write a fresh quiz.")


def save_quiz_record(home, record):
    """Write quizzes/YYYY-MM/<quiz_id>.json. Returns the relative paths written."""
    rel = _quiz_record_path(record.get("quiz_id"))
    try:
        _write_file(os.path.join(home, rel), _pretty_json(record))
    except OSError as exc:
        raise _write_failed(exc)
    return [rel]


def load_quiz_record(home, quiz_id):
    record = _read_json(os.path.join(home, _quiz_record_path(quiz_id)))
    if not isinstance(record, dict):
        raise EttaError("E_UNKNOWN_QUIZ", "No recorded quiz with the id %s." % quiz_id,
                        "Use the quiz_id returned by `quiz record`.")
    return record


def _quiz_record_path(quiz_id):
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
    rel = str(relpath).replace("\\", "/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    absolute = rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) is not None
    if absolute or not parts or ".." in parts or parts[0].lower() in _ENGINE_OWNED:
        raise _bad_path(relpath)
    target = os.path.join(home, *parts)
    # realpath also catches a symlink inside the home that points out of it.
    real_home = os.path.realpath(home)
    if os.path.commonpath([real_home, os.path.realpath(target)]) != real_home:
        raise _bad_path(relpath)
    try:
        _write_file(target, text.encode("utf-8"))
    except OSError as exc:
        raise _write_failed(exc)
    return "/".join(parts)


def _bad_path(relpath):
    return EttaError("E_BAD_PATH", "%r is not a place for a learner-facing file in the Etta folder." % (relpath,),
                     "Use a relative path such as lessons/algebra/notes.md.")


def slug(text):
    """A short lowercase file-name-safe version of a title: "Slope & Intercept" -> "slope-intercept"."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    out = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    return out[:SLUG_MAX_CHARS].strip("-") or "untitled"
