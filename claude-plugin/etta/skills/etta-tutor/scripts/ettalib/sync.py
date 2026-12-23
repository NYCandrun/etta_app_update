"""The `sync next` state machine: the steps that load and save the shared learner record, printed
one at a time for the tutor to carry out.

Each call prints one step: a read for the tutor to make with the artifact tool (its reply saved
to a file), a write (documents from files, each with the version it expects), a wait, words to
say, or "ready". The tutor makes the step and runs what its "then" says, which feeds the
outcome back here:

    sync next --start [--surface code|chat] [--slug S] [--root DIR] [--record R]
                                   begin a sitting: settle, load, save, then ready
    sync next --saved <file> [--cursor C]   the file a read saved ("none" when it saved none)
    sync next --wrote <version> [--call <mark>]
                                            the version a write's reply gave (and, in a save
                                            of several calls, the call the step named)
    sync next --refused '<first line>'      the store refused the write
    sync next --lost                        the write's reply never came
    sync next --check                       settle a save whose outcome is not known
    sync next --closing                     save what is left and mark the sitting closed
    sync next                               go on (after a wait or a say, or to finish
                                            whatever is left)

A job (_JOBS) is a fixed list of stages, run in order. A stage either returns a step to print,
which ends the call, or None, which ends the stage. .etta-sync/step.json keeps the step last
printed, what it waits for and, in "data", the job (JOB and STAGE list every field). The work of
each stage belongs to other modules: syncsave, syncload, replay, replayaside, syncjoin.

What must always hold:
  - Nothing here calls the store. A folder that is not linked is never loaded into, unless it is
    missing, empty or holds only sync state (a join reads the record into .etta-sync/incoming/
    and leaves the rest to `sync link`).
  - Every `sync next` finishes a load or a join that was interrupted while it was being moved
    into the folder (finish_apply) before it runs any stage.
  - The folder never takes the record over unsaved work of the same part without setting the
    sitting aside first. From the moment the folder has taken the record, the set-aside copy is
    kept until the save that carries its replay has landed.
  - What an interrupted call must find again is kept in step.json at once (_Machine.keep).
  - A command that already recorded a change never fails because its save could not be planned
    (reply_field).

Read next_step, _begin_for and _go_on first (which job, which outcome), then _Machine, the stages
in the order of a start job, _start and _fresh, reply_field, and the functions for a join last.
"""

import os
import shlex
import shutil
from datetime import timedelta

from . import clock, partkeys, replay, replayaside, shape, store, syncids, syncjoin, syncload, syncpack
from . import syncsave, syncstate, syncsteps, transfer
from . import constants as C
from .errors import EttaError

# --- names ------------------------------------------------------------------------------------

JOB_START = "start"             # --start on a linked folder
JOB_FRESH = "fresh"             # --start making a fresh working copy (or a copy on a computer)
JOB_NEXT = "next"               # a plain `sync next`, or --check
JOB_CLOSING = "closing"         # --closing
JOB_SAVE = "save"               # the save of a recorded change, begun by reply_field
JOB_JOIN = "join"               # a whole load for `sync link` to compare and join
JOB_AFTER_JOIN = "after join"   # the replay and save that finish a join

STAGE_SETTLE = "settle"
STAGE_REPLAY = "replay"
STAGE_LOAD = "load"
STAGE_SAVE = "save"
STAGE_CLEANUP = "cleanup"
STAGE_READY = "ready"
STAGES = (STAGE_SETTLE, STAGE_REPLAY, STAGE_LOAD, STAGE_SAVE, STAGE_CLEANUP, STAGE_READY)

_JOBS = {
    JOB_START: (STAGE_SETTLE, STAGE_REPLAY, STAGE_LOAD, STAGE_SAVE, STAGE_CLEANUP, STAGE_READY),
    JOB_FRESH: (STAGE_LOAD, STAGE_SAVE, STAGE_CLEANUP, STAGE_READY),
    JOB_NEXT: (STAGE_SETTLE, STAGE_REPLAY, STAGE_SAVE, STAGE_CLEANUP, STAGE_READY),
    JOB_CLOSING: (STAGE_SETTLE, STAGE_REPLAY, STAGE_SAVE, STAGE_CLEANUP, STAGE_READY),
    JOB_SAVE: (STAGE_SAVE, STAGE_CLEANUP, STAGE_READY),
    JOB_JOIN: (STAGE_LOAD, STAGE_READY),
    JOB_AFTER_JOIN: (STAGE_REPLAY, STAGE_SAVE, STAGE_CLEANUP, STAGE_READY),
}
_ASKS_PRESENCE = (JOB_START, JOB_FRESH)

# What a stage waits for (its "waits"), matching the step it printed.
WAITS_SAVED = syncstate.WAITS_SAVED     # the file a read saved
WAITS_WROTE = syncstate.WAITS_WROTE     # the outcome of a write
WAITS_NEXT = syncstate.WAITS_NEXT       # `sync next` again (after a wait or a say)
WAITS = (WAITS_SAVED, WAITS_WROTE, WAITS_NEXT)

# --- every field of the job in step.json ("data") --------------------------------------------------
#
# job_problem refuses a job with a field that is not listed here, so a new field must be added here
# too. MADE marks what is there from the moment the job, the stage or the entry is made; a field
# without the mark is added as the job goes. shape.VALUE: the field never holds null.

MADE = "made"
_PHASES = ("reading", "checked", "aside", "replace")    # of a load stage, in the order it goes through them

_F, _V = shape.Field, shape.VALUE

# One stage of a job: its name (STAGES) and its own progress.
STAGE = (
    _F("name", shape.TEXT, _V, MADE),
    _F("begun", shape.FLAG, _V),            # settle, save: the stage's first turn was taken
    _F("waits", shape.TEXT, _V),            # what the step it printed waits for (WAITS)
    _F("closing", shape.FLAG, _V),          # save: this save marks the sitting closed
    _F("after", shape.TEXT, _V),            # save: "wait" once a wait step was printed for a refused write
    _F("then_turns", shape.WHOLE, _V),      # save: planned again after an earlier save was settled (once)
    _F("phase", shape.TEXT, _V),            # load: how far it is (_PHASES)
    _F("point", shape.WHOLE, _V),           # load: the event the sitting is set aside from
    _F("aside", shape.TEXT, _V),            # load: the folder the sitting is set aside in
    _F("reloads", shape.WHOLE, _V),         # load: how often the record was read again
    _F("asked", shape.FLAG, _V),            # ready: the presence question was asked
)

JOB = (
    _F("job", shape.TEXT, _V, MADE),                    # which job (_JOBS)
    _F("stages", shape.Many(STAGE), _V, MADE),          # the stages still to run, the current one first
    _F("says", shape.Many(shape.TEXT), _V, MADE),       # words for the learner not said yet
    _F("replay_says", shape.Many((                      # what each replay found to say, until a save settles how
        _F("say", shape.TEXT, MADE),
        _F("on_top", shape.FLAG, _V, MADE))), _V, MADE),
    _F("replayed", shape.Many(shape.TEXT), _V, MADE),   # set-aside sittings replayed and not yet cleaned up
    _F("ours", shape.Many(shape.TEXT), _V, MADE),       # those this folder set aside itself, for a newer record
    _F("presence", (                                    # the other device to ask about, or nothing
        _F("device", shape.TEXT, MADE),
        _F("label", shape.TEXT, MADE),
        _F("last_save", shape.TEXT, _V, MADE)), MADE),
    _F("moved", shape.FLAG, _V, MADE),                  # another device saved first during this job
    _F("saved_ok", shape.FLAG, _V, MADE),               # the record holds everything this folder does
    _F("cannot", (                                      # the save that could not be made, or nothing
        _F("kind", shape.TEXT, MADE),
        _F("reason", shape.TEXT, MADE),
        _F("file", shape.TEXT, _V),                     # the sitting file written for it
        _F("sitting_file_error", shape.ANYTHING, _V)), MADE),    # or why none could be written
    _F("finished", shape.FLAG, _V, MADE),               # "ready" was printed
    _F("fresh", (                                       # a fresh working copy, or a join: the record to load
        _F("slug", shape.TEXT, _V, MADE),
        _F("rec", shape.TEXT, _V, MADE),
        _F("created_at", shape.TEXT, _V, MADE),
        _F("name", shape.TEXT, MADE),
        _F("label", shape.TEXT, _V, MADE)), _V),
    _F("check_record", shape.FLAG, _V),                 # a save of several calls landed: "ready" asks for `sync verify`
    _F("blocked", shape.TEXT, _V),                      # the command "ready" asks for in place of a load
    _F("join", (                                        # a join's whole load is ready: the head it read
        _F("head", shape.ANYTHING, MADE),
        _F("version", shape.WHOLE, MADE)), _V),
)

# The outcome a call of `sync next` brings (one of these, or none).
EVENT_NEXT = "next"
EVENT_SAVED = "saved"
EVENT_WROTE = "wrote"
EVENT_REFUSED = "refused"
EVENT_LOST = "lost"
_WRITE_EVENTS = (EVENT_WROTE, EVENT_REFUSED, EVENT_LOST)

NOTHING_SAVED = "none"          # `sync next --saved none`: the read saved no file (it found nothing)

# Whether a surface's write tool takes a retry key (Claude Code's calls it idempotencyKey). If a
# tool ignores the key, sending the write again is still safe: a write that already landed is then
# refused on its expected versions, and the head read that follows decides.
RETRY_KEYS = {syncsteps.SURFACE_CODE: True, syncsteps.SURFACE_CHAT: True}

# The label a new working copy's link gives this device, in words (link.json "label").
LABELS = {syncsteps.SURFACE_CODE: "Claude Code session", syncsteps.SURFACE_CHAT: "chat"}

# How many stages one call may work through before it must print a step. Only an error in this
# module could reach it; it stops the call with E_INTERNAL instead of looping.
_MOST_TURNS = 200

SITTING_DIR_PREFIX = "sitting-"     # .etta-sync/sitting-<time>: a set-aside copy made only for a sitting file
REPLAYS_FIELD = "replays"           # link.json: how many sittings this folder has replayed (for sync status)
JOIN_SYNC_DETAIL = "sync"           # the key complete_join reads in the details join() keeps in its marker

PRESENCE_QUESTION = ("Are you still in the middle of a session on your other device? If so, it's best to finish "
                     "there first.")
THEN_VERIFY = "sync verify"         # the "next" of a ready step after a save of several calls
_ADDED_ON_TOP = ("Your other device saved some work since this one last saved, so I've added the work from here on "
                 "top of it.")
_NOT_SAVED_YET = "It's in this copy, but not saved to your shared record yet."
_REPLAY_NOT_SAVED = ("Your other device saved some work since this one last saved, so I've added the work from here "
                     "on top of it in this copy.")


# --- the command ----------------------------------------------------------------------------------

def next_step(home=None, start=False, surface=None, slug=None, root=None, record=None, saved=None, cursor=None,
              wrote=None, refused=None, lost=False, check=False, closing=False, now=None, cur=None, call=None):
    """`sync next`: take the outcome of the step printed last (if any), work out what comes next,
    and return the reply to print: the step itself ({"step": "read" | "write" | "wait" | "say" |
    "ready", ...}), with "home" (the folder the next calls name with --home) and, after a read,
    "inputs_removed" and "inputs_kept" (the saved files removed, and those kept with why).

    At most one outcome is given: `saved` (the path of the file a read saved, or "none"), with
    `cursor` when the reply gave a next page; `wrote` (the version a write's reply gave, as a
    whole number or its text), with `call` when the write step named its call; `refused` (the
    first line of the store's error); or `lost`. `start`, `check` and `closing` begin a job, and
    `slug`, `root` and `record` belong to `start` only.

    Without `start`, refuses a folder that is not linked (E_SYNC_NOT_LINKED), a missing one
    (E_NO_HOME) and a saved file no read waits for (E_USAGE)."""
    now = now or clock.now()
    event = _event(saved, cursor, wrote, refused, lost, call)
    begins = [name for name, given in (("--start", start), ("--check", check), ("--closing", closing)) if given]
    if len(begins) > 1:
        raise _usage("%s cannot be given together" % " and ".join(begins))
    if surface is not None and surface not in syncsteps.SURFACES:
        raise _usage("--surface is code (Claude Code) or chat (a claude.ai chat), not %r" % (surface,))
    if not start and (slug is not None or root is not None or record is not None):
        raise _usage("--slug, --root and --record go with --start")
    if begins and event is not None and not (start and event[0] == EVENT_SAVED):
        raise _usage("%s starts afresh, so it takes no outcome of an earlier step" % begins[0])
    if start:
        return _start(home, root, slug, record, surface, event, now, cur)
    home = _existing_home(home)
    step = syncstate.read_step(home, damaged_as_missing=True)
    ctx = step.get("data") if step else None
    if not _is_ctx(ctx):
        ctx = None
    link = syncstate.read_link(home)
    if link is None and syncstate.apply_pending(home) is None \
            and not (ctx and ctx.get("job") in (JOB_FRESH, JOB_JOIN) and not ctx.get("finished")):
        raise syncstate.not_linked(home)
    machine = _Machine(home, step, surface, now, cur)
    machine.finish_apply()
    if machine.joined and not (check or closing):
        # An interrupted join was just finished: what was waiting belonged to it.
        return machine.run(None)
    if check or closing:
        # A closing save whose outcome --check settles is still a closing save: the job it
        # belongs to is not finished, and its save stage still carries "closing". Begun as a
        # plain job, the save would say this sitting is still open, and the learner's other
        # device would ask whether a session is going on there.
        unfinished = machine.ctx if machine.ctx and not machine.ctx.get("finished") else None
        was_closing = unfinished is not None and any(stage.get("closing") for stage in unfinished["stages"])
        machine.begin(JOB_CLOSING if closing or was_closing else JOB_NEXT)
        return machine.run(None)
    if ctx is None or ctx.get("finished"):
        return _begin_for(machine, event)
    return _go_on(machine, event)


def _begin_for(machine, event):
    """No job is in progress: begin one that fits the outcome given, and run it."""
    if event is not None and event[0] == EVENT_SAVED:
        raise _no_read_waiting()
    machine.begin(JOB_SAVE if event is not None and event[0] in _WRITE_EVENTS else JOB_NEXT,
                  waiting_write=event is not None and event[0] in _WRITE_EVENTS)
    return machine.run(event)


def _go_on(machine, event):
    """A job is in progress: run it with the outcome given, if the current stage waits for that kind.
    The outcome of a write while no step is waiting for one begins a save job, unless a read is
    waiting, which is a usage error."""
    waits = machine.current().get("waits")
    if event is None:
        return machine.run((EVENT_NEXT,))
    if event[0] == EVENT_SAVED and waits != WAITS_SAVED:
        raise _no_read_waiting()
    if event[0] in _WRITE_EVENTS and waits != WAITS_WROTE:
        if waits == WAITS_SAVED:
            raise _usage("sync next is waiting for the file a read saved, not for the outcome of a write",
                         "Run `sync next` to see the read it waits for, or `sync next --check` if a write was made "
                         "since. Nothing was changed.")
        machine.begin(JOB_SAVE, waiting_write=True)
    return machine.run(event)


def _event(saved, cursor, wrote, refused, lost, call=None):
    """(kind, value...) of the outcome given, or None. More than one is a usage error."""
    given = [name for name, value in (("--saved", saved), ("--wrote", wrote), ("--refused", refused))
             if value is not None]
    if lost:
        given.append("--lost")
    if len(given) > 1:
        raise _usage("only one of --saved, --wrote, --refused and --lost can be given at a time")
    if cursor is not None and saved is None:
        raise _usage("--cursor goes with --saved, naming the next page of the same read")
    if cursor is not None and (not isinstance(cursor, str) or not cursor.strip()):
        raise _usage("--cursor needs the nextCursor text the reply gave")
    if call is not None and wrote is None:
        raise _usage("--call goes with --wrote, naming the call the write step printed")
    if call is not None and (not isinstance(call, str) or not call.strip()):
        raise _usage("--call needs the call's name, as the write step printed it")
    if saved is not None:
        if not isinstance(saved, str) or not saved.strip():
            raise _usage("--saved needs the path of the file the read saved, or none")
        path = None if saved.strip().lower() == NOTHING_SAVED else saved
        return (EVENT_SAVED, path, cursor.strip() if cursor else None)
    if wrote is not None:
        return (EVENT_WROTE, wrote, call.strip() if call else None)
    if refused is not None:
        if not isinstance(refused, str) or not refused.strip():
            raise _usage("--refused needs the first line of the store's error, in single quotes")
        return (EVENT_REFUSED, refused)
    if lost:
        return (EVENT_LOST,)
    return None


def _existing_home(home):
    """The absolute path of an existing folder for `sync next`. A missing one is a reset sandbox or a
    wrong path (E_NO_HOME, saying how to load the record again)."""
    if not isinstance(home, str) or not home:
        raise EttaError("E_NO_HOME", "sync next needs --home, the learner's Etta folder or working copy.",
                        "Give --home, or begin with `sync next --start` as references/sync.md says.")
    home = os.path.abspath(home)
    if not os.path.isdir(home):
        raise EttaError("E_NO_HOME",
                        "There is no folder at %s: if it was this chat's working copy, the chat's workspace was "
                        "reset." % home,
                        "Load the record again with `sync next --start --slug <the record page's slug, as earlier "
                        "steps named it> --root <the same folder as before>`. The shared record is safe up to its "
                        "last save; re-enter anything since then from the conversation, as "
                        "references/sync-problems.md says.")
    return home


def _usage(message, fix=None):
    return EttaError("E_USAGE", "Wrong command line: %s." % message,
                     fix or "See the sync steps in references/sync.md. Nothing was changed.")


def _no_read_waiting():
    return _usage("sync next was given a saved file, but no read is waiting for one",
                  "Run `sync next` to see the step it is waiting for. Nothing was changed.")


def _is_ctx(ctx):
    return job_problem(ctx) is None


def job_problem(ctx):
    """What keeps `ctx` (the "data" of step.json) from being a job as this module writes one, in a few
    words; None when it is one.

    step.json is written and read by the same engine on the same device, so anything else in it is
    damage or another program's work. Such a job is not gone on with, in whole or in part: the
    call begins the job that fits it (next_step), which settles a save left in flight."""
    if not isinstance(ctx, dict):
        return "it is not a JSON object"
    lacking = shape.lacking(ctx, JOB, MADE)
    if lacking:
        return "it has no %s" % lacking[0]
    unnamed = shape.undeclared(ctx, JOB)
    if unnamed:
        return "it has a field no job has, %s" % unnamed[0]
    wrong = shape.problems(ctx, JOB)
    if wrong:
        return wrong[0]
    if ctx["job"] not in _JOBS:
        return "its job is not one of %s" % ", ".join(sorted(_JOBS))
    for stage in ctx["stages"]:
        if stage["name"] not in STAGES:
            return "a stage is not one of %s" % ", ".join(STAGES)
        if stage.get("waits", WAITS_NEXT) not in WAITS:
            return "a stage waits for something that is not one of %s" % ", ".join(WAITS)
        if stage.get("phase", _PHASES[0]) not in _PHASES:
            return "the phase of a load is not one of %s" % ", ".join(_PHASES)
    return None


def _new_job(job, old, fresh=None):
    """The job `job` just begun: the one place a job is made. `old` is the job before it, or None; of
    it the new job keeps what outlives a job, the sittings replayed but not yet cleaned up and
    the words not yet said. `fresh` is the record a fresh working copy or a join loads."""
    old = old or {}
    ctx = {"job": job, "stages": [_new_stage(name) for name in _JOBS[job]],
           "says": list(old.get("says") or []), "replay_says": list(old.get("replay_says") or []),
           "replayed": list(old.get("replayed") or []), "ours": list(old.get("ours") or []),
           "presence": None, "moved": False,
           "saved_ok": False, "cannot": None, "finished": False}
    if fresh is not None:
        ctx["fresh"] = fresh
    problem = job_problem(ctx)
    if problem is not None:
        raise ValueError("the job of `sync next` was made wrongly: %s" % problem)
    return ctx


def _new_stage(name, **progress):
    """The one place a stage is made. `progress` is what it starts with."""
    if name not in STAGES or not set(progress) <= set(field.name for field in STAGE):
        raise ValueError("a stage is one of %s with fields STAGE names, not %r with %s"
                         % (", ".join(STAGES), name, sorted(progress)))
    stage = {"name": name}
    stage.update(progress)
    return stage


# --- starting a sitting ------------------------------------------------------------------------

def _start(home, root, slug, record, surface, event, now, cur):
    """`sync next --start`, with --home (_start_in_folder) or with --slug and --root, the folder a chat
    keeps its working copies in. There a copy already linked to the learner named with --record is
    begun as a kept folder; otherwise the learners in the page are listed first (_fresh)."""
    if home is not None and root is not None:
        raise _usage("--start takes --home (a folder) or --root (where working copies are kept), not both")
    if record is not None and not syncids.is_record_id(record):
        raise _usage("--record needs a record id (10 letters and digits, as the listing of learners gave it), "
                     "not %r" % (record,))
    if slug is not None and (not isinstance(slug, str) or not slug.strip() or any(ch.isspace() for ch in slug)):
        raise _usage("--slug needs the record page's slug")
    saved = event[1] if event is not None else None
    listed = event is not None
    if home is not None:
        return _start_in_folder(os.path.abspath(home), slug, record, surface, saved, listed, now, cur)
    if root is None:
        raise _usage("sync next --start needs --home (a linked folder), or --slug with --root (where a chat keeps "
                     "its working copies)")
    if slug is None:
        raise _usage("--root needs --slug, the record page's slug")
    records = _records_folder(root)
    if record is not None and not listed and _linked_to(os.path.join(records, record), slug, record):
        # Without --record the listing comes first, since the page may keep several learners.
        return _linked_start(os.path.join(records, record), surface, now, cur)
    return _fresh(slug, record, surface, saved, listed, now, cur, records=records, root=root)


def _start_in_folder(home, slug, record, surface, saved, listed, now, cur):
    """`sync next --start --home <folder>`: a linked folder begins its sitting (--slug and --record, if
    given, must be its own); a folder that is missing, empty or holds only sync state takes a fresh
    copy of the record, which needs --slug. Any other folder is the learner's own and not linked:
    E_SYNC_NOT_LINKED."""
    _finish_first_apply(home, surface, now, cur)
    link = syncstate.read_link(home) if os.path.isdir(home) else None
    if link is not None:
        if (slug is not None and slug != link["slug"]) or (record is not None and record != link["rec"]):
            raise syncpack.wrong_record("this folder is linked to record %s in the page %s"
                                        % (link["rec"], link["slug"]))
        if listed:
            raise _usage("this folder is already linked, so no listing of learners is needed")
        return _linked_start(home, surface, now, cur)
    if not only_sync_state(home):
        raise syncstate.not_linked(home)
    if slug is None:
        raise _usage("a new copy of the shared record needs --slug, the record page's slug")
    return _fresh(slug, record, surface, saved, listed, now, cur, home=home)


def _records_folder(root):
    """The folder that holds a chat's working copies: `root` itself when it is named etta-records,
    otherwise etta-records inside it. `open --root` looks for them there."""
    root = os.path.abspath(root)
    if os.path.basename(root) == syncstate.RECORDS_DIR:
        return root
    return syncstate.records_root(root)


def only_sync_state(folder):
    """Whether a folder is missing, empty, or holds nothing but .etta-sync/ (a fresh copy whose load
    stopped before any file was moved in). Only such a folder may take a fresh copy; anything else
    is the learner's and is never written into by a load. `sync link --record` asks here too."""
    try:
        # The lock a command holds in the folder while it runs is not a file of the learner's.
        return all(name in (syncids.SYNC_DIR, store.LOCK_FILE) for name in os.listdir(folder))
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _finish_first_apply(home, surface, now, cur):
    """Finish a fresh copy (or a join) that was interrupted while its files were being moved in, so
    the folder is linked as the load meant it to be."""
    if os.path.isdir(home) and syncstate.read_link(home) is None and syncstate.apply_pending(home) is not None:
        machine = _Machine(home, syncstate.read_step(home, damaged_as_missing=True), surface, now, cur)
        machine.finish_apply()
        if machine.joined:
            machine.keep()


def _linked_to(folder, slug, rec):
    if not os.path.isdir(folder):
        return False
    link = syncstate.read_link(folder)
    return link is not None and link["slug"] == slug and link["rec"] == rec


@store.as_writer
def _linked_start(home, surface, now, cur):
    """Begin a sitting in a linked folder: finish an interrupted load, then run the start job.

    It holds the folder's lock itself (store.as_writer): a chat begins its sitting with --root and
    no --home, so the command line holds no lock for it, and this call may settle a save and
    replay a set-aside sitting in the working copy it finds."""
    step = syncstate.read_step(home, damaged_as_missing=True)
    machine = _Machine(home, step, surface, now, cur)
    machine.began = clock.iso(now)
    machine.finish_apply()
    _forget_call_limit(home)
    machine.begin(JOB_START)
    return machine.run(None)


def _forget_call_limit(home):
    """Drop the per-call limit a refusal taught this folder (syncsave.refused), as each sitting begins.
    Why a call was refused is read from the wording of the store's error, so a limit can be learned
    from a refusal that was not about size; kept, it would split every later save of this folder
    into more calls. A surface whose limit really is smaller teaches it again with one refused call."""
    link = syncstate.read_link(home)
    if link is not None and link.get("call_limit") is not None:
        syncstate.set_call_limit(home, None)


def _fresh(slug, record, surface, saved, listed, now, cur, home=None, records=None, root=None):
    """A fresh copy: list the learners in the page, choose one, then load the whole record. When a
    working copy linked to that learner is already there, it begins a sitting as a kept folder
    instead. The listing keeps no state: the command it prints repeats the flags."""
    then = _fresh_command(slug, record, surface, root)
    if not listed:
        # "if_more" is the same command as "then" and takes no cursor: an entry is under 200 bytes
        # and a page keeps a handful of learners, far below what one page of a listing holds.
        step = syncsteps.list_step(slug, syncids.STORE_ROOT, then=then + " --saved <the file the read saved>",
                                   if_more=then + " --saved <the file the read saved>",
                                   if_nothing=then + " --saved " + NOTHING_SAVED)
        return _printed(step, surface, home)
    learners, read = _learners_listed(saved)
    inputs = {}
    if record is not None:
        chosen = [item for item in learners if item["record"] == record]
        if not chosen:
            raise _usage("the record page holds no learner with the record id %s" % record,
                         "Run the same command without --record and choose from the learners it lists. Nothing "
                         "was changed.")
        learner = chosen[0]
    elif not learners:
        return syncsteps.ready_step(found=0, learners=[])
    elif len(learners) > 1:
        return _printed(_which_learner_step(learners, slug, surface, root, saved), surface, home)
    else:
        learner = learners[0]
    if home is None:
        home = os.path.join(records, learner["record"])
        _finish_first_apply(home, surface, now, cur)
    if _linked_to(home, slug, learner["record"]):
        # The folder's lock is taken before the listing is removed: a start refused for the lock
        # (E_BUSY) has changed nothing, so the same command, with the same listing, runs again.
        with store.writer(home):
            if read is not None:
                inputs = _inputs(syncsteps.remove_used([read], learner["record"], keep_inside=[]))
            reply = _linked_start(home, surface, now, cur)
        reply.update(inputs)
        return reply
    if read is not None:
        inputs = _inputs(syncsteps.remove_used([read], learner["record"], keep_inside=[]))
    if os.path.isdir(home) and syncstate.read_link(home) is not None:
        raise syncpack.wrong_record("the folder %s is linked to another record" % home)
    if not only_sync_state(home):
        raise syncstate.not_linked(home)
    reply = _begin_fresh_copy(home, slug, learner, surface, now, cur)
    reply.update(inputs)
    return reply


def _which_learner_step(learners, slug, surface, root, saved):
    """The say step that asks which of several learners this is, carrying "learners". Its "then" is the
    same --start command with --record to fill in and the same saved listing, so the listing is
    not read again."""
    # Each with the day they started: the page's list keeps the name a record was first saved
    # with (often none), so the name alone may be an old one, or the same for two learners.
    names = _join_words(["%s (started %s)" % (item["name"] or "a learner with no name", _day_words(item["started"]))
                         for item in learners])
    again = _fresh_command(slug, None, surface, root).replace(
        "--start", "--start --record <the record id of the learner chosen>", 1)
    step = syncsteps.say_step("Your record page keeps %d learners: %s. Which one are you?" % (len(learners), names),
                              then="%s --saved %s" % (again, shlex.quote(saved)))
    step["learners"] = learners
    return step


def _begin_fresh_copy(home, slug, learner, surface, now, cur):
    os.makedirs(home, exist_ok=True)
    machine = _Machine(home, None, surface, now, cur)
    machine.began = clock.iso(now)
    machine.begin(JOB_FRESH, fresh={"slug": slug, "rec": learner["record"], "created_at": learner["created_at"],
                                    "name": learner["name"], "label": LABELS[machine.surface]})
    reply = machine.run(None)
    reply["home"] = home
    return reply


def _fresh_command(slug, record, surface, root):
    """The `sync next --start` command that repeats these flags. A step printed before a working copy
    exists keeps no state, so what it says to run next must carry everything."""
    parts = ["sync next --start"]
    if surface is not None:
        parts.append("--surface " + surface)
    parts.append("--slug " + shlex.quote(slug))
    if root is not None:
        parts.append("--root " + shlex.quote(os.path.abspath(root)))
    if record is not None:
        parts.append("--record " + record)
    return " ".join(parts)


def _learners_listed(saved):
    """([{"record", "name", "created_at", "started"}], the read) from a saved listing of the page's
    learners, sorted by name. An entry whose record id does not belong to its learner is skipped."""
    if saved is None:
        return [], None
    read = syncsteps.read_saved(saved, collection=syncids.STORE_ROOT)
    out = []
    for document in read["documents"]:
        data, rec = document["data"], document["id"]
        if not isinstance(data, dict) or not syncids.is_record_id(rec) or data.get("rec") != rec:
            continue
        created_at = data.get("created_at")
        if not isinstance(created_at, str) or not created_at or syncids.record_id(created_at) != rec:
            continue
        name = data.get("name") if isinstance(data.get("name"), str) else ""
        if any(item["record"] == rec for item in out):
            continue
        out.append({"record": rec, "name": name, "created_at": created_at, "started": created_at[:10]})
    out.sort(key=lambda item: (item["name"].lower(), item["created_at"]))
    return out, read


def _day_words(day):
    try:
        year, month, number = (int(part) for part in str(day).split("-"))
        return "%s %d, %d" % (replay.MONTHS[month - 1], number, year)
    except (ValueError, IndexError):
        return str(day)


def _join_words(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return "%s and %s" % (", ".join(items[:-1]), items[-1])


def _printed(step, surface, home):
    """A step printed without a machine, so nothing is kept in step.json; with "home" when it is known."""
    reply = syncsteps.for_surface(step, surface or syncsteps.SURFACE_CODE)
    if home is not None:
        reply["home"] = home
    return reply


def _inputs(outcome):
    out = {}
    if outcome.get("inputs_removed"):
        out["inputs_removed"] = list(outcome["inputs_removed"])
    if outcome.get("inputs_kept"):
        out["inputs_kept"] = list(outcome["inputs_kept"])
    return out


# --- the machine ------------------------------------------------------------------------------------

class _Machine(object):
    """One call's work on a folder's job: its stages, run in order until one prints a step."""

    def __init__(self, home, step, surface, now, cur):
        """`step` is step.json as read, or None. Its job is taken up only when it is one this module
        wrote; the surface given wins over the one step.json remembers."""
        self.home = home
        step = step or {}
        self.ctx = step.get("data") if _is_ctx(step.get("data")) else None
        self.printed = step.get("printed")
        self.surface = surface or step.get("surface") or syncsteps.SURFACE_CODE
        self.began = step.get("began")
        self.now = now
        self.cur = cur
        self.extra = {}
        self.joined = False     # finish_apply finished a join and began the job that follows it

    # --- the job -----------------------------------------------------------------------------

    def begin(self, job, waiting_write=False, fresh=None):
        """Start a job afresh. With `waiting_write` its save stage already waits for the outcome of a write."""
        self.ctx = _new_job(job, self.ctx, fresh)
        if job == JOB_CLOSING:
            self.stage_named(STAGE_SAVE)["closing"] = True
        if waiting_write:
            save = self.stage_named(STAGE_SAVE)
            save["begun"] = True
            save["waits"] = WAITS_WROTE
        if self.began is None:
            self.began = clock.iso(self.now)

    def current(self):
        return self.ctx["stages"][0] if self.ctx and self.ctx["stages"] else {}

    def stage_named(self, name):
        for stage in self.ctx["stages"]:
            if stage["name"] == name:
                return stage
        return None

    def insert_after_current(self, names):
        self.ctx["stages"][1:1] = [_new_stage(name) for name in names]

    def run(self, event):
        for _ in range(_MOST_TURNS):
            if not self.ctx["stages"]:
                self.ctx["stages"] = [_new_stage(STAGE_READY)]
            stage = self.ctx["stages"][0]
            out = _HANDLERS[stage["name"]](self, stage, event)
            event = None
            if out is None:
                self.ctx["stages"].pop(0)
                continue
            return self.print_step(out)
        raise RuntimeError("sync next went through %d stages without a step to print" % _MOST_TURNS)

    # --- printing and keeping step.json ------------------------------------------------------

    def print_step(self, step):
        """Keep the step and the job in step.json, then return the step as this surface prints it. It is
        kept first, so the next call knows which outcome belongs to it."""
        stage = self.current()
        if step["step"] == syncsteps.STEP_READY:
            self.ctx["finished"] = True
            stage.pop("waits", None)
        elif step["step"] == syncsteps.STEP_READ:
            stage["waits"] = WAITS_SAVED
        elif step["step"] == syncsteps.STEP_WRITE:
            stage["waits"] = WAITS_WROTE
        else:
            stage["waits"] = WAITS_NEXT
        self.printed = step
        self.keep()
        reply = syncsteps.for_surface(step, self.surface)
        reply["home"] = self.home
        reply.update(self.extra)
        return reply

    def keep(self):
        """Write step.json as it stands. Also called before a stage does something that must survive a
        crash: setting a sitting aside, replacing the folder's files."""
        printed = self.printed if isinstance(self.printed, dict) and self.printed.get("step") in (
            syncsteps.STEP_READ, syncsteps.STEP_WRITE, syncsteps.STEP_WAIT, syncsteps.STEP_SAY,
            syncsteps.STEP_READY) else syncsteps.ready_step()
        waits = self.current().get("waits")
        if waits is None:
            waits = syncstate.WAITS_NOTHING if printed["step"] == syncsteps.STEP_READY else syncstate.WAITS_NEXT
        syncstate.write_step(self.home, printed, surface=self.surface, began=self.began, data=self.ctx,
                             waits_for=waits, now=self.now)

    # --- a load moved into the folder when it was interrupted -----------------------------------

    def finish_apply(self):
        pending = syncstate.apply_pending(self.home)
        if pending is None:
            return
        details = pending.get("details") if isinstance(pending.get("details"), dict) else {}
        if isinstance(details.get(syncjoin.JOIN_DETAIL), dict):
            joined = syncjoin.finish(self.home, now=self.now)
            if joined is not None:
                _record_join(self.home, joined, self.now)
                self.begin(JOB_AFTER_JOIN)
                self.say(joined.get("say"))
                self.joined = True
                return
        out = syncload.finish_pending(self.home, now=self.now)
        if out is not None and out.get("applied") is False and self.ctx is not None:
            load = self.stage_named(STAGE_LOAD)
            if load is not None:
                # What the interrupted load needed is gone: read the record again.
                for name in list(load):
                    if name != "name":
                        del load[name]

    # --- small helpers for the stages ------------------------------------------------------------

    def retry_keys(self):
        return RETRY_KEYS.get(self.surface, True)

    def say(self, text):
        """Keep words for the learner (nothing when there are none); the ready stage says them."""
        if text:
            self.ctx["says"].append(text)


# --- stage: settle ----------------------------------------------------------------------------------------

def _stage_settle(machine, stage, event):
    """When a save's outcome is unknown, print a read of the head (syncsave.check) and then act on
    each outcome as a save stage does; otherwise the stage is done at once."""
    if not stage.get("begun"):
        stage["begun"] = True
        if syncstate.plan_outcome(machine.home) != syncstate.OUTCOME_UNKNOWN:
            return None
        return _save_result(machine, stage, syncsave.check(machine.home))
    return _save_event(machine, stage, event)


# --- stage: save ----------------------------------------------------------------------------------------

def _stage_save(machine, stage, event):
    if not stage.get("begun"):
        stage["begun"] = True
        return _save_result(machine, stage, _plan(machine, stage))
    return _save_event(machine, stage, event)


def _plan(machine, stage, state=None):
    """Plan this stage's save (syncsave.plan). The stray documents the last full listing found are
    passed on: plan adopts those it may."""
    closing = bool(stage.get("closing"))
    found = syncload.read_strays(machine.home)
    strays = found.get("strays") if found else []
    return syncsave.plan(machine.home, state=state, now=machine.now, began=machine.began, closed=closing,
                         force=closing, strays=strays)


def _save_event(machine, stage, event):
    home, now = machine.home, machine.now
    waits = stage.get("waits")
    kind = event[0] if event else None
    # Passed on because syncsave may plan the save again: a closing save must still mark the
    # sitting closed.
    closing = bool(stage.get("closing"))
    if waits == WAITS_WROTE:
        if kind == EVENT_WROTE:
            return _save_result(machine, stage, syncsave.confirm(home, event[1], now=now, call=event[2]))
        if kind == EVENT_REFUSED:
            return _save_result(machine, stage, syncsave.refused(home, event[1], now=now, closed=closing,
                                                                 force=closing))
        if kind == EVENT_LOST:
            return _save_result(machine, stage, syncsave.lost(home, retry_keys=machine.retry_keys()))
        # A plain `sync next` while a write's outcome is unknown: the head decides.
        return _save_result(machine, stage, syncsave.check(home))
    if waits == WAITS_SAVED:
        if kind != EVENT_SAVED:
            return machine.printed
        data, version = _head_read(machine, event[1])
        return _save_result(machine, stage, syncsave.settle(home, data, version, now=now, closed=closing,
                                                            force=closing))
    if waits == WAITS_NEXT:
        if stage.get("after") == "wait":
            stage.pop("after", None)
            return _save_result(machine, stage, _plan(machine, stage))
        return None
    return None


def _head_read(machine, saved):
    """(data, version) of the head a read saved, or (None, None) when it found none."""
    if saved is None:
        return None, None
    link = syncstate.require_link(machine.home)
    read = syncsteps.read_saved(saved, collection=syncids.parts_collection(link["rec"]))
    found = [document for document in read["documents"] if document["id"] == syncids.HEAD_NAME
             and document["path"] in (None, syncids.head_path(link["rec"]))]
    machine.extra.update(_inputs(syncsteps.remove_used([read], link["rec"], keep_inside=[machine.home])))
    if not found:
        return None, None
    document = found[-1]
    if document["version"] is None:
        raise EttaError("E_BAD_FILE",
                        "The saved file %s gives no version for the record's head, and settling a save needs it."
                        % saved,
                        "Make the same read again with the artifact tool, saved to a file, and give that file to "
                        "sync next with --saved. Nothing was changed.")
    return document["data"], document["version"]


def _save_result(machine, stage, result):
    """Carry out a result from syncsave: return its step to print, or end the stage (None), adding the
    stages that must follow."""
    action = result["action"]
    ctx = machine.ctx
    if action in (syncsave.WRITE, syncsave.READ_HEAD):
        return result["step"]
    if action == syncsave.WAIT:
        stage["after"] = "wait"
        return result["step"]
    if action == syncsave.CONFIRMED:
        ctx["saved_ok"] = True
        if result.get("calls", 1) > 1:
            # The head shows that the last call landed, and nothing shows that the others did.
            ctx["check_record"] = True
        _said_after_save(machine, saved=True)
        if result.get("behind"):
            machine.insert_after_current([STAGE_LOAD])
        return None
    if action == syncsave.MOVED:
        # Another device saved first: this save can never land. Load the newer record, then save
        # again. A closing save stays a closing save.
        ctx["moved"] = True
        ctx["saved_ok"] = False
        again = _new_stage(STAGE_SAVE)
        if stage.get("closing"):
            again["closing"] = True
        ctx["stages"][1:1] = [_new_stage(STAGE_LOAD), _new_stage(STAGE_REPLAY), again]
        return None
    if action == syncsave.CANNOT:
        _cannot(machine, result)
        return None
    if action == syncsave.THEN:
        # An earlier save's outcome is unknown: settle it, then plan this save again (once). A
        # half-applied load is not expected here, since every call finishes one first.
        if result["then"] != syncsave.THEN_CHECK or stage.get("then_turns"):
            raise EttaError(syncstate.UNKNOWN_OUTCOME if result["then"] == syncsave.THEN_CHECK
                            else syncstate.LOAD_UNFINISHED, result.get("reason") or "A save cannot be planned yet.",
                            "Run `%s`. Nothing was changed." % result["then"])
        again = _new_stage(stage["name"], then_turns=1)
        if stage.get("closing"):
            again["closing"] = True
        ctx["stages"][1:1] = [_new_stage(STAGE_SETTLE), again]
        return None
    # Nothing to save, or no save waiting for that outcome.
    if syncstate.plan_outcome(machine.home) in (None, syncstate.OUTCOME_CONFIRMED, syncstate.OUTCOME_REFUSED) \
            and not syncstate.scan(machine.home)["unsaved"]:
        ctx["saved_ok"] = True
        _said_after_save(machine, saved=True)
    return None


def _cannot(machine, result):
    """A save that cannot be made from here: say so, and in a chat write the sitting file for the
    learner to download."""
    ctx = machine.ctx
    ctx["saved_ok"] = False
    ctx["cannot"] = {"kind": result.get("kind"), "reason": result.get("reason")}
    _said_after_save(machine, saved=False)
    text = result.get("say") or syncsave.say_cannot(result.get("kind"), machine.surface == syncsteps.SURFACE_CHAT)
    if result.get("sitting_file") or machine.surface == syncsteps.SURFACE_CHAT:
        try:
            written = sitting_file(machine.home, now=machine.now)
        except EttaError as exc:
            ctx["cannot"]["sitting_file_error"] = exc.to_dict()
            written = None
        if written is not None:
            ctx["cannot"]["file"] = written["file"]
            if not result.get("sitting_file"):
                text = syncsave.say_cannot(result.get("kind"), True)
        elif machine.surface == syncsteps.SURFACE_CHAT:
            text = ("Today's work is not saved to your record yet, and I couldn't make a file of it to download: %s"
                    % ctx["cannot"]["sitting_file_error"]["message"])
    machine.say(text)
    # Nothing further can be saved in this job: what is left is to say so and be ready.
    ctx["stages"][1:] = [stage for stage in ctx["stages"][1:] if stage["name"] == STAGE_READY] \
        or [_new_stage(STAGE_READY)]


def _said_after_save(machine, saved):
    """Move the words about replayed work into the job's says, once their save landed (or could not)."""
    ctx = machine.ctx
    pending = ctx.get("replay_says") or []
    if not pending:
        return
    for item in pending:
        if not item.get("say"):
            continue
        if item.get("on_top"):
            machine.say("%s %s" % (_ADDED_ON_TOP if saved else _REPLAY_NOT_SAVED, item["say"]))
        else:
            # A sitting left from an interrupted sitting, or brought back from a sitting file.
            machine.say(item["say"] if saved else "%s %s" % (item["say"], _NOT_SAVED_YET))
    ctx["replay_says"] = []


# --- stage: load ----------------------------------------------------------------------------------------

def _stage_load(machine, stage, event):
    """The load stage. Its "phase" is kept in the stage: none yet (begin the reads), "reading" (take
    each saved file until the reads are done and checked), "checked" (apply them, or set the
    sitting aside first), then "aside" and "replace", each kept in step.json before its work is
    done so that the call after an interrupted one goes on from there."""
    home, now = machine.home, machine.now
    phase = stage.get("phase")
    if phase is None:
        fresh = machine.ctx.get("fresh")
        if fresh is not None and syncstate.read_link(home) is None:
            out = syncload.start(home, slug=fresh["slug"], rec=fresh["rec"], created_at=fresh["created_at"],
                                 whole=True, now=now)
        else:
            out = syncload.start(home, whole=machine.ctx["job"] == JOB_JOIN, now=now)
        stage["phase"] = "reading"
        return out["step"]
    if phase == "reading":
        if event is None or event[0] != EVENT_SAVED:
            current = syncload.current_step(home)
            if current is None:
                if syncload.checked(home) is None:
                    stage.clear()
                    stage["name"] = STAGE_LOAD
                    return _stage_load(machine, stage, None)
                stage["phase"] = "checked"
                return _stage_load(machine, stage, None)
            return current
        out = syncload.take(home, event[1], cursor=event[2], now=now)
        machine.extra.update(_inputs(out))
        if not out.get("done"):
            return out["step"]
        stage["phase"] = "checked"
        phase = "checked"
    if phase == "checked":
        return _loaded(machine, stage)
    # Either of the two phases below is met here only by a call that goes on after an earlier
    # one stopped: the call that sets a sitting aside runs both without coming back here.
    if phase == "aside":
        return _set_aside(machine, stage, resumed=True)
    if phase == "replace":
        return _replace(machine, stage, resumed=True)
    return None


def _loaded(machine, stage):
    home, now = machine.home, machine.now
    checked = syncload.checked(home)
    if checked is None:
        return None             # applied already (an interrupted apply finished first)
    head = checked.get("head")
    if head is not None:
        _note_presence(machine, head)
    status = checked["status"]
    if machine.ctx["job"] == JOB_JOIN:
        return _join_ready(machine, checked)
    if status == syncload.STATUS_UP_TO_DATE:
        syncload.cancel(home)
        return None
    if status == syncload.STATUS_NO_RECORD:
        syncload.cancel(home)
        if machine.ctx.get("fresh") is not None and syncstate.read_link(home) is None:
            raise EttaError(syncpack.DAMAGED,
                            "The record page lists this learner, but their saved record is not in it.",
                            "Nothing was loaded. Check the record page's link with the learner; if the record was "
                            "deleted, start again from an export file (references/sync-moves.md).")
        return None             # a linked folder whose record has no head yet: the save makes the first
    link = None
    fresh = machine.ctx.get("fresh")
    if syncstate.read_link(home) is None:
        learner = dict(checked["head"]["learner"])
        link = syncstate.make_link(fresh["slug"], learner, fresh["label"], now=now)
    if status == syncload.STATUS_READY:
        applied = syncload.apply(home, link=link, now=now)
        if applied.get("applied"):
            machine.say(applied.get("say"))
            return None
        if applied.get("status") == syncload.STATUS_STALE:
            return _reload(machine, stage)
    if link is not None:
        # A folder that is not linked has no work of its own to set aside.
        raise syncpack.wrong_record("the folder %s holds files the shared record does not, so it was not loaded "
                                    "into" % home)
    return _begin_aside(machine, stage, checked)


def _reload(machine, stage):
    """Drop what was read and begin the load stage again."""
    syncload.cancel(machine.home)
    reloads = stage.get("reloads", 0) + 1
    stage.clear()
    stage["name"] = STAGE_LOAD
    stage["reloads"] = reloads
    return _stage_load(machine, stage, None)


def _begin_aside(machine, stage, checked):
    """Both this folder and the record changed the same part: set this sitting aside, so the folder
    can take the record and the sitting be replayed on top of it."""
    home = machine.home
    point = replayaside.find_common_point(home, syncload.record_dir(home), head=checked["head"])
    if point is None:
        syncload.cancel(home)
        link = syncstate.require_link(home)
        machine.say("This folder's unsaved work and your shared record have no history in common, so I couldn't "
                    "add one on top of the other. Nothing was changed in either.")
        machine.ctx["blocked"] = ("sync link --slug %s --record %s" % (shlex.quote(link["slug"]), link["rec"]))
        machine.ctx["stages"][1:] = [_new_stage(STAGE_READY)]
        return None
    stage["phase"] = "aside"
    stage["point"] = point["seq"]
    stage["aside"] = syncstate.new_aside_dir(home, machine.now)
    machine.ctx.setdefault("ours", []).append(os.path.basename(stage["aside"]))
    machine.keep()
    return _set_aside(machine, stage)


def _set_aside(machine, stage, resumed=False):
    """Copy this sitting into the set-aside folder the stage names, then go on to replace the folder's
    files. A copy an earlier call made (`resumed`) is made again from the start: the folder has not
    taken the record yet, so it still holds all of the sitting, and it may hold work done since
    that copy that is not a recorded change yet (a quiz started or submitted, a lesson started)."""
    home, aside = machine.home, stage["aside"]
    if resumed or not _aside_whole(aside):
        if os.path.isdir(aside):
            _remove_inside(home, aside)
        replayaside.set_aside(home, stage["point"], aside, store_home=syncload.record_dir(home), now=machine.now)
    stage["phase"] = "replace"
    machine.keep()
    return _replace(machine, stage)


def _replace(machine, stage, resumed=False):
    """Let the folder take the record (syncload.apply with replace) and put a replay stage next, which
    adds the set-aside sitting back on top.

    A call that goes on after an earlier one stopped here (`resumed`) first finds out how far that
    one came. If the load is gone, or the folder's base is already its head (_took), the folder took
    the record: the set-aside copy is then the only copy of the sitting and must be kept for the
    replay. Otherwise the folder still holds the sitting, and it is set aside again (_set_aside)."""
    home = machine.home
    read = syncload.checked(home)
    if read is None:
        machine.insert_after_current([STAGE_REPLAY])
        return None             # the replace was applied (an interrupted apply finished first)
    if _took(home, read):
        syncload.cancel(home)
        machine.say(syncload.say_of(home, read))    # what the stopped call would have said of the load
        machine.insert_after_current([STAGE_REPLAY])
        return None
    if resumed:
        return _set_aside(machine, stage, resumed=True)
    applied = syncload.apply(home, replace=True, now=machine.now)
    if not applied.get("applied"):
        # The folder saved or loaded since the reads: nothing moved. Read the record again; the
        # copy set aside is not needed (the folder still holds that work).
        _remove_inside(home, stage["aside"])
        return _reload(machine, stage)
    machine.say(applied.get("say"))
    machine.insert_after_current([STAGE_REPLAY])
    return None


def _took(home, read):
    """Whether this folder has already taken the checked load `read`: its base is the very head that
    load read. A save by this folder would have made a head with a plan of its own, so only
    applying this load leaves that base."""
    base = syncstate.read_base(home, damaged_as_missing=True)
    head = read.get("head")
    return base is not None and head is not None and base["head"]["gen"] == head["gen"] \
        and base["head"]["plan"] == head["plan"] and base["version"] == read.get("version")


def _aside_whole(aside):
    try:
        replayaside.read_aside(aside)
    except (EttaError, ValueError, OSError):
        return False
    return True


def _note_presence(machine, head):
    """Ask whether the learner is still on another device only when that device saved within
    PRESENCE_WINDOW_MINUTES and its sitting was not closed."""
    if machine.ctx["job"] not in _ASKS_PRESENCE:
        return
    link = syncstate.read_link(machine.home)
    mine = link["device"] if link else None
    window = timedelta(minutes=C.PRESENCE_WINDOW_MINUTES)
    for item in head.get("open") or []:
        if not isinstance(item, dict) or item.get("device") == mine or item.get("closed"):
            continue
        last = clock.parse_iso(item.get("last_save"))
        if last is not None and timedelta(0) <= machine.now - last <= window:
            machine.ctx["presence"] = {"device": item.get("device"), "label": item.get("label"),
                                       "last_save": item.get("last_save")}
            return


# --- stage: replay ----------------------------------------------------------------------------------------

def _stage_replay(machine, stage, event):
    """Replay every set-aside sitting not yet replayed, oldest first (replay.run is resumable: an
    interrupted call continues where it stopped).

    That a sitting is replayed and what its replay found to say are kept by one write of step.json.
    A call stopped before that write runs the replay again, which finds its work done and gives the
    same account. Written apart, a call stopped between the two would leave the sitting replayed
    with nothing to say of it, and what the replay replaced would be saved without a word."""
    home = machine.home
    for aside in syncstate.aside_dirs(home):
        name = os.path.basename(aside)
        if name in machine.ctx["replayed"]:
            continue
        result = replay.run(home, aside, now=machine.now, cur=machine.cur)
        if not result.get("done"):
            continue
        machine.ctx["replayed"].append(name)
        if result.get("carried") or result.get("not_carried"):
            machine.ctx["replay_says"].append({"say": result.get("say"),
                                               "on_top": name in (machine.ctx.get("ours") or [])})
        machine.keep()
        _count_replay(home)
    return None


def _count_replay(home):
    link = syncstate.read_link(home)
    if link is None:
        return
    count = link.get(REPLAYS_FIELD)
    count = count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else 0
    syncstate.update_link(home, {REPLAYS_FIELD: count + 1})


# --- stage: cleanup ---------------------------------------------------------------------------------------

def _stage_cleanup(machine, stage, event):
    """Remove the set-aside sittings whose replay has been saved (and only those)."""
    ctx = machine.ctx
    if not ctx.get("saved_ok") or syncstate.plan_outcome(machine.home) == syncstate.OUTCOME_UNKNOWN:
        return None
    root = syncstate.aside_root(machine.home)
    for name in list(ctx["replayed"]):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            _remove_inside(machine.home, path)
        ctx["replayed"].remove(name)
        if name in ctx.get("ours", []):
            ctx["ours"].remove(name)
    return None


# --- stage: ready -----------------------------------------------------------------------------------------

def _stage_ready(machine, stage, event):
    """The ready stage, one step a call: first everything there is to say, as one say step (with the
    sitting file, if one was written); then the presence question; then "ready", marked unsaved
    when the save could not be made or the folder could not take the record. After a save that
    took several write calls, "ready" names `sync verify` as the command to run next: only a
    listing of the record shows that every one of those calls reached it."""
    ctx = machine.ctx
    if ctx.get("says"):
        text = " ".join(ctx["says"])
        ctx["says"] = []
        step = syncsteps.say_step(text)
        cannot = ctx.get("cannot") or {}
        if cannot.get("file"):
            step["file"] = cannot["file"]
        return step
    if ctx.get("presence") and not stage.get("asked"):
        stage["asked"] = True
        return syncsteps.say_step(PRESENCE_QUESTION)
    fields = {}
    if ctx.get("cannot"):
        fields["unsaved"] = True
        if ctx["cannot"].get("file"):
            fields["sitting_file"] = ctx["cannot"]["file"]
    if ctx.get("blocked"):
        fields["unsaved"] = True
        fields["next"] = ctx["blocked"]
    elif ctx.get("check_record"):
        fields["next"] = THEN_VERIFY
    return syncsteps.ready_step(**fields)


_HANDLERS = {STAGE_SETTLE: _stage_settle, STAGE_REPLAY: _stage_replay, STAGE_LOAD: _stage_load,
             STAGE_SAVE: _stage_save, STAGE_CLEANUP: _stage_cleanup, STAGE_READY: _stage_ready}


# --- the "sync" field of a command's reply ----------------------------------------------------------------

LATER = "later"


def reply_field(home, recorded=True, state=None, now=None, cur=None):
    """The "sync" field of a command's reply on a linked folder; None on a folder that is not linked.

      recorded True   a command that recorded a change (the notes at the top of etta.py list them):
                      {"step": the write step of the save just planned}. Its outcome goes to
                      `sync next --wrote`, `--refused` or `--lost`.
      recorded False  a step toward a recorded change (quiz new, chart ...): "later"; its files go
                      with the next save.

    While an earlier save's outcome is unknown: {"then": "sync next --check"}; while a load is half
    applied, or (for a recorded change) a set-aside sitting has not been replayed yet: {"then":
    "sync next"}. When there is nothing to save: "later". When the save cannot be made from here:
    {"step": a say step}, in a chat with the sitting file to offer; when something the tutor must
    act on stops it: {"error": {"code", "message", "fix"}}. The command itself has already done
    its work, so an EttaError here never fails it."""
    try:
        if syncstate.read_link(home) is None:
            return None
        if syncstate.apply_pending(home) is not None:
            return {"then": syncsave.THEN_NEXT}
        if syncstate.plan_outcome(home) == syncstate.OUTCOME_UNKNOWN:
            return {"then": syncsave.THEN_CHECK}
        if not recorded:
            return LATER
        now = now or clock.now()
        step = syncstate.read_step(home, damaged_as_missing=True)
        machine = _Machine(os.path.abspath(home), step, None, now, cur)
        if _replay_owed(machine):
            # A job that set a sitting aside was stopped before it added it back. A save begun
            # here would take that job's place and end in "ready" with the sitting still
            # waiting; `sync next` goes on with the job (or begins one that replays), and saves.
            return {"then": syncsave.THEN_NEXT}
        machine.begin(JOB_SAVE)
        save = machine.stage_named(STAGE_SAVE)
        save["begun"] = True
        first = _save_result(machine, save, _plan(machine, save, state=state))
        if first is not None:
            reply = machine.print_step(first)
        else:
            machine.ctx["stages"].pop(0)
            reply = machine.run(None)
        if reply.get("step") == syncsteps.STEP_READY:
            return LATER
        reply.pop("home", None)
        return {"step": reply}
    except EttaError as exc:
        return {"error": exc.to_dict()}


def _replay_owed(machine):
    """Whether a set-aside sitting has not been replayed yet. One that cannot be read whole is passed
    over, so a damaged copy does not hold up every save."""
    replayed = (machine.ctx or {}).get("replayed") or []
    return any(os.path.basename(aside) not in replayed and _aside_whole(aside)
               for aside in syncstate.aside_dirs(machine.home))


def status_brief(home):
    """{"linked", "unsaved", "unknown_outcome"} for `open` and `status`, or None when the folder is not
    linked. A sitting still set aside is work the shared record lacks, so it counts as unsaved even
    when no file of the folder differs."""
    if syncstate.read_link(home) is None:
        return None
    return {"linked": True, "unsaved": bool(syncstate.scan(home)["unsaved"]) or bool(syncstate.aside_dirs(home)),
            "unknown_outcome": syncstate.plan_outcome(home) == syncstate.OUTCOME_UNKNOWN}


# --- the sitting file ------------------------------------------------------------------------------------

def sitting_file(home, now=None):
    """Write exports/etta-sitting-<date>.zip: the work this folder holds that the shared record lacks
    (the events after the base head, the quiz in progress, the learner's files changed since), for
    the learner to download when the record cannot take it. A folder that has no point in common
    with the record gets an export of its whole record instead. Returns {"file" (absolute), "path"
    (relative to the folder), "kind" ("sitting" or "export"), "events", "bytes", "dirty"}."""
    now = now or clock.now()
    home = os.path.abspath(home)
    base = syncstate.read_base(home, damaged_as_missing=True)
    point = replayaside.find_common_point(home, None, head=base["head"]) if base else None
    if point is None:
        out = transfer.export_bundle(home, store.load(home), now)
        rel = out.get("path") or out.get("file")
        absolute = rel if os.path.isabs(rel) else os.path.join(home, *rel.split("/"))
        return {"file": absolute, "path": os.path.relpath(absolute, home).replace(os.sep, "/"), "kind": "export",
                "events": None, "bytes": out.get("bytes"), "dirty": list(out.get("dirty") or [])}
    stamp = (now).strftime("%Y%m%dT%H%M%S")
    aside = os.path.join(syncstate.sync_dir(home), SITTING_DIR_PREFIX + stamp)
    number = 1
    while os.path.lexists(aside) or os.path.lexists(aside + syncstate.PARTIAL_SUFFIX):
        number += 1
        aside = os.path.join(syncstate.sync_dir(home), "%s%s-%d" % (SITTING_DIR_PREFIX, stamp, number))
    try:
        replayaside.set_aside(home, point["seq"], aside, now=now)
        written = replayaside.write_sitting_file(aside, os.path.join(home, transfer.EXPORTS_DIR), now=now)
    finally:
        if os.path.isdir(aside):
            _remove_inside(home, aside)
    rel = os.path.relpath(written["path"], home).replace(os.sep, "/")
    return {"file": written["path"], "path": rel, "kind": "sitting", "events": written["events"],
            "bytes": written["bytes"], "dirty": [rel]}


def _remove_inside(home, path):
    """Remove a folder inside this folder's .etta-sync/, never following a link out of it."""
    sync = os.path.realpath(syncstate.sync_dir(home))
    real = os.path.realpath(path)
    if os.path.islink(path) or real == sync or os.path.commonpath([sync, real]) != sync:
        raise EttaError("E_BAD_PATH", "The sync folder of %s leads outside the Etta folder through a link." % home,
                        "Replace the .etta-sync link with an ordinary folder, or run `sync unlink`. Nothing was "
                        "changed.")
    shutil.rmtree(path, ignore_errors=True)


# --- joining (for `sync link`) ----------------------------------------------------------------------------

def begin_join_load(home, slug, rec, surface=None, now=None):
    """Begin loading the whole shared record `rec` into .etta-sync/incoming/ of the folder `home`, which
    holds its own history and is not linked yet, so that `sync link` can compare the two and join
    them. Returns the first read step; `sync next --saved` follows it as usual, and its last step is
    "ready" carrying "join": the comparison (syncjoin.compare's reply). None of the folder's own
    files is changed. A record of another learner is refused at once (E_SYNC_WRONG_RECORD)."""
    now = now or clock.now()
    home = os.path.abspath(home)
    if not store.is_home(home):
        raise EttaError("E_NO_HOME", "There is no Etta home at %s to join to the shared record." % home,
                        "Join the learner's Etta folder (the one `open` finds). Nothing was changed.")
    if syncstate.read_link(home) is not None:
        raise _usage("this folder is already linked to a shared record")
    created_at = store.load(home).get("created_at")
    if not isinstance(created_at, str) or syncids.record_id(created_at) != rec:
        raise syncpack.wrong_record("this folder's learner started on %s, and record %s belongs to another learner"
                                    % (created_at, rec))
    machine = _Machine(home, None, surface, now, None)
    machine.began = clock.iso(now)
    machine.begin(JOB_JOIN, fresh={"slug": slug, "rec": rec, "created_at": created_at, "name": None,
                                   "label": LABELS[machine.surface]})
    load = machine.stage_named(STAGE_LOAD)
    out = syncload.start(home, slug=slug, rec=rec, created_at=created_at, whole=True, now=now)
    load["phase"] = "reading"
    return machine.print_step(out["step"])


def join_details(home, label=None, now=None):
    """What `sync link` passes as syncjoin.join(..., details=..., keep_marker=True) once the whole load
    begun by begin_join_load is ready: {"sync": {"link", "head", "version"}}, the link.json to write
    and the record's head and version (both None when the page holds no saved record for this
    learner yet). complete_join reads it back."""
    home = os.path.abspath(home)
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    ctx = step.get("data")
    if not _is_ctx(ctx) or ctx.get("job") != JOB_JOIN or not isinstance(ctx.get("fresh"), dict):
        raise ValueError("no whole load for a join has been read into %s" % home)
    fresh = ctx["fresh"]
    checked = syncload.checked(home)
    head = checked.get("head") if checked else None
    version = checked.get("version") if checked and head is not None else None
    if head is not None:
        learner = dict(head["learner"])
    else:
        state = store.load(home)
        learner = {"created_at": fresh["created_at"], "name": (state.get("learner") or {}).get("name") or ""}
    link = syncstate.make_link(fresh["slug"], learner, label or fresh["label"], now=now)
    return {JOIN_SYNC_DETAIL: {"link": link, "head": head, "version": version}}


def _join_ready(machine, checked):
    if checked["status"] == syncload.STATUS_NO_RECORD:
        comparison = {"case": None, "say": "The record page holds no saved record for this learner yet.",
                      "ask": False}
    else:
        comparison = syncjoin.compare(machine.home, incoming=syncload.record_dir(machine.home),
                                      head=checked["head"], now=machine.now)
    machine.ctx["stages"][1:] = [_new_stage(STAGE_READY)]
    machine.ctx["join"] = {"head": checked.get("head"), "version": checked.get("version")}
    machine.extra["join"] = comparison
    return None


def complete_join(home, joined, now=None, surface=None, cur=None):
    """Finish a join `sync link` made with syncjoin.join (details from join_details, keep_marker=True):
    link the folder, take the record's head as its base, then replay the set-aside sitting, save
    what the folder holds that the record lacks, and end with "ready". `joined` is join()'s reply.
    Returns the first step to print."""
    now = now or clock.now()
    home = os.path.abspath(home)
    _record_join(home, joined, now)
    step = syncstate.read_step(home, damaged_as_missing=True)
    machine = _Machine(home, step, surface, now, cur)
    machine.begin(JOB_AFTER_JOIN)
    if joined.get("say"):
        machine.say(joined["say"])
    return machine.run(None)


def _record_join(home, joined, now):
    """Record a join that was made: write the link when the folder has none; when the other record was
    the shared record (its details carry a head), take that head as this folder's base and its
    files as the index; only then end the apply and clear incoming/."""
    details = joined.get("details") if isinstance(joined.get("details"), dict) else {}
    info = details.get(JOIN_SYNC_DETAIL) if isinstance(details.get(JOIN_SYNC_DETAIL), dict) else {}
    link = info.get("link")
    if syncstate.read_link(home) is None:
        if not isinstance(link, dict):
            raise ValueError("a join that links a folder keeps the link to write in its details")
        syncstate.write_link(home, link)
    if info.get("head") is not None:
        syncstate.write_base(home, info["head"], info["version"], syncstate.HOW_LOADED, now=now)
        syncstate.update_index(home, _record_files(home), whole=True)
    if syncstate.apply_pending(home) is not None:
        syncstate.end_apply(home)
    syncstate.clear_incoming(home)


def _record_files(home):
    """{key: [{"path", "size", "mtime_ns", "sha256"}]} of the record loaded into incoming/: from the
    checked load when there is one, else worked out from the files."""
    checked = syncload.checked(home)
    if checked is not None and isinstance(checked.get("records"), dict):
        return dict((key, [dict(item) for item in files]) for key, files in checked["records"].items()
                    if partkeys.is_key(key) and key != partkeys.LOOSE)
    folder = syncload.record_dir(home)
    if not os.path.isdir(folder):
        return {}
    out = {}
    for key, entries in partkeys.carried_files(folder)["parts"].items():
        out[key] = [{"path": entry["path"], "size": entry["size"], "mtime_ns": str(entry["mtime_ns"]),
                     "sha256": syncpack.sha256_hex(_read_bytes(folder, entry["path"]))} for entry in entries]
    return out


def _read_bytes(folder, rel):
    with open(os.path.join(folder, *rel.split("/")), "rb") as handle:
        return handle.read()
