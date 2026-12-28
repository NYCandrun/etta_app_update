"""The "log" of a recorded quiz: what the tutor sent, in order. Only this module writes it or reads it.

It is a list of typed.LogEntry, oldest first. Entry 1 is the first grading, and no entry is edited or removed.
The history event of a correction or relabel holds the entry's "log_n" and "changes" too. The event is saved before
the record file, so when that write fails, only the event holds what was sent.
"""

import collections
import copy
from typing import Dict, Final, List, Optional, Union, cast

from . import grading, store, typed
from .errors import EttaError

RECORD = "record"
AMEND = "amend"
RELABEL = "relabel"

# What held_changes returns for a question.
SAME = "same"
OTHER = "other"

_RESULT_FIELDS: Final = ("verdict", "score", "pattern", "note", "feedback", "overridden",
                         "set_aside", "not_transfer")
# {event type: the record field that notes the questions it changed}
_VIEW_OF = {"quiz_amend": "amended", "quiz_relabel": "relabeled"}


# --- writing -----------------------------------------------------------------------------

def begin(quiz: typed.QuizBeingGraded, judgments: Dict[str, typed.Judgment], felt) -> None:
    quiz["log"] = [{
        "n": 1, "command": RECORD, "at": quiz["recorded_at"],
        "judgments": {qid: copy.deepcopy(judgment) for qid, judgment in judgments.items()
                      if isinstance(judgment, dict)},
        "felt": felt,
        "results": {result["id"]: _as_first_graded(result) for result in quiz["results"]}}]


def _as_first_graded(result: typed.Result) -> typed.Graded:
    return cast(typed.Graded, {name: copy.deepcopy(result[name]) for name in _RESULT_FIELDS if name in result})


def add(quiz: typed.QuizRecord, command, changes: Dict[str, typed.Change], at) -> int:
    """Add the entry of a correction or relabel just applied and return its number. The quiz must have a log."""
    log = _own_log(quiz)
    entry: typed.LogEntry = {"n": len(log) + 1, "command": command, "at": at,
                             "changes": {qid: copy.deepcopy(change) for qid, change in changes.items()}}
    log.append(entry)
    return entry["n"]


def event_fields(quiz: typed.QuizRecord):
    """The payload fields for the event that commits the newest entry."""
    log = _own_log(quiz)
    return {"log_n": log[-1]["n"], "changes": copy.deepcopy(log[-1]["changes"])}


def _own_log(quiz: typed.QuizRecord) -> List[typed.LogEntry]:
    return cast(List[typed.LogEntry], _log_of(quiz))


def _log_of(record: Union[typed.QuizRecord, typed.PartialRecord]) -> Optional[List[typed.LogEntry]]:
    """The record's log, or None where it is missing or damaged."""
    log = record.get("log")
    if (isinstance(log, list) and log and all(isinstance(entry, dict) for entry in log)
            and log[0].get("command") == RECORD):
        return log
    return None


# --- reading: the entries of a record ------------------------------------------------------

def has_log(record: typed.QuizRecord) -> bool:
    return _log_of(record) is not None


def entries(record: Union[typed.QuizRecord, typed.PartialRecord]) -> List[typed.LogEntry]:
    log = _log_of(record)
    return copy.deepcopy(log) if log is not None else []


# --- reading: the first grading ------------------------------------------------------------

def first_judgments(record: typed.QuizRecord):
    """The judgments the tutor sent at first grading, as {"judgments": {question id: judgment}}. None when grading
    with them again does not give the same results. An answer that the key alone credited, and would not credit
    now, is listed under KEY_CREDITED instead (_key_credited_alone)."""
    questions = record.get("questions")
    answers = record.get("answers")
    results = {result.get("id"): result for result in record.get("results") or [] if isinstance(result, dict)}
    log = _log_of(record)
    if log is None or not isinstance(questions, list) or not isinstance(answers, dict):
        return None
    out = {}
    credited = []
    try:
        for question in questions:
            qid = question.get("id")
            result = results.get(qid)
            if result is None or qid not in answers:
                return None
            if _key_credited_alone(question, answers[qid], log[0]):
                credited.append(qid)
                continue
            judgment = _judgment_as_sent(question, answers[qid], log[0])
            if judgment is None:
                return None
            if judgment:
                out[qid] = judgment
    except (EttaError, KeyError, TypeError, ValueError, AttributeError):
        return None
    found: Dict[str, object] = {"judgments": out}
    if credited:
        found[KEY_CREDITED] = credited
    return found


# `quiz record` reads this key only in a replay. In the tutor's judgments file it is refused.
KEY_CREDITED = "key_credited"


def key_credited(found):
    named = _dict(found).get(KEY_CREDITED)
    return [qid for qid in named if isinstance(qid, str)] if isinstance(named, list) else []


def override_basis(record: typed.QuizRecord, qid):
    """The basis the tutor gave for crediting an answer at first grading ("key_error" or "equivalent_answer"), or
    None. This includes a verdict on an answer the checker could not read, which "overridden" does not mark."""
    log = _log_of(record)
    if log is None:
        return None
    judgment = _dict(_dict(log[0].get("judgments")).get(qid))
    if (_dict(_dict(log[0].get("results")).get(qid)).get("verdict") != "correct"
            or "correct" not in (judgment.get("verdict"), judgment.get("override"))):
        return None
    return judgment.get("basis")


_FirstResult = collections.namedtuple(
    "_FirstResult", ("verdict", "score", "pattern", "note", "overridden", "set_aside", "not_transfer"))


def _judgment_as_sent(question, answer, recording):
    """The judgment sent for one question ({} when none was), or None when grading with it gives another result now."""
    qid = question["id"]
    judgment = _dict(recording["judgments"].get(qid))
    first = _first_kept(recording, qid)
    objective = grading.grade_objective(question, answer)
    again = grading.apply_judgment(question, objective, judgment)
    if not _gives_again(again, first, _override_still_needed(first, objective)):
        return None
    return judgment


def _first_kept(recording, qid):
    kept = recording["results"][qid]
    return _FirstResult(kept["verdict"], kept["score"], kept["pattern"], kept["note"],
                        bool(kept["overridden"]), kept.get("set_aside") or None, bool(kept.get("not_transfer")))


def _key_credited_alone(question, answer, recording):
    """Whether the key alone credited this answer at first grading, but the checker, stricter now, would not. A
    replay keeps the credit, because nobody can be asked to judge an old quiz."""
    qid = question["id"]
    if recording["judgments"].get(qid) not in (None, {}):
        return False
    first = _first_kept(recording, qid)
    if ((first.verdict, first.score, first.pattern, first.note) != ("correct", 1.0, None, None)
            or first.overridden or first.set_aside is not None or first.not_transfer):
        return False
    objective = grading.grade_objective(question, answer)
    return (objective is not None and objective["verdict"] != "correct"
            and objective["learner_answer"] != grading.BLANK)


def _override_still_needed(first, objective):
    """Whether an answer overridden at first grading must come out overridden again: not when the checker now credits
    it or leaves it to the tutor."""
    return first.overridden and not (objective is not None and objective["verdict"] != "incorrect")


def _gives_again(again, first, override_needed):
    return ((again["verdict"], again["score"], again["pattern"]) == (first.verdict, first.score, first.pattern)
            and (not override_needed or again["overridden"])
            and (again.get("set_aside"), bool(again.get("not_transfer"))) == (first.set_aside, first.not_transfer))


# --- reading: one change, for the replay -----------------------------------------------------

def event_ref(payload):
    """What a replay keeps of a quiz_amend or quiz_relabel event, for changes_of."""
    payload = _dict(payload)
    ref = {}
    if isinstance(payload.get("changes"), dict):
        ref["changes"] = copy.deepcopy(payload["changes"])
    return ref


def changes_of(ref):
    """{question id: change} to send to `quiz amend` again."""
    ref = _dict(ref)
    return copy.deepcopy(ref["changes"]) if isinstance(ref.get("changes"), dict) else {}


def held_changes(record: Union[typed.QuizRecord, typed.PartialRecord], changes: Dict[str, typed.Change]):
    """{question id: SAME or OTHER} for those of `changes` where `record` already holds a change of the same kind:
    SAME when both decide the same thing. A mistake that already has a relabel's new label is SAME, logged or not."""
    found = {}
    kept = entries(record)
    labels = {result.get("id"): result.get("pattern") for result in record.get("results") or []
              if isinstance(result, dict)}
    for qid, change in changes.items():
        relabel = _basis(change) == RELABEL
        for entry in reversed(kept):
            if entry.get("command") == (RELABEL if relabel else AMEND) and qid in (entry.get("changes") or {}):
                same = _decides(record, qid, entry["changes"][qid]) == _decides(record, qid, change)
                found[qid] = SAME if same else OTHER
                break
        else:
            if relabel and labels.get(qid) and labels[qid] == _decides(record, qid, change)[1]:
                found[qid] = SAME
    return found


def _decides(record: Union[typed.QuizRecord, typed.PartialRecord], qid, change: typed.Change):
    """(basis, outcome) of a change, ignoring its feedback, note and reason. The outcome is a relabel's new label,
    None for a basis that leaves the score alone, and otherwise the score the answer is raised to."""
    change = _dict(change)
    basis = change.get("basis")
    if basis == RELABEL:
        return basis, grading.sanitize_pattern(change.get("error_pattern"))
    if basis in grading.SET_ASIDE or basis == "not_transfer":
        return basis, None
    kinds = {question.get("id"): question.get("type") for question in record.get("questions") or []
             if isinstance(question, dict)}
    score = change.get("score")
    if kinds.get(qid) == "free_response" and score is not None:
        return basis, float(score) if grading.usable_score(score) else score
    return basis, 1.0


def _basis(change: typed.Change):
    return change.get("basis") if isinstance(change, dict) else None


# --- a record file behind its history ---------------------------------------------------------

def logged_changes(home):
    """{quiz id: its quiz_amend and quiz_relabel events, oldest first}. Reads the whole history, because a new time
    zone can put a correction under a day before the quiz's own."""
    found = {}
    for event in store.iter_events(home):
        payload = event.get("payload")
        if (event.get("type") in _VIEW_OF and isinstance(payload, dict)
                and isinstance(payload.get("quiz_id"), str)):
            found.setdefault(payload["quiz_id"], []).append(event)
    return found


def owed(home, quiz: typed.QuizRecord):
    """The oldest change to a recorded quiz that the history holds and its record file does not, or None:
    {"event", "key": "amended" or "relabeled", "ids": question ids, "changes": as sent}.

    This happens when `quiz amend` stops after saving to the history and before writing the record file. The same
    command, sent again, then writes only the files: grading again would count the change twice."""
    return owed_among(quiz, logged_changes(home).get(quiz["quiz_id"]) or [])


def owed_among(quiz: typed.QuizRecord, events):
    """`owed`, given the quiz's change events, oldest first."""
    log = _log_of(quiz)
    if log is None:
        return None
    for event in events:
        payload = event["payload"]
        if _names_its_entry(payload) and payload["log_n"] > len(log):
            return {"event": event, "key": _VIEW_OF[event["type"]], "ids": list(payload["changes"]),
                    "changes": payload["changes"]}
    return None


def _names_its_entry(payload):
    number = payload.get("log_n")
    return bool(_dict(payload.get("changes"))) and isinstance(number, int) and not isinstance(number, bool)


def same_command(quiz: typed.QuizRecord, waiting, key, named):
    """Whether the command just sent repeats `waiting` (from `owed`): the same kind of change (`key`), the same
    questions and the same decision for each. `named` is {question id: change}."""
    if waiting["key"] != key or sorted(named) != sorted(waiting["ids"]):
        return False
    sent = waiting["changes"]
    return all(_decides(quiz, qid, named[qid]) == _decides(quiz, qid, sent[qid]) for qid in named)


def same_amendment(payload, waiting):
    """Whether a correction graded again gives what the history holds (`waiting`, from `owed`): the same basis and
    result for each of its questions, and the same score."""
    def said(source):
        by_id = {entry.get("id"): entry for entry in source.get("questions") or [] if isinstance(entry, dict)}
        bases = source.get("amended") if isinstance(source.get("amended"), dict) else {}
        return ([(qid, (bases.get(qid) or {}).get("basis"),
                  {key: value for key, value in (by_id.get(qid) or {}).items() if key != "pattern"})
                 for qid in sorted(waiting["ids"])],
                source.get("n_correct"), source.get("total"), source.get("percent"))
    return said(payload) == said(waiting["event"]["payload"])


# --- small helpers ---------------------------------------------------------------------------

def _dict(value):
    return value if isinstance(value, dict) else {}
