"""Loading the shared learner record into a folder: the reads, the checks, and moving the files
into place (docs/design/SYNC.md, sections 3.1, 2.6, 6.5 and 7.2).

Two kinds of load
-----------------
  whole     A listing of etta/<record id>/p, page by page, following the cursors: every part,
            every kept core and every free or stray slot. A fresh working copy (a new chat), a
            folder being joined to a record, and a linked folder that cannot trust what it
            last loaded all load this way.
  changed   A folder that was kept: the head alone, then a query by part id for the parts that
            changed since this folder's base, in groups of at most STORE_IN_FILTER_MAX_VALUES
            ids (the store's "in" filter takes no more). When nothing changed, the head is the
            only read. A changed load becomes a whole load when it cannot be trusted: no base,
            a base the head's chain does not name (a save this folder took as done that never
            landed, or more than HEAD_CHAIN_LENGTH saves since), no trusted list of this
            folder's files, a new "loose" part, or a core that fails its check.

A listing is not a snapshot (section 3.1)
-----------------------------------------
Saves may land between the pages of a listing. So every slot the head names is checked against
the version the head records, and every part is unpacked and checked in full. When something
disagrees or fails, the next round reads the head again and queries the parts concerned. A
round whose head did not move settles it: what is still wrong is damaged (section 6.5). After
LOAD_ROUNDS rounds with the head still moving, the load stops and says so
(E_SYNC_KEPT_CHANGING); nothing in the folder was changed.

Where a load is kept, in .etta-sync/incoming/
---------------------------------------------
  load.json       the reads made so far and what comes next, so each `sync next` continues
  docs/<id>.json  every document read ({"id", "version", "data"}), the newest version kept;
                  the file the read saved is removed once it is used (syncsteps.remove_used)
  record/         the parts that passed every check, unpacked as an ordinary folder with their
                  own modification times (replayaside.common_point can read it as the other
                  record)
  kept/<pid>/     the kept cores that passed their checks
  loose/          the reserved "loose" part, when the head has one: folded over record/ last
  checked.json    the checked load: the head, each key's files, what failed, what to do
  moves.json      the moves of an apply, kept until the apply ends

Applying (sections 3.1, 6.5 and 7.2)
------------------------------------
Each key is classified by comparing three things: the store's part, this folder's base (what
it last loaded or saved) and this folder's files now (syncstate.scan):

  write       the store changed the key and this folder did not: the store's files are written
  same        the folder already holds exactly the store's files
  kept_local  this folder changed the key and the store did not: the folder's files stay, and
              the next save carries them (section 7.2, the merge without replay)
  remove      the store dropped the key and this folder did not change it
  conflict    both changed it. A local file that differs from the base is never overwritten:
              the state machine sets the sitting aside first, then applies with replace=True
  not_held    the store's part failed its check; the folder's own files of that key are left
              alone and base.json marks the key "not held" (section 6.5). Once a later part of
              that key passes, it is written if this folder left its own copy alone

What this folder changed is told from index.json. When the folder's base is not in the record's
history (a save it took as done that never landed), or its list of files cannot be trusted,
every key whose files differ from the record's counts as changed here: a conflict, never an
overwrite.

When there is no conflict, apply() moves the files into the folder with the engine's raw writer
(store.write_raw), keeping their exact modification times. It marks the apply begun
(syncstate.begin_apply), writes the files (the core last), removes what the store removed,
writes the link of a new working copy, then base.json and index.json, and only then ends the
apply. An apply that was interrupted is finished by finish_pending before anything else.

A core that fails its check (section 6.5) falls back to the newest copy that passes: a kept core
from the head, or this folder's own core when it is unchanged and newer; failing both, a marker
alone, and the engine rebuilds the state from the history. The engine's own recovery then brings
the state up to date from the history. A fallback brings etta.json, state.json and
state.json.bak only, and never removes this folder's other core files (a quiz in progress in
pending/). The core is left out of index.json, so the next save writes a sound core to the
store again. A whole load gets the kept cores back as backups/state-<date>.json (where one by
that name is missing), where the engine's recovery looks. A kept folder whose core fails its
check on a changed load reads the whole record, kept cores included.

Stray documents (section 2.6)
-----------------------------
A full listing finds documents no head names and the free list does not list. They are kept in
.etta-sync/strays.json with the versions the listing showed, and strays_for_save gives the save
the ones its commit may adopt.

Code that calls these functions with arguments of the wrong kind gets ValueError, as in the other
engine modules. What the tutor can act on is an EttaError with a fix.

For the reviewer
----------------
What this module owns: a load from its first read to the last file moved into the folder; every
file under .etta-sync/incoming/; .etta-sync/strays.json (which synccmds._write_strays also
writes, after `sync verify` has checked the record); the decision of what happens to each
key (classify); and the plan and the making of an apply.

What it must never do: call the store (it prints read steps and takes the files they saved);
write any of the learner's files before apply; overwrite a file of a key this folder changed
unless the caller passed replace=True; move a file whose size and SHA-256 are not the ones the
checked record gives; write base.json or index.json before every file is in place.

Invariants to hold it to:
  - before apply, not one of the learner's own files is written: a load writes inside
    .etta-sync/incoming/ (start may create the folder itself, and take removes the files the
    reads saved once they are used), so it can be given up at any point (cancel);
  - a part counts as read only after syncpack.unpack_part has passed it at the part id the
    head names (_good), and the head itself is checked on every round;
  - classify reads its three arguments and nothing else. It runs when the reads end, for every
    summary, and again inside apply, against the folder as it is then;
  - the plan of an apply is separate from making it. _moves works the whole plan out and
    changes nothing (it only looks whether a backup's name is taken); the plan is kept in
    moves.json; _perform makes exactly those moves and can be run again from the start. That
    is how finish_pending finishes an interrupted apply the way it began;
  - the order in _perform is fixed: the record's files (the core last), the backups, the
    removals, the link, base.json, index.json, strays.json, and only then the end of the apply.

The best order to read it in: the names below; start and take (one read at a time); the
head (_after_head, _plan_changed) and the checks of a round (_evaluate, _check_part); _finish
with _fold_loose and _fall_back; classify with _key_action; summary; then apply, _moves,
_verify_sources and _perform; finish_pending; the stray documents last.
"""

import collections
import hashlib
import json
import os

from . import clock, partkeys, store, syncids, syncpack, syncstate, syncsteps
from . import constants as C
from .errors import EttaError

# --- names --------------------------------------------------------------------------------------

FORMAT = 1                      # the format of the files this module writes; a reader refuses a higher one
KIND_LOAD = "sync-load"
KIND_CHECKED = "sync-load-checked"
KIND_MOVES = "sync-load-moves"
KIND_STRAYS = "sync-strays"

LOAD_FILE = "load.json"         # incoming/load.json
CHECKED_FILE = "checked.json"   # incoming/checked.json
MOVES_FILE = "moves.json"       # incoming/moves.json
DOCS_DIR = "docs"               # incoming/docs/<document id>.json
RECORD_DIR = "record"           # incoming/record/
KEPT_DIR = "kept"               # incoming/kept/<part id>/
LOOSE_DIR = "loose"             # incoming/loose/: the reserved "loose" part, folded in last
STRAYS_FILE = "strays.json"     # .etta-sync/strays.json
STRAYS_PATH = syncids.SYNC_DIR + "/" + STRAYS_FILE

MODE_WHOLE = "whole"
MODE_CHANGED = "changed"
MODES = (MODE_WHOLE, MODE_CHANGED)

# What the reads of the current round are for.
PHASE_LIST = "list"             # a full listing, page by page
PHASE_HEAD = "head"             # the head alone
PHASE_PARTS = "parts"           # queries by part id, and gets of documents too large for a listing
PHASE_DONE = "done"

# What a checked load found.
STATUS_UP_TO_DATE = "up_to_date"    # the store's head is the one this folder holds: nothing to apply
STATUS_READY = "ready"              # ready to apply
STATUS_CONFLICT = "conflict"        # both sides changed a key: set the sitting aside, then replace
STATUS_NO_RECORD = "no_record"      # the store holds no head for this record
STATUS_STALE = "stale"              # the folder saved or loaded since this load was checked

# What happens to each key.
WRITE = "write"
SAME = "same"
KEPT_LOCAL = "kept_local"
REMOVE = "remove"
CONFLICT = "conflict"
NOT_HELD = "not_held"
ACTIONS = (WRITE, SAME, KEPT_LOCAL, REMOVE, CONFLICT, NOT_HELD)

# Where the core came from.
CORE_LOADED = "loaded"              # the head's own core
CORE_UNCHANGED = "unchanged"        # the store's core is the one this folder already holds (a changed load)
CORE_KEPT = "kept core"             # a kept core, the head's own core having failed its check
CORE_OWN = "this folder's own"      # this folder's own core, newer than every kept core that passes
CORE_REBUILT = "rebuilt from the history"   # no core passed: a marker alone, the engine rebuilds

KEPT_CHANGING = "E_SYNC_KEPT_CHANGING"

_CORE_FILES = ("etta.json", "state.json", "state.json.bak")     # what a fallback core brings; not pending/
_STATE_FILE = "state.json"
_BACKUP = "backups/state-%s.json"
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_HASH_CHUNK = 1 << 20


# --- places ---------------------------------------------------------------------------------------

def record_dir(home):
    """.etta-sync/incoming/record/: the loaded record's checked files, as an ordinary folder. A whole
    load holds every part there; a changed load only the parts it read."""
    return os.path.join(syncstate.incoming_dir(home), RECORD_DIR)


def _incoming_rel(*names):
    """The path of a file in incoming/, relative to the Etta folder and with "/"."""
    return "/".join((syncids.SYNC_DIR, syncids.INCOMING_DIR) + names)


def _docs_dir(home):
    """incoming/docs/: every document read, one file each."""
    return os.path.join(syncstate.incoming_dir(home), DOCS_DIR)


def _kept_dir(home, pid):
    """incoming/kept/<part id>/: one kept core that passed its checks."""
    return os.path.join(syncstate.incoming_dir(home), KEPT_DIR, pid)


def _part_folder(home, key):
    """Where a checked part is unpacked: the reserved "loose" part apart from the others, since its
    files replace theirs once every part is in (section 3.2)."""
    if key == partkeys.LOOSE:
        return os.path.join(syncstate.incoming_dir(home), LOOSE_DIR)
    return record_dir(home)


# --- small helpers -----------------------------------------------------------------------------------

def _envelope(kind):
    """The opening fields of each file this module writes."""
    return {"app": "Etta", "kind": kind, "format": FORMAT}


def _write_json(home, rel, obj):
    """Write one of this module's files: compact JSON with sorted keys, written atomically."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    store.write_raw(home, rel, text.encode("utf-8"), None)


def _read_json(path):
    """The parsed file, or None when it is missing or not readable JSON."""
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def _read_own(home, rel, kind):
    """One of this module's files, checked, or None when missing or damaged. A newer format raises."""
    value = _read_json(os.path.join(home, *rel.split("/")))
    if not isinstance(value, dict) or value.get("app") != "Etta" or value.get("kind") != kind:
        return None
    found = _whole(value.get("format"))
    if found is None or found < 1:
        return None
    if found > FORMAT:
        raise EttaError(syncpack.NEWER_FORMAT,
                        "A load of the shared record kept in this folder (.etta-sync/%s) was written by a newer "
                        "version of Etta, so this device cannot use it." % rel[len(syncids.SYNC_DIR) + 1:],
                        "Update the Etta skill on this device, then run `sync next` again. Nothing was changed.")
    return value


def _whole(value):
    """An integer from an integer or a whole double (the store's numbers), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and abs(value) <= syncids.LARGEST_EXACT_INTEGER \
            and value == int(value):
        return int(value)
    return None


def _sha256_file(path):
    """The SHA-256 (hex) of a file. A file that cannot be read raises OSError, for the caller."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _now_text(now):
    """`now`, or the clock's time when none was given, as ISO text."""
    return clock.iso(now or clock.now())


def _date_words(text):
    """2026-12-14 as "December 14, 2026"; anything else as given."""
    try:
        year, month, day = (int(part) for part in str(text).split("-"))
        return "%s %d, %d" % (_MONTHS[month - 1], day, year)
    except (ValueError, IndexError):
        return str(text)


def _join(items):
    """A list in words: "", "a", "a and b", "a, b and c"."""
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _local_path(home, rel):
    """A relative path written with "/" as a path inside the folder."""
    return os.path.join(home, *rel.split("/"))


def _check_inside(home, folder):
    """Refuse to write through a link: `folder` (inside .etta-sync/) must stay inside the home."""
    real_home = os.path.realpath(home)
    real = os.path.realpath(folder)
    if os.path.commonpath([real_home, real]) != real_home or real == real_home:
        raise EttaError("E_BAD_PATH", "The sync folder of %s leads outside the Etta folder through a link." % home,
                        "Replace the .etta-sync link with an ordinary folder, or run `sync unlink`. Nothing was "
                        "changed.")


# --- errors -------------------------------------------------------------------------------------------

def kept_changing(rounds):
    """The error for a record whose head moved during every round of a load."""
    return EttaError(KEPT_CHANGING,
                     "The shared record kept changing while it was being read: it changed again during each of "
                     "the last %d rounds of reading, so the load stopped." % rounds,
                     "Wait a minute, then run `sync next --start` again. If the learner is studying on another "
                     "device right now, it is best to finish there first. Nothing in this folder was changed.")


def _no_load():
    """What a caller gets for using a load that was never started, or is already checked."""
    return ValueError("there is no load of the shared record in progress in this folder; start one with "
                      "syncload.start")


# --- starting a load ------------------------------------------------------------------------------------

def start(home, slug=None, rec=None, created_at=None, whole=False, now=None):
    """Begin loading the shared record into the folder `home`, and return the first read:
    {"step": the read step, "mode": "whole" or "changed", "round": 1}.

    A linked folder takes the artifact, the record and the learner from its link.json; then
    `slug`, `rec` and `created_at` may be left out, and if given must agree with it. A folder
    that is not linked (a new working copy, or a folder being joined to a record) must be
    given all three: `rec` and `created_at` are those of the record the learner chose, and every
    head read is checked against them. A folder that does not exist yet is created.

    A linked folder with a base loads only what changed (a changed load), unless `whole`.
    Anything left of an earlier load in .etta-sync/incoming/ is cleared first; a load that was
    being moved into place must be finished first (E_SYNC_LOAD_UNFINISHED: finish_pending)."""
    if not isinstance(home, str) or not home:
        raise ValueError("an Etta folder is a path, not %r" % (home,))
    link = syncstate.read_link(home) if os.path.isdir(home) else None
    if link is not None:
        for name, given, linked in (("artifact", slug, link["slug"]), ("record", rec, link["rec"]),
                                    ("learner", created_at, link["learner"]["created_at"])):
            if given is not None and given != linked:
                raise ValueError("this folder is linked to %s %r, not %r" % (name, linked, given))
        slug, rec, created_at = link["slug"], link["rec"], link["learner"]["created_at"]
    else:
        if not isinstance(slug, str) or not slug or any(ch.isspace() for ch in slug):
            raise ValueError("a folder that is not linked needs the artifact's slug")
        if not syncids.is_record_id(rec):
            raise ValueError("a folder that is not linked needs the record id, not %r" % (rec,))
        if not isinstance(created_at, str) or not created_at:
            raise ValueError("a folder that is not linked needs the learner's created_at")
        if syncids.record_id(created_at) != rec:
            raise ValueError("record %s does not belong to the learner who started on %s" % (rec, created_at))
        os.makedirs(home, exist_ok=True)
    pending = syncstate.apply_pending(home)
    if pending is not None:
        raise syncstate.load_unfinished(pending)
    syncstate.clear_incoming(home)
    base = syncstate.read_base(home, damaged_as_missing=True) if link is not None else None
    mode = MODE_CHANGED if (base is not None and not whole) else MODE_WHOLE
    load = _envelope(KIND_LOAD)
    load.update({
        "mode": mode, "slug": slug, "rec": rec, "created_at": created_at, "linked": link is not None,
        "started_at": _now_text(now), "round": 1, "heads": [], "queue": [], "current": None,
        "phase": None, "docs": {}, "listed": False, "reads": 0, "bytes": 0, "parts": {}, "failed": {},
        "kept": {}, "kept_failed": {}, "reread": [], "fetch": None, "why_whole": None,
        "inputs_removed": [], "inputs_kept": [],
    })
    if mode == MODE_WHOLE:
        step = _begin_listing(load)
    else:
        step = _begin_head(load)
    _save_load(home, load)
    return {"step": step, "mode": mode, "round": 1}


def _begin_listing(load):
    """Set the load to list the whole record from its first page, and return that read."""
    load["phase"] = PHASE_LIST
    load["queue"] = []
    load["current"] = syncsteps.list_step(load["slug"], syncids.parts_collection(load["rec"]))
    return load["current"]


def _begin_head(load):
    """Set the load to read the head alone, and return that read."""
    load["phase"] = PHASE_HEAD
    load["queue"] = []
    load["current"] = syncsteps.get_step(load["slug"], syncids.head_path(load["rec"]))
    return load["current"]


def _save_load(home, load):
    """Write load.json, after checking that .etta-sync/ does not lead out of the folder."""
    _check_inside(home, syncstate.sync_dir(home))
    _write_json(home, _incoming_rel(LOAD_FILE), load)


def _read_load(home):
    """load.json, or None when there is no load here or its file cannot be used."""
    load = _read_own(home, _incoming_rel(LOAD_FILE), KIND_LOAD)
    if load is None or load.get("mode") not in MODES:
        return None
    return load


def in_progress(home):
    """Whether a load is being read in this folder (started, and not yet checked)."""
    load = _read_load(home)
    return load is not None and load.get("phase") != PHASE_DONE


def current_step(home):
    """The read the load waits for (to print it again), or None when no load is being read."""
    load = _read_load(home)
    if load is None or load.get("phase") == PHASE_DONE:
        return None
    return load.get("current")


def cancel(home):
    """Give up a load that is being read or checked: .etta-sync/incoming/ is cleared. Refused while
    a load is being moved into place (finish_pending finishes it). Returns True when there was
    something to clear."""
    return syncstate.clear_incoming(home)


# --- taking a read ---------------------------------------------------------------------------------------

def take(home, saved, cursor=None, now=None):
    """Use what the last read saved, and say what comes next.

    `saved` is the path of the file the read saved, or None when the read found nothing and saved
    no file (`sync next --saved none`). `cursor` is the nextCursor the read's reply gave, when it
    gave one: the next page of the same read comes next.

    Returns {"step": the next read, "round", "inputs_removed", "inputs_kept"} while there is more
    to read, or, once the reads are done and checked, the summary of the checked load (see
    summary) with "done": True. The file the read saved is removed once its documents are kept
    in .etta-sync/incoming/docs/, as best this surface allows (syncsteps.remove_used).

    Raises E_SYNC_KEPT_CHANGING after LOAD_ROUNDS rounds with the head still moving,
    E_SYNC_WRONG_RECORD or E_SYNC_NEWER_FORMAT for a head that is not this record's or that this
    engine cannot read, E_OLDER_SCHEMA for a record last saved in a data format older than this
    engine reads, and E_SYNC_DAMAGED for a head that keeps failing its check, or for a
    whole load whose core failed with no sound copy and no history to rebuild it from. Each clears
    .etta-sync/incoming/; nothing in the learner's own files is written by any of them."""
    load = _read_load(home)
    if load is None or load.get("phase") == PHASE_DONE:
        raise _no_load()
    if cursor is not None and (not isinstance(cursor, str) or not cursor):
        raise ValueError("a cursor is the text a reply gave as its nextCursor, not %r" % (cursor,))
    removed, kept = [], []
    if saved is not None:
        if not isinstance(saved, str) or not saved:
            raise ValueError("a saved file is given by its path, not %r" % (saved,))
        read = _keep_documents(home, load, saved)
        outcome = syncsteps.remove_used(read, load["rec"], keep_inside=[home])
        removed, kept = outcome["inputs_removed"], outcome["inputs_kept"]
        load["inputs_removed"].extend(removed)
        load["inputs_kept"].extend(kept)
    load["reads"] += 1
    current = load["current"]
    if cursor is not None:
        step = _next_page(load, current, cursor)
    elif load["queue"]:
        step = load["queue"].pop(0)
    else:
        step = None
    if step is not None:
        load["current"] = step
        _save_load(home, load)
        return {"step": step, "round": load["round"], "inputs_removed": removed, "inputs_kept": kept}
    if load["phase"] == PHASE_LIST:
        load["listed"] = True
    try:
        if load["phase"] == PHASE_HEAD:
            out = _after_head(home, load, now)
        else:
            out = _evaluate(home, load, now)
    except EttaError as exc:
        if exc.code in (syncpack.WRONG_RECORD, syncpack.NEWER_FORMAT, syncpack.OLDER_DATA, syncpack.DAMAGED,
                        KEPT_CHANGING):
            # Nothing of this load can be used: start afresh after doing what the error says.
            syncstate.clear_incoming(home)
        raise
    out["inputs_removed"] = removed
    out["inputs_kept"] = kept
    return out


def _next_page(load, current, cursor):
    """The read `current` again, asking for the page its reply's cursor names."""
    if current is None:
        raise ValueError("a cursor was given, but no read is waiting for its next page")
    op = current.get("op")
    if op == syncsteps.OP_LIST:
        return syncsteps.list_step(load["slug"], current["collection"], cursor=cursor)
    if op == syncsteps.OP_QUERY:
        return syncsteps.query_step(load["slug"], current["collection"], current["where"], cursor=cursor)
    return syncsteps.get_step(load["slug"], current["path"], cursor=cursor)


def _keep_documents(home, load, saved):
    """Read a saved file and keep each document of this record's collection in incoming/docs/,
    keeping the newest version of each. Documents too large for a listing are queued to be read
    alone. Returns what syncsteps.read_saved returned."""
    collection = syncids.parts_collection(load["rec"])
    read = syncsteps.read_saved(saved, collection=collection, allow_too_large=True)
    load["bytes"] += read["bytes"]
    prefix = collection + "/"
    docs_dir = _docs_dir(home)
    _check_inside(home, os.path.dirname(docs_dir))
    for document in read["documents"]:
        name, path = document["id"], document["path"]
        if path is not None and not path.startswith(prefix):
            continue                    # a document of another collection: not this record's
        if name != syncids.HEAD_NAME and not syncids.is_slot_id(name):
            continue
        version = document["version"]
        if version is None:
            raise EttaError("E_BAD_FILE",
                            "The saved file %s gives no version for the document %s, and a load needs every "
                            "document's version to check it." % (read["file"], path or name),
                            "Make the same read again with the artifact tool, saved to a file, and give that file "
                            "to sync next with --saved. Nothing was changed.")
        have = load["docs"].get(name)
        if have is not None and (have.get("v") or 0) > (version or 0):
            continue                    # a newer version is already kept (a page read while a save landed)
        data = document["data"]
        _write_json(home, _incoming_rel(DOCS_DIR, name + ".json"), {"id": name, "version": version, "data": data})
        info = {"v": version}
        if name != syncids.HEAD_NAME:
            info.update({"b": _whole(data.get("base")), "pid": data.get("pid")})
        load["docs"][name] = info
    wanted = set(step.get("path") for step in load["queue"] if step.get("op") == syncsteps.OP_GET)
    for path in read["too_large"]:
        if path.startswith(prefix) and path not in wanted:
            load["queue"].append(syncsteps.get_step(load["slug"], path))
            wanted.add(path)
    return read


def _document(home, name):
    """A kept document's data, or None."""
    value = _read_json(os.path.join(_docs_dir(home), name + ".json"))
    if not isinstance(value, dict):
        return None
    return value.get("data")


def _version(load, name):
    """The version at which the document `name` was read, or None when it was not read."""
    info = load["docs"].get(name)
    return None if info is None else _whole(info.get("v"))


# --- the head ---------------------------------------------------------------------------------------------

def _checked_head(home, load):
    """The head as read (checked against the record and learner), with its version; (None, None)
    when no head was read. Damage raises syncpack.Damaged."""
    data = _document(home, syncids.HEAD_NAME)
    if data is None:
        return None, None
    path = syncids.head_path(load["rec"])
    if load["linked"]:
        head = syncstate.check_before_load(home, data, path=path)
    else:
        head = syncstate.check_head(data, load["rec"], load["created_at"], path=path)
    return head, _version(load, syncids.HEAD_NAME)


def _head_or_retry(home, load, now):
    """(head, version, None), or (None, None, what to return instead): a missing head gives the
    checked "no record" summary, and a damaged head another round while rounds remain."""
    try:
        head, version = _checked_head(home, load)
    except syncpack.Damaged as exc:
        if load["round"] < C.LOAD_ROUNDS:
            return None, None, _next_round(home, load)
        raise exc
    if head is None:
        return None, None, _finish_no_record(home, load, now)
    return head, version, None


def _after_head(home, load, now):
    """The head of this round has been read: work out which parts to query."""
    head, version, other = _head_or_retry(home, load, now)
    if other is not None:
        return other
    if load["mode"] == MODE_CHANGED:
        plan = _plan_changed(home, load, head, version)
        if plan == STATUS_UP_TO_DATE:
            return _finish_up_to_date(home, load, head, version, now)
        if plan == MODE_WHOLE:
            return _switch_to_whole(home, load)
    pids = _pids_to_read(load, head)
    if pids:
        steps = syncsteps.query_steps(load["slug"], syncids.parts_collection(load["rec"]), "pid", pids)
        load["phase"] = PHASE_PARTS
        load["current"] = steps[0]
        load["queue"] = steps[1:]
        _save_load(home, load)
        return {"step": steps[0], "round": load["round"]}
    load["phase"] = PHASE_PARTS
    return _evaluate(home, load, now)


def _plan_changed(home, load, head, version):
    """For a changed load: STATUS_UP_TO_DATE, MODE_WHOLE (with load["why_whole"] set), or None
    with load["fetch"] set to the keys to read."""
    base = syncstate.read_base(home, damaged_as_missing=True)
    if base is None:
        load["why_whole"] = "this folder has no record of what it last loaded or saved"
        return MODE_WHOLE
    based = base["head"]
    if version == base["version"] and head["checksum"] == based["checksum"]:
        return STATUS_UP_TO_DATE
    if not _in_chain(based, head):
        load["why_whole"] = ("the record's head does not name the head this folder last loaded or saved, so "
                             "what changed cannot be told from it")
        return MODE_WHOLE
    if partkeys.LOOSE in head["parts"]:
        # Its files belong to other parts' keys, and it applies over them: only a whole load
        # can put the two together.
        load["why_whole"] = "the record holds changes saved from a copy that held only part of it"
        return MODE_WHOLE
    found = syncstate.scan(home, base=base)
    if not found["trusted"]:
        load["why_whole"] = "this folder has no trusted list of its files as they were at its last load or save"
        return MODE_WHOLE
    changed = _store_changed(based, head)
    mine = set(found["changed"]) | set(found["gone"])
    fetch = set(key for key in changed if key in head["parts"])
    if changed & mine:
        # A conflict is likely: read this folder's changed keys too, so that the record can
        # replace them once the sitting has been set aside.
        fetch |= set(key for key in mine if key in head["parts"])
    load["fetch"] = sorted(fetch)
    return None


def _in_chain(based, head):
    """Whether the head is the base head, or names it in its chain: the base is in the store's history."""
    if head["gen"] == based["gen"] and head["plan"] == based["plan"]:
        return True
    return any(isinstance(entry, dict) and _whole(entry.get("gen")) == based["gen"] and entry.get("plan") == based["plan"]
               for entry in head.get("chain", []))


def _store_changed(based, head):
    """The keys whose part differs between the base head and this head (added, dropped or replaced)."""
    old, new = based["parts"], head["parts"]
    out = set()
    for key in set(old) | set(new):
        if key == partkeys.LOOSE:
            continue
        if key not in old or key not in new or old[key]["pid"] != new[key]["pid"]:
            out.add(key)
    return out


def _switch_to_whole(home, load):
    """Turn a changed load that cannot be trusted into a whole load, from round 1. The reply
    carries load["why_whole"], which the caller has set."""
    load["mode"] = MODE_WHOLE
    load["round"] = 1
    load["heads"] = []
    load["fetch"] = None
    load["reread"] = []
    step = _begin_listing(load)
    _save_load(home, load)
    return {"step": step, "round": 1, "why_whole": load["why_whole"]}


def _needed(load, head):
    """{name: (key, entry)} of what this load must hold under this head: the parts (by key) and, for
    a whole load, the kept cores (named "keep:<part id>", key None)."""
    out = {}
    keys = sorted(head["parts"]) if load["mode"] == MODE_WHOLE else [key for key in load["fetch"] or []
                                                                      if key in head["parts"]]
    for key in keys:
        out[key] = (key, head["parts"][key])
    if load["mode"] == MODE_WHOLE:
        for entry in head.get("keep", []):
            out["keep:" + entry["pid"]] = (None, entry)
    return out


def _good(load, name, key, entry):
    """Whether this part (or kept core) has already passed every check at this part id."""
    if key is None:
        return entry["pid"] in load["kept"]
    held = load["parts"].get(key)
    return held is not None and held["pid"] == entry["pid"]


def _pids_to_read(load, head):
    """The part ids to query in this round: those needed and not yet good."""
    return sorted(set(entry["pid"] for name, (key, entry) in _needed(load, head).items()
                      if not _good(load, name, key, entry)))


def _next_round(home, load):
    """Begin another round by reading the head again, noting the head this round saw so that the
    next one can tell whether it moved."""
    load["heads"].append(_head_mark(load))
    load["round"] += 1
    step = _begin_head(load)
    _save_load(home, load)
    return {"step": step, "round": load["round"]}


def _head_mark(load):
    """What says whether the head moved between rounds: its version as read."""
    return _version(load, syncids.HEAD_NAME)


# --- checking what was read ------------------------------------------------------------------------------------

def _evaluate(home, load, now):
    """The reads of a round are done: check every slot and every part, and either start another
    round or finish."""
    head, version, other = _head_or_retry(home, load, now)
    if other is not None:
        return other
    needed = _needed(load, head)
    _forget_outdated(home, load, head)
    disagreeing = []
    for name, (key, entry) in sorted(needed.items()):
        if _good(load, name, key, entry):
            continue
        problem = _slot_problem(load, entry)
        if problem is not None:
            if key is not None:
                disagreeing.append(key)
                load["failed"][key] = {"pid": entry["pid"], "problem": problem}
            else:
                load["kept_failed"][entry["pid"]] = problem
            continue
        if key is None:
            _check_kept_core(home, load, entry)
        else:
            _check_part(home, load, key, entry)
    bad = sorted(key for key, item in load["failed"].items() if key in needed and item["pid"] == needed[key][1]["pid"])
    previous = load["heads"][-1] if load["heads"] else None
    moved = previous is None or previous != _head_mark(load)
    if bad and moved:
        if load["round"] < C.LOAD_ROUNDS:
            return _next_round(home, load)
        if disagreeing and previous is not None:
            raise kept_changing(load["round"])
    if load["mode"] == MODE_CHANGED and partkeys.CORE in bad:
        load["why_whole"] = "the part holding the learner's plan and progress did not pass its check"
        return _switch_to_whole(home, load)
    return _finish(home, load, head, version, now)


def _forget_outdated(home, load, head):
    """Drop what was unpacked for a part id the head no longer names (the head moved)."""
    for key in list(load["parts"]):
        entry = head["parts"].get(key)
        if entry is None or entry["pid"] != load["parts"][key]["pid"]:
            _remove_unpacked(home, key, load["parts"].pop(key))
    for key in list(load["failed"]):
        entry = head["parts"].get(key)
        if entry is None or entry["pid"] != load["failed"][key]["pid"]:
            del load["failed"][key]


def _remove_unpacked(home, key, held):
    """Remove the files unpacked for a part that is no longer the head's. A file already gone is fine."""
    folder = _part_folder(home, key)
    for item in held.get("files", []):
        try:
            os.remove(_local_path(folder, item["path"]))
        except OSError:
            pass


def _slot_problem(load, entry):
    """What is wrong with the slots of one part as read, in words, or None when every slot the
    head names was read at the version it records."""
    slots = entry.get("slots") or []
    for number, item in enumerate(slots, start=1):
        slot, recorded = item[0], item[1]
        found = _version(load, slot)
        if found is None:
            return "slice %d of %d (document %s) was not read" % (number, len(slots), slot)
        if found != recorded:
            return ("slice %d of %d (document %s) was read at version %d, and the head records version %d"
                    % (number, len(slots), slot, found, recorded))
    return None


def _slot_docs(home, entry):
    """{slot id: document data} of the slots of one part that were read."""
    docs = {}
    for item in entry.get("slots") or []:
        data = _document(home, item[0])
        if data is not None:
            docs[item[0]] = data
    return docs


def _check_part(home, load, key, entry):
    """Unpack one part with every check, into incoming/record/. Records it as good or failed."""
    try:
        part = syncpack.unpack_part(load["rec"], key, entry, _slot_docs(home, entry))
    except syncpack.Damaged as exc:
        load["failed"][key] = {"pid": entry["pid"], "problem": exc.problem}
        return
    folder = _part_folder(home, key)
    _check_inside(home, os.path.dirname(folder))
    for item in part["files"]:
        store.write_raw(folder, item["path"], item["data"], item["mtime_ns"])
    load["parts"][key] = {"pid": entry["pid"], "deleted": part["deleted"],
                          "files": [{"path": item["path"], "size": item["size"], "sha256": item["sha256"],
                                     "mtime_ns": item["mtime_ns"]} for item in part["files"]]}
    load["failed"].pop(key, None)


def _check_kept_core(home, load, entry):
    """Unpack one kept core with every check, into incoming/kept/<part id>/, keeping only the
    files a fallback core brings. Records it as good (with the sequence number its state holds)
    or failed."""
    try:
        part = syncpack.unpack_part(load["rec"], partkeys.CORE, entry, _slot_docs(home, entry))
    except syncpack.Damaged as exc:
        load["kept_failed"][entry["pid"]] = exc.problem
        return
    folder = _kept_dir(home, entry["pid"])
    _check_inside(home, os.path.dirname(os.path.dirname(folder)))
    files = []
    for item in part["files"]:
        if item["path"] not in _CORE_FILES:
            continue
        store.write_raw(folder, item["path"], item["data"], item["mtime_ns"])
        files.append({"path": item["path"], "size": item["size"], "sha256": item["sha256"],
                      "mtime_ns": item["mtime_ns"]})
    state = next((item for item in part["files"] if item["path"] == _STATE_FILE), None)
    load["kept"][entry["pid"]] = {"date": entry.get("date"), "files": files,
                                  "seq": _state_seq(state["data"]) if state else None}
    load["kept_failed"].pop(entry["pid"], None)


def _state_seq(data):
    """The sequence number a state.json holds, or None."""
    try:
        value = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    return _whole(value.get("seq")) if isinstance(value, dict) else None


# --- finishing the reads: the checked load ---------------------------------------------------------------------

def _finish_no_record(home, load, now):
    """End the reads of a load that found no head: the store holds no record for this learner."""
    checked = _checked_envelope(load, now)
    checked.update({"status": STATUS_NO_RECORD, "head": None, "version": None})
    return _done(home, load, checked)


def _finish_up_to_date(home, load, head, version, now):
    """End the reads of a changed load whose head is the one this folder already holds."""
    checked = _checked_envelope(load, now)
    checked.update({"status": STATUS_UP_TO_DATE, "head": head, "version": version})
    return _done(home, load, checked)


def _checked_envelope(load, now):
    """A checked.json with what every outcome shares, and nothing found yet."""
    checked = _envelope(KIND_CHECKED)
    checked.update({"mode": load["mode"], "slug": load["slug"], "rec": load["rec"],
                    "created_at": load["created_at"], "linked": load["linked"], "checked_at": _now_text(now),
                    "rounds": load["round"], "reads": load["reads"], "bytes": load["bytes"],
                    "why_whole": load["why_whole"], "records": {}, "failed": {}, "core": None,
                    "backups": [], "strays": None, "base": None})
    return checked


def _done(home, load, checked):
    """Mark the reads done, write load.json and then checked.json, and return the summary."""
    load["phase"] = PHASE_DONE
    load["current"] = None
    load["queue"] = []
    _save_load(home, load)
    _write_json(home, _incoming_rel(CHECKED_FILE), checked)
    out = summary(home, checked)
    out["done"] = True
    return out


def _finish(home, load, head, version, now):
    """Every part needed has been read and checked. Settle the core, find the strays, classify
    each key against this folder, and write checked.json."""
    checked = _checked_envelope(load, now)
    failed = dict((key, item["problem"]) for key, item in load["failed"].items() if key in head["parts"])
    records = {}
    for key, held in load["parts"].items():
        if key != partkeys.LOOSE:
            records[key] = list(held["files"])
    loose_keys = []
    if partkeys.LOOSE in load["parts"]:
        loose_keys = _fold_loose(home, records, load["parts"][partkeys.LOOSE])
    base = syncstate.read_base(home, damaged_as_missing=True) if load["linked"] else None
    found = syncstate.scan(home, base=base)
    core = CORE_LOADED if partkeys.CORE in records else CORE_UNCHANGED
    core_date = None
    if partkeys.CORE in failed:
        core, core_date = _fall_back(home, load, head, base, found, records)
        del failed[partkeys.CORE]
        if core == CORE_REBUILT and load["mode"] == MODE_WHOLE:
            _check_history_rebuilds(home)
    backups = []
    if load["mode"] == MODE_WHOLE:
        for entry in head.get("keep", []):
            kept = load["kept"].get(entry["pid"])
            if kept is not None and any(item["path"] == _STATE_FILE for item in kept["files"]) \
                    and _is_date(kept.get("date")):
                backups.append({"pid": entry["pid"], "date": kept["date"]})
    strays = None
    if load["mode"] == MODE_WHOLE and load["listed"]:
        listed = dict((name, (info.get("v"), {"base": info.get("b")})) for name, info in load["docs"].items()
                      if syncids.is_slot_id(name))
        strays = {"head_gen": head["gen"], "head_plan": head["plan"], "head_version": version,
                  "strays": syncpack.find_strays(head, listed)}
    checked.update({
        "status": STATUS_READY, "head": head, "version": version, "records": records, "failed": failed,
        "core": core, "core_date": core_date, "backups": backups, "strays": strays,
        "loose_keys": loose_keys, "kept_core_problems": dict(load["kept_failed"]),
        "base": _base_mark(base),
    })
    actions = classify(checked, base, found)
    checked["status"] = STATUS_CONFLICT if CONFLICT in actions.values() else STATUS_READY
    return _done(home, load, checked)


def _is_date(text):
    """Whether `text` reads as a date, 2026-12-14, which a backup's file name can carry."""
    try:
        year, month, day = (int(part) for part in str(text).split("-"))
        return len(str(text)) == 10 and 1 <= month <= 12 and 1 <= day <= 31 and year > 0
    except ValueError:
        return False


def _base_mark(base):
    """What tells one base from another: {"gen", "plan", "version"}, or None without a base. A
    checked load keeps it, and apply moves nothing for a load checked against a base the folder
    has since left (it answers "stale")."""
    if base is None:
        return None
    return {"gen": base["head"]["gen"], "plan": base["head"]["plan"], "version": base["version"]}


def _fold_loose(home, records, loose):
    """Apply the reserved "loose" part last (section 3.2): its files replace the parts' files at
    their own keys, then its deleted paths go. Its files are copied from incoming/loose/ over the
    record's in incoming/record/. Returns the keys it touches."""
    folder = record_dir(home)
    touched = set()
    for item in loose["files"]:
        key = partkeys.part_key(item["path"])
        if key is None:
            continue
        with open(_local_path(_part_folder(home, partkeys.LOOSE), item["path"]), "rb") as handle:
            data = handle.read()
        store.write_raw(folder, item["path"], data, item["mtime_ns"])
        files = [entry for entry in records.get(key, []) if entry["path"] != item["path"]]
        files.append(dict(item))
        records[key] = sorted(files, key=lambda entry: entry["path"])
        touched.add(key)
    gone = set(loose.get("deleted") or [])
    for key in list(records):
        kept = [entry for entry in records[key] if entry["path"] not in gone]
        if len(kept) != len(records[key]):
            touched.add(key)
        records[key] = kept
    for path in gone:
        key = partkeys.part_key(path)
        if key is not None:
            touched.add(key)
        try:
            os.remove(_local_path(folder, path))
        except OSError:
            pass
    return sorted(touched)


def _fall_back(home, load, head, base, found, records):
    """The head's core failed its check: choose the newest sound copy (section 6.5). Returns (where
    the core came from, the kept core's date or None), with records["core"] set to its files,
    copied into incoming/record/."""
    candidates = []
    for entry in head.get("keep", []):          # newest first
        kept = load["kept"].get(entry["pid"])
        if kept is not None and any(item["path"] == _STATE_FILE for item in kept["files"]):
            candidates.append((kept.get("seq") if kept.get("seq") is not None else -1, CORE_KEPT, entry["pid"], kept))
            break
    own = found["parts"].get(partkeys.CORE)
    if own and base is not None and found["trusted"] and _in_chain(base["head"], head) \
            and partkeys.CORE not in found["changed"] and any(item["path"] == _STATE_FILE for item in own):
        try:
            with open(_local_path(home, _STATE_FILE), "rb") as handle:
                seq = _state_seq(handle.read())
        except OSError:
            seq = None
        if seq is not None:
            candidates.append((seq, CORE_OWN, None, own))
    folder = record_dir(home)
    if candidates:
        # The newest by sequence number; on a tie, this folder's own (nothing to write).
        candidates.sort(key=lambda item: (item[0], item[1] == CORE_OWN), reverse=True)
        seq, source, pid, held = candidates[0]
        if source == CORE_OWN:
            records[partkeys.CORE] = [dict(item) for item in held]
            return CORE_OWN, None
        files = []
        for item in held["files"]:
            with open(_local_path(_kept_dir(home, pid), item["path"]), "rb") as handle:
                data = handle.read()
            store.write_raw(folder, item["path"], data, item["mtime_ns"])
            files.append(dict(item))
        records[partkeys.CORE] = sorted(files, key=lambda item: item["path"])
        return CORE_KEPT, held.get("date")
    marker = _marker_bytes(head)
    store.write_raw(folder, "etta.json", marker, None)
    records[partkeys.CORE] = [{"path": "etta.json", "size": len(marker),
                               "sha256": hashlib.sha256(marker).hexdigest(),
                               "mtime_ns": str(os.stat(_local_path(folder, "etta.json")).st_mtime_ns)}]
    return CORE_REBUILT, None


def _check_history_rebuilds(home):
    """A whole load whose core is to be rebuilt from the history: make sure the history that
    was loaded can do it, by opening the staged copy as the engine will (nothing is written).

    When it cannot (no history part passed, or the oldest is missing), applying the load would
    leave a folder that no command can open, with the store's advice for a folder, which fits
    no chat. The load stops instead with E_SYNC_DAMAGED and names what does repair it: the
    check of the shared record on a computer whose folder holds the record (take then clears
    incoming/). A history with a later week missing still rebuilds, and loads as before. Any
    other refusal of the staged copy is left for the command that opens the record to make."""
    try:
        store.load(record_dir(home))
    except EttaError as exc:
        if exc.code != "E_STATE_UNRECOVERABLE":
            return
        raise EttaError(syncpack.DAMAGED,
                        "The learner's plan and progress cannot be opened from the shared record: that part of it "
                        "didn't pass its check, no earlier copy of it did either, and the history in the shared "
                        "record cannot rebuild it.",
                        "Nothing was changed in this folder. Tell the learner. If they also keep Etta in a folder "
                        "on a computer, that folder still holds everything: open Etta there and run `sync verify`, "
                        "which repairs the shared record from the folder's own copy (opening Etta there is not "
                        "enough), then load the record here again with `sync next --start`. Otherwise bring "
                        "back their newest export of the record (`init` a new folder and `import` it).")


def _marker_bytes(head):
    """An etta.json for a record whose every core failed its check, from what the head says: the
    engine's load then rebuilds the state from the history."""
    skill = head.get("skill") or {}
    curriculum = {"id": skill.get("curriculum_id") or C.CURRICULUM_ID,
                  "version": _whole(skill.get("curriculum")) or C.CURRICULUM_VERSION}
    # The data format is the one the head says the record was last saved in: the marker follows
    # the state, which the history then rebuilds.
    marker = {"app": "Etta", "kind": "learner-home",
              "schema_version": _whole(skill.get("schema")) or C.SCHEMA_VERSION, "curriculum": curriculum,
              "created_at": head["learner"]["created_at"]}
    return (json.dumps(marker, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# --- classifying each key -------------------------------------------------------------------------------------

# What classify knows before it looks at any one key: the store's side, this folder's base and
# this folder's files now. Built once by _sides and read by the helpers below.
_Sides = collections.namedtuple("_Sides", (
    "head",             # the checked head
    "head_keys",        # the keys the head names, the reserved "loose" part apart
    "records",          # {key: files} of the parts this load read and checked
    "failed",           # the keys whose part failed its check
    "loose_keys",       # the keys whose files the "loose" part changed
    "fallback_core",    # whether the core is a fallback, not the part the head names
    "trusted_base",     # whether this folder's base is in the record's history
    "based",            # the parts of the base head when the base is trusted, else {}
    "not_held_before",  # the keys base.json marks as not held
    "local",            # {key: files} this folder holds now
    "mine_changed",     # the keys this folder changed since its base; None when that cannot be told
    "touched",          # the keys with any file that differs from index.json; None likewise
))


def classify(checked, base, found):
    """{key: action} for every key the record or this folder has (see the module's description).

    `checked` is the checked load, `base` this folder's base.json (or None) and `found` a fresh
    syncstate.scan of the folder. Works the same at the end of the reads and again just before an
    apply, so a change the learner made in between is never overwritten."""
    sides = _sides(checked, base, found)
    keys = sides.head_keys | set(sides.local) | (set(sides.based) - {partkeys.LOOSE})
    actions = {}
    for key in sorted(keys):
        action = _key_action(sides, key)
        if action is not None:
            actions[key] = action
    return actions


def _sides(checked, base, found):
    """The three things classify compares, read once from its arguments. What this folder changed
    is told only when its base is in the record's history and its list of files is trusted."""
    head = checked["head"]
    records = checked["records"]
    failed = set(checked["failed"])
    loose_keys = set(checked.get("loose_keys") or [])
    head_keys = set(key for key in head["parts"] if key != partkeys.LOOSE)
    trusted_base = base is not None and _in_chain(base["head"], head)
    based = base["head"]["parts"] if trusted_base else {}
    mine_changed = touched = None
    if trusted_base and found["trusted"]:
        mine_changed = set(found["changed"]) | set(found["gone"])
        touched = _touched_keys(found)
    not_held_before = set(base.get(syncids.BASE_NOT_HELD, [])) if base is not None else set()
    return _Sides(head=head, head_keys=head_keys, records=records, failed=failed, loose_keys=loose_keys,
                  fallback_core=checked.get("core") in (CORE_KEPT, CORE_OWN, CORE_REBUILT),
                  trusted_base=trusted_base, based=based, not_held_before=not_held_before,
                  local=found["parts"], mine_changed=mine_changed, touched=touched)


def _key_action(sides, key):
    """What happens to one key (one of ACTIONS), or None for a key neither side has files of."""
    in_head = key in sides.head_keys
    if key in sides.failed:
        return NOT_HELD
    if in_head and key not in sides.records:
        return _unread_key_action(sides, key)
    mine = sides.local.get(key, [])
    theirs = sides.records.get(key, []) if in_head else []
    if not mine and not theirs:
        return None
    if _same_files(mine, theirs):
        return SAME
    if in_head and key in sides.not_held_before:
        return _passes_now_action(sides, key, mine)
    store_changed = _store_changed_key(sides, key, in_head)
    if sides.mine_changed is not None:
        changed_here = key in sides.mine_changed
    else:
        changed_here = bool(mine)
    if not store_changed:
        return KEPT_LOCAL
    if not changed_here:
        return WRITE if in_head else REMOVE
    return CONFLICT


def _unread_key_action(sides, key):
    """A key the head names that this load did not read (a changed load): the store's part is
    the one this folder's base holds, so only this folder can have changed it."""
    if key in sides.not_held_before:
        return NOT_HELD
    if sides.mine_changed is not None and key in sides.mine_changed:
        return KEPT_LOCAL
    return SAME


def _passes_now_action(sides, key, mine):
    """A key whose part failed its check before and passes now. The record's files are written
    where this folder has none, or where its own are still those of an earlier base that the
    record has since replaced; otherwise whose files are newer cannot be told, and the folder's
    own are left alone."""
    was = sides.based.get(key)
    replaced = was is not None and sides.head["parts"][key]["pid"] != was["pid"]
    if not mine or (replaced and sides.touched is not None and key not in sides.touched):
        return WRITE
    return NOT_HELD


def _store_changed_key(sides, key, in_head):
    """Whether the store's files of this key are not the ones this folder's base holds. Without a
    trusted base that cannot be told, so it counts as changed."""
    if sides.trusted_base:
        was = sides.based.get(key)
        if in_head and was is not None:
            store_changed = sides.head["parts"][key]["pid"] != was["pid"]
        else:
            store_changed = in_head or was is not None
    else:
        store_changed = True
    # The "loose" part and a fallback core change a key's files without changing its part id.
    if key in sides.loose_keys or (key == partkeys.CORE and sides.fallback_core):
        store_changed = True
    return store_changed


def _touched_keys(found):
    """Every key whose files differ from index.json in a scan, the keys not held included (the
    scan leaves those out of "changed")."""
    return set(partkeys.part_key(path) for paths in found["files"].values() for path in paths)


def _same_files(mine, theirs):
    """Whether two lists of files hold the same paths with the same contents. Their modification
    times are not compared."""
    return (sorted((item["path"], item["sha256"]) for item in mine)
            == sorted((item["path"], item["sha256"]) for item in theirs))


# --- the summary ---------------------------------------------------------------------------------------------

def checked(home):
    """The checked load (incoming/checked.json), or None when there is none."""
    value = _read_own(home, _incoming_rel(CHECKED_FILE), KIND_CHECKED)
    if value is None or value.get("status") not in (STATUS_UP_TO_DATE, STATUS_READY, STATUS_CONFLICT,
                                                     STATUS_NO_RECORD):
        return None
    return value


def summary(home, checked_load=None):
    """What a checked load found, for the state machine and the tutor:

      status        up_to_date, ready, conflict or no_record
      mode          whole or changed; why_whole says why a changed load read everything
      head          {"gen", "plan", "version", "saved_at", "device", "seq"} of the head read
      learner       {"created_at", "name"} the head names (for a new working copy's link)
      keys          {action: [keys]}: write, same, kept_local, remove, conflict, not_held
      failed        [{"key", "what", "problem"}]: parts that failed their checks, in words
      core          where the core came from: loaded, unchanged, kept core, this folder's own,
                    or rebuilt from the history; core_date is a kept core's date
      backups       the dates of the kept cores that come back as backups/state-<date>.json
      strays        how many stray documents the listing found, and how many the next commit
                    may adopt (None without a full listing)
      whole         whether incoming/record/ holds every part the record holds
      record_dir    the absolute path of incoming/record/ (the other record for common_point)
      replace_ready whether apply(replace=True) can make the folder exactly the record
      rounds, reads, bytes   how many rounds and reads the load took, and the bytes read
      say           words for the learner when a part failed its check, or None
    """
    if checked_load is None:
        checked_load = checked(home)
    if checked_load is None:
        raise _no_load()
    head = checked_load.get("head")
    out = {"status": checked_load["status"], "mode": checked_load["mode"], "why_whole": checked_load.get("why_whole"),
           "rounds": checked_load.get("rounds"), "reads": checked_load.get("reads"),
           "bytes": checked_load.get("bytes"), "record_dir": record_dir(home),
           "whole": checked_load["mode"] == MODE_WHOLE, "head": None, "learner": None, "keys": {},
           "failed": [], "core": checked_load.get("core"), "core_date": checked_load.get("core_date"),
           "backups": [item["date"] for item in checked_load.get("backups") or []], "strays": None,
           "replace_ready": False, "say": None}
    if head is None:
        return out
    out["head"] = {"gen": head["gen"], "plan": head["plan"], "version": checked_load["version"],
                   "saved_at": head.get("saved_at"), "device": head.get("device"), "seq": head.get("seq")}
    out["learner"] = dict(head["learner"])
    if checked_load["status"] == STATUS_UP_TO_DATE:
        return out
    base = syncstate.read_base(home, damaged_as_missing=True) if checked_load["linked"] else None
    actions = classify(checked_load, base, syncstate.scan(home, base=base))
    grouped = dict((action, []) for action in ACTIONS)
    for key, action in sorted(actions.items()):
        grouped[action].append(key)
    out["keys"] = grouped
    out["failed"] = [{"key": key, "what": syncpack.describe_key(key), "problem": problem}
                     for key, problem in sorted(checked_load["failed"].items())]
    if checked_load.get("strays") is not None:
        found = checked_load["strays"]
        out["strays"] = {"found": len(found["strays"]),
                         "adoptable": len(syncpack.adoptable_strays(found["strays"], found["head_version"]))}
    out["replace_ready"] = _replace_problem(checked_load, actions) is None
    out["say"] = _say(checked_load, home)
    return out


# A damaged part stays damaged in the shared record until a folder that holds it intact repairs
# it (`sync verify`), and no device is told what another one found. So the device that finds
# the damage says where the repair can be made.
SAY_REPAIR_ON_A_COMPUTER = ("If you also keep Etta in a folder on a computer, open Etta there and ask it to check "
                            "your shared record: it can repair this from that folder's own copy.")
SAY_REPAIR_ON_ANOTHER = ("If you keep Etta in a folder on another computer, open Etta there and ask it to check "
                         "your shared record: it can repair this from that folder's own copy.")


def say_of(home, checked_load):
    """The words `apply` gives for this checked load, or None: for a caller that finds the
    folder has already taken it, after the call that applied it stopped before saying them."""
    return _say(checked_load, home)


def _say(checked_load, home=None):
    """Words for the learner about what did not pass its check (section 6.5), or None. With
    `home`, a chat's working copy and a folder taking its first load are also told where a
    part that failed can be repaired: neither held the part before, so neither can repair it."""
    sentences = []
    core = checked_load.get("core")
    if core == CORE_KEPT:
        sentences.append("The part of your saved record holding your plan and progress didn't pass its check, so "
                         "I loaded the copy kept from %s and brought it up to date from your history."
                         % _date_words(checked_load.get("core_date")))
    elif core == CORE_OWN:
        sentences.append("The part of your saved record holding your plan and progress didn't pass its check, so "
                         "I kept this folder's own copy and brought it up to date from your history.")
    elif core == CORE_REBUILT:
        sentences.append("The part of your saved record holding your plan and progress didn't pass its check, and "
                         "no earlier copy of it did either, so I rebuilt your plan and progress from your history.")
    if core in (CORE_KEPT, CORE_REBUILT) and home is not None and _open_quiz_missing(home):
        # The quiz in progress travels in the part that failed, and the history cannot give it back.
        sentences.append("Your history shows a quiz that was still in progress, and this copy does not have it: "
                         "the device it was started on may still hold it, so open Etta there to carry on with it.")
    failed = sorted(checked_load.get("failed") or {})
    if len(failed) == 1:
        sentences.append("One part of your saved record didn't pass its check: %s." % syncpack.describe_key(failed[0]))
    elif failed:
        sentences.append("%d parts of your saved record didn't pass their checks: %s."
                         % (len(failed), _join(syncpack.describe_key(key) for key in failed)))
    if not sentences:
        return None
    sentences.append("Everything else is loaded.")
    if failed and home is not None and (not checked_load.get("linked")
                                        or syncstate.working_copy_name(home) is not None):
        sentences.append(SAY_REPAIR_ON_A_COMPUTER)
    return " ".join(sentences)


# --- applying -----------------------------------------------------------------------------------------------

@store.as_writer
def apply(home, replace=False, keep=(), link=None, now=None):
    """Move the checked load into the folder. Returns {"applied": True, "status": "applied",
    "written", "removed", "backups", "keys", "not_held", "core", "say"}, or {"applied": False,
    "status": "conflict" or "stale", ...} when nothing was moved.

    Without `replace` (the merge of section 7.2), the keys are classified again against the
    folder as it is now: if anything conflicts, nothing is moved. With `replace` (after the
    state machine has set the sitting aside, or a join chose the record), the folder's carried
    files become exactly the record's, except the paths in `keep` (relative paths, never
    removed) and the keys not held (left alone).

    `link` is the link.json of a folder not yet linked (syncstate.make_link for this record):
    written once the files make the folder an Etta home, and before base.json."""
    checked_load = checked(home)
    if checked_load is None:
        raise _no_load()
    if checked_load["status"] not in (STATUS_READY, STATUS_CONFLICT):
        raise ValueError("a load that found %s has nothing to apply" % checked_load["status"].replace("_", " "))
    pending = syncstate.apply_pending(home)
    if pending is not None:
        raise syncstate.load_unfinished(pending)
    if isinstance(keep, str) or not all(isinstance(path, str) for path in keep):
        raise ValueError("the paths to keep are a list of relative paths, not %r" % (keep,))
    linked = syncstate.read_link(home)
    if linked is None:
        if link is None:
            raise ValueError("a folder that is not linked needs the link to write (syncstate.make_link)")
        if link.get("rec") != checked_load["rec"] or (link.get("learner") or {}).get("created_at") \
                != checked_load["created_at"] or link.get("slug") != checked_load["slug"]:
            raise ValueError("the link to write is not for the record this load read")
    elif linked["rec"] != checked_load["rec"]:
        raise ValueError("this folder is linked to another record than the one this load read")
    base = syncstate.read_base(home, damaged_as_missing=True) if linked is not None else None
    if _base_mark(base) != checked_load.get("base"):
        return {"applied": False, "status": STATUS_STALE,
                "reason": "this folder saved to or loaded from the shared record after this load was read; read it "
                          "again"}
    found = syncstate.scan(home, base=base)
    actions = classify(checked_load, base, found)
    if replace:
        problem = _replace_problem(checked_load, actions)
        if problem:
            raise ValueError(problem)
    elif CONFLICT in actions.values():
        return {"applied": False, "status": STATUS_CONFLICT,
                "conflicts": sorted(key for key, action in actions.items() if action == CONFLICT)}
    moves = _moves(home, checked_load, actions, found, replace, set(keep))
    moves["link"] = link if linked is None else None
    _verify_sources(home, checked_load, moves)
    _write_json(home, _incoming_rel(MOVES_FILE), moves)
    syncstate.begin_apply(home, {"moves": MOVES_FILE, "rec": checked_load["rec"], "gen": checked_load["head"]["gen"],
                                 "plan": checked_load["head"]["plan"], "version": checked_load["version"]}, now=now)
    return _perform(home, checked_load, moves, now)


def _replace_problem(checked_load, actions):
    """Why apply(replace=True) cannot make the folder exactly the record, or None."""
    records = checked_load["records"]
    missing = sorted(key for key, action in actions.items()
                     if key in checked_load["head"]["parts"] and key not in records and action == KEPT_LOCAL)
    if missing:
        return ("this load did not read %s, which this folder changed; load the whole record before replacing "
                "the folder's files" % _join(missing))
    return None


# What an apply does to the folder's files, key by key, before it is put into moves.json.
_FileMoves = collections.namedtuple("_FileMoves", (
    "write",        # [[path, key]] to copy from incoming/record/ into the folder, the core last
    "remove",       # paths of the folder to remove
    "index_keys",   # the keys whose files are the record's once the moves are made
    "gone",         # the keys the folder no longer holds any file of
    "kept_index",   # {key: files} the index keeps for keys not held, as this folder has them
))


def _moves(home, checked_load, actions, found, replace, keep):
    """The writes, removals, backups and index entries of an apply, worked out once and kept in
    moves.json, so that an interrupted apply is finished exactly as it began.

    This is the plan of an apply and _perform is its making: nothing is changed here (the one
    look at the disk is whether a backup's name is already taken)."""
    if not replace:
        keep = keep | _quiz_to_keep(home, checked_load)
    files = _file_moves(checked_load, actions, found, replace, keep)
    backups = _backups_to_bring(home, checked_load)
    index, from_disk = _index_after(checked_load, actions, files, replace)
    not_held = sorted(key for key, action in actions.items()
                      if action == NOT_HELD and key in checked_load["head"]["parts"] and key != partkeys.CORE)
    moves = _envelope(KIND_MOVES)
    moves.update({"write": files.write, "remove": sorted(set(files.remove)), "backups": backups,
                  "index": index, "index_from_disk": sorted(from_disk),
                  "gone": sorted(set(files.gone)), "whole_index": checked_load["mode"] == MODE_WHOLE,
                  "not_held": not_held, "replace": bool(replace), "keep": sorted(keep), "actions": actions})
    return moves


# The events that end a quiz in progress. An import replaces the whole record, the quiz in
# progress with it (the learner was asked: would_discard_quiz), so it counts as an end.
_QUIZ_ENDS = ("quiz_record", "testout_failed", "quiz_discard", "quiz_expired", "import")


def _quiz_left_open(home):
    """The id of the quiz that the history shows in progress, as the history will stand once
    this load is in the folder (the loaded copy of a day's file in place of the folder's): the
    last quiz started, when no event after it ends it. None when there is none, or when the
    start names no quiz."""
    files = {}
    for folder in (home, record_dir(home)):
        for path in store.history_paths(folder):
            files[os.path.relpath(path, folder)] = path
    events = []
    for rel in sorted(files):
        events.extend(store.events_in(files[rel]))
    open_id = None
    for event in sorted(events, key=lambda event: event["seq"]):
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if event.get("type") == "quiz_new":
            open_id = payload.get("quiz_id")
        elif event.get("type") in _QUIZ_ENDS:
            open_id = None
    return open_id if isinstance(open_id, str) else None


def _quiz_to_keep(home, checked_load):
    """The paths a merge must not remove for the sake of the folder's quiz in progress: its file
    (store.PENDING_FILE), when the loaded record holds no quiz in progress of its own and the
    history, as this load leaves it, still shows the folder's quiz in progress.

    A record's core that was repaired by another device (a kept core, or one rebuilt from the
    history) comes without the quiz in progress, which travels in the core and nowhere else.
    Taking that core as it is would remove a sound quiz here without a word, and no copy of it
    would be left anywhere (C018). A quiz that another device recorded, dropped or let expire
    has that event in the history, and is removed as before; so is one the record replaces
    with its own. The file kept is new to the folder's index, so the next save carries it."""
    if any(item["path"] == store.PENDING_FILE for item in checked_load["records"].get(partkeys.CORE, [])):
        return set()
    mine = store.read_pending(home)
    quiz_id = mine.get("quiz_id") if isinstance(mine, dict) else None
    if not quiz_id or _quiz_left_open(home) != quiz_id:
        return set()
    return {store.PENDING_FILE}


def _open_quiz_missing(home):
    """Whether the history shows a quiz in progress that neither the loaded record nor this
    folder holds (see _quiz_to_keep for how a load comes to lack it)."""
    open_id = _quiz_left_open(home)
    if open_id is None:
        return False
    for folder in (record_dir(home), home):
        pending = store.read_pending(folder)
        if isinstance(pending, dict) and pending.get("quiz_id") == open_id:
            return False
    return True


def _file_moves(checked_load, actions, found, replace, keep):
    """What each key's action means for the folder's files (a _FileMoves). A key takes one of
    four ways: not held (nothing moves), no longer in the record at all (replace only: its
    files go), removed by the store (its files go), or the record's files (they are written)."""
    records = checked_load["records"]
    local = found["parts"]
    whole = checked_load["mode"] == MODE_WHOLE
    fallback = checked_load.get("core") in (CORE_KEPT, CORE_REBUILT)
    untouched = None
    if found["trusted"]:
        touched = _touched_keys(found)
        untouched = set(key for key in local if key not in touched)
    out = _FileMoves(write=[], remove=[], index_keys=[], gone=[], kept_index={})
    for key, action in sorted(actions.items()):
        mine = dict((item["path"], item) for item in local.get(key, []))
        if action == NOT_HELD:
            if whole and untouched is not None and key in untouched:
                # The new index holds exactly the files given: keep this key's entries, so that a
                # later load can tell whether the folder's own copy changed.
                out.kept_index[key] = [dict(item) for item in local[key]]
            continue
        if action in (WRITE, SAME, CONFLICT, KEPT_LOCAL, REMOVE) and replace and key not in records \
                and key not in checked_load["head"]["parts"]:
            out.remove.extend(path for path in sorted(mine) if path not in keep)
            out.gone.append(key)
            continue
        if action == REMOVE:
            out.remove.extend(sorted(mine))
            out.gone.append(key)
            continue
        if action in (WRITE, CONFLICT) or (action == SAME and key in records) \
                or (replace and action == KEPT_LOCAL and key in records):
            # A core that came from a fallback is not the record's own, which failed its check:
            # this folder's other core files (a quiz in progress in pending/) stay.
            _take_record_files(out, key, action, mine, records.get(key, []), keep,
                               clears_others=not (key == partkeys.CORE and fallback))
    out.write.sort(key=lambda item: (item[1] == partkeys.CORE, item[0]))    # the core last
    return out


def _take_record_files(out, key, action, mine, theirs, keep, clears_others):
    """Plan one key whose files become the record's: write each file the folder lacks or holds
    differently, and, with `clears_others`, remove the folder's files of the key that the
    record does not list (never a path in `keep`). A key whose files are already the same
    (SAME) writes and removes nothing, and is still entered in the index."""
    for item in theirs:
        have = mine.get(item["path"])
        if have is None or have["sha256"] != item["sha256"] or have["mtime_ns"] != item["mtime_ns"]:
            if action != SAME:
                out.write.append([item["path"], key])
    if action != SAME and clears_others:
        listed = set(item["path"] for item in theirs)
        out.remove.extend(path for path in sorted(mine) if path not in listed and path not in keep)
    out.index_keys.append(key)


def _backups_to_bring(home, checked_load):
    """[{"path", "pid"}] of the kept cores to copy in as backups/state-<date>.json: each one
    whose name is not yet taken in the folder."""
    backups = []
    for item in checked_load.get("backups") or []:
        rel = _BACKUP % item["date"]
        if not os.path.lexists(_local_path(home, rel)):
            backups.append({"path": rel, "pid": item["pid"]})
    return backups


def _index_after(checked_load, actions, files, replace):
    """(index, from_disk): the files index.json will describe once the moves are made, by key,
    and the keys whose entries take their modification times from the disk then."""
    records = checked_load["records"]
    index, from_disk = dict(files.kept_index), []
    for key in files.index_keys:
        if checked_load.get("core") in (CORE_KEPT, CORE_OWN, CORE_REBUILT) and key == partkeys.CORE:
            continue            # left out, so the next save writes a sound core to the store again
        index[key] = records[key]
        from_disk.append(key)       # the folder now holds exactly these files: their own times
    if checked_load["mode"] == MODE_WHOLE and not replace:
        # Keys this folder changed and the store did not: index.json describes the record's files,
        # so the next scan finds this folder's changes and the next save carries them.
        for key, action in actions.items():
            if action == KEPT_LOCAL and key in records:
                index[key] = records[key]
    return index, from_disk


def _verify_sources(home, checked_load, moves):
    """Check every file about to be moved against its size and SHA-256 as the record gives them,
    before anything in the folder changes."""
    folder = record_dir(home)
    want = _source_entries(checked_load)
    for path, _ in moves["write"]:
        entry = want[path]
        source = _local_path(folder, path)
        try:
            if os.path.getsize(source) != entry["size"] or _sha256_file(source) != entry["sha256"]:
                raise OSError("it does not match the record")
        except OSError:
            raise EttaError(syncpack.DAMAGED,
                            "The loaded copy of %s in .etta-sync/incoming/ no longer matches the shared record, so it "
                            "was not moved into the folder." % path,
                            "Run `sync next --start` to load the record again. Nothing in the folder was changed.")


def _source_entries(checked_load):
    """{path: {"path", "size", "sha256", "mtime_ns"}} of every file the checked record holds."""
    out = {}
    for files in checked_load["records"].values():
        for item in files:
            out[item["path"]] = item
    return out


def _perform(home, checked_load, moves, now):
    """Make the moves (the apply has been marked begun), then record base.json and index.json, and
    end the apply. Run again from the start, it finishes an interrupted apply.

    The order is the module's: the record's files, the backups, the removals, the link, base.json,
    index.json, strays.json, and only then the end of the apply and the clearing of incoming/."""
    written = _write_record_files(home, checked_load, moves)
    backups = _bring_backups(home, moves)
    removed = []
    for path in moves["remove"]:
        removed.extend(store.remove_raw(home, path))
    if moves.get("link") is not None and syncstate.read_link(home) is None:
        syncstate.write_link(home, moves["link"])
    head, version = checked_load["head"], checked_load["version"]
    syncstate.write_base(home, head, version, syncstate.HOW_LOADED, now=now, not_held=moves["not_held"])
    _write_index(home, moves)
    _keep_strays(home, checked_load)
    syncstate.end_apply(home)
    syncstate.clear_incoming(home)
    actions = moves["actions"]
    grouped = dict((action, sorted(key for key, found in actions.items() if found == action)) for action in ACTIONS)
    return {"applied": True, "status": "applied", "written": written, "removed": len(removed),
            "backups": backups, "keys": grouped, "not_held": moves["not_held"], "core": checked_load.get("core"),
            "head": {"gen": head["gen"], "plan": head["plan"], "version": version},
            "say": _say(checked_load, home)}


def _write_record_files(home, checked_load, moves):
    """Copy the files the moves name from incoming/record/ into the folder, each with the record's
    modification time, and return how many were written. Each is checked once more against the
    record's size and SHA-256 as it is read. A file already in place is skipped, which is what
    makes running an interrupted apply again safe."""
    folder = record_dir(home)
    sources = _source_entries(checked_load)
    written = 0
    for path, _ in moves["write"]:
        entry = sources[path]
        with open(_local_path(folder, path), "rb") as handle:
            data = handle.read()
        if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise EttaError(syncpack.DAMAGED,
                            "The loaded copy of %s in .etta-sync/incoming/ no longer matches the shared record." % path,
                            "Run `sync next --start` to load the record again; it repairs what this load left "
                            "half done. The learner's own work is safe.")
        if not _in_place(_local_path(home, path), entry):
            store.write_raw(home, path, data, entry["mtime_ns"])
            written += 1
    return written


def _in_place(local, entry):
    """Whether the file at `local` is already the record's: its size, its modification time and
    its SHA-256, checked in that order. A file that cannot be read is not."""
    try:
        info = os.stat(local)
        return info.st_size == entry["size"] and str(info.st_mtime_ns) == entry["mtime_ns"] \
            and _sha256_file(local) == entry["sha256"]
    except OSError:
        return False


def _bring_backups(home, moves):
    """Copy each kept core's state.json into the folder as the backup the moves name, with its own
    modification time. Returns the paths written; a kept core that cannot be read is passed over."""
    backups = []
    for item in moves["backups"]:
        source = _local_path(_kept_dir(home, item["pid"]), _STATE_FILE)
        try:
            with open(source, "rb") as handle:
                data = handle.read()
            mtime = os.stat(source).st_mtime_ns
        except OSError:
            continue
        store.write_raw(home, item["path"], data, mtime)
        backups.append(item["path"])
    return backups


def _write_index(home, moves):
    """Write index.json for the files the folder holds now that the moves are made: the whole index
    after a whole load, otherwise only the keys this load touched and the keys that are gone."""
    files_by_key = {}
    from_disk = set(moves["index_from_disk"])
    for key, files in moves["index"].items():
        files_by_key[key] = _index_entries(home, files, key in from_disk)
    if moves["whole_index"]:
        syncstate.update_index(home, files_by_key, whole=True)
    else:
        gone = [key for key in moves["gone"] if key not in files_by_key and key != partkeys.LOOSE
                and partkeys.is_key(key)]
        syncstate.update_index(home, files_by_key, gone=gone)


def _index_entries(home, files, from_disk):
    """One key's index entries. With `from_disk` the folder holds exactly these files, so each
    entry takes the modification time the file has on disk (when its size still agrees), and a
    file that is not there is left out; otherwise the entries are the record's as given."""
    entries = []
    for item in files:
        entry = {"path": item["path"], "size": item["size"], "sha256": item["sha256"], "mtime_ns": item["mtime_ns"]}
        if from_disk:
            try:
                info = os.stat(_local_path(home, item["path"]))
            except OSError:
                continue
            if info.st_size == item["size"]:
                entry["mtime_ns"] = str(info.st_mtime_ns)
        entries.append(entry)
    return entries


def _keep_strays(home, checked_load):
    """Write .etta-sync/strays.json when this load's full listing looked for stray documents."""
    strays = checked_load.get("strays")
    if strays is not None:
        out = _envelope(KIND_STRAYS)
        out.update(strays)
        out["rec"] = checked_load["rec"]
        out["found_at"] = checked_load.get("checked_at")
        _write_json(home, STRAYS_PATH, out)


@store.as_writer
def finish_pending(home, now=None):
    """Finish a load that was interrupted while being moved into place: None when there is none.

    The moves are made again from the start, exactly as planned (writing a file that is already
    in place is skipped). When what the apply needs cannot be read anymore, the half-applied
    mark is removed and {"applied": False, "status": "abandoned", "reason"} comes back: the next
    load compares the folder with the record afresh, and keys whose files already match the
    record count as the same, so nothing is lost."""
    pending = syncstate.apply_pending(home)
    if pending is None:
        return None
    details = pending.get("details") or {}
    checked_load = checked(home)
    moves = _read_own(home, _incoming_rel(MOVES_FILE), KIND_MOVES)
    usable = checked_load is not None and moves is not None and details.get("moves") == MOVES_FILE \
        and checked_load.get("rec") == details.get("rec") and checked_load["head"]["gen"] == details.get("gen") \
        and checked_load["head"]["plan"] == details.get("plan")
    if usable:
        try:
            return _perform(home, checked_load, moves, now)
        except EttaError as exc:
            if exc.code != syncpack.DAMAGED:
                raise
            reason = exc.message
    else:
        reason = "what the interrupted load needed to finish could not be read"
    syncstate.end_apply(home)
    syncstate.clear_incoming(home)
    return {"applied": False, "status": "abandoned", "reason": reason}


# --- stray documents for the next save (section 2.6) ----------------------------------------------------------

def read_strays(home):
    """.etta-sync/strays.json: the stray documents the last full listing found, or None."""
    value = _read_own(home, STRAYS_PATH, KIND_STRAYS)
    if value is None or not isinstance(value.get("strays"), list) or _whole(value.get("head_version")) is None:
        return None
    return value


def strays_for_save(home, base=None):
    """[[slot id, version]] of the stray documents the next commit may adopt into free (for
    syncpack.plan_save's `adopt`): found by a full listing, still neither named nor free in this
    folder's base head, and written by a save that expected a head version below the base's
    version, so that save can never commit. [] when there are none, or no base.

    `base` is this folder's base.json (read from the folder when not given)."""
    if base is None:
        base = syncstate.read_base(home, damaged_as_missing=True)
    found = read_strays(home)
    if base is None or found is None or found.get("rec") != base["rec"]:
        return []
    head = base["head"]
    known = set(syncpack.named_slots(head))
    known.update(item[0] for item in head.get("free", []))
    strays = [item for item in found["strays"]
              if isinstance(item, dict) and syncids.is_slot_id(item.get("slot")) and item["slot"] not in known]
    return syncpack.adoptable_strays(strays, base["version"])
