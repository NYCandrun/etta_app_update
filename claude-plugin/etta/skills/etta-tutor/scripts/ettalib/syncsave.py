"""Saving a linked folder to the shared learner record: the save plan, its write steps, and what
happens after each reply. Nothing here writes outside .etta-sync/ or calls the store (the shared
record's database, not store.py). syncpack.py explains part, slot, head, base head and commit call.

Every function `sync next` calls returns a dict whose "action" says what to do next:

  write      print result["step"]; its reply goes to confirm(), refused() or lost()
  read_head  print result["step"], a read of the head; give what it saved to settle()
  wait       print result["step"], a pause the store asked for; then call plan() again
  confirmed  the save landed and is recorded. result["behind"] is True when another device has
             already saved on top of it, so the folder should load what changed
  moved      another device saved first, so this save can never land: load the newer record and
             replay this sitting on top of it
  cannot     this save cannot be made from here; result["kind"] says why (CANNOT_KINDS)
  nothing    nothing changed since the base, or no save is waiting for that reply
  then       no plan can be made yet: result["then"] is the command to run first
"""

import json
import os

from . import clock, partkeys, shape, store, syncids, syncpack, syncstate, syncsteps
from . import constants as C
from .errors import EttaError

# --- results -----------------------------------------------------------------------------

WRITE = "write"
READ_HEAD = "read_head"
WAIT = "wait"
CONFIRMED = "confirmed"
MOVED = "moved"
CANNOT = "cannot"
NOTHING = "nothing"
THEN = "then"

CANNOT_STORE_FULL = "store_full"
CANNOT_NO_ACCESS = "no_access"
CANNOT_TOO_LARGE = "too_large"          # the store refused even a call of one document
CANNOT_HEAD_TOO_LARGE = "head_too_large"    # the head no longer fits in one document or one call
CANNOT_REFUSED = "refused"              # the store keeps refusing, or SAVE_ATTEMPTS tries did not land
CANNOT_RECORD_MISSING = "record_missing"
CANNOT_KINDS = (CANNOT_STORE_FULL, CANNOT_NO_ACCESS, CANNOT_TOO_LARGE, CANNOT_HEAD_TOO_LARGE, CANNOT_REFUSED,
                CANNOT_RECORD_MISSING)

# A try refused for its size does not count: each one lowers the call limit, so they come to an end.
SAVE_ATTEMPTS = C.SYNC_SAVE_ATTEMPTS

PLAN_KIND = "etta-save"
HEAD_FILE = "head.json"
ENTRY_FILE = "entry.json"
PACKED_FILE = "packed.json"     # each packed key's files, as index.json will record them

CALL_WAITING = "waiting"        # not printed yet
CALL_SENT = "sent"              # printed: the tutor may or may not have made it
CALL_DONE = "done"
CALL_REFUSED = "refused"
CALL_STATES = (CALL_WAITING, CALL_SENT, CALL_DONE, CALL_REFUSED)

# Why the head is being read (plan.json "awaiting").
WHY_CHECK = "check"
WHY_LOST = "lost"
WHY_MISMATCH = "mismatch"       # the reply gave a version other than the one expected
WHY_CONFLICT = "conflict"       # the store refused a version
WHY_UNKNOWN = "unknown"         # the store refused for a reason Etta does not recognize
WHYS = (WHY_CHECK, WHY_LOST, WHY_MISMATCH, WHY_CONFLICT, WHY_UNKNOWN)

THEN_CHECK = "sync next --check"
THEN_NEXT = "sync next"

CALL_MARK_CHARS = 8

# --- every field of out/plan.json --------------------------------------------------------------
# MADE marks a field every new plan has. Any other is added after a reply, or is there only in some cases.
# shape.VALUE marks a field that is never null.

MADE = "made"

_F, _V = shape.Field, shape.VALUE
_SLOTS = shape.Many(shape.Many(shape.ANYTHING))    # [[slot id, version], ...]

# One document of a call. "expect_version" is its version before the write ("new" for one that must
# not exist), and "version" the one after it.
PLAN_DOCUMENT = (
    _F("path", shape.TEXT, _V, MADE),
    _F("from_file", shape.TEXT, _V, MADE),
    _F("expect_version", shape.ANYTHING, _V, MADE),
    _F("bytes", shape.WHOLE, _V, MADE),
    _F("sha256", shape.TEXT, _V, MADE),
    _F("version", shape.WHOLE, _V, MADE),
    _F("slot", shape.TEXT, _V),                     # a slot's document only: its slot id
)

# A reply that gives "confirm_version" for "confirm_path" confirms the call. The commit call is the one
# with the head.
PLAN_CALL = (
    _F("documents", shape.Many(PLAN_DOCUMENT), _V, MADE),
    _F("retry_key", shape.TEXT, _V, MADE),
    _F("confirm_path", shape.TEXT, _V, MADE),
    _F("confirm_version", shape.WHOLE, _V, MADE),
    _F("commit", shape.FLAG, _V, MADE),
    _F("status", shape.TEXT, _V, MADE),
    _F("lost", shape.WHOLE, _V, MADE),
)

# What a plan that did not land asks of the next plan.
PLAN_NEXT = (
    _F("base_version", shape.WHOLE, _V, MADE),
    _F("base_plan", shape.TEXT, MADE),
    _F("drop_free", shape.Many(shape.TEXT), _V, MADE),
    _F("reuse", shape.FLAG, _V, MADE),
    _F("omit_entry", shape.FLAG, _V, MADE),
    _F("attempts", shape.WHOLE, _V, MADE),
    _F("fresh_slot_replans", shape.WHOLE, _V, MADE),
    _F("unknown_refusals", shape.WHOLE, _V, MADE),
)

PLAN = (
    _F("plan", shape.TEXT, _V, MADE),               # the plan id
    _F("kind", shape.TEXT, _V, MADE),
    _F("slug", shape.TEXT, _V, MADE),
    _F("rec", shape.TEXT, _V, MADE),
    _F("device", shape.TEXT, _V, MADE),
    _F("made_at", shape.TIME, _V, MADE),
    _F("base_version", shape.WHOLE, _V, MADE),      # 0 for a first save
    _F("base_gen", shape.WHOLE, _V, MADE),
    _F("base_plan", shape.TEXT, MADE),              # null for a first save
    _F("first", shape.FLAG, _V, MADE),              # there is no base head
    _F("gen", shape.WHOLE, _V, MADE),
    _F("head_path", shape.TEXT, _V, MADE),          # in the store
    _F("head_file", shape.TEXT, _V, MADE),          # in out/
    _F("head_version", shape.WHOLE, _V, MADE),
    _F("calls", shape.Many(PLAN_CALL), _V, MADE),
    _F("limit", (_F("documents", shape.WHOLE, _V, MADE), _F("bytes", shape.WHOLE, _V, MADE)), _V, MADE),
    _F("keys", shape.Many(shape.TEXT), _V, MADE),   # the keys this save packs anew
    _F("gone", shape.Many(shape.TEXT), _V, MADE),   # the keys it drops from the head
    _F("trusted", shape.FLAG, _V, MADE),            # whether index.json could be trusted at the scan
    _F("reused", _SLOTS, _V, MADE),                 # free slots written again, each with the version expected
    _F("freed", _SLOTS, _V, MADE),                  # slots this save sets free
    _F("adopted", _SLOTS, _V, MADE),                # stray documents taken into "free"
    _F("dropped", _SLOTS, _V, MADE),                # slots dropped from "free"
    _F("seq", shape.WHOLE, _V, MADE),
    _F("stored_bytes", shape.WHOLE, _V, MADE),
    _F("attempts", shape.WHOLE, _V, MADE),          # tries on this base head, this plan counted
    _F("fresh_slot_replans", shape.WHOLE, _V, MADE),    # plans made with new slots only, on this base head
    _F("unknown_refusals", shape.WHOLE, _V, MADE),  # on this base head
    _F("drop_free", shape.Many(shape.TEXT), _V, MADE),  # slots an earlier plan may have written
    _F("entry_omitted", shape.FLAG, _V, MADE),      # a first save planned without the directory entry
    _F("awaiting", (_F("why", shape.TEXT, _V, MADE),), MADE),   # why the head is being read (WHYS)
    # syncstate writes these two.
    _F("outcome", shape.TEXT, _V, MADE),
    _F("refused_at", shape.TIME, _V),
    _F("refusal", (_F("kind", shape.TEXT, _V, MADE), _F("line", shape.TEXT, _V, MADE),
                   _F("call", shape.WHOLE, _V, MADE)), _V),
    _F("refused_kind", shape.TEXT, _V),             # WHY_CONFLICT or WHY_UNKNOWN
    _F("refused_because", shape.TEXT, _V),          # in words
    _F("next", PLAN_NEXT, _V),
)


# --- planning a save ----------------------------------------------------------------------

def plan(home, state=None, now=None, began=None, closed=False, force=False, strays=None, rng=None):
    """Plan a save of what changed in this folder since its base head, write its documents and
    out/plan.json, and return the first write step.

      began    when this sitting began, for the head's presence list; by default what step.json says
      closed   mark this sitting closed in the presence list (`sync next --closing`)
      force    save a head even when no file changed
      strays   stray documents a full listing found (syncpack.find_strays)

    When no save can be planned the result is "nothing", "cannot" or "then" (an earlier save's outcome is
    unknown, or an interrupted load must be finished first)."""
    now = now or clock.now()
    _finish_recording(home, now)
    try:
        checked = syncstate.check_before_save(home, state)
    except EttaError as exc:
        if exc.code == syncstate.UNKNOWN_OUTCOME:
            return _result(THEN, then=THEN_CHECK, reason=exc.message)
        if exc.code == syncstate.LOAD_UNFINISHED:
            return _result(THEN, then=THEN_NEXT, reason=exc.message)
        raise
    link, base = checked["link"], checked["base"]
    if state is None:
        state = store.load(home)
    advice = _advice(home, base)
    found = syncstate.scan(home, base=base)
    # Keys not held here, and weeks with an unreadable quiz record, keep the entries the head has for them.
    not_held = set(found["not_held"])
    held = set(kept_shared(home, found, base))
    changed = [key for key in found["changed"] if key not in not_held and key not in held]
    gone = [key for key in found["gone"] if key not in not_held]
    if base is not None and not changed and not gone and not force:
        return _result(NOTHING, reason="Nothing in this folder has changed since its last save or load.")
    if advice["attempts"] >= SAVE_ATTEMPTS:
        previous = _pending(home)
        return _give_up(home, previous, previous.get("refused_because") or "refused",
                        "This save was tried %d times without reaching the shared record." % advice["attempts"])
    streams = dict((key, syncpack.pack_folder_part(home, key, found["parts"][key])) for key in changed)
    saved_at = clock.iso(now)
    rec, device, label = link["rec"], link["device"], link["label"]
    base_head = base["head"] if base else None
    base_version = base["version"] if base else 0
    learner = {"created_at": link["learner"]["created_at"], "name": _learner_name(state, link)}
    seq = _whole(state.get("seq")) or 0
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    if began is None:
        began = step.get("began") or saved_at
    if strays is None:
        strays = []
    limit = syncsteps.call_limit(link.get("call_limit"))
    plan_id = syncpack.new_plan_id(rng)
    try:
        made = syncpack.plan_save(
            base_head, base_version, streams, rec, learner, plan_id, device, saved_at, seq, tip_of(home, seq),
            day=clock.today(state.get("settings"), now).isoformat(),
            open_list=syncpack.update_open(base_head["open"] if base_head else [], device, label, began, saved_at,
                                           closed),
            left_out=len(found["left_out"]), gone=gone, drop_free=advice["drop_free"],
            adopt=adoptable(strays, base_head, base_version, advice["drop_free"]), reuse=advice["reuse"],
            reuse_outside_commit=limit != syncsteps.call_limit(None),
            call_documents=limit[syncsteps.LIMIT_DOCUMENTS], call_bytes=limit[syncsteps.LIMIT_BYTES], rng=rng)
    except EttaError as exc:
        if exc.code != syncpack.TOO_LARGE:
            raise
        return _cannot(home, CANNOT_HEAD_TOO_LARGE, exc.message, error=exc)
    if advice["omit_entry"]:
        _omit_entry(made)
    # Checked again with the store paths: nothing is put in out/ for another learner's record.
    syncstate.check_before_save(home, state, paths=[path for call in made["calls"] for path in call])
    record = _write_documents(home, link, made, streams, found, gone, limit, advice, saved_at, base)
    return _send(home, record, 0)


def kept_shared(home, found, base):
    """The weeks of quiz records a save must not send, because a quiz record in them cannot be read here:
    sending the week would replace the shared record's good copy. As {key: [unreadable paths]}.

    With a trusted index, an unreadable file unchanged since the base does not count: the shared record
    holds the same copy."""
    out = {}
    if base is None:
        return out
    differs = None
    if found["trusted"]:
        differs = set(path for name in ("new", "changed", "touched") for path in found["files"][name])
    for key in found["changed"]:
        if not key.startswith(partkeys.QUIZ + "-") or key not in base["head"]["parts"]:
            continue
        paths = [item["path"] for item in found["parts"].get(key, [])
                 if (differs is None or item["path"] in differs)
                 and store.quiz_record_problem(home, os.path.basename(item["path"])[:-len(".json")]) == "unreadable"]
        if paths:
            out[key] = paths
    return out


def _learner_name(state, link):
    learner = state.get("learner") if isinstance(state, dict) else None
    name = learner.get("name") if isinstance(learner, dict) else None
    return name if isinstance(name, str) else link["learner"].get("name", "")


def tip_of(home, seq):
    """The head's "tip": the SHA-256 of the history line that holds sequence number `seq`, or "" when no
    readable line holds it. Of several lines with the number, the last wins."""
    for path in reversed(store.history_paths(home)):
        try:
            handle = open(path, "rb")
        except OSError:
            continue
        with handle:
            found, earlier = _line_holding(handle, seq)
        if found is not None:
            return syncids.tip_hash(found)
        if earlier:
            break                       # day files hold sequence numbers in order: it is not further back
    return ""


def _line_holding(lines, seq):
    """(The last line of one day file that holds sequence number `seq`, as bytes without its line
    ending, or None; whether any line holds a lower number)."""
    found, earlier = None, False
    for data in lines:
        raw = data[:-1] if data.endswith(b"\n") else data
        raw = raw[:-1] if raw.endswith(b"\r") else raw
        try:
            event = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(event, dict) or type(event.get("seq")) is not int:
            continue
        if event["seq"] == seq:
            found = raw
        elif event["seq"] < seq:
            earlier = True
    return found, earlier


def adoptable(strays, base_head, base_version, drop_free=()):
    """The strays this save may add to "free", as [[slot id, version]]: unknown to the base head, not in
    `drop_free`, and written by a save that can never commit."""
    if not strays or base_head is None:
        return []
    known = set(syncpack.named_slots(base_head))
    known.update(item[0] for item in base_head.get("free", []))
    known.update(drop_free)
    clean, seen = [], set()
    for item in strays:
        if not isinstance(item, dict) or not syncids.is_slot_id(item.get("slot")):
            continue
        if item["slot"] in known or item["slot"] in seen:
            continue
        version, written_on = _whole(item.get("version")), _whole(item.get("base"))
        if version is None or written_on is None:
            continue
        seen.add(item["slot"])
        clean.append({"slot": item["slot"], "version": version, "base": written_on})
    return syncpack.adoptable_strays(clean, base_version)


def _omit_entry(made):
    """Leave the directory entry out of a first save: it may already be there, from a save that stopped,
    and a create-only write of it would be refused again."""
    entry = made["entry_path"]
    made["calls"] = [[path for path in call if path != entry] for call in made["calls"]]
    made["calls"] = [call for call in made["calls"] if call]
    made["entry"] = made["entry_text"] = made["entry_sha256"] = made["entry_path"] = None


def _write_documents(home, link, made, streams, found, gone, limit, advice, saved_at, base):
    """Write the plan's documents into out/, then plan.json last: the plan exists only once every file it
    names does."""
    syncstate.clear_out(home)
    documents = _write_out_documents(home, made)
    packed = {"plan": made["plan"], "keys": dict((key, stream["index"]) for key, stream in streams.items()),
              "gone": list(gone), "trusted": bool(found["trusted"])}
    syncstate.write_out_file(home, PACKED_FILE, json.dumps(packed, sort_keys=True, separators=(",", ":")))
    record = _new_record(link, made, documents, gone, bool(found["trusted"]), limit, advice, saved_at, base)
    syncstate.write_plan(home, record)
    return record


def _new_record(link, made, documents, gone, trusted, limit, advice, saved_at, base):
    head = made["head"]
    record = {
        "plan": made["plan"], "kind": PLAN_KIND, "slug": link["slug"], "rec": made["rec"],
        "device": link["device"], "made_at": saved_at,
        "base_version": made["base"], "base_gen": base["head"]["gen"] if base else 0,
        "base_plan": base["head"]["plan"] if base else None, "first": base is None,
        "gen": made["gen"], "head_path": made["head_path"], "head_file": documents[made["head_path"]]["from_file"],
        "head_version": documents[made["head_path"]]["version"],
        "calls": _planned_calls(made, documents), "limit": limit,
        "keys": sorted(made["parts"]), "gone": list(gone), "trusted": trusted,
        "reused": made["reused"], "freed": made["freed"], "adopted": made["adopted"], "dropped": made["dropped"],
        "seq": head["seq"], "stored_bytes": head["stored_bytes"],
        "attempts": advice["attempts"] + 1, "fresh_slot_replans": advice["fresh_slot_replans"],
        "unknown_refusals": advice["unknown_refusals"], "drop_free": list(advice["drop_free"]),
        "entry_omitted": bool(advice["omit_entry"]),
        "awaiting": None,
        syncstate.PLAN_OUTCOME_FIELD: syncstate.OUTCOME_UNKNOWN,
    }
    problem = plan_problem(record)
    if problem is not None:
        raise ValueError("the plan of a save was made wrongly: %s" % problem)
    return record


def _write_out_documents(home, made):
    documents = {}
    for slot in made["slots"]:
        documents[slot["path"]] = {
            "path": slot["path"],
            "from_file": syncstate.write_out_file(home, slot["slot"] + ".json", slot["text"]),
            "expect_version": syncsteps.NEW if slot["expect"] is None else slot["expect"],
            "bytes": slot["bytes"], "sha256": slot["sha256"], "version": slot["version"], "slot": slot["slot"]}
    head_expect = made["head_expect"]
    documents[made["head_path"]] = {
        "path": made["head_path"], "from_file": syncstate.write_out_file(home, HEAD_FILE, made["head_text"]),
        "expect_version": syncsteps.NEW if head_expect is None else head_expect,
        "bytes": made["head_bytes"], "sha256": made["head_sha256"],
        "version": 1 if head_expect is None else head_expect + 1}
    if made["entry_path"]:
        documents[made["entry_path"]] = {
            "path": made["entry_path"], "from_file": syncstate.write_out_file(home, ENTRY_FILE, made["entry_text"]),
            "expect_version": syncsteps.NEW, "bytes": len(made["entry_text"]), "sha256": made["entry_sha256"],
            "version": 1}
    return documents


def _planned_calls(made, documents):
    calls = []
    for paths in made["calls"]:
        docs = [documents[path] for path in paths]
        confirm = made["head_path"] if made["head_path"] in paths else paths[-1]
        calls.append({"documents": docs, "retry_key": syncsteps.compute_retry_key(docs),
                      "confirm_path": confirm, "confirm_version": documents[confirm]["version"],
                      "commit": made["head_path"] in paths, "status": CALL_WAITING, "lost": 0})
    return calls


def _send(home, record, number):
    """Mark a call sent in plan.json, then return its write step. The mark comes first, so that a save whose
    session stops here can still be settled (`sync next --check`)."""
    call = record["calls"][number]
    call["status"] = CALL_SENT
    record["awaiting"] = None
    syncstate.write_plan(home, record)
    return _result(WRITE, step=_write_step(record, call), plan=record["plan"], call=number + 1,
                   calls=len(record["calls"]))


def _write_step(record, call):
    docs = [dict((name, item[name]) for name in ("path", "from_file", "expect_version", "bytes", "sha256"))
            for item in call["documents"]]
    then = None
    if len(record["calls"]) > 1:
        then = "%s --call %s" % (syncsteps.THEN_WROTE % call["confirm_path"], call_mark(call))
    return syncsteps.write_step(record["slug"], docs, retry_key=call["retry_key"], then=then)


def call_mark(call):
    """What `--call` names a call by: the end of its retry key, which no other call shares."""
    return call["retry_key"][-CALL_MARK_CHARS:]


# --- after a reply -------------------------------------------------------------------------

def confirm(home, version, now=None, call=None):
    """`sync next --wrote <version> [--call <mark>]`: the version the plan expects confirms the call in
    flight (printed, not yet answered). Any other version makes the next step a read of the head.

    A save of several calls needs `call`, since the version alone does not tell them apart: a new
    document's version is 1 in every call. When `call` is already confirmed, the same command was run
    twice. The call in flight is then printed again with its own retry key, so making it a second time
    changes nothing."""
    record = _pending(home)
    if record is None:
        return _result(NOTHING, reason="No save is waiting for a reply.")
    number = _in_flight(record)
    given = _whole(version) if not isinstance(version, str) else _whole_text(version)
    if number is None or record.get("outcome") != syncstate.OUTCOME_UNKNOWN:
        return _read_head(home, record, WHY_MISMATCH)
    if call is None and len(record["calls"]) > 1:
        raise EttaError("E_USAGE", "Wrong command line: this save takes several write calls, so --wrote needs --call, "
                                   "the call the write step names.",
                        "Run the command the write step printed, as printed, with only the version filled in; "
                        "if the step is gone, run `sync next --check`. Nothing was changed.")
    if call is not None and call != call_mark(record["calls"][number]):
        if call in [call_mark(item) for item in record["calls"] if item["status"] == CALL_DONE]:
            return _send(home, record, number)
        return _read_head(home, record, WHY_MISMATCH)
    if given is None or given != record["calls"][number]["confirm_version"]:
        return _read_head(home, record, WHY_MISMATCH)
    if record["calls"][number]["commit"] and record.get("first"):
        # Every version of a first save is 1, which does not show that the write was made: the head decides.
        return _read_head(home, record, WHY_CHECK)
    record["calls"][number]["status"] = CALL_DONE
    if record["calls"][number]["commit"]:
        head = _own_head(home, record)
        return _record_landed(home, record, head, record["head_version"], now, behind=False)
    return _send(home, record, number + 1)


def lost(home, retry_keys=True):
    """`sync next --lost`: no reply came. With `retry_keys` the call is first sent again with its retry key:
    if the store had already made it, the store gives back the first result."""
    record = _pending(home)
    if record is None:
        return _result(NOTHING, reason="No save is waiting for a reply.")
    number = _in_flight(record)
    if number is None or record.get("outcome") != syncstate.OUTCOME_UNKNOWN:
        return _read_head(home, record, WHY_LOST)
    call = record["calls"][number]
    if retry_keys and call["lost"] < C.LOST_REPLY_RESENDS:
        call["lost"] += 1
        syncstate.write_plan(home, record)
        return _result(WRITE, step=_write_step(record, call), plan=record["plan"], call=number + 1,
                       calls=len(record["calls"]), resent=True)
    return _read_head(home, record, WHY_LOST)


def refused(home, first_line, now=None, state=None, closed=False, force=False):
    """`sync next --refused '<first line of the error>'`: nothing of the refused call was written.
    `closed` and `force` are what the refused save was planned with."""
    record = _pending(home)
    if record is None:
        return _result(NOTHING, reason="No save is waiting for a reply.")
    kind = syncsteps.classify_refusal(first_line)
    line = _first_line(first_line) or "the store refused the save without saying why"
    number = _in_flight(record)
    if number is None:
        return _read_head(home, record, WHY_CHECK)
    record["calls"][number]["status"] = CALL_REFUSED
    record["refusal"] = {"kind": kind, "line": line, "call": number + 1}
    if kind == syncsteps.VERSION_CONFLICT:
        return _read_head(home, record, WHY_CONFLICT, refused_because=line)
    if kind == syncsteps.UNKNOWN:
        return _read_head(home, record, WHY_UNKNOWN, refused_because=line)
    size = kind in (syncsteps.TOO_LARGE, syncsteps.TOO_MANY_DOCUMENTS)
    _mark_refused(home, record, line, counted=not size)
    if size:
        call = record["calls"][number]
        learned = syncsteps.learn_limit(kind, len(call["documents"]), sum(item["bytes"] for item in call["documents"]),
                                       record.get("limit"), line)
        if learned is None:
            return _cannot(home, CANNOT_TOO_LARGE, "The store refused even a single document in one call: %s." % line)
        syncstate.set_call_limit(home, learned)
        return plan(home, state=state, now=now, closed=closed, force=force)
    if kind == syncsteps.RATE:
        return _result(WAIT, step=syncsteps.wait_step(), plan=record["plan"], reason=syncsteps.REFUSAL_WORDS[kind])
    if kind == syncsteps.STORE_FULL:
        return _cannot(home, CANNOT_STORE_FULL, line)
    return _cannot(home, CANNOT_NO_ACCESS, line)


def settle(home, head_data, head_version, now=None, state=None, closed=False, force=False):
    """Decide whether the save in out/ landed, from the record's head as just read (`head_data` and
    `head_version` are None when the read found none), and go on from there. `closed` and `force` are what
    the save was planned with. A head that fails syncstate.check_head raises before anything is written."""
    head = None
    if head_data is not None:
        head = syncstate.check_before_load(home, head_data)
        head_version = _whole(head_version)
        if head_version is None or head_version < 1:
            raise ValueError("a head read from the store has a version, a whole number from 1")
    record = _pending(home)
    if record is None:
        if os.path.lexists(syncstate.plan_file(home)):
            return _settle_unreadable(home, head, head_version)
        return _result(NOTHING, reason="No save is waiting to be settled.")
    plan_id = record["plan"]
    if head is not None and head["plan"] == plan_id:
        return _record_landed(home, record, head, head_version, now, behind=False)
    if head is not None and plan_id in [link.get("plan") for link in head["chain"]]:
        # Another device has saved on top of this save: record the head this plan wrote, and return the
        # newer one to load.
        return _record_landed(home, record, _own_head(home, record), record["head_version"], now, behind=True,
                              newer=head, newer_version=head_version)
    if head is None and record["base_version"] > 0:
        _mark_refused(home, record, "the record's head is no longer in the store")
        return _cannot(home, CANNOT_RECORD_MISSING, "The shared record's head is no longer in the store.")
    if not _head_unmoved(head, head_version, record):
        _mark_refused(home, record, syncsteps.REFUSAL_WORDS[syncsteps.VERSION_CONFLICT], commit_landed=False)
        return _result(MOVED, plan=plan_id, head=head, version=head_version,
                       reason=syncsteps.REFUSAL_WORDS[syncsteps.VERSION_CONFLICT])
    return _settle_unmoved(home, record, now, state, closed, force)


def _head_unmoved(head, head_version, record):
    return (head is None and record["base_version"] == 0) or (
        head is not None and head_version == record["base_version"] and head["plan"] == record["base_plan"])


def _refusal_line(record):
    return (record.get("refusal") or {}).get("line")


def _settle_unmoved(home, record, now, state, closed, force):
    """The head is still the base head, so the save did not land: finish it, plan it again or give up. If a
    version was refused all the same, a reused slot's recorded version was wrong or a new document was
    already there: the next plan uses new slots only."""
    why = (record.get("awaiting") or {}).get("why") or WHY_CHECK
    if why == WHY_CONFLICT:
        if record.get("fresh_slot_replans", 0) >= 1:
            return _give_up(home, record, _refusal_line(record) or "a version was refused again",
                            "A slot was refused again after the save had been planned with new slots, while the "
                            "record's head did not change.")
        _mark_refused(home, record, _refusal_line(record) or "a version was refused", fresh_slots=True)
        return plan(home, state=state, now=now, closed=closed, force=force)
    if why == WHY_UNKNOWN:
        if record.get("unknown_refusals", 0) >= 1:
            line = _refusal_line(record) or "no reason given"
            return _give_up(home, record, line, "The store refused the save twice: %s." % line)
        _mark_refused(home, record, _refusal_line(record) or "refused", unknown=True)
        return plan(home, state=state, now=now, closed=closed, force=force)
    number = _in_flight(record)
    if record.get("outcome") == syncstate.OUTCOME_UNKNOWN and number is not None and number > 0 \
            and all(call["status"] == CALL_DONE for call in record["calls"][:number]):
        if record.get("attempts", 1) >= SAVE_ATTEMPTS:
            return _give_up(home, record, "the save did not reach the store",
                            "This save was tried %d times without reaching the shared record." % record["attempts"])
        return resume(home)
    _mark_refused(home, record, "the record's head shows this save did not reach it", commit_landed=False)
    return plan(home, state=state, now=now, closed=closed, force=force)


def resume(home):
    """Go on with a save of several calls from its first unconfirmed call, sent with the same content and
    retry key. If the store had already made that call, it gives back the first result or refuses the
    expected versions, so nothing is written twice."""
    record = _pending(home)
    if record is None or record.get("outcome") != syncstate.OUTCOME_UNKNOWN:
        return _result(NOTHING, reason="No save is waiting to be finished.")
    for number, call in enumerate(record["calls"]):
        if call["status"] != CALL_DONE:
            record["attempts"] = record.get("attempts", 1) + 1
            return _send(home, record, number)
    return _read_head(home, record, WHY_CHECK)


def head_step(home):
    link = syncstate.require_link(home)
    return syncsteps.get_step(link["slug"], syncids.head_path(link["rec"]))


def check(home):
    record = _pending(home)
    if record is None:
        if os.path.lexists(syncstate.plan_file(home)):
            return _result(READ_HEAD, step=head_step(home), plan=None)
        return _result(NOTHING, reason="No save is waiting to be settled.")
    return _read_head(home, record, (record.get("awaiting") or {}).get("why") or WHY_CHECK)


def pending(home):
    """What `sync status` says about the save in out/, or None when there is none."""
    record = _pending(home)
    if record is None:
        return None
    number = _in_flight(record)
    return {"plan": record["plan"], "outcome": syncstate.plan_outcome(home), "calls": len(record["calls"]),
            "calls_done": sum(1 for call in record["calls"] if call["status"] == CALL_DONE),
            "call_in_flight": None if number is None else number + 1,
            "awaiting": (record.get("awaiting") or {}).get("why"), "keys": list(record.get("keys", []))}


# --- recording a save that landed --------------------------------------------------------------

def _record_landed(home, record, head, version, now, behind, newer=None, newer_version=None):
    """Record a save that landed: write base.json, then index.json, then clear out/. After a crash partway,
    this order lets `sync next --check` or _finish_recording do the rest."""
    syncstate.write_base(home, head, version, syncstate.HOW_SAVED, now=now)
    packed = _read_packed(home, record["plan"])
    if packed is not None:
        syncstate.update_index(home, packed["keys"], gone=packed["gone"], whole=not packed["trusted"])
    syncstate.clear_out(home)
    out = _result(CONFIRMED, plan=record["plan"], gen=head["gen"], version=version, behind=behind,
                  keys=list(record.get("keys", [])), gone=list(record.get("gone", [])), calls=len(record["calls"]))
    if behind:
        out["head"] = newer
        out["head_version"] = newer_version
    return out


def _finish_recording(home, now):
    """Finish recording a landed save that a crash stopped after base.json was written."""
    record = _pending(home)
    if record is None or syncstate.plan_outcome(home) != syncstate.OUTCOME_CONFIRMED:
        return
    base = syncstate.read_base(home, damaged_as_missing=True)
    index = syncstate.read_index(home, damaged_as_missing=True)
    if base is not None and base["head"]["plan"] == record["plan"] \
            and (index is None or index["plan"] != record["plan"]):
        packed = _read_packed(home, record["plan"])
        if packed is not None:
            syncstate.update_index(home, packed["keys"], gone=packed["gone"], whole=not packed["trusted"])
    syncstate.clear_out(home)


def _own_head(home, record):
    link = syncstate.require_link(home)
    try:
        with open(record["head_file"], "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise EttaError("E_BAD_FILE", "Cannot read the head this save wrote (%s): %s." % (record["head_file"], exc),
                        "Run `sync next --check`: it reads the record's head from the store instead. The learner's "
                        "own files were not changed.")
    return syncstate.check_head(data, link["rec"], link["learner"]["created_at"])


def _read_packed(home, plan_id):
    """out/packed.json, or None when it cannot be read or is another plan's."""
    try:
        with open(syncstate.out_file(home, PACKED_FILE), "rb") as handle:
            packed = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(packed, dict) or packed.get("plan") != plan_id or not isinstance(packed.get("keys"), dict) \
            or not isinstance(packed.get("gone"), list):
        return None
    return packed


# --- plan.json ----------------------------------------------------------------------------------

def _pending(home):
    """The save in out/plan.json, or None when there is none or it is damaged."""
    record = syncstate.read_plan(home, damaged_as_missing=True)
    return record if record is not None and plan_problem(record) is None else None


def plan_problem(record):
    """What is wrong with `record` as the plan of a save, in a few words, or None. Anything unexpected in
    it counts as damage, and a damaged plan is never used in part."""
    if not isinstance(record, dict):
        return "it is not a JSON object"
    lacking = shape.lacking(record, PLAN, MADE)
    if lacking:
        return "it has no %s" % lacking[0]
    unnamed = shape.undeclared(record, PLAN)
    if unnamed:
        return "it has a field no plan has, %s" % unnamed[0]
    wrong = shape.problems(record, PLAN)
    if wrong:
        return wrong[0]
    if record["kind"] != PLAN_KIND:
        return "its kind is not %s" % PLAN_KIND
    if not record["calls"]:
        return "it has no call"
    for call in record["calls"]:
        if call["status"] not in CALL_STATES:
            return "a call's status is not one of %s" % ", ".join(CALL_STATES)
        if not call["documents"]:
            return "a call has no document"
    if record["awaiting"] is not None and record["awaiting"]["why"] not in WHYS:
        return "the reason it reads the head for is not one of %s" % ", ".join(WHYS)
    return None


def _in_flight(record):
    """The index of the call printed and not yet answered, or None."""
    for number, call in enumerate(record["calls"]):
        if call["status"] == CALL_SENT:
            return number
    return None


def _read_head(home, record, why, refused_because=None):
    """Keep in plan.json why the head is being read, and return the step that reads it. With
    `refused_because`, the plan is also marked refused. A plan already refused is marked again, because
    write_plan sets the outcome back to unknown."""
    record["awaiting"] = {"why": why}
    if refused_because is not None:
        record["refused_kind"] = why
        syncstate.write_plan(home, record)
        syncstate.mark_plan_refused(home, refused_because)
    elif record.get("outcome") == syncstate.OUTCOME_REFUSED:
        syncstate.write_plan(home, record)
        syncstate.mark_plan_refused(home, record.get("refused_because") or "refused")
    else:
        syncstate.write_plan(home, record)
    link = syncstate.require_link(home)
    return _result(READ_HEAD, step=syncsteps.get_step(link["slug"], syncids.head_path(link["rec"])),
                   plan=record["plan"], why=why)


def _mark_refused(home, record, reason, fresh_slots=False, unknown=False, commit_landed=None, counted=True,
                  reset=False):
    """Record that this plan will not land, and in "next" what the next plan on the same base should do.
    A slot this plan may have written is never reused: its recorded version may no longer be true.

    `fresh_slots`: the next plan uses new slots only. `commit_landed` False: the head shows that the
    commit call did not land. `counted` False: this try does not count toward SAVE_ATTEMPTS. `reset`:
    the counts of tries go back to 0."""
    maybe = _maybe_written(record, commit_landed, fresh_slots)
    tries = record.get("attempts", 1) - (0 if counted else 1)
    record["next"] = {
        "base_version": record["base_version"], "base_plan": record["base_plan"],
        "drop_free": sorted(set(record.get("drop_free", [])) | set(maybe)),
        "reuse": not fresh_slots, "omit_entry": bool(fresh_slots and record.get("first")),
        "attempts": 0 if reset else max(0, tries),
        "fresh_slot_replans": 0 if reset else record.get("fresh_slot_replans", 0) + (1 if fresh_slots else 0),
        "unknown_refusals": 0 if reset else record.get("unknown_refusals", 0) + (1 if unknown else 0),
    }
    record["refused_because"] = reason
    syncstate.write_plan(home, record)
    syncstate.mark_plan_refused(home, reason)


def _maybe_written(record, commit_landed, fresh_slots):
    """The reused slots this plan may have written: those of every call done or sent, except a sent commit
    call the head shows did not land. With `fresh_slots`, those of every call."""
    maybe = []
    for call in record["calls"]:
        if call["status"] == CALL_DONE:
            maybe.extend(_reused(call))
        elif call["status"] == CALL_SENT and not (call["commit"] and commit_landed is False):
            maybe.extend(_reused(call))
    if fresh_slots:
        for call in record["calls"]:
            maybe.extend(_reused(call))
    return maybe


def _give_up(home, record, reason, why):
    """Stop trying this save ("cannot"), and set the counts of tries back to 0 for a later save."""
    _mark_refused(home, record, reason, commit_landed=False, reset=True)
    return _cannot(home, CANNOT_REFUSED, why)


def _reused(call):
    """The slot ids a call writes with an expected version."""
    return [item["slot"] for item in call["documents"]
            if item.get("slot") and item.get("expect_version") != syncsteps.NEW]


def _advice(home, base):
    """What the refused plan in out/, if any, asks of the next plan (PLAN_NEXT). When the base has changed
    since, only its slots to drop still count."""
    advice = {"drop_free": [], "reuse": True, "omit_entry": False, "attempts": 0, "fresh_slot_replans": 0,
              "unknown_refusals": 0}
    record = _pending(home)
    if record is None or record.get("outcome") != syncstate.OUTCOME_REFUSED or not isinstance(record.get("next"), dict):
        return advice
    nxt = record["next"]
    advice["drop_free"] = [slot for slot in nxt.get("drop_free", []) if syncids.is_slot_id(slot)]
    base_version = base["version"] if base else 0
    base_plan = base["head"]["plan"] if base else None
    if nxt.get("base_version") == base_version and nxt.get("base_plan") == base_plan:
        advice["reuse"] = bool(nxt.get("reuse", True))
        advice["omit_entry"] = bool(nxt.get("omit_entry")) and base is None
        for name in ("attempts", "fresh_slot_replans", "unknown_refusals"):
            advice[name] = _whole(nxt.get(name)) or 0
    return advice


def _settle_unreadable(home, head, head_version):
    """Settle a save whose out/plan.json cannot be read, and clear out/. If the head is still the one this
    folder last saw, the save did not land. If not, it may have: the answer is then "moved", so the folder
    loads the record and replays its work."""
    base = syncstate.read_base(home, damaged_as_missing=True)
    syncstate.clear_out(home)
    unmoved = (head is None and base is None) or (
        head is not None and base is not None and head_version == base["version"]
        and head["plan"] == base["head"]["plan"])
    if unmoved:
        return _result(NOTHING, reason="The plan of the last save could not be read; it did not reach the store, "
                                       "so the next save plans afresh.")
    return _result(MOVED, plan=None, head=head, version=head_version,
                   reason="the record's head is not the one this folder last saw")


# --- results and words ----------------------------------------------------------------------------

def _result(action, **fields):
    out = {"action": action, "step": None}
    out.update(fields)
    return out


def _cannot(home, kind, reason, error=None):
    """A "cannot" result. "sitting_file" is True in a chat, where the working copy can vanish: the learner
    is then offered a file of the sitting."""
    chat = syncstate.working_copy_name(home) is not None
    out = _result(CANNOT, kind=kind, reason=reason, say=say_cannot(kind, chat), sitting_file=chat)
    if error is not None:
        out["error"] = error.to_dict()
    return out


_SAY_CHAT = ("Today's work is not saved to your record yet. Please download this file now so nothing is lost; "
             "attach it next time and I will try again.")
_SAY_COMPUTER = {
    CANNOT_STORE_FULL: "Today's work is saved in your Etta folder on this computer, but your shared record is full, "
                       "so it isn't on your other devices yet.",
    CANNOT_TOO_LARGE: "Today's work is saved in your Etta folder on this computer, but your shared record would not "
                      "take this save from here, so it isn't on your other devices yet.",
    CANNOT_HEAD_TOO_LARGE: "Today's work is saved in your Etta folder on this computer, but your shared record has "
                           "grown too large to save from here, so it isn't on your other devices yet.",
    CANNOT_NO_ACCESS: "Today's work is saved in your Etta folder on this computer, but this session can't reach your "
                      "shared record, so it isn't on your other devices yet.",
    CANNOT_REFUSED: "Today's work is saved in your Etta folder on this computer, but saving it to your shared record "
                    "didn't work just now, so it isn't on your other devices yet. I'll try again next time.",
    CANNOT_RECORD_MISSING: "Today's work is saved in your Etta folder on this computer, but your shared record "
                           "can't be found anymore, so it isn't on your other devices.",
}


def say_cannot(kind, chat):
    if kind not in CANNOT_KINDS:
        raise ValueError("a save that cannot be made is one of %s, not %r" % (", ".join(CANNOT_KINDS), kind))
    return _SAY_CHAT if chat else _SAY_COMPUTER[kind]


# --- small helpers ----------------------------------------------------------------------------------

def _whole(value):
    """An integer from an integer or a whole double, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and abs(value) <= syncids.LARGEST_EXACT_INTEGER \
            and value == int(value):
        return int(value)
    return None


def _first_line(text):
    if not isinstance(text, str):
        return ""
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip().strip("\"'`").strip()
        if line:
            return line
    return ""


def _whole_text(text):
    text = text.strip()
    return int(text) if text.isdigit() and text.isascii() else None
