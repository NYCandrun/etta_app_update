"""Saving a linked folder to the shared learner record: the save plan, its write steps, and
what happens after each reply (docs/design/SYNC.md, sections 2.4 to 2.6, 5.1 and 6.5).

What a save is
--------------
plan() compares the folder with its base head (the head it last loaded or confirmed,
base.json) and works out one save:

  - a new part for every key whose files changed, and the keys whose files are all gone
    dropped from the head (syncstate.scan);
  - slots for the new parts: free slots first, each written with its recorded version
    expected, otherwise new slots written create-only (syncpack.plan_save);
  - the new head, with every field of section 2.4: the generation, the plan, this device,
    the time of saving, the state's sequence number and the checksum of its history line
    (the "tip"), the chain of the last 30 heads, the skill versions, the kept cores of the
    last 7 study days, the free slots, the presence list, the stored bytes, how many files
    stay on this device only, and the checksum. It holds no "hot" field and no "loose"
    part: those belong to the lean load, which the first build does not have.

It writes every document of the save, and out/plan.json, into .etta-sync/out/, and returns
the first write step (syncsteps.write_step). A first save writes the head and the
directory entry etta/<record id> create-only, so two devices can never both create a
record. Keys marked "not held" (their part failed its check on load) are neither packed
nor dropped: their entries in the head are left exactly as they were (section 6.5). The
same holds, for one save at a time, for a week of quiz records in which this folder holds
a record it can no longer read where the shared record holds another copy (kept_shared):
the save never puts an unreadable file in the place of a readable one.

What happens after each reply
-----------------------------
Every function the `sync next` state machine calls returns a result, a dict whose
"action" says what to do next:

  write      print result["step"], a write step; its reply goes to confirm(), refused()
             or lost()
  read_head  print result["step"], a read of the head; give what it saved to settle()
  wait       print result["step"], a pause the store asked for; then call plan() again
  confirmed  the save landed and is recorded in base.json and index.json; out/ is cleared.
             result["behind"] is True when the store's head is already newer than this
             save (another device saved on top of it): the folder should load what changed.
             result["calls"] is how many write calls the save took: the head shows only
             that the last of them landed
  moved      another device saved first, so this save can never land (it is marked
             refused). result["head"] and result["version"] are the head just read: load
             the newer record and replay this sitting on top of it (section 7.1)
  cannot     this save cannot be made from here (the store is full, this surface may not
             use the record, a single document is too large for this surface's calls, or
             the store keeps refusing for a reason Etta does not recognize). result["kind"]
             says which; result["say"] is what to tell the learner; result["sitting_file"]
             is True in a chat, where the work should go into a sitting file (section 8.2)
  nothing    there is nothing to do: nothing changed since the base, or no save is waiting
             for that reply
  then       no plan can be made yet: result["then"] is the command to run first
             (`sync next --check` while an earlier save's outcome is unknown, `sync next`
             while a load is half applied), and result["reason"] says why

The rules (sections 2.5, 2.6 and 5.1):

  - Writes are confirmed, never assumed. confirm() accepts a reported version only when it
    is exactly the version the call's last document (the head, in the commit call) must
    have after the write. Any other number makes the next step a read of the head, and the
    head decides. The commit call of a record's first save is never confirmed by its number:
    every document of a first save is new, so every version is 1 and the number would be the
    same for a write that was not made. The head is read, and the head decides.
  - In a save of several calls the number is the same for call after call (a new slot is at
    version 1), so it cannot tell one call's report from another's. Each write step of such
    a save names its call (`--call`, call_mark), and confirm() takes a report only for the
    call in flight: a report that names a call already confirmed (the same report run
    twice) prints the call in flight again, and is never taken as that call's. A report
    cannot show that its write was made at all, so a recorded save of several calls says so
    in its result ("calls"), and `sync next` then asks for `sync verify`, which lists the
    record and repairs from the folder what did not reach it.
  - A lost reply is sent again once, at once, under the same retry key (the same content,
    so the store gives back the first result if the call was made). A second lost reply,
    or a lost reply on a surface without retry keys, makes the next step a read of the head.
  - A definite refusal ends the plan. A rate refusal waits, then plans afresh; a refusal for
    size learns the smaller limit, keeps it in link.json and plans afresh, split smaller;
    every new plan has fresh part ids, so fresh documents and a fresh retry key.
  - settle() decides from the head: a head that names this plan (as itself or in its
    chain) confirms the save; a head that moved past the plan's base means another device
    saved first; an unmoved head means the save did not land. Then a save of several calls
    some of which already landed is resumed (its remaining calls are sent; a call whose
    reply was lost is sent again with its own content and key, which a store that already
    made it answers with the first result, or refuses on its expected versions); any other
    save is planned afresh.
  - A version refusal while the head did not move means a reused slot's recorded version
    was wrong (or a slot already existed): the plan's slots are dropped from "free" and the
    save is planned again with new slots only, once.
  - Stray documents found by a full listing are adopted into "free" only once the head's
    version has passed the version their save expected (syncpack.adoptable_strays): that
    save can then never commit.
  - Slots of a failed plan that may have been written are dropped from "free" by the next
    plan, so nothing it may have touched is reused at a version that is no longer true.

Every state by every reply
--------------------------
The three tables below say, for every state a save can be in and every reply that can reach
it, what follows. tests/test_sync_save.py (EveryStateByEveryReply) holds the same tables word
for word, goes through every combination of the values of each column, and fails on one that
no row fits or that this module answers otherwise. A table is read from the top: the first
row whose cells all fit decides, and "any" fits everything.

A reply to a write step (confirm, refused, lost, check):

  the save in out/            first save  the reply                      what follows
  no save                     any         any                            nothing
  a plan that cannot be read  any         wrote, any                     nothing
  a plan that cannot be read  any         refused, any                   nothing
  a plan that cannot be read  any         lost, any                      nothing
  a plan that cannot be read  any         check                          read_head, no plan
  the only call               yes         wrote, the version expected    read_head, check
  the only call               no          wrote, the version expected    confirmed
  an earlier call             any         wrote, the version expected    write, the next call
  the commit call             yes         wrote, the version expected    read_head, check
  the commit call             no          wrote, the version expected    confirmed
  a call in flight            any         wrote, another version         read_head, mismatch
  a call in flight            any         wrote, another call named      read_head, mismatch
  the only call               any         wrote, no call named           never
  the only call               any         wrote, a confirmed call named  never
  a call of several           any         wrote, no call named           usage error
  a call of several           any         wrote, a confirmed call named  write, the same call
  a call marked sent          any         refused, version_conflict      read_head, conflict
  a call marked sent          any         refused, too_large             smaller
  a call marked sent          any         refused, too_many_documents    smaller
  a call marked sent          any         refused, rate                  wait
  a call marked sent          any         refused, store_full            cannot, store_full
  a call marked sent          any         refused, no_access             cannot, no_access
  a call marked sent          any         refused, unknown               read_head, unknown
  a call in flight            any         lost                           write, the same call
  a call in flight            any         lost again                     read_head, lost
  a call in flight            any         lost, no retry keys            read_head, lost
  no call in flight           any         wrote, any                     read_head, mismatch
  no call in flight           any         lost, any                      read_head, lost
  a refused call              any         refused, any                   read_head, check
  a save                      any         check                          read_head, as before

The save in out/:

  no save                     out/ holds no plan.json
  a plan that cannot be read  plan.json is damaged, or is not a plan as this module writes one
                              (plan_problem)
  the only call               a save of one call, sent and not answered
  an earlier call             a save of several calls: a call before the commit call is sent
                              and not answered
  the commit call             a save of several calls: its last call, the one with the head, is
                              sent and not answered
  a refused call              the store refused a call of the plan, so none is in flight
  a save that ended           settle() answered "moved" or "cannot": the plan is marked
                              refused, and its call, though still marked sent, is not in flight
  a call in flight            the only call, an earlier call or the commit call
  a call of several           an earlier call or the commit call
  a call marked sent          a call in flight, or a save that ended
  no call in flight           a refused call, or a save that ended
  a save                      any plan that can be read

First save: whether the plan is a record's first save, with no base head ("first").

The reply, as `sync next` passes it on:

  wrote, the version expected    `--wrote` with the version the plan expects for the call in
                                 flight, naming that call where its step named it (`--call`)
  wrote, another version         the same with any other number, or with none
  wrote, no call named           `--wrote` without the `--call` the step printed. A save of one
                                 call prints none, so its only call cannot be left unnamed
  wrote, a confirmed call named  `--call` names a call of the plan already confirmed: the same
                                 report run twice. The save's first call has none to name
  wrote, another call named      `--call` names a call not sent yet, or no call of this plan
  refused, <kind>                `--refused`, by the kind syncsteps.classify_refusal reads
                                 from the line (syncsteps.REFUSAL_KINDS)
  lost                           `--lost` the first time for this call, on a surface whose
                                 writes take a retry key
  lost again                     `--lost` once more for the same call
  lost, no retry keys            `--lost` on a surface whose writes take no retry key
  check                          no reply at all: `sync next --check`, or a plain `sync next`
                                 while a write's outcome is awaited

What follows is the result's action, with what tells two results of one action apart:

  write, the next call           the write step of the call after the one in flight
  write, the same call           the write step of the call in flight again, with its own
                                 documents and retry key
  write, a new plan              the save planned afresh: new part ids, so new documents and
                                 a new retry key
  write, new slots               the same, reusing no free slot (and, for a first save,
                                 without the directory entry, which is already there)
  read_head, <why>               a read of the head; plan.json keeps why in "awaiting" (one of
                                 WHYS), and the second table goes by it
  read_head, as before           a read of the head for the reason plan.json already keeps;
                                 "check" when it keeps none
  read_head, no plan             a read of the head with no plan to keep a reason in
  smaller                        the smaller limit is kept in link.json and the save planned
                                 afresh in smaller calls ("write, a new plan"); when the
                                 refused call already held one document, "cannot, too_large"
  cannot, <kind>                 "cannot" with that kind (CANNOT_KINDS)
  usage error                    E_USAGE, and nothing is changed
  never                          the state has no such reply, or no such head

Two rows are there because the number a write reports cannot show that the write was made.
The commit call of a first save is never confirmed by its number (every version of a first
save is 1). An earlier call is confirmed by its number even so, since nothing better can be
had before the commit: a new slot is at version 1 whether this call wrote it or not. That is
why its report must name its call, and why a recorded save of several calls is checked
afterward (the third table).

The head decides (settle), for a head read after any row above that says read_head:

  the save in out/            why the head is read  first save  the head               tries    what follows
  any                         any                   yes         gone                   any      never
  a call marked sent          a refusal             any         any                    any      never
  no save                     any                   any         any                    any      nothing
  a plan that cannot be read  any                   any         unmoved                any      nothing
  a plan that cannot be read  any                   any         any                    any      moved
  any                         any                   any         names this plan        any      confirmed
  any                         any                   any         names it in its chain  any      confirmed, behind
  any                         any                   any         gone                   any      cannot, record_missing
  any                         any                   any         another save           any      moved
  any                         any                   any         unmoved                used up  cannot, refused
  a refused call              conflict              any         unmoved                left     write, new slots
  a later call                any                   any         unmoved                left     write, the same call
  any                         any                   any         unmoved                left     write, a new plan

Here a call in flight is named by what was confirmed before it, which is all that settle()
asks of it:

  the first call              a call in flight, and no call of the plan confirmed before it
                              (the only call, or the first of several)
  a later call                a call in flight after calls already confirmed
  a call marked sent          the first call, a later call, or a save that ended
  a refusal                   conflict or unknown: the two reasons refused() keeps, and it
                              keeps them only with the call marked refused

  names this plan             the head's plan is this plan
  names it in its chain       another device saved on top of this save: the head's chain names
                              this plan ("confirmed, behind": the folder should load the newer
                              head)
  another save                the head is neither the base head nor one that names this plan
  unmoved                     the head is the base head still; for a first save, no head
  gone                        the read found no head where the folder is based on one. A first
                              save is based on none, so for it that is the unmoved head

  tries left                  this is not the last try on this base head
  tries used up               after a refused version, the save was already planned once with
                              new slots only; after an unknown refusal, the store had already
                              refused once that way; otherwise SAVE_ATTEMPTS plans or
                              resumptions were made. The count then starts again, so that a
                              later save tries afresh (_give_up)

What `sync next` does once a save is recorded ("confirmed"), in sync.py and synccmds.py:

  the save recorded took  first save  what `sync next` prints      what `sync verify` then reads
  one call                any         ready                        nothing: it is not asked for
  several calls           any         ready, naming `sync verify`  the record's listing and the directory entry

The head shows only that the commit call landed. After a save of several calls `sync verify`
lists the record, so a slot whose call was reported and never made is found, and it reads the
learner's directory entry, which a first save of several calls writes in a call of its own.
A missing entry is written by a write step of `sync verify` that is no save: it has no
plan.json, and the step names `sync verify` for a version, a refusal and no reply alike, so
the entry is read again and never taken as written. A part it repairs is saved by a plan as
any other (synccmds._repair makes it through _write_documents), and the tables above hold
for it.

A save whose head base.json already holds, but whose recording was cut short, is no state of
these tables: the next plan() finishes it (_finish_recording).

Writes the engine makes here go into .etta-sync/ only (syncstate and store.write_raw); the
learner's own files are read, never written. Nothing here calls the store.

For the reviewer
----------------
What this module owns: out/plan.json (the one save in progress: its calls, which of them
were sent and answered, why the head is being read, and in "next" what a refused plan asks
of the plan after it; PLAN lists every field), the documents in out/, and the decision after
every reply.

What it must never do: call the store; write outside .etta-sync/; take a write as made
without a version that proves it; reuse a free slot that an earlier plan may have written;
record a save in base.json before a reply's version or the head shows that it landed.

Hold it to these:

  - plan.json is written only after every file it names (_write_documents), and a call is
    marked "sent" in plan.json before its write step is returned (_send), so a turn that
    ends at any point leaves a save whose outcome `sync next --check` can settle.
  - A landed save is recorded in the order base.json, index.json, out/ cleared
    (_record_landed); _finish_recording completes that order after a crash.
  - What a plan that did not land asks of the next plan is written in one place
    (_mark_refused, plan.json "next") and read in one place (_advice).
  - A save is tried at most SAVE_ATTEMPTS times on one base head (refusals for size apart:
    each of those learns a smaller limit). A refused version leads to one plan with new
    slots only, and an unknown refusal to one more plan; after that the result is "cannot"
    (_give_up), never another try.
  - plan, confirm, lost, refused, settle, resume and check each return a result made by
    _result, whose "action" is one of ACTIONS.
  - What follows a reply is what its row in the tables above says. A change to confirm,
    refused, lost, check or settle changes a row there and in tests/test_sync_save.py, or
    it is a fault.
  - A plan is made in one place (_new_record) and holds the fields PLAN names, no more and
    no fewer; a plan.json that plan_problem does not pass is read as "a plan that cannot be
    read", never in part.

The best order to read it in: the names at the top, with PLAN; plan, _write_documents and
_new_record (what a save is and what plan.json holds); _send, confirm, lost and refused (one
reply each); settle and
_settle_unmoved (the head decides); _mark_refused and _advice (what one plan tells the
next); then _record_landed and _finish_recording.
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
ACTIONS = (WRITE, READ_HEAD, WAIT, CONFIRMED, MOVED, CANNOT, NOTHING, THEN)

# Why the save cannot be made from here (result["kind"] of a "cannot" result).
CANNOT_STORE_FULL = "store_full"        # the artifact's store is full
CANNOT_NO_ACCESS = "no_access"          # this surface may not use the record
CANNOT_TOO_LARGE = "too_large"          # even one document a call is too large for this surface
CANNOT_HEAD_TOO_LARGE = "head_too_large"    # the head no longer fits in one document or one call
CANNOT_REFUSED = "refused"              # the store keeps refusing, for a reason Etta cannot act on
CANNOT_RECORD_MISSING = "record_missing"    # the record's head has gone from the store
CANNOT_KINDS = (CANNOT_STORE_FULL, CANNOT_NO_ACCESS, CANNOT_TOO_LARGE, CANNOT_HEAD_TOO_LARGE, CANNOT_REFUSED,
                CANNOT_RECORD_MISSING)

# How many times one save is planned or resumed on the same base head without landing before
# it stops and says so: a surface that always loses its replies, or keeps limiting its rate,
# must not keep the tutor calling for ever. Refusals for size do not count: each one learns
# a smaller limit, and they end at one document a call.
SAVE_ATTEMPTS = C.SYNC_SAVE_ATTEMPTS

# out/plan.json is this module's; syncstate adds and reads "outcome". These say which file
# is which inside out/.
PLAN_KIND = "etta-save"
HEAD_FILE = "head.json"
ENTRY_FILE = "entry.json"
PACKED_FILE = "packed.json"     # each packed key's files, as index.json will record them

# The state of one call of the plan.
CALL_WAITING = "waiting"        # not printed yet
CALL_SENT = "sent"              # printed: the tutor may or may not have made it
CALL_DONE = "done"              # its reply gave the expected version
CALL_REFUSED = "refused"        # the store refused it: nothing of it was written
CALL_STATES = (CALL_WAITING, CALL_SENT, CALL_DONE, CALL_REFUSED)

# Why the head is being read (plan.json "awaiting").
WHY_CHECK = "check"             # an outcome nobody knows (a new turn, `sync next --check`)
WHY_LOST = "lost"               # the reply was lost
WHY_MISMATCH = "mismatch"       # the reply gave a version other than the one expected
WHY_CONFLICT = "conflict"       # the store refused a version
WHY_UNKNOWN = "unknown"         # the store refused for a reason Etta does not recognize
WHYS = (WHY_CHECK, WHY_LOST, WHY_MISMATCH, WHY_CONFLICT, WHY_UNKNOWN)

THEN_CHECK = "sync next --check"
THEN_NEXT = "sync next"

CALL_MARK_CHARS = 8             # how much of a call's retry key names the call in `--call`

# --- every field of out/plan.json --------------------------------------------------------------
#
# One line for each field, as shape.py declares the learner's record. plan_problem holds a
# plan.json to these lines when it is read (_pending), and _new_record when it is made, so a
# field is added here or it is not written. MADE marks what a plan has from the moment it is
# made; a field without the mark comes with a reply. shape.VALUE: the field never holds
# nothing.

MADE = "made"

_F, _V = shape.Field, shape.VALUE
_SLOTS = shape.Many(shape.Many(shape.ANYTHING))    # [[slot id, version], ...], as the head's "free" has them

# One document of a call: where it goes, the file in out/ that holds it, the version it must
# have before the write ("new" for one that must not exist) and has after it.
PLAN_DOCUMENT = (
    _F("path", shape.TEXT, _V, MADE),
    _F("from_file", shape.TEXT, _V, MADE),
    _F("expect_version", shape.ANYTHING, _V, MADE),
    _F("bytes", shape.WHOLE, _V, MADE),
    _F("sha256", shape.TEXT, _V, MADE),
    _F("version", shape.WHOLE, _V, MADE),
    _F("slot", shape.TEXT, _V),                     # a slot's document only: its slot id
)

# One write call: its documents, the key it is retried under, the document whose version
# confirms it with the version that document then has, whether it is the commit call (the
# one with the head), its state (CALL_STATES), and how often its reply was reported lost.
PLAN_CALL = (
    _F("documents", shape.Many(PLAN_DOCUMENT), _V, MADE),
    _F("retry_key", shape.TEXT, _V, MADE),
    _F("confirm_path", shape.TEXT, _V, MADE),
    _F("confirm_version", shape.WHOLE, _V, MADE),
    _F("commit", shape.FLAG, _V, MADE),
    _F("status", shape.TEXT, _V, MADE),
    _F("lost", shape.WHOLE, _V, MADE),
)

# What a plan that did not land asks of the next plan on the same base head (_mark_refused
# writes it, _advice reads it).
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
    _F("kind", shape.TEXT, _V, MADE),               # PLAN_KIND
    _F("slug", shape.TEXT, _V, MADE),               # the record page the save goes to
    _F("rec", shape.TEXT, _V, MADE),                # the record id
    _F("device", shape.TEXT, _V, MADE),             # this folder's device id
    _F("made_at", shape.TIME, _V, MADE),            # when the plan was made: the head's time of saving
    _F("base_version", shape.WHOLE, _V, MADE),      # the base head's version; 0 for a record's first save
    _F("base_gen", shape.WHOLE, _V, MADE),          # the base head's generation; 0 for a first save
    _F("base_plan", shape.TEXT, MADE),              # the plan the base head names; nothing for a first save
    _F("first", shape.FLAG, _V, MADE),              # a record's first save: there is no base head
    _F("gen", shape.WHOLE, _V, MADE),               # the new head's generation
    _F("head_path", shape.TEXT, _V, MADE),          # where the head goes in the store
    _F("head_file", shape.TEXT, _V, MADE),          # the file in out/ that holds the new head
    _F("head_version", shape.WHOLE, _V, MADE),      # the version the head has once written
    _F("calls", shape.Many(PLAN_CALL), _V, MADE),   # the write calls, in the order they are sent
    _F("limit", (_F("documents", shape.WHOLE, _V, MADE), _F("bytes", shape.WHOLE, _V, MADE)), _V, MADE),
    _F("keys", shape.Many(shape.TEXT), _V, MADE),   # the keys this save packs anew
    _F("gone", shape.Many(shape.TEXT), _V, MADE),   # the keys it drops from the head
    _F("trusted", shape.FLAG, _V, MADE),            # whether index.json could be trusted when the folder was scanned
    _F("reused", _SLOTS, _V, MADE),                 # free slots written again, each with the version expected
    _F("freed", _SLOTS, _V, MADE),                  # slots this save sets free
    _F("adopted", _SLOTS, _V, MADE),                # stray documents taken into "free"
    _F("dropped", _SLOTS, _V, MADE),                # slots dropped from "free"
    _F("seq", shape.WHOLE, _V, MADE),               # the state's sequence number, as the head gives it
    _F("stored_bytes", shape.WHOLE, _V, MADE),      # the bytes the record holds after this save
    _F("attempts", shape.WHOLE, _V, MADE),          # tries on this base head, this plan counted
    _F("fresh_slot_replans", shape.WHOLE, _V, MADE),    # plans made with new slots only on this base head
    _F("unknown_refusals", shape.WHOLE, _V, MADE),  # unknown refusals met on this base head
    _F("drop_free", shape.Many(shape.TEXT), _V, MADE),  # slots an earlier plan may have written
    _F("entry_omitted", shape.FLAG, _V, MADE),      # a first save planned without the directory entry
    _F("awaiting", (_F("why", shape.TEXT, _V, MADE),), MADE),   # why the head is being read (WHYS), or nothing
    # syncstate's own two (write_plan, mark_plan_refused): "unknown" or "refused", and when.
    _F("outcome", shape.TEXT, _V, MADE),
    _F("refused_at", shape.TIME, _V),
    # What comes with a reply.
    _F("refusal", (_F("kind", shape.TEXT, _V, MADE), _F("line", shape.TEXT, _V, MADE),
                   _F("call", shape.WHOLE, _V, MADE)), _V),      # the store's refusal of a call (refused)
    _F("refused_kind", shape.TEXT, _V),             # WHY_CONFLICT or WHY_UNKNOWN: why a refusal reads the head
    _F("refused_because", shape.TEXT, _V),          # why the plan will not land, in words
    _F("next", PLAN_NEXT, _V),
)


# --- planning a save ----------------------------------------------------------------------

def plan(home, state=None, now=None, began=None, closed=False, force=False, strays=None, rng=None):
    """Plan a save of what changed in this folder since its base head, write its documents and
    out/plan.json, and return the first write step (a "write" result).

    state    the learner's state as store.load returns it (read from the folder when None);
             its "seq" is the head's sequence number
    began    when this sitting began (ISO time text) for the presence list; by default what
             step.json says, or the time of saving
    closed   True for `sync next --closing`: the presence list says this sitting is closed
    force    save a head even when no file changed (to mark the sitting closed)
    strays   stray documents a full listing found ({"slot", "version", "base"}, as
             syncpack.find_strays gives them); none by default, as when a save is planned
             again after a refusal: they wait for a later save. Only those the head's
             version has passed are adopted

    Returns a "write" result, "nothing" when there is nothing to save, "then" while an
    earlier save's outcome is unknown or a load is half applied, or "cannot" when the head
    no longer fits. A folder that is not linked, or whose sync state belongs to another
    learner, raises the EttaError syncstate.check_before_save raises.
    """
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
    # Keys marked "not held" (their part failed its check on load) are neither packed nor
    # dropped, so the head's entries for them stay exactly as they were (section 6.5).
    not_held = set(found["not_held"])
    # A week of quiz records holding a record this folder can no longer read is left out as well,
    # so the shared record's copy of it stays (kept_shared); `sync status` says so.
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
    plan_id = syncpack.new_plan_id(rng)     # drawn before plan_save draws the part and slot ids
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
    # The same check as at the start, now also that every store path the save writes belongs
    # to this folder's record: nothing is put in out/ for another learner's record.
    syncstate.check_before_save(home, state, paths=[path for call in made["calls"] for path in call])
    record = _write_documents(home, link, made, streams, found, gone, limit, advice, saved_at, base)
    return _send(home, record, 0)


def kept_shared(home, found, base):
    """{key: [paths]} of the weeks of quiz records a save from this folder leaves as the shared
    record holds them: weeks the base head names and this folder changed (`found` is its scan),
    in which a quiz record here cannot be read (store.quiz_record_problem) and is not the very
    file this folder last loaded or saved. Sending such a week would put the damaged file in
    the place of the record's copy, which every other device would then load.

    With a trusted index, a damaged file that has not changed since the base is the copy the
    record holds too, so it holds nothing back. Without one that cannot be told, and the week
    is kept. Nothing in the folder is changed: `doctor` goes on reporting the file, with the
    way to repair it, and the week is saved again once it reads or is removed."""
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
    """The learner's name for the head: the state's when it is text, otherwise the link's."""
    learner = state.get("learner") if isinstance(state, dict) else None
    name = learner.get("name") if isinstance(learner, dict) else None
    return name if isinstance(name, str) else link["learner"].get("name", "")


def tip_of(home, seq):
    """The head's "tip": the SHA-256 of the history line that holds sequence number `seq`
    (syncids.tip_hash), or "" when no readable line holds it. Day files are read from the
    newest back, and a later line with the same number wins."""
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
    """What one day file says about sequence number `seq`: (the last line that holds it, as
    bytes without its line ending, or None; whether any line holds a lower number). Lines that
    are not a JSON object with a whole-number "seq" are passed over."""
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
    """[[slot id, version]] of the strays a save on this base may adopt into "free": not named
    by the base head, not in its free list, not dropped by this plan, and written by a save
    that expected a head version below the base head's (syncpack.adoptable_strays). Each slot
    once; anything that is not a stray entry is ignored."""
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
    """Leave the directory entry out of a first save: a first save refused while the record had
    no head finds the entry already written (by another device's save that stopped, or by
    this one's), and every other document of it is new."""
    entry = made["entry_path"]
    made["calls"] = [[path for path in call if path != entry] for call in made["calls"]]
    made["calls"] = [call for call in made["calls"] if call]
    made["entry"] = made["entry_text"] = made["entry_sha256"] = made["entry_path"] = None


def _write_documents(home, link, made, streams, found, gone, limit, advice, saved_at, base):
    """Write the plan's documents into out/ (after removing an earlier plan's), then
    out/plan.json last: the plan exists only once every file it names does."""
    syncstate.clear_out(home)
    documents = _write_out_documents(home, made)
    packed = {"plan": made["plan"], "keys": dict((key, stream["index"]) for key, stream in streams.items()),
              "gone": list(gone), "trusted": bool(found["trusted"])}
    syncstate.write_out_file(home, PACKED_FILE, json.dumps(packed, sort_keys=True, separators=(",", ":")))
    record = _new_record(link, made, documents, gone, bool(found["trusted"]), limit, advice, saved_at, base)
    syncstate.write_plan(home, record)
    return record


def _new_record(link, made, documents, gone, trusted, limit, advice, saved_at, base):
    """What plan.json holds for a save just planned, none of its calls sent yet: the one place a
    plan is made, with every field PLAN marks MADE (syncstate.write_plan gives "outcome" its
    first value as it writes the file). A record that plan_problem would not pass is a bug
    in this module, and is not written."""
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
    """Write every document of a save into out/ (the slots in order, then the head, then the
    directory entry if the save writes one) and return {store path: {"path", "from_file",
    "expect_version" (a version, or "new"), "bytes", "sha256", "version" (the version the
    document has once written)}}; a slot's entry also has "slot"."""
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
    """The calls of a save as plan.json keeps them, none sent yet: each with its documents, its
    retry key, and the document whose version confirms it (the head in the commit call,
    otherwise the call's last document) with the version that document must then have."""
    calls = []
    for paths in made["calls"]:
        docs = [documents[path] for path in paths]
        confirm = made["head_path"] if made["head_path"] in paths else paths[-1]
        calls.append({"documents": docs, "retry_key": syncsteps.compute_retry_key(docs),
                      "confirm_path": confirm, "confirm_version": documents[confirm]["version"],
                      "commit": made["head_path"] in paths, "status": CALL_WAITING, "lost": 0})
    return calls


def _send(home, record, number):
    """Mark call `number` as printed and return its write step."""
    call = record["calls"][number]
    call["status"] = CALL_SENT
    record["awaiting"] = None
    syncstate.write_plan(home, record)
    return _result(WRITE, step=_write_step(record, call), plan=record["plan"], call=number + 1,
                   calls=len(record["calls"]))


def _write_step(record, call):
    """The write step of one call of the plan, with the call's own retry key. In a save of several
    calls the command it names for the reply also names the call (`--call`), so that a report
    is taken for this call only."""
    docs = [dict((name, item[name]) for name in ("path", "from_file", "expect_version", "bytes", "sha256"))
            for item in call["documents"]]
    then = None
    if len(record["calls"]) > 1:
        then = "%s --call %s" % (syncsteps.THEN_WROTE % call["confirm_path"], call_mark(call))
    return syncsteps.write_step(record["slug"], docs, retry_key=call["retry_key"], then=then)


def call_mark(call):
    """What names one call of a plan in `sync next --wrote <version> --call <mark>`: the end of the
    call's retry key, which is made from the call's own documents, so no other call of this
    plan or of an earlier one has it."""
    return call["retry_key"][-CALL_MARK_CHARS:]


# --- after a reply -------------------------------------------------------------------------

def confirm(home, version, now=None, call=None):
    """`sync next --wrote <version> [--call <mark>]`: the reply to the call in flight gave this
    version for the call's last document (the head, in the commit call). `call` is the mark the
    write step printed (call_mark), which every step of a save of several calls carries.

    Only exactly the version the plan expects confirms the call: the next call's write step
    follows ("write"), or, after the commit call, the save is recorded ("confirmed"). Any
    other number makes the next step a read of the head ("read_head"), and so does the
    expected number for the commit call of a record's first save.

    A report is taken only for the call in flight. One that names a call already confirmed
    is the same report run twice: the call in flight is printed again ("write"), under its
    own retry key, so making it a second time changes nothing. One that names any other call
    makes the next step a read of the head. In a save of several calls a report that names no
    call is a wrong command line (E_USAGE), and nothing is changed."""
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
        # Every version of a first save is 1, so this number would be the same had the write
        # never been made (or had the confirm been run twice). Taking it could record a save
        # that the store does not hold. The call stays "sent", and the head decides.
        return _read_head(home, record, WHY_CHECK)
    record["calls"][number]["status"] = CALL_DONE
    if record["calls"][number]["commit"]:
        head = _own_head(home, record)
        return _record_landed(home, record, head, record["head_version"], now, behind=False)
    return _send(home, record, number + 1)


def lost(home, retry_keys=True):
    """`sync next --lost`: the reply to the call in flight never came.

    With retry keys, the first time, the same call is sent again at once under the same key
    (the store gives back the first result if it made the call). After that, and at once on
    a surface without retry keys, the next step is a read of the head, which decides."""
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
    """`sync next --refused '<first line of the error>'`: the store refused the call in flight,
    and nothing of that call was written. `closed` and `force` are what the refused save was
    planned with (plan): a save planned afresh here is planned the same way, so a closing
    save still closes the sitting. What follows depends on the kind of refusal
    (syncsteps.classify_refusal):

      another device saved first   read the head ("read_head"): settle() decides
      too large, too many          keep the smaller limit in link.json, then plan afresh, split
                                   smaller ("write"); "cannot" when one document a call is
                                   already too large
      rate                         wait, then plan afresh ("wait")
      store full, no access        "cannot"
      anything else                read the head ("read_head"); a second such refusal on the
                                   same head is "cannot"
    """
    record = _pending(home)
    if record is None:
        return _result(NOTHING, reason="No save is waiting for a reply.")
    kind = syncsteps.classify_refusal(first_line)
    line = _first_line(first_line) or "the store refused the save without saying why"
    number = _in_flight(record)
    if number is None:
        # No call of this save is waiting for a reply (a refusal reported twice, say): the head decides.
        return _read_head(home, record, WHY_CHECK)
    record["calls"][number]["status"] = CALL_REFUSED
    record["refusal"] = {"kind": kind, "line": line, "call": number + 1}
    if kind == syncsteps.VERSION_CONFLICT:
        return _read_head(home, record, WHY_CONFLICT, refused_because=line)
    if kind == syncsteps.UNKNOWN:
        return _read_head(home, record, WHY_UNKNOWN, refused_because=line)
    size = kind in (syncsteps.TOO_LARGE, syncsteps.TOO_MANY_DOCUMENTS)
    # A refusal for size teaches a smaller limit, and those end at one document a call, so it
    # is not counted as a try.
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
    """Decide a save from the record's head, as a read of etta/<record id>/p/head gave it
    (`head_data` the document's data and `head_version` its version; None and None when the
    read found no head). `closed` and `force` are what the save being settled was planned with
    (plan); a save planned afresh here is planned the same way.

      the head names this plan, as itself or in its chain   "confirmed" (recorded)
      the head moved past the plan's base                    "moved" (the plan is refused)
      the head did not move                                  the save did not land: a save of
          several calls some of which landed is resumed ("write"); a refused version with
          an unmoved head is planned again with new slots, once; anything else is planned
          afresh ("write"). After SAVE_ATTEMPTS tries on the same head, "cannot".

    The head is checked first (syncstate.check_before_load): another learner's head raises
    E_SYNC_WRONG_RECORD, a newer one E_SYNC_NEWER_FORMAT, a damaged one E_SYNC_DAMAGED,
    and nothing is written then."""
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
        # Another device has saved on top of this save: record the head this plan wrote, and
        # hand back the newer head for the folder to load.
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
    """Whether the store's head is still the one the plan was made on: no head for a first
    save, otherwise the base head's version and plan."""
    return (head is None and record["base_version"] == 0) or (
        head is not None and head_version == record["base_version"] and head["plan"] == record["base_plan"])


def _refusal_line(record):
    """The first line of the store's refusal that this plan recorded, or None."""
    return (record.get("refusal") or {}).get("line")


def _settle_unmoved(home, record, now, state, closed, force):
    """The head did not move, so the save did not land. What follows depends on why the head
    was read (plan.json "awaiting"):

      a refused version    plan again with new slots only; a second such refusal is "cannot"
      an unknown refusal   plan again; a second one is "cannot"
      anything else        a save of several calls whose earlier calls all landed is resumed,
                           or is "cannot" once SAVE_ATTEMPTS tries were made; any other
                           save is planned afresh
    """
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
    """Go on with a save of several calls that stopped partway, from its first call not
    confirmed: that call's write step, with its own content and retry key ("write"). The
    store refuses the commit whole if another device saved since (its head write expects
    the version this folder saw); then refused() and settle() take over.

    settle() resumes a save when the head did not move and some of its calls had landed;
    `sync next` may also call this directly to finish a save whose last call was never
    made. Returns "nothing" when no save is pending, "read_head" when every call is done
    but the save was not recorded."""
    record = _pending(home)
    if record is None or record.get("outcome") != syncstate.OUTCOME_UNKNOWN:
        return _result(NOTHING, reason="No save is waiting to be finished.")
    for number, call in enumerate(record["calls"]):
        if call["status"] != CALL_DONE:
            record["attempts"] = record.get("attempts", 1) + 1
            return _send(home, record, number)
    return _read_head(home, record, WHY_CHECK)


def head_step(home):
    """The read of this folder's record head, as a step: what `sync next --check` prints to
    settle an unknown outcome. Its saved file goes to settle()."""
    link = syncstate.require_link(home)
    return syncsteps.get_step(link["slug"], syncids.head_path(link["rec"]))


def check(home):
    """`sync next --check`: a "read_head" result for the pending save (or "nothing" when no
    save is pending). The head it reads goes to settle()."""
    record = _pending(home)
    if record is None:
        if os.path.lexists(syncstate.plan_file(home)):
            return _result(READ_HEAD, step=head_step(home), plan=None)
        return _result(NOTHING, reason="No save is waiting to be settled.")
    return _read_head(home, record, (record.get("awaiting") or {}).get("why") or WHY_CHECK)


def pending(home):
    """What `sync status` can say about the save in out/: None when there is none, else
    {"plan", "outcome", "calls", "calls_done", "call_in_flight", "awaiting", "keys"}."""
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
    """base.json first, then index.json, then out/ cleared: the order that keeps a crash safe
    (syncstate.update_index)."""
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
    """A save whose head base.json already holds, but whose recording stopped before index.json
    was written or out/ cleared (a crash between the steps): finish it. A plan already
    confirmed through a chain, after the folder loaded a newer head, needs only out/ cleared."""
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
    """The head this plan wrote, read back from out/head.json and checked."""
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
    """out/packed.json (each packed key's files, as index.json will record them), or None when it
    cannot be read or is not the file of this plan."""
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
    """The save in out/plan.json, or None when there is none or it is not one this module wrote
    (or cannot be read): plan_problem finds something wrong with it."""
    record = syncstate.read_plan(home, damaged_as_missing=True)
    return record if record is not None and plan_problem(record) is None else None


def plan_problem(record):
    """What keeps `record` from being the plan of a save as this module writes it, in a few
    words; None when it is one. It must have every field PLAN marks MADE and no field PLAN
    does not name, each of the kind its line gives; its kind is PLAN_KIND, it has at least one
    call, every call has a document and a state from CALL_STATES, and a reason for reading
    the head is one of WHYS.

    plan.json is written and read by the same engine on the same device, so anything else in
    it is damage or another program's work, and such a file is "a plan that cannot be read"
    wherever the description at the top of this module says so."""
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
    """Ask for a read of the head, remembering why. A definite refusal is marked as such."""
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
    """Record that this plan will not land, and what the next plan on the same base should do:
    drop from "free" every reused slot this plan may have written (all of them after a
    version refused while the head did not move), use new slots only after such a refusal,
    and count the tries.

    A call still waiting for its reply may have been made, so its reused slots are dropped
    too; except the commit call when `commit_landed` is False (the head shows it did not
    land, and a call is made whole or not at all). `counted` False: this try does not count
    toward SAVE_ATTEMPTS. `reset`: the tries start again from nothing (after giving up, so
    that a later save tries afresh)."""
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
    """The reused slots this plan may have written, which the next plan must not reuse: those
    of every call that is done, and of a call sent and not answered unless it is the commit
    call and `commit_landed` is False. With `fresh_slots`, the reused slots of every call."""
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
    """Stop trying this save ("cannot"), leaving the tries counted from nothing, so the next save
    (after the next recorded change, or in the next sitting) tries afresh."""
    _mark_refused(home, record, reason, commit_landed=False, reset=True)
    return _cannot(home, CANNOT_REFUSED, why)


def _reused(call):
    """The slot ids a call writes with an expected version (slots reused from "free")."""
    return [item["slot"] for item in call["documents"]
            if item.get("slot") and item.get("expect_version") != syncsteps.NEW]


def _advice(home, base):
    """What the refused plan in out/ (if any) asks of the next plan on the same base: slots to
    drop from "free", whether to reuse free slots, whether to leave out the directory entry,
    and the tries so far. A plan on another base starts afresh, keeping only the slots to
    drop (a slot a failed plan may have written must not be reused at its old version)."""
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
    """out/plan.json exists but cannot be read, so nobody can tell which plan it was. The head
    decides what can still be decided: the save in out/ is dropped either way. If it had in
    fact landed, the next save is refused on the head's version, and the folder loads the
    record (its own work) and replays on top of it, so nothing is lost."""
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
    """A result: {"action", "step": None} and the fields given (a "step" among them replaces None)."""
    out = {"action": action, "step": None}
    out.update(fields)
    return out


def _cannot(home, kind, reason, error=None):
    """A "cannot" result: what went wrong, what to tell the learner (section 6.5), and whether
    to offer the sitting file (in a chat, where the working copy can vanish)."""
    chat = syncstate.working_copy_name(home) is not None
    out = _result(CANNOT, kind=kind, reason=reason, say=say_cannot(kind, chat), sitting_file=chat)
    if error is not None:
        out["error"] = error.to_dict()
    return out


_SAY_CHAT = ("Today's work is not saved to your record yet. Please download this file now so nothing is lost; "
             "next time I can add it back.")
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
    """What the tutor tells the learner when a save cannot be made (section 6.5): in a chat, to
    download the sitting file now; on a computer, that the work is safe in the folder."""
    if kind not in CANNOT_KINDS:
        raise ValueError("a save that cannot be made is one of %s, not %r" % (", ".join(CANNOT_KINDS), kind))
    return _SAY_CHAT if chat else _SAY_COMPUTER[kind]


# --- small helpers ----------------------------------------------------------------------------------

def _whole(value):
    """An integer from an integer or a whole double, else None (true and false are not numbers)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and abs(value) <= syncids.LARGEST_EXACT_INTEGER \
            and value == int(value):
        return int(value)
    return None


def _first_line(text):
    """The first line of a store's error that holds anything, without quotes around it."""
    if not isinstance(text, str):
        return ""
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip().strip("\"'`").strip()
        if line:
            return line
    return ""


def _whole_text(text):
    """A version as the tutor typed it after --wrote: digits, perhaps with spaces around them."""
    text = text.strip()
    return int(text) if text.isdigit() and text.isascii() else None
