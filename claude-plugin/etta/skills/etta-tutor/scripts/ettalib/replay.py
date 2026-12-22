"""Replay of a sitting set aside onto the newer record (docs/design/SYNC.md, section 7.1).

When two devices both studied and one of them could not save to the shared record, that
device's sitting is set aside (replayaside.py) and its folder takes the newer record. This
module then runs the set-aside sitting's own actions again, in their original order, on top
of the newer record, through the engine's own functions in this process:

    run(home, aside_dir, now)  ->  {"carried", "not_carried", "done", "say", ...}

The engine cannot merge two states: spaced repetition depends on order, and two logs share
sequence numbers. So nothing is merged and nothing is invented. A recorded quiz goes through
quiz new, submit and record again with the same questions, the learner's own answers and the
tutor's own judgments, and the engine works out mastery, schedules and XP from the combined
order. Every XP grant is guarded by the engine itself (once per concept, once per day for a
review, once per project), so nothing is ever granted twice.

Dropped first. Every set-aside event the newer record already holds is dropped before
anything is replayed, so a sitting that did land is never replayed onto itself: quizzes by
quiz id and original time (a quiz replayed earlier has a new quiz id, so a replayed event of
the same type, original time, kind and concept counts too), lessons by concept, type and
time, notes by text, project reviews by project and time, and settings by name and value
when that is still the newer record's value (or by name, value and original time, for the
very same change). A value the newer record held and has since changed is not a match: that
setting was changed on both devices, and the later change stands. Only the newer record's
events after the common point are compared.

What each event becomes (the table of section 7.1):

  quiz_record, testout_failed   quiz new, submit and record (quiz plan first for a mixed or
                                milestone sheet), with the marks the first grading gave a right
                                answer ("set_aside", "not_transfer"), so the score and the credit
                                come out as they did. Not carried when the engine refuses it: a
                                sheet whose reviews the other device already took, a test-out
                                over its daily limit, a question the other device already asked
  the quiz in progress          quiz new with the same questions, then submit if the answers
                                were in; it is left open, as it was
  quiz_amend                    quiz amend on the replayed quiz, for the questions it does not
                                already hold as amended (the event lists every question amended
                                so far, not only its own)
  lesson_start, lesson_done     the same commands with the set-aside notes, rungs and strategy
  note, preference              note (a preference with --preference)
  setting                       set with the same value. A setting both devices changed is
                                named; the later change, by its original time, stands
  project_record                project record with the evaluation kept beside the feedback
  placement, placement_skip,    not replayed; named
  import, rebuild
  quiz_new, quiz_submit,        parts of a quiz (above); a discarded or expired quiz carries
  quiz_save, quiz_discard,      nothing, so nothing is said about it. Answers saved partway are
  quiz_expired                  carried with the quiz in progress
  quiz_relabel                  carried with its quiz when that quiz is replayed (the replayed
                                grading uses the corrected label); named when the quiz is older
  request, requests_cleared,    not replayed, and nothing is said: what the learner asked to do
  request_met                   next is a short list they can ask for again
  charts and other files        copied where the newer record lacks them, with their own
                                modification times

Times. Each replayed event is stamped at the later of its original time and
REPLAY_GAP_SECONDS after the newest event of the record, and carries "replayed_from" with its
original time (store.replay_origin). When that stamp would not fall on the event's own local
date, the event goes under today's date instead (no earlier than `now`): a sitting from an
earlier day is replayed under today's date, and the reply says so. Streak credit for that
day is not recreated.

Resumable. The progress is kept in <aside_dir>/replay.json, written before each event is
replayed (marked "running", with the record's sequence number at that moment) and after it.
When a call is interrupted, the next call looks for the running event's own line in the
history (it carries "replayed_from" with that event's original time): if it is there, the
event landed; if not, it is replayed. Planning afresh is safe as well, because the events
replayed so far are then found in the record and dropped, so a damaged replay.json loses only
the descriptions of what was carried earlier.

This module also re-exports common_point, set_aside, write_sitting_file and read_sitting_file
(and the other readers of a set-aside copy) from replayaside.py, so the interface fixed in
section 12 is whole here. Nothing here touches the store; the only file written outside the
learner's record is replay.json, inside the set-aside folder.

What the replay reads, and what it takes for granted
----------------------------------------------------

The quiz commands (quizflow.py) write the quiz record, the quiz in progress and the quiz
events; this module reads them back. No shared schema ties the two together, so the
reader's side is written down here, from the code below as it stands. A change to what
quizflow writes has to be checked against this list.

From a history event (set aside in events.jsonl, or in this folder's history):
  "seq"                a whole number; a line without one is not an event (_lines).
  "type"               compared with QUIZ_TYPES, RECORD_TYPES, SILENT_TYPES and NAMED_TYPES,
                       and with lesson_start, lesson_done, note, preference, setting,
                       project_record and quiz_relabel. An event of any other type is named
                       to the learner as one this version does not know.
  "at"                 ISO time text: the time of the action, unless the payload holds
                       "replayed_from", which then is (_original_text).
  "payload"            an object; anything else is read as an empty one (_payload).
    "replayed_from"    the original time of a replayed action. store.commit adds it inside
                       store.replay_origin and nothing else does. It is how a replayed event
                       is recognized, both when planning (_Known, _same_quiz) and after an
                       interrupted call (_landed).
    "quiz_id"          on every quiz event. A step is planned for a quiz only when its id
                       has the form of _QUIZ_ID.
    "kind", "concept"  on quiz events. "kind": "placement" marks a placement check. On a
                       replayed quiz event the two stand in for the quiz id, which is new.
    "questions"        on quiz_record and testout_failed: [{"id", "pattern", ...}], the
                       error patterns as first recorded. Read only for the pattern of a
                       question amended since (_recorded_patterns).
    "n_correct", "total"
                       on quiz_record and testout_failed: the score, read only to word the
                       item of a step that landed in an interrupted call.
    "amended"          on quiz_amend: an object keyed by question id. It lists every
                       question amended on that quiz so far, not only this amendment's.
    "concept", "rungs", "worked"
                       on lesson_start and lesson_done.
    "text"             on note and preference.
    "key", "value"     on setting.
    "project", "evaluation", "score"
                       on project_record; "evaluation" is the name of the evaluation file.

From a quiz record (quizzes/YYYY-MM/<quiz id>.json, in the copy set aside):
  "questions"          a list of objects, each with "id" and "type". They are given to quiz
                       new again without "id" and "figure", which quiz new makes itself.
  "answers"            {question id: answer}, as the learner submitted them.
  "results"            [{"id", "verdict", "score", "pattern", "note", "overridden",
                       "feedback", "set_aside", "not_transfer"}], one for each question.
  "amended"            {question id: {"basis", "was": {"verdict", "score"}}} once the quiz
                       has been amended; "was" is the result before the amendment.
  "kind", "concept", "concepts", "title"
                       what the quiz is ("concepts" on a mixed or milestone sheet).
  "hash"               the fingerprint of the questions.
  "felt"               how the quiz felt to the learner, passed to quiz record again.

From the quiz in progress (pending-quiz.json in the copy set aside): "quiz_id", "sealed"
(the questions, opened with store.unseal), "answers" (None until submitted),
"saved_answers", "kind", "concept", "concepts", "title", "hash", "created_at" and
"submitted_at". From this folder's own quiz in progress, also "public" (each question's
"figure" "path", to remove the figures of a quiz this replay started and takes back).

Taken for granted about the writer. These hold only as long as quizflow keeps to them:
  - quiz new numbers the questions by position (q1, q2 and so on) and gives the same
    questions the same "hash". So the answers and judgments of the record, keyed by the old
    question ids, fit the quiz started again; the folder's quiz in progress is known to be
    the one being replayed by its "hash" and "kind" (_quiz_open); and a quiz the other
    device finished is known by its quiz id and "hash" (_home_recorded).
  - A result can be reached again from the record alone: grading.grade_objective on the
    question and the answer, then grading.apply_judgment with a judgment made from the
    result's own fields, gives the same verdict, score, error pattern and lowering marks.
    This one is not trusted: _rebuilt_judgments checks it for every question before the
    quiz is started, and a record that fails is not carried.
  - An amended result keeps only the verdict and score it had before ("was"). Its first
    error pattern is therefore taken from the quiz_record event, and its first note, and
    whether the tutor had overridden the key, are not recovered (_first_result).
  - An amendment does one of three things: it raises a free response's score, it makes
    any other question correct, or it adds a lowering mark (basis "repeat" or
    "not_transfer"). So an amendment is repeated by sending, for each question, the basis
    the record holds with the record's present score (a free response) or the verdict
    "correct" (any other question) (_amend_changes), and a lowering mark that an amendment
    added is left out of the first grading and put back by the replayed amendment
    (_first_marks).
  - Each command's reply lists the files it wrote and deleted as "dirty" and "removed"
    (_note_files). Beyond that, quiz new replies with "quiz_id"; quiz record with "quiz_id"
    and "score": {"correct", "total"}; quiz plan with "concepts": [{"id"}]; project record
    with "score", a whole number; and note with "note" or "preference": {"text"}.

For a reviewer
--------------

What this module owns. The plan of a replay (which set-aside event becomes which step, and
which are dropped, passed over or only named), the running of the steps through the
engine's own commands, the progress file, and the account given to the learner.

What it must never do.
  - Work out mastery, a schedule, a streak or XP. Every change to the record goes through
    the engine's own functions (quizflow, lessons, projects), which apply their own rules
    and guards, or, for a setting and for taking back a quiz this replay started, through
    store.commit as etta.py's `set` and quiz discard do. The only files this module writes
    or removes itself are replay.json, the quiz in progress and its figures around a quiz
    it could not carry, and the learner files copied where the record lacks them.
  - Merge two states, or invent an answer, a judgment or a time. What cannot be repeated
    exactly is not carried, and is named.
  - Change the set-aside copy, apart from replay.json.
  - Replay an action the newer record already holds, or the same step twice.
  - Carry on after a failure of the folder itself (_STOP_CODES): that is raised, and the
    step stays "running" for the next call.

Invariants to hold it to.
  - Steps run in the order of the set-aside events. The progress is saved before each
    engine command and after each step, and a step's "status" only moves forward: todo,
    running, done.
  - Each replayed event carries "replayed_from" with the action's original time, and is
    stamped no earlier than REPLAY_GAP_SECONDS after the newest event the record knows of
    (_stamp).
  - A quiz is graded with judgments that were checked to give its recorded result again,
    or not at all (_judgments).
  - A quiz this replay started and could not carry is taken back (_give_up,
    _drop_started), so it leaves no quiz in progress of its own making behind. The one
    exception is a failure of the folder itself: the quiz then stays open, and the next
    call continues with it.
  - Planning afresh is always safe: what was replayed so far is found in the record and
    dropped (_Known.match).
  - The reply holds metadata only: no answer key and no file contents.

The best order to read it in.
  1. run: the whole of a call.
  2. _Replay.plan with _step_for, _quiz_step and _pending_steps, then _Known: which events
     become steps, and what is dropped first.
  3. _Replay.carry_on, _run_step, _stamp and _landed: how a step runs, is stamped, and is
     picked up after an interruption.
  4. The _do_ methods, one for each "action", with _source, _quiz_open and _give_up for
     the quizzes.
  5. _rebuilt_judgments and its helpers, then _amend_left and _amend_changes: how a
     recorded grading and a correction are repeated.
  6. _copy_files, then result and _say: the files, and what is said.
"""

import collections
import json
import os
import re
from datetime import datetime, timedelta, timezone

from . import clock, curriculum, grading, lessons, partkeys, projects, quizflow, replayaside, store, syncids
from . import constants as C
from .errors import EttaError

# --- the interface of section 12, whole in this module ------------------------------------------

common_point = replayaside.common_point
find_common_point = replayaside.find_common_point
set_aside = replayaside.set_aside
write_sitting_file = replayaside.write_sitting_file
read_sitting_file = replayaside.read_sitting_file
read_aside = replayaside.read_aside
aside_events = replayaside.aside_events
aside_files_dir = replayaside.aside_files_dir

# --- names ---------------------------------------------------------------------------------------

REPLAY_FILE = syncids.REPLAY_FILE      # <aside_dir>/replay.json: the replay's progress
REPLAY_KIND = "sitting-replay"         # replay.json's "kind"
REPLAY_FORMAT = 1                      # replay.json's "format"; a progress file of another format is planned afresh

# What became of one step (a step's "outcome").
CARRIED = "carried"            # replayed onto the newer record
NOT_CARRIED = "not carried"    # could not be replayed; named to the learner
ALREADY = "already there"      # the newer record already held it; dropped before the replay
SKIPPED = "nothing to carry"   # carries no learning (a discarded quiz, an engine-only event), or is part of
                               # another step (the start of a quiz whose record step describes it)

# The events of a quiz, and those of them that record one.
QUIZ_TYPES = ("quiz_new", "quiz_submit", "quiz_record", "testout_failed", "quiz_amend",
              "quiz_discard", "quiz_expired")
RECORD_TYPES = ("quiz_record", "testout_failed")
# Carry nothing a learner did that the newer record lacks: nothing is said about them.
SILENT_TYPES = ("quiz_discard", "quiz_expired", "curriculum_upgrade", "init", "quiz_save",
                "request", "requests_cleared", "request_met")
# Not replayed, and named (section 7.1).
NAMED_TYPES = ("placement", "placement_skip", "import", "rebuild")

# Which event a step writes, to tell on a later call whether an interrupted step landed.
_LANDS_AS = {"quiz_start": ("quiz_new",), "quiz_submit": ("quiz_submit",),
             "quiz_record": RECORD_TYPES, "quiz_amend": ("quiz_amend",),
             "lesson_start": ("lesson_start",), "lesson_done": ("lesson_done",),
             "note": ("note", "preference"),
             "setting": ("setting",), "project_record": ("project_record",)}

# Engine refusals that are about the folder, not about the event: the replay stops, keeps its
# progress, and the next call continues from the same event.
_STOP_CODES = ("E_BUSY", "E_WRITE_FAILED", "E_READONLY", "E_NO_HOME", "E_STATE_UNRECOVERABLE",
               "E_NEWER_SCHEMA", "E_BAD_PATH")

# The settings `set` stores, as etta.py's `set` does: the learner's own fields under "learner",
# everything else under "settings" (see the handoff note in run's docstring).
LEARNER_KEYS = ("name", "goal", "target")
SETTING_KEYS = ("daily_goal_minutes", "new_concepts_per_session", "days_per_week", "quiz_style",
                "math_style", "route", "tz", "utc_offset_minutes")
SETTING_WORDS = {"daily_goal_minutes": "daily study goal", "new_concepts_per_session": "number of new topics a sitting",
                 "days_per_week": "number of study days a week", "quiz_style": "quiz style", "math_style": "math style",
                 "route": "route through the course", "tz": "time zone",
                 "utc_offset_minutes": "time zone offset", "name": "name", "goal": "goal",
                 "target": "target subject"}
VALUE_WORDS = {("quiz_style", "sheet"): "all questions at once", ("quiz_style", "one"): "one question at a time",
               ("math_style", "latex"): "typeset math", ("math_style", "plain"): "plain-text math",
               ("route", "full"): "the whole course in order", ("route", "direct"): "straight toward the target"}

# A quiz id, as the engine makes them: q-YYYYMMDD-HHMMSS-<concept or kind>[-n].
_QUIZ_ID = re.compile(r"q-\d{8}-\d{6}-[A-Za-z0-9_-]+")

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")

# Why the engine refused a quiz, in words a learner understands. The engine's own message, written
# for the tutor, goes in the item's "detail".
QUIZ_REFUSALS = {
    "E_NOT_ENOUGH_DUE": "your other device already took the reviews it was made of",
    "E_MILESTONE_NOT_DUE": "your other device already took this month's milestone review",
    "E_STALE_QUIZ": "it repeats a question your other device already asked",
    "E_TESTOUT_LIMIT": "that topic was already tested out of today on your other device",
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
    """An event that cannot be replayed, for a reason worked out here (not the engine's)."""

    def __init__(self, reason, code=None):
        Exception.__init__(self, reason)
        self.reason = reason
        self.code = code


# --- the replay ----------------------------------------------------------------------------------

def run(home, aside_dir, now=None, cur=None, limit=None):
    """Replay the sitting set aside in `aside_dir` onto the record in `home`, in order.

    `home` holds the newer record (its files already replaced by the sync modules); `aside_dir`
    is a set-aside copy (replayaside.set_aside or read_sitting_file) of the same learner. `now`
    is the time of the replay (a datetime or ISO text; the clock when None): work from an
    earlier day is stamped no earlier than this. `cur` is the curriculum (the shipped one when
    None). With `limit`, at most that many events are replayed in this call and "done" stays
    False while more remain; the next call continues.

    Returns, all of it metadata (no answer key, no file contents):
      "done"          True once every event has been dealt with and the files copied
      "carried"       [item], what was replayed onto this record, in order
      "not_carried"   [item], what could not be, each with its reason
      "say"           the whole account, in plain English, for the tutor to relay
      "moved"         None, or {"from": [dates], "to": date, "text"} when work from an earlier
                      day was recorded under a later date
      "pending_quiz"  None, or the quiz in progress that was opened again: {"quiz_id",
                      "answered", "kind", "concept"}
      "already"       how many set-aside events the newer record already held
      "events", "point_in_folder", "replay_file", "dirty", "removed"
    Each item is {"kind", "text" (a sentence), "part" (for a carried item: the words in a
    list), "at" (the original time), "seq" (the set-aside event's sequence number)} plus, where
    they apply, "quiz_id" (the original), "now" (the quiz id in this record), "concept",
    "code" (the engine's refusal code) and "paths".

    Refusals: E_SYNC_WRONG_RECORD when the set-aside sitting belongs to another learner
    (nothing is changed); E_BAD_FILE when the set-aside copy cannot be read (replayaside).
    A failure of the folder itself (E_BUSY, E_WRITE_FAILED and the like) stops the replay with
    that error; the progress is kept and the next call continues.
    """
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
    """Refuse (E_SYNC_WRONG_RECORD) a set-aside sitting that is not this record's learner's: the
    created_at must be the manifest's, and the record id made from it the manifest's too."""
    created_at = state.get("created_at")
    if created_at != manifest.get("created_at") or syncids.record_id(created_at) != manifest.get("record"):
        raise EttaError("E_SYNC_WRONG_RECORD",
                        "The sitting set aside belongs to a different learner than the record in %s, so "
                        "nothing was replayed." % home,
                        "Nothing was changed. Two learners' work is never combined: bring the sitting back "
                        "only in the folder of the learner who made it (open lists every learner it finds).")


def _as_time(now):
    """`now` as a UTC datetime in whole seconds: the clock when None, ISO text parsed, and a
    datetime without a time zone taken as UTC. ValueError for anything else."""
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
    """One replay: the set-aside copy, the record it goes onto, and its progress."""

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
        """The progress kept by an earlier call, or None when there is none to use (missing,
        damaged, of another format, or for another set-aside sitting): then the replay is
        planned afresh, which is safe (see the module's notes)."""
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
        """Write the progress to <aside_dir>/replay.json, stamped with the time of this replay."""
        self.progress["updated_at"] = clock.iso(self.now)
        text = json.dumps(self.progress, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
        store.write_raw(self.aside_dir, REPLAY_FILE, text.encode("utf-8"), None)

    # --- planning ---------------------------------------------------------------------------------

    def plan(self):
        """Every set-aside event as a step, with what the newer record already holds dropped."""
        events = replayaside.aside_events(self.aside_dir)
        point = self.manifest.get("common_point") or {}
        held, newer = _newer_events(self.home, point)
        known = _Known(newer)
        quizzes = {}
        recorded, last_submit = _quiz_ends(events)
        pending = self._aside_pending()
        pending_id = pending.get("quiz_id") if pending else None

        steps = []
        for event in events:
            steps.append(self._step_for(event, known, quizzes, recorded, pending_id, last_submit))
        steps.extend(self._pending_steps(pending, quizzes, steps))
        self._mark_describing(steps)
        steps.append({"action": "files", "status": "todo", "outcome": None, "at": None, "seq": None,
                      "describe": True})
        for number, step in enumerate(steps, start=1):
            step["n"] = number
        return {"app": "Etta", "kind": REPLAY_KIND, "format": REPLAY_FORMAT,
                "record": self.manifest.get("record"), "common_point": point.get("seq"),
                "set_aside_at": self.manifest.get("set_aside_at"), "point_in_folder": held,
                "events": len(events), "started_at": clock.iso(self.now), "finished_at": None,
                "done": False, "quizzes": quizzes, "steps": steps, "dirty": [], "removed": []}

    def _step_for(self, event, known, quizzes, recorded, pending_id, last_submit):
        """The step for one set-aside event.

        A step is settled here, with nothing left to run, when the newer record already holds the
        event (ALREADY), when the event carries nothing (SKIPPED), and when it is only named to the
        learner (NOT_CARRIED). Every other step is given the "action" to run and the fields of the
        event that action needs, so running it never goes back to the event.

        `known` indexes the newer record's events. `quizzes` is the plan's {set-aside quiz id:
        {"now", "state", ...}} (see _quiz_info), filled in as the events go by. `recorded`,
        `pending_id` and `last_submit` say how each quiz of the sitting ended (see _quiz_step)."""
        kind = event.get("type")
        payload = _payload(event)
        step = {"seq": event["seq"], "type": kind, "at": _original_text(event), "status": "todo",
                "outcome": None, "action": None}
        quiz_id = payload.get("quiz_id") if kind in QUIZ_TYPES else None
        if quiz_id is not None and not _is_quiz_id(quiz_id):
            quiz_id = None
        same = known.match(event, quizzes)
        if same is not None:
            if quiz_id:
                info = quizzes.setdefault(quiz_id, _quiz_info())
                now_id = _payload(same).get("quiz_id")
                if _is_quiz_id(now_id) and info["state"] in ("todo", "present"):
                    info.update(now=now_id, state="present")
            return _settled(step, ALREADY)
        if kind in QUIZ_TYPES:
            return self._quiz_step(step, payload, quiz_id, quizzes, recorded, pending_id, last_submit)
        if kind in ("lesson_start", "lesson_done"):
            step.update(action=kind, concept=payload.get("concept"))
            if kind == "lesson_done":
                step.update(rungs=payload.get("rungs"), worked=payload.get("worked"))
            return step
        if kind in ("note", "preference"):
            step.update(action="note", text=payload.get("text"), preference=kind == "preference")
            return step
        if kind == "quiz_relabel":
            if payload.get("quiz_id") in recorded:
                return _settled(step, SKIPPED)      # its quiz is replayed with the corrected label
            return _settled(step, NOT_CARRIED, self._named(step, kind))
        if kind == "setting":
            key, value = payload.get("key"), payload.get("value")
            step.update(action="setting", key=key, value=value, other=known.other_setting(key, value))
            other = step["other"]
            if isinstance(key, str) and not (other and _time_key(other.get("at")) > _time_key(step["at"])):
                known.changed_here.add(key)         # applied when its turn comes: the record's value moves
            return step
        if kind == "project_record":
            step.update(action="project_record", project=payload.get("project"),
                        evaluation=payload.get("evaluation"), score=payload.get("score"))
            return step
        if kind in SILENT_TYPES:
            return _settled(step, SKIPPED)
        return _settled(step, NOT_CARRIED, self._named(step, kind))

    def _quiz_step(self, step, payload, quiz_id, quizzes, recorded, pending_id, last_submit):
        """The step for one event of a quiz that the newer record does not hold.

        `recorded` holds the ids of the quizzes the sitting recorded, `pending_id` is the id of the
        quiz in progress set aside (or None), and `last_submit` gives each quiz's last quiz_submit
        by sequence number (see _quiz_ends).

        A quiz is replayed only when the sitting recorded it or left it in progress. Of its events,
        the quiz_new starts it, only the last quiz_submit puts answers in, and the record grades
        it. An amendment is planned whatever became of its quiz, because it may correct a quiz
        recorded before the sitting. A placement is never replayed: once an event of a quiz says it
        is one, every later step of that quiz is passed over (the placement event itself is named)."""
        kind = step["type"]
        if quiz_id is None or kind in ("quiz_discard", "quiz_expired"):
            return _settled(step, SKIPPED)
        info = quizzes.setdefault(quiz_id, _quiz_info())
        step["quiz"] = quiz_id
        if kind == "quiz_amend":
            step.update(action="quiz_amend", amended=sorted((payload.get("amended") or {}).keys())
                        if isinstance(payload.get("amended"), dict) else [])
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

    def _aside_pending(self):
        """The quiz in progress set aside: {"quiz_id", ...the pending file...}, {"damaged": True},
        or None (no quiz in progress, or only a stored plan for a sheet, which holds no work)."""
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

    def _pending_steps(self, pending, quizzes, steps):
        """The steps that open the quiz in progress again, when none of its own events did, or
        a named step when it cannot be (damaged, a placement, or expired unanswered)."""
        if pending is None:
            return []
        at = pending.get("submitted_at") or pending.get("created_at")
        step = {"seq": None, "type": "pending quiz", "at": at if clock.parse_iso(at) else None,
                "status": "todo", "outcome": None, "action": None}
        if pending.get("damaged"):
            return [_settled(step, NOT_CARRIED, self._item(
                "quiz", step, "The quiz you were in the middle of could not be read, so it was not opened "
                "again; its questions and any answers are lost."))]
        quiz_id = pending["quiz_id"]
        info = quizzes.setdefault(quiz_id, _quiz_info())
        info["source"] = "pending"
        step["quiz"] = quiz_id
        words = _quiz_words(self.cur, pending.get("kind"), pending.get("concept"), pending.get("title"),
                            pending.get("concepts"))
        if self._home_recorded(pending):
            # The other device finished this very quiz: the record holds it, marked, and there is
            # nothing left to open or to say.
            info.update(now=quiz_id, state="recorded")
            _settle_waiting(steps, quiz_id, ALREADY)
            return [_settled(step, ALREADY)]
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
        if info.get("state") == "present" and self._home_holds_pending(pending):
            return []                             # the newer record holds it, answers and all
        step["action"] = "quiz_submit" if pending.get("answers") is not None else "quiz_start"
        return [step]

    def _home_recorded(self, pending):
        """Whether the newer record holds the quiz in progress as a recorded quiz: the same id and
        the same questions, taken to its end on the other device."""
        try:
            record = store.load_quiz_record(self.home, pending["quiz_id"])
        except EttaError:
            return False
        return bool(pending.get("hash")) and record.get("hash") == pending.get("hash")

    def _home_holds_pending(self, pending):
        """Whether this folder's quiz in progress is the one set aside, answers and all: the same
        questions (by their hash), the same submitted answers and the same answers saved partway."""
        mine = store.read_pending(self.home)
        return (isinstance(mine, dict) and mine.get("hash") == pending.get("hash")
                and mine.get("answers") == pending.get("answers")
                and (mine.get("saved_answers") or {}) == (pending.get("saved_answers") or {}))

    @staticmethod
    def _mark_describing(steps):
        """The step that describes each quiz and each lesson: a quiz's last step (its record, or
        for the quiz in progress its submit or start), a lesson's done (or its start alone)."""
        last = {}
        for step in steps:
            if step["status"] != "todo":
                continue
            if step.get("quiz") and step["action"] in ("quiz_start", "quiz_submit", "quiz_record"):
                last[("quiz", step["quiz"])] = step
            elif step["action"] in ("lesson_start", "lesson_done"):
                key = ("lesson", step.get("concept"))
                if step["action"] == "lesson_done" or last.get(key, {}).get("action") != "lesson_done":
                    last[key] = step
        for (what, _key), step in last.items():
            step["describe"] = True
            if what == "lesson" and step["action"] == "lesson_done":
                step["notes"] = True          # the notes file holds the last lesson's notes
        for step in steps:
            step.setdefault("describe", step["action"] in ("quiz_amend", "note", "setting", "project_record"))

    def _named(self, step, kind):
        """The item naming an event that is not replayed (placement, import and the like)."""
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
            "quiz_relabel": ("quiz", "A correction made on %s to the kind of mistake noted on an earlier quiz "
                             "was not added; it can be made again here if it still matters." % day),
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
        """Run the steps still to do, in order, saving the progress after each; with a `limit`, at
        most that many. A step that an interrupted call left running is first looked for in the
        record (_landed) and is run again only when it is not there."""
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
        """Run one step through the engine's own command and settle it.

        The progress is saved before the command runs, with the step marked running and the
        record's sequence number at that moment, so that an interrupted call can tell whether the
        step landed. A refusal about the event is the step's outcome (not carried). A refusal about
        the folder (_STOP_CODES) is raised, and the step stays running for the next call."""
        if step["action"] == "files":
            step.update(status="running")
            self._finish(step, *self._copy_files(step))
            return
        state = store.load(self.home)
        stamp = self._stamp(step, state)
        step.update(status="running", seq_before=state["seq"], stamp=clock.iso(stamp))
        self.save()
        origin = step["at"] if clock.parse_iso(step["at"]) else clock.iso(stamp)
        try:
            with store.replay_origin(origin):
                outcome, item = getattr(self, "_do_" + step["action"])(step, state, stamp)
        except _NotCarried as refusal:
            outcome, item = NOT_CARRIED, self._refused(step, refusal.reason, refusal.code)
        except EttaError as exc:
            if exc.code in _STOP_CODES:
                raise
            outcome, item = NOT_CARRIED, self._refused(step, _engine_reason(exc), exc.code, detail=exc.message)
        self._finish(step, outcome, item)

    def _finish(self, step, outcome, item):
        """Mark a step done. Its item is kept when the step is the one that describes its quiz or
        lesson, and for a quiz that could not be carried at any of its steps (its later steps are
        then passed over without a word)."""
        step.update(status="done", outcome=outcome)
        if item is not None and (step.get("describe") or (outcome == NOT_CARRIED and step.get("quiz"))):
            step["item"] = item

    def _stamp(self, step, state):
        """The later of the event's original time and REPLAY_GAP_SECONDS after the newest event,
        moved to today (no earlier than `now`) when that is not on the event's own local date."""
        settings = state.get("settings")
        newest = _newest_time(state)
        earliest = newest + timedelta(seconds=C.REPLAY_GAP_SECONDS) if newest is not None else None
        original = clock.parse_iso(step["at"])
        if original is None:
            return max(earliest or self.now, self.now)
        stamp = original if earliest is None else max(original, earliest)
        if clock.today(settings, stamp) != clock.today(settings, original):
            stamp = max(stamp, self.now)
        stamp = stamp.astimezone(timezone.utc).replace(microsecond=0)
        was, now = clock.today(settings, original), clock.today(settings, stamp)
        step["moved"] = [was.isoformat(), now.isoformat()] if was != now else None
        return stamp

    def _landed(self, step):
        """For a step left running by an interrupted call: whether its own event is in the record
        (then the step is finished from that event) or not (then it is replayed)."""
        kinds = _LANDS_AS.get(step["action"])
        if not kinds or type(step.get("seq_before")) is not int:
            return False
        origin = _time_key(step["at"]) if clock.parse_iso(step["at"]) else _time_key(step.get("stamp"))
        found = None
        for event in _events_after(self.home, step["seq_before"]):
            if event.get("type") in kinds and _time_key(_payload(event).get("replayed_from")) == origin:
                found = event
        if found is None:
            return False
        payload = _payload(found)
        quiz_id = step.get("quiz")
        item = None
        if quiz_id:
            info = self.progress["quizzes"].setdefault(quiz_id, _quiz_info())
            info.update(now=payload.get("quiz_id"), state="recorded" if found["type"] in RECORD_TYPES else "open")
            if found["type"] in RECORD_TYPES:
                mine = store.read_pending(self.home)
                if isinstance(mine, dict) and mine.get("quiz_id") == payload.get("quiz_id"):
                    self._note_files({"removed": store.clear_pending(self.home)})
                item = self._quiz_item(step, payload.get("quiz_id"),
                                       {"correct": payload.get("n_correct"), "total": payload.get("total")})
            elif step.get("describe"):
                item = self._open_item(step, payload.get("quiz_id"))
        else:
            item = self._landed_item(step, payload)
        self._finish(step, CARRIED, item)
        return True

    # --- quizzes ------------------------------------------------------------------------------------

    def _source(self, quiz_id):
        """What is needed to sit a quiz again: from its quiz record (set aside with the sitting) or,
        for the quiz in progress, from the set-aside pending file."""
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

    def _pending_source(self, quiz_id):
        """The source of the quiz in progress, from the set-aside pending file: its questions
        unsealed, the answers submitted (None when they were not in) and those saved partway.
        It has no record, so "record" and "felt" are None."""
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

    def _record_source(self, quiz_id):
        """The source of a recorded quiz, from its quiz record: the copy set aside with the
        sitting or, when that cannot be read, the record of that id in this folder."""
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

    def _quiz_open(self, step, state, stamp, source):
        """The quiz in the record now: the folder's quiz in progress when it holds these very
        questions (a quiz the newer record already held, or one an interrupted call started),
        otherwise a new one started from the same questions. Returns the pending quiz."""
        quiz_id = step["quiz"]
        info = self.progress["quizzes"].setdefault(quiz_id, _quiz_info())
        mine = store.read_pending(self.home)
        if (isinstance(mine, dict) and mine.get("sealed") and mine.get("hash") == source["hash"]
                and mine.get("kind") == source["kind"]):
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

    def _put_back_plan(self, before):
        """Leave the quiz in progress as it was before a sheet's plan replaced it: no file, or the
        stored plan the newer record held (an expired quiz the plan dropped is not brought back)."""
        if isinstance(before, dict) and not before.get("sealed"):
            self._note_files({"dirty": [store.write_pending(self.home, before)]})
        else:
            self._note_files({"removed": store.clear_pending(self.home)})

    def _drop_started(self, quiz_id, stamp):
        """Take back a quiz this replay started and could not finish: its figures and its file go,
        and a quiz_discard event says so, as quiz discard would (whether or not answers were in)."""
        info = self.progress["quizzes"].get(quiz_id) or {}
        mine = store.read_pending(self.home)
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
        """The plan's entry for the step's quiz, or None when an earlier step of that quiz could
        not be carried (the rest of its steps are then passed over)."""
        info = self.progress["quizzes"].setdefault(step["quiz"], _quiz_info())
        if info.get("state") == "not carried":
            return None
        return info

    def _do_quiz_start(self, step, state, stamp):
        """Open the quiz again from the same questions, and put back any answers the learner had
        saved partway. Returns (outcome, item), as every _do_ method does."""
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            if source["record"] is not None:
                self._judgments(step["quiz"], source)   # checked before anything is started
            mine = self._quiz_open(step, state, stamp, source)
            saved = source.get("saved_answers")
            if (isinstance(saved, dict) and saved and mine.get("answers") is None
                    and mine.get("saved_answers") != saved):
                # Answers the learner saved partway through wait in the reopened quiz as well.
                self._note_files(quizflow.save(self.home, state, {"answers": saved}, stamp))
                mine = store.read_pending(self.home)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        return CARRIED, self._open_item(step, mine.get("quiz_id"))

    def _do_quiz_submit(self, step, state, stamp):
        """Open the quiz again when it is not open, and put in the answers the learner submitted."""
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            if source["record"] is not None:
                self._judgments(step["quiz"], source)
            mine = self._quiz_open(step, state, stamp, source)
            if source["answers"] is not None and mine.get("answers") != source["answers"]:
                self._note_files(quizflow.submit(self.home, state, self.cur, {"answers": source["answers"]}, stamp))
                mine = store.read_pending(self.home)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        return CARRIED, self._open_item(step, mine.get("quiz_id"))

    def _do_quiz_record(self, step, state, stamp):
        """Open the quiz again when it is not open, put the answers in, and record it with the
        judgments worked out again from its record. The judgments come first, so a quiz whose
        grading cannot be repeated is never started."""
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            judgments = self._judgments(step["quiz"], source)
            mine = self._quiz_open(step, state, stamp, source)
            if mine.get("answers") != source["answers"]:
                self._note_files(quizflow.submit(self.home, state, self.cur, {"answers": source["answers"]}, stamp))
            out = quizflow.record(self.home, state, self.cur, judgments, source.get("felt"), stamp)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        self._note_files(out)
        self.progress["quizzes"][step["quiz"]].update(now=out["quiz_id"], state="recorded", started_here=False)
        return CARRIED, self._quiz_item(step, out["quiz_id"], out.get("score") or {})

    def _give_up(self, step, stamp, exc):
        """A quiz that cannot be carried: one this replay started is taken back, unless the
        failure is the folder's own (then the next call continues with it)."""
        if isinstance(exc, EttaError) and exc.code in _STOP_CODES:
            return
        self.progress["quizzes"][step["quiz"]]["state"] = "not carried"
        self._drop_started(step["quiz"], stamp)

    def _do_quiz_amend(self, step, state, stamp):
        """Repeat a correction on the replayed quiz, for the questions this record does not
        already hold as corrected (see _amend_left)."""
        quiz_id = step["quiz"]
        info = self.progress["quizzes"].get(quiz_id) or {}
        if info.get("state") == "not carried":
            return SKIPPED, None
        target = info.get("now") or quiz_id
        try:
            record = store.load_quiz_record(self.files_dir, quiz_id)
        except EttaError:
            raise _NotCarried("its saved copy was not found among the work set aside")
        left, differ = self._amend_left(record, target, step.get("amended") or [])
        if differ and not left:
            raise _NotCarried("your other device had already corrected %s of it in another way, and a "
                              "question can be corrected once" % _join(differ), "E_ALREADY_AMENDED")
        if step.get("amended") and not left:
            return ALREADY, None                    # every question it names is corrected here already
        changes = _amend_changes(record, left)
        if not changes:
            raise _NotCarried("the corrected answers were not found in its saved copy")
        out = quizflow.amend(self.home, state, self.cur, target, changes, stamp)
        self._note_files(out)
        words = self._words_of(quiz_id, record)
        text = "The correction to the %s from %s was added." % (words, self._date_of(step))
        if differ:
            text += (" Your other device had already corrected %s of it in another way; that correction is kept."
                     % _join(differ))
        return CARRIED, self._item("quiz", step, text, part="the correction to the %s" % words, quiz_id=quiz_id,
                                   now=target)

    def _amend_left(self, record, target, names):
        """(the questions of a set-aside amendment still to correct on this record, those this
        record already holds corrected in another way: on another basis, or on the same basis
        to another outcome, as when both devices regraded one answer to different scores).

        A quiz_amend event lists every question amended on its quiz so far, not only the ones
        that amendment changed. So the questions the quiz in this record already holds as amended,
        by an earlier step of this replay or from before the two devices parted, are left out:
        sending them again would have the engine refuse the whole correction, the new questions
        with it (a question is amended once)."""
        try:
            theirs = store.load_quiz_record(self.home, target)
        except EttaError:
            theirs = {}                             # quiz amend itself says what is wrong with the quiz
        here = theirs.get("amended") if isinstance(theirs.get("amended"), dict) else {}
        mine = record.get("amended") if isinstance(record.get("amended"), dict) else {}
        left = [qid for qid in names if qid not in here]
        differ = [qid for qid in names if qid in here and qid in mine
                  and (_basis_of(here[qid]) != _basis_of(mine[qid])
                       or _outcome_of(theirs, qid) != _outcome_of(record, qid))]
        return left, differ

    def _judgments(self, quiz_id, source):
        """The tutor's judgments of a recorded quiz, worked out again from its record, checked to
        give the very same result for every question. Raises _NotCarried when they cannot."""
        record = source["record"]
        if record is None:
            raise _NotCarried("it was never marked")
        found = _rebuilt_judgments(record, self._recorded_patterns(quiz_id))
        if found is None:
            raise _NotCarried("its grading could not be repeated exactly")
        return found

    def _recorded_patterns(self, quiz_id):
        """{question id: pattern} as the quiz_record event set aside logged them (before any amend)."""
        for event in replayaside.aside_events(self.aside_dir):
            payload = _payload(event)
            if event.get("type") in RECORD_TYPES and payload.get("quiz_id") == quiz_id:
                return {entry.get("id"): entry.get("pattern") for entry in payload.get("questions") or []
                        if isinstance(entry, dict)}
        return {}

    # --- lessons, notes, settings, projects --------------------------------------------------------

    def _concept(self, step):
        """The step's concept id, refused (_NotCarried) when this curriculum does not have it."""
        cid = step.get("concept")
        if not isinstance(cid, str) or not self.cur.has(cid):
            raise _NotCarried("this version of Etta does not know that topic", "E_UNKNOWN_CONCEPT")
        return cid

    def _do_lesson_start(self, step, state, stamp):
        """Start the lesson again on this record."""
        cid = self._concept(step)
        out = lessons.start(self.home, state, self.cur, cid, stamp)
        self._note_files(out)
        title = self._title(cid)
        return CARRIED, self._item("lesson", step, "The lesson you started on %s on %s was added." % (title, self._date_of(step)),
                                   part="the lesson you started on %s" % title, concept=cid)

    def _do_lesson_done(self, step, state, stamp):
        """Finish the lesson again on this record, with its rungs and worked strategy, and with
        its notes when this is the last lesson done on that concept in the sitting."""
        cid = self._concept(step)
        notes = self._lesson_notes(cid) if step.get("notes") else None
        rungs = step.get("rungs") if type(step.get("rungs")) is int else 0
        worked = step.get("worked") if isinstance(step.get("worked"), str) else None
        out = lessons.done(self.home, state, self.cur, cid, stamp, rungs=rungs, worked=worked, notes_text=notes)
        self._note_files(out)
        title = self._title(cid)
        return CARRIED, self._item("lesson", step, "The lesson on %s from %s was added." % (title, self._date_of(step)),
                                   part="the lesson on %s" % title, concept=cid)

    def _lesson_notes(self, cid):
        """The lesson notes set aside for a concept, without the header the engine writes (it is
        written again with the replay's date). When the newer record has its own, different notes
        for the same concept, both are kept, its own first."""
        mine = None
        for entry in self.manifest.get("files") or []:
            path = entry.get("path") or ""
            parts = path.split("/")
            if len(parts) == 3 and parts[0].lower() == "lessons" and parts[2].startswith(cid + "-"):
                mine = _notes_body(_read_text(self.files_dir, path))
                break
        if not mine:
            return None
        meta = self.cur.meta(cid)
        theirs = _notes_body(_read_text(self.home, "lessons/%s/%s-%s.md" % (meta["domain"], cid,
                                                                             store.slug(meta["title"]))))
        if theirs and theirs != mine and mine not in theirs:
            return theirs + "\n\n" + mine
        return mine

    def _do_note(self, step, state, stamp):
        """Add the note (or what the learner asked for) again. The words said are the engine's
        own copy of the text, as it stored it."""
        preference = bool(step.get("preference"))
        out = lessons.add_note(self.home, state, step.get("text") or "", stamp, preference=preference)
        self._note_files(out)
        if preference:
            text = out["preference"]["text"]
            return CARRIED, self._item("note", step, 'What you asked for ("%s") was kept.' % text,
                                       part='what you asked for ("%s")' % text)
        text = out["note"]["text"]
        return CARRIED, self._item("note", step, 'The note "%s" was added.' % text, part='the note "%s"' % text)

    def _do_setting(self, step, state, stamp):
        """Apply the setting, unless the other device changed the same setting later (by original
        time): then the later change stands, and this one is named as not applied."""
        key, value = step.get("key"), step.get("value")
        if key not in SETTING_KEYS + LEARNER_KEYS or not _setting_value(value):
            raise _NotCarried("this version of Etta does not know that setting")
        label, shown = SETTING_WORDS[key], _value_words(key, value)
        other = step.get("other")
        if other and _time_key(other.get("at")) > _time_key(step["at"]):
            return NOT_CARRIED, self._item(
                "setting", step, "Your %s was changed on both devices. The later change, to %s on your other "
                "device, is kept, so this device's change to %s was not applied."
                % (label, _value_words(key, other.get("value")), shown), key=key)
        saved = _apply_setting(self.home, state, key, value, stamp)
        self._note_files(saved)
        text = "Your %s was set to %s." % (label, shown)
        part = "your %s set to %s" % (label, shown)
        if other:
            text = ("Your %s was changed on both devices; this device's later change, to %s, is kept (your "
                    "other device had set %s)." % (label, shown, _value_words(key, other.get("value"))))
            part += " (it was changed on both devices; this later change is kept)"
        return CARRIED, self._item("setting", step, text, part=part, key=key)

    def _do_project_record(self, step, state, stamp):
        """Record the project review again from the evaluation kept beside its feedback. A review
        saved without one cannot be recorded again, and is named."""
        pid, name = step.get("project"), step.get("evaluation")
        result = projects.read_evaluation(self.files_dir, pid, name) if name else None
        title = self._project_title(pid)
        if result is None:
            raise _NotCarried("it was saved before Etta kept project reviews in a form that can be added "
                              "again; its feedback file is kept, and the work can be reviewed again")
        out = projects.record(self.home, state, self.cur, pid, result, stamp)
        self._note_files(out)
        return CARRIED, self._item("project", step, "The review of your project %s from %s was added (%d out of 100)."
                                   % (title, self._date_of(step), out["score"]),
                                   part="the review of your project %s (%d out of 100)" % (title, out["score"]),
                                   project=pid)

    # --- files ----------------------------------------------------------------------------------------

    def _copy_files(self, step):
        """Copy the learner's files set aside where the newer record lacks them, with their own
        modification times. Left alone: the files of quizzes now in this record (it has them under
        their own ids), the figures of the quiz in progress, and the feedback and evaluation files of
        project reviews replayed (written again under the replay's date)."""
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
        """Paths of set-aside files that must not be copied (see _copy_files)."""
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
        """Keep the files the record's commands wrote ("dirty") and deleted ("removed"), as the
        commands list them: a file written again after a deletion is dirty, and the other way round."""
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
        """One item of the reply: {"kind", "text", "at", "seq"}, with "part" when given and any
        further fields."""
        item = {"kind": what, "text": text, "at": step.get("at"), "seq": step.get("seq")}
        if part is not None:
            item["part"] = part
        item.update(extra)
        return item

    def _refused(self, step, reason, code=None, detail=None):
        """The item for an event the engine (or the replay) could not carry. `detail` is the
        engine's own message, kept for the tutor."""
        item = self._refused_item(step, reason, code)
        if detail:
            item["detail"] = " ".join(str(detail).split())
        return item

    def _refused_item(self, step, reason, code):
        """The item, worded for the kind of step, for an event that could not be carried."""
        quiz_id = step.get("quiz")
        when = self._date_of(step)
        if quiz_id:
            words = self._words_of(quiz_id)
            if step["action"] == "quiz_amend":
                text = "The correction to the %s from %s could not be added: %s." % (words, when, reason)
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

    def _open_item(self, step, now_id):
        """The item for the quiz in progress opened again (only from the step that describes it)."""
        if not step.get("describe"):
            return None
        info = self.progress["quizzes"].get(step["quiz"]) or {}
        if info.get("source") != "pending":
            return None
        source = self._source(step["quiz"])
        words = self._words_of(step["quiz"])
        if source.get("answers") is not None:
            text = "The %s you were in the middle of is open again, with your answers in, ready to be graded." % words
            part = "the %s you were in the middle of (open again, with your answers in)" % words
        else:
            text = "The %s you were in the middle of is open again, waiting for your answers." % words
            part = "the %s you were in the middle of (open again, waiting for your answers)" % words
        return self._item("quiz in progress", step, text, part=part, quiz_id=step["quiz"], now=now_id)

    def _quiz_item(self, step, now_id, score):
        """The item for a recorded quiz that was added, with its mark when the score is known."""
        words = self._words_of(step["quiz"])
        mark = ""
        if isinstance(score.get("correct"), int) and isinstance(score.get("total"), int):
            mark = " (%d of %d)" % (score["correct"], score["total"])
        return self._item("quiz", step, "The %s from %s was added%s." % (words, self._date_of(step), mark),
                          part="the %s%s" % (words, mark), quiz_id=step["quiz"], now=now_id)

    def _landed_item(self, step, payload):
        """The item of a step that landed in an interrupted call, from its own event."""
        action = step["action"]
        if action in ("lesson_start", "lesson_done") and step.get("describe"):
            title = self._title(step.get("concept"))
            if action == "lesson_done":
                return self._item("lesson", step, "The lesson on %s from %s was added." % (title, self._date_of(step)),
                                  part="the lesson on %s" % title, concept=step.get("concept"))
            return self._item("lesson", step, "The lesson you started on %s on %s was added."
                              % (title, self._date_of(step)), part="the lesson you started on %s" % title,
                              concept=step.get("concept"))
        if action == "note":
            text = payload.get("text") or step.get("text")
            if step.get("preference"):
                return self._item("note", step, 'What you asked for ("%s") was kept.' % text,
                                  part='what you asked for ("%s")' % text)
            return self._item("note", step, 'The note "%s" was added.' % text, part='the note "%s"' % text)
        if action == "setting":
            label = SETTING_WORDS.get(step.get("key"), "settings")
            shown = _value_words(step.get("key"), step.get("value"))
            return self._item("setting", step, "Your %s was set to %s." % (label, shown),
                              part="your %s set to %s" % (label, shown), key=step.get("key"))
        if action == "project_record":
            title = self._project_title(step.get("project"))
            score = payload.get("score")
            mark = " (%d out of 100)" % score if isinstance(score, int) else ""
            return self._item("project", step, "The review of your project %s from %s was added%s."
                              % (title, self._date_of(step), mark),
                              part="the review of your project %s%s" % (title, mark), project=step.get("project"))
        return None

    def _words_of(self, quiz_id, record=None):
        """What a quiz is, in words (see _quiz_words), from the record given or else from its
        source. A quiz whose source cannot be read is "quiz on a topic"."""
        if record is None:
            try:
                record = self._source(quiz_id)
            except _NotCarried:
                record = {}
        return _quiz_words(self.cur, record.get("kind"), record.get("concept"), record.get("title"),
                           record.get("concepts"))

    def _title(self, cid):
        """A concept's title, or its id as text when this curriculum does not have it."""
        if isinstance(cid, str) and self.cur.has(cid):
            return self.cur.meta(cid)["title"]
        return str(cid)

    def _project_title(self, pid):
        """A project's title, or its id as text when this curriculum does not have it."""
        try:
            return self.cur.project(pid)["title"]
        except Exception:
            return str(pid)

    def _date(self, when):
        """'December 21' (with the year when it is not this year), in the learner's local time."""
        if when is None:
            return "an earlier sitting"
        day = clock.today(self.settings, when)
        text = "%s %d" % (MONTHS[day.month - 1], day.day)
        if day.year != clock.today(self.settings, self.now).year:
            text += ", %d" % day.year
        return text

    def _date_of(self, step):
        """The date of the step's original time, in words (see _date)."""
        return self._date(clock.parse_iso(step.get("at")))

    def result(self):
        """The reply of run (see its docstring), from the progress as it stands."""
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
        """{"from", "to", "text"} when replayed work was recorded under a later date than its own."""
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
        names = [self._date(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)) for day in sorted(days_from)]
        target = max(days_to)
        to_name = self._date(datetime(target.year, target.month, target.day, 12, tzinfo=timezone.utc))
        text = ("The work from %s is recorded under %s, the day it was added here, so it does not count "
                "toward the study streak for %s." % (_join(names), to_name, _join(names, "or")))
        return {"from": [day.isoformat() for day in sorted(days_from)], "to": target.isoformat(), "text": text}

    def _pending_result(self):
        """The reply's "pending_quiz": the quiz in progress that this replay opened again, as long
        as the folder's quiz in progress is still that quiz; otherwise None."""
        for quiz_id, info in self.progress["quizzes"].items():
            if info.get("source") == "pending" and info.get("state") == "open" and info.get("now"):
                mine = store.read_pending(self.home)
                if isinstance(mine, dict) and mine.get("quiz_id") == info["now"]:
                    return {"quiz_id": info["now"], "answered": mine.get("answers") is not None,
                            "kind": mine.get("kind"), "concept": mine.get("concept"), "was": quiz_id}
        return None


# --- what the newer record holds ------------------------------------------------------------------

class _Known(object):
    """The newer record's events after the common point, indexed to drop what it already holds."""

    def __init__(self, newer):
        """Index `newer`, which is in sequence order:
          by_time   {(type, original time): [events]}
          notes     {(type, text): the first note or preference with that text}
          latest    {setting name: the last event that changed it}
          changes   {setting name: [{"at", "value"}], every change to it, in order}"""
        self.by_time = {}
        self.notes = {}
        self.latest = {}
        self.changes = {}
        self.changed_here = set()       # settings an earlier step of the sitting being planned will change
        for event in newer:
            kind, payload = event.get("type"), _payload(event)
            self.by_time.setdefault((kind, _time_key(_original_text(event))), []).append(event)
            if kind in ("note", "preference") and isinstance(payload.get("text"), str):
                self.notes.setdefault((kind, payload["text"]), event)
            if kind == "setting" and isinstance(payload.get("key"), str):
                self.latest[payload["key"]] = event     # in sequence order: the record's value now
                self.changes.setdefault(payload["key"], []).append(
                    {"at": _original_text(event), "value": payload.get("value")})

    def match(self, event, quizzes):
        """The newer record's event holding the same action as a set-aside event, or None."""
        kind, payload = event.get("type"), _payload(event)
        if kind in ("note", "preference"):
            return self.notes.get((kind, payload.get("text")))
        if kind == "setting":
            return self._same_setting(event, payload)
        for other in self.by_time.get((kind, _time_key(_original_text(event))), []):
            if _same_action(kind, payload, _payload(other), quizzes):
                return other
        return None

    def _same_setting(self, event, payload):
        """A setting is already there when the newer record holds the very same change (the same
        name, value and original time: a sitting that did land, or was replayed before), or when
        its latest change to that setting left it at this value. A value the newer record once
        held and has since moved away from does not count: that step goes on to be compared by
        time, like any setting both devices changed. Nor does the latest value count once an
        earlier step of the same sitting is going to change that setting (changed_here): the
        record will not hold that value any more when this step's turn comes, so the step is
        planned and applied in its order, and the sitting's last change stands."""
        key, value = payload.get("key"), _value_key(payload.get("value"))
        for other in self.by_time.get(("setting", _time_key(_original_text(event))), []):
            theirs = _payload(other)
            if theirs.get("key") == key and _value_key(theirs.get("value")) == value:
                return other
        if key in self.changed_here:
            return None
        latest = self.latest.get(key) if isinstance(key, str) else None
        if latest is not None and _value_key(_payload(latest).get("value")) == value:
            return latest
        return None

    def other_setting(self, key, value):
        """The newer record's latest change to this setting (to another value), or None."""
        found = [change for change in self.changes.get(key) or [] if _value_key(change["value"]) != _value_key(value)]
        if not found:
            return None
        return max(found, key=lambda change: _time_key(change["at"]))


def _same_action(kind, mine, theirs, quizzes):
    """Whether two events of one type and one original time (their payloads given) are the same
    action: the same quiz, the same lesson concept, the same project. For every other type
    the type and the time are enough."""
    if kind in QUIZ_TYPES:
        return _same_quiz(mine, theirs, quizzes, "replayed_from" in theirs)
    if kind in ("lesson_start", "lesson_done"):
        return theirs.get("concept") == mine.get("concept")
    if kind == "project_record":
        return theirs.get("project") == mine.get("project")
    return True


def _same_quiz(mine, theirs, quizzes, replayed):
    """Whether two quiz events of one type and time belong to the same quiz: the same quiz id,
    or the id this quiz is already known by on the newer record (`quizzes`), or, when the
    newer record's event was itself replayed (so it carries a new quiz id), the same kind and
    concept."""
    quiz_id, other = mine.get("quiz_id"), theirs.get("quiz_id")
    if other == quiz_id or (quiz_id in quizzes and quizzes[quiz_id].get("now") == other and other):
        return True
    return bool(replayed) and mine.get("kind") == theirs.get("kind") and mine.get("concept") == theirs.get("concept")


def _quiz_ends(events):
    """(the ids of the quizzes these events record, {quiz id: the sequence number of its last
    quiz_submit}). Planning needs both before it reaches a quiz's first event: whether the
    quiz was taken to its end, and which of its submits holds the answers that count."""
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
    """(whether this folder holds the common point's own line, the events to compare with).

    When it does, the events are those after the common point. When it does not (the newer
    record's history was rewritten), every event whose original time is at or after the common
    point's time is compared instead."""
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
    """This folder's events with a sequence number above `seq`, read from the newest day files back."""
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
    """The newest time the record knows of: the later of its updated_at and the time of its
    last event, or None when it holds neither."""
    times = [clock.parse_iso(state.get("updated_at")),
             clock.parse_iso((state.get("activity") or {}).get("last_event_at")
                             if isinstance(state.get("activity"), dict) else None)]
    times = [when for when in times if when is not None]
    return max(times) if times else None


# --- small helpers -----------------------------------------------------------------------------------

def _settled(step, outcome, item=None):
    """A step dealt with at planning, with what became of it and, when it is named to the
    learner, its item. Returns the step."""
    step.update(status="done", outcome=outcome)
    if item is not None:
        step["item"] = item
    return step


def _settle_waiting(steps, quiz_id, outcome):
    """Settle, with one outcome, every step of a quiz that is still waiting to be replayed."""
    for other in steps:
        if other.get("quiz") == quiz_id and other["status"] == "todo":
            _settled(other, outcome)


def _quiz_info():
    """A new entry of the plan's "quizzes", kept for each set-aside quiz id: "now" is the id the
    quiz has in this record (None until it has one), and "state" is one of todo, present, open,
    recorded and not carried. "source" (record or pending), "placement" and "started_here" are
    added as they become known."""
    return {"now": None, "state": "todo"}


def _payload(event):
    """An event's payload, or {} when it has none or it is not an object."""
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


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
    """A setting's value as JSON text, so that two values compare equal only when they are of
    the same kind as well (1, "1" and true are three different values)."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _is_quiz_id(quiz_id):
    """Whether this is a quiz id as the engine makes them (_QUIZ_ID)."""
    return isinstance(quiz_id, str) and _QUIZ_ID.fullmatch(quiz_id) is not None


def _read_bytes(folder, relpath):
    """A file's bytes, or None when it cannot be read."""
    try:
        with open(os.path.join(folder, *relpath.split("/")), "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _read_text(folder, relpath):
    """A file's text, or None when it cannot be read or is not UTF-8."""
    data = _read_bytes(folder, relpath)
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _notes_body(text):
    """A lesson notes file without the header lessons.done writes (it ends with a line of three
    dashes after the learning objectives)."""
    if not text:
        return None
    marker = "\n---\n\n"
    if text.startswith("# ") and marker in text:
        text = text.split(marker, 1)[1]
    return text.strip() or None


def _quiz_file_of(path, skip):
    """Whether `path` is the record, report or a figure of a quiz in `skip` (as ("quiz", id))."""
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
    """Whether a file is the learner's own making (a chart, project work, any other file), so a
    different version on each device is worth naming. Files the engine writes from the record
    (quiz records, reports and figures, lesson notes, project briefs, feedback and evaluations)
    are written again by the replay or by the commands, so a difference in them says nothing."""
    key = partkeys.part_key(path)
    if key in (partkeys.CHARTS, partkeys.OTHER):
        return True
    if key and key.startswith(partkeys.PROJECT_PREFIX):
        name = path.split("/")[-1]
        return not (name == projects.BRIEF_FILE or name.startswith(("feedback-", "evaluation-")))
    return False


def _file_kinds(paths):
    """What kinds of files these are, in words, each kind once and in the order first met:
    "charts, lesson notes"."""
    words = {"charts": "charts", "quizzes": "quiz records and reports", "lessons": "lesson notes",
             "projects": "project files"}
    found = []
    for path in paths:
        word = words.get(path.split("/")[0].lower(), "other files")
        if word not in found:
            found.append(word)
    return ", ".join(found)


def _count(n, noun):
    """"1 file", "3 files"."""
    return "%d %s%s" % (n, noun, "" if n == 1 else "s")


def _join(parts, last="and"):
    """"a", "a and b", "a, b and c" (`last` is the word before the last part)."""
    parts = list(parts)
    if len(parts) <= 1:
        return "".join(parts)
    return "%s %s %s" % (", ".join(parts[:-1]), last, parts[-1])


def _say(carried, not_carried, moved, done):
    """The whole account for the learner, from the items."""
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
    """What a quiz is, in words: "review of Real Number System", "mixed review of 4 topics"."""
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
    """Why the engine refused, for the learner: a known reason in plain words, else its own message."""
    if exc.code in QUIZ_REFUSALS:
        return QUIZ_REFUSALS[exc.code]
    message = " ".join(str(exc.message).split()).rstrip(".")
    return message[:1].lower() + message[1:] if message else "Etta could not add it"


def _rebuilt_judgments(record, recorded_patterns):
    """{"judgments": {question id: judgment}} that give, question by question, the result the
    record holds as it was first recorded (an amended question as it stood before the amendment),
    or None when they cannot be made to (a record changed by hand, or from another engine).
    The result includes the two marks that lower what a right answer counts for ("set_aside"
    and "not_transfer"): they decide the score and the credit as much as the verdict does.

    Nothing is taken on trust: each judgment is run through grading.apply_judgment here, and
    the record is refused unless that gives the recorded result again. A record of a shape
    this code does not expect (a question that is not an object, a result without a verdict)
    is refused the same way, by the exceptions caught below."""
    questions = record.get("questions")
    answers = record.get("answers")
    results = {result.get("id"): result for result in record.get("results") or [] if isinstance(result, dict)}
    amended = record.get("amended") if isinstance(record.get("amended"), dict) else {}
    if not isinstance(questions, list) or not isinstance(answers, dict):
        return None
    out = {}
    try:
        for question in questions:
            qid = question.get("id")
            result = results.get(qid)
            if result is None or qid not in answers:
                return None
            first = _first_result(qid, result, amended, recorded_patterns)
            if first is None:
                return None
            judgment = _judgment_repeating(question, answers[qid], result, first)
            if judgment is None:
                return None
            if judgment:
                out[qid] = judgment
    except (EttaError, KeyError, TypeError, ValueError, AttributeError):
        return None
    return {"judgments": out}


# What a quiz's first record held for one question: the result the replayed grading must give
# again. `overridden` is whether the tutor then overrode the answer key.
_FirstResult = collections.namedtuple(
    "_FirstResult", ("verdict", "score", "pattern", "note", "overridden", "set_aside", "not_transfer"))


def _first_result(qid, result, amended, recorded_patterns):
    """The _FirstResult of one question, from its result in the record. For a question amended
    since, the verdict and score are the ones the amendment kept as "was", the pattern is the
    one the quiz_record event logged, and the note and the override are gone (an amended
    result no longer holds them). None when the amendment did not keep what the result was."""
    verdict, score = result.get("verdict"), result.get("score")
    pattern, note = result.get("pattern"), result.get("note")
    overridden = bool(result.get("overridden"))
    if qid in amended:
        was = amended[qid].get("was") if isinstance(amended[qid], dict) else None
        if not isinstance(was, dict):
            return None
        verdict, score, overridden = was.get("verdict"), was.get("score"), False
        pattern, note = recorded_patterns.get(qid), None
    set_aside, not_transfer = _first_marks(result, amended.get(qid))
    return _FirstResult(verdict, score, pattern, note, overridden, set_aside, not_transfer)


def _judgment_repeating(question, answer, result, first):
    """The judgment that makes the engine give one question's first result again: a dict (empty
    when the answer key alone gives it), or None when no judgment does."""
    objective = grading.grade_objective(question, answer)
    overridden = first.overridden
    if overridden and objective is not None and objective["verdict"] != "incorrect":
        # The checker reads this answer better than when it was recorded (a mixed
        # number, an option typed in its own letter case): what the tutor had to
        # override then, the key now credits or leaves to the tutor's verdict.
        overridden = False
    judgment = _judgment_for(objective, result, first)
    again = grading.apply_judgment(question, objective, judgment)
    if not _gives_again(again, first, overridden):
        return None
    return judgment


def _judgment_for(objective, result, first):
    """What the tutor has to say for the engine to reach a question's first result, given what
    the answer key says of the answer now (`objective`; None for a free response): the score,
    the verdict the key left open, or an override of a key that marks a right answer wrong;
    then the mistake noted on a wrong answer, the feedback, and the two lowering marks."""
    judgment = {}
    if objective is None:
        judgment["score"] = first.score
    elif objective["verdict"] == "uncertain":
        judgment["verdict"] = first.verdict
    elif objective["verdict"] == "incorrect" and first.verdict == "correct":
        judgment.update(override="correct", basis="key_error")
    if first.verdict == "incorrect":
        if first.pattern:
            judgment["error_pattern"] = first.pattern
        if first.note:
            judgment["note"] = first.note
    if result.get("feedback"):
        judgment["feedback"] = result["feedback"]
    if first.set_aside is not None:
        judgment["set_aside"] = first.set_aside
    if first.not_transfer:
        judgment["not_transfer"] = True
    return judgment


def _gives_again(again, first, overridden):
    """Whether a result graded again is the first result: the same verdict, score and pattern,
    still an override where one is still needed, and the same two lowering marks."""
    return ((again["verdict"], again["score"], again["pattern"]) == (first.verdict, first.score, first.pattern)
            and (not overridden or again["overridden"])
            and (again.get("set_aside"), bool(again.get("not_transfer"))) == (first.set_aside, first.not_transfer))


def _first_marks(result, change):
    """(set_aside, not_transfer): the marks that lower what a right answer counts for, as the
    quiz's first record held them. A mark a later amendment added (basis "repeat" or
    "not_transfer") is left out here: the replayed amendment puts it back."""
    set_aside = result.get("set_aside") or None
    not_transfer = bool(result.get("not_transfer"))
    basis = change.get("basis") if isinstance(change, dict) else None
    if basis == "repeat":
        set_aside = None
    elif basis == "not_transfer":
        not_transfer = False
    return set_aside, not_transfer


def _amend_changes(record, names):
    """The changes quiz amend needs to repeat an amendment of these questions, from the record."""
    amended = record.get("amended") if isinstance(record.get("amended"), dict) else {}
    results = {result.get("id"): result for result in record.get("results") or [] if isinstance(result, dict)}
    kinds = {question.get("id"): question.get("type") for question in record.get("questions") or []
             if isinstance(question, dict)}
    changes = {}
    for qid in names:
        change, result = amended.get(qid), results.get(qid)
        if not isinstance(change, dict) or not isinstance(result, dict):
            continue
        entry = {"basis": change.get("basis")}
        if kinds.get(qid) == "free_response":
            entry["score"] = result.get("score")
        else:
            entry["verdict"] = "correct"
        if result.get("feedback"):
            entry["feedback"] = result["feedback"]
        changes[qid] = entry
    return changes


def _basis_of(change):
    """The basis of one amendment as the record holds it ("key_error", "repeat" and so on), or
    None when the entry is not an object."""
    return change.get("basis") if isinstance(change, dict) else None


def _outcome_of(record, qid):
    """(verdict, score) a quiz record holds for one question: what a correction left it at."""
    for result in record.get("results") or []:
        if isinstance(result, dict) and result.get("id") == qid:
            return result.get("verdict"), result.get("score")
    return None


def _setting_value(value):
    """Whether a value is of a kind `set` stores: nothing, text or a whole number (true and
    false are not numbers here)."""
    return value is None or isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def _value_words(key, value):
    """A setting's value in words for the learner."""
    if value is None:
        return "nothing (cleared)"
    if (key, value) in VALUE_WORDS:
        return VALUE_WORDS[(key, value)]
    if key == "daily_goal_minutes":
        return "%s minutes" % value
    if key == "utc_offset_minutes":
        return "%s minutes from UTC" % value
    return str(value)


def _apply_setting(home, state, key, value, now):
    """Store one setting already checked when it was first set, as etta.py's `set` does, and save
    it. A time zone also sets the offset used where zone data is missing, when this machine knows
    the zone (otherwise the offset the record holds stays)."""
    section = "learner" if key in LEARNER_KEYS else "settings"
    state.setdefault(section, {})[key] = value
    if key == "tz" and value and clock.ZoneInfo is not None:
        try:
            offset = int(now.astimezone(clock.ZoneInfo(value)).utcoffset().total_seconds() // 60)
        except Exception:
            offset = None
        if offset is not None:
            state["settings"]["utc_offset_minutes"] = offset
    return store.commit(home, state, "setting", {"key": key, "value": value}, now)
