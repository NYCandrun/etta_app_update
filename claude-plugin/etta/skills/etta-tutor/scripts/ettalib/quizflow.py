"""The quiz protocol: one quiz at a time, graded only once it is complete.

    [plan ->] new -> (the learner answers) -> submit -> (the tutor verifies and judges) -> record

plan     for a sheet across several concepts (kinds "mixed" and "milestone"):
         the engine chooses the concepts and keeps the plan for `new` to check
new      validates the quiz the tutor wrote, draws its figures, seals its
         answer key in pending/quiz.json and returns only what the learner may see
save     keeps the answers given so far, unchecked, when the learner stops partway
submit   takes the learner's answers to the whole quiz and returns, for the
         tutor's eyes only, what the answer key says about them
record   merges in the tutor's judgments and then, in ONE save, updates each
         concept's mastery, review schedule and mistakes, awards XP and badges,
         and writes the quiz record and a readable report; the pending quiz is
         then deleted (listed under "removed")
status   the quiz in progress       discard  drop it without penalty
review   a recorded quiz again      amend    correct a recorded result, or relabel a mistake

Nothing is graded before `submit` and nothing reaches the learner's record
before `record`, so "no verdicts before the whole quiz is in" is built into
the order of the calls rather than left to good behavior.

WHAT THIS MODULE OWNS

The life of one quiz, from the tutor's questions to the learner's record, and every
later correction of it. It decides who may sit which quiz, what a result does to a
concept's row, what the reply tells the tutor and the learner, and what is kept on
disk. It leaves to others: the shape of a question (quizschema), the verdict on one
answer (grading, mathq), the numbers of mastery and of the review schedule (mastery,
sm2), XP and badges (gamify), and every read and write of a file (store).

WHAT IT MUST NEVER DO

- Change the learner's state other than through store.commit. `record` and `amend`
  save everything they change in one commit.
- Show the learner anything from the answer key, or any verdict, before `record`: the
  questions `new` and `status` return are the redacted ones ("public"), and the reply
  of `submit` is for the tutor alone.
- Read a verdict from the quiz in progress: `record` and `judging` check the answers
  again (_checked_now), because the checker may have been corrected since `submit`.
- Change a recorded quiz other than through `amend`, or take back XP or a badge.

WHAT A REVIEWER SHOULD HOLD IT TO

- A command checks its input before it writes the quiz in progress, the record or the
  state. `new`, `save` and `submit` also ask store.refuse_if_stale before they write the
  quiz in progress, so that a save that would be refused (E_BUSY) leaves no file behind.
- `record` writes the quiz's files, then commits, then deletes the quiz in progress. A
  failure on the way leaves the quiz in progress to be recorded again.
- `amend` commits, then writes the files. When the write fails, the same command sent
  again finds its event in the history and only writes the files (`owed`): nothing is
  graded or logged twice, and any other change is refused until that is done. The
  event is found by its quiz and its place in the quiz's log (quizlog.owed), whatever
  the dates, and a command that decides something else (another score, another label)
  is not taken for it.
- What the tutor sent is kept as it was sent, in the record's "log", and only quizlog
  writes or reads it. This module tells quizlog when a command has been applied
  (quizlog.begin in `record`, quizlog.add in `amend` and _relabel) and goes on writing
  "results", "amended" and "relabeled" as before.
- A placement stands while at least one passed test-out that granted it still stands
  (_stand_behind, _take_back_placements, _restore).
- `record` and `amend` fold a result into the state through one function,
  _grade_and_save. An amendment first puts the rows back as they stood before the quiz
  (from the record's "before"), so every grading starts from the same rows.
- Every mistake a quiz puts on a concept's row names that quiz and the question
  (_mistakes: "source"; store.merge_mistakes keeps the names when two entries become
  one). A correction takes off the row the answers that name its quiz, and a relabel
  moves the one answer that names its question (_without_the_quiz, _move_mistake).
  Neither works out from copies which mistakes are the quiz's.
- The order of the keys of a reply, and of the entries of a list in it, is part of
  what the command prints.

THE QUIZ RECORD

quizzes/YYYY-MM/<quiz id>.json, with the learner's readable report beside it under the
same name ending in .md. _save_files writes both, whole, in three places: `record`
(through _grade_and_save, or _record_placement for a placement check), `amend`
(through _grade_and_save) and _relabel. Outside this module, transfer.py writes the
records an import brings, and the sync modules copy record files as they are. The
file is JSON with sorted keys.

Its fields are declared in typed.py: QuizRecord, with a note on each field of what sets
it, and Question, Result, Score and LogEntry for what it holds. The tests hold those
classes to every record the engine writes. A QuizRecord is the whole record. While
`record` builds it, it is a typed.QuizBeingGraded, which may still lack its score, its
pass, its log and its review; _whole marks where it has them all. A helper that both
`record` and `amend` call takes either (typed.EitherQuiz). What a list of fields cannot say:

  "date"                  An amendment keeps it, and grades as of that day.
  "results"               Changed in place by _amend_results, _lower_result and _relabel.
  "score", "passed"       Set by _set_score, at `record` and again at each correction. On a
                          sheet "passed" holds the whole sheet against the passing score and
                          decides nothing: a topic's outcome is _passed_on, which every
                          account of the quiz asks (the row's `recent` entry, the reply
                          and its `say`, `quiz review` and the report, through _shares).
  "before", "after",      The concept's whole row before the quiz (`record`) and after it
  "quality"               (_grade_and_save), and the schedule's quality (_update_concept).
                          Each correction grades again from "before".
                          A correction writes three things in it: its "mistakes", which
                          become the row's mistakes without the quiz as they then stand
                          (_restore), so that "before" and "after" stay a pair; a
                          placement that was taken back since, which is taken off it too
                          (_restore); and, for a test-out that left the row untouched,
                          the whole row as it then stands (_restore_mistakes). A relabel
                          writes neither copy. On a sheet the same three are kept for each
                          planned concept under "per_concept" (_part picks the place).
  "seeded"                The concepts a passed test-out vouched for (_grade_and_save,
                          placement.mark). A list on every quiz that counted, empty on all
                          the others.
  "credited",             _take_back_placements removes these three, with "seeded" and
  "subject_credit",       "quality", when a correction turns the pass into a fail.
  "left_for_later"
  "tagged"                Written again at every grading (_keep_tagged_mistakes).
  "xp", "badges"          Each grading adds to them and none is removed.
  "review"                Made again at every write (_review).
  "log"                   Written and read by quizlog alone (its docstring gives the
                          rules). Every record has one; `amend` refuses a record whose log
                          is gone.

Who reads it:

  this module     _refuse_stale ("hash", "questions", "concept", "concepts", "title",
                  "kind", "date"); `review`; `amend` and _relabel (all of it);
                  _in_record, _log_dropped and _new_quiz_id (only that a record exists).
  quizlog.py      "log"; and, to check that the judgments of the first grading still
                  give its results and to compare two changes, "questions", "answers"
                  and "results".
  store.py        quiz_ids_on: "date".
  brief.py        "title", "concept", "kind", "date", "questions", "results", "score",
                  "passed".
  etta.py         the day's summary: "title", "kind", "score", "concept", and the
                  mastery in "before" (its own, or each one under "per_concept").
  replay.py       to sit a quiz again on another device's record: "questions",
                  "answers", "kind", "concept", "concepts", "title", "hash", "felt"
                  (_source). The judgments and the changes it sends again come from
                  quizlog.
  transfer.py     carries whole records in an export.

THE HISTORY EVENTS OF A RECORDED QUIZ

store.commit appends each event to the day's history file as one line: {"seq", "at",
"date", "type", "payload", "patch"}, where the patch is what the command changed in the
state. This module chooses the type and the payload. Inside a replay store.commit adds
"replayed_from" and "replayed_quiz" to the payload.

quiz_record, testout_failed (a test-out that was not passed) and quiz_amend carry the
payload _graded_payload builds, and quiz_relabel the payload _relabel builds. Their fields
are declared in typed.py (GradedPayload, RelabelPayload; QuizNewPayload, QuizSavePayload
and QuizSubmitPayload for the events before them; QuizDroppedPayload for the quiz_discard
or quiz_expired of a quiz that is not recorded). Two things to know when reading one: a
quiz_amend's "amended" names EVERY question amended on the quiz so far, not only those of
this correction, while a quiz_relabel's "relabeled" names the questions of this relabel only.

Both events of a change also carry the two fields quizlog.event_fields gives: "log_n",
the number of the log entry the event committed, and "changes", that entry's changes as
the tutor sent them.

Who reads the two events of a change:

  quizlog.py      logged_changes and owed find a change the history holds and the
                  record file does not show (the event's "type", "seq" and "at"; the
                  payload's "quiz_id", "log_n" and "changes"). same_command and
                  same_amendment compare the command sent again with the event;
                  event_ref and changes_of read an event's change for the replay.
  this module     _same_relabel compares a relabel sent again with its event;
                  _owed_first quotes the event in its refusal; _as_saved reads the
                  event's patch when the state before it cannot be rebuilt.
  store.py        state_before rebuilds, from the patches, the state as it stood before
                  an owed quiz_amend.
  replay.py       a quiz_amend or a quiz_relabel becomes `quiz amend` on the same quiz
                  in the newer record, with the changes quizlog reads from the event.
  syncjoin.py,    name or count events by their type, and read "quiz_id" and "concept"
  synccmds.py,    from the payload of any quiz event.
  replayaside.py

READING ORDER

`plan` and `new`, with _refuse_unless_allowed and _refuse_stale; the quiz in progress
(`status`, `discard`, _open, _expired); `save` and `submit` with _judging_lists;
`record` with _results and _set_score; _grade_and_save and what it calls
(_update_concept, _credit, _award_xp); the reply (_reply, _outcome, _say); what the
learner sees (`review`, _report, _save_files); and last `amend`, with _concepts_to_amend,
_amend_results, _restore, _take_back_placements and _relabel.
"""

import copy
import json
import math
import re
from typing import Dict, List, Optional, Tuple, Union, cast

from . import chart, clock, curriculum
from . import constants as C
from . import gamify, grading, mastery, placement, projects, quizlog, quizschema, requestlist, session, shape, sm2
from . import store, typed
from .errors import EttaError

FELT = (None, "ok", "hard")
AMEND_BASES = {"key_error": "the answer key was wrong",
               "equivalent_answer": "the answer was equivalent to the key",
               "regrade": "regraded",
               "repeat": "it repeated an earlier question, so it is left out",
               "invalid": "the question or its answer key was wrong, so it is left out",
               "not_transfer": "it did not really use the idea in a new setting, so it counts as an "
                               "ordinary question",
               "relabel": "the mistake was relabeled"}
# Bases that raise no result, so the "only raise" rule does not apply to them: a right answer
# left out of the count (one basis for each reason in grading.SET_ASIDE, under the reason's
# name), and a question's transfer label corrected (which can move mastery either way). And
# the basis that changes a mistake's label and nothing else.
LOWERING_BASES = tuple(grading.SET_ASIDE) + ("not_transfer",)
RELABEL = "relabel"
# The report's line in place of the explanation of a question credited for a wrong key, and
# of one left out because its key (or the question itself) was wrong.
KEY_WAS_WRONG_LINE = ("**Answer key:** the key for this question was wrong or unclear, so its explanation "
                      "is left out; your answer was counted as right.")
INVALID_LINE = ("**Answer key:** this question or its answer key was wrong, so its explanation is left out; "
                "the question counts neither for nor against you.")
SEE_RUBRIC = "(see rubric)"
# The keys a judgment of `quiz record` may hold (grading.apply_judgment reads these and no
# others), and what was most likely meant by a name that is not one of them.
JUDGMENT_KEYS = ("score", "verdict", "override", "basis", "feedback", "error_pattern", "note",
                 "set_aside", "not_transfer")
JUDGMENT_KEY_MEANT = {"pattern": "error_pattern", "misconception": "error_pattern", "notes": "note"}
# The keys a change of `quiz amend` may hold: a correction (_amend_results reads these and no
# others) and a relabel (_relabel), and what a name that is not one of them most likely meant.
CORRECTION_KEYS = ("basis", "verdict", "score", "feedback")
RELABEL_KEYS = ("basis", "error_pattern", "note", "reason")
CHANGE_KEY_MEANT = dict(JUDGMENT_KEY_MEANT, override="verdict")
ELLIPSIS = "\u2026"
QUIZ_IDS_KEPT = C.QUIZ_IDS_KEPT
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
DATE_WITH_YEAR_AFTER_DAYS = 300   # a date further off than this also names its year
WORD_NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

# Quizzes that are not about one concept: the kind stands in for the concept
# in the quiz id, and the title names the quiz.
TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}
SHEET_KINDS = ("mixed", "milestone")             # one sheet across several planned concepts
QUIZ_XP_KINDS = ("standard", "review", "retry", "testout")   # QUIZ_XP, once per concept
REVIEW_XP_KINDS = ("review", "mixed", "check")   # review XP when passed, once per concept per day
UNLOCKED_SAID_MAX = 5        # names `say` lists; the reply's lists are complete
CAPSTONE_TESTOUT_MODULE_SHARE = C.CAPSTONE_TESTOUT_MODULE_SHARE

# What a quiz changes on a concept's row besides its mistakes. `amend` puts
# these back as they stood before the quiz and grades it again. A field that
# _update_concept writes and neither list names would keep the first grading's value
# through a correction: tests/test_hardening.py reads the source and fails for one
# (ACorrectionAccountsForWhatAQuizWrites, which also lists `last_quiz` and the mistakes,
# handled by rules of their own).
# Both lists are read from the one table of a row's fields (shape.ROW), by its marks.
SCHEDULE_FIELDS = shape.row_fields(shape.SCHEDULE)
# Kept by the quiz flow since part 2 ("retries" since the final release, and
# "recent_at_day_start" since the weekly new-topic rule reads the start of the day); a
# record made before then lacks them.
# "quiz_ids" (the newest quizzes on the concept, for the fresh-questions check) since the
# teaching fixes. "checked_on" (the day of the concept's check, for the one-check-a-day
# rule) since the audit fixes.
TRACKING_FIELDS = shape.row_fields(shape.TRACKING)

INSTRUCTIONS = ("Do not reveal anything yet. Re-derive each to_verify item yourself; if the key is "
                "wrong or the learner's answer is equivalent, override it. Score each to_judge item. "
                "Diagnose the misconception behind every wrong answer. Then call quiz record.")
# What a sheet's report says where another quiz's says "Pass" or "Not a pass yet".
SHEET_HAS_NO_PASS = {"mixed": "A mixed review has no pass of its own: each topic is judged on its own questions.",
                     "milestone": "A milestone review has no passing score."}
# On a to_verify item whose multiple-choice answer named no option (grading.names_no_option).
NO_OPTION_NOTE = ("This answer names no option, so the key marked it wrong as typed. Decide which option the "
                  "learner meant; if it is the right one, override with basis equivalent_answer.")
# On a to_judge item whose answer only writes back the prompt's own expression
# (grading.restates_prompt): the first when it equals the key in value, the second when the
# checker could not tell.
RESTATES_NOTE = ("This answer equals the key in value, but it only writes back an expression the prompt shows. "
                 "It is correct only if the question did not ask for that expression to be worked out.")
REPEATS_NOTE = ("This answer repeats an expression the prompt shows, and the checker could not tell whether it "
                "equals the key.")
RESUME_HINT = ("The learner's answers are in. `quiz submit` with no file returns the judging "
               "lists again; then call quiz record.")
# What `quiz record` adds to its reply when the result is saved and the copy in progress stayed.
LEFTOVER_WARNING = ("The quiz is recorded, but its copy in progress was not removed (%s). Nothing needs "
                    "recording again: when the folder allows it, clear the copy with quiz discard.")
# What the record reply says of wrong answers that were given neither a pattern nor a note.
UNDIAGNOSED_HINT = ("These wrong answers have no error_pattern and no note, so later briefs will show the "
                    "mistake without its cause. Add each cause with quiz amend, basis relabel, with an "
                    "error_pattern and a reason.")
# What `quiz status` says of a quiz that expired with saved answers.
EXPIRED_HINT = ("This quiz was left too long and has expired: the answers saved for it were never graded and "
                "do not count. Tell the learner; a fresh quiz (quiz new) replaces it.")
# What `quiz status` says in its place for a copy left over from a quiz that is already recorded.
LEFTOVER_HINT = ("This quiz is already in the learner's record: what is left here is a stray copy of it. "
                 "Do not judge it again. Run quiz discard to clear the copy (the recorded result and its "
                 "figures stay); quiz review %s shows the result.")


# --- plan (mixed and milestone sheets) ---------------------------------------------------

def plan(home, state, cur, kind, now):
    """Choose the concepts of a mixed or milestone sheet and keep the plan for `new`.

    Returns {"kind", "title", "date", "concepts": [{"id", "title", "objectives",
    "error_patterns", "mistakes"}], "questions": {"per_concept", "per_concept_range",
    "total", "min", "max"}, "dirty", "removed"}.
    """
    if kind not in SHEET_KINDS:
        raise EttaError("E_BAD_KIND", "Only %s sheets are planned, not %s."
                        % (" and ".join(SHEET_KINDS), _as_sent(kind)),
                        "quiz plan --kind mixed, or quiz plan --kind milestone.")
    today = clock.today(state.get("settings"), now)
    old = _live_or_expired(home, now)
    if kind == "mixed":
        chosen = _mixed_concepts(state, cur, today)
    else:
        chosen = _milestone_concepts(state, cur, today)

    dirty, removed = [], []
    if old is not None:
        saved = _log_dropped(home, state, old, "quiz_expired", now)
        dirty, removed = saved["dirty"], saved["removed"]
    earlier = _held_plan(home)
    stored = {"quiz_id": None, "plan": {"kind": kind, "date": today.isoformat(),
                                        "concepts": chosen, "made_at": clock.iso(now)}}
    dirty.append(store.write_pending(home, stored))
    out = {"kind": kind, "title": TITLES[kind], "date": today.isoformat(),
           "concepts": [_planned_concept(state, cur, cid) for cid in chosen],
           "questions": _sheet_size(kind, len(chosen)),
           "dirty": _unique(dirty), "removed": removed}
    if earlier is not None and earlier != stored["plan"]:
        out["plan_replaced"] = _plan_summary(earlier)
    if old is not None and _expired_notice(old):
        out["warnings"] = [_expired_notice(old)]
    if old is not None and old.get("damaged"):
        out["warnings"] = [DAMAGED_WARNING]
    return out


def _held_plan(home):
    """The sheet plan `quiz plan` stored and no quiz has used yet, or None."""
    raw = store.read_pending(home) or {}
    kept = raw.get("plan") if not raw.get("sealed") else None
    if isinstance(kept, dict) and kept.get("kind") in SHEET_KINDS and kept.get("concepts"):
        return kept
    return None


def _plan_summary(kept):
    """A stored plan as a reply shows it: its kind, day and concepts."""
    return {"kind": kept["kind"], "date": kept.get("date"), "concepts": list(kept["concepts"])}


def _mixed_concepts(state, cur, today):
    """Today's plain reviews as the plan priced them: the sheet replaces them.

    The plan read here is the one for the daily goal. The tutor may have offered the sheet
    from a plan with another time budget (`session --minutes` or `--domain`), which can hold
    plain reviews this one leaves out. So when this plan offers no sheet, the sheet is made
    of the plain reviews due today in plan order (session.plain_due): every sheet any plan
    for today can offer is a leading part of that list, so an offered sheet is never refused.
    """
    built = session.build(state, cur, today)
    option = built.get("mixed_option")
    if option and len(option.get("concepts") or []) >= C.MIXED_MIN_DUE:
        return list(option["concepts"])[:C.MIXED_MAX_CONCEPTS]
    due = session.plain_due(state, cur, today)
    if len(due) >= C.MIXED_MIN_DUE:
        return due[:C.MIXED_MAX_CONCEPTS]
    raise EttaError("E_NOT_ENOUGH_DUE",
                    "A mixed review needs at least %d plain reviews due today; %s. A review that "
                    "follows a quiz under the passing score, or a concept to teach again, does "
                    "not go on the sheet."
                    % (C.MIXED_MIN_DUE, "1 is due" if len(due) == 1 else "%d are due" % len(due)),
                    "Take today's reviews one at a time: quiz new CONCEPT --kind review.")


def _milestone_concepts(state, cur, today):
    """At most MILESTONE_MAX_CONCEPTS completed concepts: the longest unseen one of every
    subject touched, then the longest unseen overall; in course order."""
    info = session.milestone(state, cur, today)
    if not info["due"]:
        if info["completed"] < info["needed"]:
            why = ("it needs %d completed concepts and there are %d so far"
                   % (info["needed"], info["completed"]))
        else:
            why = "the last one was on %s; the next is due on %s" % (info["last"], info["next_on"])
        raise EttaError("E_MILESTONE_NOT_DUE", "The milestone review is not due: %s." % why,
                        "Continue with today's plan; `session` shows the milestone when it is due.")
    attempted = [cid for cid in (state.get("concepts") or {})
                 if cur.has(cid) and store.row(state, cid)["attempts"] > 0]
    found = session.statuses(state, cur, today, ids=attempted)
    pool = [cid for cid in attempted if found[cid]["status"] == "completed"]
    pool.sort(key=lambda cid: (store.row(state, cid)["last_attempt"] or "", cur.position(cid)))
    chosen, subjects = [], set()
    for cid in pool:
        if cur.domain(cid) not in subjects:
            subjects.add(cur.domain(cid))
            chosen.append(cid)
    chosen = chosen[:C.MILESTONE_MAX_CONCEPTS]
    for cid in pool:
        if len(chosen) >= C.MILESTONE_MAX_CONCEPTS:
            break
        if cid not in chosen:
            chosen.append(cid)
    return sorted(chosen, key=cur.position)


def _planned_concept(state, cur, cid):
    """What the tutor needs to write a sheet's questions on one concept: its title,
    objectives and error patterns, and the first of the learner's kept mistakes on it."""
    concept = cur.concept(cid)
    # Shown without the names of the quiz answers it counts ("source", "also":
    # store.mistake_sources). Those are for a correction to find the mistake by.
    mistakes = [{name: value for name, value in mistake.items() if name not in ("source", "also")}
                for mistake in store.row(state, cid)["mistakes"][:1]]
    return {"id": cid, "title": concept["title"], "objectives": concept["learning_objectives"],
            "error_patterns": concept["error_patterns"], "mistakes": mistakes}


def _sheet_size(kind, n_concepts):
    """How many questions a sheet on `n_concepts` concepts asks, each and in all."""
    fewest, most = quizschema.per_concept_range(kind)
    target = quizschema.PER_CONCEPT_TARGET[kind]
    _target, minimum, maximum = C.QUIZ_KINDS[kind]
    return {"per_concept": target, "per_concept_range": [fewest, most],
            "total": min(maximum, max(minimum, n_concepts * target)),
            "min": max(minimum, n_concepts * fewest), "max": min(maximum, n_concepts * most)}


def _stored_plan(home, kind, today):
    """The concepts `plan` chose for today's sheet of this kind."""
    raw = store.read_pending(home) or {}
    kept = raw.get("plan") if not raw.get("sealed") else None
    if (not isinstance(kept, dict) or kept.get("kind") != kind
            or kept.get("date") != today.isoformat() or not kept.get("concepts")):
        raise EttaError("E_NO_PLAN", "There is no %s plan for today." % kind,
                        "Run quiz plan --kind %s, write the sheet for the concepts it names, "
                        "then call quiz new --kind %s again." % (kind, kind))
    return list(kept["concepts"])


# --- new -------------------------------------------------------------------------------

def new(home, state, cur, concept, kind, raw, now, accept_warnings=True):
    """Start a quiz: check the tutor's questions, draw their figures, seal the key,
    return the learner's view.

    `concept` is a concept id (None for kinds placement, mixed and milestone);
    `raw` is the parsed quiz file. With `accept_warnings` false, a quiz whose questions draw
    a warning is not sealed (E_QUIZ_WARNINGS): the command line asks for that unless it is
    given --accept-warnings, so that the tutor reads a warning while the file can still be
    corrected. A replay, which calls this with the default, seals what was sealed.

    In order: refuse a quiz already in progress; check who may sit this kind and validate
    the questions (one branch for each family of kinds); refuse questions seen before;
    hold back on a warning; draw the figures; drop an expired quiz this one replaces; seal
    and store the quiz; commit.
    """
    if kind not in C.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", "Unknown quiz kind %s." % _as_sent(kind),
                        "Use one of: %s." % ", ".join(C.QUIZ_KINDS))
    today = clock.today(state.get("settings"), now)
    old = _live_or_expired(home, now)
    # A quiz being replayed was already sat and recorded, perhaps by an engine that did not yet
    # refuse the same question twice in one quiz: there the repeat is a warning.
    fresh = not store.replaying()

    planned = None
    if kind == "placement":
        placement.refuse_if_placed(state)
        concept, title = None, TITLES[kind]
        probes = [probe["id"] for probe in placement.probes(cur)]
        questions, warnings = quizschema.validate(raw, kind, probes, _phase_lookup(cur, None),
                                                  repeats_refused=fresh)
    elif kind in SHEET_KINDS:
        if concept:
            raise EttaError("E_USAGE", "A %s sheet covers the concepts quiz plan chose, not one concept."
                            % kind, "Leave the concept out: quiz new --kind %s --file QUIZ.json." % kind)
        title = TITLES[kind]
        planned = _stored_plan(home, kind, today)
        questions, warnings = quizschema.validate(raw, kind, planned, _phase_lookup(cur, None),
                                                  repeats_refused=fresh)
    else:
        title = _refuse_unless_allowed(state, cur, concept, kind, today)
        questions, warnings = quizschema.validate(raw, kind, None, _phase_lookup(cur, concept),
                                                  tagged=_taggable(state, cur, concept, kind),
                                                  repeats_refused=fresh)
        if kind == "testout" and cur.kind(concept) == "capstone":
            warnings.extend(_capstone_testout_warnings(cur, concept, questions))
    digest = quizschema.content_hash(questions)
    unread = _refuse_stale(home, state, planned or ([concept] if concept else []), digest, title,
                           questions, today)
    if unread and fresh:
        warnings.append(_unread_warning(unread))
    if warnings and not accept_warnings:
        # Nothing has been written yet, and the caller keeps the quiz file.
        raise EttaError("E_QUIZ_WARNINGS",
                        "The quiz was not sealed. It draws %d warning(s):\n%s"
                        % (len(warnings), "\n".join("- " + text for text in warnings)),
                        "Correct the quiz file for each warning that applies and call quiz new again. "
                        "If none applies, call quiz new again with --accept-warnings.")

    local = clock.local_now(state.get("settings"), now)
    quiz_id = _new_quiz_id(home, local, concept or kind)
    # A command whose save would be refused (E_BUSY) stops before it writes any file.
    store.refuse_if_stale(home, state)
    # Drawn first: a figure that cannot be drawn stops here, before anything is saved.
    dirty = _draw_figures(home, questions, quiz_id)
    removed = []
    if old is not None:
        # Left unfinished for more than PENDING_QUIZ_TTL_HOURS: dropped without penalty.
        saved = _log_dropped(home, state, old, "quiz_expired", now)
        dirty += saved["dirty"]
        removed += saved["removed"]
        if old.get("damaged"):
            warnings.append(DAMAGED_WARNING)
        if _expired_notice(old):
            warnings.append(_expired_notice(old))
    public = quizschema.redact(questions)
    pending = {
        "quiz_id": quiz_id, "kind": kind, "concept": concept, "title": title,
        "created_at": clock.iso(now), "date": today.isoformat(),
        "public": public, "sealed": store.seal(questions), "hash": digest,
        "answers": None, "objective": None,
    }
    if planned:
        pending["concepts"] = planned
    # A plan this quiz does not use is replaced, and the reply says so (SPEC-2 3.4: the
    # plan is the engine's choice for today, so quiz plan can make it again).
    unused = None if planned else _held_plan(home)
    if unused is not None:
        warnings.append("this replaced today's stored %s plan (%s); run quiz plan --kind %s again "
                        "before writing that sheet" % (unused["kind"], ", ".join(unused["concepts"]),
                                                       unused["kind"]))
    dirty.append(store.write_pending(home, pending))
    payload = {"quiz_id": quiz_id, "kind": kind, "concept": concept, "n": len(questions)}
    if planned:
        payload["concepts"] = planned
    saved = store.commit(home, state, "quiz_new", payload, now)
    out = {"quiz_id": quiz_id, "kind": kind, "concept": _concept_ref(pending), "title": title,
           "n": len(questions), "questions": public, "warnings": warnings,
           "say": how_to_answer(set(q["type"] for q in questions),
                                (state.get("settings") or {}).get("quiz_style")),
           "dirty": _unique(dirty + saved["dirty"]), "removed": _unique(removed + saved["removed"])}
    if planned:
        out["concepts"] = planned
    if unused is not None:
        out["plan_replaced"] = _plan_summary(unused)
    return out


def _capstone_testout_warnings(cur, capstone, questions: List[typed.Question]):
    """Warnings for a test-out on a subject's capstone, whose pass places the whole subject:
    fewer than the kind's full number of questions, then what _coverage_warnings finds."""
    warnings = []
    most = C.QUIZ_KINDS["testout"][2]
    if len(questions) < most:
        warnings.append("a pass on a subject's capstone places the whole subject, so ask the "
                        "test-out's full %d questions, sampling every module" % most)
    warnings.extend(_coverage_warnings(cur, capstone, questions))
    return warnings


# How a learner answers each type of question; `how_to_answer` lists those in the quiz.
ANSWER_FORMS = (("multiple_choice", "the letter for a multiple-choice question"),
                ("fill_in_blank", "a number for a fill-in"),
                ("free_response", "your work for a written answer"))


def how_to_answer(types, quiz_style=None):
    """What the learner is told about answering, built from the question types and the
    quiz_style setting only: never from a prompt, an option or the key, so it cannot give
    an answer away, and with no counts or example values."""
    forms = ", ".join(text for qtype, text in ANSWER_FORMS if qtype in types)
    if quiz_style == "one":
        start = "Answer one question per reply, in order"
    else:
        start = "Answer all of them in one reply, numbered to match the questions"
    return ("%s: %s. Work on paper is welcome, and a photo of it is fine. You may leave a question "
            "blank, but a blank counts as wrong." % (start, forms))


def _coverage_warnings(cur, capstone, questions: List[typed.Question]):
    """Warnings, never a refusal, for a test-out on a subject's capstone that cannot be seen
    to be a fair test of the subject: questions that name no concept (a miss on one is kept
    nowhere, and the spread cannot be checked), or named concepts that sit in fewer than
    CAPSTONE_TESTOUT_MODULE_SHARE of the modules the questions could reach. A subject may
    have more modules than questions, and a question that combines modules names one
    concept, so a full spread is never demanded."""
    warnings = []
    domain = cur.domain(capstone)
    untagged = [q["id"] for q in questions if not q.get("concept_id")]
    if untagged:
        warnings.append('%s %s no "concept_id": give each test-out question the concept it tests, so that '
                        "a miss is kept as a mistake on that concept and the spread across the subject "
                        "can be checked" % (_names(untagged), "names" if len(untagged) == 1 else "name"))
    left = set(placement.subject_left_out(cur, capstone)["ids"])
    # The modules a question can be about: not one that holds only the capstone, or only
    # concepts a pass does not credit (the brief's plan.modules lists the same ones).
    modules = []
    for cid in cur.domain_concepts(domain):
        module = cur.meta(cid)["module"]
        if cur.kind(cid) != "capstone" and cid not in left and module not in modules:
            modules.append(module)
    covered = []
    for q in questions:
        cid = q.get("concept_id")
        if cid and cur.has(cid) and cur.domain(cid) == domain and cur.meta(cid)["module"] not in covered:
            covered.append(cur.meta(cid)["module"])
    tagged = len(questions) - len(untagged)
    within_reach = min(len(modules), tagged)
    if tagged and len(covered) < within_reach * CAPSTONE_TESTOUT_MODULE_SHARE:
        warnings.append("the questions that name a concept sit in %d of the subject's %d modules: a pass "
                        "places the whole subject, so spread the questions across more of its modules"
                        % (len(covered), len(modules)))
    return warnings


def _taggable(state, cur, concept, kind):
    """For a test-out on a subject's capstone, the concepts its questions may name with
    "concept_id" (a concept of the subject, or one a pass would place); else None."""
    if kind != "testout" or not concept or cur.kind(concept) != "capstone":
        return None
    return set(cur.domain_concepts(cur.domain(concept))) | set(placement.subject_credit_ids(state, cur, concept))


def _refuse_unless_allowed(state, cur, concept, kind, today):
    """Raise unless this learner may sit this kind of quiz on the concept. Returns its title."""
    if not concept:
        raise EttaError("E_NO_CONCEPT", "A %s quiz needs a concept." % kind,
                        "Name the concept: quiz new CONCEPT --kind %s --file QUIZ.json." % kind)
    title = cur.meta(concept)["title"]
    row = store.row(state, concept)
    attempts = row["attempts"]
    if kind == "testout":
        if attempts > 0:
            raise EttaError("E_ALREADY_ATTEMPTED",
                            "%s has already been quizzed, so there is nothing to test out of." % title,
                            "Use --kind standard (or review).")
        # One rule with the plan and with what the reply to a test-out promises
        # (session.testout_waits): a day at the least, and longer after each test-out that
        # was not passed, so a subject cannot be guessed at daily.
        opens = session.testout_waits(state, cur, concept, today)
        if opens:
            fix = "Learn it with a lesson, or test out %s with fresh questions." % _when(opens, today)
            if session.counted_today(row, session.TESTOUT_KIND, today) >= C.TESTOUTS_PER_DAY:
                raise EttaError("E_TESTOUT_LIMIT",
                                "%s was already tested out of today (%d a day)." % (title, C.TESTOUTS_PER_DAY),
                                fix)
            waits = [str(days) for days in C.TESTOUT_WAIT_DAYS]
            raise EttaError("E_TESTOUT_LIMIT",
                            "%s was last tested out of on %s without a pass, and its next test-out opens %s "
                            "(the wait grows with each one: %s day, then %s)."
                            % (title, row["testouts"]["date"], _when(opens, today), waits[0],
                               ", then ".join(waits[1:])), fix)
        outside = session.testout_outside(state, cur, concept, today)
        if outside:
            first = outside[0]
            capstone = cur.capstone(first)
            names = [_subject_name(cur, domain) for domain in outside]
            raise EttaError("E_TESTOUT_TOO_FAR",
                            "A test-out on %s would vouch for %s, which the learner does not hold yet; a "
                            "test-out credits only its own subject." % (title, _names(names)),
                            ("Place %s first with its capstone's test-out (quiz new %s --kind testout), "
                             "or teach what comes next in the plan; a preview of %s is not recorded."
                             % (names[0], capstone, title)) if capstone else
                            "Teach what comes next in the plan; a preview of %s is not recorded." % title)
        return title
    if kind == "check":
        if attempts > 0 or not row["seeded"]:
            why = "has already been quizzed" if attempts > 0 else "was not placed as known"
            raise EttaError("E_NOT_PLACED", "%s %s, so there is no placement to check." % (title, why),
                            "Use --kind review." if attempts > 0 else "Use --kind standard.")
        return title
    info = session.status(state, cur, concept, today)
    # A lock keeps a learner from STARTING a concept; one already quizzed is never locked.
    if info["status"] == "locked" and attempts == 0:
        needs = ", ".join(cur.meta(pid)["title"] for pid in info["blocked_by"])
        raise EttaError("E_LOCKED",
                        "%s is locked: the learner does not yet hold %s." % (title, needs),
                        "Teach or review the prerequisite first"
                        + session.testout_offer(state, cur, concept, today))
    if kind in ("review", "retry") and attempts == 0:
        raise EttaError("E_NOT_ATTEMPTED",
                        "A %s quiz follows an earlier quiz, and %s has none yet." % (kind, title),
                        "Use --kind standard.")
    # There is no daily limit on quizzes (the owner's decision): a learner who wants to
    # keep going may. The record stays honest without one: every quiz needs fresh
    # questions (_refuse_stale), and a second quiz on the same day never pushes the
    # review out (sm2.update_etta2). After two misses in a row on one day, the brief
    # advises a different angle, a break or another topic, and leaves the choice to the
    # learner. Test-outs keep their daily limit above: a guessed pass would credit whole
    # stretches of the curriculum.
    return title


def _refuse_stale(home, state, concepts, digest, title, questions=(), today=None):
    """Questions the learner has already seen answered are refused, the whole set or any one
    of them: the review of the earlier quiz showed the learner its answers.

    Earlier means, for each of these concepts: the recorded quizzes in its `quiz_ids` (the
    last QUIZ_IDS_KEPT that touched it: standard, review, retry, check and test-out quizzes,
    and mixed and milestone shares), its last test-out, the test-outs too short to count
    that its row keeps (`short_testouts`), and, since there is no daily limit on quizzes,
    every quiz on it recorded on the learner's local `today`. A row saved
    before `quiz_ids` was kept is read from its last quiz and last test-out, as before.
    A quiz filed under another concept, or under none, is earlier for a concept too in
    the questions it asked about it (their "concept_id"): the placement check's question
    on a probed concept, and a capstone test-out's tagged question taken today
    (_earlier_quizzes). That is not asked of a sitting being put back from another
    device, which may have been recorded before it was refused.

    A question is refused when it matches an earlier one word for word
    (quizschema.question_fingerprints), or when only its wording changed: the same numbers
    or options and the same answer (quizschema.loose_fingerprints). The message names the
    earlier quiz by its own title and date.

    Returns the ids of the quizzes a row names whose record is not in the folder (a working
    copy that holds only some of them): the new questions were not compared with those."""
    wanted = set(concepts)
    ids = _row_quiz_ids(state, concepts)
    if today is not None and wanted:
        ids.extend((quiz_id, False) for quiz_id in store.quiz_ids_on(home, today))
    by_question = not store.replaying()
    if by_question and wanted:
        ids.extend((quiz_id, False) for quiz_id in _placement_quiz_ids(home, state))
    exact, loose, unread = {}, {}, []
    for old in _earlier_quizzes(home, ids, wanted, unread, by_question):
        source = curriculum.the(_quiz_name(old))
        if old.get("hash") is not None and old.get("hash") == digest:
            raise EttaError("E_STALE_QUIZ",
                            "These are the same questions as %s." % source,
                            "Write fresh questions: the review of that quiz showed the learner those answers.")
        earlier = [q for q in old.get("questions") or [] if isinstance(q, dict)]
        for mark in quizschema.question_fingerprints(earlier):
            exact.setdefault(mark, source)
        for mark in quizschema.loose_fingerprints(earlier):
            if mark:
                loose.setdefault(mark, source)
    if not exact and not loose:
        return unread
    found = []
    for q, mark, near in zip(questions, quizschema.question_fingerprints(questions),
                             quizschema.loose_fingerprints(questions)):
        if mark in exact:
            found.append("%s repeats a question word for word from %s." % (q["id"], exact[mark]))
        elif near and near in loose:
            # What matched, not what the author did: another problem with the same numbers
            # and the same answer is matched as well as a reworded copy.
            found.append("%s has the same numbers or options and the same answer as a question from %s: "
                         "change the numbers; a new setting alone is not enough." % (q["id"], loose[near]))
    if found:
        raise EttaError("E_STALE_QUIZ", " ".join(found),
                        "Write fresh questions in their place, with new numbers: the review of that quiz "
                        "showed the learner those answers.")
    return unread


def _unread_warning(quiz_ids):
    """What `quiz new` says when records the fresh-questions check should read are not in
    the folder: the check was incomplete, which a tutor on a working copy can put right."""
    paths = []
    for quiz_id in quiz_ids:
        try:
            paths.append(store.quiz_record_path(quiz_id))
        except EttaError:
            paths.append(str(quiz_id))
    return ("the fresh-questions check could not read %d earlier quiz record%s (%s), so these questions were "
            "not compared with %s: on a working copy, copy %s in from the learner's folder and call quiz "
            "new again" % (len(paths), "" if len(paths) == 1 else "s", ", ".join(paths),
                           "it" if len(paths) == 1 else "them",
                           "that file" if len(paths) == 1 else "those files"))


def _row_quiz_ids(state, concepts):
    """The quizzes these concepts' rows remember, as (quiz id, True) pairs: each row's
    `quiz_ids` (or, on a row from before that list was kept, its last quiz), then its last
    test-out, then the test-outs too short to count that it keeps (`short_testouts`, which
    a row has only once such a test-out was sat: _note_testout_sat). True says the quiz is
    known to be about the concept. An id may be listed twice, and may be None."""
    ids = []
    for cid in concepts:
        row = store.row(state, cid)
        kept = row.get("quiz_ids")
        recorded = list(kept) if isinstance(kept, list) else [row.get("last_quiz")]
        short = row.get("short_testouts")
        recorded += [row.get("last_testout")] + (list(short) if isinstance(short, list) else [])
        ids.extend((quiz_id, True) for quiz_id in recorded)
    return ids


def _earlier_quizzes(home, ids, wanted, unread, by_question=False):
    """The record of each quiz in `ids` that a new quiz is compared with, once each, read
    one at a time as the caller asks for the next. `ids` holds (quiz id, known) pairs: a
    quiz not known to be about one of the `wanted` concepts (one of today's, or the
    placement check) is read to find out, and left out when it is not.

    With `by_question`, a quiz about other concepts, or about none, that asked questions
    about a wanted concept (their "concept_id") is given too, cut down to those questions
    and without its hash: only they were this concept's, so only they are compared.

    Also left out: an id that is not one, and a quiz whose record is lost (there is nothing
    to compare with); the id of a lost record that a row names is added to `unread`."""
    seen = set()
    for quiz_id, known in ids:
        if not isinstance(quiz_id, str) or not quiz_id or quiz_id in seen:
            continue
        old = _recorded(home, quiz_id)
        if not known and not (wanted & ({old.get("concept")} | set(old.get("concepts") or []))):
            asked = [q for q in old.get("questions") or []
                     if isinstance(q, dict) and q.get("concept_id") in wanted] if by_question else []
            if not asked:
                continue        # another concept's quiz
            old = dict(old, questions=asked, hash=None)
        seen.add(quiz_id)
        if old:
            yield old
        elif known:
            unread.append(quiz_id)


def _placement_quiz_ids(home, state):
    """The ids of the learner's placement check, when one was taken (not skipped): the
    quizzes recorded on the placement's day whose id names a placement check. Its
    questions are filed under no concept, so no row remembers it."""
    placed = (state.get("onboarding") or {}).get("placement")
    if not isinstance(placed, dict) or not placed.get("total"):
        return []
    day = clock.parse_date(placed.get("date"))
    if day is None:
        return []
    return [quiz_id for quiz_id in store.quiz_ids_on(home, day) if "-placement" in quiz_id]


def _quiz_name(record: Union[typed.QuizRecord, typed.PartialRecord]):
    """A recorded quiz as a message names it: "Distance and Midpoint quiz of 2027-01-05",
    "Distance and Midpoint test-out of ...", "Mixed review of ...". The record may be one
    that _earlier_quizzes cut down to some of its questions."""
    title = record.get("title") or "earlier"
    kind = record.get("kind")
    if kind == "testout":
        title += " test-out"
    elif kind not in SHEET_KINDS and kind != "placement":
        title += " quiz"
    return "%s of %s" % (title, record.get("date") or "an earlier day")


def _phase_lookup(cur, concept):
    """phase_of(concept_id) for quizschema's warnings; a question without a concept_id
    belongs to the quiz's own concept."""
    phases = {entry["domain"]: entry.get("phase") for entry in cur.domains()}

    def phase_of(cid):
        cid = cid or concept
        return phases.get(cur.domain(cid)) if cur.has(cid) else None
    return phase_of


def _draw_figures(home, questions: List[typed.Question], quiz_id):
    """Draw each question's chart to charts/<quiz_id>-<qid>.svg; the question gains
    "figure": {"path", "table"}. Returns the files written."""
    written = []
    for q in questions:
        if q.get("chart") is not None:
            q["figure"] = chart.figure(home, q["chart"], "%s-%s" % (quiz_id, q["id"]))
            written.append(q["figure"]["path"])
    return written


def _new_quiz_id(home, local, name):
    """q-YYYYMMDD-HHMMSS-<name> in the learner's local time, never the id of a recorded quiz."""
    base = "q-%s-%s" % (local.strftime("%Y%m%d-%H%M%S"), name)
    quiz_id, n = base, 1
    while _recorded(home, quiz_id):
        n += 1
        quiz_id = "%s-%d" % (base, n)
    return quiz_id


def _recorded(home, quiz_id):
    """The stored record of a quiz, or {} when there is none."""
    try:
        return store.load_quiz_record(home, quiz_id)
    except EttaError:
        return {}


# --- the pending quiz ------------------------------------------------------------------

def status(home, state, now):
    """The quiz in progress, in the learner-safe form: no key, no verdicts."""
    if _damaged(home):
        return dict(DAMAGED)
    pending = _pending(home)
    if pending is None:
        kept = _held_plan(home)
        if kept is None:
            return {"pending": False}
        # A planned sheet not yet written: nothing to answer, but it is what the next
        # `quiz new --kind KIND` will be checked against, so it is reported, not hidden.
        today = clock.today(state.get("settings"), now).isoformat()
        out = {"pending": True, "phase": "planned", "quiz_id": None, "kind": kept["kind"],
               "plan": _plan_summary(kept)}
        if kept.get("date") == today:
            out["next_step"] = ("Write the sheet for these concepts, then quiz new --kind %s --file QUIZ.json. "
                                "Any other quiz new replaces this plan." % kept["kind"])
        else:
            out["stale"] = True
            out["next_step"] = "This plan was for another day: run quiz plan --kind %s again." % kept["kind"]
        return out
    if _expired(pending, now):
        out = {"pending": False, "expired": pending["quiz_id"]}
        kept = _saved_answers(pending)
        if kept:
            # Answers the learner gave, which will never be graded: said, so that the tutor
            # can tell them.
            out.update({"title": pending.get("title"), "started": pending.get("date"), "saved": len(kept),
                        "next_step": EXPIRED_HINT})
        return out
    answers = pending.get("answers")
    saved = _saved_answers(pending) if answers is None else {}
    out = {"pending": True, "quiz_id": pending["quiz_id"], "kind": pending["kind"],
           "concept": _concept_ref(pending), "title": pending.get("title"),
           "age_hours": _age_hours(pending, now),
           "phase": "awaiting_answers" if answers is None else "awaiting_judgment",
           "questions": pending["public"],
           "answered": [q["id"] for q in pending["public"] if (answers or saved).get(q["id"])]}
    if saved:
        # The learner's own words, as saved: never the key, never a verdict.
        out["saved_answers"] = {q["id"]: saved[q["id"]] for q in pending["public"] if q["id"] in saved}
    if pending.get("concepts"):
        out["concepts"] = list(pending["concepts"])
    if answers is not None:
        if _in_record(home, state, pending):
            # The result was saved and the copy in progress was not removed after it (the command
            # was cut short there, or the folder refused the deletion): nothing is left to judge.
            out["already_recorded"] = True
            out["next_step"] = LEFTOVER_HINT % pending["quiz_id"]
        else:
            out["next_step"] = RESUME_HINT
    return out


def _saved_answers(pending: Union[typed.PendingQuiz, typed.DamagedQuiz]):
    """The answers `save` kept for a quiz not yet submitted ({question id: text}). There are
    none for the stand-in of a damaged file (DAMAGED_OLD), which _expired_notice asks about too."""
    saved = pending.get("saved_answers")
    return dict(saved) if isinstance(saved, dict) else {}


def discard(home, state, now):
    """Drop the quiz in progress, and its figures. Nothing about any concept changes.

    Refused once the learner's answers are in (E_ANSWERS_IN): the measurement has been
    taken and the tutor has seen it, so it is recorded, whatever it shows. A leftover
    copy of a quiz already in the record, and a pending file too damaged to read, can
    always be discarded. Discarding a leftover copy removes only the copy: its figures
    are the recorded quiz's, and stay (_log_dropped).
    """
    if _damaged(home):
        store.clear_pending(home, state)
        saved = store.commit(home, state, "quiz_discard", {"quiz_id": None, "damaged": True}, now)
        return {"discarded": None, "damaged": True, "dirty": saved["dirty"], "removed": saved["removed"]}
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    if pending.get("answers") is not None and not _in_record(home, state, pending):
        raise EttaError("E_ANSWERS_IN",
                        "The learner's answers to %s are in, so it cannot be discarded: a measurement "
                        "that was taken is recorded, whatever it shows." % pending["quiz_id"],
                        "quiz submit with no file shows the judging lists again; judge them and call "
                        "quiz record.")
    saved = _log_dropped(home, state, pending, "quiz_discard", now)
    return {"discarded": pending["quiz_id"], "dirty": saved["dirty"], "removed": saved["removed"]}


# What `quiz status` says about a pending file that cannot be read (_damaged).
DAMAGED = {"pending": True, "damaged": True, "quiz_id": None, "phase": "damaged",
           "next_step": ("The quiz in progress cannot be read: its file is damaged, so its questions and "
                         "any answers are lost. Tell the learner, then run quiz discard (quiz new also "
                         "clears it).")}


def _in_record(home, state, pending: typed.PendingQuiz):
    """True when this quiz is already in the learner's record (what is left is a stray copy)."""
    if not _recorded(home, pending["quiz_id"]):
        return False
    if pending.get("kind") == "placement":
        return placement.placed(state)
    concepts = list(pending.get("concepts") or []) + ([pending["concept"]] if pending.get("concept") else [])
    return any(store.row(state, cid).get("last_quiz") == pending["quiz_id"]
               or store.row(state, cid).get("last_testout") == pending["quiz_id"] for cid in concepts)


def _damaged(home):
    """True when the pending file is there and cannot be used as a quiz: it cannot be read at all
    (store.pending_damaged), or it holds a quiz (it has a sealed key) without a part `status` and
    the commands after it take for granted: an id and a kind in text, the key as text, the
    questions as a list of objects that each have an id, the answers as an object once they are
    in, a title beside a concept, the concepts of a sheet as a list. Such a file is not one this
    engine wrote; reading on would end in an internal error. A stored plan, or a part 1 closed
    marker, is not a quiz and not damaged."""
    if store.pending_damaged(home):
        return True
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return False
    public = pending.get("public")
    return not (isinstance(pending.get("quiz_id"), str) and isinstance(pending.get("kind"), str)
                and isinstance(pending["sealed"], str) and isinstance(public, list)
                and all(isinstance(q, dict) and isinstance(q.get("id"), str) for q in public)
                and isinstance(pending.get("answers"), (dict, type(None)))
                and isinstance(pending.get("concepts"), (list, type(None)))
                and (not pending.get("concept") or "title" in pending))


def _pending(home) -> Optional[typed.PendingQuiz]:
    """The quiz in progress, or None. A stored plan, or a part 1 closed marker, is not a quiz."""
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return None
    return pending


def _live_or_expired(home, now):
    """The expired quiz that a new start replaces, or None; a live one is refused.
    A pending file too damaged to read is replaced too (DAMAGED_OLD)."""
    if _damaged(home):
        return dict(DAMAGED_OLD)
    old = _pending(home)
    if old is not None and not _expired(old, now):
        raise EttaError("E_QUIZ_PENDING",
                        "A quiz is already in progress (%s, started %s hours ago)."
                        % (old["quiz_id"], _age_hours(old, now)),
                        "Finish it (quiz status shows it again) or drop it with quiz discard.")
    return old


def _open(home, now) -> typed.PendingQuiz:
    """The quiz in progress, for a command that needs one. Refused: a damaged file
    (E_PENDING_CORRUPT), no quiz (E_NO_PENDING_QUIZ), one left too long (E_QUIZ_EXPIRED)."""
    if _damaged(home):
        raise EttaError("E_PENDING_CORRUPT",
                        "The quiz in progress cannot be read: its file is damaged, so its questions and "
                        "any answers are lost.",
                        "Tell the learner their answers were lost, then run quiz discard and write a fresh quiz.")
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    if _expired(pending, now):
        raise EttaError("E_QUIZ_EXPIRED",
                        "The quiz %s was left for more than %d hours and has expired, without penalty."
                        % (pending["quiz_id"], C.PENDING_QUIZ_TTL_HOURS),
                        "Write a fresh quiz and call quiz new; that clears the expired one.")
    return pending


def _submitted(home, now) -> typed.PendingQuiz:
    """The quiz in progress once its answers are in: _open, then E_NOT_SUBMITTED."""
    pending = _open(home, now)
    if pending.get("answers") is None:
        raise EttaError("E_NOT_SUBMITTED",
                        "The learner's answers to %s have not been submitted yet." % pending["quiz_id"],
                        "Collect the answers and call quiz submit first.")
    return pending


def _no_pending():
    """The error for a command that needs a quiz in progress when there is none
    (returned, for the caller to raise)."""
    return EttaError("E_NO_PENDING_QUIZ", "There is no quiz in progress.",
                     "Start one with quiz new.")


def _expired_notice(old):
    """What a new quiz or plan says about the expired quiz it replaces when that quiz held
    saved answers (they are dropped ungraded, and the learner should hear it), else None."""
    count = len(_saved_answers(old))
    if not count:
        return None
    return ("the quiz started on %s (%s) expired with %d saved answer%s, which %s never graded: tell the "
            "learner before presenting this one"
            % (old.get("date"), old.get("title"), count, "" if count == 1 else "s", "was" if count == 1 else "were"))


DAMAGED_WARNING = ("the quiz in progress could not be read (its file was damaged) and was replaced; "
                   "its questions and any answers are lost, so tell the learner")
# The stand-in for a damaged pending file that a new quiz or plan replaces.
DAMAGED_OLD: typed.DamagedQuiz = {"quiz_id": None, "kind": None, "concept": None, "damaged": True}


def _log_dropped(home: str, state, pending, event_type, now):
    """A quiz that will not be recorded (discarded, or expired and replaced): its figures
    are deleted, and so is its file unless something new is about to replace it.
    Returns the commit's {"dirty", "removed"}.

    The figures of a quiz that has a record are never deleted. They are drawn once, when the
    quiz is opened, and the record and the learner's report name the same files; what is
    being dropped then is a copy left over from a quiz that was recorded."""
    kept_by_record = bool(_recorded(home, pending.get("quiz_id")))
    for q in pending.get("public") or []:
        figure = q.get("figure") if isinstance(q, dict) else None
        if isinstance(figure, dict) and figure.get("path") and not kept_by_record:
            store.remove_file(home, figure["path"], state)
    if event_type == "quiz_discard":
        store.clear_pending(home, state)
    payload: typed.QuizDroppedPayload = {"quiz_id": pending["quiz_id"], "kind": pending["kind"],
                                         "concept": pending.get("concept")}
    if pending.get("damaged"):
        payload["damaged"] = True
    return store.commit(home, state, event_type, payload, now)


def _expired(pending: typed.PendingQuiz, now):
    """True once a quiz still waiting for answers has sat untouched for the TTL.

    A quiz whose answers are in never expires: they were all given in one sitting, so
    the measurement is fair whenever it is graded, and a quiz the learner sat is never
    thrown away. It waits for `quiz record`."""
    if pending.get("damaged"):
        return True
    if pending.get("answers") is not None:
        return False
    hours = _hours_since(pending.get("created_at"), now)
    return hours is None or hours >= C.PENDING_QUIZ_TTL_HOURS


def _age_hours(pending: typed.PendingQuiz, now):
    """Hours since the quiz was started, to one decimal place; None when its start time
    cannot be read."""
    hours = _hours_since(pending.get("created_at"), now)
    return None if hours is None else math.floor(hours * 10 + 0.5) / 10


def _hours_since(stamp, now):
    """Hours from the ISO time `stamp` to `now`; None when `stamp` cannot be read."""
    then = clock.parse_iso(stamp)
    return None if then is None else (now - then).total_seconds() / 3600.0


def _concept_ref(quiz):
    """{"id", "title"} of the one concept a quiz (in progress or recorded) is about; None
    for a placement check or a sheet."""
    if not quiz.get("concept"):
        return None
    return {"id": quiz["concept"], "title": quiz["title"]}


# --- save --------------------------------------------------------------------------------

def save(home, state, answers, now):
    """Keep the answers the learner has given so far, when they stop partway through a quiz.

    Nothing is checked against the key and nothing is graded: the answers wait in the open
    quiz for `submit`, which starts from them. An answer for a question already saved
    replaces the earlier one; an empty answer saves nothing. Saving does not extend the
    PENDING_QUIZ_TTL_HOURS, and `discard` still drops the quiz, saved answers and all.
    Refused once the answers are submitted (E_ANSWERS_IN), and on an expired or damaged quiz.
    """
    pending = _open(home, now)
    if pending.get("answers") is not None:
        raise EttaError("E_ANSWERS_IN",
                        "The learner's answers to %s are already submitted, so there is nothing to save."
                        % pending["quiz_id"],
                        "quiz submit with a file replaces the answers; otherwise judge them and call "
                        "quiz record.")
    public = pending["public"]
    given = _by_question(_answers_given(answers), public, "answers")
    kept = _saved_answers(pending)
    added = []
    for q in public:
        if q["id"] in given:
            text = _answer_text(q["id"], given[q["id"]])
            if text:
                kept[q["id"]] = text
                added.append(q["id"])
    pending["saved_answers"] = kept
    store.refuse_if_stale(home, state)      # E_BUSY before the quiz file is touched, not after
    dirty = [store.write_pending(home, pending)]
    answered = [q["id"] for q in public if q["id"] in kept]
    # The history keeps which questions were saved, never the learner's words.
    saved = store.commit(home, state, "quiz_save",
                         {"quiz_id": pending["quiz_id"], "saved": added, "answered": len(answered)}, now)
    return {"quiz_id": pending["quiz_id"], "saved": added, "answered": answered,
            "missing": [q["id"] for q in public if q["id"] not in kept],
            "dirty": _unique(dirty + saved["dirty"]), "removed": saved["removed"]}


# --- submit ----------------------------------------------------------------------------

def submit(home, state, cur, answers, now, blank_rest=False):
    """Take the learner's answers to the whole quiz and check them against the key.

    Answers kept by `save` come first, and an answer in the file replaces a saved one
    question by question. The reply is for the tutor only. Submitting again replaces the
    answers.
    """
    pending = _open(home, now)
    questions = store.unseal(pending["sealed"])
    saved = _saved_answers(pending) if pending.get("answers") is None else {}
    given = _answers(answers, questions, blank_rest, saved)
    objective = {q["id"]: grading.grade_objective(q, given[q["id"]]) for q in questions}
    pending["answers"] = given
    pending.pop("saved_answers", None)
    pending["objective"] = store.seal(objective)   # sealed too: it spells out the key
    pending["submitted_at"] = clock.iso(now)
    store.refuse_if_stale(home, state)      # E_BUSY before the quiz file is touched, not after
    dirty = [store.write_pending(home, pending)]
    blank = sum(1 for text in given.values() if not text)
    payload = {"quiz_id": pending["quiz_id"], "answered": len(given) - blank, "blank": blank}
    saved = store.commit(home, state, "quiz_submit", payload, now)
    out = _judging_lists(pending, questions, objective)
    out["dirty"] = dirty + saved["dirty"]
    return out


def judging(home, state, now):
    """The tutor's lists for the submitted answers again (nothing is changed): what
    `quiz submit` with no file returns. They are worked out as `record` will read them
    (_checked_now), so they are right for answers submitted before the engine was updated too."""
    pending = _submitted(home, now)
    questions = store.unseal(pending["sealed"])
    return _judging_lists(pending, questions, _checked_now(pending, questions))


def _checked_now(pending: typed.PendingQuiz,
                 questions: List[typed.Question]) -> Dict[str, Optional[typed.KeyedResult]]:
    """The key's verdict on every submitted answer, worked out now.

    `submit` seals its verdicts into the quiz in progress, and a quiz can wait there for any
    length of time. The checker those verdicts came from may since have been corrected (it
    once credited "5 mW" for the option "5 MW", and a blank for the key "="), so `record` and
    the lists `quiz submit` shows again never read a verdict from the file: they check the
    answers again. For answers submitted by this engine the two are the same. (A quiz that
    was recorded once and is recorded again by a replay is another matter: what the key
    credited then stays credited, _as_first_credited.)"""
    return {q["id"]: grading.grade_objective(q, _given(pending)[q["id"]]) for q in questions}


def _as_first_credited(checked: Dict[str, Optional[typed.KeyedResult]],
                       key_credited) -> Dict[str, Optional[typed.KeyedResult]]:
    """`checked` (_checked_now) with the answers named in `key_credited` credited.

    For a quiz a replay records again. The key credited those answers when the quiz was
    first recorded, nothing was sent for them, and the checker has been made stricter
    since (quizlog.first_judgments finds them in the record's log). The learner was given
    that result, and no tutor is there to be asked for a verdict, so they count as they
    did then and the sitting keeps its score. Never a blank, and never a written answer."""
    out = dict(checked)
    for qid in key_credited:
        keyed = out.get(qid)
        if keyed is not None and keyed["verdict"] != "correct" and keyed["learner_answer"] != grading.BLANK:
            out[qid] = grading.credited(keyed)
    return out


def _given(pending: typed.PendingQuiz) -> Dict[str, str]:
    """The answers of a quiz in progress that has been submitted, {question id: the answer
    as text}. They are None until `quiz submit`, and nothing is checked here: the functions
    that call this are reached only after it (_submitted)."""
    return cast(Dict[str, str], pending["answers"])


def _credited_then(pending: typed.PendingQuiz):
    """Ids of the answers the checker credited when they were submitted, as the quiz in
    progress has them sealed (`record` compares them with what the checker says now)."""
    sealed = store.unseal(pending["objective"])
    return [qid for qid, keyed in sealed.items() if isinstance(keyed, dict) and keyed.get("verdict") == "correct"]


def _answers_given(obj):
    """What an answers file holds, for `save` and `submit` alike: the object under "answers"
    in {"answers": {"q1": ..., "q2": ...}}, or the file itself in its bare form {"q1": ...,
    "q2": ...}.

    Refused (E_BAD_FILE) in a file that is new: an "answers" that is not an object, which
    was refused as a question named "answers" that the quiz does not have, and anything
    beside "answers", which was dropped without a word (an answer written beside the map it
    belongs in became a blank). A replay sends what an engine already took, and it is read
    as it was read then."""
    if not isinstance(obj, dict) or "answers" not in obj:
        return obj
    inner = obj["answers"]
    if store.replaying():
        return inner if isinstance(inner, dict) else obj
    if not isinstance(inner, dict):
        raise EttaError("E_BAD_FILE",
                        'The answers file holds "answers": %s, which is not a JSON object keyed by '
                        "question id." % _as_sent(inner, 120),
                        'Write {"answers": {"q1": ..., "q2": ...}}, or the bare {"q1": ..., "q2": ...}, '
                        "and run the command again. Nothing was changed.")
    beside = ['"%s"' % key for key in obj if key != "answers"]
    if beside:
        raise EttaError("E_BAD_FILE",
                        'The answers file holds "answers" and, beside it, %s: beside "answers" nothing '
                        "is read, so %s would be dropped." % (_names(beside), _names(beside)),
                        'Put every answer inside "answers", and remove a key that is not a question '
                        'id; or write the bare {"q1": ..., "q2": ...} with no "answers" key. Then run '
                        "the command again. Nothing was changed.")
    return inner


def _answers(obj, questions: List[typed.Question], blank_rest, saved=None):
    """{question id: answer text} for every question, from an answers file (_answers_given)
    laid over the answers saved earlier (`saved`)."""
    given = dict(saved or {})
    given.update(_by_question(_answers_given(obj), questions, "answers"))
    missing = [q["id"] for q in questions if q["id"] not in given]
    if missing and not blank_rest:
        raise EttaError("E_INCOMPLETE", "No answer for: %s." % ", ".join(missing),
                        "Ask the learner once for the missing answers. If they want to leave them, "
                        "submit again with --blank-rest (a blank counts as wrong).")
    return {q["id"]: _answer_text(q["id"], given.get(q["id"])) for q in questions}


def _answer_text(qid, value):
    """One answer as the text that is kept: trimmed, a number made text as an accepted answer
    is (quizschema.number_text, so 0.00001 is kept as "1*10^(-5)", never "1e-05"), None made "".
    Refused (E_BAD_ANSWERS): any other value, and an answer over ANSWER_MAX_CHARS."""
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise EttaError("E_BAD_ANSWERS", "The answer to %s must be text or a number." % qid,
                        'Write each answer as a string, for example {"%s": "x = 4"}.' % qid)
    text = value.strip() if isinstance(value, str) else quizschema.number_text(value)
    if len(text) > C.ANSWER_MAX_CHARS:
        # Refused, never cut: a cut answer loses its conclusion, and the tutor would judge
        # (and the record would keep) something the learner did not write.
        raise EttaError("E_BAD_ANSWERS",
                        "The answer to %s is %d characters long; an answer holds at most %d."
                        % (qid, len(text), C.ANSWER_MAX_CHARS),
                        "Nothing was saved. Send the learner's work and final answer for %s again "
                        "without what does not count toward it (the question copied out, crossed-out "
                        "attempts), keeping every step and the conclusion as they wrote them." % qid)
    return text


def _by_question(mapping, questions: Union[List[typed.Question], List[typed.PublicQuestion]], what):
    """`mapping` re-keyed by canonical question id ("Q3" and "3" both mean "q3"). Of the
    questions only the ids are read, so they may be the whole ones or the ones the learner
    sees: `save`, which never opens the key, has only those."""
    if not isinstance(mapping, dict):
        raise EttaError("E_BAD_FILE", "The %s must be a JSON object keyed by question id." % what,
                        'For example {"q1": ..., "q2": ...}.')
    known = set(q["id"] for q in questions)
    out: Dict[str, object] = {}         # {question id: its entry, whatever the file held}
    written: Dict[str, str] = {}        # {question id: the key as the file spelled it}
    unknown: List[str] = []
    twice: List[str] = []
    for key, value in mapping.items():
        qid = str(key).strip().lower()
        if qid.isascii() and qid.isdigit():     # "3" and "03"; not other digit characters
            qid = "q" + (qid.lstrip("0") or "0")
        if qid not in known:
            unknown.append(str(key))
        elif qid in out:
            twice.append('%s ("%s" and "%s")' % (qid, written[qid], key))
        else:
            out[qid], written[qid] = value, str(key)
    if unknown:
        raise EttaError("E_UNKNOWN_QUESTION",
                        "The %s name questions this quiz does not have: %s." % (what, ", ".join(unknown)),
                        "This quiz has q1 to q%d." % len(questions))
    if twice:
        # Keeping the last one would drop an answer or a judgment without a word.
        raise EttaError("E_BAD_FILE",
                        "The %s name a question more than once: %s." % (what, ", ".join(twice)),
                        "Give each question one entry, keyed q1 to q%d, and run the command again. "
                        "Nothing was changed." % len(questions))
    return out


def _judging_lists(pending: typed.PendingQuiz, questions: List[typed.Question],
                   objective: Dict[str, Optional[typed.KeyedResult]]):
    """Sort the submitted answers into what the tutor must do with each."""
    auto_correct, blank, to_verify, to_judge = [], [], [], []
    for q in questions:
        qid = q["id"]
        keyed = objective[qid]
        answer = _given(pending)[qid]
        if not answer:
            blank.append(qid)                    # wrong, and nothing to verify or diagnose
        elif keyed is None or keyed["verdict"] == "uncertain":
            item: Dict[str, object] = {"id": qid, "type": q["type"], "concept_id": q.get("concept_id"),
                                       "prompt": q["prompt"], "learner_answer": answer}
            if keyed is None:
                item["rubric"] = q["rubric"]
            else:
                item["accepted"] = q["blanks"]
                item["tolerance"] = q.get("tolerance")
                # A known wrong answer the checker recognized, even in a form it cannot read.
                item["misconception"] = keyed["misconception"]
            item["explanation"] = q["explanation"]
            if keyed is not None and grading.restates_prompt(q, answer):
                item["note"] = RESTATES_NOTE if grading.equals_key(q, answer) else REPEATS_NOTE
            to_judge.append(_without_empty(item))
        elif keyed["verdict"] == "correct":
            auto_correct.append(qid)
        else:
            item = {
                "id": qid, "type": q["type"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
                "learner_answer": keyed["learner_answer"], "key": keyed["correct_answer"],
                "tolerance": q.get("tolerance"),
                "explanation": q["explanation"], "misconception": keyed["misconception"]}
            if q["type"] == "multiple_choice" and grading.names_no_option(q, answer):
                # Marked wrong as typed: the tutor needs the options to see which one was meant.
                item["options"] = [{"id": option["id"], "text": option["text"]} for option in q["options"]]
                item["key_id"] = next((option["id"] for option in q["options"] if option.get("isCorrect")), None)
                item["note"] = NO_OPTION_NOTE
            to_verify.append(_without_empty(item))
    return {"quiz_id": pending["quiz_id"], "auto_correct": auto_correct, "blank": blank,
            "to_verify": to_verify, "to_judge": to_judge, "instructions": INSTRUCTIONS}


# --- record ----------------------------------------------------------------------------

def record(home: str, state, cur, judgments, felt, now):
    """Grade the submitted quiz for good and save everything it changes, in one commit."""
    pending = _submitted(home, now)
    # Judgments being replayed were accepted when they were first sent, perhaps by an engine
    # that did not yet refuse what it does not read: they are taken as they were then.
    fresh = not store.replaying()
    if fresh:
        _refuse_two_forms(judgments)
    # Named by a replay alone, beside the judgments: the answers the key credited when the
    # quiz was first recorded and the checker no longer does.
    key_credited = [] if fresh else quizlog.key_credited(judgments)
    judgments, felt = _judgments(judgments, felt)
    questions = store.unseal(pending["sealed"])
    today = clock.today(state.get("settings"), now)
    if fresh:
        _refuse_unread_keys(_by_question(judgments, questions, "judgments"))
    checked = _as_first_credited(_checked_now(pending, questions), key_credited)
    # Not yet a whole record: the score, the pass, the log and the review follow (_whole).
    quiz: typed.QuizBeingGraded = {
        "quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": pending["concept"],
        "title": pending["title"], "date": today.isoformat(),
        "created_at": pending["created_at"], "recorded_at": clock.iso(now),
        "hash": pending["hash"], "felt": felt, "questions": questions,
        "answers": _given(pending),
        "results": _results(questions, _given(pending), checked,
                            judgments, credited_then=_credited_then(pending)),
    }
    if pending.get("concepts"):
        quiz["concepts"] = list(pending["concepts"])
    if fresh:
        # After _results: a free response whose judgment is a bare number is first asked for
        # its score (E_MISSING_JUDGMENT).
        _refuse_unread_judgments(_by_question(judgments, questions, "judgments"))
        _refuse_unmeant_judgments(questions, checked, _by_question(judgments, questions, "judgments"),
                                  quiz["results"])
    _refuse_empty(quiz, "E_BAD_JUDGMENT")
    _set_score(quiz)
    # The judgments as they were sent, kept with the first results they gave.
    quizlog.begin(quiz, _by_question(judgments, questions, "judgments"), felt)
    if quiz["kind"] == "placement":
        out = _record_placement(home, state, cur, quiz, now)
    else:
        touched = _touched(quiz)
        for cid in touched:
            # A failed test-out, and a pass on a capstone left for later, are kept in
            # `last_testout` only (the same two fields _in_record reads for quiz discard).
            if quiz["quiz_id"] in (store.row(state, cid).get("last_quiz"),
                                   store.row(state, cid).get("last_testout")):
                raise EttaError("E_ALREADY_RECORDED",
                                "The quiz %s is already in the learner's record." % quiz["quiz_id"],
                                "Clear the leftover copy with quiz discard; quiz review %s shows the result."
                                % quiz["quiz_id"])
        for cid in touched:
            _part(quiz, cid)["before"] = store.row(state, cid)
        was = _snapshot(state, cur, quiz, today, touched)
        out = _grade_and_save(home, state, cur, quiz, was, "quiz_record", now, touched)
    # Last, and only once the result is safely saved. A folder that will not let the copy in
    # progress be deleted does not undo the save: the reply is still the recorded result, with
    # a warning, and `quiz status` names what stayed as a copy of a quiz already recorded.
    out["removed"] = _unique(out.get("removed", []))
    try:
        out["removed"] = _unique(out["removed"] + store.clear_pending(home))
    except EttaError as exc:
        out["warnings"] = list(out.get("warnings") or []) + [LEFTOVER_WARNING % exc.message]
    return out


def _refuse_two_forms(obj):
    """Refuse (E_BAD_JUDGMENT) a judgments file that is in neither of its two forms
    (_judgments): one whose "judgments" is not an object, which would be read as no
    judgments at all, and one that holds anything but "felt" beside "judgments", which
    would be dropped without a word (a key correction written beside the map it belongs
    in). `obj` is the file as it was read; a file with no "judgments" key is the bare form."""
    if not isinstance(obj, dict) or "judgments" not in obj:
        return
    if not isinstance(obj["judgments"], dict):
        raise EttaError("E_BAD_JUDGMENT",
                        'The judgments file holds "judgments": %s, which is not a JSON object keyed by '
                        "question id." % _as_sent(obj["judgments"], 120),
                        'Write {"judgments": {"q1": {...}, "q2": {...}}}, or the bare {"q1": {...}, "q2": '
                        "{...}}; when nothing needs judging, call quiz record with no file. Nothing was "
                        "recorded.")
    beside = ['"%s"' % key for key in obj if key not in ("judgments", "felt")]
    if beside:
        raise EttaError("E_BAD_JUDGMENT",
                        'The judgments file holds "judgments" and, beside it, %s: beside "judgments" only '
                        '"felt" is read, so %s would be dropped.' % (_names(beside), _names(beside)),
                        'Put every question\'s judgment inside "judgments", and remove a key that is '
                        'not a question id; or write the bare {"q1": {...}, "q2": {...}} with no '
                        '"judgments" key. Then call quiz record again. Nothing was recorded.')


def _judgments(obj, felt):
    """(judgments by question, felt) from a judgments file: {"judgments": {...}, "felt": ...}
    or the bare {question id: judgment} object. The `felt` argument wins over the file's.
    A file that is new has been held to those two forms (_refuse_two_forms)."""
    obj = dict(obj) if isinstance(obj, dict) else ({} if obj is None else obj)
    if isinstance(obj, dict):
        from_file = obj.pop("felt", None)     # always taken out: it is not a question id
        felt = felt or from_file
        if "judgments" in obj:
            obj = obj["judgments"] or {}
    if felt not in FELT:
        raise EttaError("E_BAD_FELT", "felt must be \"hard\" or \"ok\", not %s." % _as_sent(felt),
                        "Leave it out unless the learner said how the quiz felt.")
    return obj, felt


def _refuse_unread_keys(judged):
    """Refuse (E_BAD_JUDGMENT) judgments that hold a key grading does not read, naming every
    one: "pattern" for "error_pattern" would otherwise leave a wrong answer in the record
    with no diagnosis, without a word. `judged` is {question id: judgment}."""
    unread = []
    for qid, judgment in judged.items():
        for key in judgment if isinstance(judgment, dict) else ():
            if key not in JUDGMENT_KEYS:
                meant = JUDGMENT_KEY_MEANT.get(key)
                unread.append('%s "%s"%s' % (qid, key, ' (write "%s")' % meant if meant else ""))
    if unread:
        raise EttaError("E_BAD_JUDGMENT",
                        "These judgments hold keys that are not read: %s." % ", ".join(unread),
                        "A judgment holds only: %s. Correct the names and call quiz record again. "
                        "Nothing was recorded." % ", ".join(JUDGMENT_KEYS))


def _refuse_unread_judgments(judged):
    """Refuse (E_BAD_JUDGMENT) a judgment that is not a JSON object (a bare label, say): it
    would be read as no judgment at all. None is no judgment, and is left alone."""
    for qid, judgment in judged.items():
        if judgment is not None and not isinstance(judgment, dict):
            raise EttaError("E_BAD_JUDGMENT",
                            "%s: a judgment is a JSON object, not %s." % (qid, _as_sent(judgment)),
                            'Write it as {"%s": {"error_pattern": "...", "note": "..."}}, with the keys '
                            "that apply, and call quiz record again. Nothing was recorded." % qid)


# The keys of a judgment or a change whose value is one of a few words, and those words.
_SAYS_A_VERDICT = ("verdict", "override")
_VERDICTS = ("correct", "incorrect")
_TEXT_KEYS = ("feedback", "error_pattern", "note")


def _refuse_unmeant_judgments(questions: List[typed.Question], keyed: Dict[str, Optional[typed.KeyedResult]],
                              judged, results: List[typed.Result]) -> None:
    """Refuse (E_BAD_JUDGMENT) a judgment that grading reads as something other than it
    says, where until now nothing was said: the answer was recorded as the key had it, and
    the tutor's correction was lost.

    - A value that is not one grading reads: a "verdict" or an "override" in other words
      than "correct" and "incorrect" ("Correct", true), a "basis" that is none of
      grading.OVERRIDE_BASES, a "score" that is no number from 0 to 1, a "feedback", an
      "error_pattern" or a "note" that is not text. null is nothing said, as a null judgment is.
    - Two verdicts in one judgment: "verdict", "override" and what a "score" counts as
      (_said) must agree. A written answer may carry an override, a basis and a score that
      agree: grading's own advice for a wrong key asks for that.
    - A "score" on an answer that is not scored (the key decided it, or it was left blank)
      that says otherwise than the result.
    - A "basis" with no "override" where the key gave a verdict: it is the basis of nothing.
      One beside "set_aside" is let through: that judgment did what it says.

    `keyed` is what the key says of each answer (None for a written answer that was
    given), `judged` {question id: judgment} and `results` the final results, which exist
    by now: whatever grading.apply_judgment refuses itself was refused first, in its own
    words. The checks are here and not there because quizlog.first_judgments runs
    apply_judgment again on the judgments a record keeps, and a judgment an older engine
    took must still give its first result."""
    final = {result["id"]: result for result in results}
    for q in questions:
        qid = q["id"]
        judgment = judged.get(qid)
        if not isinstance(judgment, dict):
            continue
        _refuse_unread_values(qid, judgment)
        said = _said(judgment)
        if len({verdict for _words, verdict in said}) > 1:
            raise EttaError("E_BAD_JUDGMENT",
                            "%s: its judgment says two things: %s." % (qid, ", and ".join(
                                words for words, _verdict in said)),
                            "Decide which is meant and send only what says it; for a written answer the "
                            '"score" alone decides. Then call quiz record again. Nothing was recorded.')
        key_said = keyed[qid]
        if key_said is None or key_said["verdict"] not in _VERDICTS:
            continue        # a written answer, or one the tutor decides: the judgment decided it
        blank = key_said["learner_answer"] == grading.BLANK
        stands = final[qid]["verdict"]
        credit = ('To credit it write {"override": "correct", "basis": "key_error" or "equivalent_answer"}; '
                  "if the answer is wrong, remove %s. Then call quiz record again. Nothing was recorded.")
        leave_out = ('If the key was wrong, so that this answer should not have been credited, write '
                     '"set_aside": "invalid" instead; otherwise remove %s. Then call quiz record again. '
                     "Nothing was recorded.")
        where = ("%s was left blank" if blank else "%s matched the answer key" if key_said["verdict"] == "correct"
                 else "%s was marked incorrect by the answer key") % qid
        for words, verdict in said:
            if verdict != stands:           # only a "score" can still differ here
                raise EttaError("E_BAD_JUDGMENT",
                                "%s, and its judgment gives %s: %s, so it would stay %s."
                                % (where, words, "there is nothing to credit" if blank
                                   else "only a written answer is scored", stands),
                                ('Remove "score" from this judgment and call quiz record again. Nothing was '
                                 "recorded.") if blank
                                else (leave_out if stands == "correct" else credit) % '"score"')
        if (judgment.get("basis") is not None and judgment.get("override") is None
                and judgment.get("set_aside") is None):
            if key_said["verdict"] == "correct":
                raise EttaError("E_BAD_JUDGMENT",
                                '%s, and its judgment gives a "basis" with no "override": a basis is read '
                                "only with an override." % where, leave_out % '"basis"')
            raise EttaError("E_BAD_JUDGMENT",
                            '%s, and its judgment gives a "basis" with no "override", so it would stay '
                            "incorrect." % where,
                            ('Remove "basis" from this judgment and call quiz record again. Nothing was '
                             "recorded.") if blank else credit % '"basis"')


def _refuse_unread_values(qid, judgment) -> None:
    """Refuse (E_BAD_JUDGMENT) a judgment's value that grading does not read: see
    _refuse_unmeant_judgments. A key that is not there, or holds null, says nothing."""
    takes = None
    for key in _SAYS_A_VERDICT + ("basis", "score") + _TEXT_KEYS:
        value = judgment.get(key)
        if value is None:
            continue
        if key in _SAYS_A_VERDICT and value not in _VERDICTS:
            takes = '"correct" or "incorrect"'
        elif key == "basis" and not (isinstance(value, str) and value in grading.OVERRIDE_BASES):
            takes = " or ".join('"%s"' % basis for basis in grading.OVERRIDE_BASES)
        elif key == "score" and not grading.usable_score(value):
            takes = "a number from 0 to 1"
        elif key in _TEXT_KEYS and not isinstance(value, str):
            takes = "text"
        if takes:
            raise EttaError("E_BAD_JUDGMENT",
                            '%s: "%s" takes only %s, not %s.' % (qid, key, takes, _as_sent(value)),
                            "Write it in those exact words (lower case, in quotes), or leave it out, and "
                            "call quiz record again. Nothing was recorded." if key in _SAYS_A_VERDICT + ("basis",)
                            else "Correct it, or leave it out, and call quiz record again. Nothing was "
                                 "recorded.")


def _said(judgment):
    """What a judgment, or a change of `quiz amend`, says the answer is: [(its words as they
    were sent, "correct" or "incorrect")], from "verdict", "override" and "score" (a score
    counts as right from FREE_RESPONSE_PASS, on the whole number). A value that says
    neither is left out."""
    said = [('"%s": "%s"' % (key, judgment[key]), judgment[key]) for key in _SAYS_A_VERDICT
            if isinstance(judgment.get(key), str) and judgment[key] in _VERDICTS]
    score = judgment.get("score")
    if grading.usable_score(score):
        verdict = "correct" if score >= C.FREE_RESPONSE_PASS else "incorrect"
        words = '"score": %s, which counts as %s' % (json.dumps(score), verdict)
        if len({v for _w, v in said} | {verdict}) > 1:
            words += " (a written answer counts as right from %s)" % _decimal(C.FREE_RESPONSE_PASS)
        said.append((words, verdict))
    return said


def _results(questions: List[typed.Question], answers: Dict[str, str],
             objective: Dict[str, Optional[typed.KeyedResult]], judgments, credited_then=()) -> List[typed.Result]:
    """One final result per question, in question order: the key's verdict with the tutor's
    judgment merged in, plus what the learner wrote and what the key holds.

    `credited_then`: ids of the answers the checker credited when they were submitted. One
    of them that the checker now marks wrong (the engine was updated in between) was never
    shown to the tutor, so it is not recorded as wrong until the tutor has looked at it."""
    judged = _by_question(judgments, questions, "judgments")
    problems = [grading.judgment_problem(q, objective[q["id"]], judged.get(q["id"]))
                or _unseen_problem(q, objective[q["id"]], answers[q["id"]], judged.get(q["id"]), credited_then)
                for q in questions]
    problems = [problem for problem in problems if problem]
    if problems:
        raise EttaError("E_MISSING_JUDGMENT", "; ".join(problems) + ".",
                        "Add these to the judgments file and call quiz record again.")
    results: List[typed.Result] = []
    for q in questions:
        keyed = objective[q["id"]]          # None for a free response that was answered
        graded = grading.apply_judgment(q, keyed, judged.get(q["id"]))
        # The fields in the order they always had: the grading's, then these three.
        result: typed.Result = {
            **graded,
            "id": q["id"],
            "learner_answer": keyed["learner_answer"] if keyed else answers[q["id"]],
            "correct_answer": keyed["correct_answer"] if keyed else None}
        results.append(result)
    return results


def _unseen_problem(question: typed.Question, keyed: Optional[typed.KeyedResult], answer, judgment, credited_then):
    """Why an answer the checker now marks wrong cannot be recorded yet, or None.

    Only for an answer that was credited when it was submitted and is marked wrong by the
    checker now: it was in `auto_correct` then, so the tutor has neither verified it nor
    diagnosed it. A judgment that names its error pattern, or overrides it, shows that the
    tutor has. A blank needs no look: it is wrong whoever reads it."""
    if (question["id"] not in credited_then or not answer or keyed is None
            or keyed["verdict"] != "incorrect"):
        return None
    judgment = judgment if isinstance(judgment, dict) else {}
    if judgment.get("override") is not None or grading.sanitize_pattern(judgment.get("error_pattern")):
        return None
    return ("%s was credited when the answers were submitted, and the checker, corrected since, now marks "
            "it wrong: run quiz submit with no file for the lists as they stand now, re-derive it, and "
            'give its "error_pattern", or override it with a basis if the answer is right' % question["id"])


def _refuse_empty(quiz: typed.EitherQuiz, code):
    """A quiz (or a sheet's share) whose every question was set aside leaves nothing to
    record; and a placement check has no earlier quiz to repeat or transfer to judge, and
    its credit is provisional, so a question with a wrong key is not left out of it either."""
    marked = [result["id"] for result in quiz["results"]
              if result.get("set_aside") or result.get("not_transfer")]
    if quiz["kind"] == "placement" and marked:
        raise EttaError(code, "%s: a placement check takes no \"set_aside\" or \"not_transfer\"." % _names(marked),
                        "Remove them and call the command again.")
    for cid in _touched(quiz) or [None]:
        if not _pairs(quiz, cid):
            where = (" on %s" % cid) if cid and quiz["kind"] in SHEET_KINDS else ""
            raise EttaError(code, "Every question%s was set aside, so nothing would be left to record." % where,
                            "Set aside only the questions that repeated an earlier quiz or whose answer "
                            "key was wrong; a quiz that was all repeats is better discarded and written "
                            "again before it is answered.")


def _set_score(quiz: typed.EitherQuiz) -> None:
    """Set the quiz's "score" and "passed" from the results that count (_pairs). The caller
    has made sure that some do (_refuse_empty), so the total is never 0."""
    quiz["score"] = _score(_pairs(quiz))
    quiz["passed"] = sm2.is_pass(quiz["score"]["correct"], quiz["score"]["total"])
    if _testout_short(quiz):
        # Too few answers left to place anything on. The same when a sitting is put back
        # from another device, so a test-out never passes there that did not pass here.
        quiz["passed"] = False


def _testout_short(quiz: typed.EitherQuiz) -> bool:
    """A test-out left with fewer counted answers than the fewest a test-out may ask
    (questions set aside, as repeats or for a wrong key): too little evidence for a pass,
    however many were right, and not a sitting that counts against the daily limit."""
    return quiz["kind"] == "testout" and len(_pairs(quiz)) < C.QUIZ_KINDS["testout"][1]


def _score(pairs: List[Tuple[typed.Question, typed.Result]]) -> typed.Score:
    """{"correct", "total", "percent"}, and "partial_credit" when a written answer earned part of
    its credit. The percent is on the pass's scale: answers counted right out of the total.
    Partial credit on written answers is listed, never added in.

    `pairs` are (question, result) pairs, in question order; partial_credit is a list of
    {"question": its number in the quiz, "score", "counted": "right" or "wrong"}."""
    total = len(pairs)
    correct = sum(1 for _q, result in pairs if result["verdict"] == "correct")
    out: typed.Score = {"correct": correct, "total": total,
                        "percent": int(math.floor(100.0 * correct / total + 0.5)) if total else 0}
    part: List[typed.PartialCredit] = [
        {"question": _number(result["id"]), "score": result["score"],
         "counted": "right" if result["verdict"] == "correct" else "wrong"}
        for _q, result in pairs if result["score"] is not None and 0 < result["score"] < 1]
    if part:
        out["partial_credit"] = part
    return out


def _number(qid):
    """A question's number in its quiz: "q10" is 10."""
    digits = "".join(ch for ch in str(qid) if ch.isdigit())
    return int(digits) if digits else 0


def _record_placement(home, state, cur, quiz: typed.QuizBeingGraded, now):
    """A placement quiz seeds the learner's starting point; it is not a quiz on any one concept.
    Taken after a skip it only adds seeds (placement.apply_result)."""
    placement.refuse_if_placed(state)
    today = clock.today(state.get("settings"), now)
    open_before = projects.available_ids(state, cur, today)
    concept_of = {q["id"]: q["concept_id"] for q in quiz["questions"]}
    answers = [{"concept_id": concept_of[result["id"]], "correct": result["verdict"] == "correct"}
               for result in quiz["results"]]
    quiz["review"] = _review(quiz)
    dirty = _save_files(home, cur, _whole(quiz))
    placed = placement.apply_result(home, state, cur, answers, now)   # commits
    out = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "title": quiz["title"],
           "score": quiz["score"], "review": quiz["review"]}
    out.update(placed)
    out["projects_unlocked"] = projects.unlocked_by(open_before, state, cur, today)
    out["dirty"] = dirty + placed["dirty"]
    out["removed"] = list(placed.get("removed") or [])
    return out


# --- grading a quiz into the learner's state (record and amend) --------------------------

def _whole(quiz: typed.EitherQuiz) -> typed.QuizRecord:
    """The quiz as the whole record it now is. `quiz record` builds its record in steps
    (typed.QuizBeingGraded): the score and the pass (_set_score), the log (quizlog.begin)
    and, last, the review (_review). The caller has just set the last of them, and says so
    here; from here on the record may be saved and read as a typed.QuizRecord.

    Nothing is checked or copied: the same table comes back. It is a statement to the
    reader and to a type checker, and the tests hold it to what it says
    (tests/test_typed.py watches what this returns)."""
    return cast(typed.QuizRecord, quiz)


def _touched(quiz: typed.EitherQuiz):
    """The concepts a quiz changes: its concept, or a sheet's planned concepts."""
    if quiz["kind"] in SHEET_KINDS:
        return list(quiz.get("concepts") or [])
    return [quiz["concept"]] if quiz.get("concept") else []


def _part(quiz: typed.EitherQuiz, cid):
    """Where the record keeps one concept's "before"/"after" rows and schedule "quality":
    the record itself for a quiz on one concept, quiz["per_concept"][cid] on a sheet."""
    if quiz["kind"] in SHEET_KINDS:
        return quiz.setdefault("per_concept", {}).setdefault(cid, {})
    return quiz


def _pairs(quiz: typed.EitherQuiz, cid=None, every=False) -> List[Tuple[typed.Question, typed.Result]]:
    """(question, result) pairs in question order; with `cid`, only that concept's on a sheet.

    A question set aside at grading or by an amendment (it repeated an earlier question,
    so the learner had seen its answer; or its answer key was wrong, so the credit was not
    earned) counts for nothing, for the learner or against: it is left out of the score,
    the pass, the window, the schedule and the mistakes. `every` keeps it, for the
    review and the report, which list every question."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    pairs = [(by_id[result["id"]], result) for result in quiz["results"]
             if every or not result.get("set_aside")]
    if cid is not None and quiz["kind"] in SHEET_KINDS:
        pairs = [(q, result) for q, result in pairs if q.get("concept_id") == cid]
    return pairs


def _as_transfer(q: typed.Question, result: typed.Result):
    """Does this answer count as one in a new setting? Not when the tutor judged that the
    question did not really use the idea in a new setting ("not_transfer")."""
    return bool(q["is_transfer"]) and not result.get("not_transfer")


def _passed_on(quiz: typed.EitherQuiz, cid):
    """Did the learner pass this concept's part of the quiz? Every account of a quiz's outcome
    asks here: the concept's `recent` entry, the review XP, the record reply and its `say`,
    `quiz review` and the report. A quiz on one concept is that concept's part, so the
    answer is the quiz's own "passed" (_set_score). On a sheet it is the concept's share,
    by the one statement of a pass (sm2.is_pass): of a mixed sheet as a share, where one
    slip in three or more questions passes, of a milestone by the passing score."""
    if quiz["kind"] not in SHEET_KINDS:
        return quiz["passed"]
    score = _score(_pairs(quiz, cid))
    return sm2.is_pass(score["correct"], score["total"], share=quiz["kind"] == "mixed")


def _shares(quiz: typed.QuizRecord, cur=None):
    """Each concept's share of a mixed or milestone sheet, in the sheet's order, read from the
    record alone: [{"id", "title", "score", "passed"}]. "score" counts the concept's own
    questions and "passed" is _passed_on, so `quiz review` and the report tell a topic's
    outcome as the record reply and its `say` did. A milestone's share has no "passed":
    its two questions are not a pass or a fail. "title" is there when `cur` is given and
    knows the concept. [] for a quiz on one concept."""
    if quiz["kind"] not in SHEET_KINDS:
        return []
    out = []
    for cid in _touched(quiz):
        share = {"id": cid}
        if cur is not None and cur.has(cid):
            share["title"] = cur.meta(cid)["title"]
        share["score"] = _score(_pairs(quiz, cid))
        if quiz["kind"] != "milestone":
            share["passed"] = _passed_on(quiz, cid)
        out.append(share)
    return out


def _snapshot(state, cur, quiz: typed.EitherQuiz, today, cids):
    """How things stand before this command changes them: what the reply compares against.

    `seeds` are the prerequisites a passed test-out will vouch for (a test-out on a
    subject's capstone credits the whole subject instead, after the quiz is graded).
    """
    seeds = []
    cid = quiz.get("concept")
    if quiz["kind"] == "testout" and quiz["passed"] and cur.kind(cid) != "capstone":
        seeds = placement.concept_credit_ids(state, cur, cid)
    found = session.statuses(state, cur, today)
    return {"statuses": {key: info["status"] for key, info in found.items()},
            "rows": {key: store.row(state, key) for key in cids},
            "level": gamify.level(_xp_total(state))["level"],
            "seeds": seeds,
            "projects": projects.available_ids(state, cur, today)}


def _grade_and_save(home, state, cur, quiz: typed.EitherQuiz, was, event_type, now, cids, owed=None):
    """Fold a graded quiz into the learner's state, save it all in one commit, build the reply.

    The rows of `cids` must stand as they did before the quiz; `was` is the
    snapshot the reply is compared against. Shared by `record` and `amend`.

    `owed`: this amendment is already in the history, and only the quiz's files were never
    written (quizlog.owed). `state` is then the state as it stood before that amendment (or,
    when the history cannot tell it, a copy of the state as it stands: see `amend`), and
    nothing is saved: the files are written, and the reply is the one the amendment earned.
    """
    today = clock.today(state.get("settings"), now)
    quiz_day = clock.parse_date(quiz["date"])
    kind = quiz["kind"]
    first = event_type == "quiz_record"

    earned, credited = [], None
    asked = requestlist.unquizzed(state, cur) if first else []    # before any row changes
    counted = quiz["passed"] or kind != "testout"   # a failed test-out leaves the concept as it was
    left = _left_for_later(cur, quiz) if counted and kind == "testout" else None
    if counted:
        # A passed test-out vouches for the prerequisites never started: placed, by this
        # test-out. One another test-out had already placed is not among the seeds;
        # _stand_behind notes this test-out on it.
        placement.mark(state, was["seeds"], quiz_day, quiz["quiz_id"])
        quiz["seeded"] = quiz.get("seeded", []) + was["seeds"]
        _update_concepts(state, cur, quiz, cids, quiz_day, left)
        if kind == "testout":
            credited = _credit(state, cur, quiz, was["seeds"], quiz_day)
            _stand_behind(state, cur, quiz)
            _finish_onboarding(state, quiz, credited)
        if kind == "milestone" and first:
            _count_milestone(state, quiz_day)
        earned = _award_xp(state, cur, quiz, cids, quiz_day, today, first)
    else:
        _note_failed_testout(state, cur, quiz, cids, quiz_day)
        if first:
            event_type = "testout_failed"
    _keep_tagged_mistakes(state, quiz)
    gamify.touch_streak(state, quiz_day)
    for cid in cids:
        _part(quiz, cid)["after"] = store.row(state, cid)
    quiz["xp"] = quiz.get("xp", []) + earned
    event = {"kind": kind, "percent": quiz["score"]["percent"]}
    if not counted and _testout_short(quiz):
        del event["percent"]        # "5 of 5" on a test-out too short to count is no perfect score
    badges = gamify.check_badges(state, cur, today, event=event)
    quiz["badges"] = quiz.get("badges", []) + [badge["id"] for badge in badges]
    quiz["review"] = _review(quiz)
    quiz = _whole(quiz)
    if first:
        # What the learner had asked to do next (`next`) and this quiz has met leaves the list
        # in this same save, whoever records the quiz (the command, or a replay): a test-out
        # that was taken, pass or fail, and a request on a concept this quiz was the first on.
        requestlist.drop_met(state, cur, asked, taken=quiz.get("concept") if kind == "testout" else None)

    # For a record the files go first: if the commit below fails, the pending quiz is
    # still there to be recorded again, and until it is, `amend` leaves the stray quiz
    # record alone (_refuse_unrecorded).
    # An amend is the other way round: the record file is what says a question was
    # amended, so it is written only once the commit has succeeded. When that write
    # fails, the repeated amend finds its event in the history and only writes the
    # files (`owed`), so nothing is graded or logged a second time.
    dirty = _save_files(home, cur, quiz) if first else []
    payload = _graded_payload(quiz, cids, first)
    if not first:
        payload.update(quizlog.event_fields(quiz))      # which log entry this event commits
    if owed is not None:
        if not quizlog.same_amendment(payload, owed):
            raise _owed_first(quiz, owed)       # before any file is written
        written: List[str] = []                 # saved then, and not to be saved twice
        removed: List[str] = []
    else:
        saved = store.commit(home, state, event_type, payload, now)
        written, removed = saved["dirty"], saved["removed"]
    if not first:
        dirty = _save_files(home, cur, quiz)

    reply = _reply(state, cur, quiz, was, cids, counted, earned, credited, badges, today)
    if owed is not None:
        reply["saved_earlier"] = owed["event"].get("at")
    reply["dirty"] = dirty + written
    reply["removed"] = removed
    return reply


def _update_concepts(state, cur, quiz: typed.EitherQuiz, cids, quiz_day, left):
    """Fold a counted quiz into the row of each concept in `cids` (_update_concept), keeping
    each schedule's quality in the record.

    `left`: what a passed test-out on a subject's capstone leaves for later (_left_for_later),
    or None. A concept listed there is skipped; only the sitting is noted on its row."""
    for cid in cids:
        if left and cid in left["ids"]:
            # A capstone resting on a later subject: not credited, not quizzed. The sitting
            # itself is still kept, for the daily limit and the fresh-questions check.
            row = store.row(state, cid)
            _note_testout_sat(row, quiz)
            store.set_row(state, cid, row)
            continue
        _part(quiz, cid)["quality"] = _update_concept(state, cur, quiz, cid, quiz_day)


def _graded_payload(quiz: typed.QuizRecord, cids, first) -> typed.GradedPayload:
    """What the history keeps of a graded quiz: the payload of a quiz_record, testout_failed
    or quiz_amend event (the module docstring lists its fields and who reads them). `first`
    is False for an amendment, whose payload also says which questions were amended, and why."""
    kind, score = quiz["kind"], quiz["score"]
    payload: typed.GradedPayload = {
        "quiz_id": quiz["quiz_id"], "kind": kind, "concept": quiz.get("concept"),
        "n_correct": score["correct"], "total": score["total"], "percent": score["percent"],
        "quality": quiz.get("quality"),
        "questions": [_without_empty({"id": result["id"], "verdict": result["verdict"],
                                      "pattern": result["pattern"],
                                      "set_aside": result.get("set_aside"),
                                      "not_transfer": result.get("not_transfer")})
                      for result in quiz["results"]]}
    if kind in SHEET_KINDS:
        payload["concepts"] = cids
        payload["quality"] = {cid: _part(quiz, cid).get("quality") for cid in cids}
    if not first and quiz.get("amended"):
        # The append-only log keeps why a result went up, not only that it did.
        payload["amended"] = {qid: {"basis": change["basis"], "was": change["was"]}
                              for qid, change in quiz["amended"].items()}
    return payload


def _note_failed_testout(state, cur, quiz: typed.EitherQuiz, cids, quiz_day):
    """A failed test-out changes nothing about where the concept stands, but what it showed
    is kept: the diagnosed mistakes go on the concept's row (on a capstone's test-out, a
    question that names the concept it tests puts its mistake on that concept, by
    _keep_tagged_mistakes, and the rest stay in the quiz record), and the row counts the
    day's test-outs and remembers this one, in `last_testout` and `quiz_ids`, so its
    questions are not served again. The same when a correction grades it again, which
    counts nothing twice; a correction that leaves it too short to count has first taken
    the sitting off the row (_restore_testout_sat), and it is noted here as it now stands."""
    for cid in cids:
        row = store.row(state, cid)
        _note_testout_sat(row, quiz)
        if cur.kind(cid) != "capstone":
            row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid)), row["mistakes"])
        store.set_row(state, cid, row)


def _note_testout_sat(row, quiz: typed.EitherQuiz):
    """Keep a test-out that did not become a quiz on the concept's row (a failed one, or a
    pass on a capstone left for later): the day's count, and the quiz itself in
    `last_testout` and `quiz_ids`. Counted once however often it is called for one quiz.

    A test-out too short to count (_testout_short) is kept in `last_testout` and in
    `short_testouts` (the newest QUIZ_IDS_KEPT of them), not in `quiz_ids`: it is not
    counted against the day, so a fresh one can follow at once, and it is not one of the
    test-outs the growing wait counts (session's testout_reopens reads `quiz_ids` and
    `testouts`). Its questions are still not asked again, now or once a later test-out is
    the row's last: the fresh-questions check reads `short_testouts` too (_row_quiz_ids).
    This is the one place that says whether a sitting counts against the day and the wait;
    quiz new and the reply's promise read what it leaves, through session.testout_waits."""
    if _testout_short(quiz):
        row["last_testout"] = quiz["quiz_id"]
        row["short_testouts"] = _newest_first(quiz["quiz_id"], row.get("short_testouts"))
        return
    if row.get("last_testout") != quiz["quiz_id"]:
        row["testouts"] = session.count_one_more(row.get("testouts"), quiz["date"])
    row["last_testout"] = quiz["quiz_id"]
    row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])


def _with_quiz(row, quiz_id):
    """The row's `quiz_ids` with this quiz put first: the newest QUIZ_IDS_KEPT quizzes on the
    concept, which quiz new checks a new quiz against. A row from before the list was kept
    starts it from its last quiz and last test-out."""
    earlier = row.get("quiz_ids")
    if not isinstance(earlier, list):
        earlier = [row.get("last_quiz"), row.get("last_testout")]
    return _newest_first(quiz_id, earlier)


def _newest_first(quiz_id, earlier):
    """`quiz_id` put first on a row's list of quiz ids (`quiz_ids`, `short_testouts`), once,
    and the list cut to its newest QUIZ_IDS_KEPT. What is not a quiz id is dropped, and a
    list the row does not have yet starts here."""
    earlier = earlier if isinstance(earlier, list) else []
    ids = [quiz_id] + [qid for qid in earlier if isinstance(qid, str) and qid and qid != quiz_id]
    return ids[:QUIZ_IDS_KEPT]


def _own(quiz: typed.EitherQuiz, cid, pairs: Optional[List[Tuple[typed.Question, typed.Result]]] = None):
    """The (question, result) pairs of a quiz that are about `cid` itself: on a capstone's
    test-out, a question that names another concept (its concept_id) is that concept's."""
    pairs = _pairs(quiz, cid) if pairs is None else pairs
    return [(q, result) for q, result in pairs if q.get("concept_id") in (None, cid)]


def _keep_tagged_mistakes(state, quiz: typed.EitherQuiz):
    """On a capstone's test-out a question may name the concept it tests (its concept_id).
    Each wrong answer on such a question is kept as a mistake on that concept, pass or fail,
    so the concept's next lesson or quiz can start from it. quiz["tagged"] keeps each such
    concept's mistakes before and after, so an amendment can take them back."""
    if quiz["kind"] in SHEET_KINDS:
        return
    own = quiz.get("concept")
    by_concept: Dict[str, List[Tuple[typed.Question, typed.Result]]] = {}
    for q, result in _pairs(quiz):
        tagged = q.get("concept_id")
        if tagged and tagged != own:
            by_concept.setdefault(tagged, []).append((q, result))
    if not by_concept:
        return
    kept = quiz.setdefault("tagged", {})
    for cid, pairs in by_concept.items():
        row = store.row(state, cid)
        before = row["mistakes"]
        row["mistakes"] = store.merge_mistakes(_mistakes(quiz, pairs), row["mistakes"])
        kept[cid] = {"before": before, "after": row["mistakes"]}
        store.set_row(state, cid, row)


def _take_back_tagged_mistakes(state, quiz: typed.QuizRecord):
    """Undo _keep_tagged_mistakes before an amended quiz is graded again; mistakes noted on
    those concepts since are kept."""
    for cid, part in (quiz.get("tagged") or {}).items():
        _restore_mistakes_of(state, quiz["quiz_id"], cid, part)


def _finish_onboarding(state, quiz: typed.EitherQuiz, credited):
    """A test-out passed before placement places the learner as a placement would, so it
    finishes onboarding: placement counts as skipped, and can still be taken later to add
    more. The record says which test-out did it."""
    onboarding = state.get("onboarding") or {}
    if onboarding.get("complete"):
        placed = onboarding.get("placement")
        if isinstance(placed, dict) and placed.get("by_testout") == quiz["quiz_id"]:
            # This same test-out, graded again by an amendment: count what this grading placed
            # (nothing, unless an earlier amendment had taken its placements back).
            placed["seeded"] = int(placed.get("seeded") or 0) + int((credited or {}).get("n") or 0)
        return
    state["onboarding"] = {"complete": True, "placement": {
        "date": quiz["date"], "correct": 0, "total": 0, "passed": [], "rung": 0,
        "seeded": int((credited or {}).get("n") or 0), "skipped": True,
        "by_testout": quiz["quiz_id"]}}


def _left_for_later(cur, quiz: typed.EitherQuiz):
    """For a test-out on a subject's capstone: what the pass does not credit because it rests
    on a later subject ({"ids", "titles", "waits_for"}), or None."""
    cid = quiz.get("concept")
    if not cid or cur.kind(cid) != "capstone":
        return None
    left = placement.subject_left_out(cur, cid)
    return left if left["ids"] else None


def _credit(state, cur, quiz: typed.EitherQuiz, seeds, quiz_day):
    """What a passed test-out placed as unverified: {"n", "by_domain"}. On a subject's
    capstone, the whole subject and everything beneath it (placement.credit_subject)."""
    cid = quiz["concept"]
    if cur.kind(cid) == "capstone":
        # Each row names the test-out that placed it, so a later check can say so.
        got = placement.credit_subject(state, cur, cid, quiz_day, by=quiz["quiz_id"])
        quiz["subject_credit"] = cur.domain(cid)
        left = placement.subject_left_out(cur, cid)
        if left["ids"]:
            quiz["left_for_later"] = left
    else:
        by_domain: Dict[str, int] = {}
        for sid in seeds:
            by_domain[cur.domain(sid)] = by_domain.get(cur.domain(sid), 0) + 1
        got = {"n": len(seeds), "by_domain": by_domain}
    if got["n"]:
        kept = quiz.setdefault("credited", {"n": 0, "by_domain": {}})
        kept["n"] += got["n"]
        for domain, n in got["by_domain"].items():
            kept["by_domain"][domain] = kept["by_domain"].get(domain, 0) + n
    return got


def _stand_behind(state, cur, quiz: typed.EitherQuiz):
    """A passed test-out vouches for a set of concepts, and places those of them never
    started (placement.mark, _credit). One of them that an earlier test-out had already placed
    changes in nothing but this: the row's `seeded_also` gains this quiz's id, after the
    `seeded_by` that names the test-out that placed it.

    The two fields together name every passed test-out the placement rests on. That is what
    lets a correction take one of them back soundly: a placement stands while at least one
    passed test-out that granted it still stands (_take_back_placements). A row the
    placement check placed is left alone: a placement check is never taken back."""
    cid, quiz_id = quiz["concept"], quiz["quiz_id"]
    if cur.kind(cid) == "capstone":
        # Everything the pass would place on a record with nothing in it yet.
        vouched = placement.subject_credit_ids({}, cur, cid)
    else:
        vouched = [aid for aid in cur.ancestors(cid) if cur.domain(aid) == cur.domain(cid)]
    for aid in vouched:
        row = store.row(state, aid)
        also = list(row.get("seeded_also") or [])
        if (row["seeded"] and _by_a_testout(row.get("seeded_by")) and row["seeded_by"] != quiz_id
                and quiz_id not in also):
            row["seeded_also"] = also + [quiz_id]
            store.set_row(state, aid, row)


def _by_a_testout(seeded_by):
    """Does a row's `seeded_by` name a test-out's quiz record (a quiz id), and not the
    placement check or a subject credit that names none?"""
    return isinstance(seeded_by, str) and seeded_by.startswith("q-")


def _update_concept(state, cur, quiz: typed.EitherQuiz, cid, quiz_day):
    """The quiz's effect on one concept: window, mastery, ONE schedule update, mistakes,
    `recent`, `retries` (on a retry), `checked_on` (on a check), `last_quiz` and, the first
    time it is completed, `completed_on`.

    Returns the schedule's quality.
    """
    row = store.row(state, cid)
    # A second quiz on this concept the same day (or any retry) uses up the retry the plan
    # offers today (RETRIES_OFFERED_PER_DAY); it never stops another quiz.
    repeat = quiz["kind"] == "retry" or row.get("last_attempt") == quiz["date"]
    # Completed by an earlier quiz (a row from before quizzes kept the date): the day
    # it was completed is not known, so none is made up.
    done_before = row["attempts"] > 0 and _status(state, cur, cid, quiz_day) == "completed"
    mine = _pairs(quiz, cid)
    right = [result["verdict"] == "correct" for _q, result in mine]
    window = row["window"]
    for (q, result), correct in zip(mine, right):
        window = mastery.push_window(window, correct, _as_transfer(q, result))
    new_mastery = mastery.composite(window)
    fields, quality = _schedule_update(row, quiz, right, quiz_day, new_mastery)
    row.update(fields)
    row["window"] = window
    row["mastery"] = new_mastery
    row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid, mine)), row["mistakes"])
    entry = {"date": quiz["date"], "kind": quiz["kind"], "percent": _score(mine)["percent"],
             "quiz_id": quiz["quiz_id"]}
    if quiz["kind"] != "milestone":
        # The passing score's verdict, which the percent alone cannot always tell (a mixed
        # sheet's share may pass with one slip); the plan and the brief read it to decide
        # on a refresh. A milestone's two questions are not a pass or a fail.
        entry["passed"] = _passed_on(quiz, cid)
    session.push_recent(row, entry)
    if quiz["kind"] == "check":
        # Kept on the row itself, so the one-check-a-day rule never depends on how many
        # quizzes `recent` still remembers (session.checked_on reads it).
        row["checked_on"] = quiz["date"]
    if repeat:
        # Counted on the row itself, so the retry offer never depends on how
        # many quizzes `recent` still remembers.
        row["retries"] = session.count_one_more(row.get("retries"), quiz["date"])
    row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])   # before last_quiz, which it may start from
    row["last_quiz"] = quiz["quiz_id"]
    store.set_row(state, cid, row)
    if (not row.get("completed_on") and not done_before
            and _status(state, cur, cid, quiz_day) == "completed"):
        row["completed_on"] = quiz["date"]
        store.set_row(state, cid, row)
    return quality


def _schedule_update(row, quiz: typed.EitherQuiz, right, quiz_day, new_mastery):
    """(the row's new schedule fields, the schedule's quality) from the one rule that applies,
    both of them the schedule module's: sm2.update_milestone for a concept's share of a
    milestone sheet, sm2.update_etta2 after every other quiz.

    `right` says, answer by answer, whether the concept's counted answers were right, and
    `new_mastery` is the mastery those answers give."""
    if quiz["kind"] == "milestone":
        return sm2.update_milestone(row, all(right), quiz_day, new_mastery)
    return sm2.update_etta2(row, sum(right), len(right), quiz.get("felt"),
                            quiz_day, new_mastery, share=quiz["kind"] == "mixed")


def _mistakes(quiz: typed.EitherQuiz, pairs: List[Tuple[typed.Question, typed.Result]]):
    """These wrong answers as stored mistakes, answered ones before blanks, transfer misses first.
    Each names the quiz and the question it comes from ("source"), which is how a correction
    or a relabel finds it again on the concept's row (_without_the_quiz, _move_mistake)."""
    wrong = [(q, result) for q, result in pairs if result["verdict"] != "correct"]
    # Answered before blank; among them a transfer miss first (store.merge_mistakes keeps
    # the first example of a pattern).
    wrong.sort(key=lambda pair: (pair[1]["learner_answer"] == grading.BLANK, not _as_transfer(*pair)))
    return [_without_empty({
        "date": quiz["date"],
        "q": _clip(q["prompt"], C.MISTAKE_Q_MAX_CHARS),
        "a": _clip(result["learner_answer"], C.MISTAKE_ANSWER_MAX_CHARS),
        "correct": _clip(result["correct_answer"] or SEE_RUBRIC, C.MISTAKE_ANSWER_MAX_CHARS),
        "pattern": result["pattern"],
        "note": _clip(result["note"], C.MISTAKE_NOTE_MAX_CHARS),
        "transfer": _as_transfer(q, result),
        "source": {"quiz": quiz["quiz_id"], "q": q["id"]}}) for q, result in wrong]


def _count_milestone(state, quiz_day):
    """Note a recorded milestone review in the state: its day, and one more on the count
    (a count that cannot be read starts again from 0)."""
    record = state.get("milestones") if isinstance(state.get("milestones"), dict) else {}
    count = record.get("count")
    count = int(count) if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
    state["milestones"] = {"last": quiz_day.isoformat(), "count": count + 1}


def _award_xp(state, cur, quiz: typed.EitherQuiz, cids, quiz_day, today, first):
    """XP this quiz earns, given after the rows are updated. Every grant is guarded in the
    state (award flags, review_xp_date, the milestone only on record), so grading again
    never repeats one."""
    day = quiz_day.isoformat()
    kind = quiz["kind"]
    earned = []
    for cid in cids:
        if kind in QUIZ_XP_KINDS:
            earned.append(gamify.award_once_concept(state, cid, "q", C.QUIZ_XP, "quiz:" + cid, day))
        if kind in REVIEW_XP_KINDS:
            earned.append(gamify.award_review(state, cid, _part(quiz, cid)["before"],
                                              _passed_on(quiz, cid), day))
        if _status(state, cur, cid, today) == "completed":
            earned.append(gamify.award_once_concept(state, cid, "m", C.MASTERED_XP, "mastered:" + cid, day))
            earned.extend(gamify.check_completions(state, cur, cid, today))
    if kind == "milestone" and first:
        earned.append(gamify.award(state, C.MILESTONE_XP, "milestone", day))
    return [grant for grant in earned if grant]


# --- the reply -----------------------------------------------------------------------------

def _reply(state, cur, quiz: typed.QuizRecord, was, cids, counted, earned, credited, badges, today):
    """The reply of `quiz record` and `quiz amend`: the state after the grading, compared
    with the snapshot `was` taken before it.

    The keys are set in the order the tutor reads them: the quiz and its score; each
    concept's outcome (_outcome: spread over the top level for a quiz on one concept, listed
    under "concepts" for a sheet); what a test-out placed, or gave back; XP and a new level;
    the concepts and projects that opened, and the concepts that closed; badges; a
    milestone's count; what comes next and the day's minutes; and last "say", the sentences
    for the learner, which are written from the keys above."""
    now_status = {key: info["status"] for key, info in session.statuses(state, cur, today).items()}
    unlocked, relocked = _opened_and_closed(cur, was["statuses"], now_status)
    outcomes = [_outcome(state, cur, quiz, was, cid, now_status, counted, today) for cid in cids]

    reply = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": _concept_ref(quiz),
             "title": quiz["title"], "score": quiz["score"], "passed": quiz["passed"],
             "review": _brief_review(quiz)}
    bare = [q["id"] for q, result in _pairs(quiz)
            if result["verdict"] == "incorrect" and result["learner_answer"] != grading.BLANK
            and not result["pattern"] and not result["note"]]
    if bare:
        # Recorded, not refused (a refusal would invite an invented label), but said.
        reply["undiagnosed"] = {"ids": bare, "next_step": UNDIAGNOSED_HINT}
    if quiz["kind"] in SHEET_KINDS:
        reply["concepts"] = outcomes
    elif outcomes:
        mine = outcomes[0]
        for key in ("mastery", "schedule", "gate", "outlook", "retry", "struggle", "missed_twice_today"):
            if key in mine:
                reply[key] = mine[key]
    if quiz["kind"] == "testout" and counted:
        reply["credited"] = credited
        if credited and credited["n"]:
            # How many were placed, on a subject's capstone as on any other concept.
            reply["seeded"] = credited["n"]
    if was.get("taken_back"):
        # An amendment turned a passed test-out into a fail: how many placements went with it.
        reply["taken_back"] = was["taken_back"]
    reply["xp"] = earned
    level = gamify.level(_xp_total(state))
    if level["level"] != was["level"]:
        reply["level"] = level
    reply["unlocked"] = [_ref(cur, cid) for cid in unlocked]
    if relocked:
        reply["relocked"] = [_ref(cur, cid) for cid in relocked]
    reply["projects_unlocked"] = projects.unlocked_by(was["projects"], state, cur, today)
    reply["badges"] = badges
    if quiz["kind"] == "milestone":
        info = session.milestone(state, cur, today)
        reply["milestone"] = {"count": (state.get("milestones") or {}).get("count"),
                              "next_on": info["next_on"]}
    reply["next_up"] = session.next_up(state, cur, today, exclude=cids)
    reply.update(today_minutes(state, today))
    if quiz["kind"] in SHEET_KINDS:
        text = _say_sheet(quiz, outcomes, today, reply.get("milestone"))
    else:
        text = _say(state, cur, quiz, outcomes[0], counted, credited, reply.get("relocked", []),
                    reply.get("next_up"), was, today)
    reply["say"] = text + _say_news(reply)
    return reply


def _opened_and_closed(cur, before, now_status):
    """(the concepts that were locked and can now be started, the concepts that were open
    and are now locked), each in course order. `before` and `now_status` give each
    concept's status before and after the grading; a concept `before` does not know is in
    neither list."""
    unlocked = [cid for cid in cur.ids()
                if before.get(cid) == "locked" and now_status[cid] in ("available", "in_progress")]
    relocked = [cid for cid in cur.ids()
                if before.get(cid) not in (None, "locked") and now_status[cid] == "locked"]
    return unlocked, relocked


def today_minutes(state, today):
    """{"minutes_today", "goal_met"}: about how long the learner has studied today, and
    whether that reaches the daily goal (then next_up is for next time, or now by choice)."""
    minutes = store.minutes_on(state, today.isoformat() if hasattr(today, "isoformat") else today)
    goal = int((state.get("settings") or {}).get("daily_goal_minutes") or C.GOAL_DEFAULT)
    return {"minutes_today": minutes, "goal_met": minutes >= goal}


def _outcome(state, cur, quiz: typed.QuizRecord, was, cid, now_status, counted, today):
    """Where one concept stands after the quiz: mastery, schedule, gate, retry, outlook,
    struggle."""
    row = store.row(state, cid)
    pairs = _pairs(quiz, cid)
    status_before, status_after = was["statuses"].get(cid), now_status[cid]
    cleared = status_after == "completed"
    before_row = was["rows"][cid]
    out = {"id": cid, "title": cur.meta(cid)["title"], "score": _score(pairs),
           "passed": _passed_on(quiz, cid),
           "mastery": {"before": _shown(before_row["mastery"], status_before == "completed"),
                       "after": _shown(row["mastery"], cleared),
                       "status_before": status_before, "status_after": status_after}}
    if counted:
        out["mastery"]["why"] = _mastery_why(quiz, cid, before_row, row, status_before == "completed",
                                             cleared, pairs)
        out["schedule"] = {"quality": _part(quiz, cid).get("quality"), "interval_days": row["interval"],
                           "next_review": row["due"]}
        if quiz["kind"] == "milestone":
            out["schedule"]["ease"] = row["ease"]
    gate = {"cleared": cleared,
            "newly": cleared and (status_before != "completed" or before_row["attempts"] == 0),
            "mastery": _shown(row["mastery"], cleared)}
    if not cleared:
        gate["why"] = _gate_why(row, counted, bool(was.get("taken_back")))
    out["gate"] = gate
    look = mastery.outlook(row["window"], cleared) if counted and not cleared else None
    if look is not None:
        out["outlook"] = look
    out["retry"] = _retry(state, cur, cid, today, look)
    struggle = session.struggling(state, cur, cid, today)
    if struggle["flag"]:
        out["struggle"] = struggle
    if counted and session.missed_twice_today(row, today):
        out["missed_twice_today"] = True
    return out


def _retry(state, cur, cid, today, look):
    """The short retry: {"available", "n", "n_transfer", "needs_transfer", "can_complete"},
    and "best" while the concept is not complete.

    From mastery.outlook: n and n_transfer are the fewest questions in a new setting a
    perfect retry needs to complete the concept (four questions if that can do it, else
    five); when no retry can complete it today, the retry is practice of four questions,
    one of them in a new setting. "best" is the mastery a perfect retry of that mix gives.
    Whether one is offered is session.retry_available's rule, which the plan's next_up and
    the resume line also follow: never after a check that did not hold up."""
    out = {"available": session.retry_available(state, cur, cid, today),
           "n": C.QUIZ_KINDS["retry"][0], "n_transfer": 0, "needs_transfer": False, "can_complete": False}
    if look is not None:
        out.update({"n": look["retry"]["n"], "n_transfer": look["retry"]["n_transfer"],
                    "needs_transfer": look["retry"]["n_transfer"] >= 1,
                    "can_complete": look["retry"]["completes"], "best": look["retry"]["best"]})
    return out


def _mastery_why(quiz: typed.QuizRecord, cid, before_row, row, was_complete, cleared,
                 pairs: List[Tuple[typed.Question, typed.Result]]):
    """One sentence on why mastery moved as it did: what the quiz added to the last
    WINDOW answers and what dropped out of them. After an amendment, `before_row` is the
    row as the first grading left it, and the sentence says the correction replaced it."""
    added = len(pairs)
    added_right = sum(1 for _q, result in pairs if result["verdict"] == "correct")
    old = list((_part(quiz, cid).get("before") or before_row)["window"])[-C.WINDOW:]
    new = list(row["window"])[-C.WINDOW:]
    dropped = max(0, len(old) + added - len(new))
    before = mastery.percent_shown(before_row["mastery"], was_complete)
    after = mastery.percent_shown(row["mastery"], cleared)
    if quiz.get("amended"):
        return ("With the correction, this quiz counts %d answers (%d right), so mastery %s%s." % (
            added, added_right, _moved(before, after), _lowering_rise(quiz, cid, new, before, after)))
    if not old:
        source = "an estimate from placement" if before_row.get("seeded") else "not yet measured"
        return ("Mastery was %s; these are your first %d answers on it (%d right), so it is now %d%%."
                % (source, added, added_right, after))
    moved = _moved(before, after)
    if dropped:
        left_right = sum(1 for answer in old[:dropped] if answer & mastery.CORRECT_BIT)
        return ("This quiz added %d answers (%d right) and %d older answers left your last %d (%d right), "
                "so mastery %s." % (added, added_right, dropped, C.WINDOW, left_right, moved))
    reason = ""
    if after < before and any(_as_transfer(q, r) and r["verdict"] != "correct" for q, r in pairs):
        reason = ("; the missed question in a new setting counts again in the quarter of mastery "
                  "that is about new settings")
    return ("This quiz added %d answers (%d right). Nothing has dropped out of your last %d yet%s, "
            "so mastery %s." % (added, added_right, C.WINDOW, reason, moved))


def _lowering_rise(quiz: typed.QuizRecord, cid, window, before, after):
    """The clause that says why mastery rose after a correction that leaves a right answer
    out or counts a question as an ordinary one (LOWERING_BASES): the window is
    left with fewer answers in a new setting than are scored on their own
    (MIN_TRANSFER_ROWS), so mastery follows the plain share right. "" in every other case."""
    lowered = any(result.get("set_aside") or result.get("not_transfer")
                  for _q, result in _pairs(quiz, cid, every=True))
    left = sum(1 for answer in window if answer & mastery.TRANSFER_BIT)
    if after <= before or not lowered or left >= C.MIN_TRANSFER_ROWS:
        return ""
    if left == 0:
        return "; no answer in a new setting is left, so mastery follows the plain share of answers right"
    return ("; only %d answer%s in a new setting %s left, too few to score on %s own, so mastery follows "
            "the plain share of answers right" % (left, "" if left == 1 else "s", "is" if left == 1 else "are",
                                                  "its" if left == 1 else "their"))


def _moved(before, after):
    """"rose from 71% to 73%", "fell from ...", or "stayed at 73%" (whole percents)."""
    if after > before:
        return "rose from %d%% to %d%%" % (before, after)
    if after < before:
        return "fell from %d%% to %d%%" % (before, after)
    return "stayed at %d%%" % after


def _gate_why(row, counted, taken_back=False):
    """One short sentence on why the concept is not complete yet."""
    if taken_back:
        return "With the correction the test-out is not a pass, so it is back where it was before the test-out."
    if not counted:
        return "The test-out was not passed, so nothing about it has changed."
    return "Mastery is %d%%, and %d%% completes the topic: %s." % (
        mastery.percent_shown(row["mastery"], False), _percent(C.GATE), _why_phrase(row))


def _why_phrase(row):
    """The end of _gate_why's sentence: what the concept's mastery rests on (how many of its
    recent answers were right, or that there are too few of them yet) and how the answers
    in a new setting went, said first when they are what holds it back."""
    window = list(row["window"])[-C.WINDOW:]
    n = len(window)
    right = sum(1 for answer in window if answer & mastery.CORRECT_BIT)
    if n < C.MIN_EVIDENCE_ROWS:
        return ("it rests on %d answers so far, and it takes %d before it can count as complete"
                % (n, C.MIN_EVIDENCE_ROWS))
    transfer = [answer for answer in window if answer & mastery.TRANSFER_BIT]
    transfer_right = sum(1 for answer in transfer if answer & mastery.CORRECT_BIT)
    counts = "it counts your recent answers on it across quizzes, and %d of the last %d were right" % (right, n)
    if n and len(transfer) >= C.MIN_TRANSFER_ROWS and transfer_right / len(transfer) < right / n:
        return ("%s; questions that use the idea in a new setting are where it slips (%d of the last %d right)"
                % (counts, transfer_right, len(transfer)))
    if len(transfer) == 1:
        counts += ", and the one in a new setting was %s" % ("right" if transfer_right else "missed")
    elif transfer and transfer_right == len(transfer):
        counts += ", and all %d in a new setting" % len(transfer)
    elif transfer:
        counts += ", and %d of the %d in a new setting" % (transfer_right, len(transfer))
    return counts


def _score_said(score):
    """"9 of 10 right", and "(partial credit on question 10)" when a written answer counted
    wrong earned part of its credit."""
    said = "%d of %d right" % (score["correct"], score["total"])
    partial = [str(item["question"]) for item in score.get("partial_credit") or []
               if item["counted"] == "wrong"]
    if partial:
        said += " (partial credit on question%s %s)" % ("" if len(partial) == 1 else "s", _names(partial))
    return said


def _say(state, cur, quiz: typed.QuizRecord, outcome, counted, credited, relocked, next_item, was, today):
    """One or two honest sentences about what the result means, in the learner's terms.

    True to the gate: a pass that does not complete the concept says why and
    offers the short retry now or the review when it comes back."""
    title = quiz["title"]
    said = _score_said(quiz["score"])
    needed = _percent(C.PASS_FRACTION)
    if not counted and _testout_short(quiz):
        one = sum(1 for result in quiz["results"] if result.get("set_aside")) == 1
        said = ("%s, but a test-out needs %d answers that count and this one has %d with %s set aside, so"
                % (said, C.QUIZ_KINDS["testout"][1], quiz["score"]["total"], _set_aside_said(quiz, one)))
        if was.get("taken_back"):
            return _say_taken_back(said, title, None, was["taken_back"])
        # When, by the function quiz new refuses on: the sentence is not worked out from
        # the score here while quiz new reads the row (C413).
        opens = session.testout_waits(state, cur, quiz["concept"], today)
        return ("%s it is not a pass. Nothing has changed: %s stays where it was in the course. A fresh "
                "test-out on it can be taken %s, with new questions."
                % (said, title, _when(opens, today) if opens else "right away"))
    if not counted and was.get("taken_back"):
        return _say_taken_back(said, title, needed, was["taken_back"])
    if not counted:
        text = ("%s - not enough to test out of %s (%d%% needed). Nothing has changed: it stays "
                "where it was in the course." % (said, title, needed))
        opens = session.testout_waits(state, cur, quiz["concept"], today)
        if opens:
            text += " Another test-out on it opens %s, with new questions." % _when(opens, today)
        return text
    back = _comes_back(title, outcome["schedule"]["next_review"], today)
    gate = outcome["gate"]
    if quiz["kind"] == "check":
        return _say_check(state, cur, quiz, outcome, said, relocked, next_item, was, today)
    if quiz.get("left_for_later") and quiz["passed"]:
        return _say_left_for_later(cur, quiz, said, credited)
    later = _retry_offer(title, outcome["retry"], _when(outcome["schedule"]["next_review"], today))
    if not quiz["passed"]:
        return _say_not_passed(title, said, needed, outcome, back, later, today)
    if gate["cleared"]:
        text = "%s - a pass, and %s %s complete. %s." % (
            said, title, "is now" if gate["newly"] else "stays", back)
    else:
        text = "%s - a pass, but %s is not complete yet. %s %s" % (said, title, gate["why"], later)
    if credited and credited["n"]:
        if quiz.get("subject_credit"):
            text += " " + _credited_sentence(cur, credited)
        else:
            text += " %d earlier %s now marked as placed (not yet verified by a quiz)." % (
                credited["n"], "concept is" if credited["n"] == 1 else "concepts are")
    return text


def _say_not_passed(title, said, needed, outcome, back, later, today):
    """A quiz under the passing score: where mastery stands against the gate, then the way
    on. `back` says when the review comes (_comes_back) and `later` offers the retry
    (_retry_offer); after two misses on one day the advice of _two_misses_advice replaces both.

    Such a quiz can still complete the topic (6 of 8 with both questions in a new setting
    right is 81%), so a cleared gate says "is now complete" or "stays complete" by the
    gate's "newly", as a pass does in _say, and the first of the two gives the reason."""
    gate = outcome["gate"]
    text = "%s, under the %d%% passing score for one quiz." % (said, needed)
    if gate["cleared"] and gate["newly"]:
        text += " %s is now complete: its mastery is %d%%, and %d%% completes the topic." % (
            title, mastery.percent_shown(gate["mastery"], True), _percent(C.GATE))
    elif gate["cleared"]:
        text += " %s stays complete: its mastery is %d%%." % (
            title, mastery.percent_shown(gate["mastery"], True))
    else:
        text += " The topic completes when its mastery reaches %d%%; it is %d%% now." % (
            _percent(C.GATE), mastery.percent_shown(gate["mastery"], False))
    if outcome.get("missed_twice_today"):
        return text + " " + _two_misses_advice(title, _when(outcome["schedule"]["next_review"], today))
    return text + " " + (back + "." if gate["cleared"] else later)


def _say_taken_back(said, title, needed, taken_back):
    """A passed test-out that a correction turned into a fail: what went back with it.
    `needed` is None when the correction left too few answers to count (`said` then
    already says so)."""
    if needed is None:
        text = "%s with the correction it is no longer a pass. %s goes back to where it was before the " \
               "test-out" % (said, title)
    else:
        text = ("%s - not enough to test out of %s (%d%% needed), so with the correction it is no longer a "
                "pass. %s goes back to where it was before the test-out" % (said, title, needed, title))
    n, kept = taken_back["n"], taken_back["kept"]
    if n:
        text += ", and the %d %s it had marked as placed %s no longer placed" % (
            n, "concept" if n == 1 else "concepts", "is" if n == 1 else "are")
    text += "."
    if kept:
        text += " %d placed %s quizzed since %s own result." % (
            kept, "concept" if kept == 1 else "concepts", "keeps its" if kept == 1 else "keep their")
    backed = taken_back.get("backed") or 0
    if backed:
        text += " %d %s placed, because another test-out that was passed also covers %s." % (
            backed, "concept stays" if backed == 1 else "concepts stay", "it" if backed == 1 else "them")
    return text


def _set_aside_said(quiz: typed.QuizRecord, one):
    """The questions a quiz leaves out of its count, in the learner's words, by the reason
    they were set aside (grading.SET_ASIDE). `one`: the sentence is about a single question."""
    reasons = {result["set_aside"] for result in quiz["results"] if result.get("set_aside")}
    plural = "" if one else "s"
    if reasons == {"invalid"}:
        return "the question%s whose answer key was wrong" % plural
    if "invalid" in reasons:
        return "the questions that repeated an earlier one or had a wrong answer key"
    return "the repeated question%s" % plural


def _say_check(state, cur, quiz: typed.QuizRecord, outcome, said, relocked, next_item, was, today):
    """A check of a placed concept: it held up; or it was passed but is an answer short of
    the evidence a completed concept needs (a short retry settles it); or the concept
    needs teaching (no retry)."""
    title, cid = quiz["title"], quiz["concept"]
    who = _placed_by(cur, was["rows"][cid].get("seeded_by"), today)
    if outcome["gate"]["cleared"]:
        return "%s - %s holds up, so %s was right about it. %s." % (
            said, title, who, _comes_back(title, outcome["schedule"]["next_review"], today))
    row = store.row(state, cid)
    if session.check_short(row):
        short = C.MIN_EVIDENCE_ROWS - len(row["window"][-C.WINDOW:])
        text = ("%s - nothing here says %s was wrong about %s, but with %s set aside "
                "the check is %d answer%s short of the %d it takes to count it as complete. %s"
                % (said, who, title, _set_aside_said(quiz, short == 1), short, "" if short == 1 else "s",
                   C.MIN_EVIDENCE_ROWS,
                   _retry_offer(title, outcome["retry"], _when(outcome["schedule"]["next_review"], today))))
        if relocked:
            text += " Until then %s wait%s." % (_names([item["title"] for item in relocked]),
                                               "s" if len(relocked) == 1 else "")
        return text
    text = "%s - %s needs some work: %s counted it as known, but this check says otherwise." % (said, title, who)
    if relocked:
        builds = _names([item["title"] for item in relocked])
        one = len(relocked) == 1
        text += (" You'll want %s first, because %s %s on it, so %s until it is learned."
                 % (title, builds, "builds" if one else "build", "that waits" if one else "those wait"))
    else:
        text += " You'll want it solid before anything builds on it."
    if session.failed_check(row):
        text += " If we stop here, %s comes back as a lesson next time." % title
    else:       # its lesson was given before the check
        text += " If we stop here, %s comes back next time, re-taught before it is quizzed again." % title
    begun = [did for did in cur.dependents(cid)
             if store.row(state, did)["attempts"] == 0
             and (store.row(state, did).get("lesson_started") or store.row(state, did).get("lesson_done"))]
    if begun:
        return text + " Next time: a short lesson on %s first, then the quiz on %s you started." % (
            title, cur.meta(begun[0])["title"])
    if next_item and next_item.get("id") == cid:
        return text         # its lesson, said above; another quiz on it now is not the way on
    return text + _next_sentence(next_item, today)


NEXT_PHRASES = {"new": "a lesson on %s", "continue": "back to the lesson on %s",
                "finish_lesson": "finishing the lesson on %s", "take_quiz": "the quiz on %s",
                "check": "a quick check of %s", "relearn": "a lesson on %s",
                "review": "a review of %s", "retry": "a short retry on %s",
                "testout": "the test-out on %s"}


def _next_sentence(item, today):
    """" Next: a lesson on Limits." from a queue item, with its day when it is not today."""
    if not item:
        return ""
    text = " Next: " + NEXT_PHRASES.get(item.get("kind"), "%s") % item["title"]
    if item.get("on") and clock.days_between(today, item["on"]):
        text += ", " + _when(item["on"], today)
    return text + "."


def _placed_by(cur, seeded_by, today):
    """Who counted a placed concept as known: "placement", "the Trigonometry Capstone
    test-out on Monday, January 4" (from the test-out's quiz id), or, for a row from before
    this was kept, "placement or a test-out"."""
    if seeded_by == placement.BY_PLACEMENT:
        return "placement"
    match = re.match(r"^q-(\d{4})(\d{2})(\d{2})-\d{6}-(.+?)(-\d+)?$", str(seeded_by or ""))
    if match and cur.has(match.group(4)):
        day = "%s-%s-%s" % match.group(1, 2, 3)
        return "%s %s" % (curriculum.the(cur.meta(match.group(4))["title"] + " test-out"), _when(day, today))
    return "placement or a test-out"


def _credited_sentence(cur, credited):
    """What a passed capstone test-out placed, by subject: "34 concepts are now marked as
    placed (not yet verified by a quiz), all in Linear Algebra"."""
    by_domain = sorted(((domain, n) for domain, n in (credited.get("by_domain") or {}).items() if n),
                       key=lambda pair: cur.domain_rank(pair[0]))
    text = "%d %s now marked as placed (not yet verified by a quiz)" % (
        credited["n"], "concept is" if credited["n"] == 1 else "concepts are")
    if len(by_domain) == 1:
        return text + ", all in %s." % _subject_name(cur, by_domain[0][0])
    if by_domain:
        return text + ": %s." % _names(["%d in %s" % (n, _subject_name(cur, domain)) for domain, n in by_domain])
    return text + "."


def _say_left_for_later(cur, quiz: typed.QuizRecord, said, credited):
    """A passed capstone test-out on a subject part of which rests on a later subject."""
    left = quiz["left_for_later"]
    text = "%s - a pass." % said
    if credited and credited["n"]:
        text += " " + _credited_sentence(cur, credited)
    later = [_subject_name(cur, domain) for domain in left["waits_for"]]
    titles = [title for cid, title in zip(left["ids"], left["titles"]) if cur.kind(cid) != "capstone"]
    text += (" %s %s for %s: %s, and the capstone itself, %s left for later and taught once %s "
             "is in place." % (_names(titles), "waits" if len(titles) == 1 else "wait", _names(later),
                               "it" if len(titles) == 1 else "they", "is" if len(titles) == 1 else "are",
                               _names(later)))
    return text


def _subject_name(cur, domain):
    """A subject's display name; its id when the curriculum gives it none."""
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry.get("display_name") or domain
    return domain


def _retry_offer(title, retry, when):
    """The way on for a concept not complete yet: never "nothing to do", and never a hint
    that the learner has to stop for the day. There is no daily limit on quizzes; the
    review that comes back later is as well as another go now, not instead of it. The
    offer says honestly whether a perfect retry would complete the concept."""
    review = "%s also comes back for a short review %s." % (title, when)
    if not retry["available"]:
        return "Another quiz now is fine if you'd like one, with fresh questions, and " + review
    k = retry["n_transfer"]
    focus = ""
    if k:
        focus = " (%s using the idea in a new setting)" % (
            "one of them" if k == 1 else "%s of them" % _word(k))
    if retry["can_complete"]:
        return ("A short %d-question retry%s is available now if you'd like another go: %d of %d on it would "
                "complete %s. %s" % (retry["n"], focus, retry["n"], retry["n"], title, review))
    text = ("A short %d-question retry%s is available now as practice, but even a perfect one cannot "
            "complete %s today" % (retry["n"], focus, title))
    if retry.get("best") is not None:
        text += ": it would bring mastery to about %d%%, so it would still need its next review" % (
            mastery.percent_shown(retry["best"], False))
    return text + ". " + review


def _word(n):
    """A small count in words ("two"), a larger one in digits."""
    return WORD_NUMBERS[n] if 0 <= n < len(WORD_NUMBERS) else str(n)


def _two_misses_advice(title, when):
    """After the second miss in a row on a concept the same day: advice, not a lock. A third
    try right away rarely helps, so suggest another way in, and leave the choice open."""
    return ("That is two misses on %s today, and a third try right away rarely helps: it "
            "usually means it needs explaining a different way, not more tries. We could go "
            "through it again from a different angle, take a break, or switch to something else "
            "for a while and come back to it. Your choice: another quiz now is fine too, with "
            "fresh questions, and %s also comes back for a short review %s."
            % (title, title, when))


def _say_sheet(quiz: typed.QuizRecord, outcomes, today, milestone):
    """A mixed or milestone sheet: what held up, what held up but is no longer complete,
    and what needs another look. "Everything held up" only when nothing failed and
    nothing fell from complete. A concept that was complete and is not any more is always
    said to be no longer complete, with its mastery, whatever its score (_say_news then
    names the topics that wait on it again)."""
    said = _score_said(quiz["score"])
    if quiz["kind"] == "milestone":
        count = (milestone or {}).get("count")
        text = "%s on the milestone review%s." % (said, " (number %d)" % count if count else "")
    else:
        text = "%s on the mixed review." % said
    passed = [item for item in outcomes if item["passed"]]
    fell = [item for item in passed
            if item["mastery"]["status_before"] == "completed" and not item["gate"]["cleared"]]
    held = [item["title"] for item in passed if item not in fell]
    slipped = [item for item in outcomes if not item["passed"]]
    # A share that passes with one slip still held up, but the slip is named (MIXED_SHARE_SLIPS).
    slips = [item["title"] for item in passed
             if quiz["kind"] == "mixed" and item not in fell
             and item["score"]["correct"] < item["score"]["total"]]
    slip_text = " (one slip on %s)" % _names(slips) if slips else ""
    if not slipped and not fell:
        return text + " Everything held up%s." % slip_text
    if held:
        text += " Held up: %s%s." % (_names(held), slip_text)
    if fell:
        # A milestone's two questions are not a pass or a fail, so it does not say "passed".
        text += " %s, but no longer complete: %s." % (
            "Answered right" if quiz["kind"] == "milestone" else "Passed",
            _names([_fell_note(quiz, item, today) for item in fell]))
    if slipped:
        text += " Needs another look: %s." % _names([_slipped_note(item, today) for item in slipped])
    return text


def _slipped_note(item, today):
    """"Linear Equations (1 of 2, back tomorrow)": a concept whose part of the sheet was
    not a pass. When it was complete and these answers took its mastery under the gate, the
    note says so: "(1 of 2; no longer complete: mastery 76%, under the 80% it needs; back
    tomorrow)"."""
    score, when = item["score"], _when(item["schedule"]["next_review"], today)
    if item["mastery"]["status_before"] == "completed" and not item["gate"]["cleared"]:
        return ("%s (%d of %d; no longer complete: mastery %d%%, under the %d%% it needs; back %s)"
                % (item["title"], score["correct"], score["total"],
                   mastery.percent_shown(item["gate"]["mastery"], False), _percent(C.GATE), when))
    return "%s (%d of %d, back %s)" % (item["title"], score["correct"], score["total"], when)


def _fell_note(quiz: typed.QuizRecord, item, today):
    """"The Coordinate Plane (mastery 79%; back tomorrow; it needs a right answer in a new
    setting)": a concept whose share passed but whose mastery fell under the gate."""
    note = "%s (mastery %d%%; back %s" % (item["title"], mastery.percent_shown(item["gate"]["mastery"], False),
                                          _when(item["schedule"]["next_review"], today))
    if any(_as_transfer(q, r) and r["verdict"] != "correct" for q, r in _pairs(quiz, item["id"])):
        note += "; it needs a right answer in a new setting"
    return note + ")"


def _say_news(reply):
    """What else changed: concepts opened or closed, projects, a new level, badges, and a
    module or subject bonus earned mostly on placed concepts."""
    text = ""
    if reply.get("unlocked"):
        text += " Unlocked: %s." % _names([item["title"] for item in reply["unlocked"]])
    if reply.get("relocked") and reply.get("taken_back"):
        text += " Locked again: %s." % _names([item["title"] for item in reply["relocked"]])
    elif reply.get("relocked") and reply["kind"] != "check":
        text += " Waiting again until this is solid: %s." % _names([item["title"] for item in reply["relocked"]])
    for grant in reply.get("xp") or []:
        reason = str(grant.get("reason") or "")
        placed, of = grant.get("placed"), grant.get("of")
        if (reason.startswith(("module:", "domain:")) and isinstance(placed, int) and isinstance(of, int)
                and placed * 2 > of):
            text += " %s bonus for %s: %d of its %d concepts are placed, not yet checked." % (
                "Module" if reason.startswith("module:") else "Subject", grant.get("title") or reason.split(":", 1)[1],
                placed, of)
    if reply.get("projects_unlocked"):
        opened = [item["title"] for item in reply["projects_unlocked"]]
        text += " New %s open: %s." % ("project" if len(opened) == 1 else "projects", _names(opened))
    if reply.get("level"):
        text += " Level %d: %s." % (reply["level"]["level"], reply["level"]["title"])
    if reply.get("badges"):
        earned = [badge["name"] for badge in reply["badges"]]
        text += " %s earned: %s." % ("Badge" if len(earned) == 1 else "Badges", _names(earned))
    return text


def _names(items):
    """"A, B and C" (at most UNLOCKED_SAID_MAX names, then "and N more")."""
    items = list(items)
    shown, rest = items[:UNLOCKED_SAID_MAX], len(items) - UNLOCKED_SAID_MAX
    if rest > 0:
        return "%s and %d more" % (", ".join(shown), rest)
    if len(shown) == 1:
        return shown[0]
    return "%s and %s" % (", ".join(shown[:-1]), shown[-1])


def _when(day, today):
    """"today", "tomorrow", "yesterday" or "on Monday, January 11", in English whatever the
    computer's language; a date more than DATE_WITH_YEAR_AFTER_DAYS away also names its year."""
    date = clock.parse_date(day) if not hasattr(day, "isoformat") else day
    days = clock.days_between(today, date) if date is not None else None
    if days is None or days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    text = "on %s, %s %d" % (WEEKDAYS[date.weekday()], MONTHS[date.month - 1], date.day)
    if abs(days) > DATE_WITH_YEAR_AFTER_DAYS:
        text += ", %d" % date.year
    return text


def _comes_back(title, due, today):
    """"Limit Laws comes back for review on Monday, January 11"."""
    return "%s comes back for review %s" % (title, _when(due, today))


# --- what the learner sees ---------------------------------------------------------------

def review(home, quiz_id, cur=None):
    """The learner-facing review of a recorded quiz, as it was stored. For a mixed or
    milestone sheet, "concepts" gives each topic's own outcome (_shares, with its title when
    `cur` is given), which is what the record reply said of it; the sheet's own "passed"
    compares the whole sheet with the passing score and decides nothing, in this reply as
    in the record reply."""
    quiz = store.load_quiz_record(home, quiz_id)
    return _without_empty({"quiz_id": quiz["quiz_id"], "kind": quiz["kind"],
                           "concept": _concept_ref(quiz), "title": quiz.get("title"),
                           "concepts": _shares(quiz, cur) or quiz.get("concepts"), "date": quiz["date"],
                           "score": quiz["score"], "passed": quiz["passed"],
                           "review": quiz["review"]})


def _review(quiz: typed.EitherQuiz) -> List[typed.ReviewEntry]:
    """One entry per question. The key's answer appears only for a wrong objective answer.
    A question left out of the count, or counted as an ordinary question, says so."""
    entries = []
    for q, result in _pairs(quiz, every=True):
        wrong = result["verdict"] != "correct"
        entry = {"id": q["id"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
                 "figure": q.get("figure"),
                 "verdict": result["verdict"], "your_answer": result["learner_answer"],
                 "counted": _counted_note(result)}
        if wrong and q["type"] != "free_response":
            entry["correct_answer"] = result["correct_answer"]
        entry["feedback"] = result["feedback"]
        if wrong:
            # As in the app: without feedback from the tutor, the question's own explanation serves.
            entry["feedback"] = result["feedback"] or grading.explanation_feedback(q)
            entry["pattern"] = result["pattern"]
        entries.append(_without_empty(entry))
    return entries


def _brief_review(quiz: typed.QuizRecord) -> List[typed.ReviewEntry]:
    """The review as the record reply gives it: a question the key marked right, that no one
    judged or overrode, is listed by id and verdict only (the tutor wrote it and has the
    learner's answer); everything else in full. The stored record and `quiz review` keep
    every entry whole."""
    short = {}
    for q, result in _pairs(quiz):
        if (result["verdict"] == "correct" and q["type"] != "free_response"
                and not result.get("overridden") and not result.get("feedback")
                and not result.get("not_transfer")):
            short[q["id"]] = _without_empty({"id": q["id"], "concept_id": q.get("concept_id"),
                                             "verdict": "correct"})
    return [short.get(entry["id"], entry) for entry in quiz["review"]]


def _save_files(home, cur, quiz: typed.QuizRecord):
    """Write the learner's readable report and, beside it, the quiz record. Returns both
    paths, the record's first.

    The record is written last, because it is what says that a question was amended or
    relabeled: whichever write fails, the record on file is still the earlier one, so the
    repeated command writes both files again (for a correction or a relabel that the
    history already holds, quizlog.owed finds it, and the `owed` branch of _grade_and_save
    or of _relabel writes the files and saves nothing a second time)."""
    report_path = store.quiz_record_path(quiz.get("quiz_id"))[:-len(".json")] + ".md"
    depth = report_path.count("/")
    report = store.write_text(home, report_path, _report(quiz, "../" * depth, cur))
    return store.save_quiz_record(home, quiz) + [report]


def _report(quiz: typed.QuizRecord, to_home="", cur=None) -> str:
    """The learner's copy of a recorded quiz, as markdown. Every result is a word, never a
    color or a symbol alone. `to_home` leads from the report's folder back to the home,
    for the figures' links; `cur` gives a sheet's topics their titles."""
    score = "**Score: %d of %d right (%d%%)**" % (quiz["score"]["correct"], quiz["score"]["total"],
                                                  quiz["score"]["percent"])
    # A sheet has no pass of its own (its "passed" is the whole sheet against the passing score,
    # which decides nothing), so its report names none and gives each topic's outcome instead.
    if quiz["kind"] != "placement" and quiz["kind"] not in SHEET_KINDS:
        score += " - " + ("Pass" if quiz["passed"] else "Not a pass yet")
    title = "Quiz: " + quiz["title"] if quiz.get("concept") else quiz["title"]
    parts = ["# " + title,
             "%s \u00b7 %s quiz \u00b7 %s" % (quiz["date"], quiz["kind"], quiz["quiz_id"]),
             score]
    if quiz["kind"] in SHEET_KINDS:
        parts.append(SHEET_HAS_NO_PASS[quiz["kind"]])
        shares = _shares(quiz, cur)
        if shares:
            parts.append("\n".join(_share_line(share) for share in shares))
    if quiz["score"].get("partial_credit"):
        parts.append(_partial_credit_line(quiz["score"]["partial_credit"]))
    for number, (q, result) in enumerate(_pairs(quiz, every=True), start=1):
        parts.extend(_report_question(quiz, number, q, result, to_home))
    return "\n\n".join(parts) + "\n"


def _share_line(share):
    """The report's line for one topic of a sheet (_shares): "- Linear Equations: 2 of 3
    right - passed" on a mixed review, and no word about passing on a milestone, which has
    no passing score. Said of the topic's own questions only: whether the topic is still
    complete depends on its mastery, which the report does not hold."""
    line = "- %s: %d of %d right" % (share.get("title") or share["id"], share["score"]["correct"],
                                     share["score"]["total"])
    if "passed" in share:
        line += " - " + ("passed" if share["passed"] else "not passed yet")
    return line


def _report_question(quiz: typed.QuizRecord, number, q: typed.Question, result: typed.Result, to_home):
    """The report's paragraphs for one question, in order: heading with the verdict, prompt,
    figure, options, the learner's answer, then whatever applies of the right answer, the
    explanation, the tutor's feedback, the pattern to watch, and how the result was counted,
    amended or relabeled. The explanation was written with the answer key, so for an answer
    credited because that key was wrong (_key_was_wrong) a line saying so stands in its place.
    A question left out because its key was wrong ("set_aside": "invalid") gets a line of its
    own there, and "Not counted" for its verdict: the key's "Correct" is what was wrong."""
    parts = []
    correct = result["verdict"] == "correct"
    invalid = result.get("set_aside") == "invalid"
    verdict = "Not counted" if invalid else "Correct" if correct else "Incorrect"
    heading = "## Question %d - %s" % (number, verdict)
    if result.get("set_aside"):
        heading += " (%s)" % grading.SET_ASIDE[result["set_aside"]]
    parts.append(heading)
    parts.append(q["prompt"])
    figure = q.get("figure")
    if isinstance(figure, dict) and figure.get("path"):
        parts.append("![Figure for question %d](%s%s)" % (number, to_home, figure["path"]))
        if figure.get("table"):
            parts.append(figure["table"])
    if q.get("options"):
        parts.append("\n".join("- %s) %s" % (option["id"], option["text"]) for option in q["options"]))
    parts.append("**Your answer:** " + result["learner_answer"])
    if not correct and result["correct_answer"]:
        parts.append("**Correct answer:** " + result["correct_answer"])
    if invalid:
        parts.append(INVALID_LINE)
    elif correct and _key_was_wrong(quiz, q["id"]):
        parts.append(KEY_WAS_WRONG_LINE)
    elif q["explanation"]:
        parts.append("**Explanation:** " + q["explanation"])
    if result["feedback"]:
        parts.append("**Feedback:** " + result["feedback"])
    if result["pattern"]:
        watch = result["pattern"].replace("_", " ")
        if result["note"]:
            watch += " - " + result["note"]
        parts.append("**Pattern to watch:** " + watch)
    if result.get("not_transfer"):
        parts.append("**Note:** %s, not one in a new setting." % grading.NOT_TRANSFER_NOTE.capitalize())
    change = (quiz.get("amended") or {}).get(q["id"])
    if change and change["basis"] in LOWERING_BASES:
        parts.append("**Amended:** after a second look, %s." % AMEND_BASES[change["basis"]])
    elif change:
        parts.append("**Amended:** result raised after a second look (%s)." % AMEND_BASES[change["basis"]])
    relabel = (quiz.get("relabeled") or {}).get(q["id"])
    if relabel:
        parts.append("**Relabeled:** the mistake was first labeled %s; %s." % (
            (relabel["was"].get("pattern") or "without a pattern").replace("_", " "), relabel["reason"]))
    return parts


def _key_was_wrong(quiz: typed.QuizRecord, qid):
    """Whether the tutor credited this question's answer with the basis "key_error": by a
    correction ("amended"), or at first grading, by an override or by its verdict on an
    answer the checker could not read, whose basis only the record's log keeps
    (quizlog.override_basis). The tutor gives that basis for a wrong key and for an
    ambiguous question alike. A record whose log is gone does not count: the log alone
    holds the basis."""
    change = (quiz.get("amended") or {}).get(qid)
    if change and change["basis"] == "key_error":
        return True
    return quizlog.override_basis(quiz, qid) == "key_error"


def _counted_note(result: typed.Result):
    """How an answer was counted when not as usual (the review's "counted"), else None."""
    if result.get("set_aside"):
        return grading.SET_ASIDE[result["set_aside"]]
    if result.get("not_transfer"):
        return grading.NOT_TRANSFER_NOTE
    return None


def _partial_credit_line(partial_credit):
    """The report's line on written answers that earned part of their credit."""
    each = ["question %d earned %s of its credit (counted as %s)" % (
        item["question"], _credit_shown(item["score"]), item["counted"]) for item in partial_credit]
    return ("Partial credit: %s. A written answer counts as right from %s. Partial credit shows how much of "
            "its credit an answer earned; it does not change the count or the pass."
            % ("; ".join(each), _decimal(C.FREE_RESPONSE_PASS)))


def _decimal(value):
    """0.5 as "0.5", 0.75 as "0.75", 1.0 as "1"."""
    return ("%.2f" % value).rstrip("0").rstrip(".")


def _credit_shown(score):
    """A written answer's score as the report shows it: to two decimal places (_decimal),
    but never as a mark it did not reach. 0.699 and 16/23 round to 0.7, the very number the
    line's next sentence says counts as right, so they read "just under 0.7"; 0.999 rounds to
    1, all of the credit, and reads "just under 1". Nor as none of it: only a score above 0
    is listed as partial credit (_score), so one that rounds to 0 reads "just over 0", never
    "earned 0 of its credit" under the words "Partial credit". Display only: the decision is
    made on the whole number (grading.apply_judgment), and the score's "partial_credit" keeps
    it as it was sent."""
    shown = float(_decimal(score))
    for mark in (C.FREE_RESPONSE_PASS, 1):
        if score < mark <= shown:
            return "just under %s" % _decimal(mark)
    if score > 0 >= shown:
        return "just over 0"
    return _decimal(score)


def _as_sent(value, limit=80):
    """A value the tutor sent, as a refusal names it: as JSON ("correct", true, null,
    ["hard"]), which is what the tutor wrote, never as Python writes it ('correct', True,
    None); cut to `limit` characters."""
    return _clip(json.dumps(value), limit)


def _score_named(score):
    """A written answer's score as a refusal names it to the tutor: to two decimal places
    when that is the very number ("0.60"), and in full when it is not (0.699 as "0.699", not
    "0.70", which would name a score under the passing one as the passing one)."""
    short = "%.2f" % score
    return short if float(short) == float(score) else repr(float(score))


# --- amend -------------------------------------------------------------------------------

def amend(home: str, state, cur, quiz_id, changes, now):
    """Correct a recorded quiz and work its effect out again, or relabel a mistake.

    A correction raises a result the key or the first judging got wrong
    (key_error, equivalent_answer, regrade), leaves a right answer out of the
    count (repeat: it repeated an earlier question; invalid: the question or
    its answer key was wrong, so the credit counts neither way), or corrects a
    question's label whatever its answer was (not_transfer: it did not really
    use the idea in a new setting, so it counts as an ordinary question). Only a
    concept's most recent quiz can be corrected, each question once. On a
    sheet, the concepts whose questions change are worked out again, and each
    of them must not have been quizzed since. XP already given is never taken
    back; XP the corrected result earns is given. A passed test-out that a
    correction turns into a fail gives back what it placed
    (_take_back_placements), and the reply's "taken_back" says how much.

    A relabel (basis "relabel") changes only the error pattern of a wrong
    answer, on any recorded quiz still on file, once per question: see _relabel.

    A placement check takes neither: its credit is provisional, and what it got
    wrong is put right by a test-out, or by teaching and quizzing the concept.

    Either way the change is kept as it was sent, in the record's log, and its
    event says which log entry it committed (quizlog.add, quizlog.event_fields).
    """
    quiz = store.load_quiz_record(home, quiz_id)
    _refuse_unrecorded(home, state, quiz_id)
    if quiz.get("kind") == "placement" or not _touched(quiz):
        raise EttaError("E_AMEND_TOO_LATE", "A placement check cannot be corrected or relabeled.",
                        "If the learner knows a concept placement did not credit, offer a test-out: "
                        "quiz new CONCEPT --kind testout. If placement credited a concept they do not "
                        "know, teach that concept and quiz it (lesson start CONCEPT, then quiz new CONCEPT "
                        "--kind standard): that quiz's result replaces the placement. Nothing was changed.")
    if not quizlog.has_log(quiz):
        raise _no_log(quiz_id)
    named = _by_question(changes, quiz["questions"], "changes")
    _refuse_unsaveable(named)
    relabels = [qid for qid, change in named.items()
                if isinstance(change, dict) and change.get("basis") == RELABEL]
    if relabels and len(relabels) != len(named):
        raise _bad_amend("A relabel changes no result, so it is sent on its own, not with a correction.")
    # A change that was saved while the quiz's files could not be written is finished first,
    # by the same command sent again: it writes the files and saves nothing a second time.
    # A command that decides anything else, another score for the same question included,
    # is another change, and waits its turn.
    owed = quizlog.owed(home, quiz)
    if owed is not None:
        if not quizlog.same_command(quiz, owed, "relabeled" if relabels else "amended", named):
            raise _owed_first(quiz, owed)
        # The words that went with the change then (a feedback, a note, a reason) are
        # the ones the history holds, so they are the ones the files are given.
        named = copy.deepcopy(owed["changes"])
    elif not store.replaying():
        # A change that is new. One that was already accepted (an owed one, or one brought
        # in from another copy of the record) is taken as it was sent then.
        _refuse_unread_change_keys(named)
        _refuse_unmeant_changes(quiz, named)
    if relabels:
        return _relabel(home, state, cur, quiz, named, now, owed)
    if owed is not None:
        earlier = store.state_before(home, owed["event"]["seq"])
        now = clock.parse_iso(owed["event"].get("at")) or now
        if earlier is None:
            # The history here does not reach back far enough to rebuild the state as it
            # stood before the amendment (a working copy that holds part of it). The state
            # as it stands already holds the amendment, so the files are worked out from a
            # copy of it, which is thrown away: saving again would log the amendment twice.
            state = copy.deepcopy(state)
            _as_saved(quiz, owed["event"])
        else:
            state = earlier
    cids, untouched = _concepts_to_amend(state, cur, quiz, quiz_id, named, in_time=owed is not None)
    was_a_pass = quiz["kind"] == "testout" and bool(quiz.get("passed"))
    amended = _amend_results(quiz, named, now)
    _refuse_empty(quiz, "E_BAD_AMEND")
    _set_score(quiz)
    quizlog.add(quiz, quizlog.AMEND, named, clock.iso(now))
    today = clock.today(state.get("settings"), now)
    was = _snapshot(state, cur, quiz, today, cids)
    _take_back_tagged_mistakes(state, quiz)
    for cid in cids:
        if untouched:
            _restore_testout_sat(state, quiz, cid)
            _restore_mistakes(state, quiz, cid)
        else:
            _restore(state, quiz, cid)
            # A test-out that counted as a failed sitting before a correction made it a pass
            # is still on the row as that sitting, which _restore leaves there.
            _restore_testout_sat(state, quiz, cid)
    if was_a_pass and not quiz["passed"]:
        was["taken_back"] = _take_back_placements(state, quiz, cids)
    out = _grade_and_save(home, state, cur, quiz, was, "quiz_amend", now, cids, owed)
    out["amended"] = amended
    return out


def _no_log(quiz_id):
    """The refusal of a correction or a relabel of a quiz whose record does not hold its
    log (quizlog.has_log): what the tutor sent when the quiz was recorded. Every record
    this engine writes holds it, so the file was changed by hand or damaged. The change is
    not worked out another way (returned, for the caller to raise)."""
    return EttaError("E_AMEND_TOO_LATE",
                     "The record of %s does not hold the log of what was sent when it was recorded "
                     "(its file was changed or damaged), so the quiz cannot be corrected or "
                     "relabeled." % quiz_id,
                     "Explain the correction to the learner instead; the next quiz on the concept "
                     "records where they stand. Nothing was changed.")


def _refuse_unrecorded(home, state, quiz_id):
    """E_BAD_AMEND when this quiz is still the quiz in progress and is not in the learner's
    record: `quiz record` wrote its record file and then could not save (_grade_and_save
    writes a recording's files first). That file is a grading the history never took, so it
    is not corrected or relabeled; `quiz record`, sent again, writes it anew. A copy in
    progress left over from a quiz that did reach the record (_in_record) is no obstacle."""
    pending = _pending(home)
    if pending is not None and pending.get("quiz_id") == quiz_id and not _in_record(home, state, pending):
        raise EttaError("E_BAD_AMEND",
                        "The first grading of %s was not saved: the quiz is still waiting to be recorded, "
                        "so there is nothing to correct yet." % quiz_id,
                        "Run quiz record again first (quiz submit with no file shows the judging lists "
                        "again). Then send this change. Nothing was changed.")


def _refuse_unsaveable(changes):
    """E_BAD_AMEND when the changes hold a value that cannot be written as JSON: in a file,
    a number that is not finite (1e999, NaN), in any field, used or not.

    The changes are kept as they were sent, in the event and in the quiz's record. The
    record file is written after the save and takes no such number, so the change would be
    saved and its file never written: every later change to the quiz would then be refused
    for good. Checked before anything is worked out."""
    for qid, change in changes.items():
        try:
            json.dumps(change, allow_nan=False)
        except (TypeError, ValueError):
            raise EttaError("E_BAD_AMEND",
                            "The change to %s holds a number that cannot be saved: NaN, or one too large "
                            "to be a number (such as 1e999)." % qid,
                            "Write every number in the changes file as an ordinary number and send it "
                            "again. Nothing was changed.")


def _known_basis(basis):
    """True when `basis` is one of AMEND_BASES. A value that is not text (a list, where a
    changes file was written wrongly) is none of them, and is not looked up."""
    return isinstance(basis, str) and basis in AMEND_BASES


def _refuse_unread_change_keys(changes):
    """Refuse (E_BAD_AMEND) changes that hold a key `quiz amend` does not read, naming every
    one: a misspelled "feedback" or "note" would otherwise be dropped without a word, and a
    question is corrected or relabeled only once, so the words could not be sent again.
    `changes` is {question id: change}. A change with no basis that is known is left to
    the refusal that asks for one."""
    unread = []
    for qid, change in changes.items():
        if not isinstance(change, dict) or not _known_basis(change.get("basis")):
            continue
        for key in change:
            if key not in (RELABEL_KEYS if change["basis"] == RELABEL else CORRECTION_KEYS):
                meant = CHANGE_KEY_MEANT.get(key)
                unread.append('%s "%s"%s' % (qid, key, ' (write "%s")' % meant if meant else ""))
    if unread:
        raise EttaError("E_BAD_AMEND",
                        "These changes hold keys that are not read: %s." % ", ".join(unread),
                        "A correction holds only: %s. A relabel holds only: %s. Correct the names and "
                        "send the changes again. Nothing was changed."
                        % (", ".join(CORRECTION_KEYS), ", ".join(RELABEL_KEYS)))


def _refuse_unmeant_changes(quiz: typed.QuizRecord, changes) -> None:
    """Refuse (E_BAD_AMEND) a correction that _amend_results would apply as something other
    than it says, where until now nothing was said. A question is corrected once, so what
    the change had meant could not be sent again.

    - "feedback" that is not text: it was dropped, and the earlier feedback with it.
    - A basis of LOWERING_BASES changes neither the verdict nor the score, so a "verdict"
      or a "score" beside it must be the one the answer has: "not_transfer" with "verdict":
      "correct" on a missed question was taken as the label's correction alone.
    - Any other basis, on a question that is not a written answer: only "verdict" is read,
      so a "score" that is no score, or that counts as incorrect beside "verdict":
      "correct" (_said), is refused. On a written answer _amend_results compares the two.

    `changes` is {question id: change}. A change with no basis that is known is left to the
    refusal that asks for one, and a relabel has its own keys. As with a judgment
    (_refuse_unmeant_judgments), null says nothing, and the check is for a change that is
    new: one the history already holds is applied as it was read then."""
    kinds = {q["id"]: q["type"] for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    for qid, change in changes.items():
        if not isinstance(change, dict) or not _known_basis(change.get("basis")) or change["basis"] == RELABEL:
            continue
        feedback, score = change.get("feedback"), change.get("score")
        if feedback is not None and not isinstance(feedback, str):
            raise _bad_amend('%s: "feedback" takes only text, not %s.' % (qid, _as_sent(feedback)))
        result = results[qid]
        if change["basis"] in LOWERING_BASES:
            given, stands = [], result["verdict"]
            if change.get("verdict") not in (None, result["verdict"]):
                given.append('"verdict": %s' % _as_sent(change["verdict"], 40))
            if score is not None and not (grading.usable_score(score) and float(score) == result["score"]):
                given.append('"score": %s' % _as_sent(score, 40))
                stands += ", score %s" % _score_named(result["score"])
            if given:
                raise EttaError("E_BAD_AMEND",
                                "%s: basis %s changes neither the verdict nor the score, and the change gives "
                                "%s for an answer that stands as %s."
                                % (qid, change["basis"], " and ".join(given), stands),
                                "A question is corrected only once, so send the one change that is meant: a "
                                "correction that raises the result (basis key_error, equivalent_answer or "
                                'regrade) without this basis, or this basis with "verdict" and "score" left '
                                "out. Nothing was changed.")
        elif kinds[qid] != "free_response" and score is not None:
            if not grading.usable_score(score):
                raise _bad_amend('%s: "score" takes only a number from 0 to 1, not %s.'
                                 % (qid, _as_sent(score, 40)))
            said = _said(change)
            if len({verdict for _words, verdict in said}) > 1:
                raise EttaError("E_BAD_AMEND",
                                "%s: its change says two things: %s." % (qid, ", and ".join(
                                    words for words, _verdict in said)),
                                '%s is not a written answer, so only its "verdict" is read: leave "score" '
                                "out, or send no change for it if the answer is wrong. Nothing was changed."
                                % qid)


def _concepts_to_amend(state, cur, quiz: typed.QuizRecord, quiz_id, named, in_time=False):
    """(the concepts a correction to the questions `named` grades again, whether the quiz
    left its concept's row untouched), or E_AMEND_TOO_LATE when a later quiz stands in the way.

    On a sheet: the planned concepts whose questions change, each of which must still have
    this quiz as its last. Otherwise the quiz's own concept, which must still have this quiz
    as its last, or have been left untouched by it (_left_row_untouched): then only the
    mistakes it added are taken back before it is graded again.

    `in_time`: the correction is already in the history and only its files are owed, so it
    was in time when it was saved, and nothing that happened since refuses it."""
    if quiz["kind"] in SHEET_KINDS:
        concept_of = {q["id"]: q.get("concept_id") for q in quiz["questions"]}
        cids = [cid for cid in _touched(quiz) if any(concept_of[qid] == cid for qid in named)]
        late = [cid for cid in cids if store.row(state, cid).get("last_quiz") != quiz_id]
        if late and not in_time:
            raise EttaError("E_AMEND_TOO_LATE",
                            "%s %s been quizzed since %s, so %s part can no longer be amended."
                            % (_names(["%s (%s)" % (cur.meta(cid)["title"], cid) for cid in late]),
                               "has" if len(late) == 1 else "have", quiz_id,
                               "its" if len(late) == 1 else "their"),
                            "Explain the correction to the learner; the next quiz or review on the concept "
                            "records where they really stand.")
        return cids, False
    cids = _touched(quiz)
    row = store.row(state, cids[0])
    untouched = _left_row_untouched(quiz, quiz_id, row)
    if row.get("last_quiz") != quiz_id and not untouched and not in_time:
        raise EttaError("E_AMEND_TOO_LATE",
                        "%s is not the most recent quiz on its concept, so it can no longer be amended."
                        % quiz_id,
                        "Explain the correction to the learner; the next quiz or review on the concept "
                        "records where they really stand.")
    return cids, untouched


def _left_row_untouched(quiz: typed.QuizRecord, quiz_id, row):
    """Is this a test-out that did not become a quiz on its concept's row, and is still the
    newest test-out on it?

    A failed test-out left no trace on the concept, so it can still be amended for as long as
    the concept has not been quizzed since. A capstone test-out whose capstone rests on a
    later subject credited the rest of the subject but did not touch the capstone either.
    Either way only the newest test-out on the concept stands: one sat since (it is the row's
    last_testout) closes this one to amendment, as a later quiz does. A row with no
    last_testout is from before a capstone left for later kept its test-out."""
    return (quiz["kind"] == "testout" and row.get("attempts") == 0
            and (not quiz["passed"] or bool(quiz.get("left_for_later")))
            and row.get("last_testout") in (None, quiz_id))


def _as_saved(quiz: typed.QuizRecord, event):
    """Bring the record's copies of the rows after the quiz up to how a saved correction left
    them, from the patch of its event (a patch holds each changed row whole).

    Only for an owed correction whose state before it cannot be rebuilt (see `amend`): the
    correction is then worked out from the state as it stands, which already holds it. Taking
    the quiz off a row (_restore) tells what was noted since the quiz by the record's "after"
    copy, so that copy has to say what the saved correction left on the row, not what the
    grading before it left. What that pass cannot work out again, since the state already
    holds it, is what the correction earned and placed: the record's "xp", "badges",
    "seeded" and "credited" stay as they were before it."""
    patch = event.get("patch") if isinstance(event.get("patch"), dict) else {}
    concepts = patch.get("concepts")
    rows = concepts if isinstance(concepts, dict) else {}
    for cid in _touched(quiz):
        part = _part(quiz, cid)
        if isinstance(rows.get(cid), dict) and isinstance(part.get("after"), dict):
            part["after"] = store.row({"concepts": rows}, cid)
    for cid, kept in (quiz.get("tagged") or {}).items():
        if isinstance(rows.get(cid), dict) and isinstance(kept, dict) and isinstance(kept.get("after"), list):
            kept["after"] = store.row({"concepts": rows}, cid)["mistakes"]


def records_behind(home):
    """The recorded quizzes whose record file is behind the history (quizlog.owed), for
    `doctor`: [{"quiz_id", "questions", "change", "saved_at"}], oldest change first. A quiz
    whose record file is not in this folder is left out: a working copy holds only the
    quiz records it needs, and that is no fault."""
    behind = []
    for quiz_id, events in quizlog.logged_changes(home).items():
        try:
            quiz = store.load_quiz_record(home, quiz_id)
        except EttaError:
            continue
        owed = quizlog.owed_among(quiz, events)
        if owed is not None:
            behind.append({"quiz_id": quiz_id, "questions": owed["ids"],
                           "change": "relabel" if owed["key"] == "relabeled" else "correction",
                           "saved_at": owed["event"].get("at")})
    return sorted(behind, key=lambda item: str(item["saved_at"]))


def _owed_first(quiz: typed.QuizRecord, owed):
    """The refusal of any other change while a saved one still waits for its files."""
    payload = owed["event"]["payload"]
    if owed["key"] == "relabeled":
        labels = {item.get("id"): item.get("now") for item in payload.get("relabeled") or []
                  if isinstance(item, dict)}
        what = "; ".join("%s, relabeled as %s" % (qid, labels.get(qid)) for qid in owed["ids"])
        kind = "relabel"
    else:
        bases = payload.get("amended") or {}
        sent = owed.get("changes") or {}
        what = "; ".join("%s, basis %s%s" % (qid, (bases.get(qid) or {}).get("basis"), _score_sent(sent.get(qid)))
                         for qid in owed["ids"])
        what += "; the result became %s of %s, %s%%" % (payload.get("n_correct"), payload.get("total"),
                                                       payload.get("percent"))
        kind = "correction"
    return EttaError("E_BAD_AMEND",
                     "A %s to %s was saved at %s (%s), but the quiz's record file could not be written "
                     "then, so that file is behind the learner's record."
                     % (kind, quiz["quiz_id"], owed["event"].get("at"), what),
                     "Send that same %s again first, on its own and exactly as it was sent then: it "
                     "writes the quiz's record and report and saves nothing a second time. Then send "
                     "any other change. Nothing was changed." % kind)


def _score_sent(change: Optional[typed.Change]):
    """", score 0.75" for a saved correction that gave a written answer a score, so the
    refusal says what to send again; nothing for any other change, or where the saved event
    holds no change for the question (None). The score is named in full (0.875, not 0.88):
    only that very number is taken for the saved correction."""
    score = change.get("score") if isinstance(change, dict) else None
    if not grading.usable_score(score):
        return ""
    number = cast(float, score)         # usable_score: a number, and not a bool
    short = _decimal(number)
    return ", score %s" % (short if float(short) == float(number) else repr(float(number)))


def _take_back_placements(state, quiz: typed.QuizRecord, cids):
    """A passed test-out that a correction turned into a fail (a right answer set aside, as a
    repeat or for a wrong key): take back what the pass did beyond its own concept's row,
    which the caller has already put back as it stood before the quiz. Changes `state` and
    `quiz` only.

    - A placement stands while at least one passed test-out that granted it still stands.
      So this test-out is struck from every row that names it (`seeded_by`, the test-out
      that placed the row, and `seeded_also`, the passed test-outs that vouched for it
      afterward: _stand_behind). A concept another of them still stands behind stays
      placed, and `seeded_by` names that one from now on. A concept left with none goes
      back to not placed, unless it has been quizzed since: that one keeps its own result,
      and its row names no test-out any more, which is how _restore knows, should that
      quiz be taken off the row later, that the placement under it is gone
      (_placement_is_gone).
    - The quiz record drops what the pass credited, so it reads as the failed test-out it
      now is, and a later correction that makes it a pass again counts afresh.
    - If this test-out finished onboarding, onboarding stays finished, as after
      `placement skip` (a placement check can still be taken), with nothing placed.
    - The concept's row no longer names this quiz as its last quiz, and keeps the sitting
      as a failed test-out does (_note_testout_sat), for the daily limit and the
      fresh-questions check.

    XP and badges already given stay, as after any amendment. Returns {"n": how many
    placements were taken back, "kept": how many placed concepts were quizzed since}, and
    "backed": how many stay placed because another passed test-out stands behind them,
    when there are any.
    """
    quiz_id = quiz["quiz_id"]
    taken = kept = backed = 0
    for cid in list(state.get("concepts") or {}):
        row = store.row(state, cid)
        placed_it = bool(row["seeded"]) and row.get("seeded_by") == quiz_id
        also = list(row.get("seeded_also") or [])
        others = [other for other in also if other != quiz_id]
        if not placed_it and others == also:
            continue                            # this test-out has no part in the row
        if placed_it:
            if row["attempts"] > 0:
                kept += 1
            elif others:
                backed += 1
            else:
                taken += 1
                placement.unplace(row)
            # The test-out the placement rests on from now on, when one is left.
            row["seeded_by"] = others.pop(0) if others else None
        row["seeded_also"] = others or None     # store.set_row leaves out what is None
        store.set_row(state, cid, row)
    quiz.pop("seeded", None)
    quiz.pop("credited", None)
    quiz.pop("subject_credit", None)
    quiz.pop("left_for_later", None)
    quiz.pop("quality", None)
    placed = (state.get("onboarding") or {}).get("placement")
    if isinstance(placed, dict) and placed.get("by_testout") == quiz_id:
        placed["seeded"] = 0
    for cid in cids:
        row = store.row(state, cid)
        if row.get("last_quiz") == quiz_id:
            row["last_quiz"] = (_part(quiz, cid).get("before") or {}).get("last_quiz")
        _note_testout_sat(row, quiz)
        store.set_row(state, cid, row)
    out = {"n": taken, "kept": kept}
    if backed:
        out["backed"] = backed
    return out


def _amend_results(quiz: typed.QuizRecord, changes: Dict[str, typed.Change], now):
    """Apply {question id: {"verdict": "correct", "basis": ..., "score": optional,
    "feedback": optional}} to the stored results. Returns the ids changed. A result only
    ever moves up; the bases of LOWERING_BASES change what an answer counts for and leave
    its verdict and score alone. A change that turns a wrong answer into a right one replaces the
    feedback of the first grading with its own, or with none when it carries none; any other
    change replaces it only when it carries feedback."""
    changes = _by_question(changes, quiz["questions"], "changes")
    if not changes:
        raise _bad_amend("There is nothing to amend: the changes file names no question.")
    qtype = {q["id"]: q["type"] for q in quiz["questions"]}
    by_id = {q["id"]: q for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    log = quiz.setdefault("amended", {})
    for qid, change in changes.items():
        change = change if isinstance(change, dict) else {}
        result = results[qid]
        if qid in log:
            raise EttaError("E_ALREADY_AMENDED", "%s of this quiz has already been amended once." % qid,
                            "A question can be amended once. Nothing was changed.")
        if not _known_basis(change.get("basis")) or change.get("basis") == RELABEL:
            raise _bad_amend("%s needs a basis: %s." % (qid, ", ".join(AMEND_BASES)))
        if change["basis"] in LOWERING_BASES:
            _lower_result(by_id[qid], result, change["basis"])
            log[qid] = {"basis": change["basis"], "at": clock.iso(now),
                        "was": {"verdict": result["verdict"], "score": result["score"]}}
            if isinstance(change.get("feedback"), str) and change["feedback"].strip():
                result["feedback"] = change["feedback"].strip()
            continue
        if result.get("learner_answer") == grading.BLANK:
            raise _bad_amend("%s was left blank; there is nothing to credit." % qid)
        free = qtype[qid] == "free_response"
        if free and change.get("score") is not None:
            new_score = _unit_score(qid, change["score"])
        elif change.get("verdict") == "correct":
            new_score = 1.0
        else:
            raise _bad_amend('%s: a result can only be amended to "verdict": "correct"%s.%s'
                             % (qid, ', or for a free response to a higher "score"' if free else "",
                                _INVALID_HINT if result["verdict"] == "correct" else ""))
        verdict = "correct" if new_score >= C.FREE_RESPONSE_PASS else "incorrect"
        if change.get("verdict") not in (None, verdict):
            raise _bad_amend('%s: a score of %s is %s (%.2f is needed), which contradicts "verdict": %s.'
                             % (qid, _score_named(new_score), verdict, C.FREE_RESPONSE_PASS,
                                _as_sent(change["verdict"], 40)))
        if not new_score > result["score"]:
            raise _bad_amend("%s: an amendment can only raise a result (it stands at %s, score %s)."
                             % (qid, result["verdict"], _score_named(result["score"])))
        log[qid] = {"basis": change["basis"], "at": clock.iso(now),
                    "was": {"verdict": result["verdict"], "score": result["score"]}}
        if verdict != result["verdict"]:
            # The feedback of the first grading explained a wrong answer. It is not left
            # beside "Correct"; the record's log keeps it (entry 1).
            result["feedback"] = None
        result.update({"verdict": verdict, "score": new_score, "overridden": True})
        if verdict == "correct":
            result["pattern"] = result["note"] = None
        if isinstance(change.get("feedback"), str) and change["feedback"].strip():
            result["feedback"] = change["feedback"].strip()
    return list(changes)


# For a refused attempt to mark a credited answer wrong: the way that is allowed.
_INVALID_HINT = (' A credited answer is never marked wrong; when the question or its answer key was wrong, '
                 'basis "invalid" leaves it out, counting neither way.')


def _lower_result(q: typed.Question, result: typed.Result, basis):
    """Mark a right answer as set aside (for the reason of grading.SET_ASIDE that the basis
    names: "repeat" or "invalid"), or a question as an ordinary one ("not_transfer"),
    whatever its answer was. Setting aside is refused on a wrong or blank answer: it leaves
    a right answer out of the count, and never changes a verdict."""
    qid = q["id"]
    if basis in grading.SET_ASIDE:
        if result["verdict"] != "correct":
            raise _bad_amend("%s was not answered right, so %s cannot apply: it leaves a right answer out "
                             "of the count.%s" % (qid, basis, " If the key was wrong and the learner's answer "
                                                  "was right, credit it with basis key_error."
                                                  if basis == "invalid" else ""))
        if result.get("set_aside"):
            raise _bad_amend("%s is already left out." % qid)
        result["set_aside"] = basis
    else:
        if not q["is_transfer"] or result.get("not_transfer"):
            raise _bad_amend("%s was not counted as a question in a new setting, so there is nothing to "
                             "correct." % qid)
        result["not_transfer"] = True


# Why a question of a recorded quiz has no mistake to relabel (relabel_blocked).
RELABEL_RIGHT = "right"     # it is marked right
RELABEL_BLANK = "blank"     # it was left blank
RELABEL_SAME = "same"       # it already carries the label


def relabel_blocked(quiz: Union[typed.QuizRecord, typed.PartialRecord], qid, pattern=None):
    """Why question `qid` of the recorded quiz `quiz` has no mistake to relabel: RELABEL_RIGHT,
    RELABEL_BLANK or, with the new label `pattern`, RELABEL_SAME; None when it can be relabeled
    (or the record holds no result for it). The one rule for it: _relabel refuses a command by
    it, and the replay of a set-aside sitting leaves such a question out of a relabel it sends
    again (replay._change_quiz), where `quiz amend` itself refuses the whole command."""
    results = quiz.get("results") if isinstance(quiz, dict) else None
    result = next((item for item in results or [] if isinstance(item, dict) and item.get("id") == qid), None)
    if result is None:
        return None
    if result.get("verdict") == "correct":
        return RELABEL_RIGHT
    if result.get("learner_answer") == grading.BLANK:
        return RELABEL_BLANK
    if pattern is not None and pattern == result.get("pattern"):
        return RELABEL_SAME
    return None


def _relabel(home, state, cur, quiz: typed.QuizRecord, changes: Dict[str, typed.Change], now, owed=None):
    """Change the error pattern of wrong answers on a recorded quiz, and nothing else.

    `changes` is {question id: {"basis": "relabel", "error_pattern", "note" (optional),
    "reason"}}. No verdict, score, mastery or schedule changes. Allowed on any recorded
    quiz still on file (`amend` has already refused a placement check), once per question,
    and only for an answer that was wrong (not blank). The record and report are rewritten;
    on the concept's kept mistakes the answer moves from the old pattern to the new (the old
    entry goes when it counts nothing else; nothing moves when the answer is no longer
    kept); the history keeps the old label, the new and the reason.

    `owed`: this relabel is already in the history and on the concept's row, and only the
    quiz's files were never written (quizlog.owed): they are written, and nothing is saved.
    """
    if owed is not None:
        now = clock.parse_iso(owed["event"].get("at")) or now
    by_id = {q["id"]: q for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    log = quiz.setdefault("relabeled", {})
    moves = []
    for qid, change in changes.items():
        result = results[qid]
        if qid in log:
            raise EttaError("E_ALREADY_AMENDED", "%s of this quiz has already been relabeled once." % qid,
                            "A mistake can be relabeled once. Nothing was changed.")
        blocked = relabel_blocked(quiz, qid)
        if blocked == RELABEL_RIGHT:
            raise _bad_amend("%s was answered right, so there is no mistake to relabel." % qid)
        if blocked == RELABEL_BLANK:
            raise _bad_amend("%s was left blank, so there is no mistake to relabel." % qid)
        pattern = grading.sanitize_pattern(change.get("error_pattern"))
        reason = " ".join(str(change.get("reason") or "").split())
        if not pattern or not reason:
            raise _bad_amend('%s: a relabel needs the new "error_pattern" and a "reason".' % qid)
        if relabel_blocked(quiz, qid, pattern) == RELABEL_SAME:
            raise _bad_amend("%s is already labeled %s." % (qid, pattern))
        note = " ".join(str(change.get("note") or "").split()) or None
        log[qid] = {"at": clock.iso(now), "was": {"pattern": result["pattern"], "note": result["note"]},
                    "reason": _clip(reason, C.MISTAKE_NOTE_MAX_CHARS)}
        old = dict(result)
        result.update({"pattern": pattern, "note": _clip(note, C.MISTAKE_NOTE_MAX_CHARS)})
        q = by_id[qid]
        moves.append((q.get("concept_id") or quiz.get("concept"), q, old, result))
    if owed is None:                            # with `owed` the rows were moved, and saved, then
        _move_relabeled(state, cur, quiz, moves)
    quiz["review"] = _review(quiz)
    quizlog.add(quiz, quizlog.RELABEL, changes, clock.iso(now))
    payload = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": quiz.get("concept"),
               "relabeled": [{"id": qid, "was": log[qid]["was"]["pattern"], "now": results[qid]["pattern"],
                               "reason": log[qid]["reason"]} for qid in changes]}
    payload.update(quizlog.event_fields(quiz))          # which log entry this event commits
    if owed is not None:
        if not _same_relabel(payload, owed):
            raise _owed_first(quiz, owed)       # before any file is written
        written: List[str] = []                 # saved then, and not to be saved twice
        removed: List[str] = []
    else:
        saved = store.commit(home, state, "quiz_relabel", payload, now)
        written, removed = saved["dirty"], saved["removed"]
    dirty = _save_files(home, cur, quiz)
    out = {"quiz_id": quiz["quiz_id"], "relabeled": list(changes),
           "review": [entry for entry in quiz["review"] if entry["id"] in changes],
           "dirty": dirty + written, "removed": removed}
    if owed is not None:
        out["saved_earlier"] = owed["event"].get("at")
    return out


def _move_relabeled(state, cur, quiz: typed.QuizRecord, moves):
    """Carry each relabel into the kept mistakes of the concept's row. `moves` holds (concept
    id, question, the result as it was, the result as relabeled). A question whose concept
    the curriculum no longer has moves nothing.

    The old label may have kept the relabeled question as its example. It then takes
    another of this quiz's mistakes on the concept that still carry the label (`others`),
    or gives no example (_move_mistake)."""
    for cid, q, old, new in moves:
        if cid and cur.has(cid):
            was, now_labeled = _mistakes(quiz, [(q, old)])[0], _mistakes(quiz, [(q, new)])[0]
            others = [mistake for mistake in _mistakes(quiz, [
                pair for pair in _pairs(quiz)
                if pair[0]["id"] != q["id"] and (pair[0].get("concept_id") or quiz.get("concept")) == cid])
                if store.mistake_key(mistake) == store.mistake_key(was)]
            row = store.row(state, cid)
            row["mistakes"] = _move_mistake(row["mistakes"], was, now_labeled, others)
            store.set_row(state, cid, row)


def _same_relabel(payload, owed):
    """Is the relabel just worked out again the one the history holds? Compared on each
    question's old and new label (as quizlog.same_amendment compares a correction)."""
    def labels(source):
        return sorted((item.get("id"), item.get("was"), item.get("now"))
                      for item in source.get("relabeled") or [] if isinstance(item, dict))
    return labels(payload) == labels(owed["event"]["payload"])


def _move_mistake(kept, old, new, others):
    """A row's kept mistakes with one answer moved from `old`'s pattern to `new`'s: the entry
    that counts the answer (found by its "source", the quiz and question `old` names) loses
    it, and goes when it counts nothing else, and `new` is merged in. Unchanged when no
    entry counts the answer any more (newer mistakes pushed it off the list).

    `others`: the mistakes that may stand as the old entry's example when its example is the
    answer that leaves. The first of them that the entry counts is shown; with none, the
    entry keeps its pattern, date and count and shows no example (_counting)."""
    moved = old["source"]
    kept = [dict(mistake) for mistake in kept]
    for index, mistake in enumerate(kept):
        sources = store.mistake_sources(mistake)
        if moved not in sources:
            continue
        rest = [source for source in sources if source != moved]
        if mistake.get("source") == moved:
            mistake = next((other for other in others if other["source"] in rest), mistake)
        left = _counting(mistake, rest, store.mistake_count(kept[index]) - len(sources))
        kept[index:index + 1] = [left] if left else []
        return store.merge_mistakes([new], kept)
    return kept


# What a kept mistake says of the one answer shown as its example.
_EXAMPLE_FIELDS = ("q", "a", "correct", "note", "transfer")


def _without_example(mistake):
    """A copy of a kept mistake that shows no example (every reader takes those fields
    with .get)."""
    return {key: value for key, value in mistake.items() if key not in _EXAMPLE_FIELDS}


def _unnamed(mistake):
    """How many of a kept mistake's sightings name no quiz answer (a project review noted
    them); 0 for None, an entry that is not there."""
    if mistake is None:
        return 0
    return max(0, store.mistake_count(mistake) - len(store.mistake_sources(mistake)))


def _counting(mistake, sources, unnamed):
    """A copy of a kept mistake that counts only the quiz answers `sources` (of those it
    names) and `unnamed` sightings that name none, or None when that leaves nothing.

    It keeps its example while it still counts the sighting shown: the answer its "source"
    names or, when it has no "source", a sighting that names none. Otherwise it keeps its
    pattern, date and count and shows no example. (A mistake without a pattern is known by
    its question alone, so that one is kept.)"""
    unnamed = max(0, unnamed)
    if not sources and not unnamed:
        return None
    out = copy.deepcopy(mistake)
    shown = out.pop("source", None)
    out.pop("also", None)
    out.pop("count", None)
    also = [source for source in sources if source != shown]
    if shown in sources:
        out["source"] = shown
    elif (shown or not unnamed) and out.get("pattern"):
        out = _without_example(out)
    if also:
        out["also"] = also
    if len(sources) + unnamed > 1:
        out["count"] = len(sources) + unnamed       # "count" is kept only above 1
    return out


def _without_the_quiz(live, quiz_id, before, after):
    """A row's mistakes with a quiz's own taken off: what was noted since the quiz, then what
    the row held before it.

    Which sightings are the quiz's is not worked out: every quiz answer a kept mistake
    counts names its quiz and question (store.mistake_sources), and those of `quiz_id` go,
    under whatever label they stand now.

    `before` and `after` are the quiz record's copies of the row's mistakes without the quiz
    and with it, as its last grading left them. They tell what was noted since from what was
    there before, and they hold what the quiz's mistakes displaced:

    - Noted since: what an entry of the row (`live`) counts that the same entry of `after`
      did not, the quiz's own answers left out (a project review noted the pattern, a later
      quiz on a concept this one only named saw it, or a relabel of an earlier quiz moved
      an answer here).
    - There before: what each entry of `before` counts, less what has gone since: an answer
      that `after` still counted and the row no longer counts under that pattern (a relabel
      of its quiz moved it away, a correction took it off, or newer mistakes pushed it off
      the list). An entry the quiz's mistakes pushed off the full list is in `before` and
      not in `after`, so it comes back whole.

    A sighting that names no quiz answer (a project review's) can only be counted, so for
    those the same is done by number.

    One entry for each pattern, newest first: the patterns noted since, as the row orders
    them, then the others, as `before` orders them. The first take their example and date
    from the row, the others from `before`, where the quiz's own answer may have taken the
    example's place on the row. Either takes them from the other of the two when its own
    shows a sighting that is not kept and the other's shows one that is (_shows): the
    example of a pattern may have changed since the quiz, when the answer shown then was
    credited or relabeled."""
    def by_pattern(mistakes):
        """{what makes a mistake one entry (store.mistake_key): the entry}."""
        return {store.mistake_key(mistake): mistake for mistake in mistakes if isinstance(mistake, dict)}

    def answers(mistake):
        """The quiz answers an entry counts; none for an entry that is not there."""
        return store.mistake_sources(mistake) if mistake is not None else []

    now, then, once = by_pattern(live), by_pattern(after), by_pattern(before)
    kept = {}                   # {pattern: (the quiz answers kept, the sightings kept that name none)}
    since, earlier = [], []     # the patterns kept, in order
    for mistake in live:
        if isinstance(mistake, dict):
            key = store.mistake_key(mistake)
            was = then.get(key)
            fresh = [source for source in answers(mistake)
                     if source.get("quiz") != quiz_id and source not in answers(was)]
            unnamed = max(0, _unnamed(mistake) - _unnamed(was))
            if fresh or unnamed:
                kept[key] = (fresh, unnamed)
                since.append(key)
    for mistake in before:
        if isinstance(mistake, dict):
            key = store.mistake_key(mistake)
            here, there = answers(now.get(key)), answers(then.get(key))
            # Kept: still counted on the row, or pushed off the list by the quiz's mistakes
            # (in neither). Gone since: `after` counted it and the row does not. One that
            # the row counts and `after` did not came back since, and is kept already.
            stayed = [source for source in answers(mistake) if (source in here) == (source in there)]
            gone = max(0, _unnamed(then.get(key)) - _unnamed(now.get(key)))
            unnamed = max(0, _unnamed(mistake) - gone)
            if stayed or unnamed:
                if key not in kept:
                    earlier.append(key)
                fresh, noted = kept.get(key, ([], 0))
                kept[key] = (fresh + stayed, noted + unnamed)
    out = []
    for key in since + earlier:
        sources, unnamed = kept[key]
        first, other = (now.get(key), once.get(key)) if key in since else (once.get(key), now.get(key))
        shown = other if _shows(other, sources, unnamed) and not _shows(first, sources, unnamed) else first
        out.append(_counting(shown, sources, unnamed))
    return store.merge_mistakes(out, [])        # which holds the list to its full length


def _shows(mistake, sources, unnamed):
    """Would a kept mistake show an example if it counted only the quiz answers `sources`
    and `unnamed` sightings that name none (_counting)? Not for None, an entry that is not
    there, nor for one that shows no example now (_without_example)."""
    if mistake is None or "q" not in mistake:
        return False
    return mistake["source"] in sources if mistake.get("source") else unnamed > 0


def _unit_score(qid, value):
    """A free response's new score: a number from 0 to 1, or the amendment is refused (a
    score outside that range is a percentage or a point count, never held to 1)."""
    if not grading.usable_score(value):
        raise _bad_amend('%s: "score" must be a number from 0 to 1, the fraction of rubric points '
                         "earned." % qid)
    return float(value)


def _bad_amend(message):
    """An E_BAD_AMEND error with the usual advice (returned, for the caller to raise)."""
    return EttaError("E_BAD_AMEND", message,
                     'Send {"q4": {"verdict": "correct", "basis": "key_error", "feedback": "..."}}; for a '
                     'free response add "score". Nothing was changed.')


# What a test-out that did not become a quiz notes on its concept's row (_note_testout_sat).
TESTOUT_SAT_FIELDS = ("testouts", "quiz_ids", "last_testout", "short_testouts")


def _restore_testout_sat(state, quiz: typed.QuizRecord, cid):
    """Take a test-out that did not become a quiz off its concept's row again, when the
    correction being made leaves it too short to count (_testout_short): the day's count,
    `quiz_ids`, `last_testout` and `short_testouts` go back to the record's "before", and
    the grading that follows notes the sitting as it now stands (_note_testout_sat: in
    `last_testout` and `short_testouts`, so its questions are still not asked again), as it
    would have been noted had the answer been left out when it was first recorded. So it no longer counts
    against the day or the wait (C413: it stayed counted, and the fresh test-out the
    reply promised was refused). One that still counts is left as it is: it is counted
    once, whatever a correction makes of its result.

    Only while the row still names this test-out as its last, which is the case whenever
    such a quiz can be corrected (_left_row_untouched), and while "before" is from before
    the quiz: a correction made by an engine without this rule put the row as it stood
    after the quiz there, and such a record's count stays.

    `amend` asks this by both of its ways of putting a row back. A failed test-out that one
    correction raised to a pass became a quiz on the row, so the next correction takes it
    off with _restore, which puts back `quiz_ids` and leaves the day's count and
    `last_testout` (they are not a quiz's to undo): when that correction leaves the
    test-out too short, the sitting it once was goes back here, whole, as it does for one
    that never passed (the review of C413 found the count left behind, and the fresh
    test-out refused until tomorrow)."""
    before = _part(quiz, cid).get("before")
    row = store.row(state, cid)
    if (not _testout_short(quiz) or not isinstance(before, dict)
            or row.get("last_testout") != quiz["quiz_id"] or before.get("last_testout") == quiz["quiz_id"]):
        return
    for field in TESTOUT_SAT_FIELDS:
        row[field] = copy.deepcopy(before.get(field))
    store.set_row(state, cid, row)


def _restore_mistakes(state, quiz: typed.QuizRecord, cid):
    """Take back the mistakes a quiz added to a row. A failed test-out changed only those,
    apart from the sitting itself (_note_testout_sat), which stays unless the correction
    leaves it too short to count (_restore_testout_sat, called before this).

    The row as it then stands is the row before the quiz, and the record's "before" takes
    it whole: the quiz left nothing else on the row, so whatever happened to the row since
    the quiz was recorded (a placement given by another test-out, or taken back) is where
    this grading starts from, and where a later correction puts the row back to. Of the
    sitting itself (TESTOUT_SAT_FIELDS), which may still be on the row, "before" keeps
    what it held: a later correction that leaves the test-out too short takes the
    sitting off the row by it."""
    part = _part(quiz, cid)
    if not isinstance(part.get("after"), dict) or not isinstance(part.get("before"), dict):
        return
    _restore_mistakes_of(state, quiz["quiz_id"], cid, {"before": part["before"]["mistakes"],
                                                       "after": part["after"]["mistakes"]})
    sat = {field: part["before"][field] for field in TESTOUT_SAT_FIELDS if part["before"].get(field) is not None}
    part["before"] = {name: value for name, value in store.row(state, cid).items()
                      if name not in TESTOUT_SAT_FIELDS}
    part["before"].update(sat)


def _restore_mistakes_of(state, quiz_id, cid, part):
    """Put a row's mistakes back to part["before"], keeping those noted since part["after"]
    (_without_the_quiz)."""
    if not isinstance(part.get("before"), list) or not isinstance(part.get("after"), list):
        return
    row = store.row(state, cid)
    row["mistakes"] = _without_the_quiz(row["mistakes"], quiz_id, part["before"], part["after"])
    store.set_row(state, cid, row)


def _restore(state, quiz: typed.QuizRecord, cid):
    """Put a concept's row back as it stood before the quiz.

    Kept as they are now, because they are not the quiz's to undo: lesson
    fields, XP award flags and dates, and mistakes noted since (by a project review).

    The row's mistakes without the quiz, as they stand now, become the record's
    "before" mistakes: the grading that follows writes "after" from the same row, so the
    two copies stay a pair, and the next correction does not start from mistakes that have
    been relabeled or taken off since the quiz was first recorded.

    One thing the row stood on before the quiz may be gone since: the placement a test-out
    gave it (_placement_is_gone). That placement is not put back, and it is taken off the
    record's "before" as well: the row is not marked placed after that, so nothing would
    tell a later correction that the mastery and dates in "before" are a placement's.
    """
    part = _part(quiz, cid)
    row = store.row(state, cid)
    mistakes = _without_the_quiz(row["mistakes"], quiz["quiz_id"],
                                 part["before"]["mistakes"], part["after"]["mistakes"])
    for field in SCHEDULE_FIELDS:
        row[field] = copy.deepcopy(part["before"][field])
    for field in TRACKING_FIELDS:
        row[field] = copy.deepcopy(part["before"].get(field))
    row["mistakes"] = mistakes
    part["before"]["mistakes"] = copy.deepcopy(mistakes)
    if _placement_is_gone(row, part["before"]):
        placement.unplace(row)
        placement.unplace(part["before"])
        # Kept as a copy of a row is: without what is unset (store.set_row), defaults apart.
        part["before"] = {name: value for name, value in part["before"].items()
                          if value is not None or name in store.ROW_DEFAULTS}
    store.set_row(state, cid, row)


def _placement_is_gone(row, before):
    """Whether a row just put back as it stood before a quiz (`before`) would stand placed
    by a test-out that has been corrected to a fail since.

    Before the quiz, the row was placed by a test-out and never quizzed. While the quiz
    stood on the row, that test-out was corrected to a fail: the row kept its own result
    and stopped naming the test-out (_take_back_placements). So a row that is placed and
    never quizzed again, that names no test-out now, and that named one before the quiz,
    is placed on the strength of that failed test-out alone. A row another passed test-out
    still stands behind names that one, and a row placed by the placement check or a
    subject credit never named a test-out, so neither is touched."""
    return bool(row["seeded"] and row["attempts"] == 0 and not row.get("seeded_by")
                and _by_a_testout(before.get("seeded_by")))


# --- small helpers -----------------------------------------------------------------------

def _status(state, cur, cid, today):
    """The concept's status in the course, as session.status names it (for example
    "locked" or "completed")."""
    return session.status(state, cur, cid, today)["status"]


def _ref(cur, cid):
    """{"id", "title"} of a concept, as a reply names it."""
    return {"id": cid, "title": cur.meta(cid)["title"]}


def _xp_total(state):
    """The learner's XP so far; 0 when none is kept."""
    return (state.get("xp") or {}).get("total") or 0


def _shown(x, cleared):
    """Mastery for display (mastery.shown): two places, and under the gate it never shows
    as the gate itself (0.7975 is 0.79, not 0.80, while the concept is not complete)."""
    return mastery.shown(x, cleared)


def _percent(fraction):
    """A fraction as a whole percent, a half rounded up (0.8 is 80)."""
    return int(math.floor(fraction * 100 + 0.5))


def _clip(text, limit):
    """`text` cut to at most `limit` characters, ending in an ellipsis when cut. None stays None."""
    if text is None or len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + ELLIPSIS


def _without_empty(item):
    """A copy of a dict without its None, "" and [] values (False and 0 are kept)."""
    return {key: value for key, value in item.items() if value not in (None, "", [])}


def _unique(paths):
    """`paths` without repeats, in the order first seen."""
    out = []
    for path in paths:
        if path not in out:
            out.append(path)
    return out
