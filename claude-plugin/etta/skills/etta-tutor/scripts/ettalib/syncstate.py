"""A linked folder's sync state, kept in its .etta-sync/ folder, and the identity checks made
before every save and every load.

The files, each (but out/plan.json) a JSON object that starts {"app": "Etta", "kind": ...,
"format": 1}:

  link.json     which shared record this folder belongs to, and this device (make_link lists
                the fields). A folder without it is not linked.
  base.json     the head this folder last loaded or confirmed (read_base lists the fields)
  index.json    the size, modification time and SHA-256 of each carried file as it was at the
                base, so that a save hashes only the files whose size or time changed
  step.json     where `sync next` is (write_step lists the fields)
  apply.json    present only while a load or a join is being moved into the folder: one that was
                interrupted is "half applied" until `sync next` finishes the move

and the places: out/ (the documents of the pending save, and out/plan.json, whose "plan" and
"outcome" fields are this module's and the rest the save's), incoming/ (a loaded record not yet
moved into place, or being compared before joining) and aside/<time>/ (a sitting set aside for
replay).

What must always hold:
  - Nothing here touches the store or writes outside .etta-sync/, and nothing is removed through
    a link that leads out of the Etta folder. Every write is atomic (store.write_raw).
  - A record id is the hash of its learner's created_at, and link.json and every head are
    refused unless theirs is: equal record ids mean the same learner.
  - A save that landed is recorded in base.json first, then in index.json, and only then is out/
    cleared. The index is trusted only when it is stamped with the base head (_index_matches). An
    index that is not trusted makes every key with files count as changed, which costs time and
    never loses a change.
  - Keys marked not held are never reported as changed or gone, so a save leaves them alone.
  - While apply.json exists, clear_incoming refuses and save_problems reports the load as
    unfinished. A marker that cannot be read still counts as a load half applied.
  - A pending save's outcome is "unknown" from the moment its plan is written until the base
    head confirms it or a refusal is recorded.
"""

import collections
import hashlib
import json
import os
import re
import shutil
from datetime import timezone

from . import clock, partkeys, store, syncids, syncpack, syncsteps
from . import constants as C
from .errors import EttaError

# --- names ------------------------------------------------------------------------------------

STATE_FORMAT = 1                # the format of the files in .etta-sync/; a reader refuses a higher one

KIND_LINK = "sync-link"
KIND_BASE = "sync-base"
KIND_INDEX = "sync-index"
KIND_STEP = "sync-step"
KIND_APPLY = "sync-apply"

APPLY_FILE = "apply.json"       # there only while a load or a join is being moved into place
APPLY_PATH = syncids.SYNC_DIR + "/" + APPLY_FILE

# How a folder came to hold its base head.
HOW_LOADED = "loaded"           # read from the store and applied to the folder
HOW_SAVED = "saved"             # written to the store by this folder, and confirmed
HOWS = (HOW_LOADED, HOW_SAVED)

# What `sync next` waits for after the step it printed.
WAITS_SAVED = "saved"           # the file a read saved: sync next --saved <file>
WAITS_WROTE = "wrote"           # the outcome of a write: --wrote, --refused or --lost
WAITS_NEXT = "next"             # nothing but `sync next` again (after "say" or "wait")
WAITS_NOTHING = "nothing"       # "ready": nothing more to do
WAITS = (WAITS_SAVED, WAITS_WROTE, WAITS_NEXT, WAITS_NOTHING)
_WAITS_AFTER = {syncsteps.STEP_READ: WAITS_SAVED, syncsteps.STEP_WRITE: WAITS_WROTE,
                syncsteps.STEP_WAIT: WAITS_NEXT, syncsteps.STEP_SAY: WAITS_NEXT,
                syncsteps.STEP_READY: WAITS_NOTHING}

# The outcome of the save in out/plan.json.
OUTCOME_UNKNOWN = "unknown"     # it may or may not have reached the store
OUTCOME_REFUSED = "refused"     # the store refused it, definitely
OUTCOME_CONFIRMED = "confirmed"     # the base head is its head, or names it in a chain
PLAN_ID_FIELD = "plan"          # the fields of out/plan.json this module reads and writes;
PLAN_OUTCOME_FIELD = "outcome"  # the rest belongs to the save

DEVICE_ID_PREFIX = "d"          # a device id is "d" and random lowercase letters and digits ...
DEVICE_ID_RANDOM_CHARS = 9      # ... this many

RECORDS_DIR = "etta-records"    # a chat's working copies: <sandbox working folder>/etta-records/<record id>
NEW_COPY_NAME = "new"           # <sandbox working folder>/etta-records/new: a new learner's copy

PARTIAL_SUFFIX = ".partial"     # a set-aside folder being written (replayaside.py writes "<name>.partial")

_OUT_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_WHOLE_TEXT = re.compile(r"-?\d+")
_ASIDE_NAME = re.compile(r"(\d{8}T\d{6}Z)(?:-(\d+))?")
_HASH_CHUNK = 1 << 20

_UNSET = object()               # "read it from the folder", where None is a meaningful value

_WHAT = {
    syncids.LINK_FILE: "this folder's link to the shared record",
    syncids.BASE_FILE: "the record of what this folder last loaded from or saved to the shared record",
    syncids.INDEX_FILE: "the list of this folder's files as they were at its last load or save",
    syncids.STEP_FILE: "the note of where `sync next` had got to",
    APPLY_FILE: "the note of a load being moved into this folder",
    syncids.PLAN_FILE: "the plan of the last save",
}
_FIX = {
    syncids.LINK_FILE: "Run `sync unlink` first: it keeps any work this device had set aside, clears the damaged "
                       "link, and leaves this folder to be used on its own. To share it again, then run `sync link` "
                       "with the record's link and record id (`sync status` on another device shows both). The "
                       "learner's own files were not changed.",
    syncids.BASE_FILE: "Run `sync next --start`: it reads the shared record again and compares it with this "
                       "folder. The learner's own files were not changed.",
    syncids.INDEX_FILE: "Run `sync next`: the next save compares every file afresh. The learner's own files were "
                        "not changed.",
    syncids.STEP_FILE: "Run `sync next --check`: it starts again from the record's head. The learner's own files "
                       "were not changed.",
    APPLY_FILE: "Run `sync next`: it finishes moving the loaded files into place before anything else.",
    syncids.PLAN_FILE: "Run `sync next --check`: it reads the record's head to learn whether that save landed. "
                       "The learner's own files were not changed.",
}

NOT_LINKED = "E_SYNC_NOT_LINKED"
UNKNOWN_OUTCOME = "E_SYNC_UNKNOWN_OUTCOME"
LOAD_UNFINISHED = "E_SYNC_LOAD_UNFINISHED"


# --- places -------------------------------------------------------------------------------------

def sync_dir(home):
    return os.path.abspath(syncids.sync_path(_checked_home(home)))


def out_dir(home):
    return os.path.join(sync_dir(home), syncids.OUT_DIR)


def out_file(home, name):
    return os.path.join(out_dir(home), _checked_out_name(name))


def plan_file(home):
    return os.path.join(out_dir(home), syncids.PLAN_FILE)


def record_page_file(home):
    return os.path.join(out_dir(home), syncids.RECORD_PAGE_FILE)


def incoming_dir(home):
    return os.path.join(sync_dir(home), syncids.INCOMING_DIR)


def aside_root(home):
    return os.path.join(sync_dir(home), syncids.ASIDE_DIR)


def new_aside_dir(home, now=None):
    """The path for a new set-aside sitting, .etta-sync/aside/<time>, not yet created.

    <time> is the moment in UTC, as 20261221T153000Z (no colons, which some file systems refuse).
    When that name, or its ".partial" form, is already taken, "-2", "-3" and so on is added."""
    stamp = (now or clock.now()).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = aside_root(home)
    number = 1
    while True:
        name = stamp if number == 1 else "%s-%d" % (stamp, number)
        path = os.path.join(root, name)
        if not os.path.lexists(path) and not os.path.lexists(path + PARTIAL_SUFFIX):
            return path
        number += 1


def aside_dirs(home, strict=False):
    """The set-aside sittings in .etta-sync/aside/, oldest first, as absolute paths. A folder still
    being written (its name ends in ".partial") is left out.

    An aside/ that is there but cannot be listed counts as holding no sittings, unless `strict`,
    which raises E_BAD_FILE. That is for a caller about to remove .etta-sync/ (`sync unlink`): a
    sitting it could not see may be the only copy of some work, so it must stop instead."""
    root = aside_root(home)
    try:
        names = os.listdir(root)
    except FileNotFoundError:
        return []
    except OSError as exc:
        if strict:
            raise _aside_unreadable(root, exc)
        return []
    found = [name for name in names if not name.endswith(PARTIAL_SUFFIX)
             and os.path.isdir(os.path.join(root, name)) and not os.path.islink(os.path.join(root, name))]
    return [os.path.join(root, name) for name in sorted(found, key=_aside_order)]


def _aside_unreadable(root, exc):
    return EttaError("E_BAD_FILE",
                     "Cannot read %s, where this device keeps work it set aside: %s." % (root, exc.strerror or exc),
                     "Nothing was removed. Check that the Etta folder is still connected and that this folder "
                     "in it can be read, then run the command again.")


def _aside_order(name):
    """The sort key that puts set-aside sittings oldest first: by the time in the name, then by the
    number added to it. Names of any other shape come after them."""
    match = _ASIDE_NAME.fullmatch(name)
    if match is None:
        return (1, name, 0)
    return (0, match.group(1), int(match.group(2) or 1))


# --- the chat working copies ----------------------------------------------------------------------

def records_root(sandbox):
    """<sandbox working folder>/etta-records: `open --root` on it finds every learner's working copy."""
    if not isinstance(sandbox, str) or not sandbox:
        raise ValueError("a sandbox working folder is a path, not %r" % (sandbox,))
    return os.path.join(os.path.abspath(sandbox), RECORDS_DIR)


def working_copy(sandbox, rec):
    if not syncids.is_record_id(rec):
        raise ValueError("%r is not a record id" % (rec,))
    return os.path.join(records_root(sandbox), rec)


def new_working_copy(sandbox):
    """<sandbox working folder>/etta-records/new: a new learner's copy, made by `init` before the
    record id exists."""
    return os.path.join(records_root(sandbox), NEW_COPY_NAME)


def working_copy_name(home):
    """The record id of a chat working copy, or "new", from its path; None when the folder is not
    directly inside a folder named etta-records with one of those names."""
    if not isinstance(home, str) or not home:
        return None
    path = os.path.abspath(home)
    name = os.path.basename(path)
    if os.path.basename(os.path.dirname(path)) != RECORDS_DIR:
        return None
    if name == NEW_COPY_NAME or syncids.is_record_id(name):
        return name
    return None


# --- reading and writing the files ----------------------------------------------------------------

def _checked_home(home):
    if not isinstance(home, str) or not home:
        raise ValueError("an Etta folder is a path, not %r" % (home,))
    return home


def _checked_out_name(name):
    """`name` when it is a plain file name that can sit in out/ (no folder, no ".tmp" ending);
    anything else raises ValueError."""
    if not isinstance(name, str) or _OUT_NAME.fullmatch(name) is None or name.endswith(".tmp"):
        raise ValueError("a file in out/ has a plain name of letters, digits, '.', '_' and '-', not %r" % (name,))
    return name


def _rel(*names):
    return "/".join((syncids.SYNC_DIR,) + names)


def _envelope(kind):
    return {"app": "Etta", "kind": kind, "format": STATE_FORMAT}


def _write_json(home, rel, obj, pretty=False):
    """Write one sync file atomically, as JSON with sorted keys: one field a line with `pretty`, else compact."""
    if pretty:
        text = json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False) + "\n"
    else:
        text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    store.write_raw(_checked_home(home), rel, text.encode("utf-8"), None)


def _read_json(home, rel):
    """("missing", None), ("damaged", reason) or ("ok", the parsed value)."""
    path = os.path.join(_checked_home(home), *rel.split("/"))
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except FileNotFoundError:
        return "missing", None
    except NotADirectoryError:
        return "missing", None
    except IsADirectoryError:
        return "damaged", "it is a folder, not a file"
    except OSError as exc:
        return "damaged", "it cannot be read (%s)" % exc
    try:
        return "ok", json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "damaged", "it is not readable JSON"


def _bad_file(name, problem):
    return EttaError("E_BAD_FILE", "Cannot use %s (.etta-sync/%s): %s." % (_WHAT[name], name, problem), _FIX[name])


def _newer_state(name, found):
    return EttaError(syncpack.NEWER_FORMAT,
                     "%s (.etta-sync/%s) was written by a newer version of Etta (format %s; this version "
                     "reads format %d), so this device cannot use it."
                     % (_capital(_WHAT[name]), name, found, STATE_FORMAT),
                     "Update the Etta skill on this device, then run the command again. Nothing was changed.")


def _capital(text):
    return text[:1].upper() + text[1:]


def _read_state_file(home, name, kind, rel=None, damaged_as_missing=False):
    """The checked envelope of one sync file, or None when it is missing (or damaged, when
    `damaged_as_missing`). Damage raises E_BAD_FILE; a newer format E_SYNC_NEWER_FORMAT."""
    status, value = _read_json(home, rel or _rel(name))
    if status == "missing":
        return None
    problem = None
    if status == "damaged":
        problem = value
    elif not isinstance(value, dict) or value.get("app") != "Etta" or value.get("kind") != kind:
        problem = "it is not Etta's %s file" % name
    else:
        found = _whole(value.get("format"))
        if found is None or found < 1:
            problem = "it has no format number"
        elif found > STATE_FORMAT:
            raise _newer_state(name, found)
    if problem is not None:
        if damaged_as_missing:
            return None
        raise _bad_file(name, problem)
    return value


def _whole(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and abs(value) <= syncids.LARGEST_EXACT_INTEGER \
            and value == int(value):
        return int(value)
    return None


def _is_text(value, empty=False):
    return isinstance(value, str) and (empty or value != "")


def _now_text(now):
    return clock.iso(now or clock.now())


# --- link.json --------------------------------------------------------------------------------------

def new_device_id(rng=None):
    return DEVICE_ID_PREFIX + syncids.random_text(DEVICE_ID_RANDOM_CHARS, rng)


def make_link(slug, learner, label, now=None, device=None, call_limit=None):
    """A new link.json: {"app", "kind", "format", "slug", "rec", "learner": {"created_at", "name"},
    "device", "label", "linked_at", "call_limit"}.

    The record id is worked out from the learner's created_at, so it always belongs to the learner.
    `device` is a new random id unless given; `label` says what kind of device this is, in words
    (sync.LABELS: "Claude Code session", "chat"); `call_limit` is a per-call limit learned from a
    refusal ({"documents": n, "bytes": n}, either or both), or None."""
    _check_slug(slug)
    created_at, name = _checked_learner(learner)
    if not _is_text(label) or label != label.strip():
        raise ValueError("a device's label is short text, such as \"computer\", not %r" % (label,))
    device = new_device_id() if device is None else device
    if not _is_text(device) or any(ch.isspace() for ch in device):
        raise ValueError("a device id is text without spaces, not %r" % (device,))
    link = _envelope(KIND_LINK)
    link.update({"slug": slug, "rec": syncids.record_id(created_at),
                 "learner": {"created_at": created_at, "name": name},
                 "device": device, "label": label, "linked_at": _now_text(now),
                 "call_limit": _checked_call_limit(call_limit)})
    return link


def _check_slug(slug):
    if not _is_text(slug) or any(ch.isspace() for ch in slug):
        raise ValueError("an artifact is named by its slug, not %r" % (slug,))


def _checked_learner(learner):
    if not isinstance(learner, dict):
        raise ValueError("a learner is {\"created_at\", \"name\"}, not %r" % (learner,))
    created_at = learner.get("created_at")
    if not _is_text(created_at):
        raise ValueError("a learner's created_at is the state's text, not %r" % (created_at,))
    name = learner.get("name")
    if name is None:
        name = ""
    if not isinstance(name, str):
        raise ValueError("a learner's name is text, not %r" % (name,))
    return created_at, name


def _checked_call_limit(limit):
    if limit is None:
        return None
    if not isinstance(limit, dict) or not limit:
        raise ValueError("a learned call limit is {\"documents\": n, \"bytes\": n}, not %r" % (limit,))
    out = {}
    for name, value in limit.items():
        if name not in (syncsteps.LIMIT_DOCUMENTS, syncsteps.LIMIT_BYTES):
            raise ValueError("a learned call limit names documents and bytes, not %r" % (name,))
        whole = _whole(value)
        if whole is None or whole < 1:
            raise ValueError("a learned call limit is a whole number from 1, not %r" % (value,))
        out[name] = whole
    return out


def _link_problem(link):
    if not _is_text(link.get("slug")) or any(ch.isspace() for ch in link["slug"]):
        return "it names no artifact"
    learner = link.get("learner")
    if not isinstance(learner, dict) or not _is_text(learner.get("created_at")) \
            or not _is_text(learner.get("name"), empty=True):
        return "it does not name its learner"
    if not syncids.is_record_id(link.get("rec")):
        return "its record id is missing or not a record id"
    if syncids.record_id(learner["created_at"]) != link["rec"]:
        return "its record id does not belong to its learner"
    if not _is_text(link.get("device")) or not _is_text(link.get("label")):
        return "it does not name this device"
    if not _is_text(link.get("linked_at")):
        return "it does not say when the folder was linked"
    try:
        link["call_limit"] = _checked_call_limit(link.get("call_limit"))
    except ValueError:
        return "its learned call limit is not whole numbers from 1"
    return None


def read_link(home):
    """This folder's link.json, checked, or None when the folder is not linked. A damaged file
    raises E_BAD_FILE, one written by a newer Etta E_SYNC_NEWER_FORMAT. Fields this version
    does not know are kept."""
    link = _read_state_file(home, syncids.LINK_FILE, KIND_LINK)
    if link is None:
        return None
    problem = _link_problem(link)
    if problem:
        raise _bad_file(syncids.LINK_FILE, problem)
    return link


def require_link(home):
    """read_link, but a folder that is not linked raises E_SYNC_NOT_LINKED."""
    link = read_link(home)
    if link is None:
        raise not_linked(home)
    return link


def not_linked(home):
    return EttaError(NOT_LINKED, "The Etta folder %s is not linked to a shared record." % home,
                     "Nothing needs saving: this folder keeps the record on its own. To keep it in the "
                     "learner's Claude account as well, create or find the shared record and run `sync link`, "
                     "as references/sync-moves.md says. Nothing was changed.")


def write_link(home, link, state=None, replace=False):
    """Write link.json, linking this folder. Returns the link as written.

    The folder must be an Etta home (E_NO_HOME otherwise). When `state` is given, its created_at
    must be the link's learner's (E_SYNC_WRONG_RECORD otherwise). A folder already linked to a
    different record is refused with E_SYNC_WRONG_RECORD unless `replace`."""
    if not isinstance(link, dict):
        raise ValueError("a link is the dict make_link returns, not %r" % (link,))
    link = dict(link)
    if link.get("app") != "Etta" or link.get("kind") != KIND_LINK or link.get("format") != STATE_FORMAT:
        raise ValueError("a link is the dict make_link returns")
    problem = _link_problem(link)
    if problem:
        raise ValueError("this link cannot be written: %s" % problem)
    if not store.is_home(home):
        raise EttaError("E_NO_HOME", "There is no Etta home at %s to link." % home,
                        "Link the learner's Etta folder (the one `open` finds), or `init` one first. "
                        "Nothing was changed.")
    if state is not None:
        found = _state_created_at(home, state)
        if found != link["learner"]["created_at"]:
            raise _folder_of_another_learner(found, link["learner"]["created_at"])
    if not replace:
        current = read_link(home)
        if current is not None and current["rec"] != link["rec"]:
            raise EttaError(syncpack.WRONG_RECORD,
                            "This folder is already linked to another shared record (record %s, for the "
                            "learner who started on %s)." % (current["rec"], current["learner"]["created_at"]),
                            "Stop and check which learner this folder belongs to. To link it elsewhere, run "
                            "`sync unlink` first. Nothing was changed.")
    _write_json(home, syncids.LINK_PATH, link, pretty=True)
    return link


def update_link(home, changes):
    """Change fields of link.json other than its identity (slug, record id, learner and device stay
    as they are). `changes` maps field names to new values; a value of None removes a field this
    module does not know. Returns the link as written."""
    if not isinstance(changes, dict):
        raise ValueError("changes to a link are a dict, not %r" % (changes,))
    fixed = [name for name in changes if name in ("app", "kind", "format", "slug", "rec", "learner", "device",
                                                  "linked_at")]
    if fixed:
        raise ValueError("a link's %s cannot be changed; link the folder again instead" % ", ".join(sorted(fixed)))
    link = require_link(home)
    for name, value in changes.items():
        if name == "label":
            if not _is_text(value) or value != value.strip():
                raise ValueError("a device's label is short text, not %r" % (value,))
            link[name] = value
        elif name == "call_limit":
            link[name] = _checked_call_limit(value)
        elif value is None:
            link.pop(name, None)
        else:
            link[name] = value
    _write_json(home, syncids.LINK_PATH, link, pretty=True)
    return link


def set_call_limit(home, limit):
    """Keep a per-call limit learned from a refusal (as syncsteps.learn_limit gives it), or None to
    forget it. Returns the link as written."""
    return update_link(home, {"call_limit": limit})


TOLD_LEFT_OUT = "told_left_out"     # link.json: the files kept on this device only the learner was told of


def left_out_to_tell(home, left_out, mark=True):
    """The files kept on this device only that the learner has not been told about yet: the tutor tells
    them once. `left_out` is scan's "left_out" with its "name_left". With `mark`, link.json remembers
    them as told, and forgets files no longer kept back, so a file kept back again later is told
    again. Returns the entries to tell, in the order given."""
    if not isinstance(left_out, list) or not all(isinstance(item, dict) and _is_text(item.get("path"))
                                                 for item in left_out):
        raise ValueError("the files kept on this device only are scan's \"left_out\" list")
    link = require_link(home)
    told = link.get(TOLD_LEFT_OUT)
    told = set(told) if isinstance(told, list) and all(isinstance(path, str) for path in told) else set()
    news = [item for item in left_out if item["path"] not in told]
    now_kept = sorted(set(item["path"] for item in left_out))
    if mark and now_kept != sorted(told):
        update_link(home, {TOLD_LEFT_OUT: now_kept or None})
    return news


# --- base.json ---------------------------------------------------------------------------------------

def read_base(home, damaged_as_missing=False):
    """This folder's base.json, checked, or None when there is none (the folder has not yet loaded or
    saved a head). Returns {"app", "kind", "format", "rec",
      "head":     the head this folder holds, checked,
      "version":  the head document's version in the store,
      "how", "at": how the folder came to hold it (HOWS), and when,
      "chain":    the heads this folder last loaded or saved, newest first,
      "not_held": the keys whose part failed its check on load, so that they are not held here}.

    A damaged file raises E_BAD_FILE, unless `damaged_as_missing`; a head that is no longer sound
    counts as damage. One written by a newer Etta raises E_SYNC_NEWER_FORMAT."""
    base = _read_state_file(home, syncids.BASE_FILE, KIND_BASE, damaged_as_missing=damaged_as_missing)
    if base is None:
        return None
    problem = _base_problem(base)
    if problem:
        if damaged_as_missing:
            return None
        raise _bad_file(syncids.BASE_FILE, problem)
    return base


def _base_problem(base):
    """What is wrong with a base.json, in words, or None. As it checks, it replaces the head, the version
    and the list of keys not held in `base` with their checked forms. A head in a newer format raises
    E_SYNC_NEWER_FORMAT."""
    if not syncids.is_record_id(base.get("rec")):
        return "its record id is missing or not a record id"
    try:
        base["head"] = syncpack.read_head(base.get("head"), rec=base["rec"])
    except EttaError as exc:
        if exc.code == syncpack.NEWER_FORMAT:
            raise
        return "the head it holds is not sound (%s)" % exc.message
    version = _whole(base.get("version"))
    if version is None or version < 1:
        return "the head's version is not a whole number from 1"
    base["version"] = version
    if base.get("how") not in HOWS or not _is_text(base.get("at")):
        return "it does not say how and when the folder came to hold its head"
    chain = base.get("chain")
    if not isinstance(chain, list):
        return "its chain of confirmed heads is not a list"
    for entry in chain:
        if not isinstance(entry, dict) or _whole(entry.get("gen")) is None or not _is_text(entry.get("plan")) \
                or _whole(entry.get("version")) is None or entry.get("how") not in HOWS:
            return "an entry of its chain of confirmed heads is not a generation, plan, version and how"
    keys = base.get(syncids.BASE_NOT_HELD, [])
    if not isinstance(keys, list) or not all(partkeys.is_key(key) for key in keys):
        return "its list of parts not held here is not a list of part keys"
    base[syncids.BASE_NOT_HELD] = sorted(set(keys))
    return None


def write_base(home, head, version, how, now=None, not_held=None):
    """Record the head this folder now holds: just loaded and applied (HOW_LOADED), or saved by this
    folder and confirmed (HOW_SAVED). Returns the base as written. Write it before index.json.

    `head` must pass check_head for this folder's link. `not_held` lists the keys whose part failed
    its check on this load; None keeps the keys already marked that the new head still names. The
    core is never marked: a failed core falls back to a kept core instead."""
    link = require_link(home)
    checked = check_head(head, link["rec"], link["learner"]["created_at"])
    version = _whole(version)
    if version is None or version < 1:
        raise ValueError("a head's version in the store is a whole number from 1")
    if how not in HOWS:
        raise ValueError("a base head was %s, not %r" % (" or ".join(HOWS), how))
    previous = read_base(home, damaged_as_missing=True)
    if previous is not None and previous["rec"] != link["rec"]:
        previous = None
    if not_held is None:
        keys = [key for key in (previous or {}).get(syncids.BASE_NOT_HELD, []) if key in checked["parts"]]
    else:
        keys = _checked_not_held(not_held, checked)
    at = _now_text(now)
    entry = {"gen": checked["gen"], "plan": checked["plan"], "version": version, "how": how, "at": at}
    chain = list((previous or {}).get("chain", []))
    if chain and chain[0].get("gen") == entry["gen"] and chain[0].get("plan") == entry["plan"]:
        chain = chain[1:]
    base = _envelope(KIND_BASE)
    base.update({"rec": link["rec"], "head": checked, "version": version, "how": how, "at": at,
                 "chain": ([entry] + chain)[:C.HEAD_CHAIN_LENGTH], syncids.BASE_NOT_HELD: keys})
    _write_json(home, syncids.BASE_PATH, base)
    return base


def _checked_not_held(keys, head):
    if isinstance(keys, str) or not isinstance(keys, (list, tuple, set, frozenset)):
        raise ValueError("the keys not held are a list of part keys, not %r" % (keys,))
    out = sorted(set(keys))
    for key in out:
        if key == partkeys.CORE:
            raise ValueError("the core is never marked not held: a failed core falls back to a kept core")
        if key not in head["parts"]:
            raise ValueError("%r cannot be marked not held: the head has no such part" % (key,))
    return out


def set_not_held(home, keys):
    """Mark exactly these keys as not held here, keeping the rest of base.json as it is. An empty list
    clears the mark, as after `sync verify` repairs a part. Returns the base as written."""
    base = read_base(home)
    if base is None:
        raise ValueError("a folder that holds no head has no parts to mark")
    base[syncids.BASE_NOT_HELD] = _checked_not_held(keys, base["head"])
    _write_json(home, syncids.BASE_PATH, base)
    return base


# --- index.json ------------------------------------------------------------------------------------------

def read_index(home, damaged_as_missing=False):
    """This folder's index.json, or None when there is none. Returns {"app", "kind", "format", "rec",
    "gen", "plan", "files": {path: {"size", "mtime_ns" (text), "sha256"}}}. Entries for paths no
    longer carried are dropped. A damaged file raises E_BAD_FILE unless `damaged_as_missing`."""
    index = _read_state_file(home, syncids.INDEX_FILE, KIND_INDEX, damaged_as_missing=damaged_as_missing)
    if index is None:
        return None
    problem = _index_problem(index)
    if problem:
        if damaged_as_missing:
            return None
        raise _bad_file(syncids.INDEX_FILE, problem)
    return index


def _index_problem(index):
    """What is wrong with an index.json, in words, or None. As it checks, it puts the whole-number
    generation and the cleaned entries back into `index`, leaving out paths no longer carried."""
    if not syncids.is_record_id(index.get("rec")) or _whole(index.get("gen")) is None \
            or not _is_text(index.get("plan")):
        return "it does not name the head it describes"
    index["gen"] = _whole(index["gen"])
    files = index.get("files")
    if not isinstance(files, dict):
        return "its files are not a JSON object"
    kept = {}
    for path, entry in files.items():
        clean = _checked_entry(path, entry)
        if clean is None:
            return "its entry for %r is not a size, a modification time and a SHA-256" % (path,)
        if partkeys.part_key(path) is not None:
            kept[path] = clean
    index["files"] = kept
    return None


def _checked_entry(path, entry):
    if not isinstance(path, str) or not isinstance(entry, dict):
        return None
    size = _whole(entry.get("size"))
    mtime = _mtime_text(entry.get("mtime_ns"))
    sha = entry.get("sha256")
    if size is None or size < 0 or mtime is None or not isinstance(sha, str) or _SHA256.fullmatch(sha) is None:
        return None
    return {"size": size, "mtime_ns": mtime, "sha256": sha}


def _mtime_text(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and _WHOLE_TEXT.fullmatch(value):
        return str(int(value))
    return None


def update_index(home, files_by_key, gone=(), whole=False):
    """Record the carried files as they now are at the base, after a save was confirmed or a load
    applied. Returns the index as written.

    `files_by_key` maps each key that was saved or loaded to its files, each {"path", "size",
    "mtime_ns", "sha256"}: for a save, exactly the stream index the pack wrote (stream["index"]), so
    a file changed after it was packed still counts as changed; for a load, the files as written.
    They replace every entry of that key. Keys in `gone` lose their entries. With `whole`, the
    index holds exactly the files given.

    base.json must already hold the head the files belong to, since the index is stamped with it. A
    crash between the two writes then leaves an index that describes an older base, which the next
    scan does not trust, so nothing is missed."""
    base = read_base(home)
    if base is None:
        raise ValueError("write base.json before index.json: the index describes the files at the base head")
    if not isinstance(files_by_key, dict):
        raise ValueError("the files of each key are a dict of key to files, not %r" % (files_by_key,))
    current = {}
    if not whole:
        index = read_index(home, damaged_as_missing=True)
        if index is not None and index["rec"] == base["rec"]:
            current = index["files"]
    drop = set(gone) | set(files_by_key)
    for key in drop:
        if not partkeys.is_key(key) or key == partkeys.LOOSE:
            raise ValueError("%r is not a key whose files this folder holds" % (key,))
    files = {path: entry for path, entry in current.items() if partkeys.part_key(path) not in drop}
    for key in sorted(files_by_key):
        if key in gone:
            raise ValueError("%r is both written and gone" % (key,))
        for item in files_by_key[key]:
            path = item.get("path") if isinstance(item, dict) else None
            clean = _checked_entry(path, item)
            if clean is None:
                raise ValueError("an index entry is {\"path\", \"size\", \"mtime_ns\", \"sha256\"}, not %r" % (item,))
            if partkeys.part_key(path) != key:
                raise ValueError("%r is not a file of the part %s" % (path, key))
            files[path] = clean
    index = _envelope(KIND_INDEX)
    index.update({"rec": base["rec"], "gen": base["head"]["gen"], "plan": base["head"]["plan"], "files": files})
    _write_json(home, syncids.INDEX_PATH, index)
    return index


# --- the folder scan --------------------------------------------------------------------------------------

def scan(home, base=_UNSET, index=_UNSET):
    """Compare the folder's carried files with index.json, hashing only the files whose size or
    modification time differ from it.

    `base` and `index` are read from the folder unless given (None for none); a damaged
    base.json or index.json counts as missing here. Returns {
      "parts":    {key: [{"path", "size", "mtime_ns" (text), "sha256"}]}: every carried file,
                  grouped by part key, keys sorted and files in path order;
      "changed":  keys to pack again: keys with files now whose files differ from the base
                  (added, changed, touched or removed), or that the base head lacks;
      "gone":     keys the base head names whose files are all gone (to drop from the head);
      "files":    {"new", "changed", "touched", "removed"}: the paths behind "changed". "touched"
                  means only the modification time differs; the record keeps times exactly, so
                  it still counts;
      "trusted":  whether the index describes the base head. When it does not ("why_not" says
                  why, in words), every key with files counts as changed: a save then packs them
                  all, and the pack leaves out those whose stream matches the base head's part;
      "not_held": keys base.json marks as not held; never in "changed" or "gone";
      "held_back": the keys not held whose files here differ from this folder's last load or
                  save: work no save carries, which `sync status` reports. Told only with a
                  trusted index;
      "left_out": files kept on this device only (partkeys.carried_files' "left_out");
      "name_left": [{"path", "reason"}]: files and folders left on this device because their
                  name cannot be carried (a backslash, or not valid UTF-8 text);
      "unsaved":  whether there is anything to save ("changed" or "gone" is not empty);
      "hashed", "hashed_bytes": how many files, and bytes, were hashed.
    }
    A file that cannot be read raises E_BAD_FILE. A head holding the reserved "loose" part makes
    every key count as changed and "loose" gone, so the folder that applied it folds it in at its
    next save."""
    home = _checked_home(home)
    if base is _UNSET:
        base = read_base(home, damaged_as_missing=True)
    if index is _UNSET:
        index = read_index(home, damaged_as_missing=True)
    walk = partkeys.carried_files(home)
    head_parts = set(base["head"]["parts"]) if base else set()
    not_held = set(base.get(syncids.BASE_NOT_HELD, [])) if base else set()
    trusted, why_not = _index_matches(index, base)
    # Any index tells true sizes, times and hashes of files as they once were, so it can spare
    # hashing a file whose size and time still match; only a trusted one tells what changed.
    known = index["files"] if index else {}
    baseline = known if trusted else None
    seen = _scan_files(home, walk["parts"], known, baseline)
    parts, status = seen.parts, seen.status
    if baseline is None:
        changed = set(parts)
    else:
        changed = set(partkeys.part_key(path) for name in status for path in status[name])
        changed |= set(parts) - head_parts
    held_back = sorted(key for key in changed if key in parts and key in not_held) if baseline is not None else []
    changed = sorted(key for key in changed if key in parts and key not in not_held)
    gone = sorted(key for key in head_parts if key not in parts and key not in not_held)
    return {"parts": parts, "changed": changed, "gone": gone, "files": status, "trusted": trusted,
            "why_not": why_not, "not_held": sorted(not_held), "held_back": held_back, "left_out": walk["left_out"],
            "name_left": [item for item in walk["not_carried"]
                          if item["reason"] == partkeys.REASON_NAME_NOT_CARRIED],
            "unsaved": bool(changed or gone), "hashed": seen.hashed, "hashed_bytes": seen.hashed_bytes}


# What one pass over the folder's carried files found (_scan_files).
_Seen = collections.namedtuple("_Seen", (
    "parts",            # {key: [{"path", "size", "mtime_ns", "sha256"}]}, as scan returns it
    "status",           # {"new", "changed", "touched", "removed"}: paths that differ from the baseline
    "hashed",           # how many files had to be hashed
    "hashed_bytes",     # and how many bytes that was
))


def _scan_files(home, walked, known, baseline):
    """Read every carried file of the folder once (`walked` is the walk's {key: entries}). `known` is
    any index's {path: entry}: a file whose size and modification time still match its entry is not
    hashed again. `baseline` is the same dict when the index is trusted, and None otherwise: only
    then is each file told apart as new, changed, touched or removed."""
    parts, present = {}, {}
    status = {"new": [], "changed": [], "touched": [], "removed": []}
    hashed = hashed_bytes = 0
    for key, entries in walked.items():
        for entry in entries:
            path, size, mtime = entry["path"], entry["size"], str(entry["mtime_ns"])
            before = known.get(path)
            if before is not None and before["size"] == size and before["mtime_ns"] == mtime:
                sha = before["sha256"]
            else:
                sha = _file_sha256(home, path)
                if sha is None:
                    continue            # removed while the folder was being read: it is not there
                hashed += 1
                hashed_bytes += size
            parts.setdefault(key, []).append({"path": path, "size": size, "mtime_ns": mtime, "sha256": sha})
            present[path] = key
            if baseline is not None:
                difference = _difference(baseline.get(path), sha, mtime)
                if difference is not None:
                    status[difference].append(path)
    if baseline is not None:
        status["removed"] = sorted(path for path in baseline if path not in present)
    for name in ("new", "changed", "touched"):
        status[name].sort()
    return _Seen(parts=parts, status=status, hashed=hashed, hashed_bytes=hashed_bytes)


def _difference(was, sha, mtime):
    if was is None:
        return "new"
    if was["sha256"] != sha:
        return "changed"
    if was["mtime_ns"] != mtime:
        return "touched"
    return None


def _index_matches(index, base):
    """(True, None) when the index describes the base head, else (False, why, in words)."""
    if base is None:
        return False, "this folder has not yet saved to or loaded from the shared record"
    if base["head"]["parts"].get(partkeys.LOOSE) is not None:
        return False, "the record holds a part of files saved from a partial copy, which this save folds in"
    if index is None:
        return False, "there is no readable list of this folder's files at its last load or save"
    if index["rec"] != base["rec"] or index["gen"] != base["head"]["gen"] or index["plan"] != base["head"]["plan"]:
        return False, "the list of this folder's files describes an earlier load or save"
    return True, None


def _file_sha256(home, relpath):
    digest = hashlib.sha256()
    try:
        with open(os.path.join(home, *relpath.split("/")), "rb") as handle:
            while True:
                chunk = handle.read(_HASH_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise EttaError("E_BAD_FILE", "Cannot read %s: %s." % (relpath, exc),
                        "Make it readable, or move it out of the Etta folder, then run the command again.")
    return digest.hexdigest()


# --- step.json ---------------------------------------------------------------------------------------------

def write_step(home, printed, surface=None, began=None, data=None, waits_for=None, now=None):
    """Record the step `sync next` just printed. Returns step.json as written: {"app", "kind",
    "format", "printed", "waits_for", "surface", "began", "at", "data"}.

    `printed` is the step. `waits_for` (one of WAITS) is worked out from it unless given. `surface`
    is "code" or "chat" (or None when not yet known); `began` is when this sitting began (ISO time
    text); `data` is anything else the steps keep, as JSON (sync.JOB). step.json may be written in
    a folder that is not linked yet (a new working copy, say)."""
    if not isinstance(printed, dict) or printed.get("step") not in _WAITS_AFTER:
        raise ValueError("a printed step is a dict whose step is one of %s, not %r"
                         % (", ".join(sorted(_WAITS_AFTER)), printed))
    waits_for = _WAITS_AFTER[printed["step"]] if waits_for is None else waits_for
    if waits_for not in WAITS:
        raise ValueError("a step waits for one of %s, not %r" % (", ".join(WAITS), waits_for))
    if surface is not None and surface not in syncsteps.SURFACES:
        raise ValueError("a surface is one of %s, not %r" % (", ".join(syncsteps.SURFACES), surface))
    if began is not None and not _is_text(began):
        raise ValueError("when a sitting began is ISO time text, not %r" % (began,))
    if data is not None and not isinstance(data, dict):
        raise ValueError("what the steps keep is a dict, not %r" % (data,))
    step = _envelope(KIND_STEP)
    step.update({"printed": printed, "waits_for": waits_for, "surface": surface, "began": began,
                 "at": _now_text(now), "data": data or {}})
    _write_json(home, syncids.STEP_PATH, step, pretty=True)
    return step


def read_step(home, damaged_as_missing=False):
    step = _read_state_file(home, syncids.STEP_FILE, KIND_STEP, damaged_as_missing=damaged_as_missing)
    if step is None:
        return None
    printed = step.get("printed")
    problem = None
    if not isinstance(printed, dict) or printed.get("step") not in _WAITS_AFTER:
        problem = "it does not hold the step last printed"
    elif step.get("waits_for") not in WAITS:
        problem = "it does not say what `sync next` waits for"
    elif step.get("surface") is not None and step.get("surface") not in syncsteps.SURFACES:
        problem = "it names a surface Etta does not know"
    elif not isinstance(step.get("data", {}), dict):
        problem = "what the steps keep is not a JSON object"
    if problem:
        if damaged_as_missing:
            return None
        raise _bad_file(syncids.STEP_FILE, problem)
    step.setdefault("data", {})
    return step


def clear_step(home):
    return store.remove_raw(_checked_home(home), syncids.STEP_PATH)


# --- out/: the pending save ---------------------------------------------------------------------------------

def write_out_file(home, name, content):
    """Write one document of the pending save into out/, atomically. `content` is text or bytes.
    Returns the file's absolute path, which a write step names as from_file."""
    _checked_out_name(name)
    if name == syncids.PLAN_FILE:
        raise ValueError("out/plan.json is written with write_plan")
    if isinstance(content, str):
        content = content.encode("utf-8")
    if not isinstance(content, (bytes, bytearray)):
        raise ValueError("a document is text or bytes, not %r" % (type(content).__name__,))
    store.write_raw(_checked_home(home), _rel(syncids.OUT_DIR, name), bytes(content), None)
    return out_file(home, name)


def write_plan(home, plan):
    """Write out/plan.json, the plan of the save about to be printed. `plan` is a JSON object whose
    "plan" is the plan id. Its "outcome" is set to "unknown": from the moment its write step can be
    printed, nobody knows whether the write was made until the store's head says so. Returns the
    plan as written."""
    if not isinstance(plan, dict) or not _is_text(plan.get(PLAN_ID_FIELD)):
        raise ValueError("a plan is a dict whose \"plan\" is the plan id, not %r" % (plan,))
    plan = dict(plan)
    plan[PLAN_OUTCOME_FIELD] = OUTCOME_UNKNOWN
    _write_json(_checked_home(home), syncids.PLAN_PATH, plan)
    return plan


def read_plan(home, damaged_as_missing=False):
    status, value = _read_json(home, syncids.PLAN_PATH)
    if status == "missing":
        return None
    problem = value if status == "damaged" else None
    if problem is None and (not isinstance(value, dict) or not _is_text(value.get(PLAN_ID_FIELD))):
        problem = "it does not name its plan"
    if problem is None and value.get(PLAN_OUTCOME_FIELD, OUTCOME_UNKNOWN) not in (OUTCOME_UNKNOWN, OUTCOME_REFUSED):
        problem = "it does not say whether the save was refused"
    if problem is not None:
        if damaged_as_missing:
            return None
        raise _bad_file(syncids.PLAN_FILE, problem)
    return value


def mark_plan_refused(home, reason, now=None):
    """Record that the store definitely refused the pending save: its outcome is known, so a new plan
    may be made. The plan's documents stay in out/ until the next plan replaces them or clear_out
    removes them, so its slots can be dropped from the head's "free" list. Returns the plan as
    written."""
    plan = read_plan(home)
    if plan is None:
        raise ValueError("there is no pending save to mark")
    if not _is_text(reason):
        raise ValueError("why the save was refused is text, such as the first line of the error")
    plan[PLAN_OUTCOME_FIELD] = OUTCOME_REFUSED
    plan["refused_at"] = _now_text(now)
    plan["refused_because"] = reason
    _write_json(home, syncids.PLAN_PATH, plan)
    return plan


def plan_outcome(home, base=_UNSET):
    """The outcome of the save in out/: None when there is none; "confirmed" when the base head is its
    head or names its plan in either chain (the store's last heads, or this folder's own);
    "refused" when mark_plan_refused recorded a refusal; otherwise "unknown", which includes a
    plan.json that cannot be read."""
    plan = read_plan(home, damaged_as_missing=True)
    if plan is None:
        return OUTCOME_UNKNOWN if os.path.lexists(plan_file(home)) else None
    if base is _UNSET:
        base = read_base(home, damaged_as_missing=True)
    if base is not None:
        landed = {base["head"]["plan"]}
        landed.update(entry.get("plan") for entry in base["head"]["chain"])
        landed.update(entry.get("plan") for entry in base["chain"])
        if plan[PLAN_ID_FIELD] in landed:
            return OUTCOME_CONFIRMED
    return plan.get(PLAN_OUTCOME_FIELD, OUTCOME_UNKNOWN)


def clear_out(home, keep_page=True):
    """Remove the pending save's files from out/. The save must be settled first: its head recorded in
    base.json and index.json, its refusal recorded, or, when plan.json cannot be read, the store's
    head read again. The record page `sync page` wrote is kept unless `keep_page` is False. Returns
    the relative paths removed."""
    removed = []
    root = out_dir(home)
    _check_not_a_link(home, root)
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise _removal_failed(exc)
    for name in names:
        if keep_page and name == syncids.RECORD_PAGE_FILE:
            continue
        path = os.path.join(root, name)
        rel = _rel(syncids.OUT_DIR, name)
        if os.path.isdir(path) and not os.path.islink(path):
            _remove_tree(home, path)
            removed.append(rel + "/")
        else:
            try:
                os.remove(path)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise _removal_failed(exc)
            removed.append(rel)
    return removed


# --- incoming/ and the half-applied load --------------------------------------------------------------------

def begin_apply(home, details, now=None):
    """Mark the start of moving a checked load from incoming/ into the folder. Until end_apply, the load
    is half applied: saves are refused (E_SYNC_LOAD_UNFINISHED) and `sync next` finishes the move
    before anything else. `details` is what finishing needs, as JSON: a load keeps the name of its
    moves.json and the record id, generation, plan and version of the head it applies; a join keeps
    its job under "join". Returns the marker as written."""
    if not isinstance(details, dict):
        raise ValueError("what finishing a load needs is a dict, not %r" % (details,))
    marker = _envelope(KIND_APPLY)
    marker.update({"started_at": _now_text(now), "details": details})
    _write_json(_checked_home(home), APPLY_PATH, marker)
    return marker


def apply_pending(home):
    """The marker of a half-applied load ({"started_at", "details"}), or None when no load is being
    moved into place. A marker that cannot be read still means a load was half applied: it
    comes back as {"started_at": None, "details": None, "damaged": <why>}."""
    status, value = _read_json(home, APPLY_PATH)
    if status == "missing":
        return None
    if status == "ok" and isinstance(value, dict) and value.get("kind") == KIND_APPLY \
            and isinstance(value.get("details"), dict):
        found = _whole(value.get("format"))
        if found is not None and found > STATE_FORMAT:
            raise _newer_state(APPLY_FILE, found)
        return value
    return {"started_at": None, "details": None,
            "damaged": value if status == "damaged" else "it is not Etta's %s file" % APPLY_FILE}


def end_apply(home):
    """Remove the marker. Only once the load is wholly in place (its files moved, base.json and
    index.json written), or when it is given up: nothing was moved, or what finishing it needs is gone."""
    return store.remove_raw(_checked_home(home), APPLY_PATH)


def clear_incoming(home):
    """Remove incoming/ and everything in it. Refused while a load is half applied, since finishing
    it needs those files. Returns True when there was something to remove."""
    pending = apply_pending(home)
    if pending is not None:
        raise load_unfinished(pending)
    path = incoming_dir(home)
    if not os.path.lexists(path):
        return False
    _remove_tree(home, path)
    return True


def remove_sync_state(home):
    """Remove the whole .etta-sync/ folder, as `sync unlink` does, leaving the learner's own files as
    they are. Set-aside sittings go with it: decide about those first. Returns True when there was
    something to remove."""
    path = sync_dir(home)
    if not os.path.lexists(path):
        return False
    if os.path.islink(path):
        try:
            os.remove(path)
        except OSError as exc:
            raise _removal_failed(exc)
        return True
    _remove_tree(home, path)
    return True


def _check_not_a_link(home, path):
    """Refuse to work through a link: .etta-sync/ and the folder at `path` must be ordinary folders
    inside the Etta folder."""
    sync = sync_dir(home)
    real_home, real_sync = os.path.realpath(home), os.path.realpath(sync)
    if os.path.islink(sync) or os.path.commonpath([real_home, real_sync]) != real_home or real_sync == real_home:
        raise _escapes(home)
    if os.path.islink(path) or (os.path.lexists(path)
                                and os.path.commonpath([real_sync, os.path.realpath(path)]) != real_sync):
        raise _escapes(home)


def _removal_failed(exc):
    return EttaError("E_WRITE_FAILED", "Could not remove a file of this folder's sync state: %s" % exc,
                     "Check the folder is still connected and writable, then run `sync next` again. None of "
                     "the learner's work was lost.")


def _escapes(home):
    return EttaError("E_BAD_PATH", "The sync folder of %s leads outside the Etta folder through a link." % home,
                     "Replace the .etta-sync link with an ordinary folder, or run `sync unlink`. Nothing was "
                     "changed.")


def _remove_tree(home, path):
    """Remove a folder inside .etta-sync/ (or .etta-sync/ itself) and everything in it, never following
    a link out of it."""
    real_home = os.path.realpath(home)
    real = os.path.realpath(path)
    if os.path.islink(path) or os.path.commonpath([real_home, real]) != real_home or real == real_home:
        raise _escapes(home)
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise _removal_failed(exc)


# --- the checks before a save and a load ----------------------------------------------------------

def check_head(head_data, rec, created_at, path=None):
    """Check a head read from the store against the record this folder belongs to, and return it as
    syncpack.read_head does (whole doubles made integers). Writes nothing.

    - A head of another record, or of another learner, raises E_SYNC_WRONG_RECORD.
    - A head in a format this engine does not read raises E_SYNC_NEWER_FORMAT, unless it plainly
      names another record or learner, which is said first: updating would not help.
    - A head whose learner data was last saved in a data format older than this engine reads raises
      E_OLDER_SCHEMA. The head names that format itself, so a load or a join stops here, before any
      part of the record is read into the folder.
    - Any other fault raises E_SYNC_DAMAGED (syncpack.Damaged).
    `path`, when given, is where the head was read from; it must be this record's head."""
    if not syncids.is_record_id(rec):
        raise ValueError("%r is not a record id" % (rec,))
    if not _is_text(created_at):
        raise ValueError("a learner's created_at is the state's text, not %r" % (created_at,))
    if path is not None and path != syncids.head_path(rec):
        raise syncpack.wrong_record("the head was read from %s, and this folder's record is %s"
                                    % (path, syncids.head_path(rec)))
    if isinstance(head_data, dict):
        found = _whole(head_data.get("etta"))
        if found is not None and found > C.SYNC_FORMAT:
            named = head_data.get("rec")
            if isinstance(named, str) and named != rec:
                raise syncpack.wrong_record("the record's id is %s, and this folder is linked to %s" % (named, rec))
            learner = head_data.get("learner")
            named = learner.get("created_at") if isinstance(learner, dict) else None
            if isinstance(named, str) and named != created_at:
                raise syncpack.wrong_record("the record's learner started on %s, and this folder's learner on %s"
                                            % (named, created_at))
    head = syncpack.read_head(head_data, rec=rec, created_at=created_at)
    older = syncpack.older_data(head)
    if older is not None:
        raise syncpack.older_record(older)
    return head


def check_before_load(home, head_data, path=None):
    """check_head for a linked folder, against its link.json; made before every load. A folder that is
    not linked raises E_SYNC_NOT_LINKED: a folder being joined to a record, or a new working copy, is
    checked with check_head against the record and learner chosen."""
    link = require_link(home)
    return check_head(head_data, link["rec"], link["learner"]["created_at"], path=path)


def save_problems(home, state=None, paths=()):
    """What stops a save from this folder now, as EttaErrors in the order to deal with them; an empty
    list when a save may go ahead:

      - the folder is linked (E_SYNC_NOT_LINKED), and its sync files can be read;
      - the record ids of link.json and the base head agree (and so their learners do);
      - every store path in `paths` (the documents the save will write) belongs to that record;
      - the learner's created_at in the state matches the link's (`state` as store.load
        returns it; read from the folder when not given);
      - no load is half applied (E_SYNC_LOAD_UNFINISHED: `sync next` finishes it first);
      - no earlier save has an unknown outcome (E_SYNC_UNKNOWN_OUTCOME: `sync next --check`).
    A mismatch of records or learners is E_SYNC_WRONG_RECORD. Nothing is written."""
    problems = []
    try:
        link = require_link(home)
    except EttaError as exc:
        return [exc]
    try:
        base = read_base(home)
    except EttaError as exc:
        problems.append(exc)
        base = None
    rec, created_at = link["rec"], link["learner"]["created_at"]
    if base is not None and (base["rec"] != rec or base["head"]["rec"] != rec):
        problems.append(_state_disagrees("its link names the shared record %s, but the record it last loaded "
                                         "or saved is %s" % (rec, base["head"]["rec"])))
    wrong = [path for path in _checked_paths(paths) if not _belongs_to_record(path, rec)]
    if wrong:
        problems.append(syncpack.wrong_record("the save would write %s, which %s not in this folder's record "
                                              "(%s)" % (", ".join(wrong), "is" if len(wrong) == 1 else "are",
                                                        syncids.entry_path(rec))))
    try:
        found = _state_created_at(home, state)
    except EttaError as exc:
        problems.append(exc)
    else:
        if found != created_at:
            problems.append(_folder_of_another_learner(found, created_at))
    pending = apply_pending(home)
    if pending is not None:
        problems.append(load_unfinished(pending))
    outcome = plan_outcome(home, base=base)
    if outcome == OUTCOME_UNKNOWN:
        plan = read_plan(home, damaged_as_missing=True)
        problems.append(unknown_outcome(plan.get(PLAN_ID_FIELD) if plan else None))
    return problems


def check_before_save(home, state=None, paths=()):
    problems = save_problems(home, state=state, paths=paths)
    if problems:
        raise problems[0]
    return {"link": read_link(home), "base": read_base(home)}


def _checked_paths(paths):
    if isinstance(paths, str):
        raise ValueError("the store paths of a save are a list, not one text")
    out = list(paths or ())
    for path in out:
        if not _is_text(path):
            raise ValueError("a store path is text, not %r" % (path,))
    return out


def _belongs_to_record(path, rec):
    return path == syncids.entry_path(rec) or path.startswith(syncids.parts_collection(rec) + "/")


def _state_created_at(home, state):
    if state is None:
        state = store.load(home)
    created_at = state.get("created_at") if isinstance(state, dict) else None
    if not _is_text(created_at):
        raise EttaError("E_STATE_UNRECOVERABLE",
                        "The learner's record in %s does not say when it was created, so it cannot be told "
                        "apart from another learner's." % home,
                        "Run doctor on this folder and follow what it says. Nothing was saved.")
    return created_at


def _state_disagrees(problem):
    return EttaError(syncpack.WRONG_RECORD, "This folder's sync state does not agree with itself: %s." % problem,
                     "Stop and check which learner this folder belongs to (`sync status` shows its link). "
                     "Nothing was written to the folder or to the record.")


def _folder_of_another_learner(found, linked):
    return EttaError(syncpack.WRONG_RECORD,
                     "This folder belongs to a different learner's record: its learner started on %s, and the "
                     "shared record it is linked to is for the learner who started on %s." % (found, linked),
                     "Stop and check which learner this folder belongs to. Nothing was written to the folder "
                     "or to the record.")


def unknown_outcome(plan_id=None):
    which = " (plan %s)" % plan_id if plan_id else ""
    return EttaError(UNKNOWN_OUTCOME,
                     "No reply has confirmed whether the last save to the shared record%s reached it, so no new "
                     "save can be planned yet." % which,
                     "Run `sync next --check`: it reads the record's head to learn whether that save landed. "
                     "The learner's work is safe in this folder.")


def load_unfinished(pending=None):
    when = pending.get("started_at") if isinstance(pending, dict) else None
    began = " (it began at %s)" % when if when else ""
    return EttaError(LOAD_UNFINISHED,
                     "Moving a loaded copy of the shared record into this folder was interrupted%s." % began,
                     "Run `sync next`: it finishes moving the loaded files into place before anything else. "
                     "Nothing has been saved to the record since.")
