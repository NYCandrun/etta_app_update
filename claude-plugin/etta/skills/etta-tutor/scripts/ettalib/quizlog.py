"""The log of a recorded quiz: what the tutor sent, in order, written and read in one place.

A recorded quiz is changed later only by `quiz amend`, as a correction (it changes what an
answer counts for) or as a relabel (it changes the error pattern noted on a wrong answer).
The quiz record keeps the outcome of each command in "results", "amended" and "relabeled".
Those are views: they are overwritten or added to, and none of them says what was sent.
Every reader that needs the commands themselves (the replay of a sitting on another device,
the finishing of a correction whose files could not be written) once worked them out
backward from those views, each reader in its own way. This module ends that: the commands
are stored as they were sent, and this is the only code that writes them or reads them
(docs/design/QUIZ-CORRECTIONS.md).

WHAT IS STORED

In the quiz record, one key, "log": a list, oldest first. An entry is never edited or
removed; entries are only added. Each has

  "n"          its number, from 1. Entry 1 is always the recording.
  "command"    "record", "amend" or "relabel".
  "at"         when the command was saved (ISO, UTC): the record's "recorded_at", or the
               time "amended" or "relabeled" keeps for the questions of that command.
  for "record":
  "judgments"  {question id: the judgment as the tutor sent it}.
  "felt"       None, "ok" or "hard".
  "results"    {question id: the first result}: "verdict", "score", "pattern", "note",
               "feedback", "overridden", and "set_aside" or "not_transfer" when so marked.
  for "amend" and "relabel":
  "changes"    {question id: the change as the tutor sent it}: its "basis" with the
               "verdict" or "score" and "feedback" of a correction, or the
               "error_pattern", "note" and "reason" of a relabel.

In the history, the quiz_amend or quiz_relabel event that commits an entry carries two more
payload fields: "log_n", the entry's number, and "changes", a copy of the entry's changes.
The copy is there because the event is saved before the record file is written: when that
write fails, the event is the only place that still holds what was sent.

A RECORD WITHOUT A LOG

Every record this engine writes has a log, and every change event the two fields. The
rules that once worked the commands out backward, for a record written before the log
existed, are gone (1.15 reads no record of an earlier data format). A record whose log is
missing or is not a log (the file was changed by hand, or damaged) is not given one and is
not read another way: has_log says so, `quiz amend` refuses it (quizflow.amend), a replay
names the quiz as not carried (first_judgments gives None), and it is not counted as behind
its history (owed). An event that does not name its entry is not read either.

WHAT THIS MODULE OWNS

Writing "log" (begin, add) and the two event fields (event_fields); every reading of them;
and the three questions built on them: which judgments give a quiz's first results again
(first_judgments, with the answers the key credited then and no longer does), which changes
an event committed (event_ref, changes_of), and whether a record file is behind its history
(owed).

WHAT IT MUST NEVER DO

- Add a log to a record that has none, or edit or remove an entry of one.
- Change a result, a score or anything else in a record besides "log": quizflow grades.
- Write a file or save the state. It reads the history (logged_changes) and nothing else.
- Make up what was never stored.

READING ORDER

begin, add and event_fields (what is written); has_log and entries; first_judgments and
its helpers, then override_basis (the first grading); event_ref, changes_of and
held_changes (a change, for the replay); then logged_changes, owed and the comparisons
that decide whether a command sent again is the one that was saved.
"""

import collections
import copy
from typing import Dict, Final, List, Optional, Union, cast

from . import grading, store, typed
from .errors import EttaError

RECORD = "record"
AMEND = "amend"
RELABEL = "relabel"

# How a record already holds a change to one question (held_changes).
SAME = "same"
OTHER = "other"

# The fields of a question's first result that entry 1 keeps (the two marks only when set).
_RESULT_FIELDS: Final = ("verdict", "score", "pattern", "note", "feedback", "overridden",
                         "set_aside", "not_transfer")
# The event types that commit a change, and where the record keeps each one's questions.
_VIEW_OF = {"quiz_amend": "amended", "quiz_relabel": "relabeled"}


# --- writing -----------------------------------------------------------------------------

def begin(quiz: typed.QuizBeingGraded, judgments: Dict[str, typed.Judgment], felt) -> None:
    """Start the log of a quiz that `quiz record` has just graded: entry 1, the recording.

    `quiz` holds its "recorded_at" and its "results" as first graded; `judgments` is
    {question id: judgment} as the tutor sent it, keyed by the quiz's own question ids. A
    judgment that is not an object counted for nothing and is left out."""
    quiz["log"] = [{
        "n": 1, "command": RECORD, "at": quiz["recorded_at"],
        "judgments": {qid: copy.deepcopy(judgment) for qid, judgment in judgments.items()
                      if isinstance(judgment, dict)},
        "felt": felt,
        "results": {result["id"]: _as_first_graded(result) for result in quiz["results"]}}]


def _as_first_graded(result: typed.Result) -> typed.Graded:
    """What the log keeps of a result as first graded: a copy of the fields a correction or
    a relabel may change (_RESULT_FIELDS), in that order."""
    return cast(typed.Graded, {name: copy.deepcopy(result[name]) for name in _RESULT_FIELDS if name in result})


def add(quiz: typed.QuizRecord, command, changes: Dict[str, typed.Change], at) -> int:
    """Add the entry of a correction (AMEND) or a relabel (RELABEL) that has just been
    applied to `quiz`, and return its number.

    `changes` is {question id: the change as sent}, and `at` the time the command is saved
    (ISO text). The record has a log: quizflow.amend refuses one that has none (has_log)."""
    log = _own_log(quiz)
    entry: typed.LogEntry = {"n": len(log) + 1, "command": command, "at": at,
                             "changes": {qid: copy.deepcopy(change) for qid, change in changes.items()}}
    log.append(entry)
    return entry["n"]


def event_fields(quiz: typed.QuizRecord):
    """The payload fields for the event that commits the entry `add` has just made:
    {"log_n", "changes"}."""
    log = _own_log(quiz)
    return {"log_n": log[-1]["n"], "changes": copy.deepcopy(log[-1]["changes"])}


def _own_log(quiz: typed.QuizRecord) -> List[typed.LogEntry]:
    """The log of a record that is being changed. It has one: quizflow refuses to change a
    record without (has_log) before it calls `add`, so nothing is checked again here."""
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
    """Whether a quiz record holds its log: a list of entries that starts with the
    recording. Every record this engine writes does; one that does not was changed by hand
    or damaged, and no command is worked out for it."""
    return _log_of(record) is not None


def entries(record: Union[typed.QuizRecord, typed.PartialRecord]) -> List[typed.LogEntry]:
    """The entries of a quiz record's log, oldest first: copies, for reading. Empty for a
    record without a log (has_log)."""
    log = _log_of(record)
    return copy.deepcopy(log) if log is not None else []


# --- reading: the first grading ------------------------------------------------------------

def first_judgments(record: typed.QuizRecord):
    """{"judgments": {question id: judgment}} that give, question by question, the result the
    record held when it was first recorded, or None when they cannot be made to.

    They are the judgments the tutor sent, from entry 1 of the log, and the result they
    must give again is entry 1's. A record without a log gives None: what was sent is not
    worked out from what the record holds now.

    Nothing is taken on trust: each judgment is run through grading.apply_judgment here,
    under the checker as it is now, and the record is refused unless that gives the first
    result again: the same verdict, score and pattern, and the two marks that change what an
    answer counts for ("set_aside" and "not_transfer"), which decide the score and the
    credit as much as the verdict does. A record of a shape this code does not expect (a
    question that is not an object, a result without a verdict, a record changed by hand)
    is refused the same way, by the exceptions caught below.

    One result is repeated as it was and not worked out again: an answer the key credited
    at first grading with nothing sent for it, which the checker as it is now no longer
    credits (_key_credited_alone). Its question id is named under KEY_CREDITED beside
    "judgments", and no judgment is made up for it: `quiz record` credits it again when a
    replay sends this (quizflow.record). The key is left out when there is no such answer."""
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


# Beside "judgments" in what first_judgments gives: the ids of the answers the key credited
# at first grading that the checker no longer credits. Read by `quiz record` in a replay
# alone (key_credited); in a judgments file the tutor sends, it is refused like any other
# key beside "judgments".
KEY_CREDITED = "key_credited"


def key_credited(found):
    """The question ids that `found` (what first_judgments gave) names as credited by the
    key at first grading; none when it names none, or is not what first_judgments gives."""
    named = _dict(found).get(KEY_CREDITED)
    return [qid for qid in named if isinstance(qid, str)] if isinstance(named, list) else []


def override_basis(record: typed.QuizRecord, qid):
    """The basis the tutor gave when it credited one question's answer at first grading
    ("key_error" or "equivalent_answer"), from entry 1 of the log: the result there is
    correct, and the judgment sent says "correct" and gives the basis. That is an override
    of the key's "incorrect", and it is as much the tutor's verdict on an answer the checker
    could not read ("three" where the key holds a number), which nothing marks as an
    override (C420). None when the tutor credited nothing then or gave no basis, and for a
    record without a log, which cannot tell."""
    log = _log_of(record)
    if log is None:
        return None
    judgment = _dict(_dict(log[0].get("judgments")).get(qid))
    if (_dict(_dict(log[0].get("results")).get(qid)).get("verdict") != "correct"
            or "correct" not in (judgment.get("verdict"), judgment.get("override"))):
        return None
    return judgment.get("basis")


# What a quiz's first record held for one question: the result the replayed grading must give
# again. `overridden` is whether the tutor then overrode the answer key.
_FirstResult = collections.namedtuple(
    "_FirstResult", ("verdict", "score", "pattern", "note", "overridden", "set_aside", "not_transfer"))


def _judgment_as_sent(question, answer, recording):
    """The judgment the tutor sent for one question (an empty dict when none was sent), from
    the log's first entry, or None when it no longer gives the first result that entry
    keeps."""
    qid = question["id"]
    judgment = _dict(recording["judgments"].get(qid))
    first = _first_kept(recording, qid)
    objective = grading.grade_objective(question, answer)
    again = grading.apply_judgment(question, objective, judgment)
    if not _gives_again(again, first, _override_still_needed(first, objective)):
        return None
    return judgment


def _first_kept(recording, qid):
    """The result the log's first entry keeps for one question."""
    kept = recording["results"][qid]
    return _FirstResult(kept["verdict"], kept["score"], kept["pattern"], kept["note"],
                        bool(kept["overridden"]), kept.get("set_aside") or None, bool(kept.get("not_transfer")))


def _key_credited_alone(question, answer, recording):
    """Whether the key credited this answer at first grading with nothing sent for it, and
    the checker as it is now does not (it leaves the answer to the tutor, or marks it wrong).

    The log's first entry shows it: it holds no judgment for the question, and the result
    it keeps is the key's plain credit (correct, the whole score, no label, no override,
    neither mark). With nothing sent, only the checker gives that result, so the checker of
    the day did, and it has been made stricter since ("3*4+(2^3)" typed back for "Compute
    3*4+2^3" was credited by 1.16.0 and is now left to the tutor). The learner sat that quiz
    and was given that result, and nobody can be asked for a verdict now, so the answer is
    repeated as it was graded then, and the sitting is carried with the score it had.

    Nothing else is let through by this. A judgment of any kind was sent for the question,
    or the first result is anything but that plain credit: the judgment must give the
    first result again (_judgment_as_sent). A written answer is never the key's to credit,
    and a blank is credited by nothing."""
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
    """Whether an override the tutor made at first grading must still show as one. Not when
    the checker reads this answer better than when it was recorded (a mixed number, an
    option typed in its own letter case): what the tutor had to override then, the key now
    credits or leaves to the tutor's verdict."""
    return first.overridden and not (objective is not None and objective["verdict"] != "incorrect")


def _gives_again(again, first, override_needed):
    """Whether a result graded again is the first result: the same verdict, score and pattern,
    still an override where one is still needed, and the same two marks ("set_aside" and "not_transfer")."""
    return ((again["verdict"], again["score"], again["pattern"]) == (first.verdict, first.score, first.pattern)
            and (not override_needed or again["overridden"])
            and (again.get("set_aside"), bool(again.get("not_transfer"))) == (first.set_aside, first.not_transfer))


# --- reading: one change, for the replay -----------------------------------------------------

def event_ref(payload):
    """What a replay keeps of a quiz_amend or quiz_relabel event so that it can send the
    event's change again later without going back to the event (changes_of reads it): a
    copy of the changes the event carries, {"changes": ...}. Plain JSON values only. An
    event that does not carry its changes gives a ref without any."""
    payload = _dict(payload)
    ref = {}
    if isinstance(payload.get("changes"), dict):
        ref["changes"] = copy.deepcopy(payload["changes"])
    return ref


def changes_of(ref):
    """{question id: change} that the event behind `ref` (event_ref) committed, to be sent to
    `quiz amend` again: the event's own copy of what was sent. Empty when the event carried
    none: they are not worked out from the quiz record."""
    ref = _dict(ref)
    return copy.deepcopy(ref["changes"]) if isinstance(ref.get("changes"), dict) else {}


def held_changes(record: Union[typed.QuizRecord, typed.PartialRecord], changes: Dict[str, typed.Change]):
    """{question id: SAME or OTHER} for each of `changes` that `record` already holds a change
    of the same kind for (a correction for a correction, a relabel for a relabel): SAME when
    it decides the same thing (_decides), OTHER when it does not. A question the record
    holds no such change for is left out, and so is every question when `record` is the
    empty table a replay passes for a quiz this folder has no record of.

    A mistake that already carries the label a relabel would give it counts as SAME, even
    when no entry gave it (the first grading of this record noted that label)."""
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
    """(basis, outcome) of one change to one question of `record`: what it decides, whatever
    words went with it. The outcome is the new label for a relabel, nothing for a basis that
    only adds a mark (a reason of grading.SET_ASIDE, or "not_transfer"), and otherwise the score the question is
    raised to: the score sent for a free response, 1 for any other question."""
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
    """The basis of one change ("key_error", "repeat", "relabel" and so on), or None when
    the change is not an object."""
    return change.get("basis") if isinstance(change, dict) else None


# --- a record file behind its history ---------------------------------------------------------

def logged_changes(home):
    """{quiz id: its quiz_amend and quiz_relabel events, oldest first} from this folder's
    history.

    The whole history is read, whatever the dates: a change is filed under the learner's day
    when it was saved, which a change of time zone can put before the day of the quiz."""
    found = {}
    for event in store.iter_events(home):
        payload = event.get("payload")
        if (event.get("type") in _VIEW_OF and isinstance(payload, dict)
                and isinstance(payload.get("quiz_id"), str)):
            found.setdefault(payload["quiz_id"], []).append(event)
    return found


def owed(home, quiz: typed.QuizRecord):
    """The oldest change to a recorded quiz that the history holds and the quiz's record file
    does not show, or None: {"event", "key": "amended" or "relabeled", "ids": question ids,
    "changes": the changes as sent}.

    That is what `quiz amend` leaves when the change was saved and the record file could not
    be written just after (or the save itself was cut short after the history line). The
    record file is then behind the learner's record: grading from it again would count the
    change twice. Instead the same command, sent again, finishes the file step.

    None also for a record without a log (has_log): there is nothing to compare an event's
    entry with, and `quiz amend` refuses such a record by its own rule."""
    return owed_among(quiz, logged_changes(home).get(quiz["quiz_id"]) or [])


def owed_among(quiz: typed.QuizRecord, events):
    """`owed`, given the quiz's quiz_amend and quiz_relabel events, oldest first.

    Each event names the log entry it committed ("log_n", with the changes of that entry
    beside it), and the record file shows the change when its log reaches that number. An
    event that does not name its entry is passed over: this engine writes none."""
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
    """Whether a change event says which log entry it committed: a whole number under
    "log_n", with the changes of that entry beside it."""
    number = payload.get("log_n")
    return bool(_dict(payload.get("changes"))) and isinstance(number, int) and not isinstance(number, bool)


def same_command(quiz: typed.QuizRecord, waiting, key, named):
    """Is the command just sent the change that waits for its files (`waiting`, from owed)?

    `key` is "amended" or "relabeled" and `named` {question id: change} as sent now. It must
    be a change of the same kind to the same questions, and decide the same thing for each
    of them as the change the event kept (_decides): a retry with another score or another
    label is another change, not this one."""
    if waiting["key"] != key or sorted(named) != sorted(waiting["ids"]):
        return False
    sent = waiting["changes"]
    return all(_decides(quiz, qid, named[qid]) == _decides(quiz, qid, sent[qid]) for qid in named)


def same_amendment(payload, waiting):
    """Is the amendment just worked out again the one the history holds? Compared on what the
    command asked for: each owed question's basis and new result, and the score they give."""
    def said(source):
        """What one payload says of the owed questions: each one's basis and its result
        (its pattern left out), then the score."""
        by_id = {entry.get("id"): entry for entry in source.get("questions") or [] if isinstance(entry, dict)}
        bases = source.get("amended") if isinstance(source.get("amended"), dict) else {}
        return ([(qid, (bases.get(qid) or {}).get("basis"),
                  {key: value for key, value in (by_id.get(qid) or {}).items() if key != "pattern"})
                 for qid in sorted(waiting["ids"])],
                source.get("n_correct"), source.get("total"), source.get("percent"))
    return said(payload) == said(waiting["event"]["payload"])


# --- small helpers ---------------------------------------------------------------------------

def _dict(value):
    """`value` when it is a dict, else an empty one."""
    return value if isinstance(value, dict) else {}
