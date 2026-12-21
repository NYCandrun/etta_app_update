"""The pack format of the shared learner record: streams, slices, the head and the slots
(docs/design/SYNC.md, sections 2.3 to 2.6, and the parts of 3.2 the first build applies).

Streams (section 2.3)
---------------------
A part is the files of one key (partkeys.py), packed as one stream:

    <the index, one line of JSON> "\\n" <the files' bytes, one after another, in path order>

compressed as a whole (xz where Python has lzma, zlib otherwise; the codec is recorded) and
base64 encoded. Compressing the part whole keeps near-identical files (state.json and its
.bak) in one dictionary. The index is

    {"etta": 1, "key": "quiz-2026-12-3",
     "files": [{"path": ..., "size": ..., "sha256": ..., "mtime_ns": "<whole nanoseconds, as text>"}],
     "deleted": [paths]}

where "deleted" is empty except in the reserved key "loose" (the lean load of section 3.2,
which the first build never writes but always applies, last).

Slot documents (section 2.3)
----------------------------
The stream's base64 text is cut into slices. Each slice is one slot document whose JSON,
exactly as document_text writes it (and so exactly as it is sent), is at most
SLICE_MAX_BYTES. Its fields, all top-level:

    etta       the format number
    rec        the record id
    key, pid   the part's key and part id
    i, n       this slice's number (from 1) and how many slices the part has
    gen, plan  the generation and plan id of the save that wrote it
    base       the head version that save expected when committing (0 for a first save)
    codec, sha the codec, and the SHA-256 of the whole compressed stream
    slice_sha  the SHA-256 of this slice's text
    blob       this slice's base64 text

The head (section 2.4)
----------------------
One document names the parts and their slots. Every value in it is an integer or text
(the store keeps numbers as doubles), and its checksum covers every other field, so it
survives a round trip through doubles. read_head checks a head and ignores fields it does not
know. The fields:

    etta, rec            format number, record id
    learner              {"created_at", "name"}
    gen                  generation: the base head's gen plus 1 (1 for a first save)
    plan, device, saved_at   the save that wrote it
    seq, tip             the state's sequence number, and the SHA-256 of its history line
    chain                the last HEAD_CHAIN_LENGTH heads, newest first (this one included):
                         [{"gen", "plan", "seq", "tip"}]
    skill                {"skill", "schema", "curriculum_id", "curriculum"} of the saving device
    parts                {key: {"pid", "sha", "bytes", "files", "slots": [[slot id, version], ...]}}
                         in slice order; the core's entry also has "date", the learner's local
                         date of the save that wrote it, which decides what goes into "keep"
    keep                 kept cores, newest first: [{"date", "pid", "sha", "bytes", "files", "slots"}]
                         "date" is the study day whose last core this was
    free                 slots no longer named: [[slot id, version, gen at which it was freed]]
    open                 presence: [{"device", "label", "began", "last_save", "closed"}],
                         "closed" being 1 or 0
    stored_bytes         bytes of all the slot documents that parts and keep name
    left_out             how many files the saving device keeps to itself (size limits)
    checksum             syncids.head_checksum of every other field

One save (sections 2.5 and 2.6)
-------------------------------
plan_save works out a whole save from the base head (the head this folder last loaded or
confirmed): the new parts' slot documents, which slot each goes into and which version that
write expects, the calls, and the new head. Its rules:

  - A free slot is reused only when it is free in the base head and was freed at least one
    commit earlier (its freeing generation is below the base head's), each write expecting
    the slot's recorded version. Otherwise a new slot, written create-only.
  - Reused slots are written only in the commit call (the call holding the head), except in
    the one-document-a-call fallback of section 10 (reuse_outside_commit).
  - The slots of replaced or dropped parts, and of cores leaving "keep", move to "free",
    stamped with the new generation. Slots reused in this save leave "free".
  - Each written slot's version is recorded as the expected version plus 1, or 1 for a new
    slot.
  - Stray documents (slots no head names and "free" does not list) are adopted into "free",
    stamped with the new generation, only when the save that wrote them expected a head
    version below the current head's (adoptable_strays).

Errors
------
Failures the tutor or the sync commands act on are EttaError:

  E_SYNC_DAMAGED        a part, a kept core or the head failed its check (raised as Damaged,
                        which also says which key)
  E_SYNC_NEWER_FORMAT   the record was written in a newer format than this engine reads
  E_SYNC_WRONG_RECORD   the head belongs to another learner's record
  E_SYNC_NEEDS_LZMA     a part is compressed with xz, and this device's Python has no lzma
  E_SYNC_TOO_LARGE      the head has outgrown one document

Mistakes in the calling code raise ValueError, as other engine modules do.

This module never calls the artifact's database: it only makes and checks the documents the
sync commands send and read. It reads the learner's folder only in read_folder_files and
pack_folder_part, and writes only in unpack_into, through the engine's raw writer.
"""

import base64
import binascii
import datetime
import hashlib
import json
import os
import re
import stat
import zlib

try:
    import lzma
except ImportError:          # some small Python builds have no lzma module
    lzma = None

from . import constants as C
from . import partkeys, store, syncids
from .errors import EttaError

# --- the format ---------------------------------------------------------------------------

XZ = "xz"
ZLIB = "zlib"
CODECS = (XZ, ZLIB)
XZ_PRESET = 6           # xz's usual level; the sizes in section 2.7 of the design were measured with it
ZLIB_LEVEL = 9          # zlib's strongest level, used only where Python has no lzma
INDEX_END = b"\n"       # the index is one line of JSON (JSON text never holds a raw line break)

# The fields of a slot document, exactly (section 2.3).
SLOT_FIELDS = ("etta", "rec", "key", "pid", "i", "n", "gen", "plan", "base", "codec", "sha", "slice_sha",
               "blob")
HEAD = "head"           # the name Damaged uses for the head itself
PLAN_ID_PREFIX = "p"    # a plan id is "p" and random lowercase letters and digits ...
PLAN_ID_RANDOM_CHARS = 9    # ... this many

_SHA = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_WHOLE_TEXT = re.compile(r"-?\d+")

DAMAGED = "E_SYNC_DAMAGED"
NEWER_FORMAT = "E_SYNC_NEWER_FORMAT"
WRONG_RECORD = "E_SYNC_WRONG_RECORD"
NEEDS_LZMA = "E_SYNC_NEEDS_LZMA"
TOO_LARGE = "E_SYNC_TOO_LARGE"

FIX_DAMAGED = ("Run `sync next` again: it reads the record once more and loads every part that passes "
               "its checks. Nothing in the learner's folder was changed by this check.")


class Damaged(EttaError):
    """A part, a kept core or the head failed its check (E_SYNC_DAMAGED).

    `key` is the part's key, or "head"; `pid` the part id when known; `problem` what was wrong,
    in plain words.
    """

    def __init__(self, key, problem, pid=None):
        self.key = key
        self.pid = pid
        self.problem = problem
        if key == HEAD:
            what = "The head of the shared record (the document that names every part)"
        else:
            what = "The part of the shared record holding %s" % describe_key(key)
        EttaError.__init__(self, DAMAGED, "%s failed its check: %s." % (what, problem), FIX_DAMAGED)


def newer_format(found):
    return EttaError(NEWER_FORMAT,
                     "The shared record was saved by a newer version of Etta (record format %s; this "
                     "version reads format %d), so it cannot be opened here." % (found, C.SYNC_FORMAT),
                     "Stop using the shared record on this device and ask the learner to update the Etta "
                     "skill here. Nothing was read into the learner's folder or written to the record.")


def wrong_record(problem):
    return EttaError(WRONG_RECORD,
                     "This shared record belongs to a different learner: %s." % problem,
                     "Stop and check which learner this folder belongs to. Nothing was written to the "
                     "folder or to the record.")


def needs_lzma(key):
    return EttaError(NEEDS_LZMA,
                     "The part of the shared record holding %s is compressed with xz, which this device's "
                     "Python cannot read: it has no lzma module." % describe_key(key),
                     "Use the record from a device whose Python has lzma. Nothing was changed.")


# --- describing a key in words -------------------------------------------------------------

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_DATED = re.compile(r"(log|quiz|report)-(\d{4})-(\d{2})-([1-5])")


def describe_key(key):
    """What a part holds, in plain words, for messages: "the quiz records from the week of
    December 15, 2026"."""
    if key == HEAD:
        return "the head of the record"
    if key == partkeys.CORE:
        return "the learner's plan and progress (state.json, its copy and any quiz in progress)"
    match = _DATED.fullmatch(key) if isinstance(key, str) else None
    if match:
        kind, year, month, week = match.group(1), int(match.group(2)), int(match.group(3)), int(match.group(4))
        when = "the week of %s %d, %d" % (_MONTHS[month - 1] if 1 <= month <= 12 else month,
                                           (week - 1) * 7 + 1, year)
        if kind == partkeys.LOG:
            return "the history of " + when
        if kind == partkeys.QUIZ:
            return "the quiz records from " + when
        return "the quiz reports and quiz figures from " + when
    if isinstance(key, str) and key.startswith(partkeys.LESSONS_PREFIX):
        return "the lesson notes for %s" % key[len(partkeys.LESSONS_PREFIX):]
    if isinstance(key, str) and key.startswith(partkeys.PROJECT_PREFIX):
        return "the files of the project %s" % key[len(partkeys.PROJECT_PREFIX):]
    words = {
        partkeys.CHARTS: "the charts the learner drew",
        partkeys.VIEWS: "the dashboard and the progress page",
        partkeys.ARCHIVE: "the history brought in by an import",
        partkeys.OTHER: "the other files kept in the Etta folder",
        partkeys.LOOSE: "changes saved from a copy that held only part of the record",
    }
    return words.get(key, "the part named %r" % (key,))


# --- small helpers ---------------------------------------------------------------------------

def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def document_text(doc):
    """The one way every document is written: keys sorted, no spaces, every character outside
    ASCII escaped. The text is ASCII, so its length is its size in bytes. A file sent to the
    store holds exactly this text, so measuring it measures what is sent. (The store counts a
    document's JSON in UTF-8, which is never longer than this.)"""
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def document_size(doc):
    """A document's size in bytes, exactly as document_text writes it."""
    return len(document_text(doc))


def new_plan_id(rng=None):
    """A new plan id: "p" and 9 random lowercase letters and digits."""
    return PLAN_ID_PREFIX + syncids.random_text(PLAN_ID_RANDOM_CHARS, rng)


def skill_versions():
    """The head's `skill` field for this engine: skill version, data schema version and curriculum."""
    return {"skill": C.SKILL_VERSION, "schema": C.SCHEMA_VERSION, "curriculum_id": C.CURRICULUM_ID,
            "curriculum": C.CURRICULUM_VERSION}


def _whole(value):
    """An integer from an integer or a whole double (the store's numbers), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and value not in (float("inf"), float("-inf")) \
            and value == int(value) and abs(value) <= syncids.LARGEST_EXACT_INTEGER:
        return int(value)
    return None


def _normalized(value):
    """A copy with every whole double made an integer, as the store's numbers come back."""
    if isinstance(value, dict):
        return {name: _normalized(item) for name, item in value.items()}
    if isinstance(value, list):
        return [_normalized(item) for item in value]
    if isinstance(value, float):
        whole = _whole(value)
        return value if whole is None else whole
    return value


def _mtime_text(mtime_ns):
    """A modification time as the index and the head keep it: whole nanoseconds, as text."""
    if isinstance(mtime_ns, bool):
        raise ValueError("a modification time is whole nanoseconds, not %r" % (mtime_ns,))
    if isinstance(mtime_ns, int):
        return str(mtime_ns)
    if isinstance(mtime_ns, str) and _WHOLE_TEXT.fullmatch(mtime_ns):
        return str(int(mtime_ns))
    raise ValueError("a modification time is whole nanoseconds, not %r" % (mtime_ns,))


# --- codecs --------------------------------------------------------------------------------

def default_codec():
    """xz where this Python has lzma, zlib otherwise."""
    return XZ if lzma is not None else ZLIB


def compress(data, codec):
    if codec == XZ:
        if lzma is None:
            raise ValueError("this Python has no lzma module, so it cannot write xz")
        return lzma.compress(data, format=lzma.FORMAT_XZ, preset=XZ_PRESET)
    if codec == ZLIB:
        return zlib.compress(data, ZLIB_LEVEL)
    raise ValueError("unknown codec %r" % (codec,))


def _decompress(data, codec, key, pid):
    if codec == XZ:
        if lzma is None:
            raise needs_lzma(key)
        try:
            return lzma.decompress(data, format=lzma.FORMAT_XZ)
        except (lzma.LZMAError, EOFError, ValueError) as exc:
            raise Damaged(key, "its stream does not decompress (%s)" % exc, pid)
    try:
        return zlib.decompress(data)
    except (zlib.error, ValueError) as exc:
        raise Damaged(key, "its stream does not decompress (%s)" % exc, pid)


# --- packing a part into a stream ----------------------------------------------------------------

def pack_files(key, files, deleted=(), codec=None):
    """Pack the files of one part, given in memory, into one stream.

    `files` holds {"path", "data", "mtime_ns"} (data: the file's bytes; mtime_ns: whole
    nanoseconds, an integer or its text). Every path must be a plain path that belongs to
    `key` (partkeys.belongs_to). `deleted` lists paths deleted under keys a device did not
    load; only the reserved key "loose" may carry them.

    Returns the stream: {"key", "codec", "sha" (SHA-256 of the compressed bytes), "text"
    (base64), "files" (how many), "raw_bytes" (before compression), "index" (each file's
    {"path", "size", "sha256", "mtime_ns"}, in path order), "deleted"}.
    """
    if not partkeys.is_key(key):
        raise ValueError("%r is not a part key" % (key,))
    codec = codec or default_codec()
    if codec not in CODECS:
        raise ValueError("unknown codec %r" % (codec,))
    entries, seen = [], set()
    for item in sorted(files, key=lambda entry: entry["path"]):
        path = item["path"]
        if partkeys.clean_path(path) != path or not partkeys.belongs_to(path, key):
            raise ValueError("%r is not a file of the part %r" % (path, key))
        if path in seen:
            raise ValueError("%r is given twice" % (path,))
        seen.add(path)
        data = bytes(item["data"])
        entries.append(({"path": path, "size": len(data), "sha256": sha256_hex(data),
                         "mtime_ns": _mtime_text(item["mtime_ns"])}, data))
    gone = sorted(set(deleted))
    if gone and key != partkeys.LOOSE:
        raise ValueError("only the part %r carries deleted paths, not %r" % (partkeys.LOOSE, key))
    for path in gone:
        if partkeys.clean_path(path) != path or partkeys.part_key(path) is None:
            raise ValueError("%r is not a path the shared record carries" % (path,))
        if path in seen:
            raise ValueError("%r is both written and deleted" % (path,))
    index = {"etta": C.SYNC_FORMAT, "key": key, "files": [entry for entry, _ in entries], "deleted": gone}
    raw = document_text(index).encode("ascii") + INDEX_END + b"".join(data for _, data in entries)
    blob = compress(raw, codec)
    return {"key": key, "codec": codec, "sha": sha256_hex(blob), "text": base64.b64encode(blob).decode("ascii"),
            "files": len(entries), "raw_bytes": len(raw), "index": [entry for entry, _ in entries],
            "deleted": gone}


def read_folder_files(home, paths):
    """[{"path", "data", "mtime_ns"}] of these files of an Etta folder, each read whole with the
    modification time it has after reading. A file that is gone, a link or anything but an
    ordinary file raises E_BAD_FILE: the folder changed while it was being saved."""
    out = []
    for path in paths:
        rel = partkeys.clean_path(path)
        if rel is None or rel != path:
            raise ValueError("%r is not a plain path inside the Etta folder" % (path,))
        full = os.path.join(home, *rel.split("/"))
        try:
            if stat.S_ISLNK(os.lstat(full).st_mode):
                raise OSError("it is a link to another place, not an ordinary file")
            with open(full, "rb") as handle:
                data = handle.read()
                info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise OSError("it is not an ordinary file")
        except OSError as exc:
            reason = "it was removed while it was being saved" if isinstance(exc, FileNotFoundError) else exc
            raise EttaError("E_BAD_FILE", "Cannot read %s: %s." % (rel, reason),
                            "Run the command again; if this keeps happening, make the file readable or "
                            "move it out of the Etta folder.")
        out.append({"path": rel, "data": data, "mtime_ns": info.st_mtime_ns})
    return out


def pack_folder_part(home, key, entries, deleted=(), codec=None):
    """pack_files for files read from an Etta folder. `entries` are paths, or the dicts
    partkeys.carried_files gives (only their "path" is used: size and time are read afresh)."""
    paths = [entry["path"] if isinstance(entry, dict) else entry for entry in entries]
    return pack_files(key, read_folder_files(home, paths), deleted=deleted, codec=codec)


# --- cutting a stream into slot documents ------------------------------------------------------

def slot_documents(stream, rec, pid, gen, plan, base, limit=None):
    """The slot documents of one stream, in slice order, each at most `limit` bytes
    (SLICE_MAX_BYTES) exactly as document_text writes it.

    `pid` is the part id (syncids.new_part_id), `gen` and `plan` the save's generation and plan
    id, `base` the head version the save expects when committing (0 for a first save).
    """
    limit = C.SLICE_MAX_BYTES if limit is None else limit
    if not syncids.is_record_id(rec):
        raise ValueError("%r is not a record id" % (rec,))
    if syncids.part_id_key(pid) != stream["key"]:
        raise ValueError("%r is not a part id of the key %r" % (pid, stream["key"]))
    for name, value in (("gen", gen), ("base", base)):
        if _whole(value) is None or value < 0:
            raise ValueError("%s is a whole number, not %r" % (name, value))
    if not isinstance(plan, str) or not plan:
        raise ValueError("a plan id is text, not %r" % (plan,))
    template = {"etta": C.SYNC_FORMAT, "rec": rec, "key": stream["key"], "pid": pid, "i": 0, "n": 0,
                "gen": gen, "plan": plan, "base": base, "codec": stream["codec"], "sha": stream["sha"],
                "slice_sha": "0" * 64, "blob": ""}
    text = stream["text"]
    count = 1
    while True:
        # The room left for the blob, measured on the document itself with the widest slice
        # numbers it will carry: only the number of digits of i and n changes between slices.
        room = limit - document_size(dict(template, i=count, n=count))
        if room < 1:
            raise ValueError("a slot document of at most %d bytes has no room for its text" % limit)
        needed = max(1, -(-len(text) // room))
        if needed <= count:
            break
        count = needed
    pieces = [text[start:start + room] for start in range(0, len(text), room)] or [""]
    docs = []
    for number, piece in enumerate(pieces, start=1):
        doc = dict(template, i=number, n=len(pieces), blob=piece,
                   slice_sha=sha256_hex(piece.encode("ascii")))
        size = document_size(doc)
        if size > limit:                                    # cannot happen; checked all the same
            raise ValueError("slice %d measures %d bytes, over %d" % (number, size, limit))
        docs.append(doc)
    return docs


def entry_document(rec, learner):
    """The directory entry etta/<record id>: the record id, the learner's name and created_at."""
    return {"etta": C.SYNC_FORMAT, "rec": rec, "name": learner.get("name", ""),
            "created_at": learner["created_at"]}


# --- the head -------------------------------------------------------------------------------------

def read_head(data, rec=None, created_at=None):
    """Check a head as read from the store, and return it with the store's whole doubles made
    integers. Fields it does not know are ignored (the checksum still covers them).

    `rec` and `created_at`, when given, are what this folder's link says: a head of another
    record raises E_SYNC_WRONG_RECORD. A head in a newer format raises E_SYNC_NEWER_FORMAT,
    and any other fault E_SYNC_DAMAGED (Damaged, key "head").
    """
    if not isinstance(data, dict):
        raise Damaged(HEAD, "it is not a JSON object")
    found = _whole(data.get("etta"))
    if found is None or found < 1:
        raise Damaged(HEAD, "it has no format number")
    if found > C.SYNC_FORMAT:
        raise newer_format(found)
    try:
        expected = syncids.head_checksum(data)
    except ValueError as exc:
        raise Damaged(HEAD, "it holds a value no head holds (%s)" % exc)
    if data.get("checksum") != expected:
        raise Damaged(HEAD, "its checksum does not match its contents")
    head = _normalized(data)
    if not syncids.is_record_id(head.get("rec")):
        raise Damaged(HEAD, "its record id is missing or not a record id")
    if rec is not None and head["rec"] != rec:
        raise wrong_record("the record's id is %s, and this folder is linked to %s" % (head["rec"], rec))
    learner = head.get("learner")
    if not isinstance(learner, dict) or not _is_text(learner.get("created_at"), empty=False) \
            or not _is_text(learner.get("name")):
        raise Damaged(HEAD, "it does not name its learner")
    if created_at is not None and learner["created_at"] != created_at:
        raise wrong_record("the record's learner started on %s, and this folder's learner on %s"
                           % (learner["created_at"], created_at))
    if syncids.record_id(learner["created_at"]) != head["rec"]:
        raise Damaged(HEAD, "its record id does not belong to its learner")
    _check_head_fields(head)
    return head


def _is_text(value, empty=True):
    return isinstance(value, str) and (empty or value != "")


def _is_count(value, least=0):
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _check_head_fields(head):
    def fail(problem):
        raise Damaged(HEAD, problem)

    if not _is_count(head.get("gen"), 1):
        fail("its generation is not a whole number from 1")
    for name, words in (("seq", "sequence number"), ("stored_bytes", "stored size"),
                        ("left_out", "count of files kept on one device only")):
        if not _is_count(head.get(name)):
            fail("its %s is not a whole number" % words)
    for name, words in (("plan", "plan id"), ("device", "device id"), ("saved_at", "time of saving"),
                        ("tip", "checksum of its newest history line")):
        if not _is_text(head.get(name)):
            fail("its %s is not text" % words)
    chain = head.get("chain")
    if not isinstance(chain, list):
        fail("its chain is not a list")
    for link in chain:
        if not isinstance(link, dict) or not _is_count(link.get("gen"), 1) or not _is_count(link.get("seq")) \
                or not _is_text(link.get("plan")) or not _is_text(link.get("tip")):
            fail("an entry of its chain is not a generation, plan, sequence number and tip")
    skill = head.get("skill")
    if not isinstance(skill, dict) or not all(_is_text(value) or _is_count(value) for value in skill.values()):
        fail("its skill versions are not whole numbers and text")
    named = set()

    def slots_of(entry, what):
        slots = entry.get("slots")
        if not isinstance(slots, list) or not slots:
            fail("%s names no slots" % what)
        for item in slots:
            if not isinstance(item, list) or len(item) < 2 or not syncids.is_slot_id(item[0]) \
                    or not _is_count(item[1], 1):
                fail("%s names a slot that is not a slot id and a version" % what)
            if item[0] in named:
                fail("the slot %s is named twice" % item[0])
            named.add(item[0])

    def part_entry(entry, key, what):
        if not isinstance(entry, dict) or syncids.part_id_key(entry.get("pid")) != key \
                or not _is_text(entry.get("sha")) or _SHA.fullmatch(entry["sha"]) is None \
                or not _is_count(entry.get("bytes")) or not _is_count(entry.get("files")):
            fail("%s is not a part id, a stream checksum, a size and a file count" % what)
        if "date" in entry and not _is_text(entry["date"]):
            fail("the date of %s is not text" % what)
        slots_of(entry, what)

    parts = head.get("parts")
    if not isinstance(parts, dict):
        fail("its parts are not a JSON object")
    for key, entry in parts.items():
        if not partkeys.is_key(key):
            fail("it names a part %r, which is not a part key" % (key,))
        part_entry(entry, key, "the entry for %s" % key)
    keep = head.get("keep")
    if not isinstance(keep, list):
        fail("its kept cores are not a list")
    for entry in keep:
        part_entry(entry, partkeys.CORE, "a kept core")
        if not _is_text(entry.get("date")):
            fail("a kept core has no date")
    free = head.get("free")
    if not isinstance(free, list):
        fail("its free slots are not a list")
    for item in free:
        if not isinstance(item, list) or len(item) < 3 or not syncids.is_slot_id(item[0]) \
                or not _is_count(item[1], 1) or not _is_count(item[2]):
            fail("a free slot is not a slot id, a version and a generation")
        if item[0] in named:
            fail("the slot %s is named twice" % item[0])
        named.add(item[0])
    presence = head.get("open")
    if not isinstance(presence, list):
        fail("its presence list is not a list")
    for item in presence:
        if not isinstance(item, dict) or not all(_is_text(item.get(name)) for name in
                                                 ("device", "label", "began", "last_save")) \
                or item.get("closed") not in (0, 1) or isinstance(item.get("closed"), bool):
            fail("an entry of its presence list is not a device, a label, two times and 0 or 1")


def make_head(rec, learner, gen, plan, device, saved_at, seq, tip, parts, keep=(), free=(), chain=(),
              skill=None, open_list=(), left_out=0):
    """A new head with its checksum. `chain` is the base head's chain: this head goes in front of
    it and the chain is cut to HEAD_CHAIN_LENGTH. The head is checked as a reader would check it
    before it is returned, so it holds only integers and text.

    Top-level fields of the base head that this engine does not know (a later version's) are
    not carried into the new head: whatever they said may no longer be true once this save
    lands. Unknown fields inside part entries, kept cores and presence entries are kept as
    they were, since the entries themselves are carried unchanged."""
    keep = [dict(entry) for entry in keep]
    head = {
        "etta": C.SYNC_FORMAT,
        "rec": rec,
        "learner": {"created_at": learner["created_at"], "name": learner.get("name", "")},
        "gen": gen,
        "plan": plan,
        "device": device,
        "saved_at": saved_at,
        "seq": seq,
        "tip": tip,
        "chain": ([{"gen": gen, "plan": plan, "seq": seq, "tip": tip}]
                  + [dict(link) for link in chain])[:C.HEAD_CHAIN_LENGTH],
        "skill": dict(skill if skill is not None else skill_versions()),
        "parts": {key: dict(entry) for key, entry in sorted(parts.items())},
        "keep": keep,
        "free": [list(item) for item in free],
        "open": [dict(item) for item in open_list],
        "stored_bytes": sum(entry["bytes"] for entry in parts.values()) + sum(entry["bytes"] for entry in keep),
        "left_out": left_out,
    }
    try:
        head["checksum"] = syncids.head_checksum(head)
    except ValueError as exc:
        raise ValueError("a head holds only whole numbers and text: %s" % exc)
    try:
        read_head(head, rec=rec, created_at=learner["created_at"])
    except EttaError as exc:
        raise ValueError("the head would not pass its own check: %s" % exc.message)
    return head


def update_open(base_open, device, label, began, saved_at, closed=False):
    """The head's presence list after a save by this device: this device's entry, and every other
    device's entry whose last save is within PRESENCE_WINDOW_MINUTES of this save (an older
    one can never prompt the presence question again, so it is dropped). Newest first."""
    window = datetime.timedelta(minutes=C.PRESENCE_WINDOW_MINUTES)
    now = _parse_time(saved_at)
    out = []
    for item in base_open or ():
        if not isinstance(item, dict) or item.get("device") == device:
            continue
        last = _parse_time(item.get("last_save"))
        if now is None or last is None or now - last > window:
            continue
        out.append(dict(item))
    out.append({"device": device, "label": label, "began": began, "last_save": saved_at,
                "closed": 1 if closed else 0})
    out.sort(key=lambda item: (str(item.get("last_save")), str(item.get("device"))), reverse=True)
    return out


def _parse_time(text):
    if not isinstance(text, str) or not text:
        return None
    try:
        moment = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment


# --- unpacking ------------------------------------------------------------------------------------

def unpack_part(rec, key, entry, docs):
    """The files of one part, every check made.

    `entry` is the head's entry for the part (or a kept core's entry, with key "core"); `docs`
    maps slot ids to the slot documents as read (their numbers may be doubles). Checks, in
    order: each slice is there, belongs to this record, key, part id and position, and matches
    its own checksum; the joined stream matches the head's checksum and decompresses; its index
    is sound; every path belongs to the key; each file's size and SHA-256 match.

    Returns {"key", "pid", "files": [{"path", "size", "sha256", "mtime_ns" (text), "data"}],
    "deleted": [paths]}. Raises Damaged, E_SYNC_NEWER_FORMAT or E_SYNC_NEEDS_LZMA.
    """
    pid = entry.get("pid")
    slots = entry.get("slots") or []
    count = len(slots)
    pieces, codec = [], None
    for number, item in enumerate(slots, start=1):
        slot = item[0]
        raw_doc = docs.get(slot)
        if raw_doc is None:
            raise Damaged(key, "slice %d of %d (document %s) is missing" % (number, count, slot), pid)
        if not isinstance(raw_doc, dict):
            raise Damaged(key, "slice %d of %d is not a JSON object" % (number, count), pid)
        doc = _normalized(raw_doc)
        found = _whole(doc.get("etta"))
        if found is not None and found > C.SYNC_FORMAT:
            raise newer_format(found)
        if found is None or found < 1:
            raise Damaged(key, "slice %d of %d has no format number" % (number, count), pid)
        if doc.get("rec") != rec:
            raise Damaged(key, "slice %d of %d belongs to another record (%r)" % (number, count, doc.get("rec")),
                          pid)
        if doc.get("key") != key or doc.get("pid") != pid:
            raise Damaged(key, "slice %d of %d belongs to another part (%r)" % (number, count, doc.get("pid")),
                          pid)
        if _whole(doc.get("i")) != number or _whole(doc.get("n")) != count:
            raise Damaged(key, "the document in slot %s is slice %r of %r, where slice %d of %d was expected"
                          % (slot, doc.get("i"), doc.get("n"), number, count), pid)
        if doc.get("codec") not in CODECS or (codec is not None and doc["codec"] != codec):
            raise Damaged(key, "slice %d of %d names an unknown codec (%r)" % (number, count, doc.get("codec")),
                          pid)
        codec = doc["codec"]
        if doc.get("sha") != entry.get("sha"):
            raise Damaged(key, "slice %d of %d belongs to a different stream than the head names"
                          % (number, count), pid)
        blob = doc.get("blob")
        if not isinstance(blob, str) or not isinstance(doc.get("slice_sha"), str):
            raise Damaged(key, "slice %d of %d has no text" % (number, count), pid)
        try:
            blob_bytes = blob.encode("ascii")
        except UnicodeEncodeError:
            raise Damaged(key, "slice %d of %d holds characters base64 never uses" % (number, count), pid)
        if sha256_hex(blob_bytes) != doc["slice_sha"]:
            raise Damaged(key, "slice %d of %d does not match its own checksum" % (number, count), pid)
        pieces.append(blob_bytes)
    if not pieces:
        raise Damaged(key, "the head names no slices for it", pid)
    try:
        compressed = base64.b64decode(b"".join(pieces), validate=True)
    except (binascii.Error, ValueError):
        raise Damaged(key, "its joined slices are not base64 text", pid)
    if sha256_hex(compressed) != entry.get("sha"):
        raise Damaged(key, "its joined slices do not match the stream checksum in the head", pid)
    out = read_stream(key, _decompress(compressed, codec, key, pid), pid)
    out["pid"] = pid
    return out


def read_stream(key, raw, pid=None):
    """The files and deleted paths of a decompressed stream, every check of the index made."""
    end = raw.find(INDEX_END)
    if end < 0:
        raise Damaged(key, "its stream has no index", pid)
    try:
        index = json.loads(raw[:end].decode("utf-8"))
    except ValueError:
        raise Damaged(key, "its index is not JSON", pid)
    if not isinstance(index, dict):
        raise Damaged(key, "its index is not a JSON object", pid)
    found = _whole(index.get("etta"))
    if found is not None and found > C.SYNC_FORMAT:
        raise newer_format(found)
    if found is None or found < 1 or index.get("key") != key:
        raise Damaged(key, "its index belongs to another part (%r)" % (index.get("key"),), pid)
    listed, gone = index.get("files"), index.get("deleted")
    if not isinstance(listed, list) or not isinstance(gone, list):
        raise Damaged(key, "its index has no list of files or of deleted paths", pid)
    files, seen, offset = [], set(), end + len(INDEX_END)
    for item in listed:
        if not isinstance(item, dict):
            raise Damaged(key, "an entry of its index is not a JSON object", pid)
        path, size = item.get("path"), _whole(item.get("size"))
        sha, mtime = item.get("sha256"), item.get("mtime_ns")
        if not isinstance(path, str) or partkeys.clean_path(path) != path or not partkeys.belongs_to(path, key):
            raise Damaged(key, "it holds %r, which is not a file of this part" % (path,), pid)
        if path in seen:
            raise Damaged(key, "it holds %s twice" % path, pid)
        seen.add(path)
        if size is None or size < 0 or not isinstance(sha, str) or _SHA.fullmatch(sha) is None \
                or not isinstance(mtime, str) or _WHOLE_TEXT.fullmatch(mtime) is None:
            raise Damaged(key, "the entry for %s is not a size, a checksum and a modification time" % path, pid)
        data = raw[offset:offset + size]
        offset += size
        if len(data) != size:
            raise Damaged(key, "%s is shorter than its recorded size" % path, pid)
        if sha256_hex(data) != sha:
            raise Damaged(key, "%s does not match its checksum" % path, pid)
        files.append({"path": path, "size": size, "sha256": sha, "mtime_ns": mtime, "data": data})
    if offset != len(raw):
        raise Damaged(key, "its stream holds %d bytes more than its index lists" % (len(raw) - offset), pid)
    if gone and key != partkeys.LOOSE:
        raise Damaged(key, "it lists deleted paths, which only the part %r may" % partkeys.LOOSE, pid)
    deleted = []
    for path in gone:
        if not isinstance(path, str) or partkeys.clean_path(path) != path or partkeys.part_key(path) is None:
            raise Damaged(key, "it deletes %r, which is not a path the record carries" % (path,), pid)
        if path in seen:
            raise Damaged(key, "it both holds and deletes %s" % path, pid)
        deleted.append(path)
    return {"key": key, "files": files, "deleted": sorted(set(deleted))}


def record_keys(head, keys=None):
    """The keys to unpack, in the order they are applied: sorted, with "loose" last."""
    chosen = sorted(head["parts"]) if keys is None else sorted(set(keys))
    missing = [key for key in chosen if key not in head["parts"]]
    if missing:
        raise ValueError("the head has no part %s" % ", ".join(missing))
    return [key for key in chosen if key != partkeys.LOOSE] + [key for key in chosen if key == partkeys.LOOSE]


def iter_record(head, docs, keys=None):
    """Unpack the parts of a checked head one at a time, "loose" last: yields (key, part, None)
    for a part that passed every check, and (key, None, the Damaged error) for one that did
    not. A newer format or a missing lzma module is raised, not yielded: no part can be read."""
    for key in record_keys(head, keys):
        try:
            yield key, unpack_part(head["rec"], key, head["parts"][key], docs), None
        except Damaged as exc:
            yield key, None, exc


def unpack_record(head, docs, keys=None):
    """Every file of the record (or of the given keys), in memory, with the "loose" part and the
    deleted-path lists applied last.

    Returns {"files": {path: {"path", "size", "sha256", "mtime_ns", "data", "key"}},
    "deleted": [paths the deleted lists name], "failed": {key: Damaged}, "loaded": [keys]}.
    """
    files, deleted, failed, loaded = {}, set(), {}, []
    for key, part, error in iter_record(head, docs, keys):
        if error is not None:
            failed[key] = error
            continue
        loaded.append(key)
        for item in part["files"]:
            files[item["path"]] = dict(item, key=key)
        deleted.update(part["deleted"])
    for path in deleted:
        files.pop(path, None)
    return {"files": {path: files[path] for path in sorted(files)}, "deleted": sorted(deleted),
            "failed": failed, "loaded": loaded}


def unpack_into(dest, head, docs, keys=None, write=None, remove=None):
    """Write the record's files (or the given keys') into the folder `dest`, one checked part
    at a time, "loose" last; then delete the paths the deleted lists name. Nothing of a part
    that fails its check is written.

    `write(dest, path, data, mtime_ns)` and `remove(dest, path)` default to the engine's raw
    writer (store.write_raw and store.remove_raw), which keep exact modification times.
    Returns {"written": {key: [paths]}, "deleted": [paths removed], "failed": {key: Damaged}}.
    """
    write = write or store.write_raw
    remove = remove or store.remove_raw
    written, deleted, failed = {}, set(), {}
    for key, part, error in iter_record(head, docs, keys):
        if error is not None:
            failed[key] = error
            continue
        for item in part["files"]:
            write(dest, item["path"], item["data"], item["mtime_ns"])
        written[key] = [item["path"] for item in part["files"]]
        deleted.update(part["deleted"])
    removed = []
    for path in sorted(deleted):
        if remove(dest, path):
            removed.append(path)
    return {"written": written, "deleted": removed, "failed": failed}


def iter_kept_cores(head, docs):
    """Unpack the head's kept cores, newest first: yields (entry, part, None) or (entry, None,
    the Damaged error). A kept core is a core part; the state.json in it becomes
    backups/state-<date>.json in a fresh working copy."""
    for entry in head.get("keep", []):
        try:
            yield entry, unpack_part(head["rec"], partkeys.CORE, entry, docs), None
        except Damaged as exc:
            yield entry, None, exc


# --- slots ------------------------------------------------------------------------------------------

def named_slots(head):
    """{slot id: recorded version} of every slot the head's parts and kept cores name."""
    out = {}
    if head is None:
        return out
    for entry in list(head.get("parts", {}).values()) + list(head.get("keep", [])):
        for item in entry["slots"]:
            out[item[0]] = item[1]
    return out


def slot_problems(head, listed):
    """Slots the head names whose document a listing did not return, or returned at another
    version than the head records. `listed` maps slot ids to the versions read.
    Returns {"missing": [slot ids], "different": [[slot id, recorded version, version read]]}."""
    missing, different = [], []
    for slot, version in sorted(named_slots(head).items()):
        if slot not in listed:
            missing.append(slot)
        elif _whole(listed[slot]) != version:
            different.append([slot, version, listed[slot]])
    return {"missing": missing, "different": different}


def reusable_slots(base_head, avoid=()):
    """[[slot id, recorded version]] of the free slots a save on this base head may reuse: free
    in the base head and freed at least one commit earlier (freed at a generation below the
    base head's), so neither the base head nor the one before it names them. Oldest freed
    first. Slots in `avoid` (those of a failed plan) are never reused."""
    if base_head is None:
        return []
    avoid = set(avoid)
    eligible = [item for item in base_head.get("free", [])
                if item[2] < base_head["gen"] and item[0] not in avoid]
    eligible.sort(key=lambda item: (item[2], item[0]))
    return [[item[0], item[1]] for item in eligible]


def find_strays(head, listed):
    """Stray documents in a full listing of etta/<record id>/p: slots the head's parts and kept
    cores do not name and its free list does not list.

    `listed` maps document ids to (version, data). Returns [{"slot", "version", "base"}] sorted
    by slot id; "base" is the head version the save that wrote it expected, or None when the
    document does not say (such a document is never adopted).
    """
    known = set(named_slots(head))
    known.update(item[0] for item in (head or {}).get("free", []))
    out = []
    for slot in sorted(listed):
        if not syncids.is_slot_id(slot) or slot in known:
            continue
        version, data = listed[slot]
        base = _whole(data.get("base")) if isinstance(data, dict) else None
        out.append({"slot": slot, "version": _whole(version), "base": base})
    return out


def adoptable_strays(strays, head_version):
    """[[slot id, version]] of the strays the next commit may adopt into free: only those whose
    save expected a head version below the current head's version (`head_version`, the head
    document's version in the store). That save can never commit, because versions only rise."""
    return [[item["slot"], item["version"]] for item in strays
            if item.get("base") is not None and item.get("version") is not None and item["version"] >= 1
            and item["base"] < head_version]


def plan_save(base_head, base_version, streams, rec, learner, plan, device, saved_at, seq, tip, day=None,
              skill=None, open_list=None, left_out=0, gone=(), drop_free=(), adopt=(), reuse=True,
              reuse_outside_commit=False, skip_unchanged=True, call_documents=None, call_bytes=None, rng=None):
    """Work out one save (section 2.5): the slot documents, their slots and expected versions,
    the calls, and the new head.

    base_head      the checked head this folder last loaded or confirmed, or None for a first save
    base_version   that head document's version in the store (0 for a first save)
    streams        {key: stream} (pack_files) for every key whose files changed
    gone           keys whose files are all gone: dropped from the head. Keys this folder does
                   not hold (marked "not held") belong in neither `streams` nor `gone`, so their
                   entries stay untouched
    day            the learner's local date of this save (YYYY-MM-DD): the new core's date, which
                   decides what goes into "keep"; by default the date of saved_at
    open_list      the new head's presence list (update_open); by default the base head's
    drop_free      slots of a failed plan: dropped from "free" and never reused
    adopt          [[slot id, version]] strays to adopt into "free" (adoptable_strays)
    reuse          False: new slots only (a repair)
    reuse_outside_commit   True in the one-document-a-call fallback: reused slots may be written
                   before the commit call
    skip_unchanged a stream whose checksum equals the base part's is not written again
    call_documents, call_bytes   the per-call budget (CALL_BUDGET_DOCUMENTS and CALL_BUDGET_BYTES,
                   or a smaller limit learned from a refusal)

    Returns {
      "plan", "gen", "rec", "base" (base_version),
      "head", "head_text", "head_bytes", "head_sha256", "head_path",
      "head_expect" (base_version, or None: create only),
      "entry", "entry_text", "entry_sha256", "entry_path" (the directory entry, written create-only,
               first save only; else None),
      "slots": [{"slot", "path", "key", "pid", "i", "n", "expect" (version, or None: create only),
                 "version" (recorded in the new head), "reused", "commit", "text", "bytes", "sha256"}],
               earlier calls' slices first, then the commit call's,
      "calls": [[store paths], ...] the earlier calls, then the commit call (its last path the head);
               the directory entry is in the commit call, or alone in the first call where a call
               takes one document only,
      "parts": {key: part id}, "freed", "kept", "reused", "adopted", "dropped": [[slot id, version]]
    }
    """
    docs_budget = C.CALL_BUDGET_DOCUMENTS if call_documents is None else call_documents
    bytes_budget = C.CALL_BUDGET_BYTES if call_bytes is None else call_bytes
    if docs_budget < 1 or bytes_budget < 1:
        raise ValueError("a call holds at least one document")
    first = base_head is None
    if first and base_version:
        raise ValueError("a first save expects no head, so its base version is 0")
    if not first and (not _is_count(base_version, 1) or base_head.get("rec") != rec):
        raise ValueError("a save on a head expects that head's version and record")
    gen = 1 if first else base_head["gen"] + 1
    base_parts = {} if first else base_head["parts"]
    gone = sorted(set(gone))
    for key in gone:
        if key in streams or key not in base_parts:
            raise ValueError("%r cannot be dropped: it is %s" % (
                key, "also being written" if key in streams else "not in the base head"))
    for key, stream in streams.items():
        if stream["key"] != key:
            raise ValueError("the stream for %r is the stream of %r" % (key, stream["key"]))
    day = day or saved_at[:10]
    if _DATE.fullmatch(day) is None:
        raise ValueError("the day of a save is YYYY-MM-DD, not %r" % (day,))
    writing = {key: streams[key] for key in sorted(streams)
               if not (skip_unchanged and key in base_parts and base_parts[key]["sha"] == streams[key]["sha"])}

    # The part ids and slot documents: they do not depend on which slots they go into. A slice
    # is never larger than one call may carry, so a call learned to be small still takes one.
    taken = set(named_slots(base_head))
    taken.update(item[0] for item in ([] if first else base_head["free"]))
    for item in adopt:
        if not syncids.is_slot_id(item[0]) or not _is_count(item[1], 1) or item[0] in taken:
            raise ValueError("%r is not a stray slot and its version" % (item,))
    taken.update(item[0] for item in adopt)
    taken.update(drop_free)
    slice_limit = min(C.SLICE_MAX_BYTES, bytes_budget)
    pids, slices = {}, []
    for key, stream in writing.items():
        pids[key] = syncids.new_part_id(key, stream["sha"], rng)
        for doc in slot_documents(stream, rec, pids[key], gen, plan, base_version, slice_limit):
            text = document_text(doc)
            slices.append({"key": key, "pid": pids[key], "i": doc["i"], "n": doc["n"], "text": text,
                           "bytes": len(text), "sha256": sha256_hex(text.encode("ascii"))})
    new_ids = []                         # new slot ids, made once so that refitting keeps them

    def new_slot():
        while True:
            slot = syncids.new_slot_id(rng)
            if slot not in taken:
                taken.add(slot)
                new_ids.append(slot)
                return slot

    entry = entry_document(rec, learner) if first else None
    entry_text = document_text(entry) if first else None
    # The directory entry goes in the commit call of a first save, beside the head. Where a call
    # takes one document only, it goes alone in the first call: it is written create-only, so a
    # second device's first save is still refused, there or at its head.
    entry_in_commit = first and docs_budget > 1
    fixed_documents = 2 if entry_in_commit else 1
    fixed_bytes = len(entry_text) if entry_in_commit else 0
    eligible = reusable_slots(base_head, drop_free) if reuse else []
    total = len(slices)
    in_commit = total
    while True:
        result = _assign(base_head, base_parts, writing, pids, slices, total - in_commit, eligible, new_ids,
                         new_slot, reuse_outside_commit, gen, day, gone, drop_free, adopt)
        head = make_head(rec, learner, gen, plan, device, saved_at, seq, tip, result["parts"], result["keep"],
                         result["free"], [] if first else base_head["chain"], skill,
                         (open_list if open_list is not None else ([] if first else base_head["open"])), left_out)
        head_text = document_text(head)
        if len(head_text) > C.SLICE_MAX_BYTES:
            raise EttaError(TOO_LARGE,
                            "The head of the shared record has grown to %d bytes, more than one stored "
                            "document may hold (%d)." % (len(head_text), C.SLICE_MAX_BYTES),
                            "Keep studying: the learner's folder still holds everything. The record "
                            "cannot be saved until Etta stores older weeks in a separate index part; "
                            "nothing was written.")
        if fixed_documents > docs_budget or len(head_text) + fixed_bytes > bytes_budget:
            raise EttaError(TOO_LARGE,
                            "The head of the shared record (%d bytes%s) does not fit in one call on this "
                            "device, which takes at most %d documents and %d bytes."
                            % (len(head_text), " with the record's directory entry" if entry_in_commit else "",
                               docs_budget, bytes_budget),
                            "Save from a device whose calls take more, such as Claude Code on a computer. "
                            "Nothing was written.")
        tail = slices[total - in_commit:]
        if fixed_documents + in_commit <= docs_budget \
                and len(head_text) + fixed_bytes + sum(item["bytes"] for item in tail) <= bytes_budget:
            break
        # The commit call takes as many of the last slices as fit beside the head; the rest go
        # in earlier calls, in new slots. The head may grow a little when fewer slots are
        # reused, so this is measured again.
        fits, room = 0, bytes_budget - len(head_text) - fixed_bytes
        for item in reversed(slices):
            if fixed_documents + fits + 1 > docs_budget or item["bytes"] > room:
                break
            fits += 1
            room -= item["bytes"]
        in_commit = min(fits, in_commit - 1)
    slots = []
    for item, (slot, expect, reused) in zip(slices, result["assigned"]):
        slots.append(dict(item, slot=slot, path=syncids.slot_path(rec, slot), expect=expect,
                          version=1 if expect is None else expect + 1, reused=reused,
                          commit=len(slots) >= total - in_commit))
    calls, current, size = ([[syncids.entry_path(rec)]] if first and not entry_in_commit else []), [], 0
    for item in slots[:total - in_commit]:
        if current and (len(current) + 1 > docs_budget or size + item["bytes"] > bytes_budget):
            calls.append(current)
            current, size = [], 0
        current.append(item["path"])
        size += item["bytes"]
    if current:
        calls.append(current)
    commit_call = [item["path"] for item in slots[total - in_commit:]]
    if entry_in_commit:
        commit_call.append(syncids.entry_path(rec))
    commit_call.append(syncids.head_path(rec))
    calls.append(commit_call)
    return {
        "plan": plan, "gen": gen, "rec": rec, "base": base_version,
        "head": head, "head_text": head_text, "head_bytes": len(head_text), "head_path": syncids.head_path(rec),
        "head_expect": None if first else base_version, "head_sha256": sha256_hex(head_text.encode("ascii")),
        "entry": entry, "entry_text": entry_text, "entry_path": syncids.entry_path(rec) if first else None,
        "entry_sha256": sha256_hex(entry_text.encode("ascii")) if first else None,
        "slots": slots, "calls": calls, "parts": pids,
        "freed": result["freed"], "kept": result["kept"], "reused": result["reused"],
        "adopted": [[item[0], item[1]] for item in adopt], "dropped": result["dropped"],
    }


def _assign(base_head, base_parts, writing, pids, slices, early, eligible, new_ids, new_slot,
            reuse_outside_commit, gen, day, gone, drop_free, adopt):
    """Slots for the slices (the first `early` go in earlier calls) and the new head's parts,
    kept cores and free slots."""
    pool = list(eligible)
    fresh = iter(list(new_ids))
    assigned = []
    for number, item in enumerate(slices):
        if pool and (number >= early or reuse_outside_commit):
            slot, version = pool.pop(0)
            assigned.append((slot, version, True))
        else:
            slot = next(fresh, None) or new_slot()
            assigned.append((slot, None, False))
    reused = [[slot, expect] for slot, expect, was_reused in assigned if was_reused]
    reused_ids = set(slot for slot, _ in reused)
    parts = {key: dict(entry) for key, entry in base_parts.items()}
    keep = [dict(entry) for entry in ([] if base_head is None else base_head["keep"])]
    freed, kept = [], []
    for key in gone:
        freed += [[item[0], item[1]] for item in parts.pop(key)["slots"]]
    by_key = {}
    for item, (slot, expect, _) in zip(slices, assigned):
        mine = by_key.setdefault(item["key"], {"bytes": 0, "slots": []})
        mine["bytes"] += item["bytes"]
        mine["slots"].append([slot, 1 if expect is None else expect + 1])
    for key, stream in writing.items():
        new_entry = {"pid": pids[key], "sha": stream["sha"], "bytes": by_key[key]["bytes"],
                     "files": stream["files"], "slots": by_key[key]["slots"]}
        old = parts.get(key)
        if key == partkeys.CORE:
            new_entry["date"] = day
            if old is not None:
                old_date = old.get("date") or (base_head.get("saved_at", "")[:10])
                if old_date != day:
                    for entry in [entry for entry in keep if entry["date"] == old_date]:
                        keep.remove(entry)
                        freed += [[item[0], item[1]] for item in entry["slots"]]
                    moved = {"date": old_date, "pid": old["pid"], "sha": old["sha"], "bytes": old["bytes"],
                             "files": old["files"], "slots": [[item[0], item[1]] for item in old["slots"]]}
                    keep.append(moved)
                    kept.append(moved)
                    old = None
        if old is not None:
            freed += [[item[0], item[1]] for item in old["slots"]]
        parts[key] = new_entry
    keep.sort(key=lambda entry: (entry["date"], entry["pid"]), reverse=True)
    for entry in keep[C.KEPT_CORES:]:
        freed += [[item[0], item[1]] for item in entry["slots"]]
        kept = [item for item in kept if item is not entry]
    keep = keep[:C.KEPT_CORES]
    dropped = set(drop_free)
    base_free = [] if base_head is None else base_head["free"]
    free = [[item[0], item[1], item[2]] for item in base_free if item[0] not in reused_ids and item[0] not in dropped]
    free += [[slot, version, gen] for slot, version in freed]
    free += [[item[0], item[1], gen] for item in adopt]
    free.sort(key=lambda item: (item[2], item[0]))
    return {"assigned": assigned, "parts": parts, "keep": keep, "free": free,
            "freed": [[slot, version] for slot, version in freed], "kept": kept, "reused": reused,
            "dropped": [[item[0], item[1]] for item in base_free if item[0] in dropped]}

