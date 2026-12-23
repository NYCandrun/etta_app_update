"""The common point of two copies of a record, a sitting set aside for replay, and sitting files.

From docs/design/SYNC.md, sections 7.1, 7.4 and 8.2. When a folder holds work the shared
record lacks, and the shared record has moved on (another device saved first), the
folder's own work is set aside and later replayed on top of the newer record. Three
steps live here; the replay itself is in replay.py.

The common point (section 7.1). The newest sequence number at which the folder's history
and the other record's history hold the identical event line: every event up to it is in
both, every event of the folder after it is work the other record may lack. Given the
head, its chain of recent heads is checked first (each names a sequence number and the
SHA-256 of the history line at that number); otherwise, or when nothing in the chain
matches, the two histories are compared line by line. The folder's own .etta-sync/base.json
is never read: if a save was wrongly taken as done, the store's chain does not name it, so
the common point falls before that save and nothing of it is lost.

Setting a sitting aside (section 7.1). Everything the replay needs, copied out of the
folder before the newer record replaces its files, and read back to check it:

  aside.json          what was set aside, and from which learner (written last, so a
                      folder without it was never finished)
  events.jsonl        every event of the folder after the common point, each line exactly
                      as the history holds it, in sequence order
  pending-quiz.json   the quiz in progress, if there was one (its answer key still sealed)
  state.json          the folder's state.json as it was, for reference
  files/<path>        the learner's files changed since the common point's time: quiz
                      records and reports, lesson notes, charts, project files and any
                      other file, at their own paths and with their own modification times

The replay keeps its progress beside these, in replay.json.

The sitting file (sections 7.4 and 8.2). exports/etta-sitting-<date>.zip: the set-aside
content without the old state, with the record id, the learner's created_at and the common
point. It is small, so a learner on a phone can download it when the shared record cannot
take the work, and bring it back later; another learner's sitting file is refused, and one
that goes on from an event line the learner's folder does not hold is refused until the
learner has said it is theirs (read_sitting_file).

Nothing here touches the store, and nothing writes in the learner's folder except a
sitting file, and a set-aside copy kept inside the folder's .etta-sync/. The learner's
own files are only read.

Code that calls these functions with arguments of the wrong kind gets ValueError, as in the
other engine modules. What the tutor can act on (a damaged file, another learner's file, a
failed write) is an EttaError with a fix.

For a reviewer
--------------

What this module owns. Deciding where two histories part (the common point), deciding what
is set aside and writing it as a checked copy, and writing and reading a sitting file. What
becomes of the work set aside is replay.py's business, not this module's.

What it must never do.
  - Change, move or delete anything in the learner's folder. The folder is read; the only
    writes are a set-aside copy (in `aside_dir` and, while it is being written, in
    "<aside_dir>.partial") and a sitting file at the path the caller gives.
  - Read .etta-sync/base.json, or take anyone's word for what was saved: the common point
    comes from the history lines themselves and from the head's chain.
  - Use a set-aside copy or a sitting file before it is checked, or write anything when a
    check fails.
  - Take one learner's sitting for another's: the record id and created_at are compared
    before a sitting file is unpacked into a copy, and so is the common point's event line
    with the folder's history. A created_at is one second, which two learners can share, so
    a file whose line the folder does not hold is unpacked only on the learner's own word
    (`same_learner`), never on the engine's guess.

Invariants to hold it to.
  - History lines are copied as bytes, never parsed and written again: events.jsonl holds
    each line exactly as the history holds it, so its SHA-256 (the "tip") still names it.
  - A line counts as an event only when it is a JSON object with a whole-number "seq"
    (_event_of); every reader of a history or of events.jsonl here uses that one rule.
  - events.jsonl holds only events after the common point, in order of sequence number
    (two events may share a number; none may go down). _events_from and _checked_events
    refuse a file that breaks this.
  - `aside_dir` holds a whole, checked copy or nothing: everything is written beside it,
    read back and compared, and moved into place in one step, with aside.json written last.
  - A path named by a manifest is used only once partkeys.clean_path returns it unchanged
    and partkeys.part_key places it among the learner's own files (_is_learner_key), so a
    damaged or hostile manifest cannot name the engine's files or a file outside the copy.
  - Checks run in a fixed order and the first that fails is the one reported; the tests and
    the tutor's replies depend on which message comes first.
  - Lists are written in a fixed order (events by sequence number, files by path, types in
    alphabetical order), so a copy's lists do not depend on the order the folder was read in.

The best order to read it in.
  1. _read_history, _event_of and _index: how a history is read and indexed by number.
  2. find_common_point, then _chain_points and _before_first_difference: where two
     histories part.
  3. set_aside, then learner_files_since and _named_files (which files go with the
     events), then _write_aside (written beside, checked, moved into place).
  4. read_aside and _events_from: how a copy is checked each time it is used.
  5. write_sitting_file, then read_sitting_file with _open_sitting_file and
     _checked_contents: the same content as one zip, and the checks made on the way back.
"""

import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone

from . import clock, partkeys, store, syncids, transfer
from . import constants as C
from .errors import EttaError

# --- names --------------------------------------------------------------------------------

ASIDE_KIND = "sitting-aside"      # aside.json's "kind"
ASIDE_FORMAT = 1                  # aside.json's "format"; a reader refuses a higher one
SITTING_KIND = "sitting"          # the sitting file's "kind"
SITTING_FORMAT = 1                # the sitting file's "format"

MANIFEST_FILE = "aside.json"
EVENTS_FILE = "events.jsonl"
PENDING_COPY = "pending-quiz.json"
STATE_COPY = "state.json"
FILES_DIR = "files"
SITTING_MANIFEST = "etta-sitting.json"     # the first member of a sitting file
SITTING_PREFIX = "etta-sitting-"           # exports/etta-sitting-<date>.zip
SITTING_SUFFIX = ".zip"

SOURCE_FOLDER = "folder"                   # aside.json "source": set aside from a folder ...
SOURCE_SITTING_FILE = "sitting file"       # ... or brought back from a sitting file

# Why a learner file was set aside (the "why" of each entry of aside.json's "files").
WHY_CHANGED = "changed since the common point"
WHY_NAMED = "named by an event set aside"
WHY_NEW = "not in the other record"

# A learner file changed up to this long before the common point's time is set aside as
# well. The device that wrote the event at the common point may have had a clock running a
# little ahead of this one; setting aside a file too many costs only a few bytes, because
# the replay copies a file only where the newer record lacks it.
CLOCK_ALLOWANCE_SECONDS = C.ASIDE_CLOCK_ALLOWANCE_SECONDS

# Learner files are every carried file outside these parts: the core (state, marker,
# pending quiz), the history weeks and the archive belong to the engine, and the views
# (dashboard.html, PROGRESS.md) are worked out from the record, so the dashboard command
# writes them again.
_ENGINE_KEYS = (partkeys.CORE, partkeys.ARCHIVE, partkeys.VIEWS)
_LOG_KEY_PREFIX = partkeys.LOG + "-"

_COPIES = {"events": EVENTS_FILE, "pending": PENDING_COPY, "state": STATE_COPY}   # aside.json entry: its file
_PARTIAL_SUFFIX = ".partial"               # where a set-aside copy is written before it is checked
_PARTIAL_MARKER = ".etta-partial"          # ... marked as Etta's, so a leftover can be cleared
_HEX64 = re.compile(r"[0-9a-fA-F]{64}")
_QUIZ_ID = partkeys.QUIZ_ID
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_FEEDBACK_FROM_EVALUATION = re.compile(r"evaluation-(.+)\.json")
_NANOSECONDS = 1000000000


# --- one history, line by line ------------------------------------------------------------

class _Line(object):
    """One usable history line: its sequence number, its bytes without the line ending,
    the event it holds and the day file it came from (relative to the folder)."""

    __slots__ = ("seq", "raw", "event", "path")

    def __init__(self, seq, raw, event, path):
        self.seq = seq
        self.raw = raw
        self.event = event
        self.path = path

    @property
    def tip(self):
        """The SHA-256 of the line's bytes: what a head's chain names the line by."""
        return syncids.tip_hash(self.raw)


def _read_history(home):
    """(every usable line of the folder's history in file order, the unreadable lines by day file).

    A line is usable when it holds a JSON object with a whole-number "seq", as the engine's own
    reader requires; a torn or damaged line is counted, not used. Blank lines are skipped.
    """
    lines, unreadable = [], {}
    for path in store.history_paths(home):
        rel = os.path.relpath(path, home).replace(os.sep, "/")
        try:
            handle = open(path, "rb")
        except OSError:
            continue
        with handle:
            for data in handle:
                raw = _without_ending(data)
                if not raw.strip():
                    continue
                event = _event_of(raw)
                if event is None:
                    unreadable[rel] = unreadable.get(rel, 0) + 1
                else:
                    lines.append(_Line(event["seq"], raw, event, rel))
    return lines, unreadable


def _without_ending(data):
    """A history line's bytes without its line ending, "\\n" or "\\r\\n". A "\\r" that ends a
    file with no "\\n" after it is kept as part of the line."""
    if data.endswith(b"\n"):
        data = data[:-1]
        if data.endswith(b"\r"):
            data = data[:-1]
    return data


def _event_of(raw):
    """The event a history line holds, or None when the line is not a JSON object with a
    whole-number "seq" (true and false do not count as numbers)."""
    try:
        event = json.loads(raw.decode("utf-8"))
    except ValueError:      # includes a line cut off part-way through a character
        return None
    if isinstance(event, dict) and type(event.get("seq")) is int:
        return event
    return None


def _index(lines):
    """{sequence number: [the distinct line hashes held at it, in order]}."""
    index = {}
    for line in lines:
        tips = index.setdefault(line.seq, [])
        tip = line.tip
        if tip not in tips:
            tips.append(tip)
    return index


# --- the common point ---------------------------------------------------------------------

def common_point(home, store_home, head=None):
    """The newest sequence number at which this folder's history and the other record's history
    hold the identical event line, with no earlier number at which they hold different lines, or
    None when there is none.

    `store_home` is a folder holding the other record (a whole load of the shared record, or
    another copy of this learner's folder); it may be None when `head` is given. `head` is
    the shared record's head, if it has been read; its chain is checked first (see
    find_common_point). This folder's .etta-sync/base.json is never read.
    """
    found = find_common_point(home, store_home, head)
    return None if found is None else found["seq"]


def find_common_point(home, store_home, head=None):
    """The common point with what is known about it, or None.

    Returns {"seq", "at", "tip", "by"}: the sequence number, the time and the SHA-256 of the
    event line at it, and how it was found ("chain" or "history").

    A sequence number counts as shared only when every line this folder holds at it is the
    other record's line there, byte for byte (two lines at one number, left by two commands
    that once ran at the same moment, count only if the other record holds both).

    With `head`: the head's own sequence number and tip, then each entry of its chain (newest
    first; an entry is {"seq", "tip", ...} or [gen, plan, seq, tip], and a whole number read
    back as 3.0 counts as 3) are compared with this folder's lines. An entry is passed over
    when `store_home` holds a different line at that number (the other record's history no
    longer agrees with it). From the first entry that matches, the point moves forward
    through every following line both histories hold, when `store_home` is given. When no
    entry matches, or there is no head, the two histories are compared: the newest shared
    sequence number of this folder's history is the point.

    With `store_home`, a point found either way holds only if the two histories agree at
    every earlier number both of them hold: where they differ at one, the point falls back to
    the newest shared number before the first difference (_before_first_difference).
    """
    if store_home is None and head is None:
        raise ValueError("find_common_point needs the other record's folder, its head, or both")
    if head is not None and not isinstance(head, dict):
        raise ValueError("a head is a JSON object, not %r" % (type(head).__name__,))
    mine_lines, _unreadable = _read_history(home)
    mine = _index(mine_lines)
    other = None
    if store_home is not None:
        other = _index(_read_history(store_home)[0])

    found, by = None, None
    if head is not None:
        for seq, tip in _chain_points(head):
            if mine.get(seq) != [tip]:
                continue
            if other is not None and seq in other and tip not in other[seq]:
                continue        # the other record's history no longer holds this line
            found, by = seq, "chain"
            break
        if found is not None and other is not None:
            following = found + 1
            while _shared(mine, other, following):
                found = following
                following += 1
    if found is None and other is not None:
        for seq in sorted(mine, reverse=True):
            if _shared(mine, other, seq):
                found, by = seq, "history"
                break
    if found is not None and other is not None:
        found, by = _before_first_difference(mine, other, found, by)
    if found is None:
        return None
    line = _first_line(mine_lines, found)
    return {"seq": found, "at": line.event.get("at"), "tip": line.tip, "by": by}


def _before_first_difference(mine, other, found, by):
    """The point, moved back when the two histories differ before it.

    An identical line says nothing about the lines before it: an event line holds nothing that
    ties it to the one before, so two folders whose events' origins start alike (copies of one
    folder made by hand, see store._new_origin) that ran the same command in the same second
    write the same line after different histories. When both histories hold an earlier number
    with different lines, the point is the newest shared number before the first of those (or
    there is none). An earlier point is the safe side: more is set aside, and the replay drops
    what the record already holds."""
    differ = [seq for seq in mine if seq < found and seq in other and not _shared(mine, other, seq)]
    if not differ:
        return found, by
    first = min(differ)
    below = [seq for seq in mine if seq < first and _shared(mine, other, seq)]
    return (max(below), "history") if below else (None, None)


def _shared(mine, other, seq):
    """Whether both histories hold `seq` and every line this folder holds at it is among the
    other record's lines there."""
    tips = mine.get(seq)
    return bool(tips) and seq in other and all(tip in other[seq] for tip in tips)


def _first_line(lines, seq):
    """The first line, in file order, with this sequence number, or None."""
    for line in lines:
        if line.seq == seq:
            return line
    return None


def _chain_points(head):
    """[(sequence number, tip)] from the head itself and its chain, newest number first."""
    entries = [head]
    chain = head.get("chain")
    if isinstance(chain, (list, tuple)):
        entries.extend(chain)
    points = []
    for entry in entries:
        point = _chain_point(entry)
        if point is not None and point not in points:
            points.append(point)
    points.sort(key=lambda point: point[0], reverse=True)    # a sort keeps entries with one number in order
    return points


def _chain_point(entry):
    """(sequence number, tip in lower case) from one entry of a head's chain, or None when the
    entry is of neither form, or does not hold a sequence number of 0 or more and a tip of 64
    hexadecimal digits."""
    if isinstance(entry, dict):
        seq, tip = entry.get("seq"), entry.get("tip")
    elif isinstance(entry, (list, tuple)) and len(entry) == 4:
        seq, tip = entry[2], entry[3]
    else:
        return None
    seq = _whole(seq)
    if seq is None or seq < 0 or not isinstance(tip, str) or _HEX64.fullmatch(tip) is None:
        return None
    return seq, tip.lower()


def _whole(value):
    """An integer from an integer, or from a whole number the store read back as a double."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


# --- setting a sitting aside ------------------------------------------------------------------

def set_aside(home, seq, aside_dir, store_home=None, now=None):
    """Copy out of the folder everything after the common point `seq`, and check the copy.

    Writes, in `aside_dir` (which must not exist yet, or be empty):
      - events.jsonl: every event of the folder's history after `seq`, each line exactly as
        the history holds it, in sequence order;
      - pending-quiz.json: the quiz in progress, if any, exactly as it is;
      - state.json: the folder's state.json as it is, for reference;
      - files/<path>: the learner's files (see learner_files_since) changed since the time of
        the event at `seq`, named by an event set aside, or, when `store_home` holds the
        other record, missing from it; each with its own modification time;
      - aside.json, last: what was set aside, the learner's record id and created_at, and the
        common point.
    Everything is written to "<aside_dir>.partial" first, read back and checked, and only then
    moved to `aside_dir`, so `aside_dir` either holds a whole, checked copy or does not exist.
    A ".partial" folder left by an interrupted call is cleared first. The learner's folder is
    only read.

    `aside_dir` may not be inside the learner's folder unless it is inside .etta-sync/, so a
    set-aside copy is never carried or exported. `seq` must be a sequence number this
    folder's history holds, as common_point gives it.

    Returns the summary described in summary_of.
    """
    if type(seq) is not int or seq < 0:
        raise ValueError("set_aside needs the common point as a whole sequence number, not %r" % (seq,))
    home = os.path.abspath(home)
    aside_dir = _checked_aside_dir(home, aside_dir)
    now = now or clock.now()
    lines, unreadable = _read_history(home)
    at_point = [line for line in lines if line.seq == seq]
    if not at_point:
        raise ValueError("this folder's history holds no event at sequence number %d" % seq)
    point_line = at_point[0]
    after = sorted((line for line in lines if line.seq > seq), key=lambda line: line.seq)

    learner = _learner_of(home)
    point_time = _earliest_time(at_point)
    named = _named_files([line.event for line in after])
    chosen, left_out = learner_files_since(home, point_time, named, store_home)

    # The folder is read in this order (events, quiz in progress, state, learner files), and
    # `blobs` keeps it: it is the order the copy is written in.
    blobs = [(EVENTS_FILE, b"".join(line.raw + b"\n" for line in after), None)]
    pending = _engine_file_copy(home, store.PENDING_FILE, PENDING_COPY, _pending_info, blobs)
    state_info = _engine_file_copy(home, store.STATE_FILE, STATE_COPY, _state_info, blobs)
    files = _learner_file_copies(home, chosen, blobs)

    manifest = {
        "app": "Etta", "kind": ASIDE_KIND, "format": ASIDE_FORMAT, "source": SOURCE_FOLDER,
        "record": syncids.record_id(learner["created_at"]), "created_at": learner["created_at"],
        "settings": learner["settings"],
        "common_point": {"seq": seq, "at": point_line.event.get("at"), "tip": point_line.tip},
        "set_aside_at": clock.iso(now),
        "events": _events_info(after),
        "pending": pending, "state": state_info, "files": files,
        "left_out": left_out,
        "unreadable_lines": _unreadable_after(unreadable, point_line.path),
    }
    _write_aside(aside_dir, manifest, blobs)
    return summary_of(aside_dir, read_aside(aside_dir))


def _engine_file_copy(home, name, copy_name, describe, blobs):
    """The aside.json entry for one of the engine's own files kept beside the events (the quiz
    in progress, the state as it was), or None when the folder has no such file.

    `describe` reads what the entry says from the file's bytes. The bytes themselves are added
    to `blobs` under `copy_name`, with the file's own modification time."""
    data, mtime_ns = _read_file(home, name)
    if data is None:
        return None
    entry = dict(describe(data), file=copy_name)
    blobs.append((copy_name, data, mtime_ns))
    return entry


def _learner_file_copies(home, chosen, blobs):
    """The aside.json "files" entries ({"path", "why"}) for the learner files chosen, in the
    order given. Each file's bytes are added to `blobs` under files/<path>, with its own
    modification time."""
    files = []
    for item in chosen:
        data, mtime_ns = _read_file(home, item["path"])
        if data is None:
            continue        # removed while the folder was being read: it is not there
        files.append({"path": item["path"], "why": item["why"]})
        blobs.append((FILES_DIR + "/" + item["path"], data, mtime_ns))
    return files


def learner_files_since(home, since, named=(), store_home=None):
    """The learner's files to set aside: ([{"path", "size", "mtime_ns", "why"}], [left out]).

    Learner files are the files the shared record carries outside the core (state, marker,
    pending quiz), the history, the archive and the views: quiz records and reports, lesson
    notes, charts, project files and any other file. One is chosen when
      - it changed at or after `since` (a datetime) less CLOCK_ALLOWANCE_SECONDS, or `since`
        is None (the time is not known, so every learner file is chosen);
      - its path is in `named`; or
      - `store_home` is given and holds no file at that path (a file copied in with an old
        date kept is found this way).
    The second list names the learner files that changed since `since` but that the shared
    record does not carry because of their size ({"path", "size", "reason"}): they stay in
    the folder and are not set aside.
    """
    found = partkeys.carried_files(home)
    threshold = None
    if since is not None:
        threshold = _ns_of(since) - CLOCK_ALLOWANCE_SECONDS * _NANOSECONDS
    if isinstance(named, (list, tuple)):
        named = set(named)
    chosen = []
    for key, items in found["parts"].items():
        if not _is_learner_key(key):
            continue
        for item in items:
            why = _why_set_aside(item, threshold, named, store_home)
            if why:
                chosen.append(dict(item, why=why))
    chosen.sort(key=lambda item: item["path"])
    return chosen, _left_out_since(home, found["left_out"], threshold)


def _why_set_aside(item, threshold, named, store_home):
    """Why one learner file is set aside (WHY_CHANGED, WHY_NAMED or WHY_NEW), or None when it
    is not. The three reasons are tried in that order and the first that holds is the one
    recorded; `threshold` is in nanoseconds, or None when every learner file is chosen."""
    if threshold is None or item["mtime_ns"] >= threshold:
        return WHY_CHANGED
    if item["path"] in named:
        return WHY_NAMED
    if store_home is not None and not os.path.isfile(os.path.join(store_home, *item["path"].split("/"))):
        return WHY_NEW
    return None


def _left_out_since(home, too_large, threshold):
    """[{"path", "size", "reason"}] for the learner files among `too_large` (the files the
    shared record does not carry because of their size) that changed at or after `threshold`.
    A file that has gone since the folder was listed is passed over."""
    left_out = []
    for item in too_large:
        if not _is_learner_key(item["key"]):
            continue
        try:
            mtime_ns = os.stat(os.path.join(home, *item["path"].split("/"))).st_mtime_ns
        except OSError:
            continue
        if threshold is None or mtime_ns >= threshold:
            left_out.append({"path": item["path"], "size": item["size"], "reason": item["reason"]})
    return left_out


def _is_learner_key(key):
    """Whether a part of the carried record holds the learner's own files (see _ENGINE_KEYS)."""
    return key not in _ENGINE_KEYS and not key.startswith(_LOG_KEY_PREFIX)


def _named_files(events):
    """The learner files the given events wrote and a replay reads (see _Named)."""
    named = _Named()
    for event in events:
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        quiz_id = payload.get("quiz_id")
        match = _QUIZ_ID.fullmatch(quiz_id) if isinstance(quiz_id, str) else None
        if match:
            folder = "%s/%s-%s/" % (partkeys.QUIZZES_DIR, match.group(1), match.group(2))
            named.paths.update((folder + quiz_id + ".json", folder + quiz_id + ".md"))
            named.quiz_ids.add(quiz_id)
        kind = event.get("type")
        concept = payload.get("concept")
        if kind in ("lesson_done", "lesson_notes") and _plain_name(concept):
            named.lesson_concepts.add(concept)
        project = payload.get("project")
        if kind == "project_record" and _plain_name(project):
            folder = "%s/%s/" % (partkeys.PROJECTS_DIR, project)
            evaluation = payload.get("evaluation")
            if _plain_name(evaluation):
                named.paths.add(folder + evaluation)
                feedback = _FEEDBACK_FROM_EVALUATION.fullmatch(evaluation)
                if feedback:
                    named.paths.add(folder + "feedback-%s.md" % feedback.group(1))
            files = payload.get("files")
            for name in files if isinstance(files, list) else []:
                if _plain_name(name):
                    named.paths.add(folder + name)
    return named


class _Named(object):
    """The learner files that events set aside wrote, and that a replay reads:
      - each quiz's record and report (quizzes/YYYY-MM/<quiz id>.json and .md) and its
        figures (charts/<quiz id>-<question>.svg);
      - the notes of each lesson finished, and of each lesson whose page was corrected
        (lessons/<subject>/<concept>-<title>.md);
      - each project record's feedback and evaluation files, and the files it reviewed
        (projects/<project>/<name>).
    The engine's own folder names are compared in lower case, as partkeys compares them."""

    def __init__(self):
        self.paths = set()
        self.quiz_ids = set()
        self.lesson_concepts = set()

    def __contains__(self, path):
        """Whether `path` is one of the files named, by its whole path or, for lesson notes and
        quiz figures, by the start of its file name."""
        parts = path.split("/")
        parts[0] = parts[0].lower()
        if "/".join(parts) in self.paths:
            return True
        if len(parts) == 3 and parts[0] == partkeys.LESSONS_DIR:
            return any(parts[2].startswith(concept + "-") for concept in self.lesson_concepts)
        if len(parts) == 2 and parts[0] == partkeys.CHARTS_DIR:
            return any(parts[1].startswith(quiz_id + "-") for quiz_id in self.quiz_ids)
        return False


def _plain_name(name):
    """A single file or folder name: no folders, nothing that climbs out."""
    return (isinstance(name, str) and name not in ("", ".", "..") and "/" not in name
            and "\\" not in name and "\x00" not in name)


# --- what the folder holds ----------------------------------------------------------------------

def _learner_of(home):
    """{"created_at", "settings": {"tz", "utc_offset_minutes"}} of the folder's learner.

    Read from state.json, or state.json.bak, whichever first passes its checksum; when neither
    does, from the record as the engine loads it (which recovers it from the backups or the
    history)."""
    state = None
    for name in (store.STATE_FILE, store.BAK_FILE):
        data, _mtime = _read_file(home, name)
        if data is not None and _state_info(data)["checksum_ok"]:
            state = _json_object(data)
            break
    if state is None:
        state = store.load(home)
    created_at = state.get("created_at")
    if not isinstance(created_at, str) or not created_at:
        raise EttaError("E_STATE_UNRECOVERABLE",
                        "The learner's record in %s does not say when it was created, so it cannot be "
                        "told apart from another learner's." % home,
                        "Run doctor on this folder and follow what it says. Nothing was set aside.")
    settings = state.get("settings") if isinstance(state.get("settings"), dict) else {}
    return {"created_at": created_at,
            "settings": {"tz": settings.get("tz"), "utc_offset_minutes": settings.get("utc_offset_minutes")}}


def _read_file(folder, relpath):
    """(bytes, modification time in nanoseconds) of a file, or (None, None) when there is none."""
    path = os.path.join(folder, *relpath.split("/"))
    try:
        with open(path, "rb") as handle:
            data = handle.read()
            mtime_ns = os.fstat(handle.fileno()).st_mtime_ns
    except FileNotFoundError:
        return None, None
    except IsADirectoryError:
        return None, None
    except OSError as exc:
        raise EttaError("E_BAD_FILE", "Cannot read %s: %s." % (relpath, exc),
                        "Make it readable, or move it out of the Etta folder, then run the command again.")
    return data, mtime_ns


def _json_object(data):
    """The JSON object these bytes hold, or None when there are no bytes, they are not JSON in
    UTF-8, or the JSON is not an object."""
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _pending_info(data):
    """What the quiz in progress is, from its file's bytes (the answer key stays sealed)."""
    pending = _json_object(data)
    if pending is None:
        return {"quiz_id": None, "kind": None, "concept": None, "answered": False, "damaged": True}
    quiz_id = pending.get("quiz_id")
    return {"quiz_id": quiz_id if isinstance(quiz_id, str) else None,
            "kind": pending.get("kind") if isinstance(pending.get("kind"), str) else None,
            "concept": pending.get("concept") if isinstance(pending.get("concept"), str) else None,
            "answered": pending.get("answers") is not None, "damaged": False}


def _state_info(data):
    """What aside.json says of the state kept for reference: its sequence number (None when it
    is not a whole number) and whether its checksum holds. Bytes that are not a JSON object
    give {"seq": None, "checksum_ok": False}."""
    state = _json_object(data)
    if state is None:
        return {"seq": None, "checksum_ok": False}
    try:
        good = state.get("checksum") == store.checksum(state)
    except (TypeError, ValueError):
        good = False
    seq = state.get("seq")
    return {"seq": seq if type(seq) is int else None, "checksum_ok": good}


def _events_info(lines):
    """What aside.json says of the events set aside: how many, the first and last sequence
    numbers, and how many of each type (types in alphabetical order; a type that is not text
    is counted as "unknown")."""
    kinds = {}
    for line in lines:
        kind = line.event.get("type")
        kind = kind if isinstance(kind, str) else "unknown"
        kinds[kind] = kinds.get(kind, 0) + 1
    return {"file": EVENTS_FILE, "count": len(lines),
            "first_seq": lines[0].seq if lines else None, "last_seq": lines[-1].seq if lines else None,
            "types": {kind: kinds[kind] for kind in sorted(kinds)}}


def _unreadable_after(unreadable, point_path):
    """Damaged lines in the day file holding the common point and in every later one: lines
    that may have been events after the point, which nothing can replay."""
    return sum(count for path, count in unreadable.items() if path >= point_path)


def _earliest_time(lines):
    """The earliest "at" among these lines, as a datetime, or None when none holds a time."""
    times = [clock.parse_iso(line.event.get("at")) for line in lines]
    times = [when for when in times if when is not None]
    return min(times) if times else None


def _ns_of(when):
    """Nanoseconds since 1970 of an aware datetime (one without a time zone is taken as UTC)."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    delta = when - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * _NANOSECONDS + delta.microseconds * 1000


def _checked_aside_dir(home, aside_dir):
    """The absolute set-aside folder, refused (ValueError) where a copy must not go."""
    if not isinstance(aside_dir, str) or not aside_dir:
        raise ValueError("a set-aside folder is a path, not %r" % (aside_dir,))
    aside_dir = os.path.abspath(aside_dir)
    if home is not None:
        real_home, real_aside = os.path.realpath(home), os.path.realpath(aside_dir)
        if _inside(real_aside, real_home):
            raise ValueError("%s holds the learner's folder; a set-aside copy goes in a folder of its own"
                             % aside_dir)
        sync_dir = os.path.join(real_home, syncids.SYNC_DIR)
        if _inside(real_home, real_aside) and not _inside(sync_dir, real_aside):
            raise ValueError("a set-aside copy inside the learner's folder goes in %s, so it is never "
                             "carried or exported, not in %s" % (sync_dir, aside_dir))
    if os.path.isdir(aside_dir):
        if os.listdir(aside_dir):
            raise ValueError("%s already holds files; set each sitting aside in a new folder" % aside_dir)
    elif os.path.lexists(aside_dir):
        raise ValueError("%s is a file, not a folder" % aside_dir)
    return aside_dir


def _inside(folder, path):
    """Whether `path` is `folder` or inside it (both absolute)."""
    try:
        return os.path.commonpath([folder, path]) == folder
    except ValueError:      # different drives
        return False


# --- writing and checking a set-aside copy ----------------------------------------------------------

def _write_aside(aside_dir, manifest, blobs):
    """Write `blobs` ([(relative path, bytes, modification time in nanoseconds or None)]) and the
    manifest into "<aside_dir>.partial", check every byte read back, then move it to `aside_dir`.

    The manifest gains each blob's size and SHA-256 (and modification time, as text): the
    events and pending entries already there, the files entries by path, and the state entry.
    """
    partial = aside_dir + _PARTIAL_SUFFIX
    _clear_partial(partial)
    os.makedirs(partial)
    store.write_raw(partial, _PARTIAL_MARKER, b"Etta is setting a sitting aside here.\n", None)
    written = {}
    for rel, data, mtime_ns in blobs:
        store.write_raw(partial, rel, data, mtime_ns)
        written[rel] = {"size": len(data), "sha256": _sha256(data),
                        "mtime_ns": None if mtime_ns is None else str(mtime_ns)}
    _describe(manifest, written)
    for rel, expected in written.items():
        data, _mtime = _read_file(partial, rel)
        if data is None or _sha256(data) != expected["sha256"]:
            raise _not_written(aside_dir, "%s did not read back as it was written" % rel)
    if manifest["events"]["count"] != len(_events_from(partial, manifest, aside_dir)):
        raise _not_written(aside_dir, "the events did not read back as they were written")
    text = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    store.write_raw(partial, MANIFEST_FILE, text.encode("utf-8"), None)
    if _json_object(_read_file(partial, MANIFEST_FILE)[0]) != manifest:
        raise _not_written(aside_dir, "%s did not read back as it was written" % MANIFEST_FILE)
    try:
        if os.path.isdir(aside_dir):
            os.rmdir(aside_dir)         # an empty folder made ready for it
        os.makedirs(os.path.dirname(aside_dir), exist_ok=True)
        os.rename(partial, aside_dir)
    except OSError as exc:
        raise _not_written(aside_dir, "it could not be moved into place (%s)" % exc)
    try:
        os.remove(os.path.join(aside_dir, _PARTIAL_MARKER))
    except OSError:
        pass        # harmless: a reader looks only at the files aside.json lists


def _describe(manifest, written):
    """Add to the manifest what was written: the size, SHA-256 and modification time of each
    copy it names, and the total as "bytes". `written` is {relative path: {"size", "sha256",
    "mtime_ns"}}."""
    for key in ("events", "pending", "state"):
        entry = manifest.get(key)
        if isinstance(entry, dict) and entry.get("file") in written:
            entry.update(written[entry["file"]])
    for entry in manifest["files"]:
        entry.update(written[FILES_DIR + "/" + entry["path"]])
    manifest["bytes"] = sum(item["size"] for item in written.values())


def _clear_partial(partial):
    """Remove a ".partial" folder an interrupted call left, after checking it is Etta's."""
    if not os.path.lexists(partial):
        return
    if not os.path.isdir(partial) or os.path.islink(partial) \
            or not os.path.isfile(os.path.join(partial, _PARTIAL_MARKER)):
        raise ValueError("%s is in the way and was not left by Etta; move it, then try again" % partial)
    shutil.rmtree(partial)


def _not_written(aside_dir, what):
    """The E_WRITE_FAILED error for a set-aside copy that could not be written whole (returned,
    for the caller to raise)."""
    return EttaError("E_WRITE_FAILED",
                     "The copy of this sitting being set aside in %s was not written whole: %s." % (aside_dir, what),
                     "Nothing was set aside, and the learner's folder was not changed. Check the folder is "
                     "connected, writable and has free space, then run the command again.")


def _sha256(data):
    """The SHA-256 of the bytes, as 64 hexadecimal digits in lower case."""
    return hashlib.sha256(data).hexdigest()


# --- reading a set-aside copy -------------------------------------------------------------------------

def read_aside(aside_dir, check=True):
    """The manifest (aside.json) of a set-aside copy, checked.

    Refuses, with E_BAD_FILE, a folder whose aside.json is missing or damaged, written by a
    newer Etta, or (with `check`) whose files are missing or differ from what aside.json says.
    """
    data, _mtime = _read_file(aside_dir, MANIFEST_FILE)
    manifest = _json_object(data)
    if manifest is None:
        raise _bad_aside(aside_dir, "its %s is missing or damaged" % MANIFEST_FILE)
    if manifest.get("app") != "Etta" or manifest.get("kind") != ASIDE_KIND:
        raise _bad_aside(aside_dir, "its %s is not a record of a sitting set aside" % MANIFEST_FILE)
    version = manifest.get("format")
    if type(version) is not int or version > ASIDE_FORMAT:
        raise _bad_aside(aside_dir, "it was written by a newer version of Etta (format %r)" % (version,))
    entries = [(_COPIES[key], manifest.get(key)) for key in ("events", "pending", "state")
               if manifest.get(key) is not None]
    files = manifest.get("files")
    if not isinstance(manifest.get("events"), dict) or not isinstance(files, list) \
            or not all(isinstance(entry, dict) for entry in [entry for _name, entry in entries] + files):
        raise _bad_aside(aside_dir, "its %s is incomplete" % MANIFEST_FILE)
    for entry in files:
        if partkeys.clean_path(entry.get("path")) != entry.get("path") \
                or not _is_learner_key(partkeys.part_key(entry["path"]) or partkeys.CORE):
            raise _bad_aside(aside_dir, "it names %r, which is not a learner's file" % (entry.get("path"),))
    for name, entry in entries:
        if entry.get("file") != name:
            raise _bad_aside(aside_dir, "its %s names %r where it keeps %s" % (MANIFEST_FILE, entry.get("file"), name))
    if check:
        for name, entry in entries:
            _check_blob(aside_dir, name, entry)
        for entry in files:
            _check_blob(aside_dir, FILES_DIR + "/" + entry["path"], entry)
        if len(_events_from(aside_dir, manifest, aside_dir)) != manifest["events"].get("count"):
            raise _bad_aside(aside_dir, "its events do not match %s" % MANIFEST_FILE)
    return manifest


def _check_blob(aside_dir, rel, entry):
    """Refuse (E_BAD_FILE) a set-aside copy in which this file is missing, or no longer has the
    size and SHA-256 that aside.json gives."""
    data, _mtime = _read_file(aside_dir, rel)
    if data is None:
        raise _bad_aside(aside_dir, "%s is missing" % rel)
    if len(data) != entry.get("size") or _sha256(data) != entry.get("sha256"):
        raise _bad_aside(aside_dir, "%s has changed since it was set aside" % rel)


def aside_events(aside_dir):
    """The events set aside, in sequence order, each as the history held it (a dict)."""
    manifest = read_aside(aside_dir)
    return _events_from(aside_dir, manifest, aside_dir)


def _events_from(folder, manifest, aside_dir):
    """The events in `folder`'s events.jsonl, in the order the file holds them.

    Refused with E_BAD_FILE: a missing file, a line that is not an event, an event at or before
    the common point, and an event with a lower sequence number than the one before it. The
    error names `aside_dir`; `folder` is another folder only while a copy is still being written
    ("<aside_dir>.partial")."""
    data, _mtime = _read_file(folder, EVENTS_FILE)
    if data is None:
        raise _bad_aside(aside_dir, "%s is missing" % EVENTS_FILE)
    events, previous = [], None
    after = (manifest.get("common_point") or {}).get("seq")
    for raw in _split_lines(data):
        event = _event_of(raw)
        if event is None or (type(after) is int and event["seq"] <= after) \
                or (previous is not None and event["seq"] < previous):
            raise _bad_aside(aside_dir, "%s holds a line that is not an event after the common point" % EVENTS_FILE)
        previous = event["seq"]
        events.append(event)
    return events


def _split_lines(data):
    """The lines of an events file, each without its "\\n" (the file ends with one, or is empty)."""
    if not data:
        return []
    if data.endswith(b"\n"):
        data = data[:-1]
    return data.split(b"\n")


def _bad_aside(aside_dir, what):
    """The E_BAD_FILE error for a set-aside copy that cannot be used (returned, for the caller
    to raise). Its "aside" is the copy's folder, for a caller that has to know which sitting
    the refusal is about (synccmds._save_error): the sentence is for people, not for that."""
    error = EttaError("E_BAD_FILE", "The sitting set aside in %s cannot be used: %s." % (aside_dir, what),
                     "Nothing was replayed from it, and it was left as it is. Tell the learner that the work "
                     "set aside there could not be read back, and ask whether they kept a sitting file "
                     "(exports/etta-sitting-<date>.zip) that can be brought back instead. While the copy is "
                     "there `sync next` stops at it: `sync unlink` moves it whole into exports/, and the folder "
                     "can then be linked again with `sync link`.")
    error.aside = aside_dir
    return error


def aside_files_dir(aside_dir):
    """The folder inside a set-aside copy that holds the learner's files at their own paths
    (projects.read_evaluation can read a project's evaluation from it)."""
    return os.path.join(aside_dir, FILES_DIR)


def summary_of(aside_dir, manifest):
    """A short account of a set-aside copy, for the commands' replies (metadata only):
    {"aside", "source", "record", "created_at", "common_point": {"seq", "at", "tip"},
     "events", "first_seq", "last_seq", "types": {event type: count}, "quiz_ids",
     "pending": {"quiz_id", "kind", "concept", "answered", "damaged"} or None,
     "files": [paths], "left_out": [{"path", "size", "reason"}], "state_kept",
     "unreadable_lines", "bytes"}."""
    events = manifest["events"]
    quiz_ids = []
    for event in _events_from(aside_dir, manifest, aside_dir):
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        quiz_id = payload.get("quiz_id")
        if isinstance(quiz_id, str) and quiz_id not in quiz_ids:
            quiz_ids.append(quiz_id)
    pending = manifest.get("pending")
    return {
        "aside": aside_dir, "source": manifest.get("source"),
        "record": manifest.get("record"), "created_at": manifest.get("created_at"),
        "common_point": manifest.get("common_point"),
        "events": events.get("count"), "first_seq": events.get("first_seq"), "last_seq": events.get("last_seq"),
        "types": events.get("types") or {}, "quiz_ids": quiz_ids,
        "pending": None if pending is None else {key: pending.get(key) for key in
                                                 ("quiz_id", "kind", "concept", "answered", "damaged")},
        "files": [entry["path"] for entry in manifest["files"]],
        "left_out": manifest.get("left_out") or [],
        "state_kept": manifest.get("state") is not None,
        "unreadable_lines": manifest.get("unreadable_lines") or 0,
        "bytes": manifest.get("bytes"),
    }


# --- sitting files ----------------------------------------------------------------------------------

def sitting_file_name(day):
    """etta-sitting-<date>.zip for a date (or its "YYYY-MM-DD" text)."""
    text = day.isoformat() if hasattr(day, "isoformat") else str(day)
    if clock.parse_date(text) is None or len(text) != 10:
        raise ValueError("a sitting file is named by a date, not %r" % (day,))
    return SITTING_PREFIX + text + SITTING_SUFFIX


def write_sitting_file(aside_dir, out_path, now=None):
    """Write a set-aside copy as a sitting file: a zip the learner can download and bring back.

    `out_path` is the zip's path, or a folder (the learner's exports/, normally) in which the
    file is named etta-sitting-<the learner's local date>.zip; when that name is taken, the
    next free of etta-sitting-<date>-2.zip, -3 and so on, so an earlier sitting file is never
    replaced. The zip holds etta-sitting.json first (the record id, the learner's created_at,
    the common point, and each member's size, SHA-256 and modification time), then the events,
    the quiz in progress if any, and the learner's files under files/. The old state.json
    is not included: the replay does not need it, and leaving it out keeps the file small.

    The set-aside copy is checked first (read_aside). Returns {"path", "name", "bytes",
    "record", "created_at", "common_point" (its sequence number), "events", "files", "pending"
    (the quiz id, or None)}.
    """
    manifest = read_aside(aside_dir)
    now = now or clock.now()
    sitting = {key: manifest.get(key) for key in ("record", "created_at", "settings", "common_point",
                                                  "set_aside_at", "events", "pending", "files",
                                                  "left_out", "unreadable_lines")}
    sitting.update({"app": "Etta", "kind": SITTING_KIND, "format": SITTING_FORMAT,
                    "written_at": clock.iso(now)})
    members = [(EVENTS_FILE, _read_file(aside_dir, EVENTS_FILE)[0], now)]
    if manifest.get("pending") is not None:
        members.append((PENDING_COPY, _read_file(aside_dir, PENDING_COPY)[0],
                        _time_of(manifest["pending"].get("mtime_ns"), now)))
    for entry in manifest["files"]:
        rel = FILES_DIR + "/" + entry["path"]
        members.append((rel, _read_file(aside_dir, rel)[0], _time_of(entry.get("mtime_ns"), now)))
    text = json.dumps(sitting, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    members.insert(0, (SITTING_MANIFEST, text.encode("utf-8"), now))
    data = _zip_bytes(members)

    out_path = os.path.abspath(out_path)
    if out_path.lower().endswith(SITTING_SUFFIX):
        target = out_path
    else:
        target = _free_name(out_path, sitting_file_name(clock.today(manifest.get("settings"), now)))
    folder, name = os.path.split(target)
    store.write_raw(folder, name, data, None)
    pending = manifest.get("pending")
    return {"path": target, "name": name, "bytes": len(data),
            "record": manifest["record"], "created_at": manifest["created_at"],
            "common_point": manifest["common_point"]["seq"],
            "events": manifest["events"]["count"], "files": len(manifest["files"]),
            "pending": None if pending is None else pending.get("quiz_id")}


def _free_name(folder, name):
    """The path in `folder` for a new sitting file: `name` when no file has it, otherwise the
    first free of <name>-2.zip, -3 and so on."""
    stem = name[:-len(SITTING_SUFFIX)]
    candidate, number = name, 1
    while os.path.lexists(os.path.join(folder, candidate)):
        number += 1
        candidate = "%s-%d%s" % (stem, number, SITTING_SUFFIX)
    return os.path.join(folder, candidate)


def _time_of(mtime_ns, fallback):
    """The time a zip member is stamped with: the file's own modification time when known."""
    if isinstance(mtime_ns, str) and mtime_ns.isdigit():
        try:
            return datetime.fromtimestamp(int(mtime_ns) // _NANOSECONDS, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return fallback
    return fallback


def _zip_bytes(members):
    """A zip, compressed with DEFLATE, of [(name, bytes, datetime)], in the order given."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data, when in members:
            info = zipfile.ZipInfo(name, date_time=_zip_date_time(when))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def _zip_date_time(when):
    """A zip's own stamp (UTC, whole seconds, inside the years a zip can hold); the real
    modification times travel in etta-sitting.json."""
    when = when.astimezone(timezone.utc)
    year = min(max(when.year, 1980), 2107)
    if year != when.year:
        return (year, 1, 1, 0, 0, 0)
    return (when.year, when.month, when.day, when.hour, when.minute, when.second)


def read_sitting_file(path, aside_dir, home=None, created_at=None, now=None, same_learner=False):
    """Bring a sitting file back as a set-aside copy in `aside_dir`, ready for the replay.

    The learner is the one whose created_at is given, or else the learner of `home`, or else
    of the folder `aside_dir` is in (<home>/.etta-sync/aside/<name>). Everything is checked
    before anything is written, and nothing is written when a check fails:
      - E_SYNC_WRONG_RECORD: the file belongs to another learner; or it may (C019): its
        created_at is the learner's, but the learner's folder does not hold the event line
        the file says both copies shared (its common point). A created_at is the second a
        record was started in, which two learners can share, so that line is the only
        evidence in the file that it goes on from this record. The refusal carries the
        question for the learner under "say"; `same_learner` (true only once the learner
        has said the file is from their own record) lets the file through. The check needs
        the folder: given only a created_at, there is no history to look in, and it is not
        made;
      - E_SYNC_NEWER_FORMAT: a newer version of Etta wrote it;
      - E_BAD_FILE: it is not a sitting file, or is damaged: a member that is not one of its
        own (a path outside files/, or into the engine's own files), a missing or extra
        member, a size or SHA-256 that does not match, a member larger than the import
        limits, a record id that does not belong to its created_at, or a line in its events
        that is not an event after its common point.
    Then the copy is written and checked as set_aside does (it holds no old state.json).
    Returns summary_of's summary, with "point_in_folder": whether the learner's folder still
    holds the common point's event line (None when the folder was not given or found; false
    only for a file the learner has vouched for).
    """
    if home is None and created_at is None:
        home = _home_of_aside(aside_dir)
    if home is not None:
        home = os.path.abspath(home)
    expected = created_at if created_at is not None else _learner_of(home)["created_at"]
    if not isinstance(expected, str) or not expected:
        raise ValueError("read_sitting_file needs the learner's created_at text, not %r" % (expected,))
    aside_dir = _checked_aside_dir(home, aside_dir)
    now = now or clock.now()
    sitting, contents = _open_sitting_file(path, expected)
    point = sitting["common_point"]
    held = None
    if home is not None:
        lines = [line.tip for line in _read_history(home)[0] if line.seq == point["seq"]]
        held = bool(lines) and point.get("tip") in lines
        if not held and not same_learner:
            raise _may_be_another_learners(path, sitting, _learner_of(home)["settings"], now)

    blobs = [(EVENTS_FILE, contents[EVENTS_FILE], None)]
    pending = sitting.get("pending")
    if pending is not None:
        pending = dict(_pending_info(contents[PENDING_COPY]), file=PENDING_COPY)
        blobs.append((PENDING_COPY, contents[PENDING_COPY], sitting["pending"].get("mtime_ns")))
    files = []
    for entry in sitting["files"]:
        rel = FILES_DIR + "/" + entry["path"]
        files.append({"path": entry["path"], "why": entry.get("why") if isinstance(entry.get("why"), str)
                      else WHY_CHANGED})
        blobs.append((rel, contents[rel], entry.get("mtime_ns")))
    events = [_Line(event["seq"], raw, event, EVENTS_FILE) for raw, event in contents["events"]]
    manifest = {
        "app": "Etta", "kind": ASIDE_KIND, "format": ASIDE_FORMAT, "source": SOURCE_SITTING_FILE,
        "sitting_file": os.path.basename(path), "record": sitting["record"], "created_at": sitting["created_at"],
        "settings": sitting.get("settings") if isinstance(sitting.get("settings"), dict) else {},
        "common_point": {"seq": point["seq"], "at": point.get("at"), "tip": point.get("tip")},
        "set_aside_at": sitting.get("set_aside_at"), "brought_back_at": clock.iso(now),
        "events": _events_info(events), "pending": pending, "state": None, "files": files,
        "left_out": sitting.get("left_out") if isinstance(sitting.get("left_out"), list) else [],
        "unreadable_lines": sitting.get("unreadable_lines") if type(sitting.get("unreadable_lines")) is int else 0,
    }
    _write_aside(aside_dir, manifest, blobs)
    out = summary_of(aside_dir, read_aside(aside_dir))
    out["point_in_folder"] = held
    return out


def _may_be_another_learners(path, sitting, settings, now):
    """The E_SYNC_WRONG_RECORD error (returned, for the caller to raise) for a sitting file
    that names this learner's created_at but goes on from an event line this learner's folder
    does not hold (C019). Nothing in the file then says it was made from this record rather
    than from another one started in the same second, and the folder may as well be the same
    learner's: one that has not loaded the newest work of its record yet (the fix has the
    tutor load first, which settles that case with nothing asked), or one whose history went
    another way since (a record replaced by a join or an import). Past the load only the
    learner can say which, so "say" asks them, in the folder's own dates."""
    point = sitting["common_point"]
    written = clock.parse_iso(point.get("at")) if isinstance(point.get("at"), str) else None
    saved = " (saved on %s)" % _day_words(clock.today(settings, written)) if written else ""
    made = None
    for name in ("set_aside_at", "written_at"):
        made = made or (clock.parse_iso(sitting[name]) if isinstance(sitting.get(name), str) else None)
    when = " was made on %s, and it" % _day_words(clock.today(settings, made)) if made else ""
    return EttaError(
        "E_SYNC_WRONG_RECORD",
        "This sitting file may belong to a different learner's record, so nothing was brought back: its work "
        "goes on from event %d of the record it was made from%s, and this folder's history does not hold that "
        "event. The file and this folder name the same starting time (%s), but that is one second, which two "
        "learners' records can share." % (point["seq"], saved, sitting["created_at"]),
        "Nothing was changed. Load the record again first, as at the start of a sitting (`sync next --start` and "
        "its steps to \"ready\"), and run the same `sync adopt` command again: a folder that has not loaded its "
        "record's newest work lacks the event too, and then nothing needs asking. If the record cannot be loaded "
        "now, or the command is refused like this again right after that load, ask the learner the question "
        "under `say`, and wait for their own answer. If they say the file is theirs, run the same `sync adopt` "
        "command again with `--same-learner` added. If they say it is not, or are not sure, do not use the file "
        "here: bring it back only in the Etta folder of the learner who made it.",
        "Before I add this file, I need to check something with you. This file%s carries on from work that "
        "your record here doesn't hold, so I can't tell from the record that the file is yours. That can "
        "happen when a record was replaced or restored after the file was made, and also when the file comes "
        "from someone else's Etta. Is this file from your own Etta sessions? If it is, I'll add its work to "
        "your record. If you're not sure, I'll leave it out, and nothing changes." % when)


def _day_words(day):
    """A date in words, with its year: "December 21, 2026"."""
    return "%s %d, %d" % (_MONTHS[day.month - 1], day.day, day.year)


def _home_of_aside(aside_dir):
    """The learner's folder of a set-aside copy kept in <home>/.etta-sync/aside/<name>."""
    parent = os.path.dirname(os.path.abspath(aside_dir))
    sync_dir = os.path.dirname(parent)
    if os.path.basename(parent) == syncids.ASIDE_DIR and os.path.basename(sync_dir) == syncids.SYNC_DIR:
        return os.path.dirname(sync_dir)
    raise ValueError("read_sitting_file needs the learner's folder or created_at when %s is not in a "
                     "folder's %s/%s/" % (aside_dir, syncids.SYNC_DIR, syncids.ASIDE_DIR))


def _open_sitting_file(path, expected_created_at):
    """(the sitting file's manifest, {member name: bytes, "events": [(line, event)]}), all checked."""
    if not isinstance(path, str) or not os.path.isfile(path):
        raise _bad_sitting(path, "there is no file there")
    try:
        if os.path.getsize(path) > C.IMPORT_TOTAL_MAX_BYTES:
            raise _bad_sitting(path, "it is larger than any sitting file Etta writes")
        if not zipfile.is_zipfile(path):
            raise _bad_sitting(path, "it is not a zip file")
        with zipfile.ZipFile(path) as archive:
            return _checked_contents(archive, path, expected_created_at)
    except EttaError:
        raise
    except transfer.ZIP_READ_ERRORS as exc:
        raise _bad_sitting(path, "it cannot be read as a zip (%s)" % exc)


def _checked_contents(archive, path, expected_created_at):
    """(the sitting file's manifest, {member name: bytes, "events": [(line, event)]}), with
    every check read_sitting_file's docstring lists made before anything is returned.

    The checks run in a fixed order, and the first that fails is the one reported: the zip's
    own list of members, the manifest (what it is, its format, whose it is, where its work
    begins), the members it lists against the members the zip holds, each member's bytes, and
    last the events."""
    by_name = _members_by_name(archive, path)
    sitting = _checked_manifest(archive, by_name, path, expected_created_at)
    expected = _expected_members(sitting, path)
    _check_member_names(by_name, expected, path)
    contents = _checked_members(archive, by_name, expected, path)
    contents["events"] = _checked_events(contents[EVENTS_FILE], sitting, path)
    return sitting, contents


def _members_by_name(archive, path):
    """{member name: its zip entry}, in the zip's own order. Refused: a name held twice, a zip
    with no etta-sitting.json, and members that claim more bytes in all than an import may
    hold (checked from the sizes the zip states, before anything is unpacked)."""
    infos = archive.infolist()
    names = [info.filename for info in infos]
    if len(set(names)) != len(names):
        raise _bad_sitting(path, "it names one member twice")
    by_name = {info.filename: info for info in infos}
    if SITTING_MANIFEST not in by_name:
        raise _bad_sitting(path, "it has no %s, so it is not a sitting file" % SITTING_MANIFEST)
    if sum(max(info.file_size, 0) for info in infos) > C.IMPORT_TOTAL_MAX_BYTES:
        raise _bad_sitting(path, "its members come to more than an import may hold")
    return by_name


def _checked_manifest(archive, by_name, path, expected_created_at):
    """The sitting file's manifest (etta-sitting.json), once it says it is a sitting, of a
    format this version reads, of the learner expected, with a common point.

    The record id is checked against the created_at the file itself names before that
    created_at is compared with the learner's, so a file that was edited is called damaged
    (E_BAD_FILE), and only a whole file of another learner is called theirs
    (E_SYNC_WRONG_RECORD)."""
    sitting = _json_object(_member(archive, by_name[SITTING_MANIFEST], path))
    if sitting is None or sitting.get("app") != "Etta" or sitting.get("kind") != SITTING_KIND:
        raise _bad_sitting(path, "its %s does not describe a sitting" % SITTING_MANIFEST)
    version = sitting.get("format")
    if type(version) is not int:
        raise _bad_sitting(path, "its %s gives no format" % SITTING_MANIFEST)
    if version > SITTING_FORMAT:
        raise EttaError("E_SYNC_NEWER_FORMAT",
                        "This sitting file was written by a newer version of Etta (sitting file format %d; "
                        "this version reads up to %d)." % (version, SITTING_FORMAT),
                        "Update the Etta skill on this device, then bring the file back again. Nothing was "
                        "changed.")
    created_at = sitting.get("created_at")
    if not isinstance(created_at, str) or not created_at or sitting.get("record") != syncids.record_id(created_at):
        raise _bad_sitting(path, "its record id does not belong to the learner it names")
    if created_at != expected_created_at:
        raise EttaError("E_SYNC_WRONG_RECORD",
                        "This sitting file belongs to a different learner's record (a learner who started "
                        "on %s), so nothing was brought back." % created_at,
                        "Nothing was changed in either record. Bring the file back only in the Etta folder of "
                        "the learner who made it: `open` lists every learner it finds.")
    point = sitting.get("common_point")
    if not isinstance(point, dict) or type(point.get("seq")) is not int or point["seq"] < 0:
        raise _bad_sitting(path, "it does not say where its work begins (the common point)")
    return sitting


def _expected_members(sitting, path):
    """{member name: the manifest's entry for it} for every member the manifest says the zip
    holds besides the manifest itself: the events, the quiz in progress if it lists one, and
    each learner file under files/, in that order. A listed file that is not one of a
    learner's own (a path that is not clean, or one into the engine's files) is refused."""
    expected = {EVENTS_FILE: sitting.get("events")}
    if sitting.get("pending") is not None:
        expected[PENDING_COPY] = sitting.get("pending")
    files = sitting.get("files")
    if not isinstance(files, list):
        raise _bad_sitting(path, "its %s does not list its files" % SITTING_MANIFEST)
    for entry in files:
        rel = entry.get("path") if isinstance(entry, dict) else None
        if partkeys.clean_path(rel) != rel or not _is_learner_key(partkeys.part_key(rel) or partkeys.CORE):
            raise _bad_sitting(path, "it holds %r, which is not one of a learner's own files" % (rel,))
        expected[FILES_DIR + "/" + rel] = entry
    return expected


def _check_member_names(by_name, expected, path):
    """Refuse a zip whose members are not exactly the manifest and the members it lists,
    naming the members that are not listed and those that are missing."""
    if set(by_name) != set(expected) | {SITTING_MANIFEST}:
        problems = []
        extra = sorted(set(by_name) - set(expected) - {SITTING_MANIFEST})
        missing = sorted(set(expected) - set(by_name))
        if extra:
            problems.append("not listed: " + ", ".join(extra))
        if missing:
            problems.append("missing: " + ", ".join(missing))
        raise _bad_sitting(path, "its members do not match its %s (%s)" % (SITTING_MANIFEST, "; ".join(problems)))


def _checked_members(archive, by_name, expected, path):
    """{member name: bytes} for every expected member, each read and checked in turn against
    the size, SHA-256 and modification time its manifest entry gives."""
    contents = {}
    for name, entry in expected.items():
        if not isinstance(entry, dict):
            raise _bad_sitting(path, "its %s does not describe %s" % (SITTING_MANIFEST, name))
        data = _member(archive, by_name[name], path)
        if len(data) != entry.get("size") or _sha256(data) != entry.get("sha256"):
            raise _bad_sitting(path, "%s is not the file that was written (its size or SHA-256 differs)" % name)
        mtime_ns = entry.get("mtime_ns")
        if mtime_ns is not None and not (isinstance(mtime_ns, str) and mtime_ns.isdigit()):
            raise _bad_sitting(path, "the modification time of %s is not a whole number" % name)
        contents[name] = data
    return contents


def _checked_events(data, sitting, path):
    """[(line, event)] of a sitting file's events: every line an event after the common point,
    none with a lower sequence number than the line before it, and as many as the manifest
    counts. `sitting` has passed _checked_manifest and its "events" entry _checked_members."""
    point = sitting["common_point"]
    events, previous = [], None
    for raw in _split_lines(data):
        event = _event_of(raw)
        if event is None or event["seq"] <= point["seq"] or (previous is not None and event["seq"] < previous):
            raise _bad_sitting(path, "its events hold a line that is not an event after its common point")
        previous = event["seq"]
        events.append((raw, event))
    if len(events) != sitting["events"].get("count"):
        raise _bad_sitting(path, "it holds %d events, not the %r its %s lists" % (
            len(events), sitting["events"].get("count"), SITTING_MANIFEST))
    return events


def _member(archive, info, path):
    """A member's bytes, refused when larger than an import may hold."""
    limit = C.IMPORT_FILE_MAX_BYTES
    if info.file_size > limit:
        raise _bad_sitting(path, "%s is larger than an import may hold" % info.filename)
    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise _bad_sitting(path, "%s is larger than an import may hold" % info.filename)
    return data


def _bad_sitting(path, what):
    """The E_BAD_FILE error for a file that is not a sitting file Etta can bring back (returned,
    for the caller to raise)."""
    return EttaError("E_BAD_FILE", "%s is not a sitting file Etta can bring back: %s." % (path, what),
                     "Nothing was changed. Use the sitting file exactly as Etta wrote it "
                     "(exports/etta-sitting-<date>.zip); if it may have been cut short, download it again.")
