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
  E_OLDER_SCHEMA        the record's learner data was last saved in a data format older than
                        this engine reads (the head's skill.schema; store.older_schema)
  E_SYNC_WRONG_RECORD   the head belongs to another learner's record
  E_SYNC_NEEDS_LZMA     a part is compressed with xz, and this device's Python has no lzma
  E_SYNC_TOO_LARGE      the head has outgrown one document

Mistakes in the calling code raise ValueError, as other engine modules do.

This module never calls the artifact's database: it only makes and checks the documents the
sync commands send and read. It reads the learner's folder only in read_folder_files and
pack_folder_part, and writes only in unpack_into, through the engine's raw writer.

For the reviewer
----------------
What this module owns: the pack format (streams, slot documents, the head) and the working
out of one save (which slots, which expected versions, which calls, which head).

What it must never do: call the store; write anywhere but in unpack_into; change a head, a
stream or a document it was given (plan_save and make_head copy every entry they carry over).

Hold it to these:

  - Everything read from the store is checked before it is used, and a failed check names
    the part (Damaged). The checks of one document run in a fixed order, so a document with
    several faults always gets the same message.
  - A head this module makes passes read_head and holds only whole numbers and text.
  - Every slot document and every head measures at most SLICE_MAX_BYTES as document_text
    writes it.
  - A head names a slot once: in one part, in one kept core or in the free list.
  - plan_save's result depends only on its arguments and the random source, and it draws
    from that source in a fixed order: a part id for each key written, in key order, then
    slot ids as the slices need them. A second try at fitting the commit call uses the
    slot ids the first try drew, in the same order, before it draws any more.

The best order to read it in: the format constants and the errors; pack_files and
slot_documents (how a part becomes documents); read_head and the _check_head_* functions
(what a head must be); unpack_part and read_stream (the same format from the reading
side); the slot functions, named_slots to adoptable_strays; then plan_save, whose body is
the steps of one save in order and ends with the loop that decides how many slices go beside
the head, and _assign, which decides the slots and the new head's parts, kept cores and free
list.
"""

import base64
import binascii
import collections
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
OLDER_DATA = "E_OLDER_SCHEMA"       # the store's code: the record's data format is older than this engine reads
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
    """The E_SYNC_NEWER_FORMAT error (returned, for the caller to raise): the record is in format
    `found`, newer than this engine reads."""
    return EttaError(NEWER_FORMAT,
                     "The shared record was saved by a newer version of Etta (record format %s; this "
                     "version reads format %d), so it cannot be opened here." % (found, C.SYNC_FORMAT),
                     "Stop using the shared record on this device and ask the learner to update the Etta "
                     "skill here. Nothing was read into the learner's folder or written to the record.")


def older_record(version):
    """The E_OLDER_SCHEMA error (returned, for the caller to raise): the shared record was last
    saved in data format `version`, older than this engine reads. The head names that number
    (its "skill" field), so the refusal comes with the head, before any part of the record is
    read into the folder."""
    return store.older_schema_error(
        "The shared record", version,
        "Do not link a folder to that record or save to it. To go on, the learner starts a new record in a "
        "folder of its own (init on a new, empty folder), and `sync link --slug <slug> --new` then gives "
        "it a shared record of its own beside the earlier one.",
        "Your shared Etta record was last saved by an earlier version of Etta, and this version cannot read "
        "it. I have not changed it or anything in your folder, so it stays exactly as it is. To carry on, "
        "we can start a new record, kept beside the earlier one.")


def older_data(head):
    """The data format a head says its record was last saved in, when that is older than this
    engine reads (store.older_schema), else None. `head` is a head as read from the store."""
    skill = head.get("skill") if isinstance(head, dict) else None
    version = _whole(skill.get("schema")) if isinstance(skill, dict) else None
    return version if store.older_schema({"schema_version": version}) else None


def wrong_record(problem):
    """The E_SYNC_WRONG_RECORD error (returned, for the caller to raise); `problem` says in plain
    words how the record and this folder differ."""
    return EttaError(WRONG_RECORD,
                     "This shared record belongs to a different learner: %s." % problem,
                     "Stop and check which learner this folder belongs to. Nothing was written to the "
                     "folder or to the record.")


def needs_lzma(key):
    """The E_SYNC_NEEDS_LZMA error (returned, for the caller to raise) for the part `key`."""
    return EttaError(NEEDS_LZMA,
                     "The part of the shared record holding %s is compressed with xz, which this device's "
                     "Python cannot read: it has no lzma module." % describe_key(key),
                     "Use the record from a device whose Python has lzma. Nothing was changed.")


# --- describing a key in words -------------------------------------------------------------

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_DATED = partkeys.DATED_KEY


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
    """`data` compressed with `codec` (XZ or ZLIB). A codec this Python cannot write, or does not
    know, is a mistake in the calling code: ValueError."""
    if codec == XZ:
        if lzma is None:
            raise ValueError("this Python has no lzma module, so it cannot write xz")
        return lzma.compress(data, format=lzma.FORMAT_XZ, preset=XZ_PRESET)
    if codec == ZLIB:
        return zlib.compress(data, ZLIB_LEVEL)
    raise ValueError("unknown codec %r" % (codec,))


def _decompress(data, codec, key, pid):
    """The bytes of a compressed stream, never more than C.IMPORT_TOTAL_MAX_BYTES of them.
    Bytes that do not decompress, a stream that stops early and one that unpacks to more than
    that raise Damaged for the part `key`; an xz stream on a Python without lzma raises
    E_SYNC_NEEDS_LZMA. Any codec but XZ is read as zlib: unpack_part has already checked that
    the codec is one of the two."""
    limit = C.IMPORT_TOTAL_MAX_BYTES
    if codec == XZ:
        if lzma is None:
            raise needs_lzma(key)
        unpacker = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
        errors = (lzma.LZMAError, EOFError, ValueError)
    else:
        unpacker = zlib.decompressobj()
        errors = (zlib.error, ValueError)
    try:
        out = unpacker.decompress(data, limit + 1)
    except errors as exc:
        raise Damaged(key, "its stream does not decompress (%s)" % exc, pid)
    if len(out) > limit:
        raise Damaged(key, "its stream unpacks to more than %d bytes" % limit, pid)
    # The one-call forms refuse a stream that stops early; an unpacker object returns what
    # it could read, so that is asked of it here.
    if not unpacker.eof:
        raise Damaged(key, "its stream does not decompress (it stops before its end)", pid)
    return out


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
    """Whether a value is text (with `empty` False, text that is not empty)."""
    return isinstance(value, str) and (empty or value != "")


def _is_count(value, least=0):
    """Whether a value is a whole number of at least `least` (true and false are not numbers)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _bad_head(problem):
    """Raise Damaged for the head; `problem` says in plain words what is wrong with it."""
    raise Damaged(HEAD, problem)


def _check_head_fields(head):
    """Check every field of a head that read_head has not checked itself, in the order section
    2.4 lists them. The first fault raises Damaged, so the order of the checks decides which
    message a head with several faults gets.

    A slot may be named only once in the whole head (by one part, one kept core or the free
    list), so the three checks that meet slots share `named`, the slots seen so far."""
    _check_head_save_fields(head)
    _check_head_chain(head)
    _check_head_skill(head)
    named = set()
    _check_head_parts(head, named)
    _check_head_keep(head, named)
    _check_head_free(head, named)
    _check_head_presence(head)


def _check_head_save_fields(head):
    """The plain numbers and text that describe the save that wrote the head."""
    if not _is_count(head.get("gen"), 1):
        _bad_head("its generation is not a whole number from 1")
    for name, words in (("seq", "sequence number"), ("stored_bytes", "stored size"),
                        ("left_out", "count of files kept on one device only")):
        if not _is_count(head.get(name)):
            _bad_head("its %s is not a whole number" % words)
    for name, words in (("plan", "plan id"), ("device", "device id"), ("saved_at", "time of saving"),
                        ("tip", "checksum of its newest history line")):
        if not _is_text(head.get(name)):
            _bad_head("its %s is not text" % words)


def _check_head_chain(head):
    """The "chain" field: a list of {"gen", "plan", "seq", "tip"}."""
    chain = head.get("chain")
    if not isinstance(chain, list):
        _bad_head("its chain is not a list")
    for link in chain:
        if not isinstance(link, dict) or not _is_count(link.get("gen"), 1) or not _is_count(link.get("seq")) \
                or not _is_text(link.get("plan")) or not _is_text(link.get("tip")):
            _bad_head("an entry of its chain is not a generation, plan, sequence number and tip")


def _check_head_skill(head):
    """The "skill" field: an object whose values are all whole numbers or text."""
    skill = head.get("skill")
    if not isinstance(skill, dict) or not all(_is_text(value) or _is_count(value) for value in skill.values()):
        _bad_head("its skill versions are not whole numbers and text")


def _check_head_slots(entry, what, named):
    """The slots of one part entry or kept core: at least one, each a slot id and a version
    from 1, none of them in `named` already. Adds them to `named`."""
    slots = entry.get("slots")
    if not isinstance(slots, list) or not slots:
        _bad_head("%s names no slots" % what)
    for item in slots:
        if not isinstance(item, list) or len(item) < 2 or not syncids.is_slot_id(item[0]) \
                or not _is_count(item[1], 1):
            _bad_head("%s names a slot that is not a slot id and a version" % what)
        if item[0] in named:
            _bad_head("the slot %s is named twice" % item[0])
        named.add(item[0])


def _check_head_part_entry(entry, key, what, named):
    """One part entry or kept core: a part id of `key`, a stream checksum, a size, a file count,
    a date that is text if there is one, and its slots. `what` names the entry in messages."""
    if not isinstance(entry, dict) or syncids.part_id_key(entry.get("pid")) != key \
            or not _is_text(entry.get("sha")) or _SHA.fullmatch(entry["sha"]) is None \
            or not _is_count(entry.get("bytes")) or not _is_count(entry.get("files")):
        _bad_head("%s is not a part id, a stream checksum, a size and a file count" % what)
    if "date" in entry and not _is_text(entry["date"]):
        _bad_head("the date of %s is not text" % what)
    _check_head_slots(entry, what, named)


def _check_head_parts(head, named):
    """The "parts" field: an object of part entries, each under the part key its part id carries."""
    parts = head.get("parts")
    if not isinstance(parts, dict):
        _bad_head("its parts are not a JSON object")
    for key, entry in parts.items():
        if not partkeys.is_key(key):
            _bad_head("it names a part %r, which is not a part key" % (key,))
        _check_head_part_entry(entry, key, "the entry for %s" % key, named)


def _check_head_keep(head, named):
    """The "keep" field: a list of core entries, each with the study day it was the last core of."""
    keep = head.get("keep")
    if not isinstance(keep, list):
        _bad_head("its kept cores are not a list")
    for entry in keep:
        _check_head_part_entry(entry, partkeys.CORE, "a kept core", named)
        if not _is_text(entry.get("date")):
            _bad_head("a kept core has no date")


def _check_head_free(head, named):
    """The "free" field: a list of [slot id, version from 1, generation at which it was freed],
    none of them a slot that a part or a kept core names."""
    free = head.get("free")
    if not isinstance(free, list):
        _bad_head("its free slots are not a list")
    for item in free:
        if not isinstance(item, list) or len(item) < 3 or not syncids.is_slot_id(item[0]) \
                or not _is_count(item[1], 1) or not _is_count(item[2]):
            _bad_head("a free slot is not a slot id, a version and a generation")
        if item[0] in named:
            _bad_head("the slot %s is named twice" % item[0])
        named.add(item[0])


def _check_head_presence(head):
    """The "open" field: a list of {"device", "label", "began", "last_save", "closed"}, "closed"
    being the number 1 or 0, never true or false."""
    presence = head.get("open")
    if not isinstance(presence, list):
        _bad_head("its presence list is not a list")
    for item in presence:
        if not isinstance(item, dict) or not all(_is_text(item.get(name)) for name in
                                                 ("device", "label", "began", "last_save")) \
                or item.get("closed") not in (0, 1) or isinstance(item.get("closed"), bool):
            _bad_head("an entry of its presence list is not a device, a label, two times and 0 or 1")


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
    """An ISO time text as a moment with a time zone (UTC when the text names none), or None when
    it is not text or not a time."""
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

# Where one slice sits in its part: the slot that holds it, its number (from 1) and how many
# slices the part has. The checks of a slice need all three for their messages.
_SliceSeat = collections.namedtuple("_SliceSeat", "slot number count")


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
        seat = _SliceSeat(item[0], number, count)
        blob_bytes, codec = _checked_slice(rec, key, entry, docs.get(seat.slot), seat, codec)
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


def _checked_slice(rec, key, entry, raw_doc, seat, codec):
    """One slice of a part, after every check a slice can fail on its own: returns its base64
    text as bytes, and its codec.

    `raw_doc` is the slot document as read (None when the read did not return it), `seat` says
    where the head expects it, and `codec` is the codec of the slices before it (None for the
    first): every slice of a part names the same one. A document in a newer format raises
    E_SYNC_NEWER_FORMAT before anything else in it is looked at; every other fault is Damaged.
    """
    pid = entry.get("pid")
    slot, number, count = seat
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
    return blob_bytes, doc["codec"]


def read_stream(key, raw, pid=None):
    """The files and deleted paths of a decompressed stream, every check of the index made."""
    index, start = _stream_index(key, raw, pid)
    listed, gone = index.get("files"), index.get("deleted")
    if not isinstance(listed, list) or not isinstance(gone, list):
        raise Damaged(key, "its index has no list of files or of deleted paths", pid)
    files, seen, offset = [], set(), start
    for item in listed:
        entry = _indexed_file(key, raw, offset, item, seen, pid)
        offset += entry["size"]
        files.append(entry)
    if offset != len(raw):
        raise Damaged(key, "its stream holds %d bytes more than its index lists" % (len(raw) - offset), pid)
    return {"key": key, "files": files, "deleted": _deleted_paths(key, gone, seen, pid)}


def _stream_index(key, raw, pid):
    """The index of a decompressed stream (its first line), checked to be a JSON object for this
    key in a format this engine reads, and the offset at which the files' bytes begin."""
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
    return index, end + len(INDEX_END)


def _indexed_file(key, raw, offset, item, seen, pid):
    """One file of a stream, checked: {"path", "size", "sha256", "mtime_ns", "data"}.

    `item` is the file's entry in the index and `offset` where its bytes begin in `raw`. Its
    path must belong to the key and not be in `seen` (the paths before it; it is added), and
    the bytes must be as long as the index says and match their SHA-256."""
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
    if len(data) != size:
        raise Damaged(key, "%s is shorter than its recorded size" % path, pid)
    if sha256_hex(data) != sha:
        raise Damaged(key, "%s does not match its checksum" % path, pid)
    return {"path": path, "size": size, "sha256": sha, "mtime_ns": mtime, "data": data}


def _deleted_paths(key, gone, seen, pid):
    """The deleted paths an index lists, checked and sorted, each once: only the part "loose"
    may list any, each must be a path the record carries, and none may also be a file of this
    stream (`seen`)."""
    if gone and key != partkeys.LOOSE:
        raise Damaged(key, "it lists deleted paths, which only the part %r may" % partkeys.LOOSE, pid)
    deleted = []
    for path in gone:
        if not isinstance(path, str) or partkeys.clean_path(path) != path or partkeys.part_key(path) is None:
            raise Damaged(key, "it deletes %r, which is not a path the record carries" % (path,), pid)
        if path in seen:
            raise Damaged(key, "it both holds and deletes %s" % path, pid)
        deleted.append(path)
    return sorted(set(deleted))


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


# --- one save -----------------------------------------------------------------------------------
#
# plan_save takes many values. Two groups of them are built once and passed to its steps.

# The base the save builds on, checked: `head` (None for a first save), its `version` in the
# store (0 for a first save), `first` (whether this is a first save), `gen` (the generation the
# new head gets) and `parts` (the base head's parts; {} for a first save).
_SaveBase = collections.namedtuple("_SaveBase", "head version first gen parts")

# The limits of one call (`documents`, `bytes`), and what the commit call always holds besides
# slices: the head, and on a first save the directory entry when `entry_in_commit`
# (`fixed_documents` documents in all, `fixed_bytes` bytes not counting the head).
_SaveLimits = collections.namedtuple("_SaveLimits", "documents bytes entry_in_commit fixed_documents fixed_bytes")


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
    # The checks come first and in this order, which decides the error a call with several
    # mistakes gets. Random ids are drawn after them: part ids in key order, then slot ids as
    # the slices need them.
    docs_budget, bytes_budget = _checked_budget(call_documents, call_bytes)
    base = _checked_base(base_head, base_version, rec)
    gone = _checked_gone(gone, streams, base.parts)
    _check_stream_keys(streams)
    day = _checked_day(day, saved_at)
    writing = {key: streams[key] for key in sorted(streams)
               if not (skip_unchanged and key in base.parts and base.parts[key]["sha"] == streams[key]["sha"])}
    taken = _taken_slots(base, adopt, drop_free)

    # The part ids and slot documents: they do not depend on which slots they go into. A slice
    # is never larger than one call may carry, so a call learned to be small still takes one.
    pids, slices = _packed_slices(writing, rec, plan, base, min(C.SLICE_MAX_BYTES, bytes_budget), rng)
    new_ids = []                         # new slot ids, made once so that refitting keeps them
    new_slot = _slot_maker(taken, new_ids, rng)
    first = base.first
    entry = entry_document(rec, learner) if first else None
    entry_text = document_text(entry) if first else None
    limits = _save_limits(docs_budget, bytes_budget, first, entry_text)
    eligible = reusable_slots(base_head, drop_free) if reuse else []

    # Assign slots and make the head, with as many of the last slices in the commit call as fit
    # beside the head. The loop starts with every slice in the commit call and moves slices to
    # earlier calls until the commit call fits. Reused slots are written only in the commit call, so
    # each try assigns the slots again and makes the head again: the head may grow a little
    # when fewer slots are reused. A head that cannot be saved at all raises E_SYNC_TOO_LARGE.
    total = len(slices)
    in_commit = total
    while True:
        result = _assign(base_head, base.parts, writing, pids, slices, total - in_commit, eligible, new_ids,
                         new_slot, reuse_outside_commit, base.gen, day, gone, drop_free, adopt)
        head = make_head(rec, learner, base.gen, plan, device, saved_at, seq, tip, result["parts"],
                         result["keep"], result["free"], [] if first else base_head["chain"], skill,
                         (open_list if open_list is not None else ([] if first else base_head["open"])), left_out)
        head_text = document_text(head)
        _check_head_fits(head_text, limits)
        tail = slices[total - in_commit:]
        if limits.fixed_documents + in_commit <= limits.documents \
                and len(head_text) + limits.fixed_bytes + sum(item["bytes"] for item in tail) <= limits.bytes:
            break
        # The commit call takes as many of the last slices as fit beside the head; the rest go
        # in earlier calls, in new slots. At least one slice fewer than before, so this ends.
        in_commit = min(_slices_beside_head(slices, head_text, limits), in_commit - 1)
    early = total - in_commit               # how many slices go in calls before the commit call
    slots = _placed_slices(slices, result["assigned"], rec, early)
    calls = _calls_of(slots, early, rec, first, limits)
    return {
        "plan": plan, "gen": base.gen, "rec": rec, "base": base_version,
        "head": head, "head_text": head_text, "head_bytes": len(head_text), "head_path": syncids.head_path(rec),
        "head_expect": None if first else base_version, "head_sha256": sha256_hex(head_text.encode("ascii")),
        "entry": entry, "entry_text": entry_text, "entry_path": syncids.entry_path(rec) if first else None,
        "entry_sha256": sha256_hex(entry_text.encode("ascii")) if first else None,
        "slots": slots, "calls": calls, "parts": pids,
        "freed": result["freed"], "kept": result["kept"], "reused": result["reused"],
        "adopted": [[item[0], item[1]] for item in adopt], "dropped": result["dropped"],
    }


def _checked_budget(call_documents, call_bytes):
    """(documents, bytes) one call may hold: the engine's budget unless a limit was given."""
    docs_budget = C.CALL_BUDGET_DOCUMENTS if call_documents is None else call_documents
    bytes_budget = C.CALL_BUDGET_BYTES if call_bytes is None else call_bytes
    if docs_budget < 1 or bytes_budget < 1:
        raise ValueError("a call holds at least one document")
    return docs_budget, bytes_budget


def _checked_base(base_head, base_version, rec):
    """The base of a save as a _SaveBase: a first save has no head and version 0; any other
    names the version of a head of this record."""
    first = base_head is None
    if first and base_version:
        raise ValueError("a first save expects no head, so its base version is 0")
    if not first and (not _is_count(base_version, 1) or base_head.get("rec") != rec):
        raise ValueError("a save on a head expects that head's version and record")
    gen = 1 if first else base_head["gen"] + 1
    base_parts = {} if first else base_head["parts"]
    return _SaveBase(base_head, base_version, first, gen, base_parts)


def _checked_gone(gone, streams, base_parts):
    """The keys to drop, sorted, each once: every one is in the base head and not also written."""
    gone = sorted(set(gone))
    for key in gone:
        if key in streams or key not in base_parts:
            raise ValueError("%r cannot be dropped: it is %s" % (
                key, "also being written" if key in streams else "not in the base head"))
    return gone


def _check_stream_keys(streams):
    """Every stream is filed under its own key."""
    for key, stream in streams.items():
        if stream["key"] != key:
            raise ValueError("the stream for %r is the stream of %r" % (key, stream["key"]))


def _checked_day(day, saved_at):
    """The day of the save: the one given, or the date at the start of saved_at."""
    day = day or saved_at[:10]
    if _DATE.fullmatch(day) is None:
        raise ValueError("the day of a save is YYYY-MM-DD, not %r" % (day,))
    return day


def _taken_slots(base, adopt, drop_free):
    """The slot ids a new slot must not get: every slot the base head names or lists as free,
    the strays to adopt (each checked to be a slot and a version that the base head does not
    know) and the slots of a failed plan."""
    taken = set(named_slots(base.head))
    taken.update(item[0] for item in ([] if base.first else base.head["free"]))
    for item in adopt:
        if not syncids.is_slot_id(item[0]) or not _is_count(item[1], 1) or item[0] in taken:
            raise ValueError("%r is not a stray slot and its version" % (item,))
    taken.update(item[0] for item in adopt)
    taken.update(drop_free)
    return taken


def _packed_slices(writing, rec, plan, base, slice_limit, rng):
    """A new part id for every key written ({key: part id}), and every slot document of those
    parts as it will be sent ([{"key", "pid", "i", "n", "text", "bytes", "sha256"}], in key
    order and slice order)."""
    pids, slices = {}, []
    for key, stream in writing.items():
        pids[key] = syncids.new_part_id(key, stream["sha"], rng)
        for doc in slot_documents(stream, rec, pids[key], base.gen, plan, base.version, slice_limit):
            text = document_text(doc)
            slices.append({"key": key, "pid": pids[key], "i": doc["i"], "n": doc["n"], "text": text,
                           "bytes": len(text), "sha256": sha256_hex(text.encode("ascii"))})
    return pids, slices


def _slot_maker(taken, new_ids, rng):
    """A function that makes one new slot id not in `taken`, and notes it in both `taken` and
    `new_ids`."""
    def new_slot():
        while True:
            slot = syncids.new_slot_id(rng)
            if slot not in taken:
                taken.add(slot)
                new_ids.append(slot)
                return slot

    return new_slot


def _save_limits(docs_budget, bytes_budget, first, entry_text):
    """The limits of one call and what the commit call always holds, as a _SaveLimits.

    The directory entry goes in the commit call of a first save, beside the head. Where a call
    takes one document only, it goes alone in the first call: it is written create-only, so a
    second device's first save is still refused, there or at its head."""
    entry_in_commit = first and docs_budget > 1
    fixed_documents = 2 if entry_in_commit else 1
    fixed_bytes = len(entry_text) if entry_in_commit else 0
    return _SaveLimits(docs_budget, bytes_budget, entry_in_commit, fixed_documents, fixed_bytes)


def _check_head_fits(head_text, limits):
    """Raise E_SYNC_TOO_LARGE when the head is larger than one stored document may be, or does
    not fit in one call of this device (with the directory entry, when that goes beside it)."""
    if len(head_text) > C.SLICE_MAX_BYTES:
        raise EttaError(TOO_LARGE,
                        "The head of the shared record has grown to %d bytes, more than one stored "
                        "document may hold (%d)." % (len(head_text), C.SLICE_MAX_BYTES),
                        "Keep studying: the learner's folder still holds everything. The record "
                        "cannot be saved until Etta stores older weeks in a separate index part; "
                        "nothing was written.")
    if limits.fixed_documents > limits.documents or len(head_text) + limits.fixed_bytes > limits.bytes:
        raise EttaError(TOO_LARGE,
                        "The head of the shared record (%d bytes%s) does not fit in one call on this "
                        "device, which takes at most %d documents and %d bytes."
                        % (len(head_text), " with the record's directory entry" if limits.entry_in_commit else "",
                           limits.documents, limits.bytes),
                        "Save from a device whose calls take more, such as Claude Code on a computer. "
                        "Nothing was written.")


def _slices_beside_head(slices, head_text, limits):
    """How many of the last slices fit in the commit call beside this head (and the directory
    entry, when that goes there), counted from the last slice back."""
    fits, room = 0, limits.bytes - len(head_text) - limits.fixed_bytes
    for item in reversed(slices):
        if limits.fixed_documents + fits + 1 > limits.documents or item["bytes"] > room:
            break
        fits += 1
        room -= item["bytes"]
    return fits


def _placed_slices(slices, assigned, rec, early):
    """The save's "slots": each slice with the slot it goes into, that slot's store path, the
    version the write expects (None: create only), the version the new head records, whether
    the slot is reused, and whether it is written in the commit call (every slice from number
    `early` on)."""
    slots = []
    for item, (slot, expect, reused) in zip(slices, assigned):
        slots.append(dict(item, slot=slot, path=syncids.slot_path(rec, slot), expect=expect,
                          version=1 if expect is None else expect + 1, reused=reused,
                          commit=len(slots) >= early))
    return slots


def _calls_of(slots, early, rec, first, limits):
    """The save's "calls", as lists of store paths: the directory entry alone when a first save
    cannot put it in the commit call, the first `early` slices in as few calls as the limits
    allow, in order, and last the commit call, which ends with the head."""
    calls, current, size = ([[syncids.entry_path(rec)]] if first and not limits.entry_in_commit else []), [], 0
    for item in slots[:early]:
        if current and (len(current) + 1 > limits.documents or size + item["bytes"] > limits.bytes):
            calls.append(current)
            current, size = [], 0
        current.append(item["path"])
        size += item["bytes"]
    if current:
        calls.append(current)
    commit_call = [item["path"] for item in slots[early:]]
    if limits.entry_in_commit:
        commit_call.append(syncids.entry_path(rec))
    commit_call.append(syncids.head_path(rec))
    calls.append(commit_call)
    return calls


def _slot_pairs(slots):
    """[[slot id, version]] copied from slot entries (which may hold more than those two)."""
    return [[item[0], item[1]] for item in slots]


def _assign(base_head, base_parts, writing, pids, slices, early, eligible, new_ids, new_slot,
            reuse_outside_commit, gen, day, gone, drop_free, adopt):
    """Slots for the slices (the first `early` go in earlier calls) and the new head's parts,
    kept cores and free slots.

    Returns {"assigned": [(slot id, expected version or None, whether reused)], one for each
    slice; "parts", "keep", "free" for the new head; "freed", "reused", "dropped": [[slot id,
    version]]; "kept": the core entries this save moved into "keep"}. Nothing given is changed
    but through new_slot. plan_save calls this once for each try at fitting the commit call."""
    assigned = _slots_for_slices(slices, early, eligible, new_ids, new_slot, reuse_outside_commit)
    reused = [[slot, expect] for slot, expect, was_reused in assigned if was_reused]
    reused_ids = set(slot for slot, _ in reused)
    parts = {key: dict(entry) for key, entry in base_parts.items()}
    keep = [dict(entry) for entry in ([] if base_head is None else base_head["keep"])]
    freed, kept = [], []
    for key in gone:
        freed += _slot_pairs(parts.pop(key)["slots"])
    by_key = _written_by_key(slices, assigned)
    for key, stream in writing.items():
        new_entry = {"pid": pids[key], "sha": stream["sha"], "bytes": by_key[key]["bytes"],
                     "files": stream["files"], "slots": by_key[key]["slots"]}
        old = parts.get(key)
        if key == partkeys.CORE:
            new_entry["date"] = day
            if old is not None:
                # The core this save replaces is kept when it was the last core of an earlier
                # study day. Its day is its "date" or, for a head written before cores had
                # one, the date of that head's saving. A core already kept for that day gives
                # way to it.
                old_date = old.get("date") or (base_head.get("saved_at", "")[:10])
                if old_date != day:
                    for entry in [entry for entry in keep if entry["date"] == old_date]:
                        keep.remove(entry)
                        freed += _slot_pairs(entry["slots"])
                    moved = {"date": old_date, "pid": old["pid"], "sha": old["sha"], "bytes": old["bytes"],
                             "files": old["files"], "slots": _slot_pairs(old["slots"])}
                    keep.append(moved)
                    kept.append(moved)
                    old = None
        if old is not None:
            freed += _slot_pairs(old["slots"])
        parts[key] = new_entry
    # "keep" holds the newest KEPT_CORES cores. One that falls off the end is freed, and this
    # save no longer reports it as kept.
    keep.sort(key=lambda entry: (entry["date"], entry["pid"]), reverse=True)
    for entry in keep[C.KEPT_CORES:]:
        freed += _slot_pairs(entry["slots"])
        kept = [item for item in kept if item is not entry]
    keep = keep[:C.KEPT_CORES]
    dropped = set(drop_free)
    base_free = [] if base_head is None else base_head["free"]
    return {"assigned": assigned, "parts": parts, "keep": keep,
            "free": _free_after(base_free, reused_ids, dropped, freed, adopt, gen),
            "freed": [[slot, version] for slot, version in freed], "kept": kept, "reused": reused,
            "dropped": [[item[0], item[1]] for item in base_free if item[0] in dropped]}


def _slots_for_slices(slices, early, eligible, new_ids, new_slot, reuse_outside_commit):
    """[(slot id, expected version or None, whether reused)], one for each slice in order.

    A slice takes the oldest eligible free slot while there is one, but only in the commit
    call (slice number `early` and after) unless reuse_outside_commit; otherwise a new slot,
    written create-only. New slot ids are taken from `new_ids` first, in order, so that a
    second try at fitting keeps the ids the first try made."""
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
    return assigned


def _written_by_key(slices, assigned):
    """{key: {"bytes", "slots"}} of the parts being written: the bytes of each part's slot
    documents, and its slots as the new head records them, [[slot id, version after the write]]."""
    by_key = {}
    for item, (slot, expect, _) in zip(slices, assigned):
        mine = by_key.setdefault(item["key"], {"bytes": 0, "slots": []})
        mine["bytes"] += item["bytes"]
        mine["slots"].append([slot, 1 if expect is None else expect + 1])
    return by_key


def _free_after(base_free, reused_ids, dropped, freed, adopt, gen):
    """The new head's "free": the base head's free slots less those reused by this save and
    those of a failed plan (`dropped`), then the slots this save freed and the strays it
    adopts, both stamped with the new generation. Oldest freed first."""
    free = [[item[0], item[1], item[2]] for item in base_free if item[0] not in reused_ids and item[0] not in dropped]
    free += [[slot, version, gen] for slot, version in freed]
    free += [[item[0], item[1], gen] for item in adopt]
    free.sort(key=lambda item: (item[2], item[0]))
    return free
