"""Which part of the shared learner record each file of an Etta folder belongs to. The export zip carries the
same files. Nothing here changes a file or follows a link.
"""

import datetime
import os
import re
import stat
import unicodedata

from . import constants as C
from .errors import EttaError

# --- the keys ------------------------------------------------------------------------

CORE = "core"
CHARTS = "charts"
VIEWS = "views"
ARCHIVE = "archive"
OTHER = "other"
LOOSE = "loose"                 # reserved: part_key never returns it, but a part with this key can be unpacked
LOG = "log"                     # log, quiz and report keys are dated: log-YYYY-MM-<week of the month>
QUIZ = "quiz"
REPORT = "report"
LESSONS_PREFIX = "lessons-"
PROJECT_PREFIX = "project-"

_FIXED_KEYS = (CORE, CHARTS, VIEWS, ARCHIVE, OTHER, LOOSE)

# --- the names of Etta's own folders and files ---------------------------------------
# Lower case: names are compared without regard to case, as Windows and macOS do.
# store.py and dashboard.py repeat some of these names, and must agree.

_CORE_FILES = ("etta.json", "state.json", "state.json.bak")
_VIEW_FILES = ("dashboard.html", "progress.md")
PENDING_DIR = "pending"
HISTORY_DIR = "history"
QUIZZES_DIR = "quizzes"
CHARTS_DIR = "charts"
LESSONS_DIR = "lessons"
PROJECTS_DIR = "projects"
ARCHIVE_DIR = "archive"
BACKUPS_DIR = "backups"
EXPORTS_DIR = "exports"
SYNC_DIR = ".etta-sync"
_PYCACHE = "__pycache__"
_TEMPORARY_PREFIX = ".etta-"
_TEMPORARY_SUFFIX = ".tmp"

_MONTH_FOLDER = re.compile(r"(\d{4})-(\d{2})", re.A)
_DAY_FILE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\.jsonl", re.A)
_QUIZ_FILE = re.compile(r"q-(\d{4})(\d{2})(\d{2})-.*\.(json|md)", re.S | re.A)
_QUIZ_FIGURE = re.compile(r"q-(\d{4})(\d{2})(\d{2})-.*\.svg", re.S | re.A)
_CHART_ENDING = ".svg"
# q-YYYYMMDD-HHMMSS-<concept or kind>[-n]
QUIZ_ID = re.compile(r"q-(\d{4})(\d{2})(\d{2})-\d{6}-[A-Za-z0-9_-]+\Z", re.A)
DATED_KEY = re.compile(r"(log|quiz|report)-(\d{4})-(\d{2})-([1-5])", re.A)
_DRIVE = re.compile(r"[A-Za-z]:")


def _size_text(n):
    if n % 1000000 == 0:
        return "%d MB" % (n // 1000000)
    if n % 1000 == 0:
        return "%d KB" % (n // 1000)
    return "%d bytes" % n


# --- why a file stays on its own device ------------------------------------------------

# For "left_out".
REASON_PROJECT_FILE_TOO_LARGE = ("a project file larger than %s; Etta carries project files up to that size"
                                 % _size_text(C.PROJECT_FILE_MAX_BYTES))
REASON_OTHER_FILE_TOO_LARGE = ("larger than %s, the most Etta carries for a file that is not one of its own"
                               % _size_text(C.OTHER_FILE_MAX_BYTES))
REASON_OTHER_FILES_FULL = ("files that are not Etta's own already take the %s Etta carries for them"
                           % _size_text(C.OTHER_TOTAL_MAX_BYTES))

# For "not_carried".
REASON_BACKUPS = "daily safety copies of the record, kept on each device"
REASON_EXPORTS = "exported copies, kept on the device that made them"
REASON_SYNC_STATE = "this folder's link to the shared record, kept on this device"
REASON_TEMPORARY = "a temporary file"
REASON_PYCACHE = "Python's cache of compiled code"
REASON_LINK = "a link to another place, not an ordinary file"
REASON_NOT_A_FILE = "not an ordinary file"
REASON_NOT_A_PATH = "not a plain path inside the Etta folder"
REASON_NAME_NOT_CARRIED = ("its name holds a backslash or is not valid UTF-8 text, which Etta cannot carry to "
                           "another device; rename it and it is carried")


# --- one path -------------------------------------------------------------------------

def part_key(relpath):
    """The key of the part that carries this file, or None when it is never carried. Size limits are applied by
    `choose`."""
    return _classify(relpath)[0]


def why_not_carried(relpath):
    """The reason in words, or None for a carried path."""
    return _classify(relpath)[1]


def clean_path(relpath):
    """The path with "\\" made "/" and empty and "." names dropped, or None when it is not a plain relative path."""
    parts = _split(relpath)
    return None if parts is None else "/".join(parts)


def belongs_to(relpath, key):
    """Whether a part with this key may hold a file at this path. An unpacker checks every file, so that a damaged
    or foreign part cannot write outside its own files."""
    found = part_key(relpath)
    if found is None or not is_key(key):
        return False
    return key == LOOSE or found == key


def week_of_month(day):
    day = int(day)
    if not 1 <= day <= 31:
        raise ValueError("a day of the month is 1 to 31, not %r" % (day,))
    return (day - 1) // 7 + 1


def dated_key(kind, day):
    """The key of a dated part, such as "quiz-2026-12-3" for quizzes of December 20, 2026."""
    if kind not in (LOG, QUIZ, REPORT):
        raise ValueError("a dated key is log, quiz or report, not %r" % (kind,))
    return "%s-%04d-%02d-%d" % (kind, day.year, day.month, week_of_month(day.day))


def is_key(key):
    """Whether part_key can give this key, or it is `loose`. Check a key read from the store with this before use."""
    if not isinstance(key, str):
        return False
    if key in _FIXED_KEYS:
        return True
    match = DATED_KEY.fullmatch(key)
    if match:
        year, month, week = int(match.group(2)), int(match.group(3)), int(match.group(4))
        return _real_date(year, month, (week - 1) * 7 + 1) is not None
    if key.startswith(LESSONS_PREFIX):
        return part_key("%s/%s/x" % (LESSONS_DIR, key[len(LESSONS_PREFIX):])) == key
    if key.startswith(PROJECT_PREFIX):
        return part_key("%s/%s/x" % (PROJECTS_DIR, key[len(PROJECT_PREFIX):])) == key
    return False


def _split(relpath):
    if not isinstance(relpath, str):
        return None
    text = relpath.replace("\\", "/")
    if not text or "\x00" in text or text.startswith("/") or text.endswith("/") or _DRIVE.match(text):
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return parts


def _classify(relpath):
    """(key, None) for a carried path, or (None, the reason it is never carried)."""
    parts = _split(relpath)
    if parts is None:
        return None, REASON_NOT_A_PATH
    reason = _folder_reason([part.lower() for part in parts[:-1]])
    if reason:
        return None, reason
    name = parts[-1].lower()
    if len(parts) == 1:
        top_reason = _top_reason(name)
        if top_reason:
            return None, top_reason
    if name == _PYCACHE:
        return None, REASON_PYCACHE
    if name.startswith(_TEMPORARY_PREFIX) or name.endswith(_TEMPORARY_SUFFIX):
        return None, REASON_TEMPORARY
    return _key_of(parts), None


def _top_reason(lower_name):
    if lower_name == BACKUPS_DIR:
        return REASON_BACKUPS
    if lower_name == EXPORTS_DIR:
        return REASON_EXPORTS
    if lower_name == SYNC_DIR:
        return REASON_SYNC_STATE
    return None


def _folder_reason(lower_folders):
    """Why nothing inside these folders (outermost first) is carried, or None when it may be."""
    if not lower_folders:
        return None
    reason = _top_reason(lower_folders[0])
    if reason:
        return reason
    for name in lower_folders:
        if name == _PYCACHE:
            return REASON_PYCACHE
        if name.startswith(_TEMPORARY_PREFIX):
            return REASON_TEMPORARY
    return None


def _key_of(parts):
    top = parts[0].lower()
    depth = len(parts)
    if depth == 1:
        if top in _CORE_FILES:
            return CORE
        if top in _VIEW_FILES:
            return VIEWS
        return OTHER
    if top == PENDING_DIR:
        return CORE
    if top == ARCHIVE_DIR:
        return ARCHIVE
    if top == HISTORY_DIR:
        if depth == 3 and _month_folder(parts[1]):
            day = _date_of(_DAY_FILE.fullmatch(parts[2]))
            if day is not None:
                return dated_key(LOG, day)
        return OTHER
    if top == QUIZZES_DIR:
        if depth == 3 and _month_folder(parts[1]):
            match = _QUIZ_FILE.fullmatch(parts[2])
            day = _date_of(match)
            if day is not None:
                return dated_key(QUIZ if match.group(4) == "json" else REPORT, day)
        return OTHER
    if top == CHARTS_DIR:
        if depth == 2:
            day = _date_of(_QUIZ_FIGURE.fullmatch(parts[1]))
            if day is not None:
                return dated_key(REPORT, day)
            if parts[1].endswith(_CHART_ENDING):
                return CHARTS
        return OTHER
    if top == LESSONS_DIR:
        return LESSONS_PREFIX + _name(parts[1]) if depth >= 3 else OTHER
    if top == PROJECTS_DIR:
        return PROJECT_PREFIX + _name(parts[1]) if depth >= 3 else OTHER
    return OTHER


def _name(folder):
    # macOS decomposes accented letters; two devices must give one folder the same key.
    return unicodedata.normalize("NFC", folder)


def _month_folder(name):
    match = _MONTH_FOLDER.fullmatch(name)
    return match is not None and _real_date(int(match.group(1)), int(match.group(2)), 1) is not None


def _date_of(match):
    if match is None:
        return None
    return _real_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _real_date(year, month, day):
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


# --- a whole folder ----------------------------------------------------------------------

def carried_files(home):
    """Every file of an Etta folder that the shared record and the export carry, by key.

    {
      "parts":       {key: [{"path", "size", "mtime_ns"}, ...]}, keys and paths sorted;
      "left_out":    [{"path", "key", "size", "reason"}]: files a size limit keeps on this device;
      "not_carried": [{"path", "reason"}]; a folder is listed once, with "/" at the end
    }
    A file or folder that cannot be read raises E_BAD_FILE: a save that skipped it would drop it from the shared
    record."""
    files, not_carried = _scan(home)
    chosen = choose(files)
    chosen["not_carried"] = sorted(chosen["not_carried"] + not_carried, key=lambda item: item["path"])
    return chosen


def choose(files):
    """Apply part_key and the size limits to `files`, dicts with at least "path" and "size". Returns what
    carried_files does."""
    parts, left_out, not_carried = {}, [], []
    other_bytes = 0
    for item in sorted(files, key=lambda entry: entry["path"]):
        key, reason = _classify(item["path"])
        if key is None:
            not_carried.append({"path": item["path"], "reason": reason})
            continue
        size = int(item["size"])
        reason = _size_limit_reason(key, size, other_bytes)
        if reason:
            left_out.append({"path": item["path"], "key": key, "size": size, "reason": reason})
            continue
        if key == OTHER:
            other_bytes += size
        parts.setdefault(key, []).append(dict(item))
    return {"parts": {key: parts[key] for key in sorted(parts)}, "left_out": left_out,
            "not_carried": not_carried}


def _size_limit_reason(key, size, other_bytes):
    """Which size limit leaves this file out, in words, or None. `other_bytes` is the total of the `other` files carried
    so far."""
    if key.startswith(PROJECT_PREFIX) and size > C.PROJECT_FILE_MAX_BYTES:
        return REASON_PROJECT_FILE_TOO_LARGE
    if key != OTHER:
        return None
    if size > C.OTHER_FILE_MAX_BYTES:
        return REASON_OTHER_FILE_TOO_LARGE
    if other_bytes + size > C.OTHER_TOTAL_MAX_BYTES:
        return REASON_OTHER_FILES_FULL
    return None


def _scan(home):
    """(every ordinary file, what is not carried), in the shapes carried_files gives."""
    files, not_carried = [], []
    pending = [(home, "")]
    while pending:
        folder, prefix = pending.pop()
        for entry in _entries(folder, prefix):
            rel = prefix + entry.name
            plain = _plain_name(entry.name)
            if not plain:
                rel = prefix + _readable(entry.name)
            try:
                _place_entry(entry, rel, plain, files, not_carried, pending)
            except FileNotFoundError:
                continue            # removed while the folder was being read
            except OSError as exc:
                raise _unreadable(rel, exc)
    return files, not_carried


def _place_entry(entry, rel, plain, files, not_carried, pending):
    """Add one entry to `files`, `pending` (folders still to read) or `not_carried`. `rel` is its path as shown;
    `plain` is whether its name can be carried."""
    if entry.is_symlink():
        not_carried.append({"path": rel, "reason": REASON_LINK})
        return
    if not plain:
        folder_mark = "/" if entry.is_dir(follow_symlinks=False) else ""
        not_carried.append({"path": rel + folder_mark, "reason": REASON_NAME_NOT_CARRIED})
        return
    if entry.is_dir(follow_symlinks=False):
        reason = _folder_reason([part.lower() for part in rel.split("/")])
        if reason:
            not_carried.append({"path": rel + "/", "reason": reason})
        else:
            pending.append((entry.path, rel + "/"))
        return
    info = entry.stat(follow_symlinks=False)
    if stat.S_ISREG(info.st_mode):
        files.append({"path": rel, "size": info.st_size, "mtime_ns": info.st_mtime_ns})
    else:
        not_carried.append({"path": rel, "reason": REASON_NOT_A_FILE})


def _plain_name(name):
    if "\\" in name:
        return False
    try:
        name.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _readable(name):
    """The name with U+FFFD for each part that is not valid UTF-8, which Python holds as a lone surrogate."""
    return "".join("\ufffd" if 0xD800 <= ord(char) <= 0xDFFF else char for char in name)


def _entries(folder, prefix):
    """The entries by name; none for a folder that vanished during the walk."""
    try:
        with os.scandir(folder) as found:
            return sorted(found, key=lambda entry: entry.name)
    except (FileNotFoundError, NotADirectoryError):
        if not prefix:
            raise _unreadable("the Etta folder %s" % folder, "it does not exist")
        return []
    except OSError as exc:
        raise _unreadable(prefix.rstrip("/") or "the Etta folder %s" % folder, exc)


def _unreadable(what, exc):
    return EttaError("E_BAD_FILE", "Cannot read %s: %s." % (what, exc),
                     "Make it readable, or move it out of the Etta folder, then run the command again.")
