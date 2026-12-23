"""The sync commands other than `sync next`, and the moves between the ways of keeping a record
(docs/design/SYNC.md, sections 1.3, 1.4, 2.4, 2.6, 2.7, 5.4, 6.2, 7.4 and 8.2).

    sync status                      what the tutor needs to know about this folder and its record
    sync page --name-file F          the record's page, with its title, description and rules
    sync link --slug S --new         link this folder to a new record in the page (move 1)
    sync link --slug S --record R [--choose C]
                                     join this folder to the learner's record (moves 2 and 7)
    sync link --slug S --record R --home <an empty folder>
                                     a whole copy of the record on this computer (move 3)
    sync unlink [--keep folder|shared]
                                     save first if possible, then stop keeping the two in step
                                     (moves 4, 5 and 6)
    sync sitting-file                the work the record lacks, as a file to download (8.2)
    sync adopt --file F [--choose C] [--same-learner]
                                     bring a sitting file or an export back onto the record (7.4)
    sync verify                      check every part of the record and its directory entry, list
                                     stray documents, and repair a damaged part this folder holds
                                     intact or a directory entry that is missing

Like `sync next`, nothing here calls the store: a command that needs the store prints a step
(a read or a write) for the tutor to make, and the step's "then" says which command takes its
outcome. `sync link` and `sync adopt` go on through `sync next`; `sync verify` reads through
its own `sync verify --saved <the file the read saved>` and, when it repairs a part, hands its
write to `sync next --wrote`. The write of a missing directory entry belongs to no save: it is
followed by `sync verify` again, which reads the entry instead of taking a report. Nothing here writes outside the learner's folder (its
.etta-sync/, and exports/ for the copies kept before a move), and nothing is ever deleted from
the store: `sync unlink` removes only this folder's .etta-sync/.

Folder-only use is never touched: these commands run only when the tutor runs a sync command,
and a folder that is not linked is read, never written, by `sync status`.

For the reviewer
----------------
What this module owns: the seven commands listed above, from the checked command line to the
reply; .etta-sync/verify.json; the page `sync page` writes; and the words these commands give
the tutor to relay. The work itself belongs to the modules it calls: sync.py (the steps of
`sync next`), syncjoin.py (comparing and joining), syncload.py and syncsave.py.

What it must never do: call the store; write outside the learner's folder; delete anything
from the store; write to a folder that is not linked when asked only for its status; join two
records without comparing them first; take .etta-sync/ away while a set-aside sitting in it is
the only copy of some work.

Invariants to hold it to:
  - a wrong command line is refused before the folder is written (each usage error says that
    nothing was changed, and that must stay true);
  - a command that needs the store returns a step, and the step says which command takes its
    outcome;
  - `sync link --record` and `sync adopt` join only after a comparison, and where the
    comparison asks, only with the learner's choice; another learner's record is refused first,
    and a sitting file that may be another learner's is taken only with `--same-learner`, which
    this module never sets itself;
  - `sync unlink` removes .etta-sync/ only when every set-aside sitting is a sitting file in
    exports/ or has been moved there whole (_keep_set_aside), on a folder that is not linked
    as much as on a linked one; otherwise it stops with nothing removed and a linked folder
    still linked. Sittings it cannot list count as sittings it could not keep;
  - `sync unlink --keep shared` says the shared record holds everything, and that the folder
    may be deleted, only when the last `sync verify` vouches for the head the folder is based
    on (_record_checked), directory entry included, and no file is kept in the folder only; it
    never infers that from this folder's own bookkeeping;
  - `sync verify` repairs a part only from a folder whose base is the head just checked, with
    nothing unsaved and nothing waiting (_repair), and never assumes a document's version;
  - `sync verify` says every part passed only when every part was checked and passed, and adds
    what the history lacks when its numbering stops short of the head or skips a change;
  - `sync verify` never says the record passed while the learner's directory entry is missing,
    and never takes the entry's write as made: the next check reads it.

The best order to read it in: the names and small helpers; status with store_use and
_warnings; page; link, then its three moves (_link_new, _link_record, _copy_here) and
_join_again; unlink, then _clear_without_a_link, _unlink_now, _record_checked, _keep_set_aside,
_keep_asides and _put_back; sitting_file; adopt; verify, then _entry_read, _check_record,
_finish_verify, _entry_write and _repair.

Several helpers of `sync link` take the same long list of values (the slug, the record, the
choice, the surface, the page's link, the time and the curriculum). They are the command's own
options, passed on unchanged, and tests call these functions by these names and parameters.
"""

import json
import os
import zipfile

from . import clock, partkeys, replayaside, store, sync, syncids, syncjoin, syncload, syncpack, syncsave
from . import syncstate, syncsteps, transfer
from . import constants as C
from .errors import EttaError

# --- names ------------------------------------------------------------------------------------

PAGE_TITLE = "Etta learner record"
PAGE_SERVED_AS = "index.html"
# The rules declared with the page (section 2.1): only the owner reads or writes the record.
DECLARE = {"db": {"rules": [{"path": syncids.STORE_ROOT, "read": "owner", "write": "owner"}]}}
NAME_MAX_CHARS = 80             # a learner's name longer than this is cut in the page's description

KEEP_FOLDER = "folder"          # `sync unlink --keep folder`: the folder goes on alone (moves 4 and 5)
KEEP_SHARED = "shared"          # `sync unlink --keep shared`: the shared record goes on alone (move 6)
KEEPS = (KEEP_FOLDER, KEEP_SHARED)
UNLINK_ASKED = "unlink_requested_at"    # link.json: `sync unlink` began by saving; the next call unlinks

VERIFY_FILE = "verify.json"     # .etta-sync/verify.json: a verify in progress, and the last one's result
VERIFY_PATH = syncids.SYNC_DIR + "/" + VERIFY_FILE
KIND_VERIFY = "sync-verify"
VERIFY_FORMAT = 1
PHASE_LISTING = "listing"       # the full listing, a page at a time
PHASE_GETS = "gets"             # documents too large for a listing, each read on its own
PHASE_RECHECK = "recheck"       # the head read once more, to tell damage from a save that landed meanwhile
PHASE_ENTRY = "entry"           # the learner's directory entry, read on its own once the listing is in
PHASE_DONE = "done"

THEN_VERIFY_SAVED = "sync verify --saved <the file the read saved>"
IF_VERIFY_MORE = "sync verify --saved <the file the read saved> --cursor <the nextCursor the reply gives>"
IF_VERIFY_NOTHING = "sync verify --saved none"
THEN_VERIFY_AGAIN = "sync verify"       # after the write of a directory entry: only a new check shows it is there
ENTRY_REPAIR_FILE = "entry-repair.json"     # .etta-sync/out/: the directory entry a check writes when it is missing

KIND_SITTING = "sitting"
KIND_EXPORT = "export"

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")

# What the last saved item was, by the kind of its event (for `sync unlink`'s words).
_SAVED_ITEM = {"quiz_record": "the quiz recorded", "testout_failed": "the test-out recorded",
               "quiz_amend": "the quiz corrected", "lesson_done": "the lesson finished", "note": "the note written",
               "setting": "the settings changed", "project_record": "the project reviewed",
               "placement": "the placement finished", "placement_skip": "the placement skipped"}


# --- small helpers ------------------------------------------------------------------------------

def _usage(message, fix=None):
    """The error for a wrong command line. The default fix points to the two files that list
    the sync commands: the moves (`sync link`, `sync unlink`) and the others."""
    return EttaError("E_USAGE", "Wrong command line: %s." % message,
                     fix or "See the sync commands in references/sync-moves.md and references/sync-problems.md. "
                            "Nothing was changed.")


def _etta_home(home, what="This sync command"):
    """The absolute path of an Etta home, or E_NO_HOME."""
    if not isinstance(home, str) or not home:
        raise EttaError("E_NO_HOME", "%s needs --home, the learner's Etta folder or working copy." % what,
                        "Give --home, as references/sync.md says. Nothing was changed.")
    home = os.path.abspath(home)
    if not os.path.isdir(home) or not store.is_home(home):
        raise EttaError("E_NO_HOME", "There is no Etta record at %s." % home,
                        "Give the learner's Etta folder (the one `open` finds) as --home. Nothing was changed.")
    return home


def _linked_home(home, what):
    """(the absolute path of an Etta home, its link.json). A missing home or a folder that is
    not linked is an error."""
    home = _etta_home(home, what)
    return home, syncstate.require_link(home)


def _only_sync_state(folder):
    """Whether a folder is missing, empty, or holds nothing but .etta-sync/ (a copy whose load
    stopped before any file was moved in)."""
    try:
        # (The lock a command holds in the folder while it runs is not a file of the learner's.)
        return all(name in (syncids.SYNC_DIR, store.LOCK_FILE) for name in os.listdir(folder))
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _check_slug(slug):
    """The slug as given; one that is not text without spaces is a wrong command line."""
    if not isinstance(slug, str) or not slug.strip() or any(ch.isspace() for ch in slug):
        raise _usage("--slug needs the record page's slug")
    return slug


def _check_surface(surface, home=None):
    """The surface as given; with none given, the one the folder's sitting was started on
    (step.json remembers it, as `sync next` does), or Claude Code's. An unknown one is a wrong
    command line.

    A step is printed in one form only (syncsteps.for_surface), so a command named in a chat
    with no --surface must not fall back to Claude Code's form: the chat has no such tool."""
    if surface is not None and surface not in syncsteps.SURFACES:
        raise _usage("--surface is code (Claude Code) or chat (a claude.ai chat), not %r" % (surface,))
    if surface is None and home is not None:
        surface = (syncstate.read_step(home, damaged_as_missing=True) or {}).get("surface")
    return surface or syncsteps.SURFACE_CODE


def _settings(state):
    """The learner's settings from a state, or {} when it holds none."""
    settings = state.get("settings") if isinstance(state, dict) else None
    return settings if isinstance(settings, dict) else {}


def _day_words(day, this_year):
    """A date in words: "December 12", with the year when it is not this year."""
    text = "%s %d" % (_MONTHS[day.month - 1], day.day)
    return text if day.year == this_year else "%s, %d" % (text, day.year)


def _shell_word(text):
    """A value as one word of a printed command line."""
    if text and all(ch.isalnum() or ch in "-_./:" for ch in text):
        return text
    return "'%s'" % text.replace("'", "'\"'\"'")


def _free_name(home, stem):
    """exports/<stem>.zip, or the next free of <stem>-2.zip, -3 and so on: an earlier copy is
    never replaced."""
    number = 1
    while True:
        name = "%s%s.zip" % (stem, "" if number == 1 else "-%d" % number)
        rel = "%s/%s" % (transfer.EXPORTS_DIR, name)
        if not os.path.lexists(os.path.join(home, transfer.EXPORTS_DIR, name)):
            return rel
        number += 1


def _holds_study(home):
    """Whether the folder's history holds anything but its own start."""
    for path in store.history_paths(home):
        for event in store.events_in(path):
            if event.get("type") != "init":
                return True
    return False


def _events_after(home, seq):
    """The folder's history events after sequence number `seq`, in order."""
    found = []
    for path in store.history_paths(home):
        found.extend(event for event in store.events_in(path)
                     if isinstance(event.get("seq"), int) and event["seq"] > seq)
    return sorted(found, key=lambda event: event["seq"])


def _last_saved_item(home, seq, settings, this_year):
    """The last piece of work at or before sequence number `seq`, in words ("the note written on
    January 4"), or None when there is none."""
    last = None
    for path in store.history_paths(home):
        for event in store.events_in(path):
            if not isinstance(event.get("seq"), int) or event["seq"] > seq:
                continue
            if event.get("type") in ("init", "import", "quiz_new", "quiz_submit", "lesson_start"):
                continue
            if last is None or event["seq"] > last["seq"]:
                last = event
    if last is None:
        return None
    what = _SAVED_ITEM.get(last.get("type"), "the last change saved")
    when = clock.parse_iso(last.get("at"))
    if when is None:
        return what
    return "%s on %s" % (what, _day_words(clock.today(settings, when), this_year))


# --- sync status (section 5.4) -------------------------------------------------------------------

def status(home, now=None):
    """`sync status`: what the tutor needs to know about this folder's shared record. Nothing of
    the learner's record is written. On a linked folder, link.json alone remembers which files
    kept on this device only have now been reported, so that the tutor tells the learner about
    each one once (section 2.2); an unlinked folder is not written at all.

    Not linked: {"linked": False, "last_whole_export"}, and, only when .etta-sync/ still holds
    something of a link that is gone, what _left_without_a_link adds. Linked: {"linked": True,
      "page": {"title", "slug", "link"} (the link when `sync link` was given it),
      "record": {"id", "learner", "learner_started"},
      "device": {"id", "label", "linked_at"},
      "base": {"generation", "version", "how", "at", "saved_at", "seq"} of the head this folder
              last loaded or saved, or None before its first load or save,
      "unsaved", "unsaved_parts": [{"key", "what"}]: work the record lacks,
      "unknown_outcome": a save that may or may not have landed (`sync next --check` settles it),
      "save_in_progress": syncsave.pending's account of the save in out/, or None,
      "load_unfinished": a load being moved into the folder was interrupted,
      "sittings_waiting": set-aside sittings not yet replayed,
      "not_held": [{"key", "what"}]: parts that failed their check when loaded,
      "held_back": [{"key", "what"}]: those of them this device has since recorded work in. No
              save carries that work, so it counts as unsaved and has a warning of its own,
      "kept_shared": [{"key", "what", "paths"}]: weeks of quiz records that saves leave as the
              shared record holds them, because the quiz records at "paths" in this folder can
              no longer be read (syncsave.kept_shared). They stay in "unsaved_parts",
      "kept_here": files kept on this device only (for their size: {"path", "size", "reason"};
              for a name that cannot be carried: {"path", "reason"}), and "kept_here_not_told":
              those the learner has not been told about yet,
      "store_use": {"documents", "bytes", "documents_limit", "bytes_limit", "measured", "counts"},
      "head_bytes", "replays", "last_whole_export",
      "whole_export_offer_due": whether to offer the learner a download of the whole record at
              this sitting (whole_export_offer_due),
      "warnings": [sentences]}
    """
    now = now or clock.now()
    home = _etta_home(home, "sync status")
    state = store.load(home)
    out = {"linked": False, "home": home, "last_whole_export": last_whole_export(home, now, state)}
    link = syncstate.read_link(home)
    if link is None:
        out.update(_left_without_a_link(home))
        return out
    out["whole_export_offer_due"] = whole_export_offer_due(out["last_whole_export"], state, now)
    base = syncstate.read_base(home, damaged_as_missing=True)
    found = syncstate.scan(home, base=base)
    head = base["head"] if base else None
    outcome = syncstate.plan_outcome(home, base=base)
    pending = syncsave.pending(home) if outcome not in (None, syncstate.OUTCOME_CONFIRMED) else None
    # Kept back for its size, or left because its name cannot be carried: either way the file
    # stays on this device only, and the learner is told once.
    kept_here = found["left_out"] + found["name_left"]
    out.update({
        "linked": True,
        "page": {"title": PAGE_TITLE, "slug": link["slug"], "link": link.get(PAGE_LINK_FIELD)},
        "record": {"id": link["rec"], "learner": link["learner"]["name"],
                   "learner_started": link["learner"]["created_at"]},
        "device": {"id": link["device"], "label": link["label"], "linked_at": link["linked_at"]},
        "base": None if head is None else {"generation": head["gen"], "version": base["version"],
                                           "how": base["how"], "at": base["at"], "saved_at": head["saved_at"],
                                           "seq": head["seq"]},
        "unsaved": bool(found["unsaved"]) or head is None or bool(found["held_back"]),
        "unsaved_parts": [{"key": key, "what": syncpack.describe_key(key)}
                          for key in sorted(set(found["changed"]) | set(found["gone"]) | set(found["held_back"]))],
        "unknown_outcome": outcome == syncstate.OUTCOME_UNKNOWN,
        "save_in_progress": pending,
        "load_unfinished": syncstate.apply_pending(home) is not None,
        "sittings_waiting": len(syncstate.aside_dirs(home)),
        "not_held": [{"key": key, "what": syncpack.describe_key(key)} for key in found["not_held"]],
        "held_back": [{"key": key, "what": syncpack.describe_key(key)} for key in found["held_back"]],
        "kept_shared": [{"key": key, "what": syncpack.describe_key(key), "paths": paths}
                        for key, paths in sorted(syncsave.kept_shared(home, found, base).items())],
        "kept_here": kept_here,
        "kept_here_not_told": syncstate.left_out_to_tell(home, kept_here, mark=True),
        "store_use": store_use(home, base),
        "head_bytes": syncpack.document_size(head) if head is not None else None,
        "replays": link.get(sync.REPLAYS_FIELD) or 0,
    })
    out["warnings"] = _warnings(out)
    return out


PAGE_LINK_FIELD = "page_link"   # link.json: the record page's link, when `sync link` was given it
# The warning for a load half moved into the folder, linked or not: `sync next` finishes either.
_WARN_LOAD_UNFINISHED = "Moving a loaded copy of the record into this folder was interrupted: run `sync next`."


def _left_without_a_link(home):
    """What `sync status` adds for a folder that is not linked but whose .etta-sync/ still holds
    work: {} for an ordinary folder, which is all a folder that was never linked gets. Otherwise
    "sittings_waiting" (set-aside sittings, which may be the only copy of that work),
    "load_unfinished" (a join or a copy of the shared record stopped while its files were being
    moved in) and "warnings", sentences for the tutor. Reads only."""
    waiting = len(syncstate.aside_dirs(home))
    half_loaded = _load_marker_present(home)
    if not waiting and not half_loaded:
        return {}
    warnings = []
    if half_loaded:
        warnings.append(_WARN_LOAD_UNFINISHED)
    if waiting:
        warnings.append("This folder is not linked, but its .etta-sync/ still holds work set aside for a shared "
                        "record (%s) that may be nowhere else. Do not delete .etta-sync/ by hand: `sync unlink` "
                        "puts that work in exports/ before it removes anything."
                        % ("1 sitting" if waiting == 1 else "%d sittings" % waiting))
    return {"sittings_waiting": waiting, "load_unfinished": half_loaded, "warnings": warnings}


def _load_marker_present(home):
    """Whether .etta-sync/apply.json is there: a load was being moved into this folder and was not
    finished. Only looks for the file, so that it can be asked of a folder that is not linked
    without reading (or refusing) a marker another version of Etta wrote."""
    return os.path.lexists(os.path.join(syncstate.sync_dir(home), syncstate.APPLY_FILE))


def store_use(home, base):
    """How much of the artifact's store this learner's record takes: measured by the last
    `sync verify` of the same head, or else worked out from the head (its slots, its free slots,
    the head itself and the directory entry). Other learners kept in the same page are not
    counted, so the page as a whole may hold more."""
    out = {"documents": 0, "bytes": 0, "documents_limit": C.STORE_MAX_DOCUMENTS, "bytes_limit": C.STORE_MAX_BYTES,
           "measured": False, "counts": "this learner's record only; other learners kept in the same page are "
                                       "not counted"}
    if base is None:
        return out
    head = base["head"]
    verified = _read_verify(home)
    usage = (verified or {}).get("usage")
    if isinstance(usage, dict) and usage.get("head_plan") == head["plan"] \
            and usage.get("head_version") == base["version"]:
        out.update(documents=usage["documents"], bytes=usage["bytes"], measured=True,
                   measured_at=usage.get("checked_at"))
        return out
    named = syncpack.named_slots(head)
    free = len(head.get("free", []))
    average = head["stored_bytes"] // len(named) if named else 0
    entry = syncpack.document_size(syncpack.entry_document(head["rec"], head["learner"]))
    out["documents"] = 2 + len(named) + free
    out["bytes"] = head["stored_bytes"] + syncpack.document_size(head) + entry + free * average
    return out


def _warnings(report):
    """The warnings of sections 2.4 and 2.7, as sentences for the tutor."""
    warnings = []
    use = report["store_use"]
    if use["bytes"] >= C.STORE_WARN_BYTES:
        warnings.append("The shared record takes about %.1f MB of the %d MB the record page can hold. When it is "
                        "full, saves stop reaching it; keep an export of the whole record, and plan to move older "
                        "years out." % (use["bytes"] / 1000000.0, C.STORE_MAX_BYTES // 1000000))
    if use["documents"] >= C.STORE_WARN_DOCUMENTS:
        warnings.append("The shared record takes %d of the %d documents the record page can hold. When it is "
                        "full, saves stop reaching it; keep an export of the whole record."
                        % (use["documents"], C.STORE_MAX_DOCUMENTS))
    if report["head_bytes"] is not None and report["head_bytes"] >= C.HEAD_WARN_BYTES:
        warnings.append("The record's head, the document that names every part, has grown to %d KB, past the %d KB "
                        "at which Etta should move older weeks into an index part. Saves still work; this needs a "
                        "newer Etta." % (report["head_bytes"] // 1000, C.HEAD_WARN_BYTES // 1000))
    if report["unknown_outcome"]:
        warnings.append("Nobody knows yet whether the last save reached the shared record: run `sync next --check`.")
    if report["load_unfinished"]:
        warnings.append(_WARN_LOAD_UNFINISHED)
    if report["not_held"]:
        warnings.append("This folder does not hold %s, which failed its check when the record was loaded. A "
                        "computer folder that still holds it can repair the shared record: there, run `sync next`, "
                        "then `sync verify`." % _and([item["what"] for item in report["not_held"]]))
    if report["held_back"]:
        warnings.append("Work this device recorded in %s is in this folder only: that part failed its check when "
                        "the record was loaded, and no save from here carries it."
                        % _and([item["what"] for item in report["held_back"]]))
    for item in report["kept_shared"]:
        one = len(item["paths"]) == 1
        warnings.append("%s in this folder cannot be read, so saves leave %s as the shared record holds them: the "
                        "copy there is kept, and nothing this device changed in that part is saved until the %s "
                        "repaired or removed. `doctor` says how to repair %s."
                        % (_and(item["paths"]), item["what"], "file is" if one else "files are",
                           "it" if one else "them"))
    if report["sittings_waiting"]:
        warnings.append("Work set aside on this device (%s) is waiting to be added back to the shared record: run "
                        "`sync next`." % ("1 sitting" if report["sittings_waiting"] == 1
                                          else "%d sittings" % report["sittings_waiting"]))
    return warnings


def _and(items):
    """A list in words: "", "a", "a and b", "a, b and c"."""
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return "%s and %s" % (", ".join(items[:-1]), items[-1])


def last_whole_export(home, now=None, state=None):
    """The newest export of the whole record in this folder's exports/ (section 8.3: the monthly
    offer of a copy outside Claude), or None. {"path", "exported_at", "date", "days_ago",
    "offer_due"}: "offer_due" says whether WHOLE_EXPORT_OFFER_DAYS (about a month) have passed
    since it was made. An export that is not complete,
    or cannot be read, does not count."""
    now = now or clock.now()
    folder = os.path.join(home, transfer.EXPORTS_DIR)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        names = []
    prefix, suffix = transfer.EXPORT_NAME.split("%s")
    best = None
    for name in names:
        if not (name.startswith(prefix) and name.endswith(suffix)):
            continue
        manifest = _export_manifest(os.path.join(folder, name))
        if manifest is None or manifest.get("complete") is False:
            continue
        when = clock.parse_iso(manifest.get("exported_at"))
        if when is None:
            continue
        if best is None or when > best[0]:
            best = (when, name)
    if best is None:
        return None
    settings = _settings(state if state is not None else store.load(home))
    day = clock.today(settings, best[0])
    days = (clock.today(settings, now) - day).days
    every = C.WHOLE_EXPORT_OFFER_DAYS
    return {"path": "%s/%s" % (transfer.EXPORTS_DIR, best[1]), "exported_at": clock.iso(best[0]),
            "date": day.isoformat(), "days_ago": days, "offer_due": None if every is None else days >= every}


def whole_export_offer_due(last_export, state, now):
    """Whether the monthly offer of a copy outside Claude (section 8.3) is due at this sitting.

    `last_export` is last_whole_export's answer for this folder. A folder that holds a complete
    export answers by its age, as "offer_due" there says. Most folders hold none: exports/ is
    never carried, so a chat that has just loaded the record knows of no export, whenever the
    last one was made. The answer then comes from the record itself, which every device holds:
    the offer is due when a mark of WHOLE_EXPORT_OFFER_DAYS, counted from the day the record
    began, has passed since the learner's last study day before today (the streak's
    last_active, or its previous_active once today has been studied, so the answer holds for
    the whole day). A learner who studies every few days is then asked on one day in each such
    period, and never on the first study day. The record does not say whether a copy was taken,
    so an offer may follow an export made on another device. None when no period is set."""
    every = C.WHOLE_EXPORT_OFFER_DAYS
    if every is None:
        return None
    if last_export is not None:
        return bool(last_export["offer_due"])
    settings = _settings(state)
    began = clock.parse_iso(state.get("created_at"))
    streak = state.get("streak") if isinstance(state.get("streak"), dict) else {}
    today = clock.today(settings, now)
    last = clock.parse_date(streak.get("last_active"))
    if last is not None and last >= today:
        last = clock.parse_date(streak.get("previous_active"))
    if began is None or last is None:
        return False
    first = clock.today(settings, began)
    return (today - first).days // every > (last - first).days // every


def _export_manifest(path):
    """The export zip's own list of contents (its first member), or None."""
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if not names or names[0] != transfer.MANIFEST_NAME:
                return None
            info = archive.getinfo(names[0])
            if info.file_size > 64 * 1024 * 1024:
                return None
            value = json.loads(archive.read(names[0]).decode("utf-8"))
    except (KeyError,) + transfer.ZIP_READ_ERRORS:
        return None
    return value if isinstance(value, dict) else None


# --- sync page (section 6.2) -----------------------------------------------------------------------

_PAGE_SENTENCE = ("This private page keeps an Etta learner record for its owner; open Etta in a Claude chat or in "
                  "Claude Code to study with it.")


def page(home, name_file=None, name=None):
    """`sync page --name-file F`: write the record page into .etta-sync/out/record-page.html and say
    how to publish it. The page is one sentence of static HTML: it runs no script and reads no
    data, so publishing it shows nothing of the learner. The learner's name (from the file, read
    as `note` reads its text, or given as `name`) goes only into the description, which only the
    owner sees in their list of pages.

    Returns {"file" (absolute), "serve_as" ("index.html"), "title", "description", "declare"
    (the database rules to declare with it), "say" (the two sentences for the learner once it is
    published, with "<the page's link>" for the tutor to fill), "then"}."""
    home = _etta_home(home, "sync page")
    if name is None and name_file is not None:
        name = _read_name(name_file)
    if name is None:
        name = (store.load(home).get("learner") or {}).get("name")
    name = " ".join(str(name or "").split())[:NAME_MAX_CHARS]
    description = ("A private page that keeps %s Etta learner record, so the Etta tutor can use it on any device "
                   "where Claude can open the page's data. Only the owner can open it. Deleting this page deletes "
                   "the shared record." % ("%s's" % name if name else "an"))
    html = ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            "<title>%s</title>\n</head>\n<body>\n<p>%s</p>\n</body>\n</html>\n" % (PAGE_TITLE, _PAGE_SENTENCE))
    path = syncstate.write_out_file(home, syncids.RECORD_PAGE_FILE, html)
    say = ("Your Etta record now lives in a private page in your Claude account called '%s', which nobody else "
           "can open; deleting that page deletes the shared record. Here is its link, which is worth keeping "
           "(for example in this Project's instructions): <the page's link>." % PAGE_TITLE)
    return {"file": path, "serve_as": PAGE_SERVED_AS, "title": PAGE_TITLE, "description": description,
            "declare": DECLARE, "say": say,
            "then": "sync link --slug <the page's slug> --new"}


def _read_name(path):
    """The learner's name from a file: a JSON string, a JSON object holding it under "name",
    "text" or "value", or the file's text."""
    try:
        with open(path, "rb") as handle:
            text = handle.read(64 * 1024).decode("utf-8", errors="replace")
    except OSError as exc:
        raise EttaError("E_BAD_FILE", "Cannot read the name file %s: %s." % (path, exc.strerror or exc),
                        "Write the learner's name into a file and give its path with --name-file. Nothing was "
                        "changed.")
    try:
        data = json.loads(text)
    except ValueError:
        return text.strip()
    if isinstance(data, dict):
        for key in ("name", "text", "value"):
            if key in data:
                data = data[key]
                break
    if isinstance(data, (dict, list)):
        raise EttaError("E_BAD_FILE", "%s does not hold a single piece of text." % path,
                        'Write {"name": "..."} or just the name itself. Nothing was changed.')
    return "" if data is None else str(data).strip()


# --- sync link (sections 1.3 and 1.4) ----------------------------------------------------------------

_MOVE_ONE_SAY = ("Your record is now also kept in a private page in your Claude account called '%s'. Only you can "
                 "open it. To use Etta on your phone, start a chat there and give it this link: <the page's link>. "
                 "This folder stays your copy on this computer and is kept in step after every change. Deleting "
                 "that page deletes the shared copy, not this folder." % PAGE_TITLE)
_NEW_IN_CHAT_SAY = ("Your Etta record now lives in a private page in your Claude account called '%s', which nobody "
                    "else can open; deleting that page deletes the record. Its link is <the page's link>: keep it, "
                    "so a new chat can find your record." % PAGE_TITLE)
_MOVE_THREE_SAY = "Your whole record is now in %s on this computer as well, and work here is saved to both."


def link(home, slug, new=False, record=None, choose=None, surface=None, page_link=None, now=None, cur=None):
    """`sync link`: link this folder to the learner's shared record. Returns the first step to
    carry out (as `sync next` prints steps), with "home" and, where the move has words for the
    learner once the steps reach "ready", "when_ready".

      --new                      move 1: link this folder to a new record in the page. The first
                                 save carries the whole folder; a second device that linked the
                                 same learner first makes this save refused whole, and `sync
                                 next` then loads that record and replays this folder's work on
                                 top, so there is still one record.
      --record R                 moves 2 and 7: load the whole record into .etta-sync/incoming/
                                 (a read step), then run this command again once the steps reach
                                 "ready". The second run compares the two histories (1.4): it
                                 joins at once where no choice is needed, or prints the choices,
                                 each with the command to run (`--choose`). A record of another
                                 learner is refused before anything is written.
      --record R with --home naming a missing or empty folder
                                 move 3: the whole record is loaded into it and linked.

    `page_link` (the page's link, when the tutor has it) is kept in link.json for `sync status`."""
    now = now or clock.now()
    slug = _check_slug(slug)
    surface = _check_surface(surface)
    _check_link_options(home, new, record, choose, page_link)
    home = os.path.abspath(home)
    if not (os.path.isdir(home) and store.is_home(home)):
        if record is not None and _only_sync_state(home):
            return _copy_here(home, slug, record, choose, surface, page_link, now, cur)
        raise EttaError("E_NO_HOME", "There is no Etta record at %s to link." % home,
                        "Give the learner's Etta folder as --home; or, to put the shared record into a new folder "
                        "on this computer, give a missing or empty folder with --record. Nothing was changed.")
    state = store.load(home)
    created_at = state.get("created_at")
    own = syncids.record_id(created_at) if isinstance(created_at, str) and created_at else None
    linked = syncstate.read_link(home)
    if linked is not None:
        if linked["slug"] != slug or (record is not None and linked["rec"] != record):
            raise _usage("this folder is already linked to record %s in the page %s" % (linked["rec"],
                                                                                       linked["slug"]),
                         "Run `sync next` to use that link, or `sync unlink` first to link the folder elsewhere. "
                         "Nothing was changed.")
        if record is not None and _no_history_in_common(home):
            return _join_again(home, linked, slug, record, choose, surface, page_link, now, cur)
        if page_link is not None:
            syncstate.update_link(home, {PAGE_LINK_FIELD: page_link})
        reply = sync.next_step(home=home, surface=surface, now=now, cur=cur)
        reply["already_linked"] = True
        return reply
    if record is not None and record != own:
        raise _different_learner(home, state, slug, record, own)
    if new:
        return _link_new(home, state, slug, surface, page_link, now, cur)
    return _link_record(home, state, slug, record, choose, surface, page_link, now, cur)


def _check_link_options(home, new, record, choose, page_link):
    """Refuse a `sync link` command line that does not say one thing to do, before anything is
    read: exactly one of --new and --record, a record id that reads as one, --choose only with
    --record, and a page link and a folder that are text."""
    if bool(new) == (record is not None):
        raise _usage("sync link takes --new (a new record) or --record (the learner's record), one of them")
    if record is not None and not syncids.is_record_id(record):
        raise _usage("--record needs a record id (10 letters and digits), not %r" % (record,))
    if choose is not None and (new or choose not in syncjoin.CHOICES):
        raise _usage("--choose is %s, and goes with --record" % " or ".join(syncjoin.CHOICES))
    if page_link is not None and (not isinstance(page_link, str) or not page_link.strip()):
        raise _usage("--page-link needs the record page's link")
    if not isinstance(home, str) or not home:
        raise _usage("sync link needs --home, the learner's Etta folder (or an empty folder for a copy)")


def _no_history_in_common(home):
    """Whether this linked folder's last `sync next` stopped because its unsaved work and the
    shared record have no history in common (its "ready" then names `sync link --record`)."""
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    ctx = step.get("data")
    return isinstance(ctx, dict) and bool(ctx.get("blocked")) and bool(ctx.get("finished"))


def _join_again(home, linked, slug, record, choose, surface, page_link, now, cur):
    """A linked folder whose work cannot go on top of the shared record, nor the record on top of
    it, because the two share no history (section 1.4, "no shared history"). Running `sync next`
    again would stop in the same place, so the folder is joined afresh: its link is removed (every
    file of the folder stays, and a set-aside sitting still waiting goes into a sitting file),
    then the whole record is loaded and compared as in move 2, and the learner chooses which copy
    to keep. Until they choose, the folder is not linked; running the same command again goes on
    from where it stopped."""
    if choose is not None:
        raise _usage("--choose comes after the record has been loaded and compared",
                     "Run `sync link --slug %s --record %s` first and follow its steps to \"ready\"; then run it "
                     "again with --choose if it asks. Nothing was changed." % (slug, record))
    if page_link is None:
        page_link = linked.get(PAGE_LINK_FIELD)
    unlinked = _unlink_now(home, None, now)
    reply = _link_record(home, store.load(home), slug, record, None, surface, page_link, now, cur)
    reply["joining_again"] = {"files": unlinked["files"],
                              "why": "This folder and your shared record have no history in common, so I'm "
                                     "comparing the two again; then you can choose which one to keep. Every file "
                                     "in this folder stays as it is until you choose."}
    return reply


def _different_learner(home, state, slug, record, own):
    """The refusal to link this folder to another learner's record, with the two things the
    learner can do instead. `own` is the record id that belongs to this folder's learner."""
    name = (state.get("learner") or {}).get("name") or "this learner"
    started = clock.parse_iso(state.get("created_at"))
    since = (" (started on %s)" % _day_words(clock.today(_settings(state), started), 0)) if started else ""
    return EttaError(
        syncpack.WRONG_RECORD,
        "Record %s belongs to a different learner: this folder is %s's record%s, whose record id is %s."
        % (record, name, since, own),
        "This folder belongs to a different learner's record, so neither was touched. To keep them separate, "
        "link this folder as a second learner in the same page with `sync link --slug %s --new`, or put the shared "
        "record into a new empty folder with `sync link --slug %s --record %s --home <an empty folder>` and leave "
        "this one as it is. Two learners' records are never combined." % (slug, slug, record))


def _copy_here(home, slug, record, choose, surface, page_link, now, cur):
    """Move 3: the whole record into a missing or empty folder, through `sync next --start`."""
    if choose is not None:
        raise _usage("--choose is for joining a folder that holds a record; %s holds none" % home)
    reply = sync.next_step(home=home, start=True, surface=surface, slug=slug, record=record, now=now, cur=cur)
    if page_link is not None and syncstate.read_link(home) is not None:
        syncstate.update_link(home, {PAGE_LINK_FIELD: page_link})
    reply["when_ready"] = _MOVE_THREE_SAY % home
    reply["move"] = "a copy of the shared record on this computer"
    return reply


def _link_new(home, state, slug, surface, page_link, now, cur):
    """Move 1: keep a full copy first when the folder holds study, write link.json, then begin the
    first save."""
    before = None
    if _holds_study(home):
        day = clock.today(_settings(state), now).isoformat()
        rel = _free_name(home, syncjoin.BEFORE_LINK_NAME % day)
        before = transfer.export_zip(home, rel, now=now, state=state)["path"]
    learner = {"created_at": state["created_at"], "name": (state.get("learner") or {}).get("name") or ""}
    made = syncstate.make_link(slug, learner, sync.LABELS[surface], now=now)
    if page_link is not None:
        made[PAGE_LINK_FIELD] = page_link
    syncstate.write_link(home, made, state=state)
    reply = sync.next_step(home=home, surface=surface, now=now, cur=cur)
    reply.update({"linked": {"slug": slug, "record": made["rec"]}, "before_link": before,
                  "move": "a new shared record",
                  "when_ready": _NEW_IN_CHAT_SAY if syncstate.working_copy_name(home) else _MOVE_ONE_SAY})
    return reply


def _join_load_ready(home, slug, record):
    """Whether the whole load begun by an earlier `sync link --record` is in incoming/ and ready."""
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    ctx = step.get("data")
    if not isinstance(ctx, dict) or ctx.get("job") != sync.JOB_JOIN or not ctx.get("finished"):
        return False
    fresh = ctx.get("fresh") if isinstance(ctx.get("fresh"), dict) else {}
    if fresh.get("slug") != slug or fresh.get("rec") != record:
        return False
    return syncload.checked(home) is not None


def _link_record(home, state, slug, record, choose, surface, page_link, now, cur):
    """Moves 2 and 7: load the whole record, then compare and join."""
    if syncstate.apply_pending(home) is not None:
        reply = sync.next_step(home=home, surface=surface, now=now, cur=cur)   # finishes an interrupted join
        if syncstate.read_link(home) is not None and page_link is not None:
            syncstate.update_link(home, {PAGE_LINK_FIELD: page_link})
        return reply
    if not _join_load_ready(home, slug, record):
        if choose is not None:
            raise _usage("--choose comes after the record has been loaded and compared",
                         "Run `sync link --slug %s --record %s` first and follow its steps to \"ready\"; then run "
                         "it again with --choose if it asks. Nothing was changed." % (slug, record))
        first = sync.begin_join_load(home, slug, record, surface=surface, now=now)
        first["after_ready"] = _link_command(slug, record, page_link=page_link)
        return first
    label = sync.LABELS[surface]
    details = sync.join_details(home, label=label, now=now)
    info = details[sync.JOIN_SYNC_DETAIL]
    if page_link is not None:
        info["link"][PAGE_LINK_FIELD] = page_link
    if info["head"] is None:
        # The page holds no record for this learner yet: link, and the first save makes it.
        syncstate.write_link(home, info["link"], state=state)
        syncstate.clear_incoming(home)
        syncstate.clear_step(home)
        reply = sync.next_step(home=home, surface=surface, now=now, cur=cur)
        reply["linked"] = {"slug": slug, "record": record}
        reply["joined"] = {"case": None, "say": "The record page held no saved record for this learner yet, so "
                                                "this folder starts it."}
        reply["when_ready"] = _MOVE_ONE_SAY
        return reply
    comparison = syncjoin.compare(home, incoming=syncload.record_dir(home), head=info["head"], now=now)
    if comparison["case"] == syncjoin.DIFFERENT_LEARNERS:
        syncstate.clear_incoming(home)
        syncstate.clear_step(home)
        raise _different_learner(home, state, slug, record, syncids.record_id(state["created_at"]))
    if comparison["ask"] and choose is None:
        return _choices(home, comparison, lambda choice: _link_command(slug, record, choice, page_link))
    joined = syncjoin.join(home, choice=choose, incoming=syncload.record_dir(home), head=info["head"], now=now,
                           details=details, keep_marker=True)
    reply = sync.complete_join(home, joined, now=now, surface=surface, cur=cur)
    reply["linked"] = {"slug": slug, "record": record}
    reply["joined"] = _joined_brief(joined)
    return reply


def _link_command(slug, record, choice=None, page_link=None):
    """The `sync link` command line to run next, as the reply prints it."""
    words = ["sync", "link", "--slug", _shell_word(slug), "--record", record]
    if choice is not None:
        words += ["--choose", choice]
    if page_link is not None:
        words += ["--page-link", _shell_word(page_link)]
    return " ".join(words)


def _choices(home, comparison, command):
    """A ready step that asks the learner to choose (section 1.4): nothing has changed yet."""
    choices = [dict(item, then=command(item["choice"])) for item in comparison.get("choices") or []]
    return {"step": syncsteps.STEP_READY, "home": home, "ask": True, "say": comparison["say"],
            "case": comparison["case"], "choices": choices, "join": comparison}


def _joined_brief(joined):
    """The part of syncjoin.join's reply that a command's reply carries under "joined"."""
    return dict((name, joined.get(name)) for name in ("case", "choice", "mode", "before_link", "shared_before_link",
                                                      "added", "replaced", "dropped", "differ", "kept", "say"))


# --- sync unlink (moves 4, 5 and 6) --------------------------------------------------------------------

# `--keep folder` reads nothing from the store when nothing is unsaved, so another device may have
# saved since this sitting began: the sentence does not invite the learner to delete the page
# without saying so.
_SAY_KEEP_FOLDER = ("Your record is now in %s and no longer linked. The page '%s' still holds the shared record. If "
                    "you studied on another device after this sitting began, that work is on the page and not in "
                    "this folder: bring it over before you delete the page. Otherwise you can delete it from your "
                    "artifacts when you no longer want it.")
_SAY_KEEP_SHARED = ("Your shared record holds everything up to now. This folder is no longer linked; it is a "
                    "snapshot as of today, which you can keep as a backup or delete.")
# `--keep shared` when no check of the shared record vouches for it (_record_checked): the folder
# may be the only whole copy, so nothing here invites the learner to delete it.
_SAY_SHARED_NOT_CONFIRMED = ("This folder is no longer linked. I could not confirm that everything in it is in your "
                             "shared record, so keep this folder as a backup: do not delete it until you have "
                             "opened your record on another device and seen your work there.")
# `--keep shared` when the record passed its check but some files stay in this folder only.
_SAY_SHARED_ELSE = ("Your shared record holds everything else up to now. This folder is no longer linked; keep it, "
                    "or copy those files somewhere else before you delete it.")
ONLY_HERE_NAMED = 5             # how many files kept in this folder only the words name; the reply lists all
_SAY_NEUTRAL = ("This folder is no longer linked to your shared record. It keeps everything it holds, and the page "
                "'%s' still holds the shared record.")
_SAY_NOT_LINKED = "This folder is not linked to a shared record, so there is nothing to unlink."
_SAY_LINK_UNREADABLE = ("This folder's link to your shared record could not be read, so I cleared it: this folder is "
                        "now on its own, and your shared record was not changed.")
_SAY_ASIDE_FILES = ("The work this device had set aside is in %s, so it can still be added to your shared record "
                    "if you link this folder again.")
_SAY_HALF_LOADED = ("A copy of your shared record was being moved into this folder when an earlier command stopped, "
                    "and that was never finished, so this folder may hold a mix of its own files and the shared "
                    "record's.")
_SAY_KEPT_ASIDE = ("Some work this device had set aside could not be made into a sitting file, so I've kept it as it "
                   "was in %s. It is not lost, but %s cannot be added to a shared record the way a sitting file can.")
KEPT_ASIDE_PREFIX = "etta-sitting-kept-"    # exports/etta-sitting-kept-<aside name>/: a set-aside sitting kept whole


def unlink(home, keep=None, surface=None, now=None, cur=None):
    """`sync unlink [--keep folder|shared]`: stop keeping this folder and the shared record in step.

    The first call saves anything the record lacks, when there is anything: it returns the first
    step of `sync next --closing`, and "after_ready", the command to run again once the steps
    reach "ready". The next call (or the first, when there is nothing to save) unlinks whether or
    not the save could be made: it writes a sitting file for any set-aside sitting still
    waiting, works out what the shared record lacks, removes .etta-sync/ and keeps every file of
    the folder. Nothing in the store is touched.

    `keep` says which copy goes on: "folder" (moves 4 and 5) or "shared" (move 6); the words
    differ, nothing else. With "shared", work the record lacks is also written to a sitting file,
    so it can be brought back later with `sync adopt`.

    With "shared", the learner is told that the shared record holds everything, and that the
    folder may be deleted, only when that was checked: the last `sync verify` passed every part
    of the head this folder is based on (_record_checked), and no file is kept in this folder
    only. Nothing is read from the store here, so without that check the words say to keep the
    folder. Files kept in this folder only (too large for the record, or with a name it cannot
    carry) are named in the words and listed in "only_here".

    A set-aside sitting that cannot be made into a sitting file (its copy is damaged, or the
    file cannot be written) is never dropped with .etta-sync/: its folder is moved, whole, to
    exports/etta-sitting-kept-<its name>/ and listed in "kept_aside". When it cannot be moved
    either, the unlink is refused (E_WRITE_FAILED) with nothing removed and the folder still
    linked.

    Returns {"unlinked", "home", "lacking" (None, or {"work", "last_saved"}), "files" (the
    files written into exports/), "kept_aside" (the set-aside folders moved into exports/),
    "say"} or, on the first call, a step. With `keep` "shared", "only_here" (the paths of the
    files kept in this folder only) comes before "say" when there are any. "save_error" is
    added when the save the first call began was refused and the unlink went ahead.

    A folder that is not linked has nothing to unlink, and whatever .etta-sync/ it still holds is
    removed; the reply is _clear_without_a_link's. A set-aside sitting left there is kept first,
    in the same way. A folder whose link.json is damaged goes the same way, with
    "link_unreadable" in the reply: every other sync command refuses such a folder, and the
    advice of that refusal is this command. A link.json written by a newer Etta is not damage:
    the refusal stands (E_SYNC_NEWER_FORMAT), and nothing is removed.

    Whenever set-aside sittings cannot be listed (.etta-sync/aside/ is there but cannot be read),
    the command stops with E_BAD_FILE and nothing removed."""
    now = now or clock.now()
    if keep is not None and keep not in KEEPS:
        raise _usage("--keep is folder or shared, not %r" % (keep,))
    home = _etta_home(home, "sync unlink")
    try:
        link_data = syncstate.read_link(home)
    except EttaError as exc:
        if exc.code != "E_BAD_FILE":
            raise
        return _clear_without_a_link(home, now, link_unreadable=True)
    if link_data is None:
        return _clear_without_a_link(home, now)
    pending = syncstate.apply_pending(home)
    if pending is not None:
        raise syncstate.load_unfinished(pending)
    again = "sync unlink" + ("" if keep is None else " --keep %s" % keep)
    # The save the first call began is the last job in step.json; a mark left by an unlink given up
    # long ago (another job ran since) does not count, so the save is tried again.
    asked = bool(link_data.get(UNLINK_ASKED)) and _last_job(home) == sync.JOB_CLOSING
    if asked and _closing_unfinished(home):
        reply = sync.next_step(home=home, surface=surface, now=now, cur=cur)    # the save begun by the first call
        reply["after_ready"] = again
        return reply
    if not asked and _anything_to_save(home):
        syncstate.update_link(home, {UNLINK_ASKED: clock.iso(now)})
        try:
            reply = sync.next_step(home=home, closing=True, surface=surface, now=now, cur=cur)
        except EttaError as exc:
            return _unlink_without_the_save(home, keep, now, exc)
        reply["after_ready"] = again
        return reply
    return _unlink_now(home, keep, now)


def _clear_without_a_link(home, now, link_unreadable=False):
    """`sync unlink` on a folder that is not linked, or (`link_unreadable`) whose link.json
    cannot be read: remove whatever .etta-sync/ it still holds.

    Such a folder may still hold set-aside sittings (a join that stopped partway, or a link.json
    that went missing), and they may be the only copy of that work. So each is kept first,
    exactly as the unlink of a linked folder keeps it (_keep_set_aside), and nothing is removed
    when one cannot be kept or the sittings cannot be listed.

    Returns {"unlinked": False, "home", "removed_sync_state" (whether there was a .etta-sync/),
    "say"}, which is the whole reply for a folder that was never linked. When set-aside work
    was kept, "files", "dirty" and "kept_aside" are added, as in unlink's reply. When a load of
    the shared record had been half moved into the folder, "load_unfinished" is added and the
    words say that the folder may hold a mix: the marker goes with .etta-sync/, so this reply is
    the last place that is known. With `link_unreadable`, "link_unreadable" is added and the
    words say that the link could not be read, not that there was none."""
    half_loaded = _load_marker_present(home)
    files, kept = _keep_set_aside(home, now)
    removed = syncstate.remove_sync_state(home)
    out = {"unlinked": False, "home": home, "removed_sync_state": removed}
    say = [_SAY_LINK_UNREADABLE if link_unreadable else _SAY_NOT_LINKED]
    if link_unreadable:
        out["link_unreadable"] = True
    if files or kept:
        out.update({"files": files, "dirty": list(files), "kept_aside": kept})
    if files:
        say.append(_SAY_ASIDE_FILES % _join_words(files))
    if kept:
        say.append(_SAY_KEPT_ASIDE % (_join_words(kept), "it" if len(kept) == 1 else "they"))
    if half_loaded:
        out["load_unfinished"] = True
        say.append(_SAY_HALF_LOADED)
    out["say"] = " ".join(say)
    return out


def _unlink_without_the_save(home, keep, now, refusal):
    """The save `sync unlink` began was refused (`refusal`): unlink all the same, and give the
    refusal in the reply as "save_error". Called while that refusal is being handled."""
    asides = syncstate.aside_dirs(home)
    try:
        out = _unlink_now(home, keep, now)
    except EttaError:
        # The unlink stopped with the folder still linked: it was not begun, so the next
        # `sync unlink` starts from the top again.
        syncstate.update_link(home, {UNLINK_ASKED: None})
        raise
    out["save_error"] = _save_error(refusal, asides, out["kept_aside"])
    return out


def _last_job(home):
    """The job `sync next` last worked on in this folder, from step.json, or None."""
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    ctx = step.get("data")
    return ctx.get("job") if isinstance(ctx, dict) else None


def _closing_unfinished(home):
    """Whether the save `sync unlink` began (`sync next --closing`) has not reached "ready" yet."""
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    ctx = step.get("data")
    return isinstance(ctx, dict) and ctx.get("job") == sync.JOB_CLOSING and not ctx.get("finished")


def _anything_to_save(home):
    """Whether the shared record may lack something this folder has: unsaved changes, no save
    yet, a save whose outcome nobody knows, or a set-aside sitting still waiting."""
    return bool(syncstate.scan(home)["unsaved"]) or syncstate.read_base(home, damaged_as_missing=True) is None \
        or syncstate.plan_outcome(home) == syncstate.OUTCOME_UNKNOWN or bool(syncstate.aside_dirs(home))


def _unlink_now(home, keep, now):
    """Unlink the folder, whether or not everything in it was saved: keep every set-aside sitting
    (as a sitting file, or moved whole into exports/), work out what the shared record lacks,
    then remove .etta-sync/. Returns unlink's reply. Nothing is removed before every sitting
    is safe; when one cannot be kept, the error goes on with the folder still linked."""
    state = store.load(home)
    settings = _settings(state)
    this_year = clock.today(settings, now).year
    files, kept = _keep_set_aside(home, now)
    set_aside_files = list(files)
    base = syncstate.read_base(home, damaged_as_missing=True)
    lacking = _record_lacks(home, base, bool(files or kept), settings, this_year)
    if lacking is not None and keep == KEEP_SHARED and not files:
        try:
            written = sync.sitting_file(home, now=now)
            files.append(written["path"])
        except (EttaError, ValueError, OSError):
            pass
    # What the words for `--keep shared` rest on is read now: verify.json goes with .etta-sync/.
    only_here, checked = [], False
    if keep == KEEP_SHARED and lacking is None:
        found = syncstate.scan(home, base=base)
        only_here = sorted(item["path"] for item in found["left_out"] + found["name_left"])
        checked = _record_checked(home, base, found)
    syncstate.remove_sync_state(home)
    say = _unlink_words(home, keep, lacking, base is None, files, set_aside_files, kept, only_here, checked)
    out = {"unlinked": True, "home": home, "lacking": lacking, "files": files, "dirty": list(files),
           "kept_aside": kept}
    if only_here:
        out["only_here"] = only_here
    out["say"] = say
    return out


def _keep_set_aside(home, now):
    """Make every set-aside sitting safe before .etta-sync/ is removed: each becomes a sitting
    file in exports/, and one that cannot is moved there whole (_keep_asides). Returns (the
    sitting files written, the folders moved), both as paths inside the Etta folder.

    Whoever removes .etta-sync/ calls this first, whether or not the folder is linked. When a
    sitting cannot be kept either way (E_WRITE_FAILED), or the sittings cannot be listed
    (E_BAD_FILE), the error goes on and the caller removes nothing."""
    exports = os.path.join(home, transfer.EXPORTS_DIR)
    had_exports = os.path.lexists(exports)
    files, unwritten = _sitting_files_of_asides(home, exports, now)
    # A sitting that could not be made into a sitting file is the only copy of that work, and
    # .etta-sync/ is about to go: it is moved to exports/ first, or the caller stops here.
    return files, _keep_asides(home, unwritten, files, had_exports)


def _sitting_files_of_asides(home, exports, now):
    """Write a sitting file into exports/ for each set-aside sitting still waiting. Returns
    (the files written, as paths inside the Etta folder; the set-aside folders that could not
    be made into one). An aside/ that cannot be listed stops it (E_BAD_FILE): reading that as
    "no sittings" would let the caller remove them unseen."""
    files, unwritten = [], []
    for aside in syncstate.aside_dirs(home, strict=True):
        try:
            written = replayaside.write_sitting_file(aside, exports, now=now)
        except (EttaError, ValueError, OSError):
            unwritten.append(aside)
            continue
        files.append(os.path.relpath(written["path"], home).replace(os.sep, "/"))
    return files, unwritten


def _record_lacks(home, base, work_set_aside, settings, this_year):
    """What the shared record lacks of this folder, for unlink's reply: None when it holds
    everything, {"work", "last_saved"} for a folder that never saved, otherwise {"work",
    "last_saved", "events"} from the history after the base head. `work_set_aside` says a
    set-aside sitting was kept, which is work the record lacks even when no file differs."""
    unsaved = bool(syncstate.scan(home, base=base)["unsaved"]) \
        or syncstate.plan_outcome(home, base=base) == syncstate.OUTCOME_UNKNOWN
    if base is None:
        return {"work": "everything in this folder", "last_saved": None}
    if not (unsaved or work_set_aside):
        return None
    events = _events_after(home, base["head"]["seq"])
    work = syncjoin.summary_of_work(events)
    return {"work": work["words"] if work["events"] else "changes to its files",
            "last_saved": _last_saved_item(home, base["head"]["seq"], settings, this_year),
            "events": work["events"]}


def _record_checked(home, base, found):
    """Whether a check of the shared record vouches for it as this folder's whole copy: the last
    `sync verify` finished, it checked the very head this folder is based on (the same version
    and generation), every part, every kept core and every slot passed, with none left
    unchecked, and it found the learner's directory entry, by which a new device finds the
    record; and this folder was not told that a part failed its check on load (`found` is the
    folder's scan). A check that ended in a repair keeps the result from before the repair, so
    it does not vouch: the record is checked again after it. Reads only this folder."""
    if base is None or found["not_held"]:
        return False
    progress = _read_verify(home) or {}
    report = progress.get("result")
    if progress.get("phase") != PHASE_DONE or progress.get("rec") != base["rec"] or not isinstance(report, dict):
        return False
    head, parts, kept, slots, entry = (report.get(name)
                                       for name in ("head", "parts", "kept_cores", "slots", "entry"))
    if not all(isinstance(item, dict) for item in (head, parts, kept, slots, entry)):
        return False
    if head.get("version") != base["version"] or head.get("generation") != base["head"]["gen"]:
        return False
    if entry.get("found") is not True:
        return False                # no new device could find the record (or an older Etta made the check)
    return not (parts.get("failed") or parts.get("unchecked") or kept.get("failed") or kept.get("unchecked")
                or slots.get("missing") or slots.get("different") or report.get("repair")
                or report.get("cannot_repair"))


def _only_here_words(paths):
    """The sentences naming the files kept in this folder only (at most ONLY_HERE_NAMED of them
    by name), which say that deleting the folder deletes them."""
    named = list(paths[:ONLY_HERE_NAMED])
    if len(paths) > len(named):
        named.append("%d more" % (len(paths) - len(named)))
    one = len(paths) == 1
    return ("%s kept in this folder only and %s not in your shared record: %s. Deleting this folder deletes %s."
            % ("1 file is" if one else "%d files are" % len(paths), "is" if one else "are", _join_words(named),
               "it" if one else "them"))


def _unlink_words(home, keep, lacking, never_saved, files, set_aside_files, kept, only_here=(), checked=False):
    """What the tutor tells the learner once the folder is unlinked: what the shared record
    lacks, which copy goes on (`keep`), and where set-aside work went. `only_here` (the files
    kept in this folder only) and `checked` (_record_checked) decide the words for the shared
    record going on alone: the folder is called a snapshot that may be deleted only when the
    record was checked and holds every file."""
    say = []
    if lacking is not None:
        if lacking["last_saved"]:
            say.append("This folder has %s; your shared record stops at %s." % (lacking["work"], lacking["last_saved"]))
        elif never_saved:
            say.append("Nothing from this folder reached your shared record.")
        else:
            say.append("This folder has %s that your shared record lacks." % lacking["work"])
    if keep == KEEP_FOLDER:
        say.append(_SAY_KEEP_FOLDER % (home, PAGE_TITLE))
    elif keep == KEEP_SHARED:
        if lacking is None:
            if only_here:
                say.append(_only_here_words(only_here))
            if not checked:
                say.append(_SAY_SHARED_NOT_CONFIRMED)
            else:
                say.append(_SAY_SHARED_ELSE if only_here else _SAY_KEEP_SHARED)
        else:
            say.append("This folder is no longer linked; it keeps that work.")
            if files:
                say.append("I've also put it in %s, so it can be added to your shared record later." % files[-1])
    else:
        say.append(_SAY_NEUTRAL % PAGE_TITLE)
    if set_aside_files and keep != KEEP_SHARED:
        say.append(_SAY_ASIDE_FILES % _join_words(set_aside_files))
    if kept:
        say.append(_SAY_KEPT_ASIDE % (_join_words(kept), "it" if len(kept) == 1 else "they"))
    return " ".join(say)


def _keep_asides(home, asides, written, had_exports):
    """Move each set-aside sitting that could not be made into a sitting file out of .etta-sync/
    to exports/etta-sitting-kept-<its name>/ (a rename on the same disk), whole and as it is.
    Returns the folders kept, as paths inside the Etta folder.

    When one cannot be moved either, nothing is removed: the folders moved so far go back, the
    sitting files this call wrote (`written`) are taken away again, and E_WRITE_FAILED is raised,
    so a linked folder stays linked and every set-aside sitting stays where it was."""
    exports = os.path.join(home, transfer.EXPORTS_DIR)
    moved = []
    try:
        for aside in asides:
            os.makedirs(exports, exist_ok=True)
            name = KEPT_ASIDE_PREFIX + os.path.basename(aside)
            target, number = os.path.join(exports, name), 1
            while os.path.lexists(target):
                number += 1
                target = os.path.join(exports, "%s-%d" % (name, number))
            os.replace(aside, target)
            moved.append((aside, target))
    except OSError as exc:
        _put_back(home, moved, written, None if had_exports else exports)
        raise EttaError("E_WRITE_FAILED",
                        "The work set aside in %s could not be written as a sitting file, and could not be "
                        "moved to %s/ either (%s), so this folder was not unlinked."
                        % (aside, transfer.EXPORTS_DIR, exc.strerror or exc),
                        "Nothing was removed, and a folder that was linked still is. Check that %s/ in the Etta "
                        "folder is a folder that can be written to, then run sync unlink again."
                        % transfer.EXPORTS_DIR)
    return [os.path.relpath(target, home).replace(os.sep, "/") for _aside, target in moved]


def _put_back(home, moved, written, made_folder):
    """Undo what an unlink that stops did so far: each folder moved goes back, each sitting file
    written is removed, and exports/ goes when this call made it and it is empty again."""
    undo = [lambda aside=aside, target=target: os.replace(target, aside) for aside, target in reversed(moved)]
    undo += [lambda rel=rel: os.remove(os.path.join(home, *rel.split("/"))) for rel in written]
    if made_folder is not None:
        undo.append(lambda: os.rmdir(made_folder))
    for step in undo:
        try:
            step()
        except OSError:
            pass                # what cannot be undone stays: nothing of the learner's is removed


def _save_error(exc, asides, kept):
    """The refusal of the save an unlink began, for the reply of the unlink that went ahead
    anyway. A refusal about a set-aside sitting says the sitting was left as it is; when the
    unlink has since moved that sitting to exports/, the reply says where it is now instead.
    Which sitting a refusal is about is the "aside" the error carries (replayaside's errors for
    a copy that cannot be used), never read out of its sentence."""
    error = exc.to_dict()
    about = getattr(exc, "aside", None)
    about = os.path.abspath(about) if isinstance(about, str) else None
    for aside in asides:
        now_in = [path for path in kept if path.split("/")[-1].startswith(KEPT_ASIDE_PREFIX + os.path.basename(aside))]
        if exc.code == "E_BAD_FILE" and about == os.path.abspath(aside) and now_in:
            error["fix"] = ("Nothing was replayed from it. The unlink has since moved it, whole and unchanged, to "
                            "%s in the Etta folder. Tell the learner that the work set aside there could not be "
                            "read back and is kept in that folder, and ask whether they kept a sitting file "
                            "(exports/etta-sitting-<date>.zip) that can be brought back instead." % now_in[0])
    return error


def _join_words(parts):
    """A list in words: "", "a", "a and b", "a, b and c"."""
    parts = list(parts)
    if len(parts) <= 1:
        return "".join(parts)
    return "%s and %s" % (", ".join(parts[:-1]), parts[-1])


# --- sync sitting-file (section 8.2) ----------------------------------------------------------------------

def sitting_file(home, now=None):
    """`sync sitting-file`: write the work the shared record lacks into exports/ for the learner to
    download (sync.sitting_file), with words to say. A folder that never saved gets a whole
    export instead. When the record already holds everything, nothing is written."""
    now = now or clock.now()
    home, _ = _linked_home(home, "sync sitting-file")
    base = syncstate.read_base(home, damaged_as_missing=True)
    if base is not None and not _anything_to_save(home):
        return {"file": None, "path": None, "kind": None, "events": 0, "dirty": [],
                "say": "Everything in this folder is already in your shared record, so no file is needed."}
    out = sync.sitting_file(home, now=now)
    if out["kind"] == KIND_SITTING:
        out["say"] = ("Today's work is not saved to your record yet. Please download this file now so nothing is "
                      "lost; next time I can add it back.")
    else:
        out["say"] = ("Your record is not saved to your shared record yet. Please download this file now: it is a "
                      "whole copy of your record, so nothing is lost, and I can add it back next time.")
    return out


# --- sync adopt (section 7.4) ------------------------------------------------------------------------------

def adopt(home, file, choose=None, surface=None, now=None, cur=None, same_learner=False):
    """`sync adopt --file F [--choose C] [--same-learner]`: bring work back onto the shared record.

      a sitting file  its work is set aside and replayed on top of the record, then saved: the
                      first step of `sync next --check` is returned. A file that goes on from
                      an event this folder's history does not hold may be another learner's
                      (two records started in the same second have one record id): it is
                      refused with E_SYNC_WRONG_RECORD and a question for the learner under
                      "say", with nothing written, until the command is run again with
                      `--same-learner`, which is the learner's own word that the file is theirs
      an export zip   of the same learner: compared and joined as section 1.4 says, with the
                      export in the place of the shared record. Where the learner must choose,
                      the choices are printed, each with the command to run, and nothing changes
      anything else   refused, with nothing written: another learner's file with
                      E_SYNC_WRONG_RECORD, a file that is neither of the two with E_BAD_FILE
    """
    now = now or clock.now()
    home, _ = _linked_home(home, "sync adopt")
    surface = _check_surface(surface, home)
    if choose is not None and choose not in syncjoin.CHOICES:
        raise _usage("--choose is %s" % " or ".join(syncjoin.CHOICES))
    if not isinstance(file, str) or not file:
        raise _usage("sync adopt needs --file, the sitting file or export to bring back")
    path = os.path.abspath(file)
    if not os.path.isfile(path):
        raise EttaError("E_BAD_FILE", "There is no file at %s." % path,
                        "Give the path of the sitting file or export the learner brought back. Nothing was changed.")
    _check_nothing_under_way(home)
    kind = _file_kind(path)
    if kind == KIND_SITTING:
        if choose is not None:
            raise _usage("--choose is for an export; a sitting file is always added on top of the record")
        return _adopt_sitting(home, path, same_learner, surface, now, cur)
    if kind != KIND_EXPORT:
        raise _not_adoptable(path)
    if same_learner:
        raise _usage("--same-learner is for a sitting file; an export holds its whole history, which is compared "
                     "with this folder's",
                     "Run the command again without --same-learner. Nothing was changed.")
    return _adopt_export(home, path, choose, surface, now, cur)


def _check_nothing_under_way(home):
    """Refuse to bring a file in while this folder is in the middle of something else: a load
    half applied, a save whose outcome nobody knows, or a `sync next` job not yet at "ready"."""
    pending = syncstate.apply_pending(home)
    if pending is not None:
        raise syncstate.load_unfinished(pending)
    if syncstate.plan_outcome(home) == syncstate.OUTCOME_UNKNOWN:
        raise syncstate.unknown_outcome()
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    ctx = step.get("data")
    if isinstance(ctx, dict) and not ctx.get("finished"):
        raise _usage("sync next is in the middle of loading or saving the record",
                     "Run `sync next` and follow its steps to \"ready\", then run `sync adopt` again. Nothing was "
                     "changed.")


def _adopt_sitting(home, path, same_learner, surface, now, cur):
    """Bring a sitting file back: unpack it as a set-aside sitting, then begin `sync next
    --check`, which replays it on top of the record and saves. `same_learner` is passed on as
    it was given: only the learner's answer makes it true (replayaside.read_sitting_file)."""
    aside = syncstate.new_aside_dir(home, now)
    brought = replayaside.read_sitting_file(path, aside, home=home, now=now, same_learner=bool(same_learner))
    reply = sync.next_step(home=home, check=True, surface=surface, now=now, cur=cur)
    reply["adopted"] = {"kind": KIND_SITTING, "file": path, "events": brought.get("events")}
    return reply


def _adopt_export(home, path, choose, surface, now, cur):
    """Bring an export of the same learner back: stage it in incoming/, compare, and either ask
    the learner to choose (incoming/ is cleared again, nothing else changes) or join. A join
    that is refused and leaves no half-applied marker clears incoming/ too."""
    staged = syncjoin.stage_export(home, path)
    incoming = staged["incoming"]
    comparison = syncjoin.compare(home, incoming=incoming, source=syncjoin.SOURCE_EXPORT, now=now)
    if comparison["ask"] and choose is None:
        syncstate.clear_incoming(home)
        return _choices(home, comparison, lambda choice: "sync adopt --file %s --choose %s"
                        % (_shell_word(path), choice))
    try:
        joined = syncjoin.join(home, choice=choose, incoming=incoming, source=syncjoin.SOURCE_EXPORT, now=now,
                               details={sync.JOIN_SYNC_DETAIL: {"link": None, "head": None, "version": None}},
                               keep_marker=True)
    except EttaError:
        if syncstate.apply_pending(home) is None:
            syncstate.clear_incoming(home)
        raise
    reply = sync.complete_join(home, joined, now=now, surface=surface, cur=cur)
    reply["adopted"] = {"kind": KIND_EXPORT, "file": path, "case": joined.get("case"), "choice": joined.get("choice")}
    reply["joined"] = _joined_brief(joined)
    return reply


def _file_kind(path):
    """"sitting" or "export" from a zip's first member; None for any other file."""
    try:
        with open(path, "rb") as handle:
            start = handle.read(2)
    except OSError:
        return None
    if start != b"PK":
        return None
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except transfer.ZIP_READ_ERRORS:
        return None
    if names and names[0] == replayaside.SITTING_MANIFEST:
        return KIND_SITTING
    if names and names[0] == transfer.MANIFEST_NAME:
        return KIND_EXPORT
    return None


def _not_adoptable(path):
    """The error for a file `sync adopt` cannot bring back: one that is neither a sitting file
    nor an export. (A one-file JSON export is such a file since 1.15, which reads no export
    that is not a zip.)"""
    return EttaError("E_BAD_FILE", "%s is neither a sitting file nor an export of an Etta record." % path,
                     "Give the etta-sitting or etta-export zip the learner downloaded. Nothing was changed.")


# --- sync verify (sections 2.6 and 6.5) -------------------------------------------------------------------

def _read_verify(home):
    """verify.json, or None when it is missing, damaged or in a format this engine does not read."""
    try:
        with open(os.path.join(home, *VERIFY_PATH.split("/")), "rb") as handle:
            value = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("app") != "Etta" or value.get("kind") != KIND_VERIFY:
        return None
    found = value.get("format")
    if not isinstance(found, int) or found < 1 or found > VERIFY_FORMAT:
        return None
    return value


def _write_verify(home, progress):
    """Write verify.json: the check in progress, or its result once it is done."""
    out = dict(progress, app="Etta", kind=KIND_VERIFY, format=VERIFY_FORMAT)
    text = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    store.write_raw(home, VERIFY_PATH, text.encode("utf-8"), None)


def _verify_list(link, cursor=None):
    """The read step for one page of the record's full listing, answered to `sync verify`."""
    return syncsteps.list_step(link["slug"], syncids.parts_collection(link["rec"]), cursor=cursor,
                               then=THEN_VERIFY_SAVED, if_more=IF_VERIFY_MORE, if_nothing=IF_VERIFY_NOTHING)


def _verify_get(link, path):
    """The read step for one document on its own, answered to `sync verify`."""
    return syncsteps.get_step(link["slug"], path, then=THEN_VERIFY_SAVED, if_more=IF_VERIFY_MORE,
                              if_nothing=IF_VERIFY_NOTHING)


def _printed(home, step, surface, **fields):
    """A step as the command prints it: worded for the surface, with "home" and any more fields."""
    reply = syncsteps.for_surface(step, surface)
    reply["home"] = home
    reply.update(fields)
    return reply


def verify(home, saved=None, cursor=None, surface=None, now=None):
    """`sync verify`: check the whole shared record from a full listing.

    The first call prints the listing's first page (a read). Each read's file goes to `sync verify
    --saved <file>` (with `--cursor` for the next page, or `--saved none` when nothing was saved).
    A document too large to come back in a listing is then read on its own, and so, last, is the
    learner's directory entry etta/<record id>, which the listing does not hold and by which a
    new device finds the record. Once everything is
    read, every part and kept core is checked (unpacked with every check), slots the head names
    are compared with the listing, stray documents are written to .etta-sync/strays.json for the
    next commit to adopt (only those the head's version has passed, section 2.6), and the result is
    kept for `sync status`. When something fails, the head is read once more first: a save that
    landed while the listing was read starts the listing again (at most LOAD_ROUNDS times).

    A part that failed its check is repaired when this folder holds it intact: its files, packed
    again, give exactly the stream the head names, this folder's base is the record's newest head,
    and nothing is unsaved or waiting. The repair is a save on that head with new slots only; the
    damaged part's slots go to "free" with the versions the listing showed (a missing one is left
    out), so no version is ever assumed. Its write step goes to `sync next --wrote` as any save's.

    A directory entry that is missing (a first save's own call for it was never made) is written
    first, on its own (_entry_write). That write step names `sync verify` for every outcome, so
    the entry is read again and never taken as written; a damaged part is repaired by that next
    check. When the check before this one printed the write and the entry is still missing, no
    write is printed again: the words say so, and the check after that tries once more.

    Returns the next read step, a write step (the entry's, or the repair's) or a ready step; each
    carries "verify" once the checks are made: {"head", "documents", "bytes", "parts",
    "kept_cores", "slots", "strays", "history" ({"events", "short", "holes"}, or None when a
    week of it could not be read), "entry" ({"found", "repair"}), "repair", "cannot_repair",
    "checked_at"} and "say", plain words for the learner."""
    now = now or clock.now()
    home, link_data = _linked_home(home, "sync verify")
    if saved is None:
        return _begin_verify(home, link_data, cursor, surface, now)
    progress = _read_verify(home)
    if progress is None or progress.get("phase") == PHASE_DONE or progress.get("rec") != link_data["rec"]:
        raise _usage("no sync verify is waiting for a saved file",
                     "Run `sync verify` to begin a check of the shared record. Nothing was changed.")
    surface = _check_surface(surface or progress.get("surface"))
    if not isinstance(saved, str) or not saved.strip():
        raise _usage("--saved needs the path of the file the read saved, or none")
    if cursor is not None and (not isinstance(cursor, str) or not cursor.strip()):
        raise _usage("--cursor needs the nextCursor text the reply gave")
    collection = syncids.parts_collection(link_data["rec"])
    nothing = saved.strip().lower() == sync.NOTHING_SAVED
    phase = progress["phase"]
    if phase == PHASE_ENTRY:
        progress["entry"] = _entry_read(link_data, None if nothing else saved)
        progress["phase"] = phase = PHASE_GETS
    elif not nothing:
        _note_verify_read(progress, saved, collection)
    if phase == PHASE_LISTING and cursor:
        _write_verify(home, progress)
        return _printed(home, _verify_list(link_data, cursor.strip()), surface)
    if phase == PHASE_LISTING:
        progress["phase"] = phase = PHASE_GETS
    if phase == PHASE_RECHECK:
        moved = _head_moved(progress, collection)
        if moved and progress["round"] < C.LOAD_ROUNDS:
            return _verify_listing_again(home, link_data, progress, surface)
        progress["rechecked"] = True
        progress["phase"] = PHASE_GETS
    if progress["gets"]:
        path = progress["gets"].pop(0)
        _write_verify(home, progress)
        return _printed(home, _verify_get(link_data, path), surface)
    if not isinstance(progress.get("entry"), dict):
        # The listing holds the head and the slots, not the entry a new device finds the record by.
        progress["phase"] = PHASE_ENTRY
        _write_verify(home, progress)
        return _printed(home, _verify_get(link_data, syncids.entry_path(link_data["rec"])), surface)
    checked = _check_record(home, link_data, progress, now)
    if checked.get("problems") and not progress.get("rechecked") and progress["round"] < C.LOAD_ROUNDS:
        progress["phase"] = PHASE_RECHECK
        progress["listed_head_version"] = checked["head_version"]
        _write_verify(home, progress)
        return _printed(home, _verify_get(link_data, syncids.head_path(link_data["rec"])), surface)
    return _finish_verify(home, link_data, progress, checked, surface, now)


def _begin_verify(home, link_data, cursor, surface, now):
    """The first call of `sync verify`: start a new check in verify.json, carrying over what the
    last one measured and found for `sync status`, and print the listing's first page."""
    if cursor is not None:
        raise _usage("--cursor goes with --saved, naming the next page of the same read")
    surface = _check_surface(surface, home)
    previous = _read_verify(home) or {}
    progress = {"rec": link_data["rec"], "round": 1, "phase": PHASE_LISTING, "reads": [], "gets": [],
                "surface": surface, "started_at": clock.iso(now), "usage": previous.get("usage"),
                "result": previous.get("result")}
    _write_verify(home, progress)
    return _printed(home, _verify_list(link_data), surface)


def _note_verify_read(progress, saved, collection):
    """Take in the file a read saved: remember it among the reads, and queue each document that
    was too large for a listing to be read on its own. Nothing is noted twice."""
    read = syncsteps.read_saved(saved, collection=collection, allow_too_large=True)
    if read["file"] not in progress["reads"]:
        progress["reads"].append(read["file"])
    for path in read["too_large"]:
        if path and path not in progress["gets"]:
            progress["gets"].append(path)


def _entry_read(link_data, saved):
    """What a get of the learner's directory entry etta/<record id> showed: {"found" (whether a
    new device would list this learner from it: it names this record and the learner's
    created_at, as sync's listing of learners asks), "version" (the version of the document
    that came back, or None), "file" (the file the read saved, or None)}. `saved` is None when
    the read found no document. The name is not compared: a later rename is no fault."""
    out = {"found": False, "version": None, "file": None}
    if saved is None:
        return out
    rec = link_data["rec"]
    read = syncsteps.read_saved(saved, collection=syncids.STORE_ROOT)
    out["file"] = read["file"]
    for document in read["documents"]:
        if document["id"] != rec:
            continue
        data = document["data"]
        out["version"] = document["version"]
        out["found"] = data.get("rec") == rec and data.get("created_at") == link_data["learner"]["created_at"]
    return out


def _verify_listing_again(home, link_data, progress, surface):
    """A save landed while the listing was read: drop the files read so far and list the record
    again, as the next round."""
    _remove_reads(home, link_data, progress)
    progress.update(round=progress["round"] + 1, phase=PHASE_LISTING, reads=[], gets=[], rechecked=False)
    progress.pop("entry", None)
    _write_verify(home, progress)
    return _printed(home, _verify_list(link_data), surface)


def _head_moved(progress, collection):
    """Whether the head read again (the last file read) has another version than the listing's."""
    if not progress["reads"]:
        return False
    try:
        read = syncsteps.read_saved(progress["reads"][-1], collection=collection, allow_too_large=True)
    except EttaError:
        return True
    heads = [doc for doc in read["documents"] if doc["id"] == syncids.HEAD_NAME]
    if not heads:
        return progress.get("listed_head_version") is not None
    return heads[-1]["version"] != progress.get("listed_head_version")


def _remove_reads(home, link_data, progress):
    """Remove the files the reads of this check saved, as best this surface allows. Returns
    {"inputs_removed", "inputs_kept"}; a file that can no longer be read is passed over."""
    reads = []
    entry_file = (progress.get("entry") or {}).get("file")
    for path in progress["reads"] + ([entry_file] if entry_file else []):
        try:
            reads.append(syncsteps.read_saved(path, allow_too_large=True))
        except EttaError:
            continue
    if not reads:
        return {"inputs_removed": [], "inputs_kept": []}
    return syncsteps.remove_used(reads, link_data["rec"], keep_inside=[home])


def _check_record(home, link_data, progress, now):
    """Every check of the record, from the files read. Writes nothing."""
    rec = link_data["rec"]
    collection = syncids.parts_collection(rec)
    reads = [syncsteps.read_saved(path, collection=collection, allow_too_large=True) for path in progress["reads"]]
    docs = syncsteps.newest_by_id(reads)
    head_doc = docs.pop(syncids.HEAD_NAME, None)
    out = {"head": None, "head_version": None, "problems": False, "docs": docs}
    if head_doc is None:
        return out
    try:
        head = syncstate.check_head(head_doc["data"], rec, link_data["learner"]["created_at"])
    except syncpack.Damaged as exc:
        out.update(head_damaged=exc.problem, problems=True, head_version=head_doc["version"])
        return out
    version = head_doc["version"]
    listed = dict((name, (doc["version"], doc["data"])) for name, doc in docs.items())
    slot_docs = dict((name, doc["data"]) for name, doc in docs.items())
    parts = {"checked": 0, "passed": 0, "failed": [], "unchecked": []}
    events, history_read = [], True     # the history's events, and whether every week of it was read
    for key, entry in sorted(head["parts"].items()):
        parts["checked"] += 1
        logged = key.startswith(partkeys.LOG + "-")
        try:
            part = syncpack.unpack_part(rec, key, entry, slot_docs)
            parts["passed"] += 1
            if logged:
                events.extend(_events_of(part))
        except syncpack.Damaged as exc:
            history_read = history_read and not logged
            parts["failed"].append({"key": key, "what": syncpack.describe_key(key), "problem": exc.problem,
                                    "part": entry.get("pid")})
        except EttaError as exc:
            history_read = history_read and not logged
            parts["unchecked"].append({"key": key, "what": syncpack.describe_key(key), "reason": exc.message})
    kept = {"checked": 0, "passed": 0, "failed": []}
    try:
        for entry, _part, error in syncpack.iter_kept_cores(head, slot_docs):
            kept["checked"] += 1
            if error is None:
                kept["passed"] += 1
            else:
                kept["failed"].append({"date": entry.get("date"), "problem": error.problem, "part": entry.get("pid")})
    except EttaError as exc:
        kept["unchecked"] = exc.message
    slots = syncpack.slot_problems(head, dict((name, item[0]) for name, item in listed.items()))
    strays = syncpack.find_strays(head, listed)
    entry_doc = syncpack.entry_document(rec, head["learner"])
    usage = {"documents": len(docs) + 2,
             "bytes": sum(syncpack.document_size(doc["data"]) for doc in docs.values())
             + syncpack.document_size(head_doc["data"]) + syncpack.document_size(entry_doc),
             "head_plan": head["plan"], "head_version": version, "checked_at": clock.iso(now)}
    out.update(head=head, head_version=version, listed=listed, parts=parts, kept=kept, slots=slots, strays=strays,
               usage=usage, history=_history_report(events, head["seq"]) if history_read else None,
               problems=bool(parts["failed"] or kept["failed"] or slots["missing"] or slots["different"]))
    return out


def _events_of(part):
    """[(an event's number, whether it is a whole-state event)] of one unpacked history week."""
    found = []
    for item in part["files"]:
        found.extend((event["seq"], bool(event.get("full")))
                     for event in store.line_events(item["data"].split(b"\n")) if event is not None)
    return found


def _history_report(events, seq):
    """What the record's history holds, set against the record's last change `seq` (the head's):
    {"events", "short" (how many changes the newest event stops before the last one), "holes"
    (numbers skipped between two events that are both there, from the last whole-state event
    on, as store.check_history counts them)}. A history that starts late is not counted: a
    record whose early history was lost has one."""
    counts = store.history_counts(events, seq)
    return {"events": counts["events"], "short": max(0, seq - counts["newest"]), "holes": counts["holes"]}


def _finish_verify(home, link_data, progress, checked, surface, now):
    """End a check: remove the files read, write the strays for the next save, write a missing
    directory entry or else begin a repair when one can be made, keep the result in
    verify.json, and return the last step (a write step, or a ready step) with the report and
    the words for the learner."""
    rec = link_data["rec"]
    removed = _remove_reads(home, link_data, progress)
    head = checked["head"]
    report = {"head": None, "documents": None, "bytes": None, "parts": None, "kept_cores": None, "slots": None,
              "strays": None, "history": None, "repair": None, "cannot_repair": [], "checked_at": clock.iso(now),
              "rounds": progress["round"]}
    entry = progress.pop("entry", None) or {}
    tried = bool(((progress.get("result") or {}).get("entry") or {}).get("repair"))
    progress.update(phase=PHASE_DONE, reads=[], gets=[])
    if head is None:
        if checked.get("head_damaged"):
            report["head_damaged"] = checked["head_damaged"]
            say = ("The head of your shared record, the document that names every part, didn't pass its check, so "
                   "nothing else could be checked. Your folder is unchanged.")
        else:
            say = "The record page holds no saved record for this learner yet, so there is nothing to check."
        progress["result"] = report
        _write_verify(home, progress)
        return _printed(home, syncsteps.ready_step(), surface, verify=report, say=say, **removed)
    strays = checked["strays"]
    adoptable = syncpack.adoptable_strays(strays, checked["head_version"])
    report.update({
        "head": {"generation": head["gen"], "version": checked["head_version"], "saved_at": head["saved_at"]},
        "documents": checked["usage"]["documents"], "bytes": checked["usage"]["bytes"],
        "parts": checked["parts"], "kept_cores": checked["kept"], "slots": checked["slots"],
        "strays": {"found": len(strays), "adoptable": len(adoptable)}, "history": checked["history"],
    })
    _write_strays(home, rec, head, checked["head_version"], strays, now)
    progress["usage"] = checked["usage"]
    report["entry"] = {"found": bool(entry.get("found")), "repair": False}
    step = None if report["entry"]["found"] or tried else _entry_write(home, link_data, head, entry)
    if step is not None:
        # One write a check: a damaged part waits for the check this write names next.
        report["entry"]["repair"] = True
    else:
        repair, cannot = _repair(home, link_data, checked, now)
        report["cannot_repair"] = cannot
        step = syncsteps.ready_step()
        if repair is not None:
            report["repair"] = repair["report"]
            step = repair["step"]
    report["say"] = say = _verify_words(report, syncstate.working_copy_name(home) is not None)
    progress["result"] = report
    _write_verify(home, progress)
    return _printed(home, step, surface, verify=report, say=say, **removed)


def _entry_write(home, link_data, head, entry):
    """The write step that puts the learner's directory entry into the page, as a first save
    writes it, or None when it cannot be written without assuming a version. An entry that is
    not there is written create-only; one that is there but names another record or learner
    is written over at the version the read gave. The step's outcome is not reported: every
    way out of it names `sync verify`, and that check reads the entry again."""
    if entry.get("file") is not None and entry.get("version") is None:
        return None
    rec = link_data["rec"]
    text = syncpack.document_text(syncpack.entry_document(rec, head["learner"]))
    path = syncstate.write_out_file(home, ENTRY_REPAIR_FILE, text)
    expect = syncsteps.NEW if entry.get("version") is None else entry["version"]
    document = syncsteps.planned_document(syncids.entry_path(rec), path, expect, text)
    return syncsteps.write_step(link_data["slug"], [document], then=THEN_VERIFY_AGAIN,
                                if_refused=THEN_VERIFY_AGAIN, if_no_reply=THEN_VERIFY_AGAIN)


def _write_strays(home, rec, head, version, strays, now):
    """The strays in syncload's .etta-sync/strays.json, which the next save reads (section 2.6)."""
    out = {"app": "Etta", "kind": syncload.KIND_STRAYS, "format": syncload.FORMAT, "head_gen": head["gen"],
           "head_plan": head["plan"], "head_version": version, "strays": strays, "rec": rec,
           "found_at": clock.iso(now)}
    text = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    store.write_raw(home, syncload.STRAYS_PATH, text.encode("utf-8"), None)


def _repair(home, link_data, checked, now):
    """The repair save for damaged parts this folder holds intact, or None, and why each damaged
    part could not be repaired ([{"key", "what", "reason"}])."""
    damaged = [item["key"] for item in checked["parts"]["failed"]]
    if not damaged:
        return None, []
    head, version = checked["head"], checked["head_version"]

    def every(reason):
        """No repair, and the same reason for every damaged part."""
        return None, [{"key": key, "what": syncpack.describe_key(key), "reason": reason} for key in damaged]

    base = syncstate.read_base(home, damaged_as_missing=True)
    if base is None or base["version"] != version or base["head"]["plan"] != head["plan"]:
        return every("this folder does not hold the record's newest save; run `sync next` first, then `sync verify` "
                     "again")
    if syncstate.apply_pending(home) is not None:
        return every("a load is being moved into this folder; run `sync next` first")
    if syncstate.plan_outcome(home, base=base) == syncstate.OUTCOME_UNKNOWN:
        return every("an earlier save is waiting to be settled; run `sync next --check` first")
    step = syncstate.read_step(home, damaged_as_missing=True) or {}
    if isinstance(step.get("data"), dict) and not step["data"].get("finished"):
        return every("sync next is in the middle of a job; follow it to \"ready\" first")
    found = syncstate.scan(home, base=base)
    if found["unsaved"] or not found["trusted"]:
        return every("this folder has changes the record lacks; save them with `sync next` first")
    streams, cannot = _intact_streams(home, damaged, head, found)
    if not streams:
        return None, cannot
    limit = syncsteps.call_limit(link_data.get("call_limit"))
    advice = syncsave._advice(home, base)
    adopt = syncsave.adoptable(checked["strays"], head, version, advice["drop_free"])
    core = head["parts"].get(partkeys.CORE) or {}
    day = core.get("date") or head["saved_at"][:10]
    saved_at = clock.iso(now)
    made = syncpack.plan_save(head, version, streams, link_data["rec"], head["learner"], syncpack.new_plan_id(),
                              link_data["device"], saved_at, head["seq"], head["tip"], day=day,
                              open_list=head["open"], left_out=head["left_out"], drop_free=advice["drop_free"],
                              adopt=adopt, reuse=False, skip_unchanged=False,
                              call_documents=limit[syncsteps.LIMIT_DOCUMENTS], call_bytes=limit[syncsteps.LIMIT_BYTES])
    _free_at_listed_versions(made, head, streams, checked["listed"])
    syncstate.check_before_save(home, paths=[path for call in made["calls"] for path in call])
    syncstate.set_not_held(home, [key for key in base.get(syncids.BASE_NOT_HELD, []) if key not in streams])
    record = syncsave._write_documents(home, link_data, made, streams, found, [], limit, advice, saved_at, base)
    sent = syncsave._send(home, record, 0)
    documents = [{"path": item["path"], "expect_version": item["expect_version"]}
                 for call in record["calls"] for item in call["documents"]]
    report = {"keys": sorted(streams), "what": [syncpack.describe_key(key) for key in sorted(streams)],
              "plan": made["plan"], "calls": len(record["calls"]), "documents": documents,
              "freed": made["head"]["free"], "adopted": made["adopted"]}
    return {"step": sent["step"], "report": report}, cannot


_NOT_HELD_INTACT = "this folder does not hold exactly the files that part held"    # why a part is not repaired here


def _intact_streams(home, damaged, head, found):
    """Which damaged parts this folder holds intact: ({key: its files packed again}, [{"key",
    "what", "reason"}] for each part whose files here are not exactly the ones the part held)."""
    streams, cannot = {}, []
    for key in damaged:
        entry = head["parts"][key]
        files = found["parts"].get(key)
        stream = _same_stream(home, key, files, entry) if files else None
        if stream is None:
            cannot.append({"key": key, "what": syncpack.describe_key(key), "reason": _NOT_HELD_INTACT})
        else:
            streams[key] = stream
    return streams, cannot


def _same_stream(home, key, files, entry):
    """This folder's files of `key` packed again, when that gives exactly the stream the head
    names; else None."""
    for codec in syncpack.CODECS:
        try:
            stream = syncpack.pack_folder_part(home, key, files, codec=codec)
        except (EttaError, ValueError, ImportError):
            continue
        if stream["sha"] == entry.get("sha") and stream["files"] == entry.get("files"):
            return stream
    return None


def _free_at_listed_versions(made, head, streams, listed):
    """Put the damaged parts' slots into "free" at the versions the listing showed, leaving out any
    the listing did not return, and rebuild the head with its checksum."""
    damaged_slots = set(item[0] for key in streams for item in head["parts"][key]["slots"])
    new = made["head"]
    free = []
    for slot, version, gen in new["free"]:
        if slot in damaged_slots:
            if slot not in listed or listed[slot][0] is None:
                continue
            version = listed[slot][0]
        free.append([slot, version, gen])
    rebuilt = syncpack.make_head(new["rec"], new["learner"], new["gen"], new["plan"], new["device"], new["saved_at"],
                                 new["seq"], new["tip"], new["parts"], keep=new["keep"], free=free,
                                 chain=head["chain"], skill=new["skill"], open_list=new["open"],
                                 left_out=new["left_out"])
    text = syncpack.document_text(rebuilt)
    made.update(head=rebuilt, head_text=text, head_bytes=len(text),
                head_sha256=syncpack.sha256_hex(text.encode("ascii")))


# The learner's directory entry is not in the page (or names another record): the check writes
# it, and when the check before this one already tried, says that it could not.
_SAY_ENTRY_ADDED = ("Your record was missing from the page's list of learners, which a new device reads to find it, "
                    "so I'm adding it now.")
_SAY_ENTRY_MISSING = ("Your record is still missing from the page's list of learners, and I couldn't add it, so a new "
                      "device could not find your record: keep %s as your copy, and I'll check again later.")


def _passed_words(history):
    """The sentence for a record whose every part passed. Each part is checked against its own
    checksums, which cannot show that a change was never put into the history at all (work
    recorded into a week one device did not hold): the history's own numbering shows that, and
    the sentence then says so (`history` is _history_report's, or None when it was not read)."""
    gaps = []
    if history and history["short"]:
        gaps.append("stops %s short of your progress"
                    % ("1 change" if history["short"] == 1 else "%d changes" % history["short"]))
    if history and history["holes"]:
        gaps.append("has a gap of %s" % ("1 change" if history["holes"] == 1 else "%d changes" % history["holes"]))
    if not gaps:
        return "Every part of your shared record passed its check."
    return ("Every part of your shared record passed its check, but the history in it %s. Your plan and progress "
            "are whole; the history is what Etta would rebuild them from." % " and ".join(gaps))


def _verify_words(report, chat=False):
    """What to tell the learner about a check, in plain words. Every part is said to have passed
    only when every part was checked and passed. When a part cannot be repaired because this
    folder does not hold it, the words end with where it can be: a computer folder that does
    (`chat` says this folder is a chat's working copy)."""
    parts, kept, entry = report["parts"], report["kept_cores"], report["entry"]
    failed = [item["what"] for item in parts["failed"]]
    # What this device could not unpack (an xz part on a Python without lzma, or a part a newer
    # Etta wrote) was not checked: it is neither said to have passed nor called damaged.
    unchecked = [item["what"] for item in parts["unchecked"]]
    if kept.get("unchecked"):
        unchecked.append("the older copies of your progress kept in the record")
    words = []
    if not entry["found"]:
        words.append(_SAY_ENTRY_ADDED if entry["repair"]
                     else _SAY_ENTRY_MISSING % ("an export of your record" if chat else "this folder"))
    elif not failed and not kept["failed"] and not report["slots"]["missing"] and not unchecked:
        words.append(_passed_words(report["history"]))
    if failed:
        words.append("%s of your shared record didn't pass %s check: %s."
                     % ("One part" if len(failed) == 1 else "%d parts" % len(failed),
                        "its" if len(failed) == 1 else "their", _and(failed)))
    if unchecked:
        words.append("%s of your shared record could not be checked on this device: %s. %s"
                     % ("One part" if len(unchecked) == 1 else "%d parts" % len(unchecked), _and(unchecked),
                        parts["unchecked"][0]["reason"] if parts["unchecked"] else kept["unchecked"]))
        if not failed and parts["passed"]:
            words.append("The other part passed its check." if parts["passed"] == 1
                         else "The other %d parts passed their check." % parts["passed"])
    if report["repair"]:
        words.append("This folder holds %s intact, so I'm saving a fresh copy to your shared record."
                     % _and(report["repair"]["what"]))
    for item in report["cannot_repair"]:
        words.append("I can't repair %s from here: %s." % (item["what"], item["reason"]))
    if kept["failed"]:
        words.append("%d of the older copies of your progress kept in the record didn't pass their check; the "
                     "current one is fine." % len(kept["failed"]))
    if report["strays"]["adoptable"]:
        words.append("I found %d leftover %s from a save that never finished; the next save reuses %s."
                     % (report["strays"]["adoptable"], "document" if report["strays"]["adoptable"] == 1
                        else "documents", "it" if report["strays"]["adoptable"] == 1 else "them"))
    if any(item["reason"] == _NOT_HELD_INTACT for item in report["cannot_repair"]):
        words.append(syncload.SAY_REPAIR_ON_A_COMPUTER if chat else syncload.SAY_REPAIR_ON_ANOTHER)
    return " ".join(words)
