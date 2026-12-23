"""The dictionaries of a quiz, declared: what a question, a quiz in progress, a result, a
quiz record, an entry of its log and the payload of each quiz event hold.

These are annotations and nothing else. No value is built from a class here, nothing is
checked with one while the engine runs, and the engine behaves the same with every line of
this file removed. They are for a reader, and for a type checker run by hand (in the
development repository, tools/typecheck.py runs mypy over the modules annotated with them);
the tests hold them to what the engine really writes (tests/test_typed.py, and the quiz
records of the end-to-end journeys).

WHAT IS DECLARED WHERE

- The learner's state and a history event's own fields: ettalib/shape.py, which the engine
  also checks before every save. Nothing of it is repeated here; a concept's row is a plain
  dictionary below (ROW in shape.py names its fields).
- The quiz: here. The description of quizflow.py says who reads a quiz record and its events,
  and the rules their fields keep. What is checked of a quiz record when its file is read
  is a short list of its own, store.quiz_record_fault, and none of these classes.

HOW TO READ A CLASS

A class with `total=False` lists fields that may be missing. Where some fields are always
there and others only sometimes, the always part is a class of its own whose name ends in
"Always", and the class to use adds the rest (Python 3.8 has no other way to say it).
`Optional[...]` is a field that may hold nothing (None); that is a different thing from a
field that may be missing.

To add a field a quiz record stores, add it here and to the lists in
tests/test_quizflow_record.py, and check the readers that file names.

This module imports nothing of the engine, so any module may import it.
"""

from typing import Any, Dict, List, Optional, TypedDict, Union

# A concept's row as the state holds it: the fields are ROW in shape.py.
Row = Dict[str, Any]
# Text that store.seal packed (an answer key, or what the key says of the answers).
Sealed = str


# --- a question ----------------------------------------------------------------------------

class _OptionAlways(TypedDict):
    id: str
    text: str
    isCorrect: bool


class Option(_OptionAlways, total=False):
    """One option of a multiple-choice question, as quizschema keeps it."""
    misconception: str                  # a wrong option only: the mistake it stands for


class CommonWrong(TypedDict):
    """A wrong answer to a fill-in question that the tutor expects, with the mistake behind it."""
    answer: str
    misconception: str


class Figure(TypedDict):
    """A question's chart once `quiz new` has drawn it (chart.figure)."""
    path: str                           # charts/<quiz id>-<question id>.svg, inside the home
    table: Any                          # the chart's values, for a learner who cannot see it


class _QuestionAlways(TypedDict):
    id: str                             # "q1", "q2", ... in the quiz's order
    type: str                           # one of quizschema.QUESTION_TYPES
    prompt: str
    explanation: str                    # "" when the tutor gave none
    difficulty: int
    is_transfer: bool


class Question(_QuestionAlways, total=False):
    """A question in its canonical form, answer key included (quizschema.validate). Sealed in
    the quiz in progress and stored whole in the quiz record: never shown to the learner."""
    concept_id: str                     # the concept it tests, where the quiz's kind has one per question
    options: List[Option]               # multiple_choice
    blanks: List[str]                   # fill_in_blank: the ways of writing the one answer
    tolerance: float                    # fill_in_blank, when the tutor gave one
    common_wrong: List[CommonWrong]     # fill_in_blank, when any was given
    rubric: str                         # free_response
    chart: Dict[str, Any]               # the chart spec, when the question has a figure
    figure: Figure                      # set by `quiz new` once the chart is drawn


class PublicOption(TypedDict):
    id: str
    text: str


class _PublicQuestionAlways(TypedDict):
    id: str
    type: str
    prompt: str


class PublicQuestion(_PublicQuestionAlways, total=False):
    """The only view of a question a learner may see (quizschema.redact): nothing of the key."""
    options: List[PublicOption]
    figure: Figure


# --- the quiz in progress ------------------------------------------------------------------

class _PendingQuizAlways(TypedDict):
    quiz_id: str
    kind: str                           # one of constants.QUIZ_KINDS
    concept: Optional[str]              # None for a placement check and for a sheet
    title: str
    created_at: str                     # the time of `quiz new` (ISO, UTC)
    date: str                           # the learner's local day of `quiz new`
    public: List[PublicQuestion]
    sealed: Sealed                      # the canonical questions, with their key
    hash: str                           # quizschema.content_hash of the questions
    answers: Optional[Dict[str, str]]   # None until `quiz submit`
    objective: Optional[Sealed]         # None until `quiz submit`: what the key says of each answer


class PendingQuiz(_PendingQuizAlways, total=False):
    """pending/quiz.json: the one quiz in progress, from `quiz new` until `quiz record`."""
    concepts: List[str]                 # a sheet only: the planned concept ids
    saved_answers: Dict[str, str]       # `quiz save`: the answers given so far, unchecked
    submitted_at: str                   # the time of `quiz submit` (ISO, UTC)


# What stands in for the quiz in progress when its file cannot be read, where a new quiz or
# plan replaces it (quizflow.DAMAGED_OLD): {"quiz_id": None, "kind": None, "concept": None,
# "damaged": True}. Not a PendingQuiz: it holds none of its questions or answers.
DamagedQuiz = Dict[str, Optional[bool]]


# --- what the tutor sends ------------------------------------------------------------------

class Judgment(TypedDict, total=False):
    """The tutor's judgment of one answer, as sent to `quiz record` (quizflow.JUDGMENT_KEYS).
    It is the tutor's own file, so a value may be of any kind until grading has checked it."""
    score: Any                          # a free response: from 0 to 1
    verdict: Any                        # an answer the key could not decide: "correct" or "incorrect"
    override: Any                       # a wrong objective answer counted right after all
    basis: Any                          # why: one of grading.OVERRIDE_BASES
    feedback: Any
    error_pattern: Any                  # stored as a result's "pattern"
    note: Any
    set_aside: Any                      # a right answer left out of the count: a reason in grading.SET_ASIDE
    not_transfer: Any                   # a transfer question counted as an ordinary one, right or wrong


class Change(TypedDict, total=False):
    """The tutor's change to one recorded answer, as sent to `quiz amend`: a correction
    (quizflow.CORRECTION_KEYS) or a relabel (quizflow.RELABEL_KEYS). Unchecked, as a Judgment is."""
    basis: Any
    verdict: Any
    score: Any
    feedback: Any
    error_pattern: Any
    note: Any
    reason: Any


# --- a result ------------------------------------------------------------------------------

class KeyedResult(TypedDict):
    """What the answer key says of one answer (grading.grade_objective), before any judgment."""
    verdict: str                        # "correct", "incorrect" or "uncertain"
    score: Optional[float]              # None while the verdict is "uncertain"
    correct_answer: Optional[str]
    learner_answer: str
    misconception: Optional[str]


class _GradedAlways(TypedDict):
    verdict: str                        # "correct" or "incorrect"
    score: float                        # from 0 to 1
    feedback: Optional[str]
    pattern: Optional[str]              # the mistake behind a wrong answer
    note: Optional[str]
    overridden: bool                    # the tutor counted right what the key marked wrong


class LoweringMarks(TypedDict, total=False):
    """What a judgment may add to a result that lowers what the answer counts for
    (grading.lowering_marks)."""
    set_aside: str                      # a right answer left out of the count, and why
    not_transfer: bool                  # a transfer question counted as an ordinary one, right or wrong


class Graded(_GradedAlways, LoweringMarks, total=False):
    """The final result of one answer as grading.apply_judgment returns it: what is always
    there, and the lowering marks the judgment asked for. The quiz log keeps these same
    fields of each question's first result."""


class Result(Graded):
    """One entry of a quiz record's "results", in question order (quizflow._results). Changed
    in place by a correction and by a relabel."""
    id: str
    learner_answer: str
    correct_answer: Optional[str]       # None for a free response


class PartialCredit(TypedDict):
    question: int                       # the question's number in the quiz
    score: float
    counted: str                        # "right" or "wrong"


class _ScoreAlways(TypedDict):
    correct: int
    total: int
    percent: int


class Score(_ScoreAlways, total=False):
    """A quiz's score over the answers that count (quizflow._score)."""
    partial_credit: List[PartialCredit]     # written answers that earned part of their credit


# --- the quiz record -----------------------------------------------------------------------

class _LogEntryAlways(TypedDict):
    n: int                              # from 1; entry 1 is always the recording
    command: str                        # "record", "amend" or "relabel"
    at: str                             # when the command was saved (ISO, UTC)


class LogEntry(_LogEntryAlways, total=False):
    """One entry of a quiz record's "log": a command as the tutor sent it. Written and read by
    quizlog alone; never edited or removed."""
    judgments: Dict[str, Judgment]      # "record": {question id: the judgment as sent}
    felt: Optional[str]                 # "record": None, "ok" or "hard"
    results: Dict[str, Graded]          # "record": {question id: the first result}
    changes: Dict[str, Change]          # "amend" and "relabel": {question id: the change as sent}


class WasGraded(TypedDict):
    verdict: str
    score: float


class Amended(TypedDict):
    """A quiz record's note of one corrected question (quizflow._amend_results)."""
    basis: str
    at: str
    was: WasGraded


class WasLabeled(TypedDict):
    pattern: Optional[str]
    note: Optional[str]


class Relabeled(TypedDict):
    """A quiz record's note of one relabeled mistake (quizflow._relabel)."""
    at: str
    was: WasLabeled
    reason: str


class ReviewEntry(TypedDict, total=False):
    """The learner-facing entry for one question (quizflow._review). An empty value is left out."""
    id: str
    concept_id: str
    prompt: str
    figure: Figure
    verdict: str
    your_answer: str
    counted: str                        # only for an answer left out of the count or counted as ordinary
    correct_answer: str                 # only for a wrong objective answer
    feedback: str
    pattern: str                        # only for a wrong answer


class Credited(TypedDict):
    """What a passed test-out placed (quizflow._credit)."""
    n: int
    by_domain: Dict[str, int]


class LeftForLater(TypedDict):
    """What a pass on a subject's capstone does not credit because it rests on a later subject."""
    ids: List[str]
    titles: List[str]
    waits_for: List[str]


class _GrantAlways(TypedDict):
    amount: int
    reason: str                         # what for: "quiz:<concept id>", "module:<module id>", ...


class Grant(_GrantAlways, total=False):
    """One grant of XP as a quiz record keeps it (gamify.award). The last three are on the
    grant for a module or a subject completed (gamify, completion bonuses)."""
    title: str                          # the module's or the subject's title
    placed: int                         # how many of its concepts are placed and were never quizzed
    of: int                             # how many concepts it has


class RowPart(TypedDict, total=False):
    """A sheet's three fields for one of its concepts."""
    before: Row
    quality: Optional[str]
    after: Row


class TaggedMistakes(TypedDict):
    before: List[Dict[str, Any]]
    after: List[Dict[str, Any]]


class _QuizBeingGradedAlways(TypedDict):
    quiz_id: str                        # from the quiz in progress, where `quiz new` set it
    kind: str
    concept: Optional[str]              # None for a placement check and for a sheet
    title: str
    date: str                           # the learner's local day of `quiz record`; a correction keeps it
    created_at: str                     # the time of `quiz new` (ISO, UTC)
    recorded_at: str                    # the time of `quiz record` (ISO, UTC)
    hash: str                           # quizschema.content_hash of the questions
    felt: Optional[str]                 # None, "ok" or "hard"
    questions: List[Question]
    answers: Dict[str, str]             # {question id: the learner's answer as text}
    results: List[Result]


class _QuizSometimes(TypedDict, total=False):
    concepts: List[str]                 # a sheet only: the planned concept ids
    # One concept's quiz. Not on a placement check; on a sheet these three are under "per_concept".
    before: Row                         # the concept's row before the quiz; each correction grades again from it
    after: Row                          # the row after the grading
    quality: Optional[str]              # the review schedule's quality (sm2); removed when a pass becomes a fail
    per_concept: Dict[str, RowPart]     # a sheet only: {concept id: {"before", "quality", "after"}}
    seeded: List[str]                   # the concepts this quiz placed; empty on a quiz that placed none
    credited: Credited                  # a passed test-out that placed something
    subject_credit: str                 # a pass on a subject's capstone: the subject
    left_for_later: LeftForLater        # the same pass: what waits for a later subject
    tagged: Dict[str, TaggedMistakes]   # a capstone test-out: the kept mistakes of each other concept a question named
    xp: List[Grant]                     # each grading adds to it; none is removed
    badges: List[str]                   # the badge ids this quiz earned; none is removed
    amended: Dict[str, Amended]         # one entry for each corrected question
    relabeled: Dict[str, Relabeled]     # one entry for each relabeled mistake


class QuizBeingGraded(_QuizBeingGradedAlways, _QuizSometimes, total=False):
    """A quiz record while `quiz record` builds it (quizflow.record), before it is whole: it
    holds what the quiz in progress and the grading of each answer gave it, and gains the
    four fields below one after another. Once it has all four it is a QuizRecord, and
    quizflow._whole says so. It is never stored."""
    score: Score                        # set by quizflow._set_score
    passed: bool                        # set with the score
    log: List[LogEntry]                 # set by quizlog.begin, after the score
    review: List[ReviewEntry]           # set last, when everything else has been graded (quizflow._review)


class _QuizRecordAlways(_QuizBeingGradedAlways):
    score: Score                        # quizflow._set_score, at `record` and at each correction
    passed: bool                        # on a sheet it decides nothing: a topic's outcome is quizflow._passed_on
    review: List[ReviewEntry]           # made again at every write
    log: List[LogEntry]


class QuizRecord(_QuizRecordAlways, _QuizSometimes, total=False):
    """quizzes/YYYY-MM/<quiz id>.json: one recorded quiz, whole. quizflow._save_files writes
    it, with sorted keys, at `quiz record` and again at each correction and relabel. Its
    fields are the two classes above it: what every record holds (_QuizRecordAlways, with
    _QuizBeingGradedAlways) and what only some hold (_QuizSometimes)."""


# What a helper of the grading takes when both `quiz record` and `quiz amend` call it: the
# first hands it the record it is still building, the second a whole record that it grades
# again. Such a helper may read "score", "passed", "log" and "review" only where its caller
# has set them.
EitherQuiz = Union[QuizBeingGraded, QuizRecord]

# What some readers are handed in place of a whole quiz record, and so read field by field
# with .get: an empty table where the folder holds no record that can be read
# (replay._record_here), a record cut down to some of its questions, without its hash
# (quizflow._earlier_quizzes), or a record file changed by hand (store.load_quiz_record
# checks only that the file holds a table).
PartialRecord = Dict[str, Any]


# --- the payloads of the quiz events -------------------------------------------------------
#
# store.commit writes each event as one line of the day's history file: {"seq", "at", "date",
# "engine", "origin", "type", "payload", "patch"} (EVENT in shape.py). The classes below are
# the payload of each quiz event: quiz_new, quiz_save, quiz_submit, quiz_discard and
# quiz_expired, quiz_record and testout_failed, quiz_amend, quiz_relabel. Inside a replay
# store.commit adds the two fields of Replayed to any of them. (The placement event of a
# placement check is the placement module's: PLACEMENT in shape.py.)

class Replayed(TypedDict, total=False):
    replayed_from: str
    replayed_quiz: str


class _QuizNewPayloadAlways(TypedDict):
    quiz_id: str
    kind: str
    concept: Optional[str]
    n: int                              # how many questions


class QuizNewPayload(_QuizNewPayloadAlways, Replayed, total=False):
    """The payload of a quiz_new event."""
    concepts: List[str]                 # a sheet only


class _QuizSubmitPayloadAlways(TypedDict):
    quiz_id: str
    answered: int
    blank: int


class QuizSubmitPayload(_QuizSubmitPayloadAlways, Replayed, total=False):
    """The payload of a quiz_submit event."""


class _QuizSavePayloadAlways(TypedDict):
    quiz_id: str
    saved: List[str]                    # the questions this command saved an answer for; never the answers
    answered: int                       # how many questions hold a saved answer once it is done


class QuizSavePayload(_QuizSavePayloadAlways, Replayed, total=False):
    """The payload of a quiz_save event (quizflow.save)."""


class _QuizDroppedPayloadAlways(TypedDict):
    quiz_id: Optional[str]              # None when the file of the quiz in progress could not be read


class QuizDroppedPayload(_QuizDroppedPayloadAlways, Replayed, total=False):
    """The payload of a quiz_discard event and of a quiz_expired event: a quiz in progress
    that will not be recorded, dropped by `quiz discard` or, left too long, replaced by a
    new quiz or plan (quizflow._log_dropped; a replay that takes back a quiz it started
    writes the same quiz_discard). A file that could not be read is told from the others by
    "damaged": discarded, it holds only that and the id (None); replaced, the kind and the
    concept as well, both None."""
    kind: Optional[str]
    concept: Optional[str]              # None too for a placement check and for a sheet
    damaged: bool                       # True, and there only for a file that could not be read


class _GradedQuestionAlways(TypedDict):
    id: str
    verdict: str


class GradedQuestion(_GradedQuestionAlways, total=False):
    pattern: str
    set_aside: str
    not_transfer: bool


class WasAmended(TypedDict):
    basis: str
    was: WasGraded


class _GradedPayloadAlways(TypedDict):
    quiz_id: str
    kind: str
    concept: Optional[str]
    n_correct: int                      # the score, after this grading
    total: int
    percent: int
    quality: Union[None, str, Dict[str, Optional[str]]]    # on a sheet {concept id: quality}
    questions: List[GradedQuestion]


class GradedPayload(_GradedPayloadAlways, Replayed, total=False):
    """The payload of a quiz_record, a testout_failed (a test-out that was not passed) or a
    quiz_amend event (quizflow._graded_payload)."""
    concepts: List[str]                 # a sheet only: the concepts graded (for a quiz_amend, those whose questions changed)
    # quiz_amend only:
    amended: Dict[str, WasAmended]      # EVERY question amended on the quiz so far, not only this correction's
    log_n: int                          # the number of the log entry this event committed (quizlog.event_fields)
    changes: Dict[str, Change]          # that entry's changes, as the tutor sent them


class RelabeledQuestion(TypedDict):
    id: str
    was: Optional[str]                  # the old pattern
    now: Optional[str]                  # the new one
    reason: str


class _RelabelPayloadAlways(TypedDict):
    quiz_id: str
    kind: str
    concept: Optional[str]
    relabeled: List[RelabeledQuestion]  # the questions of this relabel only
    log_n: int
    changes: Dict[str, Change]


class RelabelPayload(_RelabelPayloadAlways, Replayed, total=False):
    """The payload of a quiz_relabel event (quizflow._relabel)."""
