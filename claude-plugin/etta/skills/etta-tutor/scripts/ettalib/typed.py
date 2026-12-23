"""The dictionaries of a quiz, declared: a question, the quiz in progress, a result, a quiz record, an
entry of its log, and the payload of each quiz event.

These are annotations, for a reader and a type checker: the engine checks no value against a class
here. What it checks of a quiz record when the file is read is in store.quiz_record_fault. The learner's
state and a history event's own fields are in shape.py.

A field of a class with `total=False` may be missing. Where some fields are always there, they are in a
class of their own whose name ends in "Always". `Optional[...]` is a field that is there and may hold None.
"""

from typing import Any, Dict, List, Optional, TypedDict, Union

# A concept's row in the state: its fields are ROW in shape.py.
Row = Dict[str, Any]
# Text that store.seal packed.
Sealed = str


# --- a question ----------------------------------------------------------------------------

class _OptionAlways(TypedDict):
    id: str
    text: str
    isCorrect: bool


class Option(_OptionAlways, total=False):
    """One option of a multiple-choice question."""
    misconception: str                  # a wrong option only


class CommonWrong(TypedDict):
    """A wrong answer to a fill-in question that the tutor expects, with the mistake behind it."""
    answer: str
    misconception: str


class Figure(TypedDict):
    """A question's chart as `quiz new` drew it (chart.figure)."""
    path: str                           # charts/<quiz id>-<question id>.svg
    table: Any                          # the chart's values, for a learner who cannot see it


class _QuestionAlways(TypedDict):
    id: str                             # "q1", "q2", ...
    type: str                           # one of quizschema.QUESTION_TYPES
    prompt: str
    explanation: str                    # "" when the tutor gave none
    difficulty: int
    is_transfer: bool


class Question(_QuestionAlways, total=False):
    """A question in its canonical form, answer key included (quizschema.validate). Sealed in the
    quiz in progress and stored whole in the quiz record: never shown to the learner."""
    concept_id: str                     # only where a question names its concept
    options: List[Option]               # multiple_choice
    blanks: List[str]                   # fill_in_blank: the ways of writing the one answer
    tolerance: float                    # fill_in_blank, relative
    common_wrong: List[CommonWrong]     # fill_in_blank
    rubric: str                         # free_response
    chart: Dict[str, Any]               # the chart's spec
    figure: Figure                      # added by `quiz new`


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
    created_at: str                     # ISO, UTC, as every time below
    date: str                           # the learner's local day of `quiz new`
    public: List[PublicQuestion]
    sealed: Sealed                      # the canonical questions, with their key
    hash: str
    answers: Optional[Dict[str, str]]   # None until `quiz submit`
    objective: Optional[Sealed]         # None until `quiz submit`: what the key says of each answer


class PendingQuiz(_PendingQuizAlways, total=False):
    """pending/quiz.json: the one quiz in progress, from `quiz new` until `quiz record`."""
    concepts: List[str]                 # a sheet only: the planned concept ids
    saved_answers: Dict[str, str]       # from `quiz save`, unchecked
    submitted_at: str


# What stands in for a quiz in progress whose file cannot be read (quizflow.DAMAGED_OLD).
DamagedQuiz = Dict[str, Optional[bool]]


# --- what the tutor sends ------------------------------------------------------------------

class Judgment(TypedDict, total=False):
    """The tutor's judgment of one answer, as sent to `quiz record`. A value may be of any kind
    until grading has checked it."""
    score: Any                          # a free response: from 0 to 1
    verdict: Any                        # an answer the key could not decide: "correct" or "incorrect"
    override: Any                       # a wrong objective answer counted right after all
    basis: Any                          # one of grading.OVERRIDE_BASES
    feedback: Any
    error_pattern: Any                  # stored as a result's "pattern"
    note: Any
    set_aside: Any                      # a reason in grading.SET_ASIDE
    not_transfer: Any                   # count a transfer question as an ordinary one, right or wrong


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
    """Marks that lower what an answer counts for (grading.lowering_marks)."""
    set_aside: str                      # a right answer left out of the count: a reason in grading.SET_ASIDE
    not_transfer: bool                  # a transfer question counted as an ordinary one, right or wrong


class Graded(_GradedAlways, LoweringMarks, total=False):
    """The final result of one answer (grading.apply_judgment)."""


class Result(Graded):
    """One entry of a quiz record's "results", in question order. A correction or a relabel
    changes it in place."""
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
    """A quiz's score over the answers that count."""
    partial_credit: List[PartialCredit]     # written answers that earned part of their credit


# --- the quiz record -----------------------------------------------------------------------

class _LogEntryAlways(TypedDict):
    n: int                              # from 1; entry 1 is always the recording
    command: str                        # "record", "amend" or "relabel"
    at: str                             # when the command was saved


class LogEntry(_LogEntryAlways, total=False):
    """One entry of a quiz record's "log" (quizlog): never edited or removed."""
    judgments: Dict[str, Judgment]      # "record": {question id: the judgment as sent}
    felt: Optional[str]                 # "record": None, "ok" or "hard"
    results: Dict[str, Graded]          # "record": {question id: the first result}
    changes: Dict[str, Change]          # "amend" and "relabel": {question id: the change as sent}


class WasGraded(TypedDict):
    verdict: str
    score: float


class Amended(TypedDict):
    """A quiz record's note of one corrected question."""
    basis: str
    at: str
    was: WasGraded


class WasLabeled(TypedDict):
    pattern: Optional[str]
    note: Optional[str]


class Relabeled(TypedDict):
    """A quiz record's note of one relabeled mistake."""
    at: str
    was: WasLabeled
    reason: str


class ReviewEntry(TypedDict, total=False):
    """The learner-facing entry for one question. An empty value is left out."""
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
    """What a passed test-out placed."""
    n: int
    by_domain: Dict[str, int]


class LeftForLater(TypedDict):
    """What a pass on a subject's capstone does not credit because it rests on a later subject."""
    ids: List[str]
    titles: List[str]
    waits_for: List[str]


class _GrantAlways(TypedDict):
    amount: int
    reason: str                         # "quiz:<concept id>", "module:<module id>", ...


class Grant(_GrantAlways, total=False):
    """One grant of XP as a quiz record keeps it (gamify.award). The last three fields are on the
    bonus for a completed module or subject."""
    title: str
    placed: int                         # how many of its concepts are placed and were never quizzed
    of: int                             # how many concepts it has


class RowPart(TypedDict, total=False):
    """What a sheet did to one of its concepts."""
    before: Row
    quality: Optional[str]
    after: Row


class TaggedMistakes(TypedDict):
    before: List[Dict[str, Any]]
    after: List[Dict[str, Any]]


class _QuizBeingGradedAlways(TypedDict):
    quiz_id: str
    kind: str
    concept: Optional[str]              # None for a placement check and for a sheet
    title: str
    date: str                           # the learner's local day of `quiz record`; a correction keeps it
    created_at: str                     # when `quiz new` ran
    recorded_at: str                    # when `quiz record` ran
    hash: str                           # quizschema.content_hash of the questions
    felt: Optional[str]                 # None, "ok" or "hard"
    questions: List[Question]
    answers: Dict[str, str]
    results: List[Result]


class _QuizSometimes(TypedDict, total=False):
    concepts: List[str]                 # a sheet only: the planned concept ids
    # These three are not on a placement check; on a sheet they are under "per_concept".
    before: Row                         # the row before the quiz; each correction grades again from it
    after: Row
    quality: Optional[str]              # the review schedule's quality (sm2); removed when a pass becomes a fail
    per_concept: Dict[str, RowPart]     # a sheet only
    seeded: List[str]                   # the concepts this quiz placed
    credited: Credited
    subject_credit: str                 # a pass on a subject's capstone: the subject
    left_for_later: LeftForLater        # the same pass: what waits for a later subject
    tagged: Dict[str, TaggedMistakes]   # a capstone test-out: the kept mistakes of each other concept a question named
    xp: List[Grant]                     # a later grading adds to it; none is removed
    badges: List[str]                   # the same
    amended: Dict[str, Amended]
    relabeled: Dict[str, Relabeled]


class QuizBeingGraded(_QuizBeingGradedAlways, _QuizSometimes, total=False):
    """A quiz record while `quiz record` builds it. Once it has the four fields below it is a
    QuizRecord (quizflow._whole). Never stored in this form."""
    score: Score
    passed: bool
    log: List[LogEntry]
    review: List[ReviewEntry]


class _QuizRecordAlways(_QuizBeingGradedAlways):
    score: Score
    passed: bool                        # on a sheet it decides nothing: a topic's outcome is quizflow._passed_on
    review: List[ReviewEntry]
    log: List[LogEntry]


class QuizRecord(_QuizRecordAlways, _QuizSometimes, total=False):
    """quizzes/YYYY-MM/<quiz id>.json: one recorded quiz, written at `quiz record` and again at
    each correction and relabel (quizflow._save_files)."""


# For a helper that both `quiz record` and `quiz amend` call. It may read "score", "passed", "log"
# and "review" only where its caller has set them.
EitherQuiz = Union[QuizBeingGraded, QuizRecord]

# A record that may lack fields, so its readers use .get: an empty table where the folder holds no
# record that can be read (replay._record_here), or a record cut down to some of its questions
# (quizflow._earlier_quizzes).
PartialRecord = Dict[str, Any]


# --- the payloads of the quiz events -------------------------------------------------------
# The classes below are the "payload" of each event in the day's history file (EVENT in shape.py). Inside a
# replay store.commit adds the two fields of Replayed to any of them.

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
    saved: List[str]                    # ids only, never the answers
    answered: int                       # how many questions hold a saved answer afterward


class QuizSavePayload(_QuizSavePayloadAlways, Replayed, total=False):
    """The payload of a quiz_save event."""


class _QuizDroppedPayloadAlways(TypedDict):
    quiz_id: Optional[str]              # None when the file could not be read


class QuizDroppedPayload(_QuizDroppedPayloadAlways, Replayed, total=False):
    """The payload of a quiz_discard event (dropped by `quiz discard` or by a replay) and of a
    quiz_expired event (left too long, then replaced by a new quiz or plan). For a file that could not
    be read, a quiz_discard leaves out "kind" and "concept", and a quiz_expired holds None for both."""
    kind: Optional[str]
    concept: Optional[str]
    damaged: bool                       # True, only for a file that could not be read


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
    n_correct: int
    total: int
    percent: int
    quality: Union[None, str, Dict[str, Optional[str]]]    # on a sheet {concept id: quality}
    questions: List[GradedQuestion]


class GradedPayload(_GradedPayloadAlways, Replayed, total=False):
    """The payload of a quiz_record, a testout_failed (a test-out not passed) or a quiz_amend event.
    The last three fields are on a quiz_amend only."""
    concepts: List[str]                 # a sheet only: the concepts graded by this command
    amended: Dict[str, WasAmended]      # EVERY question amended so far, not only this correction's
    log_n: int                          # the log entry this event committed (quizlog.event_fields)
    changes: Dict[str, Change]          # that entry's changes


class RelabeledQuestion(TypedDict):
    id: str
    was: Optional[str]                  # the old pattern
    now: Optional[str]                  # the new one
    reason: str


class _RelabelPayloadAlways(TypedDict):
    quiz_id: str
    kind: str
    concept: Optional[str]
    relabeled: List[RelabeledQuestion]  # this relabel's only
    log_n: int
    changes: Dict[str, Change]


class RelabelPayload(_RelabelPayloadAlways, Replayed, total=False):
    """The payload of a quiz_relabel event."""
