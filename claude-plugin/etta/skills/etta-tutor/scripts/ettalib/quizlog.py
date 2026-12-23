"""The log of a recorded quiz: what the tutor sent, in order. The only code that writes it or reads it.

A quiz record's "results", "amended" and "relabeled" hold the outcome of each command; the log holds the
commands as they were sent, for the replay of a sitting on another device and for finishing a correction
whose files could not be written.

"log" is a list in the quiz record, oldest first. An entry is never edited or removed. Each has

  "n"          its number, from 1. Entry 1 is always the recording.
  "command"    "record", "amend" or "relabel".
  "at"         when the command was saved (ISO, UTC).
  for "record":
  "judgments"  {question id: the judgment as the tutor sent it}.
  "felt"       None, "ok" or "hard".
  "results"    {question id: the first result, its _RESULT_FIELDS}.
  for "amend" and "relabel":
  "changes"    {question id: the change as the tutor sent it}.

The quiz_amend or quiz_relabel event that commits an entry carries its number ("log_n") and a copy of its
"changes". The event is saved before the record file is written, so when that write fails the event is
the only place that still holds what was sent.

Every record this engine writes has a log. One without was changed by hand or damaged. It is not given a
log, and what was sent is never worked out from its results: `quiz amend` refuses it, and a replay does
not carry it.

This module changes nothing in a record but "log", and writes no file.
"""

import collections
import copy
from typing import Dict, Final, List, Optional, Union, cast

from . import grading, store, typed
from .errors import EttaError

RECORD = "record"
AMEND = "amend"
RELABEL = "relabel"

# How a record holds a change to one question (held_changes).
SAME = "same"
OTHER = "other"

# What entry 1 keeps of a question's first result (the last two only when set).
_RESULT_FIELDS: Final = ("verdict", "score", "pattern", "note", "feedback", "overridden",
                         "set_aside", "not_transfer")
# The event types that commit a change, and where the record notes each one's questions.
_VIEW_OF = {"quiz_amend": "amended", "quiz_relabel": "relabeled"}


# --- writing -----------------------------------------------------------------------------

def begin(quiz: typed.QuizBeingGraded, judgments: Dict[str, typed.Judgment], felt) -> None:
    """Start the log of a quiz that `quiz record` has just graded, with entry 1. `judgments` is
    {question id: judgment} as the tutor sent it; one that is not an object counted for nothing and
    is left out."""
    quiz["log"] = [{
        "n": 1, "command": RECORD, "at": quiz["recorded_at"],
        "judgments": {qid: copy.deepcopy(judgment) for qid, judgment in judgments.items()
                      if isinstance(judgment, dict)},
        "felt": felt,
        "results": {result["id"]: _as_first_graded(result) for result in quiz["results"]}}]


def _as_first_graded(result: typed.Result) -> typed.Graded:
    return cast(typed.Graded, {name: copy.deepcopy(result[name]) for name in _RESULT_FIELDS if name in result})


def add(quiz: typed.QuizRecord, command, changes: Dict[str, typed.Change], at) -> int:
    """Add the entry of a correction (AMEND) or a relabel (RELABEL) just applied to `quiz`, and
    return its number. The caller has made sure that the record has a log (has_log)."""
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
    """The record's log when it has one that starts with the recording, else None."""
    log = record.get("log")
    if (isinstance(log, list) and log and all(isinstance(entry, dict) for entry in log)
            and log[0].get("command") == RECORD):
        return log
    return None


# --- reading: the entries of a record ------------------------------------------------------

def has_log(record: typed.QuizRecord) -> bool:
    return _log_of(record) is not None


def entries(record: Union[typed.QuizRecord, typed.PartialRecord]) -> List[typed.LogEntry]:
    """A copy of the entries of a record's log, oldest first; empty for a record without one."""
    log = _log_of(record)
    return copy.deepcopy(log) if log is not None else []


# --- reading: the first grading ------------------------------------------------------------

def first_judgments(record: typed.QuizRecord):
    """{"judgments": {question id: judgment}} as the tutor sent them at first grading, or None when
    they do not give every question's first result again (or the record has no log, or a shape this
    code does not expect).

    Each judgment is run through grading.apply_judgment here, under the checker as it is now. An answer
    the key credited at first grading and no longer credits (_key_credited_alone) is not worked out
    again: its id is listed under KEY_CREDITED, a key left out when there is none, and `quiz record`
    credits it again in a replay."""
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


# Read by `quiz record` in a replay alone; in a judgments file the tutor sends it is refused.
KEY_CREDITED = "key_credited"


def key_credited(found):
    named = _dict(found).get(KEY_CREDITED)
    return [qid for qid in named if isinstance(qid, str)] if isinstance(named, list) else []


def override_basis(record: typed.QuizRecord, qid):
    """The basis the tutor gave when it credited one answer at first grading ("key_error" or
    "equivalent_answer"), or None. That is an override of the key's "incorrect", or a verdict on an
    answer the checker could not read, which nothing else marks as an override."""
    log = _log_of(record)
    if log is None:
        return None
    judgment = _dict(_dict(log[0].get("judgments")).get(qid))
    if (_dict(_dict(log[0].get("results")).get(qid)).get("verdict") != "correct"
            or "correct" not in (judgment.get("verdict"), judgment.get("override"))):
        return None
    return judgment.get("basis")


# The first result of one question. `overridden`: the tutor overrode the answer key.
_FirstResult = collections.namedtuple(
    "_FirstResult", ("verdict", "score", "pattern", "note", "overridden", "set_aside", "not_transfer"))


def _judgment_as_sent(question, answer, recording):
    """The judgment the tutor sent for one question (empty when none was), or None when it does not
    give the first result again."""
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
    """Whether the key credited this answer at first grading with nothing sent for it, and the
    checker as it is now does not: it has been made stricter since 1.16.0, which credited
    "3*4+(2^3)" typed back for "Compute 3*4+2^3". Nobody can be asked for a verdict on an old
    sitting, so such an answer keeps the credit it had.

    False when any judgment was sent, or the first result is not the key's plain credit: the judgment
    must then give that result again (_judgment_as_sent)."""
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
    """Whether an override made at first grading must still show as one. Not when the checker reads
    the answer better than it did then, and now credits it or leaves it to the tutor."""
    return first.overridden and not (objective is not None and objective["verdict"] != "incorrect")


def _gives_again(again, first, override_needed):
    return ((again["verdict"], again["score"], again["pattern"]) == (first.verdict, first.score, first.pattern)
            and (not override_needed or again["overridden"])
            and (again.get("set_aside"), bool(again.get("not_transfer"))) == (first.set_aside, first.not_transfer))


# --- reading: one change, for the replay -----------------------------------------------------

def event_ref(payload):
    """What a replay keeps of a quiz_amend or quiz_relabel event to send its change again later
    (changes_of): a copy of its "changes", as plain JSON values."""
    payload = _dict(payload)
    ref = {}
    if isinstance(payload.get("changes"), dict):
        ref["changes"] = copy.deepcopy(payload["changes"])
    return ref


def changes_of(ref):
    """{question id: change} to send to `quiz amend` again; empty when the event carried none."""
    ref = _dict(ref)
    return copy.deepcopy(ref["changes"]) if isinstance(ref.get("changes"), dict) else {}


def held_changes(record: Union[typed.QuizRecord, typed.PartialRecord], changes: Dict[str, typed.Change]):
    """{question id: SAME or OTHER} for each of `changes` where `record` already holds a change of the
    same kind (a correction or a relabel): SAME when it decides the same thing (_decides). Other
    questions are left out. A mistake that already carries the label a relabel would give it is SAME,
    even when no entry gave it that label."""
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
    """(basis, outcome) of one change: what it decides, whatever words went with it. The outcome is a
    relabel's new label, None for a basis that only adds a mark, and otherwise the score the answer
    is raised to."""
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
    """{quiz id: its quiz_amend and quiz_relabel events, oldest first}. The whole history is read: a
    change of time zone can file a change under a day before the day of the quiz."""
    found = {}
    for event in store.iter_events(home):
        payload = event.get("payload")
        if (event.get("type") in _VIEW_OF and isinstance(payload, dict)
                and isinstance(payload.get("quiz_id"), str)):
            found.setdefault(payload["quiz_id"], []).append(event)
    return found


def owed(home, quiz: typed.QuizRecord):
    """The oldest change to a recorded quiz that the history holds and its record file does not show,
    or None: {"event", "key": "amended" or "relabeled", "ids": question ids, "changes": as sent}.

    `quiz amend` leaves this when the change was saved and the record file could not be written just
    after, or the save was cut short after the history line. Grading again from the file would count
    the change twice; the same command, sent again, finishes the file step instead."""
    return owed_among(quiz, logged_changes(home).get(quiz["quiz_id"]) or [])


def owed_among(quiz: typed.QuizRecord, events):
    """`owed`, given the quiz's change events, oldest first. A record file shows a change when its log
    reaches the event's "log_n"."""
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
    """Whether the command just sent is the change that waits for its files (`waiting`, from owed):
    the same kind of change (`key`), to the same questions (`named`: {question id: change}), deciding
    the same for each. A retry with another score or label is another change."""
    if waiting["key"] != key or sorted(named) != sorted(waiting["ids"]):
        return False
    sent = waiting["changes"]
    return all(_decides(quiz, qid, named[qid]) == _decides(quiz, qid, sent[qid]) for qid in named)


def same_amendment(payload, waiting):
    """Whether the amendment just worked out again is the one the history holds: the same basis and
    new result for each owed question, and the same score."""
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
