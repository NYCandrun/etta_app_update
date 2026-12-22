"""Helpers the sync tests drive live code with, which the engine itself no longer carries.

Until 1.15 the engine held these functions although nothing in it called them (C148): the
save's calls are planned by syncpack.plan_save, a load unpacks one part at a time with
syncpack.unpack_part, and a save takes its adoptable strays from syncsave.adoptable. The
tests used them as a convenience, to split made-up documents into calls, to unpack a whole
packed record in one go, and to ask which strays the next save would adopt. So they were
moved here, out of the engine, and say what they are: test helpers.

    plan_calls, write_steps, call_bytes      were in syncsteps.py
    record_keys, iter_record,
    unpack_record, unpack_into               were in syncpack.py
    strays_for_save                          was in syncload.py; now asks syncsave.adoptable

Each calls into the engine for the rule that is live (syncsteps.call_limit, write_step and
the checks of a document; syncpack.unpack_part; syncsave.adoptable), so a test that goes
through a helper still tests that rule. The order plan_calls puts a save's documents in is
this file's own, and the tests that check it (test_sync_steps.CallBudget) check this
helper: the engine's own order is plan_save's, tested in test_sync_pack.py.

Standard library only.
"""

import sys

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import partkeys, store, syncids, syncload, syncpack, syncsave, syncstate, syncsteps  # noqa: E402


# --- a save's documents split into calls (was syncsteps.plan_calls) ---------------------------------

def write_steps(artifact, documents, limit=None):
    """The write steps of a whole save: its documents split into calls by plan_calls (the
    commit call, holding the head, last), each call made into a step by syncsteps.write_step,
    with its own retry key."""
    return [syncsteps.write_step(artifact, call) for call in plan_calls(documents, limit)]


def plan_calls(documents, limit=None):
    """A save's documents split into write calls, in the order to send them; the last call is
    the commit call, which holds the head.

    Each document is a dict with "path", "expect_version" (a whole number, or syncsteps.NEW)
    and "bytes" (its size exactly as sent); the same dicts come back, grouped. `limit` is a
    learned limit as syncsteps.call_limit takes it.

    - The commit call holds the head, the directory entry etta/<record id> if the save writes
      one, every document written with an expected version (a slot reused from `free`), and
      as many new slots as fit.
    - New slots that do not fit go first, in earlier calls, packed as tightly as they go.
    - When the head, the directory entry and the reused slots do not all fit in one call
      (a surface that takes one document a call, or a small learned limit), every document
      goes in a call of its own: new slots first, then reused slots, then the directory
      entry, then the head.
    """
    limit = syncsteps.call_limit(limit)
    if not isinstance(documents, (list, tuple)) or not documents:
        raise ValueError("a save writes at least its head")
    docs = [syncsteps._checked_document(item, need_file=False, need_hash=False, need_bytes=True)
            for item in documents]
    syncsteps._check_unique_paths(docs)
    head = _head_of_one_record(docs)
    entries = [item for item in docs if _is_entry_path(item["path"])]
    order = dict((id(item), number) for number, item in enumerate(docs))
    new_mark = syncsteps.NEW
    reused = [item for item in docs if item is not head and item not in entries and item["expect_version"] != new_mark]
    new = [item for item in docs if item is not head and item not in entries and item["expect_version"] == new_mark]
    fixed = reused + entries + [head]
    room_documents = limit[syncsteps.LIMIT_DOCUMENTS] - len(fixed)
    room_bytes = limit[syncsteps.LIMIT_BYTES] - sum(item["bytes"] for item in fixed)
    if room_documents < 0 or room_bytes < 0:
        return [[item] for item in new + reused + entries + [head]]
    beside, earlier = _packed_new_slots(new, order, room_documents, room_bytes, limit)
    calls = [sorted(call, key=lambda item: order[id(item)]) for call in earlier]
    calls.sort(key=lambda call: order[id(call[0])])
    calls.append(sorted(beside, key=lambda item: order[id(item)]) + reused + entries + [head])
    return calls


def call_bytes(call):
    """The bytes of documents in one call, as plan_calls counts them."""
    return sum(item["bytes"] for item in call)


def _parts_of(path):
    """The segments of a store path, or None for anything that is not one."""
    if not isinstance(path, str) or not path or path != path.strip("/") or "//" in path:
        return None
    return path.split("/")


def _is_head_path(path):
    """Whether a store path is a record's head: etta/<record id>/p/head."""
    parts = _parts_of(path)
    return parts is not None and len(parts) == 4 and path == syncids.head_path(parts[1])


def _is_entry_path(path):
    """Whether a store path is a record's directory entry: etta/<record id>."""
    parts = _parts_of(path)
    return parts is not None and len(parts) == 2 and parts[0] == syncids.STORE_ROOT


def _record_of(path):
    """The record id in a store path under etta/, or None for a path that is not under it."""
    parts = _parts_of(path)
    return parts[1] if parts is not None and len(parts) >= 2 and parts[0] == syncids.STORE_ROOT else None


def _head_of_one_record(docs):
    """The head among a save's documents, once they are seen to be the documents of one record
    under etta/ with exactly one head among them."""
    records = set(_record_of(item["path"]) for item in docs)
    if len(records) != 1 or None in records:
        raise ValueError("one save writes the documents of one record under %s/, not %s"
                         % (syncids.STORE_ROOT, sorted(str(rec) for rec in records)))
    heads = [item for item in docs if _is_head_path(item["path"])]
    if len(heads) != 1:
        raise ValueError("a save writes its head exactly once, not %d times" % len(heads))
    return heads[0]


def _packed_new_slots(new, order, room_documents, room_bytes, limit):
    """Where a save's new slots go: (those that fit in the commit call, which has room for
    `room_documents` more documents and `room_bytes` more bytes; the earlier calls that hold
    the rest). Each new slot, largest first, goes beside the head if it still fits there,
    else into the first earlier call with room for it, else into a new earlier call. `order`
    maps the id() of each document to its place in the list given."""
    by_size = sorted(new, key=lambda item: (-item["bytes"], order[id(item)]))
    beside, earlier = [], []
    for item in by_size:
        if room_documents >= 1 and item["bytes"] <= room_bytes:
            beside.append(item)
            room_documents -= 1
            room_bytes -= item["bytes"]
            continue
        for call in earlier:
            if len(call) < limit[syncsteps.LIMIT_DOCUMENTS] \
                    and call_bytes(call) + item["bytes"] <= limit[syncsteps.LIMIT_BYTES]:
                call.append(item)
                break
        else:
            earlier.append([item])
    return beside, earlier


# --- a whole packed record unpacked in one go (was syncpack.unpack_record and unpack_into) ----------

def record_keys(head, keys=None):
    """The keys to unpack, in the order they are applied: sorted, with "loose" last."""
    chosen = sorted(head["parts"]) if keys is None else sorted(set(keys))
    missing = [key for key in chosen if key not in head["parts"]]
    if missing:
        raise ValueError("the head has no part %s" % ", ".join(missing))
    return [key for key in chosen if key != partkeys.LOOSE] + [key for key in chosen if key == partkeys.LOOSE]


def iter_record(head, docs, keys=None):
    """Unpack the parts of a checked head one at a time with syncpack.unpack_part, "loose"
    last: yields (key, part, None) for a part that passed every check, and (key, None, the
    Damaged error) for one that did not. A newer format or a missing lzma module is raised,
    not yielded: no part can be read."""
    for key in record_keys(head, keys):
        try:
            yield key, syncpack.unpack_part(head["rec"], key, head["parts"][key], docs), None
        except syncpack.Damaged as exc:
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


# --- the strays the next save may adopt (was syncload.strays_for_save) ------------------------------

def strays_for_save(home, base=None):
    """[[slot id, version]] of the stray documents the next save of this folder may adopt into
    "free", worked out as a save works them out (sync._plan and syncsave.plan): the strays
    the last full listing kept in .etta-sync/strays.json (syncload.read_strays), given to
    syncsave.adoptable with this folder's base head and its version. [] when there are
    none, or no base.

    `base` is this folder's base.json (read from the folder when not given)."""
    if base is None:
        base = syncstate.read_base(home, damaged_as_missing=True)
    found = syncload.read_strays(home)
    if base is None or found is None:
        return []
    return syncsave.adoptable(found["strays"], base["head"], base["version"])
