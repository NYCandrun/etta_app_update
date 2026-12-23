"""Replay of a sitting set aside onto the newer record (docs/design/SYNC.md, section 7.1).

When two devices both studied and one of them could not save to the shared record, that
device's sitting is set aside (replayaside.py) and its folder takes the newer record. This
module then runs the set-aside sitting's own actions again, in their original order, on top
of the newer record, through the engine's own functions in this process:

    run(home, aside_dir, now)  ->  {"carried", "not_carried", "done", "say", ...}

The engine cannot merge two states: spaced repetition depends on order, and two logs share
sequence numbers. So nothing is merged and nothing is invented. A recorded quiz goes through
quiz new, submit and record again with the same questions, the learner's own answers and the
tutor's own judgments, and each later correction or relabel of it through quiz amend with the
change the tutor sent (quizlog.py keeps both and reads them back), and the engine works out
mastery, schedules and XP from the combined order. Every XP grant is guarded by the engine
itself (once per concept, once per day for a review, once per project), so nothing is ever
granted twice.

Dropped first. Every set-aside event the newer record already holds is dropped before
anything is replayed, so a sitting that did land is never replayed onto itself. An event is
known by its origin, the id store.commit gives every event: it stays the same wherever the
event's line is copied, and an event replayed here takes the origin of the event it repeats
(store.replay_origin). So the record holds a set-aside event when it holds an event of that
type with that origin, and by nothing else: not by its time, its topic or its quiz id. Two
devices can do the same kind of thing in the same second (correct one quiz, review one
project, teach one lesson): those are two actions, and both are kept. Two kinds of event are
also dropped for what they say. A setting, when the record's latest change left it at that
value. And a note or a preference whose text the record was told since the common point,
when the record still keeps it as the step's turn comes, or was told it later than the
sitting was: the record keeps only a few of each, so one it has let go and the learner then
asked for again is added (_note_stands). One event the record holds is not dropped: a
correction or a relabel whose event was saved while its quiz's record file could not be
written. Its step is planned, and quiz amend, sent the same change again, writes the file
and saves nothing twice. A value the newer record held and has since changed is not a match:
that setting was changed on both devices, and the later change stands. Only the newer
record's events after the common point are compared.

Which quiz is which. A quiz started again gets a new quiz id. The quiz of this record that
stands for a set-aside quiz is known by an event: one of the quiz's own events found here by
its origin (its payload holds the id the quiz has here), or a quiz_new event here that names
the set-aside quiz as the one it repeats ("replayed_quiz", which store.commit writes on every
event of a quiz step). A quiz both records held open at the common point keeps its id. In
every case the folder's quiz in progress is used for the set-aside quiz only when it also
holds the very same questions in the same order (_is_this_quiz): a quiz id is made of a
second and a topic, so two devices can give two quizzes one id. The questions' fingerprint
("hash") decides nothing here.

Both devices acted on one open quiz. When the quiz was open on both at the common point and
each device then saved answers to it or put its answers in, what the set-aside sitting did
is put on top of what the record holds, whichever of the two is later: its saved answer to a
question replaces the record's, and its submitted answers replace the answers put in there
or an answer saved there. The same holds when a sitting is brought back a second time after
the learner changed a saved answer on the record. The reply says what was replaced
(_note_replaced), and only of what the other device did since the common point
(_done_there): an answer this sitting changed that the record held from before was its own.
When the other device recorded the quiz, its result stands. This sitting's attempt, when it
recorded the quiz too, is a second one, and the engine refuses it as a repeat: it is named,
and a correction of it is not put on the other attempt. Answers this sitting only put in or
saved are dropped, and named as not added unless they are the ones the quiz was graded with
(_unlike_recorded).

What each event becomes (the table of section 7.1):

  quiz_record, testout_failed   quiz new, submit and record (quiz plan first for a mixed or
                                milestone sheet), with the judgments of the first grading, so
                                the score, the credit and each mistake's first label come out as
                                they did. Not carried when the engine refuses it: a
                                sheet whose reviews the other device already took, a test-out
                                over its daily limit, a question the other device already asked
  the quiz in progress          quiz new with the same questions, then submit if the answers
                                were in; it is left open, as it was. Only when the sitting
                                started, saved to or submitted it after the common point: a
                                quiz both records held open then, which the sitting did not
                                touch, is left as the newer record has it. And where the newer
                                record still holds that quiz open, only the answers the sitting
                                saved since are put in
  quiz_amend, quiz_relabel      quiz amend on the same quiz in the newer record (the replayed
                                one, or one recorded before the sitting), with the changes the
                                event committed, for the questions the record there does not
                                already hold changed. A question it holds changed in another
                                way is left as it is and named. So is a mistake a relabel
                                names that the record there has since marked right: the
                                other mistakes of that relabel are still relabeled
  lesson_start, lesson_done     the same commands with the set-aside notes, rungs and strategy.
                                The notes go with the last lesson finished on the concept
                                whose event does not say that it wrote no page, and not
                                at all when the page set aside is one this record's own
                                correction replaced: the lesson wrote none
  lesson_notes                  lesson notes with the page set aside (the last one the sitting
                                wrote), when the record's page is the one the correction
                                replaced or the lesson has no page there. A page that is the
                                corrected one already is left, and nothing is said; so is
                                the page when the sitting's own lesson brought it. Any other
                                page (each device changed it) keeps both versions, the
                                record's own first, also when one holds the other whole, and
                                the learner is told. It gives no lesson, XP or streak
  note, preference              note (a preference with --preference), unless the record was
                                told the same since the common point and still keeps it, or
                                was told it later and has let it go since, or adding it
                                would push out one said after it
  setting                       set with the same value, stored through settings.apply as the
                                command stores it. A setting both devices changed is named;
                                the later change, by its original time, stands. A fixed
                                offset is refused there, and named here as not added, while
                                a time zone on the newer record decides the local day
  project_record                project record with the evaluation kept beside the feedback
  placement, placement_skip,    not replayed; named
  import, rebuild
  quiz_new, quiz_submit,        parts of a quiz (above); a discarded or expired quiz carries
  quiz_save, quiz_discard,      nothing, so nothing is said about it. Answers saved partway are
  quiz_expired                  carried with the quiz in progress. One discard is repeated,
                                through quiz discard and without a word: of a quiz the newer
                                record still holds open and unanswered, when the other device
                                has done nothing with it since the common point (otherwise the
                                quiz the sitting took in its place could not be started)
  request                       not replayed; named, so the learner can ask again: what they
                                asked to do next is a short list. Not named when the sitting
                                itself met or cleared the request later, or when the newer
                                record holds the same request
  requests_cleared              not replayed, and nothing is said
  charts and other files        copied where the newer record lacks them, with their own
                                modification times

Times. Each replayed event is stamped at the later of its original time and
REPLAY_GAP_SECONDS after the newest event of the record, and carries "replayed_from" with its
original time (store.replay_origin). When that stamp would not fall on the event's own local
date, the event goes under today's date instead (no earlier than `now`): a sitting from an
earlier day is replayed under today's date. Streak credit for that day is not recreated, and
the day streak the set-aside device had counted is not carried over: the reply says both, and
gives the streak as the record now has it (_moved, _streak_words).

The replay itself dates nothing after today (_stamp). Where the stamp above would fall on a
later local day than today's, as for a sitting added a few minutes before midnight, the gap
is left out: the event is stamped at the latest of its original time, the newest event and
`now`, and several events may share a second. Nothing here tells two events apart by their
time: their order is their sequence numbers', a step cut short is found by its origin
(_wrote), and a quiz id already taken by a recorded quiz gets a number after it
(quizflow._new_quiz_id; the one id two unrecorded quizzes can share is settled in _repeats).
One reader in the engine does go by a time, the one in a quiz's id: the list of a day's
quizzes (store.quiz_ids_on, for `status` and the check for repeated questions). It puts the
quizzes of one second in the order their recording events have, and where the history does
not say, by that number read as a number (store.quiz_id_order). Before C419's review it
went by the file names, which put a quiz's retry before the quiz.
A replayed event is dated after today in two cases only, and in neither is the date made up:
the record's newest event is itself dated after today (a clock that ran ahead), and every
replayed event then takes that event's time, which keeps the history in order without
inventing an earlier date or moving further ahead; or the event's own original time is after
today, and it keeps it, and the sitting's work after it is stamped no earlier. The reply
names the local dates the record holds, and says whose date a date after today was: the
record's own newest work, by the newest time it knew of before the replay began (kept in
the plan as "newest_before"), or earlier work of the sitting (_moved).

Resumable. The progress is kept in <aside_dir>/replay.json, written before each event is
replayed (marked "running", with the record's sequence number at that moment) and after it.
When a call is interrupted, the next call looks for the running event's own line in the
history (it has the origin of the set-aside event the step repeats): if it is there, the
event landed; if not, it is replayed. A correction or a relabel has landed only when the
quiz's record file shows it as well: quiz amend saves the event first and writes the file
after, so when the call stopped between the two the step is run again, and quiz amend then
only writes the file (_change_landed). And a quiz opened again has landed only when the
answers saved partway are in it. Planning afresh is safe as well, because the events
replayed so far are then found in the record by their origins and dropped, so a damaged
replay.json loses only the descriptions of what was carried earlier. A correction carried in
part is among them: its replayed event has the set-aside event's origin, and nothing is said
of it a second time.

This module also re-exports common_point, set_aside, write_sitting_file and read_sitting_file
(and the other readers of a set-aside copy) from replayaside.py, so the interface fixed in
section 12 is whole here. Nothing here touches the store; the only file written outside the
learner's record is replay.json, inside the set-aside folder.

What the replay reads, and what it takes for granted
----------------------------------------------------

The quiz commands (quizflow.py) write the quiz record, the quiz in progress and the quiz
events; this module reads them back. What they write is declared in typed.py, and the
functions here that read the payload of a quiz's event (_quiz_payload), a quiz record or
the quiz in progress declare it with the same classes. A field read from one of those
that its declaration does not have fails a test, which reads this module's source
(tests/test_typed.py, WhatTheReplayReadsOfAQuiz; its description says what that reading
cannot see), and tools/typecheck.py runs mypy over this module with the quiz's own.

The rest is read by field names that nothing but this list holds: the payloads of the
events that are not a quiz's (typed.py declares none of them), a quiz's id and
"replayed_quiz" where they are looked for in events of every type (_payload), and what a
quiz's payload is read as when its event's type is one of several (the declaration is
then "one of the quiz's events", so "kind" read from a quiz_submit, which has none, is
not found by anything). So the reader's side is still written down here, from the code
below as it stands, and a change to what a command writes has to be checked against this
list wherever no declaration covers it.

One part of the reading is not done here. What the tutor sent for a quiz (the judgments of
its first grading, the changes of each correction and relabel) is kept and read by
quizlog.py, from the record's log and the event's copy of its changes. This module hands
quizlog the quiz record and the event's payload whole, and names no field of the record's
"results", "amended", "relabeled" or "log", nor of an event's "amended", "relabeled",
"log_n" or "changes".

From a history event (set aside in events.jsonl, or in this folder's history):
  "seq"                a whole number; a line without one is not an event (_lines).
  "origin"             text: the id of the action the event records (store.commit). It is
                       how the record is known to hold a set-aside event (_Known.match) and
                       how a step cut short is found again (_landed). An event without one
                       is never taken for another.
  "type"               compared with QUIZ_TYPES, RECORD_TYPES, SILENT_TYPES and
                       REQUEST_TYPE, and with lesson_start, lesson_done, lesson_notes, note,
                       preference, setting and project_record. An event of any other type is
                       named to the learner as one this version does not know.
  "at"                 ISO time text: the time of the action, unless the payload holds
                       "replayed_from", which then is (_original_text).
  "patch", "full"      read for one thing: the list of what the learner asked to do next
                       as that save left it ("requests" in the patch, which store writes
                       whole whenever the list changed; an event marked "full" holds the
                       whole state, so one without the list left it empty). It says which
                       of the sitting's requests the sitting itself met or cleared
                       (_requests_left).
  "payload"            an object; anything else is read as an empty one (_payload).
    "replayed_from"    the original time of a replayed action. store.commit adds it inside
                       store.replay_origin and nothing else does. It is the time the action
                       is dated by here (_original_text); it decides nothing about which
                       event is which.
    "replayed_quiz"    on the events of a replayed quiz: the id the quiz had in the sitting
                       it was replayed from (store.commit adds it, like "replayed_from"). On
                       a quiz_new event it says which set-aside quiz this record's quiz
                       stands for (_repeats), and it marks the events of the step that opens
                       the quiz in progress again, which repeats no event (_wrote).
    "quiz_id"          on every quiz event. A step is planned for a quiz only when its id
                       has the form of _QUIZ_ID.
    "kind", "concept"  on quiz events. "kind": "placement" marks a placement check.
    "n_correct", "total"
                       on quiz_record and testout_failed: the score, read only to word the
                       item of a step that landed in an interrupted call.
    (the whole payload)
                       on quiz_amend and quiz_relabel: given to quizlog.event_ref when the
                       step is planned.
    "concept", "rungs", "worked"
                       on lesson_start and lesson_done.
    "notes"            on lesson_done: the page the lesson wrote, or "" when it wrote none
                       (lessons.done, from 1.16; an event of 1.15.0 has no such field, also
                       when the lesson wrote a page). On a set-aside lesson_done only the ""
                       is read: that lesson brings no page (_step_for, _mark_describing).
                       On a lesson_done of this record that a set-aside lesson_done was
                       found in by its origin, only whether it names a page is read.
    "concept", "was", "now"
                       on lesson_notes: the SHA-256 (hex) of the page's bytes before the
                       correction (or null: there was no page) and after it. They are
                       compared with the record's page as it stands (_do_lesson_notes).
                       The corrected text itself is read from the page set aside.
                       "concept" and "was" are read as well on the lesson_notes events of
                       this record since the common point: a page set aside whose bytes
                       are a "was" there is one this record's correction replaced, and a
                       lesson replayed does not bring it (_page_replaced_here).
    "text"             on note and preference.
    "key", "value"     on setting.
    "id", "kind"       on request: the concept asked for, and "lesson" or "testout"
                       (_requests_to_name). This folder's state is read for its
                       "requests", a list of entries with the same two fields.
    "saved"            on quiz_save: the ids of the questions that command saved an answer
                       to, for a quiz in progress begun before the common point (_saved_ids).
    "project", "evaluation", "score"
                       on project_record; "evaluation" is the name of the evaluation file.

From a quiz record (quizzes/YYYY-MM/<quiz id>.json, in the copy set aside):
  "questions"          a list of objects, each with "id" and "type". They are given to quiz
                       new again without "id" and "figure", which quiz new makes itself.
  "answers"            {question id: answer}, as the learner submitted them.
  "kind", "concept", "concepts", "title"
                       what the quiz is ("concepts" on a mixed or milestone sheet).
  "hash"               the fingerprint of the questions.
  "felt"               how the quiz felt to the learner, passed to quiz record again.
The whole record also goes to quizlog: first_judgments for the judgments of its first
grading, and (this folder's record of the quiz) held_changes for what is already changed
here.

From the quiz in progress (pending-quiz.json in the copy set aside): "quiz_id", "sealed"
(the questions, opened with store.unseal), "answers" (None until submitted),
"saved_answers", "kind", "concept", "concepts", "title", "hash", "created_at" and
"submitted_at". From this folder's own quiz in progress, also "public" (each question's
"figure" "path", to remove the figures of a quiz this replay started and takes back), and
its "sealed" questions are compared with the set-aside quiz's (_same_questions). The set-aside
manifest's "unreadable_lines" (replayaside.set_aside) says whether history lines after the common
point were lost.

Taken for granted about the writer. These hold only as long as quizflow keeps to them:
  - quiz new numbers the questions by position (q1, q2 and so on) and gives the same
    questions the same "hash". So the answers and judgments of the record, keyed by the old
    question ids, fit the quiz started again; and a quiz the other device finished is known
    by its quiz id and "hash" (_home_recorded).
  - quiz new seals the questions it was given unchanged, apart from the "id" and the
    "figure" it adds to each. So the folder's quiz in progress holds the very questions of
    a set-aside quiz exactly when the two lists are equal without those two fields
    (_same_questions).
  - The judgments quizlog gives for a recorded quiz give its first results again under
    the checker as it is now. This one is not trusted: quizlog.first_judgments checks it
    for every question before the quiz is started, and a record that fails is not carried.
    Nor is a record whose log is gone: its judgments are not worked out another way.
  - What quizlog.first_judgments gives is handed to quizflow.record whole and unchanged
    (_judgments, _do_quiz_record): nothing is read from it here, taken out of it or added
    to it. Beside "judgments" it may hold "key_credited": the answers the key credited at
    first grading, under an earlier checker, that the checker as it is now leaves to the
    tutor or marks wrong. No judgment was ever sent for them, so none is made up: quiz record credits
    them again, in a replay alone (C412, C431; docs/design/QUIZ-CORRECTIONS.md, section
    12). A replay that passed only the "judgments" would lose them, and the sitting
    would be named as not carried. quizlog and quizflow own that table and what it
    means; the replay is only the way from the one to the other.
  - quiz amend takes a correction or a relabel in the form the tutor sent it, and refuses
    a question already corrected, or a mistake already relabeled (E_ALREADY_AMENDED).
  - quiz amend refuses a whole relabel when one question it names has no mistake to
    relabel. quizflow.relabel_blocked is the rule for that, asked here for each question
    before the relabel is sent (_no_mistake), so that one such question does not take the
    others' labels with it.
  - quiz amend saves its event before it writes the quiz's record file. Sent again the
    change whose file could not be written, it writes the file and saves nothing; sent any
    other change to that quiz meanwhile, it refuses with E_BAD_AMEND (quizlog.owed says
    which change waits).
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
    the engine's own functions (quizflow, lessons, projects, and settings.apply for a
    setting, which is the one the `set` command stores through), which apply their own
    rules and guards, or, for taking back a quiz this replay started, through
    store.commit as quiz discard does. The only files this module writes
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
    stamped no earlier than its original time and no earlier than the newest event the
    record knows of: REPLAY_GAP_SECONDS after it, or at its very time where the gap would
    date the event after today (_stamp). No replayed event is dated after today unless the
    record's newest event, or the event's own time, already is. It has the origin of the set-aside event its step repeats; the events of the
    step that opens the quiz in progress again, which repeats no event, have origins of
    their own. Every event of a quiz step carries "replayed_quiz".
  - Whether the record already holds an event is decided by its type and origin, in one
    place (_Known.match), and whether a quiz of the record is a set-aside quiz in one place
    as well (_is_this_quiz). Neither goes by a time or by the questions' fingerprint.
  - A quiz is graded with judgments that were checked to give its first result again,
    or not at all (_judgments).
  - A correction or a relabel is sent as its event committed it, to the questions the
    record does not hold changed; what the record holds changed in another way is never
    overwritten, and the learner is told which question it was, once (_change_quiz).
  - A correction or a relabel counts as replayed only when the quiz's record file shows
    it, not when its event alone is in the history (_change_landed, _files_wait).
  - A quiz this replay started and could not carry is taken back (_give_up,
    _drop_started), so it leaves no quiz in progress of its own making behind. The one
    exception is a failure of the folder itself: the quiz then stays open, and the next
    call continues with it.
  - Planning afresh is always safe: what was replayed so far is found in the record by
    its origin and dropped (_Known.match).
  - The reply holds metadata only: no answer key and no file contents.

The best order to read it in.
  1. run: the whole of a call.
  2. _Replay.plan with _step_for, _quiz_step and _pending_steps, then _Known: which events
     become steps, and what is dropped first.
  3. _Replay.carry_on, _run_step, _stamp and _landed: how a step runs, is stamped, and is
     picked up after an interruption.
  4. The _do_ methods, one for each "action", with _source, _quiz_open and _give_up for
     the quizzes.
  5. _judgments and _change_quiz, with quizlog.py beside them: how a recorded grading, a
     correction and a relabel are repeated.
  6. _copy_files, then result and _say: the files, and what is said. The item for each
     thing carried is built in one place (_quiz_item, _open_item, _lesson_item, _notes_item,
     _note_item, _setting_item, _project_item), whether its step ran to the end or was
     found landed.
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
# replay.json's "format"; a progress file of another format is planned afresh. 2 since a step
# that changes a recorded quiz keeps the change itself ("change") and a relabel is a step.
REPLAY_FORMAT = 2

# What became of one step (a step's "outcome").
CARRIED = "carried"            # replayed onto the newer record
NOT_CARRIED = "not carried"    # could not be replayed; named to the learner
ALREADY = "already there"      # the newer record already held it; dropped before the replay
SKIPPED = "nothing to carry"   # carries no learning (a discarded quiz, an engine-only event), or is part of
                               # another step (the start of a quiz whose record step describes it)

# The events of a quiz, those of them that record one, and those that change a recorded one.
QUIZ_TYPES = ("quiz_new", "quiz_submit", "quiz_record", "testout_failed", "quiz_amend", "quiz_relabel",
              "quiz_discard", "quiz_expired")
RECORD_TYPES = store.RECORDING_EVENTS
CHANGE_TYPES = ("quiz_amend", "quiz_relabel")
# How a change to a recorded quiz is put to the learner, by the step's action: what it is, and
# what the other device did when it had already changed the same question in another way.
CHANGE_WORDS = {
    "quiz_amend": {"what": "the correction to the %s", "done": "corrected",
                   "once": "a question can be corrected once", "kept": "that correction is kept",
                   "lost": "the corrected answers were not found in its saved copy"},
    "quiz_relabel": {"what": "the new label for a mistake on the %s", "done": "relabeled",
                     "once": "a mistake can be relabeled once", "kept": "that label is kept",
                     "lost": "the relabeled answers were not found in its saved copy"},
}
# Why a change to a quiz is not added while an earlier change to that quiz still waits for the
# quiz's record file (quiz amend refuses it). The engine's own message for that names the quiz
# id, the time and what to send again; it is written for the tutor and goes in the item's
# "detail".
CHANGE_WAITS = "an earlier change to that quiz was not fully saved on this record, and has to be finished first"
# Why a change to a quiz is not added when this record's copy of the quiz no longer holds its
# log (quiz amend refuses it, under the code it also gives a quiz that was quizzed again
# since, so the words of QUIZ_REFUSALS for that code would not be true here). The engine's own
# message goes in the item's "detail".
CHANGE_NO_LOG = ("the saved copy of that quiz on this record was changed or damaged, so it can no longer be "
                 "corrected or relabeled")
# Carry nothing a learner did that the newer record lacks: nothing is said about them.
SILENT_TYPES = ("quiz_discard", "quiz_expired", "curriculum_upgrade", "init", "quiz_save",
                "requests_cleared")
# What the learner asked to do next: not replayed, and named unless the sitting met or cleared it
# later or the newer record holds it too (_requests_to_name).
REQUEST_TYPE = "request"
REQUEST_WORDS = {"lesson": "for the lesson on %s", "testout": "to test out of %s"}

# Which event a step writes, to tell on a later call whether an interrupted step landed. A
# quiz_discard step has no entry: run again, it finds the quiz gone and does nothing.
_LANDS_AS = {"quiz_start": ("quiz_new",), "quiz_submit": ("quiz_submit",),
             "quiz_record": RECORD_TYPES, "quiz_amend": ("quiz_amend",), "quiz_relabel": ("quiz_relabel",),
             "lesson_start": ("lesson_start",), "lesson_done": ("lesson_done",),
             "lesson_notes": ("lesson_notes",), "note": ("note", "preference"),
             "setting": ("setting",), "project_record": ("project_record",)}

# Engine refusals that are about the folder, not about the event: the replay stops, keeps its
# progress, and the next call continues from the same event.
_STOP_CODES = ("E_BUSY", "E_WRITE_FAILED", "E_READONLY", "E_NO_HOME", "E_STATE_UNRECOVERABLE",
               "E_NEWER_SCHEMA", "E_BAD_PATH")

# What the learner is told a setting is called. The settings themselves, what each may hold
# and how one is stored are settings.py's (settings.SETTING_KEYS and LEARNER_SETTINGS, which
# the `set` command reads too); this table has a line for each name in those two lists.
SETTING_WORDS = {"daily_goal_minutes": "daily study goal", "new_concepts_per_session": "number of new topics a sitting",
                 "days_per_week": "number of study days a week", "quiz_style": "quiz style", "math_style": "math style",
                 "route": "route through the course", "tz": "time zone",
                 "utc_offset_minutes": "time zone offset", "name": "name", "goal": "goal",
                 "target": "target subject", "interests": "list of interests"}
VALUE_WORDS = {("quiz_style", "sheet"): "all questions at once", ("quiz_style", "one"): "one question at a time",
               ("math_style", "latex"): "typeset math", ("math_style", "plain"): "plain-text math",
               ("route", "full"): "the whole course in order", ("route", "direct"): "straight toward the target"}

# A quiz id, as the engine makes them: q-YYYYMMDD-HHMMSS-<concept or kind>[-n].
_QUIZ_ID = partkeys.QUIZ_ID

# What this module reads of a quiz, by the classes that declare it (typed.py):
#   the payload of a quiz's event, whichever of them it is (_quiz_payload);
#   the quiz in progress set aside, or what stands for one whose file cannot be read
#   ({"damaged": True}: _aside_pending);
#   a quiz record, or the empty table where the folder holds none that can be read
#   (_record_here).
# The folder's own quiz in progress is typed.PendingQuiz where it is read. (Its file can
# hold a stored plan for a sheet instead, which typed.py does not declare: it is told from
# a quiz by having no "sealed", and nothing else of it is read here.)
_QuizPayload = Union[typed.QuizNewPayload, typed.QuizSubmitPayload, typed.QuizSavePayload,
                     typed.QuizDroppedPayload, typed.GradedPayload, typed.RelabelPayload]
_AsidePending = Union[typed.PendingQuiz, typed.DamagedQuiz]
_Record = Union[typed.QuizRecord, typed.PartialRecord]

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
# What the day replayed work is recorded under is called when it is a day after today: the
# record's newest event was already dated there, and the work is not dated before it (_stamp).
MOVED_TO_NEWEST = "the date of the newest work this record already held"
MOVED_TO_SITTING = "the date this device gave to earlier work in that sitting"

# Why the engine refused a quiz, in words a learner understands. The engine's own message, written
# for the tutor, goes in the item's "detail".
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
    """An event that cannot be replayed, for a reason worked out here (not the engine's).
    `detail` is the engine's own message, when a refusal of the engine is behind it and is
    put to the learner in other words here; it is kept in the item for the tutor."""

    def __init__(self, reason, code=None, detail=None):
        Exception.__init__(self, reason)
        self.reason = reason
        self.code = code
        self.detail = detail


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
        # The newest time the record knew of before anything of the sitting was added: what
        # the reply says of a date after today depends on whose date it was (_moved).
        newest = _newest_time(store.load(self.home))
        return {"app": "Etta", "kind": REPLAY_KIND, "format": REPLAY_FORMAT,
                "record": self.manifest.get("record"), "common_point": point.get("seq"),
                "set_aside_at": self.manifest.get("set_aside_at"), "point_in_folder": held,
                "events": len(events), "started_at": clock.iso(self.now), "finished_at": None,
                "done": False, "quizzes": quizzes, "steps": steps, "dirty": [], "removed": [],
                "newest_before": clock.iso(newest) if newest is not None else None}

    def _requests_to_name(self, events):
        """The sequence numbers of the sitting's requests (what the learner asked to do next)
        that are named as not carried: those still on the sitting's list at its end, which
        this record's own list does not hold. A request leaves the sitting's list in the save
        of the command that met it (its lesson started, the quiz that met it recorded) or
        cleared the list, and each such save holds the list as it left it (_requests_left):
        the rules for that are requestlist's and are not repeated here. A request is never
        replayed: adding one is a rule of the `next` command."""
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
        """The item naming a request that is not carried over."""
        cid, kind = payload.get("id"), payload.get("kind")
        text = ("You had asked %s next. That request was not carried over: ask again if you still want it."
                % (REQUEST_WORDS.get(kind, REQUEST_WORDS["lesson"]) % self._title(cid)))
        return self._item("request", step, text, concept=cid, request=kind)

    def _step_for(self, event, known, quizzes, recorded, pending_id, last_submit, asked=()):
        """The step for one set-aside event.

        A step is settled here, with nothing left to run, when the newer record already holds the
        event (ALREADY; but see _files_wait for a correction or a relabel whose record file was
        never written), when the event carries nothing (SKIPPED), and when it is only named to the
        learner (NOT_CARRIED). Every other step is given the "action" to run and the fields of the
        event that action needs, so running it never goes back to the event.

        `known` indexes the newer record's events. `quizzes` is the plan's {set-aside quiz id:
        {"now", "state", ...}} (see _quiz_info), filled in as the events go by. `recorded`,
        `pending_id` and `last_submit` say how each quiz of the sitting ended (see _quiz_step).
        `asked` holds the sequence numbers of the requests to name (_requests_to_name)."""
        kind = event.get("type")
        payload = _payload(event)
        step = {"seq": event["seq"], "type": kind, "at": _original_text(event), "origin": _origin(event),
                "status": "todo", "outcome": None, "action": None}
        quiz_id = _quiz_payload(event).get("quiz_id") if kind in QUIZ_TYPES else None
        if quiz_id is not None and not _is_quiz_id(quiz_id):
            quiz_id = None
        same = known.match(event)
        if same is not None and kind in CHANGE_TYPES and self._files_wait(same):
            # The record holds this change's event, but the quiz's record file does not show
            # it: an earlier call saved the event and was stopped before the file was written.
            # The step is planned like any other, and quiz amend finishes the file when it is
            # sent the same change again (_change_quiz).
            same = None
        if same is not None:
            if quiz_id:
                info = quizzes.setdefault(quiz_id, _quiz_info())
                now_id = _quiz_payload(same).get("quiz_id")
                if _is_quiz_id(now_id) and info["state"] in ("todo", "present"):
                    info.update(now=now_id, state="present")
            if kind == "lesson_done":
                # Whether the lesson, as this record holds it, saved a page: asked when a
                # correction of that page comes up later in the sitting (_came_with_lesson).
                step.update(concept=payload.get("concept"), notes=bool(_payload(same).get("notes")))
            return _settled(step, ALREADY)
        if kind == "quiz_discard" and quiz_id and quiz_id not in known.quiz_ids and self._holds_open(quiz_id):
            # The sitting dropped a quiz that this record still holds open, and the other device
            # has done nothing with it since the common point: it is dropped here as well, in
            # its turn, so that the quiz the sitting took in its place can be started.
            step.update(action="quiz_discard", drop=quiz_id)
            return step
        if kind in QUIZ_TYPES:
            step = self._quiz_step(step, _quiz_payload(event), quiz_id, quizzes, recorded, pending_id, last_submit)
            if step["action"] in CHANGE_TYPES:
                # The change itself, as quizlog reads it from the event.
                step["change"] = quizlog.event_ref(payload)
            return step
        if kind in ("lesson_start", "lesson_done"):
            step.update(action=kind, concept=payload.get("concept"))
            if kind == "lesson_done":
                step.update(rungs=payload.get("rungs"), worked=payload.get("worked"))
                if payload.get("notes") == "":
                    # The event says that this lesson wrote no page (lessons.done, from 1.16).
                    # One with no "notes" at all was written by 1.15.0 and cannot tell.
                    step["no_page"] = True
            return step
        if kind == "lesson_notes":
            # The digests of the page before and after the correction, as its event names them.
            step.update(action=kind, concept=payload.get("concept"), was=payload.get("was"), now=payload.get("now"))
            return step
        if kind in ("note", "preference"):
            step.update(action="note", text=payload.get("text"), preference=kind == "preference")
            heard = known.heard(kind, payload.get("text"))
            if heard is not None:
                # The newer record was told the same thing since the common point. Whether it
                # still keeps it is asked when this step's turn comes (_note_stands).
                step["heard"] = heard
            return step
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
        if kind == REQUEST_TYPE:
            if event["seq"] in asked:
                return _settled(step, NOT_CARRIED, self._request_item(step, payload))
            return _settled(step, SKIPPED)
        if kind in SILENT_TYPES:
            return _settled(step, SKIPPED)
        return _settled(step, NOT_CARRIED, self._named(step, kind))

    def _quiz_step(self, step, payload: _QuizPayload, quiz_id, quizzes, recorded, pending_id, last_submit):
        """The step for one event of a quiz that the newer record does not hold.

        `recorded` holds the ids of the quizzes the sitting recorded, `pending_id` is the id of the
        quiz in progress set aside (or None), and `last_submit` gives each quiz's last quiz_submit
        by sequence number (see _quiz_ends).

        A quiz is replayed only when the sitting recorded it or left it in progress. Of its events,
        the quiz_new starts it, only the last quiz_submit puts answers in, and the record grades
        it. A quiz_discard or quiz_expired that comes here carries nothing (_step_for plans the
        one discard that does: of a quiz this record still holds open). A correction or a
        relabel is planned whatever became of its quiz, because it may change a quiz recorded
        before the sitting (_step_for adds the change itself to the step). A placement is never
        replayed: once an event of a quiz says it is one, every later step of that quiz is
        passed over (the placement event itself is named)."""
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

    def _pending_steps(self, pending: Optional[_AsidePending], quizzes, steps, events, known):
        """The steps that open the quiz in progress again, when none of its own events did, or
        a named step when it cannot be (damaged, a placement, or expired unanswered).

        `events` are the set-aside events and `steps` the steps planned for them, one for one;
        `known` indexes the newer record's events.

        The copy of the quiz set aside is the whole quiz as this device held it, and that says
        nothing of who did what to it. So a quiz the sitting did not start, save to or submit
        after the common point is not this sitting's work. When the newer record knows that
        quiz (it holds it in progress, or its events since the common point name it), what it
        has made of the quiz since (other answers, a discard) stands: nothing is opened and
        nothing is said. And when the newer record holds in progress a quiz begun before the
        common point, only the answers the sitting saved since are put in ("saved" on the
        step; see _do_quiz_start). Two cases keep the whole copy: a newer record that knows
        nothing of the quiz, and history lines after the common point that could not be read
        (one of them may have been a save or a submit)."""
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
            # The other device finished this very quiz: the record holds it, graded, and there is
            # nothing left to open. Its result stands. Answers this sitting put in or saved
            # since the common point are dropped, and that is said when they are not the ones
            # the quiz was graded with: the record does not hold them.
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
            return [_settled(step, SKIPPED)]      # not touched in this sitting: the newer record's quiz stands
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
        """Whether the newer record holds the quiz in progress as a recorded quiz: the same id and
        the same questions, taken to its end on the other device."""
        try:
            record = store.load_quiz_record(self.home, pending["quiz_id"])
        except EttaError:
            return False
        return bool(pending.get("hash")) and record.get("hash") == pending.get("hash")

    def _unlike_recorded(self, pending: typed.PendingQuiz, own, whole):
        """Whether the sitting did something, since the common point, to a quiz in progress that
        the other device has finished, which the record of that quiz does not show: it put in
        answers other than the ones graded, or saved an answer to a question that was graded
        with another. `own` are the sitting's events of the quiz that the record does not
        hold; with `whole` (history lines were lost) the whole copy counts as the sitting's."""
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
        """Whether this folder's quiz in progress is the quiz `quiz_id`, still waiting for its
        answers (quiz discard refuses a quiz whose answers are in)."""
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        return (isinstance(mine, dict) and bool(mine.get("sealed")) and mine.get("quiz_id") == quiz_id
                and mine.get("answers") is None)

    def _home_holds_pending(self, pending: typed.PendingQuiz, now_id):
        """Whether this folder's quiz in progress is the one set aside, answers and all: the
        quiz `now_id`, which is the id the plan knows the set-aside quiz by in this record (an
        event of the quiz was found here by its origin), with the same submitted answers and
        the same answers saved partway. Another quiz that happens to hold the same questions
        and answers is not it (C005)."""
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        return (isinstance(mine, dict) and bool(now_id) and mine.get("quiz_id") == now_id
                and mine.get("answers") == pending.get("answers")
                and (mine.get("saved_answers") or {}) == (pending.get("saved_answers") or {}))

    @staticmethod
    def _mark_describing(steps):
        """The step that describes each quiz and each lesson: a quiz's last step (its record, or
        for the quiz in progress its submit or start), a lesson's done (or its start alone).

        And the step that brings each lesson's page ("notes"): the last lesson finished on
        the concept whose event does not say that it wrote none ("no_page", _step_for). The
        page set aside is the last one the sitting wrote, so it goes with the last lesson
        that may have written it. Where every lesson finished on the concept says it wrote
        no page, the sitting wrote none, and no step brings the page the folder had."""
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
            step["notes"] = True              # the notes file holds this lesson's notes
        for step in steps:
            step.setdefault("describe", step["action"] in CHANGE_TYPES + ("lesson_notes", "note", "setting",
                                                                          "project_record"))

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
        """Mark a step done. Its item is kept when the step is the one that describes its quiz or
        lesson, and for a quiz that could not be carried at any of its steps (its later steps are
        then passed over without a word)."""
        step.update(status="done", outcome=outcome)
        if item is not None and (step.get("describe") or (outcome == NOT_CARRIED and step.get("quiz"))):
            step["item"] = item

    def _stamp(self, step, state):
        """The time a step's events are stamped with (the rule of "Times" in the module's
        description), and the step's "moved": [its own local date, the date it is recorded
        under] when the two differ.

        The later of the event's original time and REPLAY_GAP_SECONDS after the newest event,
        moved to today (no earlier than `now`) when that is not on the event's own local date.
        A step without a time of its own (a quiz in progress whose times cannot be read) is
        stamped from the record and `now` alone.

        The replay itself dates nothing after today. Where that stamp would fall on a later
        local day than today's (a replay close to midnight, where the gaps run past it), the
        gap is left out: the stamp is the latest of the original time, the newest event and
        `now`, and several events may then share a second. A stamp so made is after today
        only when the record's newest event already is, or the event's own time: it then
        takes that time, which keeps the history in order and invents no date."""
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
        """For a step left running by an interrupted call: whether its own event is in the record
        (then the step is finished from that event) or not (then it is replayed). The event
        is known by the step's origin (_wrote), whatever else was written in the same second.
        For a correction or a relabel the event alone is not enough: see _change_landed. Nor
        is it for a quiz opened again whose answers saved partway are not in yet: the call
        stopped between the two, and the step is run again to put them in (C006)."""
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
        """Settle a correction or a relabel whose own event (`found`) an interrupted call left
        in this record. Returns whether the step is finished.

        quiz amend saves the event first and writes the quiz's record file after. When the
        call was stopped between the two (the write failed), the file does not show the
        change yet. The step is then not finished: it is run again, and quiz amend, finding
        its own change waiting, writes the file and saves nothing a second time
        (_change_quiz). Counting the step as done there would leave the file behind the
        record, and have the sitting's next change to the same quiz refused for it.

        When the file shows the change, the step is finished as carried, with the item it
        would have been given: by now every question of the change is held here, and the
        ones held in another way are the ones the other device had changed first. The
        quiz's entry in the plan is left as it is: the change did not record or open it."""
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
        """Whether a quiz_amend or quiz_relabel event of this record still waits for its
        quiz's record file: the event was saved and the file could not be written just
        after (quizlog.owed)."""
        target = _quiz_payload(event).get("quiz_id")
        if not _is_quiz_id(target):
            return False
        record = self._record_here(target)
        waiting = quizlog.owed(self.home, record) if record else None
        return waiting is not None and waiting["event"]["seq"] == event["seq"]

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

    def _pending_source(self, quiz_id) -> Dict[str, Any]:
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

    def _record_source(self, quiz_id) -> Dict[str, Any]:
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

    def _quiz_open(self, step, state, stamp, source) -> typed.PendingQuiz:
        """The quiz in the record now: the folder's quiz in progress when it is this very quiz
        (_is_this_quiz: a quiz the newer record already held, or one an interrupted call or an
        earlier replay started), otherwise a new one started from the same questions. Returns
        the pending quiz."""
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

        It is when it has the id that quiz is known by in this record: the plan's "now" (an
        event of the quiz was found here by its origin, or this replay started it), the
        sitting's own id (a quiz both records held open at the common point), or an id
        whose quiz_new event here names the sitting's quiz as the one it repeats (_repeats:
        an interrupted call, or an earlier replay of this sitting, started it).

        A quiz id is made of a time and a topic, so two devices can give two quizzes one
        id. The questions are therefore compared as well, whole and in their order
        (_same_questions). Their fingerprint ("hash") is not asked: it is the same for
        another order of the same prompts and for other answer keys, and a quiz taken for
        this one on it alone was graded against the wrong sheet (C002)."""
        here = mine.get("quiz_id")
        known = here and (here in (info.get("now"), quiz_id) or self._repeats(here) == quiz_id)
        return bool(known) and _same_questions(mine, source)

    def _repeats(self, quiz_id):
        """The id of the sitting's quiz that this record's quiz `quiz_id` was started from by a
        replay: the "replayed_quiz" of its quiz_new event, among this record's events since
        the common point. None when it was not started by a replay.

        The newest quiz_new event with that id decides. An id can be given twice: it is kept
        from a recorded quiz only, and replayed events may share a second (_stamp), so a quiz
        the replay started and took back and the next quiz on that topic can have one id.
        The quiz in progress is then the one started last."""
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        for event in reversed(newer):
            if event.get("type") == "quiz_new" and _quiz_payload(event).get("quiz_id") == quiz_id:
                return _quiz_payload(event).get("replayed_quiz")
        return None

    def _put_back_plan(self, before):
        """Leave the quiz in progress as it was before a sheet's plan replaced it: no file, or the
        stored plan the newer record held (an expired quiz the plan dropped is not brought back)."""
        if isinstance(before, dict) and not before.get("sealed"):
            self._note_files({"dirty": [store.write_pending(self.home, before)]})
        else:
            self._note_files({"removed": store.clear_pending(self.home)})

    def _drop_started(self, quiz_id, stamp) -> None:
        """Take back a quiz this replay started and could not finish: its figures and its file go,
        and a quiz_discard event says so, as quiz discard would (whether or not answers were in)."""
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
        """The plan's entry for the step's quiz, or None when an earlier step of that quiz could
        not be carried (the rest of its steps are then passed over)."""
        info = self.progress["quizzes"].setdefault(step["quiz"], _quiz_info())
        if info.get("state") == "not carried":
            return None
        return info

    def _do_quiz_start(self, step, state, stamp):
        """Open the quiz again from the same questions, and put back any answers the learner had
        saved partway. Returns (outcome, item), as every _do_ method does.

        When the quiz was begun before the common point and this record holds that very quiz
        in progress (the same quiz id), only the answers this sitting saved since are put in
        (the step's "saved", from _pending_steps): the others are the record's own, and may have
        been changed there since. Started again as a new quiz, it gets every saved answer back."""
        if self._quiz_state(step) is None:
            return SKIPPED, None
        try:
            source = self._source(step["quiz"])
            if source["record"] is not None:
                self._judgments(source)   # checked before anything is started
            mine = self._quiz_open(step, state, stamp, source)
            saved = self._saved_to_put(step, source, mine)
            if saved:
                # Answers the learner saved partway through wait in the reopened quiz as well.
                self._note_replaced(step, mine, saved)
                self._note_files(quizflow.save(self.home, state, {"answers": saved}, stamp))
                mine = store.read_pending(self.home)
        except (EttaError, _NotCarried) as exc:
            self._give_up(step, stamp, exc)
            raise
        return CARRIED, self._open_item(step, mine.get("quiz_id"))

    def _saved_to_put(self, step, source, mine: typed.PendingQuiz):
        """{question id: answer}: the answers saved partway in the sitting that are to be saved
        to the quiz `mine` of this record, or {} when it already holds every one of them or
        its answers are in. For a quiz begun before the common point that this record holds
        under the same id, they are the answers this sitting saved since (the step's "saved")."""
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
        """Whether a quiz this step opened again in a call that was cut short still lacks
        answers the sitting saved partway (_landed)."""
        try:
            source = self._source(step["quiz"])
        except _NotCarried:
            return False
        mine: Optional[typed.PendingQuiz] = store.read_pending(self.home)
        return isinstance(mine, dict) and bool(self._saved_to_put(step, source, mine))

    def _note_replaced(self, step, mine: typed.PendingQuiz, answers):
        """Keep, for what is said of the quiz, that this step is about to put the sitting's
        `answers` (saved partway, or submitted) over what the other device did to the
        record's quiz `mine` since the common point: over the answers it put in ("replaced"),
        or over an answer it saved to a question that the sitting answers differently
        ("replaced_saved", the question ids). The sitting's answers win either way (the rule
        of section 7.1), and the learner is told what they replaced. Kept in the progress
        before the command runs, so that a call cut short just after it says the same.

        Only what the other device did counts (_done_there). Answers the record held from
        before the common point are the sitting's own earlier ones: changing those replaced
        nothing of another device's, and nothing is said."""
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
        """What the other device did, since the common point, to the quiz `now_id` of this
        record: (the ids of the questions it saved an answer to, whether it put answers in).

        Of this record's events since the common point, the other device's are the ones
        that are neither the sitting's own (an event with the origin of a set-aside event:
        the very line, or its replay) nor written by a replay of the sitting's quiz `quiz_id`
        (they name it as the quiz they repeat). A save the learner made on this record after
        an earlier replay of the sitting is the record's own as well."""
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
        """Open the quiz again when it is not open, and put in the answers the learner submitted."""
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
        """Open the quiz again when it is not open, put the answers in, and record it with the
        judgments worked out again from its record. The judgments come first, so a quiz whose
        grading cannot be repeated is never started."""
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
        """Drop the quiz in progress that the sitting dropped, when this record still holds it
        open and unanswered (planned in _step_for). It carries no learning, so nothing is said
        of it. Run again after an interrupted call, it finds the quiz gone and does nothing."""
        if self._holds_open(step["drop"]):
            self._note_files(quizflow.discard(self.home, state, stamp))
        return SKIPPED, None

    def _give_up(self, step, stamp, exc):
        """A quiz that cannot be carried: one this replay started is taken back, unless the
        failure is the folder's own (then the next call continues with it)."""
        if isinstance(exc, EttaError) and exc.code in _STOP_CODES:
            return
        self.progress["quizzes"][step["quiz"]]["state"] = "not carried"
        self._drop_started(step["quiz"], stamp)

    def _do_quiz_amend(self, step, state, stamp):
        """Repeat a correction on the quiz as this record holds it (see _change_quiz)."""
        return self._change_quiz(step, state, stamp)

    def _do_quiz_relabel(self, step, state, stamp):
        """Repeat a relabel of a mistake on the quiz as this record holds it (see _change_quiz).
        The quiz was recorded here under the mistake's first label, so this step leaves what
        the relabel left on the first device: its event, the first label and the reason in the
        quiz record and its report, and the rule that a mistake is relabeled once."""
        return self._change_quiz(step, state, stamp)

    def _change_quiz(self, step, state, stamp):
        """Send a correction or a relabel again, with the changes its event committed, for
        the questions this record does not already hold changed.

        The changes are the event's own (quizlog.changes_of). A question this record already
        holds changed the same way, by an earlier step of this replay or from before the two
        devices parted, is left out: sending it again would have the engine refuse the whole
        command, the new questions with it (a question is corrected once, a mistake relabeled
        once). A question it holds changed in another way is left as it is, and named.

        A relabel also leaves out a question that has no mistake to relabel in this record
        (the other device has since marked it right): quiz amend would refuse the whole
        command for it, the other mistakes' labels included. It is named as well (C010).

        Named once. When nothing is left to send and a question is held in another way, the
        whole change is named as not carried. A change that an earlier replay of this
        sitting carried in part does not come here again: its replayed event has the
        set-aside event's origin, so planning finds it in the record and drops the step.

        A change this record holds in its history while the quiz's record file does not show
        it (an earlier call was stopped between the two) is among the questions left, since
        the file is what is read here. quiz amend, sent the same change again, writes the
        file and saves nothing a second time. Any other change to that quiz is refused until
        then, and is named with CHANGE_WAITS.

        A change for a quiz whose record here has lost its log is refused by quiz amend and
        named with CHANGE_NO_LOG."""
        quiz_id = step["quiz"]
        info = self.progress["quizzes"].get(quiz_id) or {}
        if info.get("state") == "not carried":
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
            return ALREADY, None                    # every question it names is changed here already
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
        """{question id: why} for the questions of `qids` that a relabel step cannot relabel
        in this record's copy of the quiz (`here`), by the engine's own rule
        (quizflow.relabel_blocked). Empty for a correction, and when the record cannot be
        read (quiz amend then says what is wrong)."""
        if step["action"] != "quiz_relabel" or not here:
            return {}
        found = {}
        for qid in qids:
            why = quizflow.relabel_blocked(here, qid)
            if why is not None:
                found[qid] = why
        return found

    def _change_item(self, step, record: _Record, target, differ, gone=None):
        """The item for a correction or a relabel that was added to the quiz `target`.
        `record` is the quiz's record as set aside, for the words that name the quiz, and
        `differ` the questions the other device had already changed in another way: they
        were left as they are, and the item says so. `gone` is _no_mistake's: the mistakes a
        relabel left out because this record no longer holds them as mistakes."""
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
        """This folder's record of a quiz, or an empty one when it cannot be read (quiz amend
        itself then says what is wrong with the quiz)."""
        try:
            return store.load_quiz_record(self.home, quiz_id)
        except EttaError:
            return {}

    def _judgments(self, source):
        """The tutor's judgments of a recorded quiz as quizlog gives them: the ones the tutor
        sent, checked to give the first result again for every question. Raises _NotCarried
        when they do not, and when the record does not hold them (its log is gone)."""
        record = source["record"]
        if record is None:
            raise _NotCarried("it was never marked")
        found = quizlog.first_judgments(record)
        if found is None:
            raise _NotCarried("its grading could not be repeated exactly")
        return found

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
        return CARRIED, self._lesson_item(step, cid, started=True)

    def _do_lesson_done(self, step, state, stamp):
        """Finish the lesson again on this record, with its rungs and worked strategy, and with
        its notes when this is the lesson that brings the page (_mark_describing): the last
        one finished on that concept in the sitting that may have written it."""
        cid = self._concept(step)
        notes = self._lesson_notes(cid) if step.get("notes") else None
        rungs = step.get("rungs") if type(step.get("rungs")) is int else 0
        worked = step.get("worked") if isinstance(step.get("worked"), str) else None
        out = lessons.done(self.home, state, self.cur, cid, stamp, rungs=rungs, worked=worked, notes_text=notes)
        self._note_files(out)
        return CARRIED, self._lesson_item(step, cid, started=False)

    def _lesson_notes(self, cid):
        """The lesson notes set aside for a concept, without what the engine writes on the page:
        the header (it is written again with the replay's date) and, when the sitting corrected
        the page after the lesson, the line that gives the day of the correction (the page is
        saved here as the page of the lesson, on the day the lesson has in this record). When
        the newer record has its own, different notes for the same concept, both are kept, its
        own first. When one of the two pages holds the whole of the other, the longer one is
        kept, and nothing is written twice: a page that is only a part of the saved one never
        replaces it, and a step run again after a call that stopped once the page was written
        meets its own first pass and leaves it as it is. The two are compared as the tutor
        wrote them (_page_text).

        None, and the lesson is finished here with no page, when the sitting has no page for
        the concept, or when its page is one this record's own correction replaced
        (_page_replaced_here): the sitting did not write it."""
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
        """The lesson page set aside for a concept, as text, or None when the sitting has none.
        It is the last one the sitting wrote: the lesson's own, or a correction of it. Where
        the sitting wrote none (a lesson taught again without notes), it is the page the
        folder had before, which is set aside all the same (replayaside._named_files): no
        lesson step asks for it when the lesson's event says it wrote no page
        (_mark_describing), and _page_replaced_here looks at it when the event cannot tell."""
        path = self._page_path_set_aside(cid)
        return _read_text(self.files_dir, path) if path else None

    def _page_path_set_aside(self, cid):
        """Where the lesson page set aside for a concept is, among the files set aside, or None."""
        for entry in self.manifest.get("files") or []:
            path = entry.get("path") or ""
            parts = path.split("/")
            if len(parts) == 3 and parts[0].lower() == "lessons" and parts[2].startswith(cid + "-"):
                return path
        return None

    def _page_replaced_here(self, cid):
        """Whether the lesson page set aside for a concept is, byte for byte, a page that a
        correction on this record replaced since the common point: the "was" of one of its
        lesson_notes events for that concept.

        That is the one sure sign that a lesson wrote no page when its event does not say.
        A lesson taught again without notes leaves the page as it was, and the page is set
        aside with the lesson all the same. Kept beside this record's page, it put back the
        very text the other device's correction took out, under the words of a lesson added.
        From 1.16 the event says so itself ("notes" is ""), and the step then never asks for
        the page (_mark_describing). An event written by 1.15.0 has no "notes", also when
        the lesson wrote a page, and 1.15.0 can open and add to a record that 1.16 wrote, so
        the row cannot tell either. The bytes can: a page the sitting wrote that is the
        same, byte for byte, as the one the correction replaced holds nothing the correction
        did not have in front of it.

        For such an event, where the newer record's page was changed in another way (the
        other device taught the lesson again with new notes, or corrected the page under
        1.15.0, which wrote no event for it), nothing says what the page set aside is, and
        both pages are kept as before (_lesson_notes)."""
        path = self._page_path_set_aside(cid)
        data = _read_bytes(self.files_dir, path) if path else None
        if data is None:
            return False
        digest = hashlib.sha256(data).hexdigest()
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        return any(event.get("type") == "lesson_notes" and _payload(event).get("concept") == cid
                   and _payload(event).get("was") == digest for event in newer)

    def _page_place(self, cid):
        """Where this record keeps a concept's lesson page, relative to the home."""
        meta = self.cur.meta(cid)
        return "lessons/%s/%s-%s.md" % (meta["domain"], cid, store.slug(meta["title"]))

    def _do_lesson_notes(self, step, state, stamp):
        """Correct the lesson's page again on this record, through the function `lesson notes`
        runs (lessons.rewrite_notes): one lesson_notes event, and no lesson, XP or streak.

        The corrected text is the page set aside, as the tutor wrote it (_page_text); the
        event names the page's bytes before the correction ("was") and after it ("now").
        What is done is asked in this order:
          - the sitting's own lesson on that concept brought the page (_came_with_lesson),
            in this replay or in an earlier one of the same sitting: the page set aside is
            the last one the sitting wrote, so it went in with the lesson, corrected, and
            whatever that step made of it, or was made of the page since, stands. Nothing is
            written and nothing is said;
          - this record's page is the corrected page already (its bytes are "now", or its
            text is the corrected text): nothing is written and nothing is said;
          - it is the page the correction replaced (its bytes are "was"), or there is no
            page: the corrected text is the page, also when the correction only took
            something out of it;
          - it is anything else: each device changed the page. Both versions are kept, this
            record's own first, and the item says so. That holds as well when one version
            has the whole of the other in it: a sentence one device took out is in the
            longer text still, so keeping the longer one alone would keep it, or put it
            back, without a word (C411, after its review). The tutor is told to read such a
            page and write it again (references/engine.md).
        A lesson that is not finished in this record has no page to correct: the correction
        is named as not added (the page itself is copied with the other files where the
        record has none), unless the sitting's own lesson was named as not added just before.

        Run again after a call that stopped once the page was written and before the event
        was saved, the step finds its own first pass: the step keeps, before the page is
        touched, the digest the page then had ("page_was") and whether both texts were kept
        ("both_kept"), so the event it saves and the words it gives are those of a step that
        ran through."""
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
        if not resumed and (self._came_with_lesson(cid) or here == mine
                            or (digest is not None and digest == step.get("now"))):
            return ALREADY, None
        if resumed and digest != step["page_was"] and here and mine in here:
            text = here                             # this step's own first pass wrote the page
        elif replaced or not here:
            text = mine
        else:
            text = here + "\n\n" + mine
        if not resumed:
            step.update(page_was=digest, both_kept=text is not mine)
            self.save()
        out = lessons.rewrite_notes(self.home, state, self.cur, cid, stamp, text, was=step["page_was"])
        self._note_files(out)
        return CARRIED, self._notes_item(step, cid)

    def _came_with_lesson(self, cid):
        """Whether the sitting's own lesson on a concept brought the page set aside to this
        record: its lesson_done step was carried with the notes in this replay (the step's
        "notes": _mark_describing), or this record holds that lesson already, found by its
        origin when the replay was planned, and its event there names a page (_step_for).

        The second is a sitting brought back: an earlier replay carried the lesson with
        the page, and judged the correction already there, which writes no event to find it
        by. The page may have been corrected again on the record since, so its text is not
        asked: the sitting's page went in then, and what came after it stands."""
        return any(other.get("type") == "lesson_done" and other.get("concept") == cid
                   and other.get("notes") and other.get("outcome") in (CARRIED, ALREADY)
                   for other in self.progress["steps"])

    def _lesson_named(self, cid):
        """Whether this sitting's own lesson on a concept has been named as not added."""
        return any(other.get("action") == "lesson_done" and other.get("concept") == cid
                   and other.get("outcome") == NOT_CARRIED and other.get("item")
                   for other in self.progress["steps"])

    def _do_note(self, step, state, stamp):
        """Add the note (or what the learner asked for) again, unless the record was told the
        same thing since the common point and that still stands (_note_stands). The words
        said are the engine's own copy of the text, as it stored it."""
        preference = bool(step.get("preference"))
        if step.get("heard") is not None and self._note_stands(step, state, preference):
            return ALREADY, None
        out = lessons.add_note(self.home, state, step.get("text") or "", stamp, preference=preference)
        self._note_files(out)
        return CARRIED, self._note_item(step, out["preference" if preference else "note"]["text"])

    def _note_stands(self, step, state, preference):
        """Whether a note or a preference needs no adding: the newer record's events since the
        common point hold the same text (the step's "heard": the latest original time of one),
        and the record still keeps that text, or adding it would push out something said
        after it.

        The record keeps a few of each, newest first (PREFERENCES_KEPT, NOTES_KEPT), so a text
        it was told may have been pushed out since. This is asked when the step's turn comes,
        of the profile as it then stands, because earlier steps of the same sitting change
        it. Four cases:
          - the profile holds the text: nothing to add, and it is not said twice;
          - it does not, and the sitting said it before the record last heard it (or in the
            same second): the record heard it later and newer ones have pushed it out since.
            Adding it now would put an older request above those and push the oldest of them
            out, so it is left;
          - it does not, the sitting said it after the record last heard it, and the entry
            that adding it would push out (the last of a full list) was itself said after
            the sitting said this (_last_said): by the times things were said it is not among
            the newest the record keeps, so it is left. Without this case an old statement
            pushed out a request made after it;
          - otherwise the learner asked again for something the record has let go, and what
            it pushes out is older than the asking: it is added, as the newest.

        A step that is left writes no event. So when the same sitting is brought back, the
        step is not found by its origin (_Known.match finds only an action that was added)
        and comes here again, to a profile that has moved on. The third case is what makes
        that second judgment end as the first did once newer requests have pushed the text
        out: every one of them was said after the sitting (C425, after its review)."""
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
            return False                # there is room: nothing is pushed out
        said = self._last_said("preference" if preference else "note", kept[limit - 1].get("text"))
        return said is not None and said > _time_key(step.get("at"))

    def _last_said(self, kind, text):
        """The latest original time at which this record was told a note or a preference
        with this text since the common point, in the form of _time_key, or None when it was
        not (the entry is from before the two devices parted, and so from before the sitting).
        Read from the record's events as they stand now, the sitting's own replayed steps
        among them, each under the time it was first said (_Known.heard)."""
        _held, newer = _newer_events(self.home, self.manifest.get("common_point") or {})
        return _Known(newer).heard(kind, text)

    def _do_setting(self, step, state, stamp):
        """Apply the setting, unless the other device changed the same setting later (by original
        time): then the later change stands, and this one is named as not applied."""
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
        # Stored as the `set` command stores it. What that refuses, an offset while a stored time
        # zone decides the local day, is refused here too, and named as not added (_run_step).
        saved = settings.apply(self.home, state, key, value, stamp)
        self._note_files(saved)
        return CARRIED, self._setting_item(step)

    def _do_project_record(self, step, state, stamp):
        """Record the project review again from the evaluation kept beside its feedback. A review
        saved without one cannot be recorded again, and is named."""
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
        """The item for the quiz in progress opened again (only from the step that describes it).
        `now_id` is the quiz's id in this record."""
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
                # Both devices put answers in: this sitting's stand (section 7.1), and that is said.
                text += " Your record had other answers put in for it; the ones from this device replaced them."
                part += ", which replaced the other answers your record had for it"
            elif info.get("replaced_saved"):
                # The other device saved an answer that these answers differ from: said as well.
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
                # Both saved an answer to one question: this sitting's stands, and that is said.
                one = len(over) == 1
                text += (" Your record had %s saved to %s; the %s this device had saved replaced %s."
                         % ("a different answer" if one else "different answers", _join(over),
                            "one" if one else "ones", "it" if one else "them"))
                part += ("; the %s this device had saved to %s replaced the %s your record had"
                         % ("answer" if one else "answers", _join(over), "one" if one else "ones"))
            part += ")"
        return self._item("quiz in progress", step, text, part=part, quiz_id=step["quiz"], now=now_id)

    def _quiz_item(self, step, now_id, score):
        """The item for a recorded quiz that was added, with its mark when the score is known."""
        words = self._words_of(step["quiz"])
        mark = ""
        if isinstance(score.get("correct"), int) and isinstance(score.get("total"), int):
            mark = " (%d of %d)" % (score["correct"], score["total"])
        text = "The %s from %s was added%s." % (words, self._date_of(step), mark)
        part = "the %s%s" % (words, mark)
        info = self.progress["quizzes"].get(step["quiz"]) or {}
        if info.get("replaced"):
            # Both devices put answers in for this quiz: this sitting's were graded, and that is said.
            text += " Your record had other answers put in for it; it was graded with the ones from this device."
            part += " (graded with this device's answers, which replaced the other answers your record had for it)"
        elif info.get("replaced_saved"):
            # The other device saved an answer that the answers graded differ from: said as well.
            over, one = info["replaced_saved"], len(info["replaced_saved"]) == 1
            text += (" Your record had %s saved to %s; it was graded with the ones from this device."
                     % ("a different answer" if one else "different answers", _join(over)))
            part += (" (graded with this device's answers, which replaced the different %s your record had saved "
                     "to %s)" % ("answer" if one else "answers", _join(over)))
        return self._item("quiz", step, text, part=part, quiz_id=step["quiz"], now=now_id)

    def _lesson_item(self, step, cid, started):
        """The item of a lesson carried: one started, or one finished."""
        title = self._title(cid)
        if started:
            return self._item("lesson", step, "The lesson you started on %s on %s was added."
                              % (title, self._date_of(step)), part="the lesson you started on %s" % title, concept=cid)
        return self._item("lesson", step, "The lesson on %s from %s was added." % (title, self._date_of(step)),
                          part="the lesson on %s" % title, concept=cid)

    def _notes_item(self, step, cid):
        """The item of a corrected lesson page carried. When the record's page was neither the
        one the correction replaced nor the corrected one (the step's "both_kept"), it says
        that the page holds both."""
        title = self._title(cid)
        part = "the corrected notes for the lesson on %s" % title
        if step.get("both_kept"):
            return self._item("lesson notes", step, "The notes for the lesson on %s were changed on both devices. "
                              "The page now holds both versions, your other device's first." % title,
                              part=part + " (the page was changed on both devices, so it now holds both versions, "
                              "your other device's first)", concept=cid)
        return self._item("lesson notes", step, "The corrected notes for the lesson on %s from %s were added."
                          % (title, self._date_of(step)), part=part, concept=cid)

    def _note_item(self, step, text):
        """The item of a note carried, or of what the learner asked for, in the engine's own copy
        of its text."""
        if step.get("preference"):
            return self._item("note", step, 'What you asked for ("%s") was kept.' % text,
                              part='what you asked for ("%s")' % text)
        return self._item("note", step, 'The note "%s" was added.' % text, part='the note "%s"' % text)

    def _setting_item(self, step):
        """The item of a setting applied. When the other device changed the same setting earlier
        (the step's "other"), it says that this device's later change is the one kept."""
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
        """The item of a project review carried, with its score when the record gives one."""
        title = self._project_title(step.get("project"))
        mark = " (%d out of 100)" % score if type(score) is int else ""
        return self._item("project", step, "The review of your project %s from %s was added%s."
                          % (title, self._date_of(step), mark),
                          part="the review of your project %s%s" % (title, mark), project=step.get("project"))

    def _landed_item(self, step, payload):
        """The item of a step that landed in an interrupted call, from its own event: the same
        item the step gives when it runs to its end (each is built in one place)."""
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
        return _day_words(clock.today(self.settings, when), clock.today(self.settings, self.now).year)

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
        """{"from", "to", "text"} when replayed work was recorded under a later date than its own.

        The days are the local dates each step kept when it was stamped (_stamp), and the
        sentence names those very days: a local date is put into words as it is, never taken
        for a time and brought to the learner's time zone again (C419: east of UTC+11 that
        named the day after each). The year is given for a day outside the year the work is
        recorded under. The work is recorded under a day after today in two cases (_stamp),
        and the sentence then gives the true one instead of "the day it was added here":
          - the record's newest event was dated there before the replay began (the plan's
            "newest_before"): MOVED_TO_NEWEST;
          - an event of the sitting itself was (a device clock that ran ahead and was then put
            right): that event keeps its own time, and the work after it in the sitting is
            stamped no earlier. The record held nothing dated there, so the sentence says
            whose date it is: MOVED_TO_SITTING (C423).
        A replay planned before the plan kept that time is told as it was then, by the first."""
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
        """What became of the day streak, from the record as it is now: it restarts when the
        record's own study days do not lead up to the day the work was added, and otherwise
        counts those days alone. The streak is taken as it stands on the day of this replay
        (gamify.current_streak), not as it was last stored: work that is not study (a note, a
        setting, a quiz opened again) leaves the stored number where the last study day put
        it, and that streak may have run out since."""
        state = store.load(self.home)
        current = gamify.current_streak(state, clock.today(state.get("settings"), self.now))
        if current < 1:
            return "your streak starts again the next time you study"
        if current == 1:
            return "your streak restarts, and stands at 1 day"
        return "your streak is counted from the days in this record alone, and stands at %d days" % current

    def _pending_result(self) -> Optional[Dict[str, Any]]:
        """The reply's "pending_quiz": the quiz in progress that this replay opened again, as long
        as the folder's quiz in progress is still that quiz; otherwise None."""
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
        """Index `newer`, which is in sequence order:
          by_origin {(type, origin): the first event of that type with that origin}
          heard_at  {(type, text): the latest original time of a note or a preference with
                    that text}
          latest    {setting name: the last event that changed it}
          changes   {setting name: [{"at", "value"}], every change to it, in order}
          quiz_ids  the quiz ids its events name: the quizzes the other device did something with"""
        self.by_origin = {}
        self.heard_at = {}
        self.latest = {}
        self.changes = {}
        self.quiz_ids = set()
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
                self.latest[payload["key"]] = event     # in sequence order: the record's value now
                self.changes.setdefault(payload["key"], []).append(
                    {"at": _original_text(event), "value": payload.get("value")})

    def match(self, event):
        """The newer record's event holding the same action as a set-aside event, or None.

        The same action is the event of the same type with the same origin: the very line,
        where the sitting did land, or the event an earlier replay wrote for it, which took
        its origin (store.replay_origin). Nothing else about the two events is compared, so
        two actions of one kind in one second on two devices are two actions. This is the
        one place that decides whether the record already holds a set-aside event.

        One kind of event is also dropped here for what it says, with another origin: a
        setting the record holds at that value (_same_setting). A note or a preference whose
        text the record was told is not settled here: whether the record still keeps it is
        asked when its step's turn comes (heard, _Replay._note_stands)."""
        kind, payload = event.get("type"), _payload(event)
        same = self.by_origin.get((kind, _origin(event))) if _origin(event) is not None else None
        if same is not None:
            return same
        if kind == "setting":
            return self._same_setting(payload)
        return None

    def heard(self, kind, text):
        """The latest original time at which the newer record's events since the common point
        hold a note or a preference (`kind`) with this text, in the form of _time_key, or
        None when none does."""
        return self.heard_at.get((kind, text)) if isinstance(text, str) else None

    def _same_setting(self, payload):
        """A setting whose own event the record does not hold is already there when the
        record's latest change to that setting left it at this value. A value the newer
        record once held and has since moved away from does not count: that step goes on to
        be compared by time, like any setting both devices changed. Nor does the latest value
        count once an earlier step of the same sitting is going to change that setting
        (changed_here): the record will not hold that value any more when this step's turn
        comes, so the step is planned and applied in its order, and the sitting's last change
        stands."""
        key, value = payload.get("key"), _value_key(payload.get("value"))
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


def _wrote(step, event):
    """Whether `event`, of this record, was written by `step`: it has the step's origin, which
    is the origin of the set-aside event the step repeats. The step that opens the quiz in
    progress again repeats no event, so what it writes has an origin of its own; its events
    are the ones that name the sitting's quiz as the quiz they repeat ("replayed_quiz")."""
    if isinstance(step.get("origin"), str):
        return _origin(event) == step["origin"]
    return bool(step.get("quiz")) and _payload(event).get("replayed_quiz") == step["quiz"]


def _same_questions(mine: typed.PendingQuiz, source):
    """Whether the folder's quiz in progress (`mine`) holds the questions of `source` exactly:
    the same prompts, options, keys and marks, in the same order. The ids and the figures,
    which quiz new makes itself, are left out."""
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


def _quiz_payload(event) -> _QuizPayload:
    """The payload (_payload) of an event whose type is one of a quiz's (QUIZ_TYPES,
    "quiz_save"), to be read under its declaration in typed.py. A field that only a quiz's
    event has is read from what this returns. Where a quiz's id or "replayed_quiz" is
    looked for in events of every type, _payload is asked: an event that is not a quiz's
    has neither."""
    return cast(_QuizPayload, _payload(event))


def _requests_left(event):
    """The (id, kind) of every request on the list as this event's save left it, or None when
    the save did not change the list. store writes the list whole into the patch of every
    event that changed it; an event marked "full" holds the whole state, so one without the
    list left it empty."""
    patch = event.get("patch")
    patch = patch if isinstance(patch, dict) else {}
    if "requests" not in patch and not event.get("full"):
        return None
    listed = patch.get("requests")
    return set((item.get("id"), item.get("kind")) for item in (listed if isinstance(listed, list) else [])
               if isinstance(item, dict))


def _origin(event):
    """An event's origin (the id of the action it records, see store), or None when the line
    holds none that is text: such an event is never taken for another."""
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
    """A setting's value as JSON text, so that two values compare equal only when they are of
    the same kind as well (1, "1" and true are three different values)."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _saved_ids(event):
    """The question ids a quiz_save event says were saved ([] when it holds no such list)."""
    saved = _quiz_payload(event).get("saved")
    return [qid for qid in saved if isinstance(qid, str)] if isinstance(saved, list) else []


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


_CORRECTED_LINE = re.compile(r"\A\*Corrected \d{4}-\d{2}-\d{2}\.\*\s*")


def _page_text(text):
    """A lesson page as the tutor wrote it: without the header (_notes_body) and, on a corrected
    page, without the line under the header that gives the day of the correction
    (lessons.rewrite_notes writes it: "*Corrected 2026-12-21.*"). None when nothing is left."""
    body = _notes_body(text)
    if not body:
        return None
    return _CORRECTED_LINE.sub("", body, count=1).strip() or None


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


def _day_words(day, this_year):
    """A date in words: 'December 21', with the year when it is not `this_year`."""
    text = "%s %d" % (MONTHS[day.month - 1], day.day)
    if day.year != this_year:
        text += ", %d" % day.year
    return text


def _count(n, noun):
    """"1 file", "3 files"."""
    return "%d %s%s" % (n, noun, "" if n == 1 else "s")


def _join(parts, last="and"):
    """"a", "a and b", "a, b and c" (`last` is the word before the last part)."""
    parts = list(parts)
    if len(parts) <= 1:
        return "".join(parts)
    return "%s %s %s" % (", ".join(parts[:-1]), last, parts[-1])


def _gone_words(gone, which=False):
    """The questions a relabel left out because the record no longer holds a mistake there
    ({question id: why}, from _no_mistake), in words: "q1 has since been marked right, so its
    label was not needed", or with `which` "q1, which has since been marked right, ..."."""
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


def _setting_value(key, value):
    """Whether a value is of a kind `set` stores for that setting: a list of texts for the
    interests, and for any other nothing, text or a whole number (true and false are not
    numbers here)."""
    if key == "interests":
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return value is None or isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def _value_words(key, value):
    """A setting's value in words for the learner."""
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
