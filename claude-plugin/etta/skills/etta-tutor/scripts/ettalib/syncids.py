"""Identifiers of the shared learner record, and the names Etta gives its files.

From docs/design/SYNC.md:

  record id   the first 10 characters, in lowercase base32, of the SHA-256 of the
              learner's state.created_at (section 2.1). Two devices that link the same
              learner aim at the same record; a learner who starts afresh with `init`
              gets a new created_at and so a new record.
  slot id     "s" and 9 random lowercase letters and digits: the neutral name of one
              stored document (section 2.1).
  part id     <part key>_<6 characters of the content hash><4 random characters>, made
              afresh for every save plan, so a part id is never reused (section 2.3).
  tip         the SHA-256 of the history line that holds the state's sequence number;
              the head and its chain carry it (section 2.4).
  checksum    the SHA-256 of the canonical JSON of the head's other fields (section 2.4).

and the names of the store's paths (section 2.1) and of the files and folders in a
linked folder's .etta-sync/ (section 4).

This module never touches the store, and writes nothing. Two functions read the
learner's folder: is_linked and read_not_held, which the export and the command
line use without loading the sync commands.

Functions given bad input by the code that calls them raise ValueError, as other
engine modules do for a mistake in the calling code. Text read from the store or
from a file is data: check it with is_record_id, is_slot_id and is_part_id first.
"""

import base64
import hashlib
import json
import math
import os
import random
import re

from . import partkeys

# --- the formats of the identifiers ---------------------------------------------------------

RECORD_ID_CHARS = 10            # characters of the record id
SLOT_ID_PREFIX = "s"            # a slot id starts with this ...
SLOT_ID_RANDOM_CHARS = 9        # ... followed by this many random characters
PART_HASH_CHARS = 6             # characters of the content hash in a part id ...
PART_RANDOM_CHARS = 4           # ... followed by this many random characters
PART_ID_SEPARATOR = "_"         # between the key and the rest of a part id
RANDOM_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"

_RECORD_ID = re.compile(r"[a-z2-7]{%d}" % RECORD_ID_CHARS)
_SLOT_ID = re.compile(r"%s[a-z0-9]{%d}" % (SLOT_ID_PREFIX, SLOT_ID_RANDOM_CHARS))
_PART_ID_TAIL = re.compile(r"[0-9a-f]{%d}[a-z0-9]{%d}" % (PART_HASH_CHARS, PART_RANDOM_CHARS))
_HEX = re.compile(r"[0-9a-fA-F]+")

# Every value in the head is an integer or text, because the store keeps numbers as doubles.
# Integers beyond this cannot pass through a double unchanged.
LARGEST_EXACT_INTEGER = 2 ** 53


# --- record ids -------------------------------------------------------------------------------

def record_id(created_at):
    """The record id of the learner whose state.created_at is this text."""
    if not isinstance(created_at, str) or not created_at:
        raise ValueError("a record id is made from the state's created_at text, not %r" % (created_at,))
    digest = hashlib.sha256(created_at.encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii").lower()[:RECORD_ID_CHARS]


def is_record_id(text):
    return isinstance(text, str) and _RECORD_ID.fullmatch(text) is not None


# --- slot ids and part ids ---------------------------------------------------------------------

_SYSTEM_RANDOM = random.SystemRandom()


def random_text(count, rng=None):
    """`count` random lowercase letters and digits. `rng` (anything with .choice) is for tests;
    without it the operating system's random source is used."""
    rng = rng or _SYSTEM_RANDOM
    return "".join(rng.choice(RANDOM_ALPHABET) for _ in range(count))


def new_slot_id(rng=None):
    """A new slot id: "s" and 9 random lowercase letters and digits."""
    return SLOT_ID_PREFIX + random_text(SLOT_ID_RANDOM_CHARS, rng)


def is_slot_id(text):
    return isinstance(text, str) and _SLOT_ID.fullmatch(text) is not None


def new_part_id(key, content_sha256, rng=None):
    """A new part id for a part with this key whose packed stream has this SHA-256 (hex)."""
    if not partkeys.is_key(key):
        raise ValueError("%r is not a part key" % (key,))
    if not isinstance(content_sha256, str) or len(content_sha256) < PART_HASH_CHARS \
            or _HEX.fullmatch(content_sha256) is None:
        raise ValueError("a part id needs the content's SHA-256 in hexadecimal, not %r" % (content_sha256,))
    return "%s%s%s%s" % (key, PART_ID_SEPARATOR, content_sha256[:PART_HASH_CHARS].lower(),
                         random_text(PART_RANDOM_CHARS, rng))


def is_part_id(text):
    return part_id_key(text) is not None


def part_id_key(part_id):
    """The key a part id was made for, or None when the text is not a part id."""
    if not isinstance(part_id, str) or PART_ID_SEPARATOR not in part_id:
        return None
    key, tail = part_id.rsplit(PART_ID_SEPARATOR, 1)
    if _PART_ID_TAIL.fullmatch(tail) is None or not partkeys.is_key(key):
        return None
    return key


# --- the head's tip and checksum --------------------------------------------------------------

def tip_hash(line):
    """The SHA-256 (hex) of one history line, as the head's `tip` and chain carry it.

    `line` is the line as stored (bytes), or as text (taken as UTF-8, the engine's encoding),
    with or without its line ending: a final "\\n" or "\\r\\n" is not part of the line.
    Every device holds the same bytes, because history files are copied byte for byte.
    """
    if isinstance(line, str):
        data = line.encode("utf-8")
    elif isinstance(line, (bytes, bytearray)):
        data = bytes(line)
    else:
        raise ValueError("a history line is text or bytes, not %r" % (type(line).__name__,))
    if data.endswith(b"\n"):
        data = data[:-1]
        if data.endswith(b"\r"):
            data = data[:-1]
    return hashlib.sha256(data).hexdigest()


HEAD_CHECKSUM_FIELD = "checksum"   # the head's own checksum, left out of what it covers


def canonical_json(value):
    """The one way a head's fields are written for its checksum.

    Keys sorted, no spaces, every character outside ASCII escaped. Because the store keeps
    numbers as doubles, a whole number read back as 3.0 is written as 3, so the checksum
    survives the round trip. A fraction, a number too large to pass through a double
    unchanged, or anything JSON cannot hold raises ValueError: the head holds none.
    """
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


def head_checksum(head):
    """The SHA-256 (hex) of the canonical JSON of every field of the head except `checksum`."""
    if not isinstance(head, dict):
        raise ValueError("a head is a JSON object, not %r" % (type(head).__name__,))
    fields = {key: value for key, value in head.items() if key != HEAD_CHECKSUM_FIELD}
    return hashlib.sha256(canonical_json(fields).encode("ascii")).hexdigest()



def _canonical(value):
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        if abs(value) > LARGEST_EXACT_INTEGER:
            raise ValueError("%d is too large to pass through the store's numbers unchanged" % value)
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value == math.floor(value) and abs(value) <= LARGEST_EXACT_INTEGER:
            return int(value)
        raise ValueError("%r is not a whole number; the head holds only whole numbers and text" % (value,))
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("a JSON object's names are text, not %r" % (key,))
            out[key] = _canonical(item)
        return out
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    raise ValueError("%r cannot be written as JSON" % (type(value).__name__,))


# --- the store's paths (section 2.1) ------------------------------------------------------------

STORE_ROOT = "etta"             # the collection whose documents are the record's directory entries
PARTS_COLLECTION = "p"          # etta/<record id>/p holds the head and the slots
HEAD_NAME = "head"              # etta/<record id>/p/head


def entry_path(rec):
    """etta/<record id>: the learner's directory entry."""
    return "%s/%s" % (STORE_ROOT, _checked_record_id(rec))


def parts_collection(rec):
    """etta/<record id>/p: the collection a full listing reads."""
    return "%s/%s/%s" % (STORE_ROOT, _checked_record_id(rec), PARTS_COLLECTION)


def head_path(rec):
    """etta/<record id>/p/head."""
    return "%s/%s" % (parts_collection(rec), HEAD_NAME)


def slot_path(rec, slot):
    """etta/<record id>/p/<slot id>."""
    if not is_slot_id(slot):
        raise ValueError("%r is not a slot id" % (slot,))
    return "%s/%s" % (parts_collection(rec), slot)


def _checked_record_id(rec):
    if not is_record_id(rec):
        raise ValueError("%r is not a record id" % (rec,))
    return rec


# --- the names inside .etta-sync/ (section 4) -----------------------------------------------------

SYNC_DIR = partkeys.SYNC_DIR    # ".etta-sync", in the learner's folder; never carried or exported
LINK_FILE = "link.json"         # artifact, record id, learner, this device's id and label, learned limits
BASE_FILE = "base.json"         # the head this folder last loaded or confirmed, and what it does not hold
INDEX_FILE = "index.json"       # size, modification time and SHA-256 of each carried file at the base
STEP_FILE = "step.json"         # where `sync next` is
OUT_DIR = "out"                 # the documents of the pending save ...
PLAN_FILE = "plan.json"         # ... and its plan, out/plan.json
RECORD_PAGE_FILE = "record-page.html"   # the artifact's page, written by `sync page` into out/
INCOMING_DIR = "incoming"       # a loaded record not yet moved into place, or being compared before joining
ASIDE_DIR = "aside"             # aside/<time>/: a sitting set aside for replay ...
REPLAY_FILE = "replay.json"     # ... with its replay progress, aside/<time>/replay.json

# Paths relative to the learner's folder, with "/".
LINK_PATH = SYNC_DIR + "/" + LINK_FILE
BASE_PATH = SYNC_DIR + "/" + BASE_FILE
INDEX_PATH = SYNC_DIR + "/" + INDEX_FILE
STEP_PATH = SYNC_DIR + "/" + STEP_FILE
OUT_PATH = SYNC_DIR + "/" + OUT_DIR
PLAN_PATH = OUT_PATH + "/" + PLAN_FILE
RECORD_PAGE_PATH = OUT_PATH + "/" + RECORD_PAGE_FILE
INCOMING_PATH = SYNC_DIR + "/" + INCOMING_DIR
ASIDE_PATH = SYNC_DIR + "/" + ASIDE_DIR

# The base.json field that lists the part keys this folder does not hold, because their part
# failed its check on load (section 6.5). Saves leave those keys' entries untouched, and the
# export names them in its left_out.
BASE_NOT_HELD = "not_held"


def sync_path(home, *names):
    """The absolute path of .etta-sync/ in this folder, or of a file or folder inside it."""
    return os.path.join(home, SYNC_DIR, *names)


def is_linked(home):
    """Whether this folder is linked to a shared record: its .etta-sync/link.json exists.
    A folder that is not linked behaves exactly as it did before the shared record existed."""
    return os.path.isfile(sync_path(home, LINK_FILE))


def read_not_held(home):
    """The part keys base.json marks as not held, sorted. An empty list when the folder is not
    linked, has no base.json, or the file cannot be read: the folder's own files are then all
    there is, and nothing is marked. Entries that are not part keys are ignored."""
    try:
        with open(sync_path(home, BASE_FILE), "rb") as handle:
            base = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return []
    keys = base.get(BASE_NOT_HELD) if isinstance(base, dict) else None
    if not isinstance(keys, list):
        return []
    return sorted(set(key for key in keys if partkeys.is_key(key)))
