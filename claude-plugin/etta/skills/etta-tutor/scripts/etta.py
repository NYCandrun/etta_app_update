#!/usr/bin/env python3
"""Command line for the Etta tutor engine.

    python3 -B etta.py [--home DIR] [--now ISO] <command> ...

Every call prints exactly one JSON object:
  success                        {"ok": true, ...}                              exit 0
  a failure the tutor can fix    {"ok": false, "code", "message", "fix"}        exit 2
  anything unexpected            {"ok": false, "code": "E_INTERNAL", ...}       exit 1
A failure that comes after the command saved a change also carries "saved": true and
"saved_seq": the learner's record holds that change. An unexpected error names the engine's
line ("where") and the calls that led to it ("trace"), and keeps the whole traceback in
exports/etta-error-report.txt in the learner's folder ("report"). What every reply holds,
what a field's name means wherever it appears, and every error code are written down in
docs/design/REPLIES.md, which tests/test_cli.py holds every command's reply to.

Commands that change the learner's folder list the files they wrote under
"dirty" and the files they deleted under "removed" (paths relative to the
home), so a tutor working on a copy of the folder knows what to copy back
and what to delete.

This file only reads arguments and files, loads the learner's state and the
curriculum, calls one function in ettalib and prints what it returns. The
rules themselves live in ettalib.

The shared learner record (docs/design/SYNC.md). A folder can also be linked to
a record kept in a private page in the learner's Claude account; it is linked
when its .etta-sync/link.json exists. On a linked folder only:
  - a command that records a change (quiz record, quiz amend, quiz save, lesson done,
    project record, note, set, next when it adds or clears a request, placement skip and
    the placement quiz, import, rebuild --apply, and open when it records a curriculum
    upgrade) adds
    "sync": {"step": the write that saves it}; a step toward a recorded change
    (quiz new, quiz submit, quiz discard, lesson start, lesson notes, project brief,
    chart, dashboard) adds "sync": "later"; while an earlier save's outcome is unknown,
    either adds "sync": {"then": "sync next --check"}
  - open and status add "sync": {"linked", "unsaved", "unknown_outcome"}
  - the `sync` commands (sync next, status, page, link, unlink, sitting-file,
    adopt, verify) load and save the record one step at a time.
A folder that is not linked gets no "sync" field, and the sync modules are not
even imported for it: they are imported only for a linked folder or a `sync`
command, so a fault in them cannot reach a folder kept on its own.

What this file must never do: hold a rule of its own about mastery, scheduling, grading
or XP (those live in ettalib); print anything but the one JSON object (the text of
--help, which argparse prints itself, is the one exception); write or remove anything in
the skill's own folder; import a sync module at the top of the file.

Invariants a reviewer should hold it to:
  - `run` turns every outcome of a command into (exit code, object): an EttaError is
    exit 2, and any other error is exit 1 with the code E_INTERNAL, a reply that cannot be
    printed as JSON included (as_text);
  - a reply is printed with its keys in the order they were added, so the order in which
    a function builds its reply is part of what the tutor reads (status_payload and the
    functions that fill it are written with that in mind);
  - a fault while saving to the shared record never turns a command's own result into a
    failure (sync_reply, sync_brief);
  - the ettalib modules a command needs are imported inside the function that needs
    them, so a command loads only its own part of the engine.

Reading order: Call (what a command works with) and the file readers; status_payload
and the functions that fill it; then the commands in the groups the section headings
name (settings, commands that only read, commands that change the learner's folder, the
shared record, health checks); then build_parser, run, finish and main. A call starts
in main, at the very end.
"""

import argparse
import base64
import json
import math
import os
import sys
import traceback
import zlib

sys.dont_write_bytecode = True   # with or without -B, never write into the skill folder
# ettalib sits next to this file. Python normally puts the script's folder on the path, but
# not under -I or PYTHONSAFEPATH=1, so it is added here before anything is imported from it.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
SKILL_DIR = os.path.dirname(_HERE)    # the skill's own folder: never written to, never removed from

from ettalib import clock, curriculum, session, store  # noqa: E402
from ettalib import constants as C  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

QUIZ_STYLES = ("sheet", "one")
MATH_STYLES = ("latex", "plain")
UTC_OFFSET_RANGE = C.UTC_OFFSET_RANGE  # minutes east of UTC: UTC-12 to UTC+14 (the record's shape reads it too)
INTERESTS_KEPT = 8
LOCKED_PROJECTS_SHOWN = 5
ROWS_SHOWN = 20                       # differing concept ids listed by `rebuild`
NEXT_REVIEW_TITLES_SHOWN = 5          # concepts named in the status payload's next_review_due
NOW_YEARS = (1900, 9000)              # --now outside these leaves no room to add or subtract days
NOTHING = ("", "none", "null")        # how "no value" may be spelled for name, goal, target, tz

SETTING_KEYS = C.SETTING_KEYS         # what `set` changes under "settings" (the replay reads the same list)

# The shared learner record. These names are the sync modules' own, written out here so that
# reading the command line imports none of them (tests/test_cli_sync.py checks they agree).
SYNC_LINK_FILE = "link.json"                    # .etta-sync/link.json: this folder is linked
SYNC_SURFACES = ("code", "chat")                # --surface: Claude Code, or a claude.ai chat
SYNC_CHOICES = ("combine", "keep-shared", "keep-folder")   # --choose, when two histories differ
SYNC_KEEPS = ("folder", "shared")               # sync unlink --keep: which copy goes on
# Flags whose value may itself begin with "-" (a cursor, or the first line of the store's error):
# "--cursor -x" is read as "--cursor=-x", so a value like that never looks like a missing one.
SYNC_DASH_VALUES = ("--cursor", "--refused", "--saved", "--wrote", "--slug", "--record", "--page-link")
# Stored by earlier versions and now ignored: kept in the state, never shown or set.
RETIRED_SETTINGS = ("engine_profile",)
LEARNER_SETTINGS = C.LEARNER_SETTINGS                  # the learner fields init and set take
LEARNER_KEYS = LEARNER_SETTINGS                        # the learner fields the status payload shows
LEARNER_WORDS = ("name", "goal", "interests")          # the learner's own words: `set` reads them from a file
# Settings whose change alters how long the course takes: `set` returns the new pace.
PACE_SETTINGS = ("daily_goal_minutes", "days_per_week", "route", "target")


# --- one call ----------------------------------------------------------------------------

class Call:
    """What a command works with: its arguments, the time, the curriculum and, loaded when
    first asked for, the learner's home folder and state."""

    def __init__(self, args):
        self.args = args
        self.now = clock.now()
        self.cur = curriculum.default()
        self._home = find_home(args.home) if args.home else None
        self._state = None

    @property
    def has_home(self):
        """Whether --home was given. Nothing is loaded to answer."""
        return self._home is not None

    @property
    def home(self):
        """The learner's folder; E_NO_HOME when the command was run without --home."""
        if self._home is None:
            raise EttaError("E_NO_HOME", "This command needs --home, the learner's Etta folder.",
                            "Find it with: open (or open --root <the folder connected to the session>).")
        return self._home

    @property
    def state(self):
        """The learner's state, loaded from the home the first time it is asked for."""
        if self._state is None:
            self._state = store.load(self.home)
        return self._state

    @property
    def today(self):
        """The learner's local date, by the settings in their state."""
        return clock.today(self.state.get("settings"), self.now)

    def use(self, home, state=None):
        """Point this call at a home the command itself found or created (open, init)."""
        self._home, self._state = home, state

    def concept(self, words):
        """The concept id for a CONCEPT argument (an id, or a title typed as one or more words)."""
        return self.cur.resolve(" ".join(words))


def find_home(path):
    """The Etta home for a --home path: the folder itself, or its Etta subfolder when only
    that one holds the marker file."""
    path = os.path.abspath(path)
    inner = os.path.join(path, C.HOME_DIR_NAME)
    if not store.is_home(path) and store.is_home(inner):
        return inner
    return path


# --- reading the files the tutor writes --------------------------------------------------

def read_text(path):
    """The text of a file the tutor wrote ('-' reads standard input). One over
    C.TUTOR_FILE_MAX_BYTES is refused, and no more than that is read of it."""
    try:
        if path == "-":
            data = sys.stdin.buffer.read(C.TUTOR_FILE_MAX_BYTES + 1)
        else:
            with open(path, "rb") as handle:
                data = handle.read(C.TUTOR_FILE_MAX_BYTES + 1)
        if len(data) <= C.TUTOR_FILE_MAX_BYTES:
            return data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise EttaError("E_BAD_FILE", "Cannot read %s: %s." % (path, exc),
                        "Write the file (UTF-8) with a file-writing tool and pass its path.")
    raise EttaError("E_BAD_FILE", "%s is larger than %d KB, more than any file a command takes."
                    % (path, C.TUTOR_FILE_MAX_BYTES // 1000),
                    "Write a shorter file and pass its path. Nothing was changed.")


class _RepeatedKey(Exception):
    """A JSON object in a file gives one key twice."""


def _no_repeated_keys(pairs):
    """The object a JSON file gives, as json.loads would build it, unless a key comes twice:
    json.loads would keep the last value and drop the first without a word, so an answer or
    a judgment could be replaced unseen."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise _RepeatedKey(key)
        out[key] = value
    return out


def _repeated_key_error(path, exc):
    return EttaError("E_BAD_FILE", "%s gives the key %s more than once." % (path, json.dumps(str(exc))),
                     "Give each key one entry and run the command again. Nothing was changed.")


def read_json(path):
    """The JSON a file holds, made saveable; E_BAD_FILE when it cannot be read, is not valid
    JSON, gives one key of an object twice, or holds a number that is not finite."""
    text = read_text(path)
    try:
        data = saveable(json.loads(text, object_pairs_hook=_no_repeated_keys))
        found = _not_finite(data)
    except _RepeatedKey as exc:
        raise _repeated_key_error(path, exc)
    except (ValueError, RecursionError) as exc:
        raise EttaError("E_BAD_FILE", "%s is not valid JSON: %s." % (path, exc),
                        "Rewrite the file with a file-writing tool (not echo through the shell) "
                        "and run the command again.")
    if found is not None:
        place, number = found
        if len(place) > PLACE_SHOWN:        # deep inside lists: the end of the way there says enough
            place = "..." + place[-PLACE_SHOWN:]
        raise EttaError("E_BAD_FILE", "%s gives %s the value %s, which is not a number Etta can keep."
                        % (path, json.dumps(place) if place else "its one entry", json.dumps(number)),
                        "Give it an ordinary number (one as large as 1e999 is read as Infinity), or the text it "
                        "was meant to hold, and run the command again. Nothing was changed.")
    return data


PLACE_SHOWN = 80        # the most characters of a place in a file that an error's message shows


def _not_finite(value, place=""):
    """(where, the number) for the first number in what a JSON file gave that is not finite, or
    None: NaN, Infinity and -Infinity, which json.loads takes although JSON has no such
    values, and a number too large to hold, which it reads as Infinity. No file of the record
    can hold one (store._pretty_json), so a command that kept one stopped at its save. `where`
    is written as "judgments.q8.feedback" or "extra[1].x", and is empty for a file that is
    that one number."""
    if isinstance(value, float):
        return None if math.isfinite(value) else (place, value)
    if isinstance(value, dict):
        entries = ((("%s.%s" % (place, key)) if place else key, item) for key, item in value.items())
    elif isinstance(value, list):
        entries = (("%s[%d]" % (place, index), item) for index, item in enumerate(value))
    else:
        return None
    for where, item in entries:
        found = _not_finite(item, where)
        if found is not None:
            return found
    return None


def saveable(value):
    """`value` with every character UTF-8 cannot carry replaced by "?".

    A cut-off \\uXXXX escape in a JSON file (half of an emoji) or an odd byte in an argument
    arrives as a lone surrogate, and a state holding one could never be written to disk.
    """
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [saveable(item) for item in value]
    if isinstance(value, dict):
        return {saveable(key): saveable(item) for key, item in value.items()}
    return value


def read_words(path):
    """Free text from a file: a JSON string, a JSON object holding it under "text", "note" or
    "value", or simply the file's text."""
    text = read_text(path)
    try:
        data = saveable(json.loads(text, object_pairs_hook=_no_repeated_keys))
    except _RepeatedKey as exc:
        raise _repeated_key_error(path, exc)
    except (ValueError, RecursionError):
        return text.strip()
    if isinstance(data, dict):
        for key in ("text", "note", "value"):
            if key in data:
                data = data[key]
                break
    if isinstance(data, (dict, list)):
        raise EttaError("E_BAD_FILE", "%s does not hold a single piece of text." % path,
                        'Write {"text": "..."} or just the text itself.')
    return "" if data is None else str(data).strip()


def read_interests(path):
    """The learner's interests from a file: a JSON list of short texts, a JSON object holding
    that list under "interests" or "value", a single text, or a plain file with one interest
    on each line."""
    text = read_text(path)
    try:
        data = saveable(json.loads(text, object_pairs_hook=_no_repeated_keys))
    except _RepeatedKey as exc:
        raise _repeated_key_error(path, exc)
    except (ValueError, RecursionError):
        return text.splitlines()
    if isinstance(data, dict):
        for key in ("interests", "value"):
            if key in data:
                data = data[key]
                break
    if isinstance(data, str):
        return [data]
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise EttaError("E_BAD_FILE", "%s does not hold a list of interests." % path,
                        'Write a list of short texts, for example ["cycling", "chess"].')
    return data


# --- opening a home, and the status payload ----------------------------------------------

def status_payload(call):
    """What the tutor reads at the start of every sitting, and again at its end (`done_today`).

    The reply is printed in the order the keys are added here: the part every status has,
    then each optional part, present only when it has something to say.
    """
    from ettalib import gamify, projects, quizflow

    state, cur, today = call.state, call.cur, call.today
    learner = state.get("learner") or {}
    first_run = not (state.get("onboarding") or {}).get("complete")
    pending = quizflow.status(call.home, state, call.now)
    # A stray copy of a quiz that is already recorded is shown, to be cleared, but it is not
    # something to pick up again.
    resume = None if first_run else session.resume(
        state, cur, today, pending=None if pending.get("already_recorded") else pending)
    if "questions" in pending:
        pending["n"] = len(pending.pop("questions"))   # `quiz status` returns the questions themselves
    out = {
        "home": call.home,
        "first_run": first_run,
        "learner": {key: learner.get(key) for key in LEARNER_KEYS},
        "today": today.isoformat(),
        "settings": {key: value for key, value in (state.get("settings") or {}).items()
                     if key not in RETIRED_SETTINGS},
        "gamification": gamify.summary(state, today),
        "session": session.build(state, cur, today),
        "resume": resume,
        "pending_quiz": pending if pending["pending"] else None,
        "projects_available": [{"id": item["id"], "title": item["title"]}
                               for item in projects.available(state, cur, today)],
    }
    if pending.get("saved"):
        # An expired quiz is not one to pick up, but the answers saved for it are lost: said.
        out["expired_quiz"] = {key: value for key, value in pending.items() if key not in ("pending", "expired")}
        out["expired_quiz"]["quiz_id"] = pending["expired"]
    out.update(_learner_notes(learner))
    if not first_run:
        out["standing"] = standing(state, cur, today)
        out["milestone"] = session.milestone(state, cur, today)
    if first_quiz(state):
        out["first_quiz"] = True
    out.update(_review_outlook(state, cur, today))
    requests = request_entries(state, cur, today)
    if requests:
        out["requests"] = requests
    done = done_today(call)
    if done:
        out["done_today"] = done
    out.update(_recovery_notes(state))
    return out


def _learner_notes(learner):
    """The status payload's "notes" (the first C.NOTES_IN_STATUS, as text and date) and
    "preferences" (every one, as text). Each key is left out when there is nothing to show."""
    out = {}
    notes = [item for item in learner.get("notes") or [] if isinstance(item, dict)]
    if notes:
        out["notes"] = [{"text": item.get("text"), "date": item.get("date")}
                        for item in notes[:C.NOTES_IN_STATUS]]
    preferences = [item.get("text") for item in learner.get("preferences") or [] if isinstance(item, dict)]
    if preferences:
        out["preferences"] = preferences
    return out


def _review_outlook(state, cur, today):
    """The status payload's view of the review schedule, from the concepts quizzed at least once.

    "next_review": the first day after today with a review due, with the titles due then
    ("next_review_due", the first NEXT_REVIEW_TITLES_SHOWN in course order, and
    "next_review_due_more" for the rest); "due_now": how many reviews wait today. Each key
    is left out when there is nothing to show.
    """
    out = {}
    rows = {cid: row for cid, row in (state.get("concepts") or {}).items()
            if cur.has(cid) and isinstance(row, dict) and row.get("attempts") and row.get("due")}
    later = [str(row["due"]) for row in rows.values() if str(row["due"]) > today.isoformat()]
    if later:
        out["next_review"] = min(later)     # the first day after today with a review due
        due_then = sorted((cid for cid, row in rows.items() if str(row["due"]) == out["next_review"]),
                          key=cur.position)
        out["next_review_due"] = [cur.meta(cid)["title"] for cid in due_then[:NEXT_REVIEW_TITLES_SHOWN]]
        if len(due_then) > NEXT_REVIEW_TITLES_SHOWN:
            out["next_review_due_more"] = len(due_then) - NEXT_REVIEW_TITLES_SHOWN
    waiting = sum(1 for row in rows.values() if str(row["due"]) <= today.isoformat())
    if waiting:
        out["due_now"] = waiting            # reviews due today or earlier, not yet taken
    return out


def _recovery_notes(state):
    """What loading the state had to repair, for the status payload: each key only when set."""
    out = {}
    if state.get("_recovered_from"):
        out["recovered_from"] = state["_recovered_from"]
    if state.get("_log_gap"):
        out["log_gap"] = state["_log_gap"]     # changes the history holds but could not be applied
    if state.get("_log_missing"):
        # Rebuilt from a history with a hole in it: this many changes are in no copy read here.
        out["log_missing"] = state["_log_missing"]
    return out


def first_quiz(state):
    """True before the learner's first quiz of any kind: no concept quizzed, no test-out on
    record and no placement quiz taken (a skipped placement, or none yet, does not count).
    The tutor explains how to type math answers once, before that quiz."""
    from ettalib import placement
    if placement.placed(state):
        return False
    for row in (state.get("concepts") or {}).values():
        if not isinstance(row, dict):
            continue
        if row.get("attempts") or row.get("last_testout") or row.get("testouts"):
            return False
        if row.get("seeded_by") and row.get("seeded_by") != "placement":
            return False   # placed by a test-out that passed
    return True


def done_today(call):
    """What the learner did on their local today, for the end of a sitting, or None.

    {"quizzes": [{"title", "kind", "score"}] in the order taken; "concepts": each concept a
    quiz touched today, with its mastery (a percentage) at the start of the day and now;
    "completed": concepts completed today; "lessons": lessons finished today; "xp": XP
    earned today; "badges": badges earned today}. Empty parts are left out.
    """
    from ettalib import dashboard, gamify
    state, cur, today = call.state, call.cur, call.today
    day = today.isoformat()
    quizzes, start = [], {}
    for quiz_id in store.quiz_ids_on(call.home, today):
        try:
            record = store.load_quiz_record(call.home, quiz_id)
        except EttaError:
            continue     # listed but unreadable: a sandbox copy without that record
        taken = {"title": record.get("title"), "kind": record.get("kind")}
        score = record.get("score") if isinstance(record.get("score"), dict) else {}
        if isinstance(score.get("correct"), int) and isinstance(score.get("total"), int):
            taken["score"] = "%d of %d right" % (score["correct"], score["total"])
        quizzes.append(taken)
        parts = record.get("per_concept")
        if not isinstance(parts, dict):
            parts = {record["concept"]: record} if record.get("concept") else {}
        for cid, part in parts.items():
            before = part.get("before") if isinstance(part, dict) else None
            if cur.has(cid) and isinstance(before, dict) and cid not in start:
                start[cid] = before.get("mastery")    # the first quiz today shows the start of the day
    rows = state.get("concepts") or {}
    concepts = []
    for cid in sorted(start, key=cur.position):
        row = rows.get(cid) if isinstance(rows.get(cid), dict) else {}
        concepts.append({"title": cur.meta(cid)["title"],
                         "mastery_start": dashboard.mastery_percent(start[cid]),
                         "mastery_now": dashboard.mastery_percent(row.get("mastery"))})

    def titles_where(field):
        """Titles, in course order, of the concepts whose row carries today's date in `field`."""
        found = [cid for cid, row in rows.items()
                 if cur.has(cid) and isinstance(row, dict) and str(row.get(field) or "")[:10] == day]
        return [cur.meta(cid)["title"] for cid in sorted(found, key=cur.position)]

    out = {"quizzes": quizzes, "concepts": concepts, "completed": titles_where("completed_on"),
           "lessons": titles_where("lesson_done"), "xp": gamify.xp_on(state, today),
           "badges": [badge["name"] for badge in gamify.badges(state) if badge.get("earned") == day]}
    out = {key: value for key, value in out.items() if value}
    return out or None


def request_entries(state, cur, today):
    """The lessons and test-outs the learner asked to do next (`next`), in order, each with
    its title, kind, date and standing: "open"; "locked", with the titles it needs;
    "waiting for its check" (a placed prerequisite is checked first; the plan holds it); or
    "not in the plan", with why. A spent request (_request_spent) is left out."""
    out = []
    for request in state.get("requests") or []:
        if not isinstance(request, dict) or not cur.has(request.get("id")) or _request_spent(state, request):
            continue
        cid = request["id"]
        entry = {"id": cid, "title": cur.meta(cid)["title"], "kind": request.get("kind"),
                 "date": request.get("date")}
        entry.update(_request_standing(state, cur, request, today))
        out.append(entry)
    return out


def _request_standing(state, cur, request, today):
    """Where one request stands, by session.request_standing: {"standing": "open"};
    {"standing": "locked", "needs": [...]}, naming the subjects a test-out lies outside of or
    the concepts a lesson waits for; {"standing": "waiting for its check", "checks": [...]}
    for a lesson whose placed prerequisites the plan would still check first; or
    {"standing": "not in the plan", "why": ...} for a request the plan does not serve."""
    testout = request.get("kind") == "testout"
    standing, ids = session.request_standing(state, cur, request, today)
    if standing == "locked" and testout:
        names = {item["domain"]: item["display_name"] for item in cur.domains()}
        return {"standing": standing, "needs": [names.get(domain, domain) for domain in ids]}
    if standing == "locked":
        return {"standing": standing, "needs": [cur.meta(pid)["title"] for pid in ids]}
    if standing == "waiting for its check":
        return {"standing": standing, "checks": [cur.meta(pid)["title"] for pid in ids]}
    if standing == session.NOT_IN_PLAN:
        return {"standing": standing, "why": REQUEST_NOT_PLANNED["testout" if testout else "lesson"]}
    return {"standing": standing}


# Why the plan does not serve a request, by its kind (session.request_standing).
REQUEST_NOT_PLANNED = {
    "testout": "its lesson has begun, so the plan continues the lesson; quiz new still takes the test-out "
               "until the concept's first quiz is recorded",
    "lesson": "it has been quizzed or placed, so the plan brings it back as a review or a check, not as a "
              "new lesson; lesson start teaches it again and takes the request off the list",
}


def _request_spent(state, request):
    """A test-out request whose concept has since been quizzed: there is nothing left to
    test out of. It is not listed, not counted among the REQUESTS_KEPT, and leaves the
    stored list at the next change to it (a record from before such a request was removed
    when the quiz was recorded, or a quiz put back from another device)."""
    return request.get("kind") == "testout" and store.row(state, request.get("id"))["attempts"] > 0


def _requests_met(state, cur, reply, unquizzed):
    """The requests a quiz just recorded has met, each as {"id", "kind"}: a test-out request
    once its concept has a recorded quiz or its test-out was taken (pass or fail), and a
    lesson request when the quiz was the concept's first (`unquizzed`: the concepts with a
    lesson request that had no quiz before it), so that a request to be taught a concept
    again outlives its reviews."""
    concept = reply.get("concept") if isinstance(reply.get("concept"), dict) else {}
    taken = concept.get("id") if reply.get("kind") == "testout" else None
    met = []
    for item in state.get("requests") or []:
        if not isinstance(item, dict) or not cur.has(item.get("id")):
            continue
        cid, kind = item["id"], item.get("kind")
        quizzed = store.row(state, cid)["attempts"] > 0
        if (quizzed or cid == taken) if kind == "testout" else (quizzed and cid in unquizzed):
            if {"id": cid, "kind": kind} not in met:
                met.append({"id": cid, "kind": kind})
    return met


def standing(state, cur, today):
    """Completed and "placed, not yet checked" counts, overall and per subject (SPEC-2 3.6).

    `completed` includes the placed concepts; `placed` is how many of them no quiz
    has checked yet. Subjects with nothing completed are left out of `by_subject`.
    """
    statuses = session.statuses(state, cur, today)
    out = {"completed": 0, "placed": 0, "total": 0, "by_subject": []}
    per = {}
    for cid, info in statuses.items():
        tally = per.setdefault(cur.domain(cid), [0, 0, 0])
        tally[2] += 1
        out["total"] += 1
        if info["status"] == "completed":
            tally[0] += 1
            out["completed"] += 1
            if info["unverified"]:
                tally[1] += 1
                out["placed"] += 1
    for entry in cur.domains():
        completed, placed, total = per.get(entry["domain"], (0, 0, 0))
        if completed:
            out["by_subject"].append({"domain": entry["domain"], "completed": completed,
                                      "placed": placed, "total": total})
    return out


def with_upgrade(call, out):
    """`open` records a curriculum change it finds (SPEC-2 6); the files it wrote are reported.
    On a linked folder the reply also carries "sync": the brief of `sync_brief`, with the save
    of the change when one was recorded. While a load of the shared record is unfinished
    (RUN_WHILE_LOAD_UNFINISHED lets `open` run then) it records nothing."""
    # Not while a load of the shared record is half moved into the folder: nothing is saved
    # there until `sync next` has finished the move. The change stays waiting, and the next
    # `open` or saved change after that records it.
    saved = None if store.load_unfinished(call.home) else store.record_curriculum_upgrade(
        call.home, call.state, call.now)
    if saved:
        out["curriculum_upgrade"] = {key: saved[key] for key in ("from", "to", "concepts_kept")}
        out["dirty"] = saved["dirty"]
        out["removed"] = saved["removed"]
    if is_linked(call.home):
        # The brief is the folder as it stands when the reply is given: before the save the
        # step makes, whose outcome is not known until the tutor has made it.
        out["sync"] = sync_brief(call)
        field = sync_reply(call, recorded=True) if saved else None
        if isinstance(field, dict):
            out["sync"].update(field)
    return out


def cmd_open(call):
    """Find the learner's record and report its status.

    --home: that folder. --root (repeatable): those folders, their Etta subfolder
    and one level of subfolders. Neither: $ETTA_HOME, then the current folder (the
    same three places), then ~/Etta (store.find_homes).
    """
    roots = call.args.root or []
    if call.has_home and not roots:
        return with_upgrade(call, status_payload(call))
    looked_in = None
    if roots:
        for root in roots:
            if not os.path.isdir(root):
                raise EttaError("E_NO_FOLDER", "%s is not a folder." % root,
                                "Pass the path of a folder connected to this session.")
        homes = store.discover(roots)
        suggest = os.path.join(os.path.abspath(roots[0]), C.HOME_DIR_NAME)
    else:
        found = store.find_homes()
        homes, looked_in, suggest = found["homes"], found["looked_in"], found["suggest_home"]
    if len(homes) == 1:
        call.use(os.path.abspath(homes[0]["home"]))
        return with_upgrade(call, dict({"found": 1}, **status_payload(call)))
    if homes:
        out = {"found": len(homes), "homes": homes}
    else:
        out = {"found": 0, "suggest_home": suggest, "probe": store.probe(suggest)}
    if looked_in is not None:
        out["looked_in"] = looked_in
    return out


def cmd_init(call):
    """`init`: create a new home from the command line and the profile file, and report its
    first status. The settings and the profile are checked before the folder is probed or created.
    A time zone this machine does not know is refused, unless --utc-offset stands in for it
    (then it is a warning)."""
    args = call.args
    if not args.home:
        raise usage_error("init needs --home, the folder to create (usually <connected folder>/Etta)")
    home = os.path.abspath(args.home)
    cur = call.cur
    profile = read_json(args.profile_file) if args.profile_file else {}
    if not isinstance(profile, dict):
        raise EttaError("E_BAD_FILE", "The profile file must be a JSON object.",
                        'For example {"name": "Sam", "goal": "physics", "target": "astrophysics", '
                        '"interests": ["cycling"]}.')
    settings = {"daily_goal_minutes": clean_setting(cur, "daily_goal_minutes", args.goal_minutes),
                "days_per_week": clean_setting(cur, "days_per_week", args.days_per_week)}
    warnings = []
    if args.utc_offset is not None:
        settings["utc_offset_minutes"] = clean_setting(cur, "utc_offset_minutes", args.utc_offset)
    if args.tz:
        offset = zone_offset_minutes(args.tz, call.now)
        if offset is not None:
            settings["tz"] = args.tz
            settings.setdefault("utc_offset_minutes", offset)   # used where zone data is missing
        elif args.utc_offset is None:
            raise bad_zone(args.tz)
        else:
            warnings.append("The time zone %r is not known here; using --utc-offset instead." % args.tz)
    learner = {key: clean_setting(cur, key, profile_interests(profile, warnings) if key == "interests"
                                  else profile.get(key)) for key in LEARNER_SETTINGS}
    unknown = sorted(str(key) for key in profile if key not in LEARNER_SETTINGS)
    if unknown:
        warnings.append("The profile holds fields Etta does not keep: %s. It keeps: %s."
                        % (", ".join(unknown), ", ".join(LEARNER_SETTINGS)))

    probe = store.probe(home)
    if not probe["writable"]:
        raise EttaError("E_READONLY", "Cannot keep learner data in %s: %s." % (home, probe["detail"]),
                        "See \"Folder modes\" in references/storage.md, and tell the learner plainly.")
    state = store.init_home(home, settings, learner, call.now)
    call.use(home, state)
    out = dict({"created": True}, **status_payload(call))
    if warnings:
        out["warnings"] = warnings
    out["dirty"] = state["_dirty"]
    views = refresh_views(call, out)
    out["say"] = "Your progress is saved in the folder %s." % short_path(home)
    if views:
        out["say"] += " Open %s there any time to see it." % views
    out["say"] += (" Etta runs on Claude, so Claude reads the files in this folder during a session,"
                   " as it does any file you share.")
    out["pace"] = session.pace(state, cur)
    return out


def profile_interests(profile, warnings):
    """The interests a profile file gives, as the list `clean_setting` takes. Setup is not
    stopped for them: whatever is not kept as it was written is named in `warnings`, and
    `set interests` changes the list afterward."""
    given = profile.get("interests")
    change = "To change the list: set interests --file <file>."
    if given is None:
        return []
    if isinstance(given, str):
        if given.strip():
            warnings.append('The profile gave "interests" as text, not as a list: it was kept as one interest. '
                            + change)
        return [given]
    if not isinstance(given, list):
        warnings.append('The profile\'s "interests" must be a list of short texts; none were kept. '
                        "To add them: set interests --file <file>.")
        return []
    items = [str(item).strip() for item in given if str(item).strip()]
    if len(items) > INTERESTS_KEPT:
        warnings.append("The profile holds %d interests; the first %d are kept and these are not: %s. %s"
                        % (len(items), INTERESTS_KEPT, "; ".join(items[INTERESTS_KEPT:]), change))
    return items[:INTERESTS_KEPT]


def short_path(home):
    """The learner's folder as its last two parts ("Documents/Etta"): enough to find it,
    without the full path of a sandbox or another person's machine."""
    parts = [part for part in os.path.abspath(home).replace("\\", "/").split("/") if part]
    return "/".join(parts[-2:]) or home


def refresh_views(call, out):
    """Write dashboard.html and PROGRESS.md and add them to the reply's dirty list.

    Returns the dashboard's file name, or None when the pages could not be written: that is
    a warning, never a failure, because the record itself is already saved.
    """
    from ettalib import dashboard
    try:
        written = dashboard.generate(call.home, call.state, call.cur, call.today, now=call.now)
    except Exception as exc:   # a page that cannot be drawn must not undo a saved record
        out["warnings"] = list(out.get("warnings") or []) + [
            "dashboard.html and PROGRESS.md could not be written (%s: %s); run dashboard later."
            % (type(exc).__name__, exc)]
        return None
    dirty = list(out.get("dirty") or [])
    dirty.extend(rel for rel in written["dirty"] if rel not in dirty)
    out["dirty"] = dirty
    return dashboard.HTML_FILE


# --- settings ----------------------------------------------------------------------------

def clean_setting(cur, key, value):
    """The checked, stored form of one setting or learner field. EttaError E_BAD_SETTING if not allowed."""
    if key == "interests":
        return clean_interests(value)
    text = "" if value is None else str(value).strip()
    unset = text.lower() in NOTHING
    if key == "daily_goal_minutes":
        return one_of(key, whole_number(key, text), C.GOAL_CHOICES)
    if key == "new_concepts_per_session":
        return in_range(key, whole_number(key, text), C.NEW_PER_SESSION_RANGE)
    if key == "days_per_week":
        return in_range(key, whole_number(key, text), C.DAYS_PER_WEEK_RANGE)
    if key == "utc_offset_minutes":
        return in_range(key, whole_number(key, text), UTC_OFFSET_RANGE)
    if key == "quiz_style":
        return one_of(key, text, QUIZ_STYLES)
    if key == "math_style":
        return one_of(key, text, MATH_STYLES)
    if key == "route":
        return one_of(key, text, C.ROUTES)
    if key == "tz":
        if not unset and zone_offset_minutes(text, clock.now()) is None:
            raise bad_zone(text)
        return None if unset else text
    if key == "target":
        return None if unset else cur.resolve_domain(text)
    if key in ("name", "goal"):
        return None if unset else within(key, text, C.NAME_MAX_CHARS if key == "name" else C.GOAL_MAX_CHARS)
    raise EttaError("E_BAD_SETTING", "There is no setting called %r." % key,
                    "Settings: %s." % ", ".join(SETTING_KEYS + LEARNER_SETTINGS))


def clean_interests(items):
    """The stored list of interests: each a short text, blanks left out. A list longer than
    INTERESTS_KEPT, like an interest that is too long, is refused, never cut."""
    kept = [within("interest", str(item).strip(), C.NAME_MAX_CHARS) for item in items or [] if str(item).strip()]
    if len(kept) > INTERESTS_KEPT:
        raise EttaError("E_BAD_SETTING", "%d interests; at most %d are kept." % (len(kept), INTERESTS_KEPT),
                        "Choose the %d that matter most and run the command again. Nothing was changed."
                        % INTERESTS_KEPT)
    return kept


def within(field, text, limit):
    """`text` itself when it fits in `limit` characters; longer text is refused, never cut."""
    if len(text) > limit:
        raise EttaError("E_BAD_SETTING", "The %s is %d characters; at most %d are kept." % (field, len(text), limit),
                        "Shorten it and run the command again. Nothing was changed.")
    return text


def whole_number(key, text):
    """`text` as a whole number, or E_BAD_SETTING."""
    try:
        return int(text)
    except ValueError:
        raise EttaError("E_BAD_SETTING", "%s must be a whole number, not %r." % (key, text),
                        "Nothing was changed.")


def one_of(key, value, allowed):
    """`value` when it is one of `allowed`, or E_BAD_SETTING naming the choices."""
    if value not in allowed:
        raise EttaError("E_BAD_SETTING", "%s cannot be %r." % (key, value),
                        "Use one of: %s. Nothing was changed." % ", ".join(str(a) for a in allowed))
    return value


def in_range(key, value, limits):
    """`value` when it lies within `limits` (both ends allowed), or E_BAD_SETTING."""
    if not limits[0] <= value <= limits[1]:
        raise EttaError("E_BAD_SETTING", "%s cannot be %r." % (key, value),
                        "Use a whole number from %d to %d. Nothing was changed." % tuple(limits))
    return value


def zone_offset_minutes(name, now):
    """Minutes east of UTC right now in an IANA zone, or None if the zone cannot be used here."""
    if clock.ZoneInfo is None:
        return None
    try:
        return int(now.astimezone(clock.ZoneInfo(name)).utcoffset().total_seconds() // 60)
    except Exception:
        return None


def bad_zone(name):
    """The E_BAD_SETTING error for a time zone that cannot be used: one wording when this machine
    has no time-zone data at all, another when only this name is unknown."""
    if not zone_data():
        # No zone names work here at all (Python 3.8 has no zoneinfo; some systems have no tz data).
        return EttaError("E_BAD_SETTING", "This machine has no time-zone data, so %r cannot be used." % name,
                         "Pass --utc-offset <minutes east of UTC> instead (New York in winter is -300; "
                         "daylight saving will not be followed).")
    return EttaError("E_BAD_SETTING", "The time zone %r is not known on this machine." % name,
                     "Use an IANA name such as Europe/London, or give the offset instead: "
                     "minutes east of UTC (New York in winter is -300).")


def zone_data():
    """Can any IANA zone be looked up here? (UTC is in every copy of the data.)"""
    if clock.ZoneInfo is None:
        return False
    try:
        clock.ZoneInfo("UTC")
        return True
    except Exception:
        return False


def cmd_set(call):
    """`set KEY VALUE` or `set KEY --file FILE`: change one setting or learner field. A name, a
    goal and the interests are taken from a file only, and the interests are replaced as a
    whole list. Setting a time zone also stores its offset as it is now; setting an offset is
    refused while a stored time zone decides the local day."""
    args = call.args
    if args.key in LEARNER_WORDS and args.value is not None:
        # Learner-typed text never goes on the command line: a shell mangles math and quotes.
        raise usage_error("set %s takes its text from a file, never the command line" % args.key,
                          "Write the learner's words to a file, then: set %s --file <file>." % args.key)
    if (args.value is None) == (args.file is None):
        raise usage_error("set needs KEY and either VALUE or --file (learner-typed text goes in a file)")
    if args.file is None:
        raw = saveable(args.value)
    else:
        raw = read_interests(args.file) if args.key == "interests" else read_words(args.file)
    value = clean_setting(call.cur, args.key, raw)
    state = call.state
    zone = (state.get("settings") or {}).get("tz")
    if args.key == "utc_offset_minutes" and zone and zone_offset_minutes(zone, call.now) is not None:
        # The clock follows the zone name whenever it can be used here (clock._tzinfo), so the
        # offset would be stored and never read. Refuse it instead of reporting a change that
        # changes nothing. Where the name cannot be used here, the clock reads the offset, so
        # the offset is taken.
        raise EttaError("E_BAD_SETTING", "The time zone %r is set and decides the local day, so an offset "
                        "would change nothing." % zone,
                        "To change the zone: set tz <IANA name>. To use a fixed offset instead: "
                        "set tz none, then set utc_offset_minutes <n>. Nothing was changed.")
    section = "learner" if args.key in LEARNER_SETTINGS else "settings"
    state.setdefault(section, {})[args.key] = value
    if args.key == "tz" and value:
        state["settings"]["utc_offset_minutes"] = zone_offset_minutes(value, call.now)
    saved = store.commit(call.home, state, "setting", {"key": args.key, "value": value}, call.now)
    out = {"key": args.key, "value": value, "dirty": saved["dirty"], "removed": saved["removed"]}
    if args.key in PACE_SETTINGS:
        out["pace"] = session.pace(state, call.cur)
    return with_sync(call, out)


# --- commands that only read ---------------------------------------------------------------

def cmd_status(call):
    """`status`: the status payload, with the shared record's brief on a linked folder."""
    out = status_payload(call)
    if is_linked(call.home):
        out["sync"] = sync_brief(call)
    return out


def cmd_session(call):
    """`session`: today's plan; with --tomorrow, the next day's plan as the record stands now."""
    minutes = call.args.minutes
    if minutes is not None and minutes < 1:
        raise usage_error("--minutes must be 1 or more")
    domain = call.cur.resolve_domain(call.args.domain) if call.args.domain else None
    if not call.args.tomorrow:
        return session.build(call.state, call.cur, call.today, minutes=minutes, domain=domain)
    # Tomorrow's plan, read from the record as it stands: nothing is saved or logged.
    plan = session.build(call.state, call.cur, clock.add_days(call.today, 1), minutes=minutes, domain=domain)
    plan["note"] = ("This is tomorrow's plan as the record stands now; "
                    "anything still done today may change it.")
    return plan


def cmd_brief(call):
    """`brief CONCEPT --for PURPOSE`: what to know before teaching or quizzing a concept."""
    from ettalib import brief
    cid = call.concept(call.args.concept)
    before = call.cur.resolve(call.args.before) if call.args.before else None
    return brief.build(call.state, call.cur, cid, call.args.purpose, call.today, home=call.home,
                       for_concept=before)


def cmd_concept(call):
    """`concept`: a concept's curriculum record, with its prerequisites by title and what it
    leads to. Works without a home: then everything else a later concept needs counts as needed."""
    cur = call.cur
    record = cur.concept(call.concept(call.args.concept))

    def titled(ids):
        """[{"id", "title"}] for a list of concept ids."""
        return [{"id": cid, "title": cur.meta(cid)["title"]} for cid in ids]

    from ettalib import brief
    record["prerequisites"] = titled(record["prerequisites"])
    # What builds on it, and what else each of those needs; without a home, everything else is needed.
    state, today = (call.state, call.today) if call.has_home else ({}, clock.today(None, call.now))
    record["leads_to"] = brief.leads_to(state, cur, record["id"], today)
    return {"concept": record}


def cmd_outline(call):
    """A subject's modules and concepts. With a home, each concept's status in words, and
    its mastery as a percentage once it has been quizzed ("✓ Completed · 85%")."""
    from ettalib import dashboard
    cur = call.cur
    domain = cur.resolve_domain(call.args.domain)
    modules = cur.outline(domain, call.args.module)
    for module in modules:
        for concept in module["concepts"]:
            if concept.get("kind") == "concept":
                del concept["kind"]          # only bridge and capstone are worth the tokens
    if call.has_home:
        state, today = call.state, call.today
        rows = state.get("concepts") or {}
        ids = [concept["id"] for module in modules for concept in module["concepts"]]
        statuses = session.statuses(state, cur, today, ids=ids)
        for module in modules:
            for concept in module["concepts"]:
                info = statuses[concept["id"]]
                mark, word = dashboard.concept_label(info, rows.get(concept["id"]))
                if info["review_due"]:
                    word += ", " + dashboard.REVIEW_DUE
                concept["status"] = "%s %s" % (mark, word)
    names = {entry["domain"]: entry["display_name"] for entry in cur.domains()}
    return {"domain": domain, "builds_on": [names.get(d, d) for d in cur.domain_prereqs(domain)],
            "modules": modules}


def cmd_search(call):
    return {"results": call.cur.search(" ".join(call.args.text), domain=call.args.domain)}


def cmd_progress(call):
    """`progress`: the progress numbers for chat, with the pace toward the target."""
    from ettalib import dashboard
    out = dashboard.progress_summary(call.state, call.cur, call.today, home=call.home)
    out["pace"] = session.pace(call.state, call.cur)
    return out


def cmd_badges(call):
    """Every badge: earned ones with their date, the rest with what earns them and, for
    one earned by a count, how far along the learner is ("progress": "9 of 10")."""
    from ettalib import gamify
    listed = gamify.badges(call.state, call.cur, call.today)
    return {"earned": sum(1 for badge in listed if badge["earned"]), "total": len(listed),
            "badges": listed}


def cmd_forecast(call):
    """`forecast`: the reviews coming up over --days days, from 1 to C.FORECAST_MAX_DAYS. A
    number outside that is refused, not held to the nearest end."""
    days = call.args.days
    if not 1 <= days <= C.FORECAST_MAX_DAYS:
        raise usage_error("--days must be between 1 and %d" % C.FORECAST_MAX_DAYS)
    return {"forecast": session.forecast(call.state, call.cur, call.today, days)}


def cmd_mistakes(call):
    """Every kept mistake, newest first (READ ONLY): its date, concept, pattern, how often it
    happened and the tutor's note. A mistake with no pattern named shows its question, the
    answer given and the right answer instead, so it still reads as a mistake."""
    cur = call.cur
    only = cur.resolve(call.args.concept) if call.args.concept else None
    found = []
    for cid, row in (call.state.get("concepts") or {}).items():
        if not cur.has(cid) or not isinstance(row, dict) or (only and cid != only):
            continue
        for mistake in row.get("mistakes") or []:
            if not isinstance(mistake, dict):
                continue
            count = mistake.get("count")
            entry = {"date": mistake.get("date"), "concept": cur.meta(cid)["title"], "id": cid,
                     "pattern": mistake.get("pattern"),
                     "count": count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 1}
            if not entry["pattern"]:
                entry.update({key: mistake.get(key) for key in ("q", "a", "correct")})
            if mistake.get("note"):
                entry["note"] = mistake["note"]
            found.append(entry)
    found.sort(key=lambda entry: cur.position(entry["id"]))
    found.sort(key=lambda entry: str(entry["date"] or ""), reverse=True)
    return {"mistakes": found, "total": sum(entry["count"] for entry in found)}


def cmd_placement_probes(call):
    from ettalib import placement
    return {"probes": placement.probes(call.cur)}


def cmd_quiz_plan(call):
    from ettalib import quizflow
    return quizflow.plan(call.home, call.state, call.cur, call.args.kind, call.now)


def cmd_quiz_status(call):
    from ettalib import quizflow
    return quizflow.status(call.home, call.state, call.now)


def cmd_quiz_review(call):
    from ettalib import quizflow
    return quizflow.review(call.home, call.args.quiz_id)


def cmd_project_list(call):
    """`project list`: every project with --all; otherwise the open ones, how many are locked,
    and the few locked ones nearest to opening."""
    from ettalib import projects
    items = projects.listing(call.state, call.cur, call.today)
    if call.args.all:
        return {"projects": items}
    # Most projects are locked for most of the course: show the open ones and the nearest few.
    locked = sorted((item for item in items if item["status"] == "locked"),
                    key=lambda item: item["n_missing"])
    return {"projects": [item for item in items if item["status"] != "locked"],
            "locked": len(locked), "nearest_locked": locked[:LOCKED_PROJECTS_SHOWN]}


def cmd_curriculum_validate(call):
    """`curriculum validate`: the problems in the shipped data, with its identity and size."""
    problems = call.cur.validate()
    return dict({"valid": not problems, "problems": problems}, **curriculum_counts(call.cur))


def curriculum_counts(cur):
    """The shipped curriculum's identity and size, read from its data (never written in here)."""
    kinds = [cur.kind(cid) for cid in cur.ids()]
    return {"id": cur.curriculum_id, "version": cur.version, "subjects": len(cur.domains()),
            "concepts": len(kinds), "bridges": kinds.count("bridge"), "capstones": kinds.count("capstone"),
            "projects": len(cur.projects())}


# --- commands that change the learner's folder ---------------------------------------------

def cmd_lesson_start(call):
    from ettalib import lessons
    out = lessons.start(call.home, call.state, call.cur, call.concept(call.args.concept), call.now)
    return with_sync(call, out, recorded=False)


def cmd_lesson_done(call):
    """`lesson done`: a lesson has finished. --notes-file holds the notes as plain text, not JSON.
    A --rungs outside 0 to lessons.EXPLAIN_RUNGS_MAX is refused, so the record never holds a
    number the tutor did not send."""
    from ettalib import lessons
    args = call.args
    if not 0 <= args.rungs <= lessons.EXPLAIN_RUNGS_MAX:
        raise usage_error("--rungs must be between 0 and %d" % lessons.EXPLAIN_RUNGS_MAX)
    notes = read_text(args.notes_file) if args.notes_file else None
    out = lessons.done(call.home, call.state, call.cur, call.concept(args.concept), call.now,
                       rungs=args.rungs, worked=args.worked, notes_text=notes)
    return with_sync(call, out)


def cmd_lesson_notes(call):
    """`lesson notes`: replace a finished lesson's saved page with a corrected one. Nothing
    else changes and nothing is recorded, so the page goes with the next save."""
    from ettalib import lessons
    out = lessons.rewrite_notes(call.home, call.state, call.cur, call.concept(call.args.concept), call.now,
                                read_text(call.args.notes_file))
    return with_sync(call, out, recorded=False)


def cmd_note(call):
    """`note --file`: keep one observation about the learner, or with --preference something
    the learner asked for."""
    from ettalib import lessons
    return with_sync(call, lessons.add_note(call.home, call.state, read_words(call.args.file), call.now,
                                            preference=call.args.preference))


def cmd_next(call):
    """What the learner agreed to do next: `next <concept>` asks for its lesson (`--testout`:
    a test-out on it), `next` alone lists what is asked for, `next --clear` empties the list.
    The plan serves these before course order; one leaves the list when its lesson starts
    or the quiz that meets it is recorded (cmd_quiz_record)."""
    args = call.args
    state, cur, today = call.state, call.cur, call.today
    requests = [item for item in state.get("requests") or []
                if isinstance(item, dict) and not _request_spent(state, item)]
    if args.clear:
        if args.concept or args.testout:
            raise usage_error("next --clear takes no concept")
        state["requests"] = []
        saved = store.commit(call.home, state, "requests_cleared", {"n": len(requests)}, call.now)
        return with_sync(call, {"cleared": len(requests), "requests": [],
                                "dirty": saved["dirty"], "removed": saved["removed"]})
    if not args.concept:
        if args.testout:
            raise usage_error("next --testout needs a concept", "next <concept> --testout")
        return {"requests": request_entries(state, cur, today)}
    cid = call.concept(args.concept)
    kind = "testout" if args.testout else "lesson"
    if any(item.get("id") == cid and item.get("kind") == kind for item in requests):
        return {"added": False, "requests": request_entries(state, cur, today)}   # asked for already
    if kind == "testout" and store.row(state, cid)["attempts"] > 0:
        raise EttaError("E_ALREADY_ATTEMPTED",
                        "%s has already been quizzed, so there is nothing to test out of." % cur.meta(cid)["title"],
                        "Ask for its lesson instead (next %s), or take its review when the plan holds it." % cid)
    if len(requests) >= C.REQUESTS_KEPT:
        raise EttaError("E_USAGE",
                        "%d requests are already waiting; at most %d are kept." % (len(requests), C.REQUESTS_KEPT),
                        "Take one of them first, or start the list again with next --clear "
                        "and ask for the ones that matter most. Nothing was changed.")
    entry = {"id": cid, "kind": kind, "date": today.isoformat()}
    state["requests"] = requests + [entry]
    saved = store.commit(call.home, state, "request", dict(entry), call.now)
    return with_sync(call, {"added": True, "requests": request_entries(state, cur, today),
                            "dirty": saved["dirty"], "removed": saved["removed"]})


def cmd_placement_skip(call):
    from ettalib import placement
    return with_sync(call, placement.skip(call.home, call.state, call.cur, call.now))


def cmd_quiz_new(call):
    """Seal a quiz, then remove the file it came from: that file holds the answer key, and
    some hosts show the learner what a tool wrote. Only a scratch file is removed; one in the
    learner's folder or the skill's folder is refused before anything is sealed. A quiz that
    draws a warning is refused, and its file kept, unless --accept-warnings is given."""
    from ettalib import quizflow
    args = call.args
    removable = input_to_remove(call, args.file)
    cid = call.concept(args.concept) if args.concept and args.kind != "placement" else None
    out = quizflow.new(call.home, call.state, call.cur, cid, args.kind, read_json(args.file), call.now,
                       accept_warnings=args.accept_warnings)
    out["input_removed"] = False
    if removable:
        try:
            os.remove(removable)
            out["input_removed"] = True
        except OSError as exc:
            out.setdefault("warnings", []).append(
                "The quiz file %s holds the answer key and could not be removed (%s): delete it."
                % (args.file, exc.strerror or exc))
    return with_sync(call, out, recorded=False)


def input_to_remove(call, path):
    """The path of the tutor's input file, to be removed once it has served (None for
    standard input). Refused (E_BAD_FILE) when the file lies in the learner's Etta folder
    or in the skill's folder: the engine never deletes anything there."""
    if path == "-":
        return None
    def real(where):
        """The real path of `where`, links resolved, in the form two paths are compared in."""
        return os.path.normcase(os.path.realpath(where))
    entry = os.path.join(real(os.path.dirname(os.path.abspath(path))), os.path.normcase(os.path.basename(path)))
    places = ((real(call.home), "the learner's Etta folder"), (real(SKILL_DIR), "the skill's folder"))
    for target in (entry, real(path)):
        for root, name in places:
            if target == root or target.startswith(root.rstrip(os.sep) + os.sep):
                raise EttaError("E_BAD_FILE",
                                "%s is inside %s. A quiz file holds the answer key and is removed "
                                "once sealed, and nothing there is ever removed." % (path, name),
                                "Write the quiz file to a scratch folder outside the Etta folder "
                                "and the skill, then run quiz new again.")
    return path


def cmd_quiz_submit(call):
    """`quiz submit`: take in the learner's answers. With neither --file nor --blank-rest it takes
    in nothing and shows the judging lists for the answers already in."""
    from ettalib import quizflow
    args = call.args
    if not args.file and not args.blank_rest:
        # No new answers: show the tutor's judging lists for the answers already in.
        return with_sync(call, quizflow.judging(call.home, call.state, call.now), recorded=False)
    answers = read_json(args.file) if args.file else {}
    out = quizflow.submit(call.home, call.state, call.cur, answers, call.now, blank_rest=args.blank_rest)
    return with_sync(call, out, recorded=False)


def cmd_quiz_save(call):
    """Keep the answers given so far when the learner has to stop partway through a quiz."""
    from ettalib import quizflow
    # Recorded for the shared record: a learner who stops partway may continue from another
    # device, so the open quiz and its saved answers are saved now, not with the next change.
    return with_sync(call, quizflow.save(call.home, call.state, read_json(call.args.file), call.now))


def cmd_quiz_record(call):
    """`quiz record`: grade and save the submitted quiz. A test-out the learner had asked for
    (`next --testout`) leaves the list of requests in the quiz's own save (quizflow). A
    request the quiz has met another way (see _requests_met) leaves the list here, in a
    commit of its own whose files are added to the reply's."""
    from ettalib import lessons, quizflow
    args = call.args
    judgments = read_json(args.file) if args.file else None
    unquizzed = [item.get("id") for item in call.state.get("requests") or []
                 if isinstance(item, dict) and call.cur.has(item.get("id"))
                 and store.row(call.state, item["id"])["attempts"] == 0]
    out = quizflow.record(call.home, call.state, call.cur, judgments, args.felt, call.now)
    for met in _requests_met(call.state, call.cur, out, unquizzed):
        # A test-out the learner asked for has been taken, pass or fail, or the concept has
        # its first quiz another way: the request leaves the list.
        lessons.drop_request(call.state, met["id"], met["kind"])
        saved = store.commit(call.home, call.state, "request_met", met, call.now)
        out["dirty"] = list(out.get("dirty") or []) + [rel for rel in saved["dirty"]
                                                       if rel not in (out.get("dirty") or [])]
        out["removed"] = list(out.get("removed") or []) + saved["removed"]
    return with_sync(call, out)


def cmd_quiz_discard(call):
    from ettalib import quizflow
    return with_sync(call, quizflow.discard(call.home, call.state, call.now), recorded=False)


def cmd_quiz_amend(call):
    from ettalib import quizflow
    args = call.args
    return with_sync(call, quizflow.amend(call.home, call.state, call.cur, args.quiz_id, read_json(args.file),
                                          call.now))


def cmd_chart(call):
    from ettalib import chart
    return with_sync(call, chart.make(call.home, read_json(call.args.file), call.args.name), recorded=False)


def cmd_dashboard(call):
    from ettalib import dashboard
    return with_sync(call, dashboard.generate(call.home, call.state, call.cur, call.today, now=call.now),
                     recorded=False)


def cmd_project_brief(call):
    from ettalib import projects
    return with_sync(call, projects.brief(call.home, call.state, call.cur, call.args.pid, call.now), recorded=False)


def cmd_project_record(call):
    from ettalib import projects
    args = call.args
    return with_sync(call, projects.record(call.home, call.state, call.cur, args.pid, read_json(args.file), call.now))


def cmd_export(call):
    from ettalib import transfer
    return transfer.export_bundle(call.home, call.state, call.now)


def cmd_import(call):
    """`import FILE`: a dry run, or with --apply the restore itself. Only an import that was
    applied is a change to save to the shared record."""
    from ettalib import transfer
    out = transfer.import_bundle(call.home, call.args.file, apply=call.args.apply, now=call.now, cur=call.cur)
    return with_sync(call, out) if out.get("applied") else out


def cmd_rebuild(call):
    """Work the state out again from the history log and compare it with the snapshot.

    With --apply the snapshot is replaced by what the log gives, when the log holds everything
    the snapshot does. A log with a hole in it (doctor's history_holes) is mended instead: the
    record is kept as it stands and saved to the log as one whole-state event (_mend_history)."""
    current = call.state
    try:
        rebuilt = store.rebuild(call.home)
    except EttaError as exc:
        if exc.code != "E_STATE_UNRECOVERABLE":
            raise
        rebuilt = {"seq": -1}     # no log here at all: a sandbox copy before its first save
    skip = ("seq", "updated_at", "concepts")
    sections = sorted(key for key in set(current) | set(rebuilt)
                      if not key.startswith("_") and key not in skip
                      and current.get(key) != rebuilt.get(key))
    old_rows, new_rows = current.get("concepts") or {}, rebuilt.get("concepts") or {}
    cur = call.cur
    # Curriculum order; ids this curriculum does not know (kept from an older one) last.
    rows = sorted((cid for cid in set(old_rows) | set(new_rows) if old_rows.get(cid) != new_rows.get(cid)),
                  key=lambda cid: (not cur.has(cid), cur.position(cid) if cur.has(cid) else 0, cid))
    out = {"identical": not sections and not rows, "sections_that_differ": sections,
           "concepts_that_differ": len(rows), "concept_ids": rows[:ROWS_SHOWN], "applied": False}

    # The log is only the better copy when it holds everything the snapshot does. A sandbox
    # copy carries one day of it, and a change whose history line was never copied back
    # leaves it short: replaying such a log would throw the learner's progress away.
    ahead = max(0, int(current.get("seq") or 0) - int(rebuilt.get("seq") or 0))
    missing = int(rebuilt.get("_log_missing") or 0)
    if ahead or missing:
        out["log_incomplete"] = {"snapshot_ahead_by": ahead, "missing_events": missing}
        out["note"] = "The history log here holds less than the snapshot, so the snapshot is the copy to trust."
        if ahead:
            out["note"] += " The next saved change records the whole state in the log."
    holes = _holes_to_mend(call.home, current)
    if holes:
        if call.args.apply:
            return _mend_history(call, out, holes)
        out["note"] = (out.get("note", "") + " The log skips changes between entries it holds. If no fuller copy "
                       "of history/ exists to put back, rebuild --apply keeps the record as it stands and writes "
                       "the whole of it to the log as one entry.").strip()
    if ahead or missing:
        if call.args.apply and not out["identical"]:
            raise EttaError("E_LOG_INCOMPLETE",
                            "The history log here is missing %d change(s) the snapshot holds, so "
                            "rebuilding from it would lose progress." % (ahead + missing),
                            "Nothing was changed. Keep the snapshot and continue. If the snapshot "
                            "itself is wrong, restore a file from backups/ or an export instead.")
    if call.args.apply and not out["identical"]:
        payload = {"sections": sections, "concepts": len(rows)}
        saved = store.commit(call.home, rebuilt, "rebuild", payload, call.now)
        out["dirty"], out["removed"] = saved["dirty"], saved["removed"]
        out["applied"] = True
        with_sync(call, out)
    return out


def _holes_to_mend(home, state):
    """The holes in this folder's history that `rebuild --apply` mends (store.history_holes),
    or an empty list: there are none, or the folder's link marks a week of the history as not
    held, which explains them, and bringing that week in is what fills them."""
    from ettalib import transfer
    holes = store.history_holes(home)
    if holes and transfer.record_check(home, state)["history_not_held"]:
        return []
    return holes


def _mend_history(call, out, holes):
    """`rebuild --apply` in a folder whose history has holes: the reply `out` with what was done.

    Nothing can bring the lost entries back, and rebuilding from such a log would lose what
    they changed. So the record is kept as it stands and saved once more, as a "rebuild" event
    that holds the whole state: from that entry on the history can rebuild the record again,
    and doctor finds no hole. "history_mended" says which changes' entries are lost
    ("lost_changes", and "numbers": each run as [first, last], the first ROWS_SHOWN of them)
    and, under "say", what that means for the record, in words to relay."""
    state = call.state
    lost = sum(last - first + 1 for first, last in holes)
    say = ("The history has lost its entries for %d change%s, and they cannot be recovered from this folder."
           % (lost, "" if lost == 1 else "s"))
    gap = state.get("_log_gap")
    if gap:
        say += (" The record was recovered at the hole, so what the %d change(s) after it did is not in the "
                "record." % gap["unapplied"])
    elif state.get("_log_missing") or state.get("_recovered_from") == "history":
        say += (" The record was rebuilt from that history, so what those changes did is not in the record, "
                "and it may show less than the learner did.")
    else:
        say += " The record itself was not affected and holds what they did; only the history's account of them is gone."
    say += (" The whole record as it stands is now written to the history as one entry, so the history can "
            "rebuild it from here on.")
    state["_history_behind"] = True         # the save writes a whole-state event
    # The event is the one a rebuild that replaces nothing would write: no section of the record changed.
    saved = store.commit(call.home, state, "rebuild", {"sections": [], "concepts": 0}, call.now)
    out["dirty"], out["removed"] = saved["dirty"], saved["removed"]
    out["applied"] = True
    out["history_mended"] = {"lost_changes": lost, "numbers": holes[:ROWS_SHOWN], "say": say}
    return with_sync(call, out)


# --- the shared learner record (docs/design/SYNC.md) ----------------------------------------
#
# Everything below imports ettalib.sync or ettalib.synccmds inside a function, and only for a
# linked folder or a `sync` command (section 1.2 of the design).

def is_linked(home):
    """Whether this folder is linked to a shared record: its .etta-sync/link.json exists."""
    return bool(home) and os.path.isfile(os.path.join(home, store.SYNC_DIR, SYNC_LINK_FILE))


def with_sync(call, out, recorded=True):
    """A command's reply with the "sync" field of section 5.2, on a linked folder only.

    `recorded` True: the command recorded a change, and the field is {"step": the write that
    saves it} (or "later" when nothing needs saving). False: a step toward a recorded change,
    whose files go with the next save, and the field is "later". While an earlier save's outcome
    is unknown, either is {"then": "sync next --check"}; while a sitting set aside is still to
    be replayed, a recorded change's is {"then": "sync next"}. A folder that is not linked gets
    no field, and nothing of the sync modules is imported for it.

    Each command's handler decides which of these it is. A new command has to decide too:
    tests/test_cli_sync.py lists every command with its decision (OFFERED) and fails for a
    command that is not listed there."""
    if not is_linked(call._home):
        return out
    field = sync_reply(call, recorded)
    if field is not None:
        out["sync"] = field
    return out


def sync_reply(call, recorded):
    """ettalib.sync.reply_field for this folder. The command has already done its work, so a
    fault in saving it must not turn its reply into a failure: a bug comes back as
    {"error": ...} inside the field, beside the command's own result."""
    try:
        from ettalib import sync
        return sync.reply_field(call._home, recorded=recorded, now=call.now, cur=call.cur)
    except Exception as exc:
        return {"error": internal_error(exc, SYNC_BUG_FIX, call)}


def sync_brief(call):
    """open's and status's "sync" field on a linked folder: {"linked", "unsaved", "unknown_outcome"}
    (section 5.4). A damaged link or a fault comes back inside the field, so the learner's
    status is still shown."""
    try:
        from ettalib import sync
        brief = sync.status_brief(call._home)
    except EttaError as exc:
        return {"linked": True, "error": exc.to_dict()}
    except Exception as exc:
        return {"linked": True, "error": internal_error(exc, SYNC_BUG_FIX, call)}
    return brief if brief is not None else {"linked": False}


SYNC_BUG_FIX = ("The command's own result above is safe in the learner's folder; only saving it to the shared "
                "record failed, because of a bug in the skill's scripts. Run `sync next --check` to try the save "
                "again. If that fails too, tell the learner their shared record is not up to date, run doctor, "
                "and do not invent what the engine would have said.")


def cmd_sync_next(call):
    """`sync next`: the next step of loading or saving the shared record (section 5.1)."""
    from ettalib import sync
    args = call.args
    return sync.next_step(home=call._home, start=args.start, surface=args.surface, slug=args.slug, root=args.root,
                          record=args.record, saved=args.saved, cursor=args.cursor, wrote=args.wrote, call=args.call,
                          refused=args.refused, lost=args.lost, check=args.check, closing=args.closing,
                          now=call.now, cur=call.cur)


def cmd_sync_status(call):
    from ettalib import synccmds
    return synccmds.status(call.home, now=call.now)


def cmd_sync_page(call):
    from ettalib import synccmds
    return synccmds.page(call.home, name_file=call.args.name_file)


def cmd_sync_link(call):
    """`sync link`. Its --home is taken exactly as given: with --record it may name a missing or
    empty folder for a whole copy of the record (move 3 of section 1.3), so the Etta subfolder of
    a folder is never looked for here."""
    from ettalib import synccmds
    args = call.args
    home = os.path.abspath(args.home) if args.home else None
    return synccmds.link(home, args.slug, new=args.new, record=args.record, choose=args.choose,
                         surface=args.surface, page_link=args.page_link, now=call.now, cur=call.cur)


def cmd_sync_unlink(call):
    from ettalib import synccmds
    return synccmds.unlink(call.home, keep=call.args.keep, surface=call.args.surface, now=call.now, cur=call.cur)


def cmd_sync_sitting_file(call):
    from ettalib import synccmds
    return synccmds.sitting_file(call.home, now=call.now)


def cmd_sync_adopt(call):
    from ettalib import synccmds
    args = call.args
    return synccmds.adopt(call.home, args.file, choose=args.choose, surface=args.surface, now=call.now,
                          cur=call.cur)


def cmd_sync_verify(call):
    from ettalib import synccmds
    args = call.args
    return synccmds.verify(call.home, saved=args.saved, cursor=args.cursor, surface=args.surface, now=call.now)


def sync_checks(home):
    """selfcheck's known answers for the shared record's code, for a linked folder only."""
    from ettalib import partkeys, syncpack, syncstate

    def round_trip():
        """Pack one small file as a part of the shared record, unpack it by hand, and compare."""
        data = "selfcheck \u03c0\n".encode("utf-8")
        path = "charts/selfcheck.svg"
        stream = syncpack.pack_files(partkeys.CHARTS, [{"path": path, "data": data, "mtime_ns": 1}])
        packed = base64.b64decode(stream["text"])
        if stream["codec"] == syncpack.XZ:
            import lzma
            raw = lzma.decompress(packed)
        else:
            raw = zlib.decompress(packed)
        files = syncpack.read_stream(partkeys.CHARTS, raw)["files"]
        return [(item["path"], item["data"], item["mtime_ns"]) for item in files] == [(path, data, "1")]

    return [
        ("shared record: a part packs and reads back byte for byte", round_trip),
        ("shared record: this folder's link reads back", lambda: syncstate.read_link(home) is not None),
    ]


# --- health checks -------------------------------------------------------------------------

def cmd_doctor(call):
    """Is the environment able to run Etta, and is this learner's folder healthy?

    The folder is healthy only when every check ran and found nothing wrong: it can be written
    to, the state loaded as it was saved, the quiz in progress (if any) can be read, no two
    events share a number, the history has no hole, every quiz record in the folder can be
    read, no quiz's files are behind its record, and the safety copies it holds are not all
    unreadable. What the folder merely does not hold (a working copy) is reported and is not
    a fault."""
    from ettalib import quizflow, transfer
    cur = call.cur
    shipped = curriculum_counts(cur)
    shipped["problems"] = cur.validate()
    shipped["matches_engine"] = (shipped["id"], shipped["version"]) == (C.CURRICULUM_ID, C.CURRICULUM_VERSION)
    out = {"python": "%d.%d.%d" % sys.version_info[:3],
           "python_ok": sys.version_info >= (3, 8),
           "skill_version": C.SKILL_VERSION,
           "modules": {name: can_import(name) for name in ("zoneinfo", "zlib")},
           "time_zones_known": zone_offset_minutes("Europe/London", call.now) is not None,
           "curriculum": shipped}
    out["healthy"] = bool(out["python_ok"] and not shipped["problems"] and shipped["matches_engine"])
    if not call.has_home:
        return out
    home = call.home
    # Each check runs on its own: one that fails is a finding (checks_failed), and the checks
    # after it still report.
    failed = []
    report = dict({"path": home}, **(_doctor_check(failed, "writable", lambda: store.probe(home)) or {}))
    state = _report_state(call, report)
    check = _doctor_check(failed, "record_files", lambda: transfer.record_check(home, state)) or {}
    _report_history(report, check, state is not None)
    repeated = _doctor_check(failed, "duplicate_seqs", lambda: store.repeated_seqs(home))
    if repeated:
        # Two commands saved at once: the second may have lost the first one's change.
        report["duplicate_seqs"] = repeated[:ROWS_SHOWN]
    _report_quiz_records(report, check)
    behind = _doctor_check(failed, "quiz_files_behind", lambda: quizflow.records_behind(home))
    if behind:
        # A correction or relabel was saved, and the quiz's record file could not be written
        # then: the record file and the learner's report still show the earlier result.
        report["quiz_files_behind"] = {
            "count": len(behind), "quizzes": behind[:ROWS_SHOWN],
            "note": "Each of these changes is in the learner's record, but the quiz's own record file and "
                    "report could not be written when it was saved. Send the same quiz amend again, on "
                    "its own and exactly as before: it writes the two files and saves nothing twice."}
    no_copy = _report_safety_copies(report, _doctor_check(failed, "safety_copies",
                                                          lambda: store.safety_copies(home)))
    if failed:
        report["checks_failed"] = failed
    out["home"] = report
    pending = report.get("pending_quiz")
    out["healthy"] = bool(out["healthy"] and report.get("writable") and report.get("state") == "ok"
                          and not report.get("duplicate_seqs") and not report.get("quiz_files_behind")
                          and not report.get("history_holes") and not report.get("quiz_records_unreadable")
                          and not report.get("state_problems")
                          and not (isinstance(pending, dict) and pending.get("damaged")) and not no_copy
                          and not failed)
    return out


def _report_safety_copies(report, copies):
    """Add to doctor's `report` what store.safety_copies found (`copies`, None when that check
    failed): "safety_copies", the previous snapshot and the daily backups as they read now.
    Returns True when the folder holds such copies and none of them can be read, which makes
    it unhealthy and adds a "note". A folder that holds none (a new one, a working copy) is
    reported and is not a fault."""
    if not copies:
        return False
    report["safety_copies"] = copies
    held = copies["backups"] or copies["previous_snapshot"] != "missing"
    if not held or copies["usable"]:
        return False
    copies["note"] = ("None of the safety copies in this folder (state.json.bak, backups/) can be read, so "
                      "the history is the only fallback if state.json is damaged. The learner's record "
                      "itself is not affected. The next saved change writes state.json.bak again; if a "
                      "save then warns that a safety copy could not be written, check the folder, and "
                      "offer an export to keep somewhere else.")
    return True


def _doctor_check(failed, name, check):
    """What one of doctor's checks returns. A check that fails, with an error of any kind, is
    added to `failed` as {"check": name, "error"} and gives None: doctor is the command run
    when something is wrong, so it reports what it could not check and carries on."""
    try:
        return check()
    except Exception as exc:   # any failure is a finding, not the end of the report
        failed.append({"check": name, "error": _error_words(exc)})
        return None


def _error_words(exc):
    """An error in one line: an engine error's code and message, or the kind of error and what it said."""
    if isinstance(exc, EttaError):
        return "%s: %s" % (exc.code, exc.message)
    return "%s: %s" % (type(exc).__name__, exc)


def _report_history(report, check, state_known):
    """Add to doctor's `report` what transfer.record_check (`check`) found of the history:
    "history_events", the lines that read as events, and, each only when there is something
    to say, "history_unreadable_lines", "history_missing" and "history_holes". Only holes make
    the folder unhealthy: an unreadable line is what a save that was cut off leaves behind,
    and a history that starts late or stops early is what a working copy holds. A week of
    history that the folder's link marks as not held explains a hole, so none is reported.
    `state_known` False (no state could be loaded): what is missing cannot be counted."""
    history = check.get("history")
    if not history:
        return
    report["history_events"] = history["events"]
    if history["unreadable_lines"]:
        report["history_unreadable_lines"] = history["unreadable_lines"]
    if history["missing"] and state_known:
        report["history_missing"] = history["missing"]
    if history["holes"] and not check.get("history_not_held"):
        report["history_holes"] = {
            "count": history["holes"],
            "note": "The history log skips this many changes between entries it does hold: a line was lost "
                    "or damaged. The learner's record itself (state.json) is not affected; the history is "
                    "its last fallback. If a fuller copy of history/ exists (another device, a cloud "
                    "drive's copy, an earlier complete export), put the missing day file back and run "
                    "doctor again. Otherwise run rebuild --apply: it keeps the record as it stands, writes "
                    "the whole of it to the history as one entry so that the history is whole from there "
                    "on, and names the changes whose entries are lost. Nothing more is lost."}


def _report_quiz_records(report, check):
    """Add to doctor's `report` what transfer.record_check (`check`) found of the quiz records:
    "quiz_records_missing", a count for information (a working copy holds only the records it
    needs), and "quiz_records_unreadable", which makes the folder unhealthy."""
    if check.get("quiz_records_missing"):
        report["quiz_records_missing"] = len(check["quiz_records_missing"])
    unreadable = check.get("quiz_records_unreadable")
    if unreadable:
        report["quiz_records_unreadable"] = {
            "count": len(unreadable), "quizzes": unreadable[:ROWS_SHOWN],
            "note": "Each of these quiz records is in the folder but cannot be read (a file cut short or "
                    "damaged), so quiz review and quiz amend cannot use it, and an export is not complete. "
                    "The learner's progress and schedule are not affected. To repair one, put its copy "
                    "from an earlier complete export (unzip the export and copy that one file) or from "
                    "another device in its place, then run doctor again."}


def _report_state(call, report):
    """Add to doctor's `report` what the learner's saved state says of itself: "state" ("ok",
    or how it was recovered), its seq and curriculum, the fields that hold the wrong kind of
    value ("state_problems", which makes the folder unhealthy; nothing is repaired), a pending
    curriculum upgrade, concepts this curriculum does not know, and the quiz in progress.

    A state that cannot be loaded, or a quiz in progress that cannot be read, puts the error's
    code and message under "state"; so does an error nobody expected, as E_INTERNAL. What was
    added before the error stays in the report. Returns the state, or None when it could not
    be loaded.
    """
    from ettalib import quizflow
    cur, home = call.cur, call.home
    state = None
    try:
        state = call.state
        recovered = state.get("_recovered_from")
        report["state"] = "recovered from " + recovered if recovered else "ok"
        if state.get("_log_missing"):
            report["state"] += " (the log it was rebuilt from has lost %d change(s))" % state["_log_missing"]
        if state.get("_log_gap"):
            gap = state["_log_gap"]
            report["state"] = ("recovered with a hole in the history log: %d change(s) after seq %d "
                               "could not be applied" % (gap["unapplied"], gap["after_seq"]))
        report["seq"] = state["seq"]
        report["curriculum"] = state.get("curriculum")
        wrong = store.wrong_kinds(state)
        if wrong:
            report["state_problems"] = {
                "count": len(wrong), "fields": wrong[:ROWS_SHOWN],
                "note": "Each of these fields holds the wrong kind of value. Nothing was changed. A setting is "
                        "put right by setting it again; for anything else, tell the learner and do not edit "
                        "the file."}
        if state.get("_curriculum_changed"):
            report["curriculum_upgrade"] = "pending: the next saved change (or open) records it"
        unknown = sorted(cid for cid in (state.get("concepts") or {}) if not cur.has(cid))
        if unknown:
            report["unknown_concepts"] = {"count": len(unknown), "ids": unknown[:ROWS_SHOWN],
                                          "note": "kept from another curriculum version; ignored"}
        pending = quizflow.status(home, state, call.now)
        pending.pop("questions", None)
        report["pending_quiz"] = pending
    except EttaError as exc:
        report["state"] = _error_words(exc)
    except Exception as exc:   # doctor reports a fault it meets; it does not stop at it
        report["state"] = "E_INTERNAL: " + _error_words(exc)
    return state


def can_import(name):
    """Whether the module called `name` can be imported here."""
    try:
        __import__(name)
        return True
    except Exception:
        return False


def cmd_selfcheck(call):
    """A few known answers from each part of the engine: a quick test that the install is whole."""
    from ettalib import mastery, mathq, plotexpr, sm2
    checks = [
        ("curriculum data is valid", lambda: call.cur.validate() == []),
        ("answers: 1/2 equals 0.5", lambda: mathq.compare("1/2", ["0.5"]) == "correct"),
        ("answers: an unreadable answer is uncertain", lambda: mathq.compare("2x+1", ["3"]) == "uncertain"),
        ("mastery: ten right answers, two of them transfer, is 1.0",
         lambda: mastery.composite([1] * 8 + [3, 3]) == 1.0),
        ("schedule: first interval grows from 1 to %d days" % C.FIRST_GROWTH_DAYS,
         lambda: sm2.grow(1, C.EASE_DEFAULT) == C.FIRST_GROWTH_DAYS),
        ("charts: -x^2 at 3 is -9", lambda: plotexpr.compile("-x^2")(3) == -9),
        ("sealing a quiz key round-trips", lambda: store.unseal(store.seal({"a": [1, "\u03c0"]})) == {"a": [1, "\u03c0"]}),
    ]
    if call.has_home and is_linked(call.home):
        try:
            checks += sync_checks(call.home)
        except Exception as exc:
            checks.append(("shared record: its code loads (%s: %s)" % (type(exc).__name__, exc), lambda: False))
    results = []
    for name, check in checks:
        try:
            passed = bool(check())
        except Exception as exc:
            passed = False
            name += " (%s: %s)" % (type(exc).__name__, exc)
        results.append({"check": name, "passed": passed})
    return {"passed": all(item["passed"] for item in results), "checks": results}


# --- the command line ----------------------------------------------------------------------

class Parser(argparse.ArgumentParser):
    """An argument parser whose mistakes come out as the same JSON errors as everything else."""

    def error(self, message):
        """Raise argparse's message as E_USAGE, with the command's usage line as the fix."""
        raise usage_error(message, " ".join(self.format_usage().split()))


def usage_error(message, usage=None):
    """The E_USAGE error for a wrong command line (returned, for the caller to raise)."""
    return EttaError("E_USAGE", "Wrong command line: %s." % message,
                     usage or "See \"Running the engine\" in SKILL.md.")


def build_parser():
    """The parser for the whole command line. Each command sets `handler` to the cmd_ function
    that runs it; the commands are added in the order `--help` lists them."""
    # --home and --now are accepted before or after the command; SUPPRESS keeps a
    # value given before the command from being overwritten by the default after it.
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--home", default=argparse.SUPPRESS)
    shared.add_argument("--now", default=argparse.SUPPRESS)

    parser = Parser(prog="etta.py", description="The Etta tutor engine.")
    parser.add_argument("--home", help="the learner's Etta folder")
    parser.add_argument("--now", help="pretend the time is this ISO date-time (tests)")
    commands = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    def add(group, name, handler, text):
        """Add the command `name` to `group`, to be run by `handler`."""
        sub = group.add_parser(name, parents=[shared], help=text)
        sub.set_defaults(handler=handler)
        return sub

    def group(name, text):
        """Add a command that has actions of its own (quiz new, sync next); returns where they are added."""
        sub = commands.add_parser(name, parents=[shared], help=text)
        return sub.add_subparsers(dest="action", metavar="<action>", required=True)

    sub = add(commands, "open", cmd_open, "find the learner's home and report its status")
    sub.add_argument("--root", action="append")
    sub = add(commands, "init", cmd_init, "create a new home")
    sub.add_argument("--goal-minutes", type=int, default=C.GOAL_DEFAULT)
    sub.add_argument("--tz")
    sub.add_argument("--utc-offset", type=int)
    sub.add_argument("--days-per-week", type=int, default=C.DAYS_PER_WEEK_DEFAULT)
    sub.add_argument("--profile-file")
    add(commands, "status", cmd_status, "where the learner stands today")
    sub = add(commands, "session", cmd_session, "today's study plan")
    sub.add_argument("--minutes", type=int)
    sub.add_argument("--domain", help="new concepts from this subject only (reviews still come first)")
    sub.add_argument("--tomorrow", action="store_true", help="tomorrow's plan as the record stands now (saves nothing)")
    sub = add(commands, "brief", cmd_brief, "what to know before teaching or quizzing a concept")
    sub.add_argument("concept", nargs="+")
    sub.add_argument("--for", dest="purpose", required=True)
    sub.add_argument("--before", help="with --for check: the concept the check comes before")
    sub = add(commands, "concept", cmd_concept, "a concept's curriculum record")
    sub.add_argument("concept", nargs="+")
    sub = add(commands, "outline", cmd_outline, "the modules and concepts of a domain")
    sub.add_argument("domain")
    sub.add_argument("--module")
    sub = add(commands, "search", cmd_search, "find concepts by words")
    sub.add_argument("text", nargs="+")
    sub.add_argument("--domain")

    lesson = group("lesson", "lesson start | lesson done | lesson notes")
    sub = add(lesson, "start", cmd_lesson_start, "a lesson has begun")
    sub.add_argument("concept", nargs="+")
    sub = add(lesson, "done", cmd_lesson_done, "a lesson has finished")
    sub.add_argument("concept", nargs="+")
    sub.add_argument("--rungs", type=int, default=0)
    sub.add_argument("--worked")
    sub.add_argument("--notes-file")
    sub = add(lesson, "notes", cmd_lesson_notes, "correct a finished lesson's saved page")
    sub.add_argument("concept", nargs="+")
    sub.add_argument("--notes-file", required=True)
    sub = add(commands, "note", cmd_note, "keep one observation about the learner")
    sub.add_argument("--file", required=True)
    sub.add_argument("--preference", action="store_true",
                     help="something the learner asked for, kept apart from the notes")
    sub = add(commands, "next", cmd_next, "what the learner agreed to do next")
    sub.add_argument("concept", nargs="*")
    sub.add_argument("--testout", action="store_true", help="a test-out on the concept, not its lesson")
    sub.add_argument("--clear", action="store_true", help="empty the list")
    sub = add(commands, "mistakes", cmd_mistakes, "every kept mistake, newest first")
    sub.add_argument("--concept")

    placement = group("placement", "placement probes | placement skip")
    add(placement, "probes", cmd_placement_probes, "the concepts to ask one question each about")
    add(placement, "skip", cmd_placement_skip, "start from the beginning")

    quiz = group("quiz", "quiz plan | new | status | save | submit | record | discard | review | amend")
    sub = add(quiz, "plan", cmd_quiz_plan, "choose the concepts of a mixed or milestone sheet")
    sub.add_argument("--kind", required=True, choices=("mixed", "milestone"))
    sub = add(quiz, "new", cmd_quiz_new, "seal a quiz the tutor wrote")
    sub.add_argument("concept", nargs="*")
    sub.add_argument("--kind", required=True, choices=sorted(C.QUIZ_KINDS))
    sub.add_argument("--file", required=True)
    sub.add_argument("--accept-warnings", action="store_true")
    add(quiz, "status", cmd_quiz_status, "the quiz in progress")
    sub = add(quiz, "save", cmd_quiz_save, "keep the answers given so far")
    sub.add_argument("--file", required=True)
    sub = add(quiz, "submit", cmd_quiz_submit, "the learner's answers to the whole quiz")
    sub.add_argument("--file")
    sub.add_argument("--blank-rest", action="store_true")
    sub = add(quiz, "record", cmd_quiz_record, "grade and save the submitted quiz")
    sub.add_argument("--file")
    sub.add_argument("--felt", choices=("hard", "ok"))
    add(quiz, "discard", cmd_quiz_discard, "drop the quiz in progress")
    sub = add(quiz, "review", cmd_quiz_review, "a recorded quiz again")
    sub.add_argument("quiz_id")
    sub = add(quiz, "amend", cmd_quiz_amend, "correct a recorded result")
    sub.add_argument("quiz_id")
    sub.add_argument("--file", required=True)

    sub = add(commands, "chart", cmd_chart, "draw a chart into the learner's folder")
    sub.add_argument("--file", required=True)
    sub.add_argument("--name")
    add(commands, "progress", cmd_progress, "progress numbers for chat")
    add(commands, "badges", cmd_badges, "badges earned and still to earn")
    add(commands, "dashboard", cmd_dashboard, "write dashboard.html and PROGRESS.md")
    sub = add(commands, "forecast", cmd_forecast, "reviews coming up")
    sub.add_argument("--days", type=int, default=C.FORECAST_DEFAULT_DAYS)

    project = group("project", "project list | brief | record")
    sub = add(project, "list", cmd_project_list, "projects and their status")
    sub.add_argument("--all", action="store_true")
    sub = add(project, "brief", cmd_project_brief, "write a project's brief")
    sub.add_argument("pid")
    sub = add(project, "record", cmd_project_record, "save a project evaluation")
    sub.add_argument("pid")
    sub.add_argument("--file", required=True)

    sub = add(commands, "set", cmd_set, "change a setting")
    sub.add_argument("key")
    sub.add_argument("value", nargs="?")
    sub.add_argument("--file")
    add(commands, "export", cmd_export, "write an export file")
    sub = add(commands, "import", cmd_import, "restore an export file into a fresh home")
    sub.add_argument("file")
    sub.add_argument("--apply", action="store_true")
    sub = add(commands, "rebuild", cmd_rebuild, "rebuild the state from the history log")
    sub.add_argument("--apply", action="store_true")
    add(commands, "doctor", cmd_doctor, "environment and data health")
    add(commands, "selfcheck", cmd_selfcheck, "quick test of the installed engine")

    curriculum_group = group("curriculum", "curriculum validate")
    add(curriculum_group, "validate", cmd_curriculum_validate, "check the shipped curriculum data")

    sync_group = group("sync", "sync next | status | page | link | unlink | sitting-file | adopt | verify")
    sub = add(sync_group, "next", cmd_sync_next, "the next step of loading or saving the shared record")
    sub.add_argument("--start", action="store_true", help="begin a sitting: load the record, then save")
    sub.add_argument("--surface", choices=SYNC_SURFACES)
    sub.add_argument("--slug", help="with --start: the record page's slug")
    sub.add_argument("--root", help="with --start and --slug: where a chat keeps its working copies")
    sub.add_argument("--record", help="with --start: the learner's record id")
    sub.add_argument("--saved", help="the file a read saved, or none")
    sub.add_argument("--cursor", help="with --saved: the next page's cursor the read gave")
    sub.add_argument("--wrote", help="the version the write's reply gave for the head")
    sub.add_argument("--call", help="with --wrote: the call the write step named")
    sub.add_argument("--refused", help="the first line of the store's error")
    sub.add_argument("--lost", action="store_true", help="the write's reply never came")
    sub.add_argument("--check", action="store_true", help="settle a save whose outcome is not known")
    sub.add_argument("--closing", action="store_true", help="save what is left and close the sitting")
    add(sync_group, "status", cmd_sync_status, "this folder's link to the shared record")
    sub = add(sync_group, "page", cmd_sync_page, "write the record's page, to publish")
    sub.add_argument("--name-file", help="a file holding the learner's name")
    sub = add(sync_group, "link", cmd_sync_link, "link this folder to the shared record")
    sub.add_argument("--slug", help="the record page's slug")
    sub.add_argument("--new", action="store_true", help="a new record in the page")
    sub.add_argument("--record", help="the learner's record id in the page")
    sub.add_argument("--choose", choices=SYNC_CHOICES)
    sub.add_argument("--page-link", help="the record page's link, kept for sync status")
    sub.add_argument("--surface", choices=SYNC_SURFACES)
    sub = add(sync_group, "unlink", cmd_sync_unlink, "stop keeping this folder and the shared record in step")
    sub.add_argument("--keep", choices=SYNC_KEEPS)
    sub.add_argument("--surface", choices=SYNC_SURFACES)
    add(sync_group, "sitting-file", cmd_sync_sitting_file, "the work the shared record lacks, as a file")
    sub = add(sync_group, "adopt", cmd_sync_adopt, "bring a sitting file or an export onto the shared record")
    sub.add_argument("--file", help="the sitting file or export")
    sub.add_argument("--choose", choices=SYNC_CHOICES)
    sub.add_argument("--surface", choices=SYNC_SURFACES)
    sub = add(sync_group, "verify", cmd_sync_verify, "check every part of the shared record")
    sub.add_argument("--saved", help="the file a read saved, or none")
    sub.add_argument("--cursor", help="with --saved: the next page's cursor the read gave")
    sub.add_argument("--surface", choices=SYNC_SURFACES)
    return parser


def dash_values(argv, parser):
    """argv with "--flag value" written "--flag=value" for the flags of SYNC_DASH_VALUES whose value
    begins with "-" and is not itself an option: a cursor or an error's first line may begin with
    "-", and argparse would otherwise take it for a missing value."""
    options = set()

    def collect(where):
        """Add to `options` every option string of a parser and of its subcommands."""
        for action in where._actions:
            options.update(action.option_strings)
            if isinstance(action, argparse._SubParsersAction):
                for sub in action.choices.values():
                    collect(sub)
    collect(parser)
    out, index = [], 0
    while index < len(argv):
        item = argv[index]
        if item in SYNC_DASH_VALUES and index + 1 < len(argv) and argv[index + 1].startswith("-") \
                and argv[index + 1] not in options:
            out.append("%s=%s" % (item, argv[index + 1]))
            index += 2
            continue
        out.append(item)
        index += 1
    return out


# A load of the shared record that stopped while its files were being moved into the folder
# leaves this marker (the sync modules' own names again, see SYNC_LINK_FILE; store keeps them,
# since every save asks the same question). Only these commands may run before the move is
# finished: `sync` finishes it, `open` finds the folder and begins every sitting, and doctor
# and selfcheck are the health checks. None of them saves anything to the record meanwhile.
SYNC_APPLY_FILE = store.SYNC_APPLY_FILE
SYNC_LOAD_UNFINISHED = store.SYNC_LOAD_UNFINISHED
RUN_WHILE_LOAD_UNFINISHED = ("sync", "open", "doctor", "selfcheck")


def refuse_while_load_unfinished(call):
    """E_SYNC_LOAD_UNFINISHED for every command but RUN_WHILE_LOAD_UNFINISHED while
    .etta-sync/apply.json exists: the folder then holds some files of the record being loaded
    and some of what it had before. What a command recorded there would be written over when
    `sync next` finishes the move, with nothing said, and what it read would be a mix of the
    two. This looks only for the file (store.refuse_while_load_unfinished), so no sync module
    is imported for any folder."""
    if not call.has_home or call.args.command in RUN_WHILE_LOAD_UNFINISHED:
        return
    store.refuse_while_load_unfinished(call._home)


# The commands that write in the learner's folder. `run` holds the folder's lock for the whole
# of each (store.writer): from before the record is read to the command's last write, so two of
# them never overlap and one that is refused (E_BUSY) has read and written nothing. Some write
# only when asked to (import and rebuild without --apply, next with no concept); they hold the
# lock all the same. Two commands that write are not listed: `init` makes its folder, and `open`
# finds its folder and saves at most a curriculum upgrade, under the lock of that one save.
# Every other command only reads, and takes no lock. tests/test_audit_store.py lists every
# command with its kind. One file is written by a command of either kind, outside the lock: the
# report an unexpected error leaves in exports/ (keep_error_report), which is no part of the record.
WRITERS = (
    cmd_lesson_start, cmd_lesson_done, cmd_lesson_notes, cmd_note, cmd_next, cmd_placement_skip,
    cmd_quiz_plan, cmd_quiz_new, cmd_quiz_save, cmd_quiz_submit, cmd_quiz_record, cmd_quiz_discard, cmd_quiz_amend,
    cmd_chart, cmd_dashboard, cmd_project_brief, cmd_project_record,
    cmd_set, cmd_export, cmd_import, cmd_rebuild,
    cmd_sync_next, cmd_sync_page, cmd_sync_link, cmd_sync_unlink, cmd_sync_sitting_file, cmd_sync_adopt,
    cmd_sync_verify,
)


def folder_to_lock(call):
    """The folder whose lock `run` holds for the whole of this command, or None: the command
    only reads (it is not one of WRITERS), or it was given no folder.

    A `sync` command holds the lock only in a folder that holds .etta-sync/ (it is linked, or a
    record is being loaded into it) and, for `sync link`, in one that holds a record to link: a
    folder that is not linked is never touched by the sync commands, by a lock file either.
    `sync link` takes its --home exactly as given (cmd_sync_link)."""
    handler = call.args.handler
    if handler not in WRITERS or not call.has_home:
        return None
    if call.args.command != "sync":
        return call._home
    home = os.path.abspath(call.args.home) if handler is cmd_sync_link else call._home
    if os.path.lexists(os.path.join(home, store.SYNC_DIR)) or (handler is cmd_sync_link and store.is_home(home)):
        return home
    return None


def refuse_older_record(call):
    """E_OLDER_SCHEMA for every command but the two health checks when the folder's record is in
    a data format older than this version reads (store.refuse_older_schema). Such a record is
    refused whole: no command reads a file of it or writes into its folder, whether or not the
    command loads the state. `doctor` still answers, and says why the state does not load."""
    if call.has_home and call.args.command not in ("doctor", "selfcheck"):
        store.refuse_older_schema(call._home)


# What an unexpected error (a bug) tells the tutor to do: when the command had saved nothing,
# when it had saved nothing and was given a file (a value of the wrong kind in a file the tutor
# wrote is the likeliest cause, and a corrected file is taken), and when the fault came after
# its save.
BUG_FIX = ("This is a bug in the skill's scripts. Run doctor and tell the learner; do not invent what the engine "
           "would have said.")
BUG_WITH_FILE_FIX = ("This is a bug in the skill's scripts, and something in the file this command was given may "
                     "have set it off: a value of the wrong kind, such as a list where a word belongs. The "
                     "learner's record was not changed, so a quiz in progress is still open. Look the file "
                     "over, correct it and run the command once more. If it stops again, run doctor and tell "
                     "the learner; do not invent what the engine would have said.")
BUG_AFTER_SAVE_FIX = ("This is a bug in the skill's scripts, and it came after the change was saved: the learner's "
                      "record holds it (\"saved\": true). Do not send the command again. Read back what was saved "
                      "with status, or with quiz review <quiz id> for a quiz, and tell the learner what was "
                      "recorded. Then run doctor; do not invent what the engine would have said.")

# Where an unexpected error's whole traceback is kept in the learner's folder, for the learner
# to send with a report of the bug. It is one file, written again by each such error, and it is
# in exports/, which is never carried to the shared record or put in an export (partkeys).
ERROR_REPORT = "exports/etta-error-report.txt"
TRACE_IN_REPLY = 12         # the calls an E_INTERNAL reply lists under "trace", the innermost ones
REPORT_FRAMES = 60          # the calls the kept file lists for each error, the innermost ones
REPORT_ERRORS = 5           # the errors it lists: the one that stopped the command and those behind it
REPORT_MAX_BYTES = 20000    # and the most the file ever holds


def run(argv):
    """Run one command. Returns (exit code, the object to print).

    An error that comes after the command saved a change says so: its object carries
    "saved": true and "saved_seq" (with_saved), whether it is a refusal or a bug."""
    call = None
    try:
        parser = build_parser()
        args = parser.parse_args(dash_values([str(item) for item in argv], parser))
        if args.now:
            os.environ["ETTA_NOW"] = args.now
            try:
                year = clock.now().year
            except ValueError:
                year = None
            if year is None or not NOW_YEARS[0] <= year <= NOW_YEARS[1]:   # date arithmetic needs room
                raise usage_error("--now must be an ISO date-time such as 2026-12-20T15:00:00Z")
        call = Call(args)
        # A record in an older data format is refused before anything is written in its folder,
        # the lock file included.
        refuse_older_record(call)
        # A command that writes holds the folder's lock from here to its end: its state is
        # loaded with the lock held (call.state loads on first use, inside the handler).
        with store.writer(folder_to_lock(call)):
            refuse_while_load_unfinished(call)
            out = finish(call, dict({"ok": True}, **args.handler(call)))
            as_text(out)        # a reply that cannot be printed is a bug, and is reported as one
            return 0, out
    except EttaError as exc:
        return 2, with_saved(call, exc.to_dict())
    except Exception as exc:   # a bug: still one JSON object, so the tutor can report it
        if saved_seq(call) is not None:
            fix = BUG_AFTER_SAVE_FIX
        else:
            fix = BUG_WITH_FILE_FIX if given_a_file(call) else BUG_FIX
        return 1, with_saved(call, dict({"ok": False}, **internal_error(exc, fix, call)))


def saved_seq(call):
    """The seq of the change this command had already saved to the learner's record when it
    failed, or None when it had saved nothing. A save marks the state it wrote (store's
    working key "_saved_seq"), and a command's state is loaded new for each call, so the mark
    is this command's own. `call` is None when the failure came before there was one."""
    state = call._state if call is not None else None
    seq = state.get("_saved_seq") if isinstance(state, dict) else None
    return seq if type(seq) is int else None


def with_saved(call, error):
    """An error object, with "saved": true and "saved_seq" added when the command had saved a
    change before it failed: the record holds that change, whatever the error says went wrong
    afterward. A refusal keeps its own advice, which may be to send the command again (a
    correction whose files could not be written); only a bug's advice differs (BUG_AFTER_SAVE_FIX)."""
    seq = saved_seq(call)
    if seq is not None:
        error["saved"] = True
        error["saved_seq"] = seq
    return error


def given_a_file(call):
    """Whether the command was given a file the tutor wrote (--file, --notes-file and the like).
    Not `import` and the `sync` commands: their file is a whole record or a store's reply, and
    they move files of the folder without a save of their own, so nothing is said for them
    about the record being as it was."""
    args = vars(call.args) if call is not None else {}
    if args.get("command") in ("import", "sync"):
        return False
    return any(value for name, value in args.items() if name == "file" or name.endswith("_file"))


def internal_error(exc, fix, call=None):
    """{"code": "E_INTERNAL", "message", "where", "raised_in", "trace", "report", "fix"} for an
    unexpected exception (a bug).

    "where" is the innermost line of the engine's own code the error passed through, and
    "raised_in" the line that raised it when that is another one (a line of Python's own
    library, mostly). "trace" lists the calls that led there, the innermost last and at most
    TRACE_IN_REPLY of them. "report" is the file in the learner's folder that keeps the whole
    traceback (keep_error_report), left out when none could be kept; `fix` then ends with a
    sentence that names it."""
    frames = traceback.extract_tb(exc.__traceback__)
    calls = [_call_words(frame) for frame in frames]
    ours = [words for frame, words in zip(frames, calls) if _in_engine(frame)]
    where = ours[-1] if ours else calls[-1] if calls else "unknown"
    out = {"code": "E_INTERNAL", "message": "%s: %s" % (type(exc).__name__, exc), "where": where}
    if calls and calls[-1] != where:
        out["raised_in"] = calls[-1]
    out["trace"] = calls[-TRACE_IN_REPLY:]
    report = keep_error_report(call, exc)
    if report is not None:
        out["report"] = report
        fix += (" Where the engine stopped is written in %s in the learner's folder: the learner can send that "
                "file with a report of the bug." % report)
    out["fix"] = fix
    return out


def _in_engine(frame):
    """Whether a line of a traceback is in the engine's own code (this file and ettalib)."""
    return os.path.abspath(frame.filename).startswith(_HERE + os.sep)


def _call_words(frame):
    """One line of a traceback as "quizflow.py:1234 in record": the file by its name alone, so
    that no path of the device is printed or kept."""
    return "%s:%d in %s" % (os.path.basename(frame.filename), frame.lineno, frame.name)


def keep_error_report(call, exc):
    """Write an unexpected error's whole traceback to ERROR_REPORT in the learner's folder.
    Returns that path, or None when the command has no Etta folder or the file could not be
    written: the reply's "trace" is then all there is, and the reply is printed all the same.

    The file is written through store like every file of a home, after the command's lock is
    released: it is no part of the record, and each error writes it whole. It holds where the
    error happened and never what it said (error_report), so no value of a quiz file, an
    answer key least of all, can reach it. A folder whose record is in an older data format
    gets none: nothing is written into such a folder (store.refuse_older_schema)."""
    try:
        home = call._home if call is not None else None
        if home is None or not store.is_home(home):
            return None
        store.refuse_older_schema(home)
        return store.write_text(home, ERROR_REPORT, error_report(call, exc))
    except Exception:
        return None


def error_report(call, exc):
    """The text of the file an unexpected error leaves: the time, the engine's version, the
    command's name, and for the error and each error behind it (at most REPORT_ERRORS) its
    kind and its calls, innermost last (at most REPORT_FRAMES). An error's own words are left
    out: they can quote a value from a file the tutor wrote. The text never passes
    REPORT_MAX_BYTES."""
    args = call.args
    lines = ["Etta error report", "",
             "The Etta engine stopped on an error it did not expect: a bug in the engine, not something",
             "the learner did. This file says where in the engine's code that happened. It holds nothing",
             "from the learner's record and none of the error's own words, which the engine printed in",
             "its reply. A later error of this kind replaces this file.", "",
             "When: %s" % clock.iso(call.now),
             "Engine: %s" % C.SKILL_VERSION,
             "Python: %d.%d.%d" % sys.version_info[:3],
             "Command: %s" % " ".join(word for word in (args.command, getattr(args, "action", None)) if word)]
    heading = "Error: %s"
    for _ in range(REPORT_ERRORS):
        frames = traceback.extract_tb(exc.__traceback__)
        lines += ["", heading % type(exc).__name__, "Calls, the innermost last:"]
        if len(frames) > REPORT_FRAMES:
            lines.append("  (%d outer calls left out)" % (len(frames) - REPORT_FRAMES))
        lines += ["  " + _call_words(frame) for frame in frames[-REPORT_FRAMES:]]
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
        if exc is None:
            break
        heading = "It came up while the engine was handling: %s"
    text = "\n".join(lines) + "\n"
    return text.encode("utf-8")[:REPORT_MAX_BYTES].decode("utf-8", "ignore")


def finish(call, out):
    """What loading or saving noticed on the way, added to any command's reply: a restored
    marker (a file written, so it is listed in dirty) and warnings."""
    if isinstance(out.get("xp"), list):
        from ettalib import gamify
        gamify.label_xp(out["xp"], call.cur)    # each grant says what it was for, in plain words
    state = call._state
    if not isinstance(state, dict):
        return out
    if state.pop("_marker_restored", None):
        out["marker_restored"] = True
        dirty = list(out.get("dirty") or [])
        if C.MARKER_FILE not in dirty:
            dirty.insert(0, C.MARKER_FILE)
        out["dirty"] = dirty
    notes = state.pop("_warnings", None)
    if notes:
        out["warnings"] = list(out.get("warnings") or []) + notes
    return out


def as_text(out):
    """The one line a reply is printed as. ValueError or TypeError for a reply that holds what
    JSON cannot: NaN or infinity, or a value of a kind JSON does not know. `run` asks this of
    every command's reply before it returns it, so such a reply is a bug reported as one object
    (with "saved" when the command had saved) and never a line that is not JSON."""
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def main(argv=None):
    """Run the command line and print its one JSON object. Returns the exit code."""
    code, out = run(sys.argv[1:] if argv is None else argv)
    sys.stdout.buffer.write(as_text(out).encode("utf-8", "replace") + b"\n")
    sys.stdout.buffer.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
