"""The ids of the shared learner record, its paths in the store, and the names of the files in .etta-sync/.

The record is a set of parts (groups of files, each under a part key), each stored in one or more slots (documents),
and a head, the document that lists the parts and their slots.

Check text read from the store or from a file with is_record_id, is_slot_id or part_id_key before using it.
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

RECORD_ID_CHARS = 10
SLOT_ID_PREFIX = "s"
SLOT_ID_RANDOM_CHARS = 9
PART_HASH_CHARS = 6
PART_RANDOM_CHARS = 4
PART_ID_SEPARATOR = "_"
RANDOM_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"

_RECORD_ID = re.compile(r"[a-z2-7]{%d}" % RECORD_ID_CHARS)
_SLOT_ID = re.compile(r"%s[a-z0-9]{%d}" % (SLOT_ID_PREFIX, SLOT_ID_RANDOM_CHARS))
_PART_ID_TAIL = re.compile(r"[0-9a-f]{%d}[a-z0-9]{%d}" % (PART_HASH_CHARS, PART_RANDOM_CHARS))
_HEX = re.compile(r"[0-9a-fA-F]+")

# The store keeps numbers as doubles, which hold every integer exactly only up to here.
LARGEST_EXACT_INTEGER = 2 ** 53


# --- record ids -------------------------------------------------------------------------------

def record_id(created_at):
    """A learner's record id, made only from the state's created_at, so that all their devices get the same one."""
    if not isinstance(created_at, str) or not created_at:
        raise ValueError("a record id is made from the state's created_at text, not %r" % (created_at,))
    digest = hashlib.sha256(created_at.encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii").lower()[:RECORD_ID_CHARS]


def is_record_id(text):
    return isinstance(text, str) and _RECORD_ID.fullmatch(text) is not None


# --- slot ids and part ids ---------------------------------------------------------------------

_SYSTEM_RANDOM = random.SystemRandom()


def random_text(count, rng=None):
    rng = rng or _SYSTEM_RANDOM
    return "".join(rng.choice(RANDOM_ALPHABET) for _ in range(count))


def new_slot_id(rng=None):
    return SLOT_ID_PREFIX + random_text(SLOT_ID_RANDOM_CHARS, rng)


def is_slot_id(text):
    return isinstance(text, str) and _SLOT_ID.fullmatch(text) is not None


def new_part_id(key, content_sha256, rng=None):
    """A new id every time, even for the same content."""
    if not partkeys.is_key(key):
        raise ValueError("%r is not a part key" % (key,))
    if not isinstance(content_sha256, str) or len(content_sha256) < PART_HASH_CHARS \
            or _HEX.fullmatch(content_sha256) is None:
        raise ValueError("a part id needs the content's SHA-256 in hexadecimal, not %r" % (content_sha256,))
    return "%s%s%s%s" % (key, PART_ID_SEPARATOR, content_sha256[:PART_HASH_CHARS].lower(),
                         random_text(PART_RANDOM_CHARS, rng))


def part_id_key(part_id):
    if not isinstance(part_id, str) or PART_ID_SEPARATOR not in part_id:
        return None
    key, tail = part_id.rsplit(PART_ID_SEPARATOR, 1)
    if _PART_ID_TAIL.fullmatch(tail) is None or not partkeys.is_key(key):
        return None
    return key


# --- the head's tip and checksum --------------------------------------------------------------

def tip_hash(line):
    """The SHA-256 (hex) of one history line, leaving out its line ending if it has one."""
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


HEAD_CHECKSUM_FIELD = "checksum"


def canonical_json(value):
    """The JSON text a head's checksum is computed from. A whole number the store gives back as 3.0 is written as 3.
    A fraction, or a number too large for the store to hold exactly, raises ValueError."""
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


def head_checksum(head):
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


# --- the store's paths ----------------------------------------------------------------------------

STORE_ROOT = "etta"             # holds each learner's directory entry
PARTS_COLLECTION = "p"          # etta/<record id>/p holds the head and the slots
HEAD_NAME = "head"


def entry_path(rec):
    return "%s/%s" % (STORE_ROOT, _checked_record_id(rec))


def parts_collection(rec):
    return "%s/%s/%s" % (STORE_ROOT, _checked_record_id(rec), PARTS_COLLECTION)


def head_path(rec):
    return "%s/%s" % (parts_collection(rec), HEAD_NAME)


def slot_path(rec, slot):
    if not is_slot_id(slot):
        raise ValueError("%r is not a slot id" % (slot,))
    return "%s/%s" % (parts_collection(rec), slot)


def _checked_record_id(rec):
    if not is_record_id(rec):
        raise ValueError("%r is not a record id" % (rec,))
    return rec


# --- the names inside .etta-sync/ -----------------------------------------------------------------

SYNC_DIR = partkeys.SYNC_DIR    # never saved to the shared record or exported
LINK_FILE = "link.json"         # the artifact, record, learner and device, and the call limit learned from refusals
BASE_FILE = "base.json"         # the head this folder last loaded or saved (its "base"), and the parts it does not hold
INDEX_FILE = "index.json"       # size, modification time and SHA-256 of each file of the record, as of the base
STEP_FILE = "step.json"         # the progress of `sync next`
OUT_DIR = "out"                 # the documents of the pending save
PLAN_FILE = "plan.json"         # in out/
RECORD_PAGE_FILE = "record-page.html"   # in out/
INCOMING_DIR = "incoming"       # a loaded record not yet moved into place
ASIDE_DIR = "aside"             # aside/<time>/: a sitting's work, set aside to be replayed on a newer record
REPLAY_FILE = "replay.json"     # in aside/<time>/: the replay's progress

LINK_PATH = SYNC_DIR + "/" + LINK_FILE
BASE_PATH = SYNC_DIR + "/" + BASE_FILE
INDEX_PATH = SYNC_DIR + "/" + INDEX_FILE
STEP_PATH = SYNC_DIR + "/" + STEP_FILE
OUT_PATH = SYNC_DIR + "/" + OUT_DIR
PLAN_PATH = OUT_PATH + "/" + PLAN_FILE

# The base.json field that lists the part keys this folder does not hold, because their part failed its check on
# load. Saves leave those keys' entries in the head untouched.
BASE_NOT_HELD = "not_held"


def sync_path(home, *names):
    return os.path.join(home, SYNC_DIR, *names)


def is_linked(home):
    return os.path.isfile(sync_path(home, LINK_FILE))


def read_not_held(home):
    try:
        with open(sync_path(home, BASE_FILE), "rb") as handle:
            base = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return []
    keys = base.get(BASE_NOT_HELD) if isinstance(base, dict) else None
    if not isinstance(keys, list):
        return []
    return sorted(set(key for key in keys if partkeys.is_key(key)))
