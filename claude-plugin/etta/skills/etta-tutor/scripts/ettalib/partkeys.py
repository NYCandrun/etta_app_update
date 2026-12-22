"""Which part of the shared learner record each file of an Etta folder belongs to.

The shared record (docs/design/SYNC.md, section 2.2) keeps a learner's folder as
parts: the files of one key, packed together. The export zip carries the same
files. Both choose them here, so the store and the export always agree.

part_key(path) names the part of one file from its path alone (a path relative
to the Etta folder, with "/" between names):

  core               etta.json, state.json, state.json.bak and everything in pending/
  log-YYYY-MM-W      a history day file, history/YYYY-MM/YYYY-MM-DD.jsonl, by the
                     file's own date
  quiz-YYYY-MM-W     a quiz record, quizzes/YYYY-MM/q-YYYYMMDD-....json, by the date
                     in the quiz id
  report-YYYY-MM-W   a quiz report, quizzes/YYYY-MM/q-YYYYMMDD-....md, and a quiz
                     figure, charts/q-YYYYMMDD-....svg, by the date in the quiz id
  lessons-<subject>  everything in lessons/<subject>/
  charts             every other .svg file directly in charts/ (the named charts)
  project-<id>       everything in projects/<id>/
  views              dashboard.html and PROGRESS.md
  archive            everything in archive/ (a folder kept for the engine; nothing writes
                     there since 1.15, which no longer imports the one-file export whose
                     history went there, so the part is there only for a file found in it)
  other              any other file

W is the week of the month: 1 for days 1 to 7, 2 for 8 to 14, 3 for 15 to 21,
4 for 22 to 28 and 5 for 29 to 31. A file that looks like one of the dated
kinds but whose date does not exist (a June 31, say) is an `other` file.

part_key returns None for a file that is never carried:

  - anything in backups/ (the shared record keeps recent cores in its head
    instead), exports/, or .etta-sync/ (this folder's link to the shared record);
  - a temporary file: a name ending in .tmp, or any name starting with .etta-;
  - anything in a __pycache__ folder;
  - anything that is not a plain relative path inside the folder: an absolute
    path, a path with "..", a folder name (ending in "/"), or an empty path.

The walk of a folder (carried_files) also never carries a file or folder whose
own name holds a backslash or is not valid UTF-8 text. A path is given with "\\"
counting as "/", so no other device could be handed a file of that name, and an
import would refuse the whole export that held it. It is listed under
"not_carried" with REASON_NAME_NOT_CARRIED.

The names of Etta's own folders and files (history, quizzes, state.json,
PROGRESS.md and the rest) are matched without regard to letter case, because
on Windows and macOS "History" and "history" are the same folder. The patterns
inside them (day files, quiz ids, the .json, .md and .svg endings) are matched
exactly as the engine writes them.

carried_files(home) walks a folder and also applies the size limits a path
alone cannot: a project file larger than PROJECT_FILE_MAX_BYTES, and an
`other` file larger than OTHER_FILE_MAX_BYTES or beyond OTHER_TOTAL_MAX_BYTES
of such files in all, stays on its own device and is listed under "left_out".

The key `loose` is reserved for a later version (the lean load, section 3.2 of
the design): part_key never returns it, but belongs_to accepts any carried
path under it, so that the first build's unpacker can apply such a part.

Nothing here writes anything.

What a reviewer should hold this module to:

  - It never writes, removes or renames a file, and never follows a link.
  - One rule for one path: part_key, why_not_carried, belongs_to and choose
    (which the walk hands its files to) all go through _classify, so they cannot
    disagree about a path. The walk leaves a folder unopened by _folder_reason,
    the same rule _classify applies to the folders of a path.
  - A rule that leaves a path out (_folder_reason, _top_reason) is tried before
    any rule that gives it a key (_key_of), so nothing in backups/, exports/ or
    .etta-sync/ ever gets a key.
  - The answers depend only on the paths and sizes given, never on the order
    files were found in: choose sorts by path first, and the walk lists each
    folder by name.
  - A file or folder that cannot be read stops the walk (E_BAD_FILE). It is
    never skipped, because a save would then drop it from the shared record.
    Only one that has gone since its folder was listed is passed over.

Best read in this order: the keys and the engine's own names (the constants);
part_key and _classify, then _folder_reason and _key_of (one path); choose and
_size_limit_reason (the size limits); carried_files, _scan and _place_entry (a
whole folder).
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
LOOSE = "loose"                 # reserved for the lean load; never returned by part_key
LOG = "log"                     # dated keys: log-YYYY-MM-W, quiz-YYYY-MM-W, report-YYYY-MM-W
QUIZ = "quiz"
REPORT = "report"
LESSONS_PREFIX = "lessons-"     # lessons-<subject>
PROJECT_PREFIX = "project-"     # project-<id>

_FIXED_KEYS = (CORE, CHARTS, VIEWS, ARCHIVE, OTHER, LOOSE)

# --- the engine's own names: the one place the record's folders, a quiz id and a dated key
# are spelled. store.py and projects.py take their folder names from here, and every module
# that reads a quiz id or a dated key uses QUIZ_ID or DATED_KEY below. (The file names of
# store.py and dashboard.py are spelled again here in lower case; tests/test_sync_partkeys.py
# checks they agree.) Compared in lower case. ------------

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
SYNC_DIR = ".etta-sync"         # the same name as syncids.SYNC_DIR
_PYCACHE = "__pycache__"
_TEMPORARY_PREFIX = ".etta-"
_TEMPORARY_SUFFIX = ".tmp"

_MONTH_FOLDER = re.compile(r"(\d{4})-(\d{2})", re.A)
_DAY_FILE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\.jsonl", re.A)
_QUIZ_FILE = re.compile(r"q-(\d{4})(\d{2})(\d{2})-.*\.(json|md)", re.S | re.A)
_QUIZ_FIGURE = re.compile(r"q-(\d{4})(\d{2})(\d{2})-.*\.svg", re.S | re.A)
_CHART_ENDING = ".svg"
# A quiz id, as the engine makes them: q-YYYYMMDD-HHMMSS-<concept or kind>[-n]. The groups are
# the year, the month and the day. It ends at the end of the text (not before a last line
# break), so .match and .fullmatch say the same.
QUIZ_ID = re.compile(r"q-(\d{4})(\d{2})(\d{2})-\d{6}-[A-Za-z0-9_-]+\Z", re.A)
# A dated part key: log-YYYY-MM-W, quiz-YYYY-MM-W or report-YYYY-MM-W. Read with .fullmatch.
DATED_KEY = re.compile(r"(log|quiz|report)-(\d{4})-(\d{2})-([1-5])", re.A)
_DRIVE = re.compile(r"[A-Za-z]:")


def _size_text(n):
    """512000 -> "512 KB", 2000000 -> "2 MB" (the design's units: thousands and millions of bytes)."""
    if n % 1000000 == 0:
        return "%d MB" % (n // 1000000)
    if n % 1000 == 0:
        return "%d KB" % (n // 1000)
    return "%d bytes" % n


# --- why a file stays on its own device ------------------------------------------------

# Files the size limits hold back ("left_out": kept on this device only).
REASON_PROJECT_FILE_TOO_LARGE = ("a project file larger than %s; Etta carries project files up to that size"
                                 % _size_text(C.PROJECT_FILE_MAX_BYTES))
REASON_OTHER_FILE_TOO_LARGE = ("larger than %s, the most Etta carries for a file that is not one of its own"
                               % _size_text(C.OTHER_FILE_MAX_BYTES))
REASON_OTHER_FILES_FULL = ("files that are not Etta's own already take the %s Etta carries for them"
                           % _size_text(C.OTHER_TOTAL_MAX_BYTES))

# Paths that are never carried, by rule ("not_carried").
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
    """The key of the part that carries this file, or None when the file is never carried.

    `relpath` is relative to the Etta folder; "\\" counts as "/". The answer depends on the
    path alone: the size limits are applied by carried_files and choose.
    """
    return _classify(relpath)[0]


def why_not_carried(relpath):
    """Why this path is never carried, in plain words, or None when part_key gives it a key."""
    return _classify(relpath)[1]


def clean_path(relpath):
    """The path as part_key reads it ("\\" made "/", empty and "." names dropped), or None when
    it is not a plain relative path inside the folder (absolute, "..", a folder, empty)."""
    parts = _split(relpath)
    return None if parts is None else "/".join(parts)


def belongs_to(relpath, key):
    """Whether a file at this path may be unpacked from the part with this key.

    True when part_key gives the path that key; under `loose` (reserved for the lean load), any
    carried path. An unpacker checks this for every file, so a damaged or foreign part cannot
    write outside its own files, into .etta-sync/ say.
    """
    found = part_key(relpath)
    if found is None or not is_key(key):
        return False
    return key == LOOSE or found == key


def week_of_month(day):
    """1 for days 1 to 7, 2 for 8 to 14, 3 for 15 to 21, 4 for 22 to 28, 5 for 29 to 31."""
    day = int(day)
    if not 1 <= day <= 31:
        raise ValueError("a day of the month is 1 to 31, not %r" % (day,))
    return (day - 1) // 7 + 1


def dated_key(kind, day):
    """The key of the given kind ("log", "quiz" or "report") for a date: dated_key("quiz",
    date(2026, 12, 20)) is "quiz-2026-12-3"."""
    if kind not in (LOG, QUIZ, REPORT):
        raise ValueError("a dated key is log, quiz or report, not %r" % (kind,))
    return "%s-%04d-%02d-%d" % (kind, day.year, day.month, week_of_month(day.day))


def is_key(key):
    """Whether this text is a key part_key can give (or `loose`). Keys read from the store are
    data: check them with this before using them."""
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
    """The names of a plain relative path, or None."""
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
    """The reason a top-level name is never carried (as a folder, or as a file of that name)."""
    if lower_name == BACKUPS_DIR:
        return REASON_BACKUPS
    if lower_name == EXPORTS_DIR:
        return REASON_EXPORTS
    if lower_name == SYNC_DIR:
        return REASON_SYNC_STATE
    return None


def _folder_reason(lower_folders):
    """The reason nothing inside these folders (names in lower case, outermost first) is carried."""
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
    """The key of a path that no rule leaves out."""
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
    """A lesson subject's or project's folder name as its key spells it."""
    # The same folder name can reach two devices in two Unicode spellings (macOS decomposes
    # accented letters); the key uses one, so both devices name the same part.
    return unicodedata.normalize("NFC", folder)


def _month_folder(name):
    """Whether a folder name is a real month written YYYY-MM, as history/ and quizzes/ use."""
    match = _MONTH_FOLDER.fullmatch(name)
    return match is not None and _real_date(int(match.group(1)), int(match.group(2)), 1) is not None


def _date_of(match):
    """The date in a match whose first three groups are year, month and day, or None."""
    if match is None:
        return None
    return _real_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _real_date(year, month, day):
    """The date, or None when the calendar has no such day (a June 31, say)."""
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


# --- a whole folder ----------------------------------------------------------------------

def carried_files(home):
    """Every file of an Etta folder that the shared record and the export carry, by key.

    Returns {
      "parts":       {key: [{"path", "size", "mtime_ns"}, ...]}, keys in sorted order and each
                     key's files in path order (paths relative, with "/");
      "left_out":    [{"path", "key", "size", "reason"}]: files of a carried kind that a size
                     limit keeps on this device only (what `sync status` lists, and the export
                     names in its left_out);
      "not_carried": [{"path", "reason"}]: what is never carried, by rule. A folder that is
                     not carried at all (backups/, exports/, .etta-sync/, a __pycache__) is
                     listed once, with "/" at the end, and not looked inside. So is a file or
                     folder whose name holds a backslash or is not valid UTF-8 text; a name
                     that is not valid text is shown with the replacement character (U+FFFD)
                     where it cannot be read, so that it can always be printed.
    }
    Links (symbolic links) are never followed or carried, so nothing outside the folder is.
    A folder or file inside the home that cannot be read raises E_BAD_FILE: carrying the rest
    would make a save drop that file from the shared record.
    """
    files, not_carried = _scan(home)
    chosen = choose(files)
    chosen["not_carried"] = sorted(chosen["not_carried"] + not_carried, key=lambda item: item["path"])
    return chosen


def choose(files):
    """Apply part_key and the size limits to a list of files, as carried_files does.

    `files` holds dicts with at least "path" and "size" (any other fields are kept). The
    choice depends only on the paths and sizes, so the same files always give the same
    answer. Project files larger than PROJECT_FILE_MAX_BYTES are left out. `other` files are
    taken in path order: each one larger than OTHER_FILE_MAX_BYTES is left out, and so is each
    one that would take the `other` files carried past OTHER_TOTAL_MAX_BYTES in all (a smaller
    file later in the order may still fit).
    """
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
            other_bytes += size         # only a carried `other` file counts toward their total
        parts.setdefault(key, []).append(dict(item))
    return {"parts": {key: parts[key] for key in sorted(parts)}, "left_out": left_out,
            "not_carried": not_carried}


def _size_limit_reason(key, size, other_bytes):
    """Why a size limit keeps a file of this key and size on its own device, or None when it
    is carried. `other_bytes` is what the `other` files carried so far (in path order) take.
    Only project files and `other` files have a limit."""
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
    """([{"path", "size", "mtime_ns"}] of every ordinary file outside the folders that are never
    carried, [{"path", "reason"}] of those folders, links and special files)."""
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
                continue            # removed while the folder was being read: it is not there
            except OSError as exc:
                raise _unreadable(rel, exc)
    return files, not_carried


def _place_entry(entry, rel, plain, files, not_carried, pending):
    """Put one entry of a folder where the walk keeps it: an ordinary file in `files`, a folder
    to look inside in `pending`, anything else in `not_carried` with its reason. `rel` is its
    path as it is shown, and `plain` whether its name can be carried (_plain_name). The first
    rule that fits decides; a link is never asked what it points to."""
    if entry.is_symlink():
        not_carried.append({"path": rel, "reason": REASON_LINK})
        return
    if not plain:
        # The importer reads "\\" as "/" and a zip cannot name such a file, so it is
        # named and left where it is; a folder of that kind is not looked inside.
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
    """Whether a file or folder name can be carried as it is: no backslash, and valid UTF-8 text."""
    if "\\" in name:
        return False
    try:
        name.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _readable(name):
    """A name that is not valid UTF-8 text, made safe to print: the replacement character (U+FFFD)
    stands for each part of it that cannot be read (Python holds such a part as a lone surrogate)."""
    return "".join("\ufffd" if 0xD800 <= ord(char) <= 0xDFFF else char for char in name)


def _entries(folder, prefix):
    """The entries of one folder, by name. A folder that vanished has none."""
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
    """The E_BAD_FILE error for a file or folder of the home that cannot be read."""
    return EttaError("E_BAD_FILE", "Cannot read %s: %s." % (what, exc),
                     "Make it readable, or move it out of the Etta folder, then run the command again.")
