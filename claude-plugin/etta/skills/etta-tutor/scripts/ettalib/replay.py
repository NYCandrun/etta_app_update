"""Replay of a sitting set aside onto the newer record.

When two devices both studied and one of them could not save to the shared record, that device's sitting
is set aside (replayaside.py) and its folder takes the newer record. `run` then runs the sitting's own
actions again, in their original order, on top of the newer record.

Two states cannot be merged: spaced repetition depends on order, and two histories share sequence numbers.
So a recorded quiz goes through quiz new, submit and record again with the same questions, the learner's
own answers and the tutor's own judgments, and the engine works out mastery, schedules and XP from the
combined order.

Rules that must always hold:
  - Every change to the record goes through the engine's own functions, which apply their own rules and
    guards. The set-aside copy is never changed, apart from replay.json, the progress kept in it.
  - No answer, judgment or time is invented: what cannot be repeated exactly is not carried, and is named.
  - Whether the record already holds an event is decided by its type and its origin, never by its time or
    quiz id (_Known.match). The origin is the id store.commit gives every event, which a replayed event
    takes from the event it repeats. So planning afresh is always safe: what was replayed so far is found
    and dropped.
  - Two devices can give two quizzes one id, so whether the quiz in progress is a set-aside quiz is
    decided by its questions as well (_is_this_quiz).
  - The progress is saved before each engine command and after each step, and a step's "status" only moves
    forward: todo, running, done.

typed.py declares the quiz record, the quiz in progress and the payloads of a quiz's events. The other
payloads are read here by names that nothing but this list holds, so a change to what a command writes has
to be checked against it:
  - any event: "replayed_from" (the original time of a replayed action), "replayed_quiz" (the id a
    replayed quiz had in its sitting);
  - lesson_start, lesson_done: "concept"; on lesson_start also "skipped_prerequisites", the ids of those a
    lesson was begun without because the learner chose to; on lesson_done also "rungs", "worked" and "notes",
    the page the lesson wrote or "" for none (an event of 1.15.0 has no "notes", also when the lesson wrote a
    page);
  - lesson_notes: "concept", and "was" and "now", the SHA-256 of the page's bytes before and after the
    correction ("was" is null when there was no page);
  - note, preference: "text"; setting: "key", "value"; request: "id" (the concept), "kind";
  - project_record: "project", "evaluation" (the evaluation file's name), "score".
"""

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Union, cast

from . import clock, curriculum, gamify, lessons, partkeys, projects, quizflow, quizlog, replayaside, settings, store
from . import syncids, typed
from . import constants as C
from .errors import EttaError

common_point = replayaside.common_point
find_common_point = replayaside.find_common_point
set_aside = replayaside.set_aside
write_sitting_file = replayaside.write_sitting_file
read_sitting_file = replayaside.read_sitting_file
read_aside = replayaside.read_aside
aside_events = replayaside.aside_events
aside_files_dir = replayaside.aside_files_dir

# --- names ---------------------------------------------------------------------------------------

REPLAY_FILE = syncids.REPLAY_FILE
REPLAY_KIND = "sitting-replay"
REPLAY_FORMAT = 2                      # a progress file of another format is planned afresh

# What became of one step (a step's "outcome").
CARRIED = "carried"
NOT_CARRIED = "not carried"
ALREADY = "already there"
SKIPPED = "nothing to carry"   # carries no learning (a discarded quiz, an engine-only event), or is part of
                               # another step (the start of a quiz whose record step describes it)

# quiz_save is left out: no step repeats it, because the saved answers go with the quiz in progress.
QUIZ_TYPES = ("quiz_new", "quiz_submit", "quiz_record", "testout_failed", "quiz_amend", "quiz_relabel",
              "quiz_discard", "quiz_expired")
RECORD_TYPES = store.RECORDING_EVENTS
CHANGE_TYPES = ("quiz_amend", "quiz_relabel")
CHANGE_WORDS = {
    "quiz_amend": {"what": "the correction to the %s", "done": "corrected",
                   "once": "a question can be corrected once", "kept": "that correction is kept",
                   "lost": "the corrected answers were not found in its saved copy"},
    "quiz_relabel": {"what": "the new label for a mistake on the %s", "done": "relabeled",
                     "once": "a mistake can be relabeled once", "kept": "that label is kept",
                     "lost": "the relabeled answers were not found in its saved copy"},
}
CHANGE_WAITS = "an earlier change to that quiz was not fully saved on this record, and has to be finished first"
# For a quiz whose copy here has lost its log. quiz amend refuses that under the code it also gives a
# quiz that was quizzed again since, so the words of QUIZ_REFUSALS for that code would not be true.
CHANGE_NO_LOG = ("the saved copy of that quiz on this record was changed or damaged, so it can no longer be "
                 "corrected or relabeled")
# Events that carry nothing a learner did that the newer record lacks: nothing is said about them.
SILENT_TYPES = ("quiz_discard", "quiz_expired", "curriculum_upgrade", "init", "quiz_save",
                "requests_cleared")
REQUEST_TYPE = "request"
REQUEST_WORDS = {"lesson": "for the lesson on %s", "testout": "to test out of %s"}

# Which event a step writes, to tell on a later call whether an interrupted step landed. The
# quiz_discard and files steps have no entry: run again, they do only what is still to be done.
_LANDS_AS = {"quiz_start": ("quiz_new",), "quiz_submit": ("quiz_submit",),
             "quiz_record": RECORD_TYPES, "quiz_amend": ("quiz_amend",), "quiz_relabel": ("quiz_relabel",),
             "lesson_start": ("lesson_start",), "lesson_done": ("lesson_done",),
             "lesson_notes": ("lesson_notes",), "note": ("note", "preference"),
             "setting": ("setting",), "project_record": ("project_record",)}

# Engine refusals that are about the folder, not about the event: the replay stops, keeps its
# progress, and the next call continues from the same event.
_STOP_CODES = ("E_BUSY", "E_WRITE_FAILED", "E_READONLY", "E_NO_HOME", "E_STATE_UNRECOVERABLE",
               "E_NEWER_SCHEMA", "E_BAD_PATH")

# A line for each name in settings.SETTING_KEYS and LEARNER_SETTINGS.
SETTING_WORDS = {"daily_goal_minutes": "daily study goal", "new_concepts_per_session": "number of new topics a sitting",
                 "days_per_week": "number of study days a week", "quiz_style": "quiz style", "math_style": "math style",
                 "route": "route through the course", "tz": "time zone",
                 "utc_offset_minutes": "time zone offset", "name": "name", "goal": "goal",
                 "target": "target subject", "interests": "list of interests"}
VALUE_WORDS = {("quiz_style", "sheet"): "all questions at once", ("quiz_style", "one"): "one question at a time",
               ("math_style", "latex"): "typeset math", ("math_style", "plain"): "plain-text math",
               ("route", "full"): "the whole course in order", ("route", "direct"): "straight toward the target",
               ("route", "jump"): "straight through the target subject"}

_QUIZ_ID = partkeys.QUIZ_ID

_QuizPayload = Union[typed.QuizNewPayload, typed.QuizSubmitPayload, typed.QuizSavePayload,
                     typed.QuizDroppedPayload, typed.GradedPayload, typed.RelabelPayload]
# pending-quiz.json can hold a stored plan for a sheet instead of a quiz, which has no "sealed".
_AsidePending = Union[typed.PendingQuiz, typed.DamagedQuiz]
_Record = Union[typed.QuizRecord, typed.PartialRecord]

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
# Whose date it was, when replayed work is recorded under a day after today (_moved).
MOVED_TO_NEWEST = "the date of the newest work this record already held"
MOVED_TO_SITTING = "the date this device gave to earlier work in that sitting"

QUIZ_REFUSALS = {
    "E_NOT_ENOUGH_DUE": "your other device already took the reviews it was made of",
    "E_MILESTONE_NOT_DUE": "your other device already took this month's milestone review",
    "E_STALE_QUIZ": "it repeats a question your other device already asked",
    "E_TESTOUT_LIMIT": "that topic was already tested out of on your other device, and its next test-out "
                       "was not open yet",
    "E_ALREADY_ATTEMPTED": "your other device has already quizzed that topic, so there is nothing to test out of",
    "E_NOT_PLACED": "your other device has already quizzed that topic, so a placement check no longer applies",
    "E_NOT_ATTEMPTED": "the quiz it followed was not added",
    "E_LOCKED": "that topic is not open on this record",
    "E_QUIZ_PENDING": "a quiz from your other device is still open on this record",
    "E_AMEND_TOO_LATE": "that topic has been quizzed again since",
    "E_UNKNOWN_CONCEPT": "this version of Etta does not know that topic",
    "E_UNKNOWN_PROJECT": "this version of Etta does not know that project",
}


class _NotCarried(Exception):
    """An event that cannot be replayed. `detail` is the engine's own message, kept in the item for the
    tutor."""

    def __init__(self, reason, code=None, detail=None):
        Exception.__init__(self, reason)
        self.reason = reason
        self.code = code
        self.detail = detail


# --- the replay ----------------------------------------------------------------------------------

def run(home, aside_dir, now=None, cur=None, limit=None):
    """Replay the sitting set aside in `aside_dir` onto the newer record in `home`. With `limit`, at most
    that many steps are run and "done" stays False while more remain; the next call continues.

    Returns, as metadata only (no answer key, no file contents):

      "done"            True once every event has been dealt with and the files copied
      "carried"         [item], what was replayed onto this record, in order
      "not_carried"     [item], what could not be, each with its reason
      "say"             the whole account, in plain English, for the tutor to relay
      "moved"           None, or {"from": [dates], "to": date, "text"} for work recorded under a later date
      "pending_quiz"    None, or the quiz in progress that was opened again
      "already"         how many set-aside events the newer record already held
      "point_in_folder" whether this folder's history holds the common point's own line
      "events", "replay_file", "dirty", "removed"

    Each item holds "kind", "text" (a sentence), the original "at" and "seq", for a carried one "part"
    (its words in a list), and for a refused one "code" and "detail" (the engine's own message, for the
    tutor).

    Refusals: E_SYNC_WRONG_RECORD when the sitting belongs to another learner; E_BAD_FILE when the
    set-aside copy cannot be read. A failure of the folder itself (_STOP_CODES) stops the replay with that
    error; the progress is kept and the next call continues."""
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit is a whole number of events, 1 or more, not %r" % (limit,))
    home = os.path.abspath(home)
    aside_dir = os.path.abspath(aside_dir)
    manifest = replayaside.read_aside(aside_dir)
    state = store.load(home)
    _check_learner(state, manifest, home)
    replay = _Replay(home, aside_dir, manifest, cur or curriculum.default(), _as_time(now))
    replay.progress = replay.read_progress()
    if replay.progress is None:
        replay.progress = replay.plan()
        replay.save()
    if not replay.progress["done"]:
        replay.carry_on(limit)
    return replay.result()


def _check_learner(state, manifest, home):
    created_at = state.get("created_at")
    if created_at != manifest.get("created_at") or syncids.record_id(created_at) != manifest.get("record"):
        raise EttaError("E_SYNC_WRONG_RECORD",
                        "The sitting set aside belongs to a different learner than the record in %s, so "
                        "nothing was replayed." % home,
                        "Nothing was changed. Two learners' work is never combined: bring the sitting back "
                        "only in the folder of the learner who made it (open lists every learner it finds).")


def _as_time(now):
    if now is None:
        now = clock.now()
    elif isinstance(now, str):
        parsed = clock.parse_iso(now.strip())
        if parsed is None:
            raise ValueError("now is a datetime or ISO time text, not %r" % (now,))
        now = parsed
    elif not isinstance(now, datetime):
        raise ValueError("now is a datetime or ISO time text, not %r" % (now,))
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).replace(microsecond=0)


class _Replay(object):
    def __init__(self, home, aside_dir, manifest, cur, now):
        self.home = home
        self.aside_dir = aside_dir
        self.manifest = manifest
        self.cur = cur
        self.now = now
        self.files_dir = replayaside.aside_files_dir(aside_dir)
        self.settings = manifest.get("settings") if isinstance(manifest.get("settings"), dict) else {}
        self.progress = None
        self._sources = {}

    # --- progress ---------------------------------------------------------------------------------

    def read_progress(self):
        """The progress kept by an earlier call, or None when there is none to use: the replay is then
        planned afresh, which is safe (_Known.match)."""
        path = os.path.join(self.aside_dir, REPLAY_FILE)
        try:
            with open(path, "rb") as handle:
                progress = json.loads(handle.read().decode("utf-8"))
        except (OSError, ValueError):
            return None
        point = self.manifest.get("common_point") or {}
        if (not isinstance(progress, dict) or progress.get("app") != "Etta"
                or progress.get("kind") != REPLAY_KIND or progress.get("format") != REPLAY_FORMAT
                or progress.get("record") != self.manifest.get("record")
                or progress.get("common_point") != point.get("seq")
                or progress.get("set_aside_at") != self.manifest.get("set_aside_at")
                or not isinstance(progress.get("steps"), list) or not isinstance(progress.get("quizzes"), dict)
                or not all(isinstance(step, dict) and (step.get("action") is None or isinstance(step["action"], str))
                           for step in progress["steps"])):
            return None
        for key in ("dirty", "removed"):
            if not isinstance(progress.get(key), list):
                progress[key] = []
        progress["done"] = bool(progress.get("done"))
        return progress

    def save(self):
        self.progress["updated_at"] = clock.iso(self.now)
        text = json.dumps(self.progress, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
        store.write_raw(self.aside_dir, REPLAY_FILE, text.encode("utf-8"), None)

    # --- planning ---------------------------------------------------------------------------------

    def plan(self):
        events = replayaside.aside_events(self.aside_dir)
        point = self.manifest.get("common_point") or {}
        held, newer = _newer_events(self.home, point)
        known = _Known(newer)
        quizzes = {}
        recorded, last_submit = _quiz_ends(events)
        pending = self._aside_pending()
        pending_id = pending.get("quiz_id") if pending else None

        asked = self._requests_to_name(events)
        steps = []
        for event in events:
            steps.append(self._step_for(event, known, quizzes, recorded, pending_id, last_submit, asked))
        steps.extend(self._pending_steps(pending, quizzes, steps, events, known))
        self._mark_describing(steps)
        steps.append({"action": "files", "status": "todo", "outcome": None, "at": None, "seq": None,
                      "describe": True})
        for number, step in enumerate(steps, start=1):
            step["n"] = number
        # Taken before anything of the sitting is added (see _moved).
        newest = _newest_time(store.load(self.home))
        return {"app": "Etta", "kind": REPLAY_KIND, "format": REPLAY_FORMAT,
                "record": self.manifest.get("record"), "common_point": point.get("seq"),
                "set_aside_at": self.manifest.get("set_aside_at"), "point_in_folder": held,
                "events": len(events), "started_at": clock.iso(self.now), "finished_at": None,
                "done": False, "quizzes": quizzes, "steps": steps, "dirty": [], "removed": [],
                "newest_before": clock.iso(newest) if newest is not None else None}

    def _requests_to_name(self, events):
        """The sequence numbers of the requests (what the learner asked to do next) to name as not
        carried: those still on the sitting's list at its end, which this record's own list does not hold."""
        standing = {}
        for event in events:
            payload = _payload(event)
            if event.get("type") == REQUEST_TYPE:
                standing[(payload.get("id"), payload.get("kind"))] = event["seq"]
            left = _requests_left(event)
            if left is not None:
                standing = dict((key, seq) for key, seq in standing.items() if key in left)
        if not standing:
            return set()
        here = store.load(self.home).get("requests")
        held = set((item.get("id"), item.get("kind")) for item in here or [] if isinstance(item, dict))
        return set(seq for key, seq in standing.items() if key not in held)

    def _request_item(self, step, payload):
        cid, kind = payload.get("id"), payload.get("kind")
        text = ("You had asked %s next. That request was not carried over: ask again if you still want it."
                % (REQUEST_WORDS.get(kind, REQUEST_WORDS["lesson"]) % self._title(cid)))
        return self._item("request", step, text, concept=cid, request=kind)

    def _step_for(self, event, known, quizzes, recorded, pending_id, last_submit, asked=()):
        """The step for one set-aside event. It is settled here when nothing is left to run: the newer
        record holds the event already (ALREADY), it carries nothing (SKIPPED), or it is only named to the
        learner (NOT_CARRIED). Every other step is given the "action" to run and the fields that action
        needs, so running it never goes back to the event.

        `quizzes` is the plan's {set-aside quiz id: its entry} (_quiz_info), filled in as the events go
        by. `asked` holds the sequence numbers of the requests to name."""
        kind = event.get("type")
        payload = _payload(event)
        step = {"seq": event["seq"], "type": kind, "at": _original_text(event), "origin": _origin(event),
                "status": "todo", "outcome": None, "action": None}
        quiz_id = _quiz_payload(event).get("quiz_id") if kind in QUIZ_TYPES else None
        if quiz_id is not None and not _is_quiz_id(quiz_id):
            quiz_id = None
        same = known.match(event)
        if same is not None and kind in CHANGE_TYPES and self._files_wait(same):
            # An earlier call saved this change's event and was stopped before the quiz's record
            # file was written: quiz amend finishes the file when it is sent the change again.
            same = None
        if same is not None:
            if quiz_id:
                info = quizzes.setdefault(quiz_id, _quiz_info())
                now_id = _quiz_payload(same).get("quiz_id")
                if _is_quiz_id(now_id) and info["state"] in ("todo", "present"):
                    info.update(now=now_id, state="present")
            return _settled(step, ALREADY)
        if kind == "quiz_discard" and quiz_id and quiz_id not in known.quiz_ids and self._holds_open(quiz_id):
            # The other device has done nothing with this quiz since the common point: it is dropped
            # here as well, so that the quiz the sitting took in its place can be started.
            step.update(action="quiz_discard", drop=quiz_id)
            return step
        if kind in QUIZ_TYPES:
            step = self._quiz_step(step, _quiz_payload(event), quiz_id, quizzes, recorded, pending_id, last_submit)
            if step["action"] in CHANGE_TYPES:
                step["change"] = quizlog.event_ref(payload)
            return step
        if kind in ("lesson_start", "lesson_done"):
            step.update(action=kind, concept=payload.get("concept"))
            if kind == "lesson_start" and payload.get("skipped_prerequisites"):
                step["skipped_prerequisites"] = payload["skipped_prerequisites"]
            if kind == "lesson_done":
                step.update(rungs=payload.get("rungs"), worked=payload.get("worked"))
                if payload.get("notes") == "":
                    # The lesson wrote no page. An event with no "notes" at all is of 1.15.0 and cannot tell.
                    step["no_page"] = True
            return step
        if kind == "lesson_notes":
            step.update(action=kind, concept=payload.get("concept"), was=payload.get("was"), now=payload.get("now"))
            return step
        if kind in ("note", "preference"):
            step.update(action="note", text=payload.get("text"), preference=kind == "preference")
            heard = known.heard(kind, payload.get("text"))
            if heard is not None:
                step["heard"] = heard
            return step
        if kind == "setting":
            key, value = payload.get("key"), payload.get("value")
            step.update(action="setting", key=key, value=value, other=known.other_setting(key, value))
            other = step["other"]
            if isinstance(key, str) and not (other and _time_key(other.get("at")) > _time_key(step["at"])):
                known.changed_here.add(key)
            return step
        if kind == "project_record":
            step.update(action="project_record", project=payload.get("project"),
                        evaluation=payload.get("evaluation"), score=payload.get("score"))
            return step
        if kind == REQUEST_TYPE:
            if event["seq"] in asked:
                return _settled(step, NOT_CARRIED, self._request_item(step, payload))
            return _settled(step, SKIPPED)
        if kind in SILENT_TYPES:
            return _settled(step, SKIPPED)
        return _settled(step, NOT_CARRIED, self._named(step, kind))

    def _quiz_step(self, step, payload: _QuizPayload, quiz_id, quizzes, recorded, pending_id, last_submit):
        """The step for one event of a quiz that the newer record does not hold. A quiz is replayed only
        when the sitting recorded it or left it in progress. A correction or a relabel is planned whatever
        became of its quiz, because it may change a quiz recorded before the sitting."""
        kind = step["type"]
        if quiz_id is None or kind in ("quiz_discard", "quiz_expired"):
            return _settled(step, SKIPPED)
        info = quizzes.setdefault(quiz_id, _quiz_info())
        step["quiz"] = quiz_id
        if kind in CHANGE_TYPES:
            step["action"] = kind
            return step
        if quiz_id in recorded:
            info.setdefault("source", "record")
        elif quiz_id == pending_id:
            info.setdefault("source", "pending")
        else:
            return _settled(step, SKIPPED)        # discarded or expired later: nothing to carry
        if payload.get("kind") == "placement" or info.get("placement"):
            info["placement"] = True
            return _settled(step, SKIPPED)        # the placement event itself is named
        if kind == "quiz_new":
            step["action"] = "quiz_start"
        elif kind == "quiz_submit":
            if last_submit.get(quiz_id) != step["seq"]:
                return _settled(step, SKIPPED)    # answers submitted again later: the later ones count
            step["action"] = "quiz_submit"
        else:
            step["action"] = "quiz_record"
        return step

    def _aside_pending(self) -> Optional[_AsidePending]:
        """The quiz in progress set aside, {"damaged": True}, or None: also when the file holds only a
        stored plan for a sheet, which is no work."""
        if self.manifest.get("pending") is None:
            return None
        data = _read_bytes(self.aside_dir, replayaside.PENDING_COPY)
        try:
            pending = json.loads(data.decode("utf-8")) if data is not None else None
        except ValueError:
            pending = None
        if not isinstance(pending, dict):
            return {"damaged": True}
        if not pending.get("sealed") or not _is_quiz_id(pending.get("quiz_id")):
            return None
        return pending

    def _pending_steps(self, pending: Optional[_AsidePending], quizzes, steps, events, known):
        """The steps that open the quiz in progress again, when none of its own events did, or a named
        step when it cannot be. `events` are the set-aside events and `steps` the steps planned for them,
        one for one.

        The copy of the quiz set aside does not say who did what to it. So when the sitting did not touch
        the quiz after the common point and the newer record knows it, what that record has made of it
        since stands. And when the newer record holds in progress a quiz begun before the common point,
        only the answers the sitting saved since are put in (the step's "saved"). The whole copy is kept
        when the newer record knows nothing of the quiz, and when history lines after the common point
        could not be read: one of them may have been a save or a submit."""
        if pending is None:
            return []
        at = pending.get("submitted_at") or pending.get("created_at")
        step: Dict[str, Any] = {"seq": None, "type": "pending quiz", "at": at if clock.parse_iso(at) else None,
                                "status": "todo", "outcome": None, "action": None}
        if pending.get("damaged"):
            return [_settled(step, NOT_CARRIED, self._item(
                "quiz", step, "The quiz you were in the middle of could not be read, so it was not opened "
                "again; its questions and any answers are lost."))]
        pending = cast(typed.PendingQuiz, pending)      # not the stand-in: _aside_pending read the file
        quiz_id = pending["quiz_id"]
        info = quizzes.setdefault(quiz_id, _quiz_info())
        info["source"] = "pending"
        step["quiz"] = quiz_id
        words = _quiz_words(self.cur, pending.get("kind"), pending.get("concept"), pending.get("title"),
                            pending.get("concepts"))
        whole = bool(self.manifest.get("unreadable_lines"))
        own = [event for event, planned in zip(events, steps)
               if planned["outcome"] != ALREADY and _payload(event).get("quiz_id") == quiz_id]
        did = set(event.get("type") for event in own)
        if self._home_recorded(pending):
            # The other device's result stands. This sitting's answers are dropped, and that is said when they
            # are not the ones the quiz was graded with: the record does not hold them.
            info.update(now=quiz_id, state="recorded")
            if self._unlike_recorded(pending, own, whole):
                _settle_waiting(steps, quiz_id, SKIPPED)
                return [_settled(step, NOT_CARRIED, self._item(
                    "quiz", step, "The answers this device had for the %s you were in the middle of were not "
                    "added: your other device had already finished that quiz, and it stands as it was graded "
                    "there." % words, quiz_id=quiz_id))]
            _settle_waiting(steps, quiz_id, ALREADY)
            return [_settled(step, ALREADY)]
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        open_here = isinstance(mine, dict) and mine.get("quiz_id") == quiz_id
        if (not whole and not did & set(("quiz_new", "quiz_submit", "quiz_save"))
                and (open_here or quiz_id in known.quiz_ids)):
            return [_settled(step, SKIPPED)]      # not touched in this sitting: the record's quiz stands
        if pending.get("kind") == "placement":
            info.update(state="not carried", placement=True)
            _settle_waiting(steps, quiz_id, SKIPPED)
            return [_settled(step, NOT_CARRIED, self._item(
                "placement", step, "The placement check you were in the middle of was not opened again: a "
                "placement sets where the whole course starts, so it is never added on top of other work. "
                "You can take it again here if you want."))]
        if pending.get("answers") is None:
            started = clock.parse_iso(pending.get("created_at"))
            if started is None or (self.now - started).total_seconds() >= C.PENDING_QUIZ_TTL_HOURS * 3600:
                info["state"] = "not carried"
                _settle_waiting(steps, quiz_id, SKIPPED)
                return [_settled(step, NOT_CARRIED, self._item(
                    "quiz", step, "The %s you started on %s and never answered had expired, so it was not "
                    "opened again." % (words, self._date(started)), quiz_id=quiz_id))]
        if any(other.get("quiz") == quiz_id and other["status"] == "todo" for other in steps):
            return []                             # its own events open it again
        if info.get("state") == "present" and self._home_holds_pending(pending, info.get("now")):
            return []                             # the newer record holds it, answers and all
        step["action"] = "quiz_submit" if pending.get("answers") is not None else "quiz_start"
        if open_here and not whole and "quiz_new" not in did:
            # Begun before the common point: the questions this sitting saved an answer to.
            step["saved"] = sorted(set(qid for event in own if event.get("type") == "quiz_save"
                                       for qid in _saved_ids(event)))
        return [step]

    def _home_recorded(self, pending: typed.PendingQuiz):
        """Whether the other device took this very quiz to its end: a record with the same id and the same
        "hash", the fingerprint of its questions."""
        try:
            record = store.load_quiz_record(self.home, pending["quiz_id"])
        except EttaError:
            return False
        return bool(pending.get("hash")) and record.get("hash") == pending.get("hash")

    def _unlike_recorded(self, pending: typed.PendingQuiz, own, whole):
        """Whether the sitting submitted or saved, since the common point, an answer other than the one
        the other device's finished quiz was graded with. `own` are the sitting's events of the quiz; with
        `whole` (history lines were lost) the whole copy counts as the sitting's."""
        try:
            graded = store.load_quiz_record(self.home, pending["quiz_id"]).get("answers")
        except EttaError:
            return False
        graded = graded if isinstance(graded, dict) else {}
        kinds = set(event.get("type") for event in own)
        if pending.get("answers") is not None:
            return (whole or "quiz_submit" in kinds) and pending["answers"] != graded
        saved = pending.get("saved_answers")
        saved = saved if isinstance(saved, dict) else {}
        since = set(saved) if whole else set(qid for event in own if event.get("type") == "quiz_save"
                                             for qid in _saved_ids(event))
        return any(qid in saved and saved[qid] != graded.get(qid) for qid in since)

    def _holds_open(self, quiz_id) -> bool:
        """Whether this folder's quiz in progress is `quiz_id`, still without answers (quiz discard
        refuses one whose answers are in)."""
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        return (isinstance(mine, dict) and bool(mine.get("sealed")) and mine.get("quiz_id") == quiz_id
                and mine.get("answers") is None)

    def _home_holds_pending(self, pending: typed.PendingQuiz, now_id):
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        return (isinstance(mine, dict) and bool(now_id) and mine.get("quiz_id") == now_id
                and mine.get("answers") == pending.get("answers")
                and (mine.get("saved_answers") or {}) == (pending.get("saved_answers") or {}))

    @staticmethod
    def _mark_describing(steps):
        """Mark the step that describes each quiz and each lesson ("describe"), and the step that brings
        each lesson's page ("notes"). The page set aside is the last one the sitting wrote, so it goes
        with the last lesson finished on the concept whose event does not say that it wrote none
        ("no_page")."""
        last, page = {}, {}
        for step in steps:
            if step["status"] != "todo":
                continue
            if step.get("quiz") and step["action"] in ("quiz_start", "quiz_submit", "quiz_record"):
                last[("quiz", step["quiz"])] = step
            elif step["action"] in ("lesson_start", "lesson_done"):
                key = ("lesson", step.get("concept"))
                if step["action"] == "lesson_done" or last.get(key, {}).get("action") != "lesson_done":
                    last[key] = step
                if step["action"] == "lesson_done" and not step.get("no_page"):
                    page[step.get("concept")] = step
        for step in last.values():
            step["describe"] = True
        for step in page.values():
            step["notes"] = True
        for step in steps:
            step.setdefault("describe", step["action"] in CHANGE_TYPES + ("lesson_notes", "note", "setting",
                                                                          "project_record"))

    def _named(self, step, kind):
        day = self._date(clock.parse_iso(step["at"]))
        texts = {
            "placement": ("placement", "Your placement check from %s was not added: a placement sets where the "
                          "whole course starts, so it is never added on top of other work. You can take it again "
                          "here if you want." % day),
            "placement_skip": ("placement", "Skipping placement on %s was not added; you can skip it again here "
                               "if you want." % day),
            "import": ("import", "The record file brought in on %s was not brought in again; import it into a new "
                       "folder if you still need it." % day),
            "rebuild": ("rebuild", "The repair of the record made on %s was not repeated; this record is checked "
                        "on its own." % day),
        }
        if kind in texts:
            what, text = texts[kind]
        else:
            what, text = "other", ("A change from %s of a kind this version of Etta does not know (%s) was not "
                                   "added; update Etta on this device, then bring the work back again."
                                   % (day, kind))
        return self._item(what, step, text)

    # --- running ----------------------------------------------------------------------------------

    def carry_on(self, limit):
        """Run the steps still to do. A step that an interrupted call left running is run again only when
        it is not in the record (_landed)."""
        replayed = 0
        for step in self.progress["steps"]:
            if step["status"] == "done":
                continue
            if limit is not None and replayed >= limit:
                break
            if step["status"] == "running" and self._landed(step):
                self.save()
                continue
            self._run_step(step)
            replayed += 1
            self.save()
        if all(step["status"] == "done" for step in self.progress["steps"]):
            self.progress["done"] = True
            self.progress["finished_at"] = clock.iso(self.now)
            self.save()

    def _run_step(self, step):
        """The progress is saved before the command runs, with the step marked running and the record's
        sequence number at that moment, so that a later call can tell whether the step landed. A refusal
        about the folder (_STOP_CODES) is raised, and the step stays running; any other is about the
        event, which is then not carried."""
        if step["action"] == "files":
            step.update(status="running")
            self._finish(step, *self._copy_files(step))
            return
        state = store.load(self.home)
        stamp = self._stamp(step, state)
        step.update(status="running", seq_before=state["seq"], stamp=clock.iso(stamp))
        self.save()
        original = step["at"] if clock.parse_iso(step["at"]) else clock.iso(stamp)
        try:
            with store.replay_origin(original, origin=step.get("origin"), quiz_id=step.get("quiz")):
                outcome, item = getattr(self, "_do_" + step["action"])(step, state, stamp)
        except _NotCarried as refusal:
            outcome, item = NOT_CARRIED, self._refused(step, refusal.reason, refusal.code, detail=refusal.detail)
        except EttaError as exc:
            if exc.code in _STOP_CODES:
                raise
            outcome, item = NOT_CARRIED, self._refused(step, _engine_reason(exc), exc.code, detail=exc.message)
        self._finish(step, outcome, item)

    def _finish(self, step, outcome, item):
        """Mark a step done. Beside the step that describes its quiz, one that could not be carried keeps
        its item: the later steps of that quiz are then passed over without a word."""
        step.update(status="done", outcome=outcome)
        if item is not None and (step.get("describe") or (outcome == NOT_CARRIED and step.get("quiz"))):
            step["item"] = item

    def _stamp(self, step, state):
        """The time a step's events are stamped with: the later of the event's original time and
        REPLAY_GAP_SECONDS after the record's newest event, moved to today when that is not on the event's
        own local date. Sets the step's "moved" to [its own local date, the date it is recorded under]
        when the two differ.

        The replay itself dates nothing after today. Close to midnight, where the gaps would run past it,
        the gap is left out and several events may share a second: nothing here tells two events apart by
        their time. A stamp is after today only when the record's newest event already is, or the event's
        own time: taking that time keeps the history in order and invents no date."""
        settings = state.get("settings")
        newest = _newest_time(state)
        earliest = newest + timedelta(seconds=C.REPLAY_GAP_SECONDS) if newest is not None else None
        original = clock.parse_iso(step["at"])
        if original is None:
            stamp = max(earliest or self.now, self.now)
        else:
            stamp = original if earliest is None else max(original, earliest)
            if clock.today(settings, stamp) != clock.today(settings, original):
                stamp = max(stamp, self.now)
        if clock.today(settings, stamp) > clock.today(settings, self.now):
            stamp = max(when for when in (original, newest, self.now) if when is not None)
        stamp = stamp.astimezone(timezone.utc).replace(microsecond=0)
        if original is not None:
            was, now = clock.today(settings, original), clock.today(settings, stamp)
            step["moved"] = [was.isoformat(), now.isoformat()] if was != now else None
        return stamp

    def _landed(self, step) -> bool:
        """For a step left running by an interrupted call: whether its own event is in the record. The
        step is then finished from that event; otherwise it is run again. The event alone is not enough
        for a correction or a relabel (_change_landed), nor for a quiz opened again whose answers saved
        partway are not in yet."""
        kinds = _LANDS_AS.get(step["action"])
        if not kinds or type(step.get("seq_before")) is not int:
            return False
        found = None
        for event in _events_after(self.home, step["seq_before"]):
            if event.get("type") in kinds and _wrote(step, event):
                found = event
        if found is None:
            return False
        if step["action"] in CHANGE_TYPES:
            return self._change_landed(step, found)
        quiz_id = step.get("quiz")
        item = None
        if quiz_id:
            payload = _quiz_payload(found)
            info = self.progress["quizzes"].setdefault(quiz_id, _quiz_info())
            info.update(now=payload.get("quiz_id"), state="recorded" if found["type"] in RECORD_TYPES else "open")
            if found["type"] in RECORD_TYPES:
                mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
                if isinstance(mine, dict) and mine.get("quiz_id") == payload.get("quiz_id"):
                    self._note_files({"removed": store.clear_pending(self.home)})
                item = self._quiz_item(step, payload.get("quiz_id"),
                                       {"correct": payload.get("n_correct"), "total": payload.get("total")})
            elif step["action"] == "quiz_start" and self._answers_wait(step):
                return False
            elif step.get("describe"):
                item = self._open_item(step, payload.get("quiz_id"))
        else:
            item = self._landed_item(step, _payload(found))
        self._finish(step, CARRIED, item)
        return True

    def _change_landed(self, step, found):
        """Settle a correction or a relabel whose own event (`found`) an interrupted call left in this
        record. Returns whether the step is finished.

        quiz amend saves the event first and writes the quiz's record file after. When the call was
        stopped between the two, the step is run again, and quiz amend, finding its own change waiting,
        writes the file and saves nothing a second time. Counting the step as done there would leave the
        file behind the record, and have the sitting's next change to the same quiz refused for it."""
        if self._files_wait(found):
            return False
        quiz_id = step["quiz"]
        target = _quiz_payload(found).get("quiz_id")
        try:
            record = store.load_quiz_record(self.files_dir, quiz_id)
        except EttaError:
            record = {}
        changes = quizlog.changes_of(step.get("change"))
        here = self._record_here(target)
        held = quizlog.held_changes(here, changes)
        differ = [qid for qid in changes if held.get(qid) == quizlog.OTHER]
        gone = self._no_mistake(step, here, [qid for qid in changes if qid not in held])
        self._finish(step, CARRIED, self._change_item(step, record, target, differ, gone))
        return True

    def _files_wait(self, event):
        """Whether a quiz_amend or quiz_relabel event of this record still waits for its quiz's record
        file to be written (quizlog.owed)."""
        target = _quiz_payload(event).get("quiz_id")
        if not _is_quiz_id(target):
            return False
        record = self._record_here(target)
        waiting = quizlog.owed(self.home, record) if record else None
        return waiting is not None and waiting["event"]["seq"] == event["seq"]

    # --- quizzes ------------------------------------------------------------------------------------

    def _source(self, quiz_id):
        if quiz_id in self._sources:
            return self._sources[quiz_id]
        info = self.progress["quizzes"].get(quiz_id) or {}
        if info.get("source") == "pending":
            source = self._pending_source(quiz_id)
        else:
            source = self._record_source(quiz_id)
        if not isinstance(source["questions"], list) or not all(isinstance(q, dict) for q in source["questions"]):
            raise _NotCarried("the copy of it that was set aside could not be read")
        self._sources[quiz_id] = source
        return source

    def _pending_source(self, quiz_id) -> Dict[str, Any]:
        pending = self._aside_pending()
        if not pending or pending.get("damaged") or pending.get("quiz_id") != quiz_id:
            raise _NotCarried("the copy of it that was set aside could not be read")
        try:
            questions = store.unseal(pending["sealed"])
        except Exception:
            raise _NotCarried("the copy of it that was set aside could not be read")
        return {"record": None, "questions": questions, "answers": pending.get("answers"),
                "saved_answers": pending.get("saved_answers"),
                "kind": pending.get("kind"), "concept": pending.get("concept"),
                "concepts": pending.get("concepts"), "title": pending.get("title"),
                "hash": pending.get("hash"), "felt": None}

    def _record_source(self, quiz_id) -> Dict[str, Any]:
        try:
            record = store.load_quiz_record(self.files_dir, quiz_id)
        except EttaError:
            try:
                record = store.load_quiz_record(self.home, quiz_id)
            except EttaError:
                raise _NotCarried("its saved copy was not found among the work set aside")
        return {"record": record, "questions": record.get("questions"), "answers": record.get("answers"),
                "kind": record.get("kind"), "concept": record.get("concept"),
                "concepts": record.get("concepts"), "title": record.get("title"),
                "hash": record.get("hash"), "felt": record.get("felt")}

    def _quiz_open(self, step, state, stamp, source) -> typed.PendingQuiz:
        """The folder's quiz in progress when it is this very quiz, otherwise a new one started from the
        same questions. quiz new numbers the questions by position, so the answers and judgments kept
        under the old question ids fit only while the questions keep their order."""
        quiz_id = step["quiz"]
        info = self.progress["quizzes"].setdefault(quiz_id, _quiz_info())
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        if isinstance(mine, dict) and mine.get("sealed") and self._is_this_quiz(mine, quiz_id, info, source):
            info.update(now=mine["quiz_id"], state="open")
            return mine
        kind, concepts = source["kind"], source.get("concepts")
        questions = [{key: value for key, value in question.items() if key not in ("id", "figure")}
                     for question in source["questions"]]
        before = store.read_pending(self.home)
        planned = False
        try:
            if kind in quizflow.SHEET_KINDS:
                made = quizflow.plan(self.home, state, self.cur, kind, stamp)
                planned = True
                self._note_files(made)
                chosen = [entry["id"] for entry in made["concepts"]]
                if sorted(chosen) != sorted(concepts or []):
                    raise _NotCarried("the reviews due on this record are now different", "E_NOT_ENOUGH_DUE")
                out = quizflow.new(self.home, state, self.cur, None, kind, questions, stamp)
            else:
                out = quizflow.new(self.home, state, self.cur, source["concept"], kind, questions, stamp)
        except (EttaError, _NotCarried):
            if planned:
                self._put_back_plan(before)
            raise
        self._note_files(out)
        info.update(now=out["quiz_id"], state="open", started_here=True)
        return store.read_pending(self.home)

    def _is_this_quiz(self, mine: typed.PendingQuiz, quiz_id, info, source):
        """Whether the folder's quiz in progress (`mine`) is the set-aside quiz `quiz_id`.

        It must have an id that quiz is known by in this record, and the very same questions in the same
        order: a quiz id is made of a time and a topic, so two devices can give two quizzes one id. The
        questions' fingerprint ("hash") is not enough. It is the same for another order of the prompts and
        for other answer keys, and the quiz would be graded against the wrong sheet."""
        here = mine.get("quiz_id")
        known = here and (here in (info.get("now"), quiz_id) or self._repeats(here) == quiz_id)
        return bool(known) and _same_questions(mine, source)

    def _repeats(self, quiz_id):
        """The id of the sitting's quiz that a replay started this record's quiz `quiz_id` from, or None.

        The newest quiz_new event with that id decides. Replayed events may share a second and only a
        recorded quiz keeps its id from being used again, so a quiz the replay took back and the next quiz
        on that topic can have one id: the quiz in progress is the one started last."""
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        for event in reversed(newer):
            if event.get("type") == "quiz_new" and _quiz_payload(event).get("quiz_id") == quiz_id:
                return _quiz_payload(event).get("replayed_quiz")
        return None

    def _put_back_plan(self, before):
        """Leave the quiz in progress as it was before a sheet's plan replaced it (an expired quiz the
        plan dropped is not brought back)."""
        if isinstance(before, dict) and not before.get("sealed"):
            self._note_files({"dirty": [store.write_pending(self.home, before)]})
        else:
            self._note_files({"removed": store.clear_pending(self.home)})

    def _drop_started(self, quiz_id, stamp) -> None:
        """Take back a quiz this replay started and could not finish, as quiz discard would."""
        info = self.progress["quizzes"].get(quiz_id) or {}
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        if not info.get("started_here") or not isinstance(mine, dict) or mine.get("quiz_id") != info.get("now"):
            return
        state = store.load(self.home)
        for question in mine.get("public") or []:
            figure = question.get("figure") if isinstance(question, dict) else None
            if isinstance(figure, dict) and figure.get("path"):
                store.remove_file(self.home, figure["path"], state)
        store.clear_pending(self.home, state)
        saved = store.commit(self.home, state, "quiz_discard",
                             {"quiz_id": mine["quiz_id"], "kind": mine.get("kind"), "concept": mine.get("concept")},
                             stamp)
        self._note_files(saved)
        info.update(now=None, started_here=False)

    def _quiz_state(self, step):
        """The plan's entry for the step's quiz, or None when an earlier step of that quiz could not be
        carried."""
        info = self.progress["quizzes"].setdefault(step["quiz"], _quiz_info())
        if info.get("state") == "not carried":
            return None
        return info

    def _do_quiz_start(self, step, state, stamp):
        """Returns (outcome, item), as every _do_ method does."""
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            if source["record"] is not None:
                self._judgments(source)   # checked before anything is started
            mine = self._quiz_open(step, state, stamp, source)
            saved = self._saved_to_put(step, source, mine)
            if saved:
                self._note_replaced(step, mine, saved)
                self._note_files(quizflow.save(self.home, state, {"answers": saved}, stamp))
                mine = store.read_pending(self.home)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        return CARRIED, self._open_item(step, mine.get("quiz_id"))

    def _saved_to_put(self, step, source, mine: typed.PendingQuiz):
        """The answers saved partway in the sitting that the quiz `mine` of this record still lacks. For a
        quiz begun before the common point, only those saved since (the step's "saved"): the others are
        the record's own, and may have been changed there."""
        saved = source.get("saved_answers")
        only = step.get("saved")
        if isinstance(saved, dict) and isinstance(only, list) and mine.get("quiz_id") == step["quiz"]:
            saved = {qid: saved[qid] for qid in only if qid in saved}
        held = mine.get("saved_answers")
        held = held if isinstance(held, dict) else {}
        if (isinstance(saved, dict) and mine.get("answers") is None
                and any(held.get(qid) != answer for qid, answer in saved.items())):
            return saved
        return {}

    def _answers_wait(self, step) -> bool:
        try:
            source = self._source(step["quiz"])
        except _NotCarried:
            return False
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        return isinstance(mine, dict) and bool(self._saved_to_put(step, source, mine))

    def _note_replaced(self, step, mine: typed.PendingQuiz, answers):
        """Note that this step is about to put the sitting's `answers` over what the other device did to
        the quiz since the common point: over the answers it put in ("replaced"), or over different ones
        it saved ("replaced_saved", the question ids). The sitting's answers win, whichever were later,
        and the learner is told what they replaced. Saved before the command runs, so that a call cut
        short just after it says the same."""
        info = self.progress["quizzes"][step["quiz"]]
        saved_there, put_in_there = self._done_there(step["quiz"], mine.get("quiz_id"))
        if mine.get("answers") is not None:
            if not put_in_there:
                return
            info["replaced"] = True
        else:
            held = mine.get("saved_answers")
            held = held if isinstance(held, dict) else {}
            over = sorted(qid for qid in saved_there if qid in held and qid in answers and held[qid] != answers[qid])
            if not over:
                return
            info["replaced_saved"] = sorted(set(info.get("replaced_saved") or []) | set(over))
        self.save()

    def _done_there(self, quiz_id, now_id):
        """What the other device did, since the common point, to the quiz `now_id` of this record: (the
        ids of the questions it saved an answer to, whether it put answers in). Its events are the ones
        that neither have the origin of a set-aside event nor name the sitting's quiz `quiz_id` as the
        quiz they repeat."""
        own = set(_origin(event) for event in replayaside.aside_events(self.aside_dir)) - set((None,))
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        saved, put_in = set(), False
        for event in newer:
            payload = _payload(event)
            if (payload.get("quiz_id") != now_id or _origin(event) in own
                    or payload.get("replayed_quiz") == quiz_id):
                continue
            if event.get("type") == "quiz_save":
                saved.update(_saved_ids(event))
            elif event.get("type") == "quiz_submit":
                put_in = True
        return saved, put_in

    def _do_quiz_submit(self, step, state, stamp):
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            if source["record"] is not None:
                self._judgments(source)
            mine = self._quiz_open(step, state, stamp, source)
            if source["answers"] is not None and mine.get("answers") != source["answers"]:
                self._note_replaced(step, mine, source["answers"])
                self._note_files(quizflow.submit(self.home, state, self.cur, {"answers": source["answers"]}, stamp))
                mine = store.read_pending(self.home)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        return CARRIED, self._open_item(step, mine.get("quiz_id"))

    def _do_quiz_record(self, step, state, stamp):
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            judgments = self._judgments(source)
            mine = self._quiz_open(step, state, stamp, source)
            if mine.get("answers") != source["answers"]:
                self._note_replaced(step, mine, source["answers"])
                self._note_files(quizflow.submit(self.home, state, self.cur, {"answers": source["answers"]}, stamp))
            out = quizflow.record(self.home, state, self.cur, judgments, source.get("felt"), stamp)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        self._note_files(out)
        self.progress["quizzes"][step["quiz"]].update(now=out["quiz_id"], state="recorded", started_here=False)
        return CARRIED, self._quiz_item(step, out["quiz_id"], out.get("score") or {})

    def _do_quiz_discard(self, step, state, stamp):
        """Run again after an interrupted call, it finds the quiz gone and does nothing."""
        if self._holds_open(step["drop"]):
            self._note_files(quizflow.discard(self.home, state, stamp))
        return SKIPPED, None

    def _give_up(self, step, stamp, exc):
        """Take back a quiz that cannot be carried, unless the failure is the folder's own: the next call
        then continues with it."""
        if isinstance(exc, EttaError) and exc.code in _STOP_CODES:
            return
        self.progress["quizzes"][step["quiz"]]["state"] = "not carried"
        self._drop_started(step["quiz"], stamp)

    def _do_quiz_amend(self, step, state, stamp):
        return self._change_quiz(step, state, stamp)

    def _do_quiz_relabel(self, step, state, stamp):
        return self._change_quiz(step, state, stamp)

    def _change_quiz(self, step, state, stamp):
        """Send a correction or a relabel again, for the questions this record does not already hold
        changed. quiz amend refuses a whole command for one question in it, so what it would refuse is
        left out first: a question already changed the same way, one changed in another way (left as it
        is, and named), and for a relabel one that has no mistake in this record (named too).

        A change whose event this record holds while the quiz's record file does not show it is sent
        again: the file is what is read here, and quiz amend then writes the file and saves nothing a
        second time."""
        quiz_id = step["quiz"]
        info = self.progress["quizzes"].get(quiz_id) or {}
        if info.get("state") == "not carried":
            # This record can hold the other device's attempt under the same id, and the change was never
            # meant for that one.
            return SKIPPED, None
        target = info.get("now") or quiz_id
        words = CHANGE_WORDS[step["action"]]
        try:
            record = store.load_quiz_record(self.files_dir, quiz_id)
        except EttaError:
            raise _NotCarried("its saved copy was not found among the work set aside")
        changes = quizlog.changes_of(step.get("change"))
        if not changes:
            raise _NotCarried(words["lost"])
        here = self._record_here(target)
        held = quizlog.held_changes(here, changes)
        differ = [qid for qid in changes if held.get(qid) == quizlog.OTHER]
        left = {qid: change for qid, change in changes.items() if qid not in held}
        gone = self._no_mistake(step, here, left)
        left = {qid: change for qid, change in left.items() if qid not in gone}
        if (differ or gone) and not left:
            reasons = []
            if differ:
                reasons.append("your other device had already %s %s of it in another way, and %s"
                               % (words["done"], _join(differ), words["once"]))
            if gone:
                reasons.append(_gone_words(gone))
            raise _NotCarried("; ".join(reasons), "E_ALREADY_AMENDED" if differ else "E_BAD_AMEND")
        if not left:
            return ALREADY, None
        try:
            out = quizflow.amend(self.home, state, self.cur, target, left, stamp)
        except EttaError as exc:
            if exc.code == "E_BAD_AMEND" and here and quizlog.owed(self.home, here) is not None:
                raise _NotCarried(CHANGE_WAITS, exc.code, detail=exc.message)
            if exc.code == "E_AMEND_TOO_LATE" and here and not quizlog.has_log(here):
                raise _NotCarried(CHANGE_NO_LOG, exc.code, detail=exc.message)
            raise
        self._note_files(out)
        return CARRIED, self._change_item(step, record, target, differ, gone)

    def _no_mistake(self, step, here: _Record, qids):
        """{question id: why} for the questions a relabel step cannot relabel in this record's copy of the
        quiz. Empty when that copy cannot be read: quiz amend then says what is wrong."""
        if step["action"] != "quiz_relabel" or not here:
            return {}
        found = {}
        for qid in qids:
            why = quizflow.relabel_blocked(here, qid)
            if why is not None:
                found[qid] = why
        return found

    def _change_item(self, step, record: _Record, target, differ, gone=None):
        words = CHANGE_WORDS[step["action"]]
        what = words["what"] % self._words_of(step["quiz"], record)
        text = "%s from %s was added." % (what[:1].upper() + what[1:], self._date_of(step))
        part = what
        if differ:
            # Said in the part as well, because the account for the learner is made of the parts.
            text += (" Your other device had already %s %s of it in another way; %s."
                     % (words["done"], _join(differ), words["kept"]))
            part += (" (except %s, which your other device had already %s in another way; %s)"
                     % (_join(differ), words["done"], words["kept"]))
        if gone:
            said = _gone_words(gone)
            text += " %s." % (said[:1].upper() + said[1:])
            part += " (except %s)" % _gone_words(gone, which=True)
        return self._item("quiz", step, text, part=part, quiz_id=step["quiz"], now=target)

    def _record_here(self, quiz_id) -> _Record:
        """This folder's record of a quiz, or an empty one when it cannot be read: quiz amend then says
        what is wrong."""
        try:
            return store.load_quiz_record(self.home, quiz_id)
        except EttaError:
            return {}

    def _judgments(self, source):
        """The tutor's judgments of a recorded quiz as they were sent, checked to give the first result
        again for every question (quizlog.first_judgments).

        The table goes to quizflow.record whole. Beside "judgments" it may hold "key_credited": answers
        the key credited at first grading that the checker as it is now would not. No judgment was ever
        sent for them, so passing only the "judgments" would lose them."""
        record = source["record"]
        if record is None:
            raise _NotCarried("it was never marked")
        found = quizlog.first_judgments(record)
        if found is None:
            raise _NotCarried("its grading could not be repeated exactly")
        return found

    # --- lessons, notes, settings, projects --------------------------------------------------------

    def _concept(self, step):
        cid = step.get("concept")
        if not isinstance(cid, str) or not self.cur.has(cid):
            raise _NotCarried("this version of Etta does not know that topic", "E_UNKNOWN_CONCEPT")
        return cid

    def _do_lesson_start(self, step, state, stamp):
        cid = self._concept(step)
        out = lessons.start(self.home, state, self.cur, cid, stamp,
                            skip_prerequisites=bool(step.get("skipped_prerequisites")))
        self._note_files(out)
        return CARRIED, self._lesson_item(step, cid, started=True)

    def _do_lesson_done(self, step, state, stamp):
        cid = self._concept(step)
        notes = self._lesson_notes(cid) if step.get("notes") else None
        if notes and "page_left" not in step:       # asked once: a step run again finds its own first pass
            here, mine = _page_text(_read_text(self.home, self._page_place(cid))), _page_text(self._page_set_aside(cid))
            step["page_left"] = bool(here) and mine != here and mine in here
            self.save()
        rungs = step.get("rungs") if type(step.get("rungs")) is int else 0
        worked = step.get("worked") if isinstance(step.get("worked"), str) else None
        out = lessons.done(self.home, state, self.cur, cid, stamp, rungs=rungs, worked=worked, notes_text=notes)
        self._note_files(out)
        return CARRIED, self._lesson_item(step, cid, started=False)

    def _lesson_notes(self, cid):
        """The lesson notes set aside for a concept, or None when the lesson is to be finished here with
        no page.

        When the newer record has its own, different notes, both are kept, its own first. When one page
        holds the whole of the other, the longer one is kept: a page that is only a part of the saved one
        never replaces it, and a step run again after its page was written finds its own first pass."""
        mine = _page_text(self._page_set_aside(cid))
        if not mine or self._page_replaced_here(cid):
            return None
        page = _read_text(self.home, self._page_place(cid))
        theirs = _page_text(page)
        if not theirs or theirs in mine:
            return mine
        if mine in theirs:
            return _notes_body(page)
        return _notes_body(page) + "\n\n" + mine

    def _page_set_aside(self, cid):
        """The lesson page set aside for a concept, or None. Where the sitting wrote none (a lesson taught
        again without notes), it is the page the folder had before: _mark_describing and
        _page_replaced_here tell that case."""
        path = self._page_path_set_aside(cid)
        return _read_text(self.files_dir, path) if path else None

    def _page_path_set_aside(self, cid):
        for entry in self.manifest.get("files") or []:
            path = entry.get("path") or ""
            parts = path.split("/")
            if len(parts) == 3 and parts[0].lower() == "lessons" and parts[2].startswith(cid + "-"):
                return path
        return None

    def _page_replaced_here(self, cid):
        """Whether the lesson page set aside for a concept is, byte for byte, a page that a correction on
        this record replaced since the common point.

        A lesson taught again without notes leaves the page as it was, and that page is set aside with it.
        Kept beside this record's page, it would put back the very text the other device's correction took
        out. From 1.16 the lesson's event says that it wrote no page; an event written by 1.15.0 cannot,
        and this is the one sure sign. Without it nothing says what the page is, and both pages are kept
        (_lesson_notes)."""
        path = self._page_path_set_aside(cid)
        data = _read_bytes(self.files_dir, path) if path else None
        if data is None:
            return False
        digest = hashlib.sha256(data).hexdigest()
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        return any(event.get("type") == "lesson_notes" and _payload(event).get("concept") == cid
                   and _payload(event).get("was") == digest for event in newer)

    def _page_place(self, cid):
        meta = self.cur.meta(cid)
        return "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))

    def _do_lesson_notes(self, step, state, stamp):
        """Correct the lesson's page again on this record; the corrected text is the page set aside, the
        last one the sitting wrote. What is done is asked in this order:
          - an earlier step of this replay brought that page (_page_brought): its text stays, and the
            correction's own event is saved, by which it is found when the sitting comes again;
          - this record's page is the corrected one already: nothing is written or said;
          - this record's page is the one the correction replaced, or there is none: the corrected text is
            the page;
          - anything else: each device changed the page. Both versions are kept, also when one holds the
            whole of the other: a sentence one device took out is still in the longer text, so keeping
            that one alone would put it back without a word.

        The step keeps, before the page is touched, the digest the page then had ("page_was") and whether
        both texts were kept ("both_kept"). So when it is run again after a call that stopped between
        writing the page and saving the event, it finds its own first pass, and saves the event of a step
        that ran through."""
        cid = step.get("concept")
        known = isinstance(cid, str) and self.cur.has(cid)
        if not known or not store.row(state, cid).get("lesson_done"):
            if self._lesson_named(cid):
                return SKIPPED, None
            self._concept(step)
            raise _NotCarried("that lesson is not finished in this record", "E_USAGE")
        mine = _page_text(self._page_set_aside(cid))
        if not mine:
            raise _NotCarried("its page was not found among the work set aside")
        place = self._page_place(cid)
        data = _read_bytes(self.home, place)
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        here = _page_text(_read_text(self.home, place))
        resumed = "page_was" in step
        replaced = digest is not None and digest == step.get("was")
        brought = here and self._page_brought(cid)
        if not (resumed or brought) and (here == mine or (digest is not None and digest == step.get("now"))):
            return ALREADY, None
        if brought:
            text = here
            step["describe"] = False                # the step that brought the page says so
        elif resumed and digest != step["page_was"] and here and mine in here:
            text = here                             # this step's own first pass wrote the page
        elif replaced or not here:
            text = mine
        else:
            text = here + "\n\n" + mine
        if not resumed:
            step.update(page_was=digest, both_kept=text is not mine, notes=True)
            self.save()
        out = lessons.rewrite_notes(self.home, state, self.cur, cid, stamp, text, was=step["page_was"])
        self._note_files(out)
        return CARRIED, self._notes_item(step, cid)

    def _page_brought(self, cid):
        """Whether an earlier step of this replay, the sitting's lesson on a concept or a correction,
        brought the page set aside to this record. A lesson that left a longer page as it was
        ("page_left") did not: a correction may have taken text out of it. Nor does a step found in the
        record by its origin count: the sitting may have been shorter then, and its page an earlier one."""
        return any(other.get("concept") == cid and other.get("notes") and other.get("outcome") == CARRIED
                   and not other.get("page_left") for other in self.progress["steps"])

    def _lesson_named(self, cid):
        return any(other.get("action") == "lesson_done" and other.get("concept") == cid
                   and other.get("outcome") == NOT_CARRIED and other.get("item")
                   for other in self.progress["steps"])

    def _do_note(self, step, state, stamp):
        preference = bool(step.get("preference"))
        if step.get("heard") is not None and self._note_stands(step, state, preference):
            return ALREADY, None
        out = lessons.add_note(self.home, state, step.get("text") or "", stamp, preference=preference)
        self._note_files(out)
        item = self._note_item(step, out["preference" if preference else "note"]["text"])
        for gone in out.get("dropped") or []:       # it may be one the learner cannot do without: name it
            words = ('oldest of your requests, "%s", was let go to make room; say so if you still want it'
                     % gone)
            item["text"] += " The %s." % words
            item["part"] += " (the %s)" % words
        return CARRIED, item

    def _note_stands(self, step, state, preference):
        """Whether a note or a preference that the newer record was told since the common point (the
        step's "heard": the latest original time it was) needs no adding.

        The record keeps a few of each, newest first, so a text it was told may have been pushed out
        since. This is asked when the step's turn comes, because earlier steps of the same sitting change
        the profile. It needs no adding when the profile holds it, and when adding it would put it above
        something said after it, or push that out."""
        text = " ".join(str(step.get("text") or "").split())        # as lessons.add_note stores it
        learner = state.get("learner") if isinstance(state.get("learner"), dict) else {}
        kept = [item for item in learner.get("preferences" if preference else "notes") or []
                if isinstance(item, dict)]
        if any(item.get("text") == text for item in kept):
            return True
        if _time_key(step.get("at")) <= step["heard"]:
            return True
        limit = C.PREFERENCES_KEPT if preference else C.NOTES_KEPT
        if len(kept) < limit:
            return False                # there is room
        said = self._last_said("preference" if preference else "note", kept[limit - 1].get("text"))
        return said is not None and said > _time_key(step.get("at"))

    def _last_said(self, kind, text):
        """The latest original time at which this record was told a note or a preference with this text
        since the common point, or None: the entry is then from before the sitting."""
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        return _Known(newer).heard(kind, text)

    def _do_setting(self, step, state, stamp):
        """The later change stands, by original time, when both devices changed the setting."""
        key, value = step.get("key"), step.get("value")
        if key not in settings.SETTING_KEYS + settings.LEARNER_SETTINGS or not _setting_value(key, value):
            raise _NotCarried("this version of Etta does not know that setting")
        label, shown = SETTING_WORDS[key], _value_words(key, value)
        other = step.get("other")
        if other and _time_key(other.get("at")) > _time_key(step["at"]):
            return NOT_CARRIED, self._item(
                "setting", step, "Your %s was changed on both devices. The later change, to %s on your other "
                "device, is kept, so this device's change to %s was not applied."
                % (label, _value_words(key, other.get("value")), shown), key=key)
        saved = settings.apply(self.home, state, key, value, stamp)
        self._note_files(saved)
        return CARRIED, self._setting_item(step)

    def _do_project_record(self, step, state, stamp):
        pid, name = step.get("project"), step.get("evaluation")
        result = projects.read_evaluation(self.files_dir, pid, name) if name else None
        if result is None:
            raise _NotCarried("it was saved before Etta kept project reviews in a form that can be added "
                              "again; its feedback file is kept, and the work can be reviewed again")
        out = projects.record(self.home, state, self.cur, pid, result, stamp)
        self._note_files(out)
        return CARRIED, self._project_item(step, out["score"])

    # --- files ----------------------------------------------------------------------------------------

    def _copy_files(self, step):
        """Copy the learner's files set aside where the newer record lacks them. Left alone
        (_replaced_files): the files of quizzes this record has under other ids, those of the quiz in
        progress, and the files of project reviews replayed, which are written again under the replay's
        date."""
        skip = self._replaced_files()
        copied, differ = [], []
        for entry in self.manifest.get("files") or []:
            path = entry.get("path")
            if not isinstance(path, str) or path in skip or _quiz_file_of(path, skip):
                continue
            data = _read_bytes(self.files_dir, path)
            if data is None:
                continue
            here = _read_bytes(self.home, path)
            if here is None:
                mtime = entry.get("mtime_ns")
                store.write_raw(self.home, path, data, mtime if isinstance(mtime, str) and mtime.isdigit() else None)
                copied.append(path)
                self._note_files({"dirty": [path]})
            elif here != data and _learners_own(path):
                differ.append(path)
        items = []
        if copied:
            items.append(self._item("files", step, "%s your other device did not have %s added: %s."
                                    % (_count(len(copied), "file"), "was" if len(copied) == 1 else "were",
                                       ", ".join(copied)),
                                    part="%s your other device did not have (%s)" % (
                                        _count(len(copied), "file"), _file_kinds(copied)),
                                    paths=copied))
        if differ:
            items.append(self._item("files", step, "Your other device has its own version of %s, which %s kept; "
                                    "this device's version was not added." % (", ".join(differ),
                                                                              "is" if len(differ) == 1 else "are"),
                                    paths=differ))
        step["files"] = {"copied": copied, "differ": differ}
        if copied:
            step["item"] = items[0]
        if differ:
            step["item_differ"] = items[-1]
        return (CARRIED if copied else SKIPPED), (items[0] if copied else None)

    def _replaced_files(self):
        """Paths, and ("quiz", quiz id) for all the files of a quiz."""
        skip = set()
        for quiz_id, info in self.progress["quizzes"].items():
            if info.get("source") == "pending" or (info.get("now") and info.get("now") != quiz_id):
                skip.add(("quiz", quiz_id))
        for step in self.progress["steps"]:
            if step.get("action") == "project_record" and step.get("outcome") == CARRIED:
                name = step.get("evaluation")
                folder = "projects/%s/" % step.get("project")
                if isinstance(name, str):
                    skip.add(folder + name)
                    if name.startswith("evaluation-") and name.endswith(".json"):
                        skip.add(folder + "feedback-" + name[len("evaluation-"):-len(".json")] + ".md")
        return skip

    def _note_files(self, out):
        """Add the files a command wrote ("dirty") and deleted ("removed") to the replay's own lists, in
        which a file stands only under what was done to it last."""
        written, deleted = self.progress["dirty"], self.progress["removed"]
        for path in (out or {}).get("dirty") or []:
            if path in deleted:
                deleted.remove(path)
            if path not in written:
                written.append(path)
        for path in (out or {}).get("removed") or []:
            if path in written:
                written.remove(path)
            if path not in deleted:
                deleted.append(path)

    # --- what is said -----------------------------------------------------------------------------------

    def _item(self, what, step, text, part=None, **extra):
        item = {"kind": what, "text": text, "at": step.get("at"), "seq": step.get("seq")}
        if part is not None:
            item["part"] = part
        item.update(extra)
        return item

    def _refused(self, step, reason, code=None, detail=None):
        item = self._refused_item(step, reason, code)
        if detail:
            item["detail"] = " ".join(str(detail).split())
        return item

    def _refused_item(self, step, reason, code):
        quiz_id = step.get("quiz")
        when = self._date_of(step)
        if quiz_id:
            words = self._words_of(quiz_id)
            if step["action"] in CHANGE_TYPES:
                what = CHANGE_WORDS[step["action"]]["what"] % words
                text = "%s from %s could not be added: %s." % (what[:1].upper() + what[1:], when, reason)
            elif step["type"] == "pending quiz" or (self.progress["quizzes"].get(quiz_id) or {}).get("source") == "pending":
                text = ("The %s you were in the middle of could not be opened again: %s. You can take a fresh "
                        "one." % (words, reason))
            else:
                text = "The %s from %s could not be added: %s. You can take it again." % (words, when, reason)
            return self._item("quiz", step, text, quiz_id=quiz_id, code=code)
        if step["action"] in ("lesson_start", "lesson_done"):
            title = self._title(step.get("concept"))
            return self._item("lesson", step, "The lesson on %s from %s could not be added: %s." % (title, when, reason),
                              concept=step.get("concept"), code=code)
        if step["action"] == "lesson_notes":
            return self._item("lesson notes", step, "The corrected notes for the lesson on %s from %s could not be "
                              "added: %s." % (self._title(step.get("concept")), when, reason),
                              concept=step.get("concept"), code=code)
        if step["action"] == "note":
            return self._item("note", step, 'The note "%s" could not be added: %s.' % (step.get("text"), reason),
                              code=code)
        if step["action"] == "setting":
            return self._item("setting", step, "The change to your %s could not be added: %s."
                              % (SETTING_WORDS.get(step.get("key"), "settings"), reason), code=code)
        if step["action"] == "project_record":
            return self._item("project", step, "The review of your project %s from %s could not be added: %s."
                              % (self._project_title(step.get("project")), when, reason),
                              project=step.get("project"), code=code)
        return self._item("other", step, "Work from %s could not be added: %s." % (when, reason), code=code)

    def _open_item(self, step, now_id) -> Optional[Dict[str, Any]]:
        if not step.get("describe"):
            return None
        info = self.progress["quizzes"].get(step["quiz"]) or {}
        if info.get("source") != "pending":
            return None
        source = self._source(step["quiz"])
        words = self._words_of(step["quiz"])
        # The words go by the quiz as this record holds it now. The sitting's own copy can say
        # less: answers the other device put in stand, and a quiz holding them is not waiting.
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        theirs = mine.get("answers") if isinstance(mine, dict) and mine.get("quiz_id") == now_id else None
        if source.get("answers") is not None:
            text = "The %s you were in the middle of is open again, with your answers in, ready to be graded." % words
            part = "the %s you were in the middle of (open again, with your answers in" % words
            if info.get("replaced"):
                text += " Your record had other answers put in for it; the ones from this device replaced them."
                part += ", which replaced the other answers your record had for it"
            elif info.get("replaced_saved"):
                over, one = info["replaced_saved"], len(info["replaced_saved"]) == 1
                text += (" Your record had %s saved to %s; the ones from this device replaced %s."
                         % ("a different answer" if one else "different answers", _join(over), "it" if one else "them"))
                part += (", which replaced the different %s your record had saved to %s"
                         % ("answer" if one else "answers", _join(over)))
            part += ")"
        elif isinstance(theirs, dict):
            text = ("The %s you were in the middle of is open, with the answers from your other device in, ready "
                    "to be graded." % words)
            part = "the %s you were in the middle of (open, with the answers from your other device in" % words
            saved = source.get("saved_answers") if isinstance(source.get("saved_answers"), dict) else {}
            if isinstance(step.get("saved"), list) and now_id == step["quiz"]:
                saved = {qid: saved[qid] for qid in step["saved"] if qid in saved}   # as _do_quiz_start
            left = [qid for qid in saved if theirs.get(qid) != saved[qid]]
            if left:
                one = len(left) == 1
                text += (" The %s this device saved partway %s not added."
                         % ("answer" if one else "answers", "was" if one else "were"))
                part += "; the %s this device saved partway %s not added" % ("answer" if one else "answers",
                                                                            "was" if one else "were")
            part += ")"
        else:
            text = "The %s you were in the middle of is open again, waiting for your answers." % words
            part = "the %s you were in the middle of (open again, waiting for your answers" % words
            over = info.get("replaced_saved")
            if over:
                one = len(over) == 1
                text += (" Your record had %s saved to %s; the %s this device had saved replaced %s."
                         % ("a different answer" if one else "different answers", _join(over),
                            "one" if one else "ones", "it" if one else "them"))
                part += ("; the %s this device had saved to %s replaced the %s your record had"
                         % ("answer" if one else "answers", _join(over), "one" if one else "ones"))
            part += ")"
        return self._item("quiz in progress", step, text, part=part, quiz_id=step["quiz"], now=now_id)

    def _quiz_item(self, step, now_id, score):
        words = self._words_of(step["quiz"])
        mark = ""
        if isinstance(score.get("correct"), int) and isinstance(score.get("total"), int):
            mark = " (%d of %d)" % (score["correct"], score["total"])
        text = "The %s from %s was added%s." % (words, self._date_of(step), mark)
        part = "the %s%s" % (words, mark)
        info = self.progress["quizzes"].get(step["quiz"]) or {}
        if info.get("replaced"):
            text += " Your record had other answers put in for it; it was graded with the ones from this device."
            part += " (graded with this device's answers, which replaced the other answers your record had for it)"
        elif info.get("replaced_saved"):
            over, one = info["replaced_saved"], len(info["replaced_saved"]) == 1
            text += (" Your record had %s saved to %s; it was graded with the ones from this device."
                     % ("a different answer" if one else "different answers", _join(over)))
            part += (" (graded with this device's answers, which replaced the different %s your record had saved "
                     "to %s)" % ("answer" if one else "answers", _join(over)))
        return self._item("quiz", step, text, part=part, quiz_id=step["quiz"], now=now_id)

    def _lesson_item(self, step, cid, started):
        title = self._title(cid)
        if started:
            return self._item("lesson", step, "The lesson you started on %s on %s was added."
                              % (title, self._date_of(step)), part="the lesson you started on %s" % title, concept=cid)
        return self._item("lesson", step, "The lesson on %s from %s was added." % (title, self._date_of(step)),
                          part="the lesson on %s" % title, concept=cid)

    def _notes_item(self, step, cid):
        title = self._title(cid)
        part = "the corrected notes for the lesson on %s" % title
        if step.get("both_kept"):
            return self._item("lesson notes", step, "Your record had another version of the notes for the lesson "
                              "on %s. The page now holds both versions, the record's own first." % title,
                              part=part + " (your record had another version of the page, so it now holds both, "
                              "the record's own first)", concept=cid)
        return self._item("lesson notes", step, "The corrected notes for the lesson on %s from %s were added."
                          % (title, self._date_of(step)), part=part, concept=cid)

    def _note_item(self, step, text):
        if step.get("preference"):
            return self._item("note", step, 'What you asked for ("%s") was kept.' % text,
                              part='what you asked for ("%s")' % text)
        return self._item("note", step, 'The note "%s" was added.' % text, part='the note "%s"' % text)

    def _setting_item(self, step):
        key = step.get("key")
        label, shown = SETTING_WORDS.get(key, "settings"), _value_words(key, step.get("value"))
        text = "Your %s was set to %s." % (label, shown)
        part = "your %s set to %s" % (label, shown)
        other = step.get("other")
        if other:
            text = ("Your %s was changed on both devices; this device's later change, to %s, is kept (your "
                    "other device had set %s)." % (label, shown, _value_words(key, other.get("value"))))
            part += " (it was changed on both devices; this later change is kept)"
        return self._item("setting", step, text, part=part, key=key)

    def _project_item(self, step, score):
        title = self._project_title(step.get("project"))
        mark = " (%d out of 100)" % score if type(score) is int else ""
        return self._item("project", step, "The review of your project %s from %s was added%s."
                          % (title, self._date_of(step), mark),
                          part="the review of your project %s%s" % (title, mark), project=step.get("project"))

    def _landed_item(self, step, payload):
        """The item of a step that landed in an interrupted call: the same one it gives when it runs to
        its end."""
        action = step["action"]
        if action in ("lesson_start", "lesson_done") and step.get("describe"):
            return self._lesson_item(step, step.get("concept"), started=action == "lesson_start")
        if action == "lesson_notes":
            return self._notes_item(step, step.get("concept"))
        if action == "note":
            return self._note_item(step, payload.get("text") or step.get("text"))
        if action == "setting":
            return self._setting_item(step)
        if action == "project_record":
            return self._project_item(step, payload.get("score"))
        return None

    def _words_of(self, quiz_id, record=None):
        if record is None:
            try:
                record = self._source(quiz_id)
            except _NotCarried:
                record = {}
        return _quiz_words(self.cur, record.get("kind"), record.get("concept"), record.get("title"),
                           record.get("concepts"))

    def _title(self, cid):
        if isinstance(cid, str) and self.cur.has(cid):
            return self.cur.meta(cid)["title"]
        return str(cid)

    def _project_title(self, pid):
        try:
            return self.cur.project(pid)["title"]
        except Exception:
            return str(pid)

    def _date(self, when):
        if when is None:
            return "an earlier sitting"
        return _day_words(clock.today(self.settings, when), clock.today(self.settings, self.now).year)

    def _date_of(self, step):
        return self._date(clock.parse_iso(step.get("at")))

    def result(self):
        steps = self.progress["steps"]
        carried = [step["item"] for step in steps if step.get("outcome") == CARRIED and step.get("item")]
        not_carried = [step["item"] for step in steps if step.get("outcome") == NOT_CARRIED and step.get("item")]
        not_carried.extend(step["item_differ"] for step in steps if step.get("item_differ"))
        moved = self._moved()
        out = {"done": self.progress["done"], "carried": carried, "not_carried": not_carried,
               "moved": moved, "pending_quiz": self._pending_result(),
               "already": sum(1 for step in steps if step.get("outcome") == ALREADY),
               "events": self.progress.get("events"), "point_in_folder": self.progress.get("point_in_folder"),
               "replay_file": os.path.join(self.aside_dir, REPLAY_FILE),
               "dirty": list(self.progress["dirty"]), "removed": list(self.progress["removed"])}
        out["say"] = _say(carried, not_carried, moved, out["done"])
        return out

    def _moved(self):
        """{"from", "to", "text"} when replayed work was recorded under a later date than its own, else
        None.

        The dates are put into words as they were kept (_stamp): a date taken for a time and brought to
        the learner's time zone again could name another day. For a day after today the sentence says
        whose date it is: the record's own newest work, dated there before the replay began (also when a
        plan did not keep "newest_before"), or earlier work of the sitting."""
        days_from, days_to = [], []
        for step in self.progress["steps"]:
            moved = step.get("moved")
            if step.get("outcome") != CARRIED or not isinstance(moved, list) or len(moved) != 2:
                continue
            was, now = clock.parse_date(moved[0]), clock.parse_date(moved[1])
            if was is None or now is None:
                continue
            if was not in days_from:
                days_from.append(was)
            if now not in days_to:
                days_to.append(now)
        if not days_from:
            return None
        target = max(days_to)
        names = [_day_words(day, target.year) for day in sorted(days_from)]
        settings = store.load(self.home).get("settings")
        today = clock.today(settings, self.now)
        which = "the day it was added here"
        if target > today:
            before = clock.parse_iso(self.progress.get("newest_before"))
            on_record = "newest_before" not in self.progress or (before is not None
                                                                 and clock.today(settings, before) >= target)
            which = MOVED_TO_NEWEST if on_record else MOVED_TO_SITTING
        one = len(names) == 1
        text = ("The work from %s is recorded under %s, %s, so %s %s not count as %s. "
                "The day streak this device had was not carried over: %s."
                % (_join(names), _day_words(target, target.year), which, _join(names), "does" if one else "do",
                   "a study day" if one else "study days", self._streak_words()))
        return {"from": [day.isoformat() for day in sorted(days_from)], "to": target.isoformat(), "text": text}

    def _streak_words(self):
        """The streak is taken as it stands on the day of this replay, not as it was last stored: work
        that is not study (a note, a setting) leaves the stored number as it was, and that streak may have
        run out since."""
        state = store.load(self.home)
        current = gamify.current_streak(state, clock.today(state.get("settings"), self.now))
        if current < 1:
            return "your streak starts again the next time you study"
        if current == 1:
            return "your streak restarts, and stands at 1 day"
        return "your streak is counted from the days in this record alone, and stands at %d days" % current

    def _pending_result(self) -> Optional[Dict[str, Any]]:
        for quiz_id, info in self.progress["quizzes"].items():
            if info.get("source") == "pending" and info.get("state") == "open" and info.get("now"):
                mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
                if isinstance(mine, dict) and mine.get("quiz_id") == info["now"]:
                    return {"quiz_id": info["now"], "answered": mine.get("answers") is not None,
                            "kind": mine.get("kind"), "concept": mine.get("concept"), "was": quiz_id}
        return None


# --- what the newer record holds ------------------------------------------------------------------

class _Known(object):
    """The newer record's events after the common point, indexed to drop what it already holds."""

    def __init__(self, newer):
        self.by_origin = {}             # {(type, origin): event}
        self.heard_at = {}              # {(type, text): the latest original time of a note or preference}
        self.latest = {}                # {setting name: the last event that changed it}
        self.changes = {}               # {setting name: [{"at", "value"}]}
        self.quiz_ids = set()           # the quizzes the other device did something with
        self.changed_here = set()       # settings an earlier step of the sitting being planned will change
        for event in newer:
            kind, payload = event.get("type"), _payload(event)
            if _origin(event) is not None:
                self.by_origin.setdefault((kind, _origin(event)), event)
            if isinstance(payload.get("quiz_id"), str):
                self.quiz_ids.add(payload["quiz_id"])
            if kind in ("note", "preference") and isinstance(payload.get("text"), str):
                key = (kind, payload["text"])
                self.heard_at[key] = max(self.heard_at.get(key, ""), _time_key(_original_text(event)))
            if kind == "setting" and isinstance(payload.get("key"), str):
                self.latest[payload["key"]] = event
                self.changes.setdefault(payload["key"], []).append(
                    {"at": _original_text(event), "value": payload.get("value")})

    def match(self, event):
        """The newer record's event holding the same action as a set-aside event, or None: the event of
        the same type with the same origin. Nothing else is compared, not the time, the topic or the quiz
        id: two devices can do the same kind of thing in the same second, and those are two actions. The
        one exception is a setting the record holds at that value already."""
        kind, payload = event.get("type"), _payload(event)
        same = self.by_origin.get((kind, _origin(event))) if _origin(event) is not None else None
        if same is not None:
            return same
        if kind == "setting":
            return self._same_setting(payload)
        return None

    def heard(self, kind, text):
        """The latest original time (_time_key) at which the newer record was told this note or
        preference, or None."""
        return self.heard_at.get((kind, text)) if isinstance(text, str) else None

    def _same_setting(self, payload):
        """The record's latest change to a setting when it left the setting at this value, else None. It
        does not count once an earlier step of the same sitting is going to change that setting: the
        record will not hold the value any more when this step's turn comes."""
        key, value = payload.get("key"), _value_key(payload.get("value"))
        if key in self.changed_here:
            return None
        latest = self.latest.get(key) if isinstance(key, str) else None
        if latest is not None and _value_key(_payload(latest).get("value")) == value:
            return latest
        return None

    def other_setting(self, key, value):
        found = [change for change in self.changes.get(key) or [] if _value_key(change["value"]) != _value_key(value)]
        if not found:
            return None
        return max(found, key=lambda change: _time_key(change["at"]))


def _wrote(step, event):
    """Whether `event`, of this record, was written by `step`. The step that opens the quiz in progress
    again repeats no event and has no origin: its events name the sitting's quiz as the quiz they repeat."""
    if isinstance(step.get("origin"), str):
        return _origin(event) == step["origin"]
    return bool(step.get("quiz")) and _payload(event).get("replayed_quiz") == step["quiz"]


def _same_questions(mine: typed.PendingQuiz, source):
    """Whether the folder's quiz in progress (`mine`) holds the questions of `source` exactly, in the same
    order. The ids and the figures, which quiz new makes itself, are left out."""
    try:
        held = store.unseal(mine["sealed"])
    except Exception:
        return False
    if not isinstance(held, list):
        return False

    def bare(questions):
        return [{key: value for key, value in question.items() if key not in ("id", "figure")}
                for question in questions if isinstance(question, dict)]
    return bare(held) == bare(source["questions"])


def _quiz_ends(events):
    """(the ids of the quizzes these events record, {quiz id: its last quiz_submit's sequence number})."""
    recorded = set()
    last_submit = {}
    for event in events:
        quiz_id = _payload(event).get("quiz_id")
        if event.get("type") in RECORD_TYPES and _is_quiz_id(quiz_id):
            recorded.add(quiz_id)
        if event.get("type") == "quiz_submit" and _is_quiz_id(quiz_id):
            last_submit[quiz_id] = event["seq"]
    return recorded, last_submit


def _newer_events(home, point):
    """(whether this folder holds the common point's own line, its events after that point). When it does
    not hold the line (the newer record's history was rewritten), the events are those whose original time
    is at or after the common point's."""
    seq, tip = point.get("seq"), point.get("tip")
    held, after, every = False, [], []
    for path in store.history_paths(home):
        for raw, event in _lines(path):
            if event["seq"] == seq and isinstance(tip, str) and syncids.tip_hash(raw) == tip.lower():
                held = True
            if type(seq) is int and event["seq"] > seq:
                after.append(event)
            every.append(event)
    if held:
        return True, sorted(after, key=lambda event: event["seq"])
    since = _time_key(point.get("at"))
    found = [event for event in every if not since or _time_key(_original_text(event)) >= since]
    return False, sorted(found, key=lambda event: event["seq"])


def _events_after(home, seq):
    found = []
    for path in reversed(store.history_paths(home)):
        lines = [event for _raw, event in _lines(path)]
        found.extend(event for event in lines if event["seq"] > seq)
        if any(event["seq"] <= seq for event in lines):
            break
    return sorted(found, key=lambda event: event["seq"])


def _lines(path):
    """[(line bytes without the line ending, event)] of one day file; damaged lines are skipped."""
    out = []
    try:
        handle = open(path, "rb")
    except OSError:
        return out
    with handle:
        for data in handle:
            raw = data[:-1] if data.endswith(b"\n") else data
            raw = raw[:-1] if raw.endswith(b"\r") else raw
            if not raw.strip():
                continue
            try:
                event = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            if isinstance(event, dict) and type(event.get("seq")) is int:
                out.append((raw, event))
    return out


def _newest_time(state):
    times = [clock.parse_iso(state.get("updated_at")),
             clock.parse_iso((state.get("activity") or {}).get("last_event_at")
                             if isinstance(state.get("activity"), dict) else None)]
    times = [when for when in times if when is not None]
    return max(times) if times else None


# --- small helpers -----------------------------------------------------------------------------------

def _settled(step, outcome, item=None):
    step.update(status="done", outcome=outcome)
    if item is not None:
        step["item"] = item
    return step


def _settle_waiting(steps, quiz_id, outcome):
    for other in steps:
        if other.get("quiz") == quiz_id and other["status"] == "todo":
            _settled(other, outcome)


def _quiz_info():
    """A new entry of the plan's "quizzes": "now" is the id the quiz has in this record, and "state" is
    one of todo, present, open, recorded and not carried. Added as they become known: "source" (record or
    pending), "placement", "started_here", "replaced" and "replaced_saved"."""
    return {"now": None, "state": "todo"}


def _payload(event):
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _quiz_payload(event) -> _QuizPayload:
    """The payload of a quiz's event, to be read under its declaration in typed.py."""
    return cast(_QuizPayload, _payload(event))


def _requests_left(event):
    """The (id, kind) of every request on the list as this event's save left it, or None when the save did
    not change the list. store writes the list whole whenever it changed; an event marked "full" holds the
    whole state, so one without the list left it empty."""
    patch = event.get("patch")
    patch = patch if isinstance(patch, dict) else {}
    if "requests" not in patch and not event.get("full"):
        return None
    listed = patch.get("requests")
    return set((item.get("id"), item.get("kind")) for item in (listed if isinstance(listed, list) else [])
               if isinstance(item, dict))


def _origin(event):
    """An event's origin, or None when the line holds none: such an event is never taken for another."""
    origin = event.get("origin")
    return origin if isinstance(origin, str) and origin else None


def _original_text(event):
    """The time of the action itself: "replayed_from" for an event that was itself replayed."""
    origin = _payload(event).get("replayed_from")
    if isinstance(origin, str) and clock.parse_iso(origin.strip()) is not None:
        return origin.strip()
    at = event.get("at")
    return at if isinstance(at, str) else None


def _time_key(text):
    """ISO time text in one form ("" when it is not a time), so equal times compare equal."""
    when = clock.parse_iso(text.strip()) if isinstance(text, str) else None
    return clock.iso(when) if when is not None else ""


def _value_key(value):
    """A setting's value as JSON text: 1, "1" and true are three different values."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _saved_ids(event):
    saved = _quiz_payload(event).get("saved")
    return [qid for qid in saved if isinstance(qid, str)] if isinstance(saved, list) else []


def _is_quiz_id(quiz_id):
    return isinstance(quiz_id, str) and _QUIZ_ID.fullmatch(quiz_id) is not None


def _read_bytes(folder, relpath):
    try:
        with open(os.path.join(folder, *relpath.split("/")), "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _read_text(folder, relpath):
    data = _read_bytes(folder, relpath)
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _notes_body(text):
    """A lesson notes file without the header lessons.done writes, which ends with a line of three dashes."""
    if not text:
        return None
    marker = "\n---\n\n"
    if text.startswith("# ") and marker in text:
        text = text.split(marker, 1)[1]
    return text.strip() or None


_CORRECTED_LINE = re.compile(r"\A\*Corrected \d{4}-\d{2}-\d{2}\.\*\s*")


def _page_text(text):
    """A lesson page as the tutor wrote it: without the header, and without the line under it that gives
    the day of a correction (lessons.rewrite_notes)."""
    body = _notes_body(text)
    if not body:
        return None
    return _CORRECTED_LINE.sub("", body, count=1).strip() or None


def _quiz_file_of(path, skip):
    parts = path.split("/")
    name = parts[-1]
    if len(parts) == 3 and parts[0].lower() == "quizzes" and name.endswith((".json", ".md")):
        return ("quiz", name.rsplit(".", 1)[0]) in skip
    if len(parts) == 2 and parts[0].lower() == "charts" and name.endswith(".svg"):
        return any(("quiz", quiz_id) in skip for quiz_id in _figure_owners(name))
    return False


def _figure_owners(name):
    """The quiz ids a figure's name could belong to: charts/<quiz id>-<question>.svg."""
    stem = name[:-len(".svg")]
    owners = []
    while "-" in stem:
        stem = stem.rsplit("-", 1)[0]
        owners.append(stem)
    return owners


def _learners_own(path):
    """Whether a file is the learner's own making, so that a different version on each device is worth
    naming. Files the engine writes from the record are written again by the replay or by the commands, so
    a difference in them says nothing."""
    key = partkeys.part_key(path)
    if key in (partkeys.CHARTS, partkeys.OTHER):
        return True
    if key and key.startswith(partkeys.PROJECT_PREFIX):
        name = path.split("/")[-1]
        return not (name == projects.BRIEF_FILE or name.startswith(("feedback-", "evaluation-")))
    return False


def _file_kinds(paths):
    words = {"charts": "charts", "quizzes": "quiz records and reports", "lessons": "lesson notes",
             "projects": "project files"}
    found = []
    for path in paths:
        word = words.get(path.split("/")[0].lower(), "other files")
        if word not in found:
            found.append(word)
    return ", ".join(found)


def _day_words(day, this_year):
    text = "%s %d" % (MONTHS[day.month - 1], day.day)
    if day.year != this_year:
        text += ", %d" % day.year
    return text


def _count(n, noun):
    return "%d %s%s" % (n, noun, "" if n == 1 else "s")


def _join(parts, last="and"):
    parts = list(parts)
    if len(parts) <= 1:
        return "".join(parts)
    return "%s %s %s" % (", ".join(parts[:-1]), last, parts[-1])


def _gone_words(gone, which=False):
    """The questions a relabel left out ({question id: why}, from _no_mistake), in words."""
    said = []
    for why, one, many in ((quizflow.RELABEL_RIGHT, "has since been marked right, so its label was not needed",
                            "have since been marked right, so their labels were not needed"),
                           (quizflow.RELABEL_BLANK, "was left blank, so there is no mistake to relabel",
                            "were left blank, so there are no mistakes to relabel")):
        names = [qid for qid in gone if gone[qid] == why]
        if names:
            said.append("%s%s %s" % (_join(names), ", which" if which else "", one if len(names) == 1 else many))
    return "; ".join(said)


def _say(carried, not_carried, moved, done):
    sentences = []
    parts = [item["part"] for item in carried if item.get("part")]
    if parts:
        sentences.append("Added to your record: %s." % _join(parts))
    elif not not_carried and done:
        sentences.append("Nothing from that sitting needed adding: your record already had all of it.")
    sentences.extend(item["text"] for item in not_carried)
    if moved:
        sentences.append(moved["text"])
    if not done:
        sentences.append("The rest is still being added.")
    return " ".join(sentences)


def _quiz_words(cur, kind, concept, title, concepts=None):
    if isinstance(concept, str) and cur.has(concept):
        title = cur.meta(concept)["title"]
    title = title or concept or "a topic"
    if kind == "mixed":
        count = len(concepts) if isinstance(concepts, list) else 0
        return "mixed review of %d topics" % count if count else "mixed review"
    if kind == "milestone":
        return "milestone review"
    if kind == "placement":
        return "placement check"
    words = {"standard": "quiz on %s", "review": "review of %s", "retry": "retry quiz on %s",
             "testout": "test-out on %s", "check": "check on %s"}
    return words.get(kind, "quiz on %s") % title


def _engine_reason(exc):
    if exc.code in QUIZ_REFUSALS:
        return QUIZ_REFUSALS[exc.code]
    message = " ".join(str(exc.message).split()).rstrip(".")
    return message[:1].lower() + message[1:] if message else "Etta could not add it"


def _setting_value(key, value):
    """Whether a value is of a kind the `set` command stores for that setting."""
    if key == "interests":
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return value is None or isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def _value_words(key, value):
    if value is None or value == []:
        return "nothing (cleared)"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if (key, value) in VALUE_WORDS:
        return VALUE_WORDS[(key, value)]
    if key == "daily_goal_minutes":
        return "%s minutes" % value
    if key == "utc_offset_minutes":
        return "%s minutes from UTC" % value
    return str(value)
