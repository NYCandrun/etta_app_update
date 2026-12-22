"""The log of a recorded quiz: what the tutor sent, in order, written and read in one place.

A recorded quiz is changed later only by `quiz amend`, as a correction (it changes what an
answer counts for) or as a relabel (it changes the error pattern noted on a wrong answer).
The quiz record keeps the outcome of each command in "results", "amended" and "relabeled".
Those are views: they are overwritten or added to, and none of them says what was sent.
Every reader that needs the commands themselves (the replay of a sitting on another device,
the finishing of a correction whose files could not be written) once worked them out
backward from those views, each reader in its own way. This module ends that: the commands
are stored as they were sent, and this is the only code that writes them, reads them, or
works them out for a record that an earlier engine wrote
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

RECORDS AND EVENTS FROM AN EARLIER ENGINE

A record without "log" stays that way for good: no command adds one, and the events of its
later changes carry neither field. For such a record the functions here give what the
record and its events let them work out, by the rules the replay used before the log
existed (first_judgments, _amend_changes), and nothing more: an override's basis, or the
note first written on a question corrected since, were never stored and are not made up.

An earlier engine that changes a record with a log saves the whole record, so the log is
kept but misses that change. `entries` finds the question in "amended" or "relabeled" that
no entry covers and fills that one entry by the same earlier rules. That engine can also
finish a change this engine saved and could not write to the record file: the event then
names an entry the log never gets, and `owed` takes the record's view as the sign that the
file shows the change (_owed_by_entry).

WHAT THIS MODULE OWNS

Writing "log" (begin, add) and the two event fields (event_fields); every reading of them;
the earlier-format rules; and the three questions built on them: which judgments give a
quiz's first results again (first_judgments), which changes an event committed
(event_ref, changes_of), and whether a record file is behind its history (owed).

WHAT IT MUST NEVER DO

- Add a log to a record that has none, or edit or remove an entry of one.
- Change a result, a score or anything else in a record besides "log": quizflow grades.
- Write a file or save the state. It reads the history (logged_changes) and nothing else.
- Make up what was never stored.
- Put a function call between a caller and the answer checker: first_judgments reaches
  grading.grade_objective through one helper, as the replay's own code did (see mathq on
  why the depth of that call matters).

READING ORDER

begin, add and event_fields (what is written); entries with the earlier-format rules
under it; first_judgments and its helpers, then override_basis (the first grading);
event_ref, changes_of and held_changes (a change, for the replay), with same_as_event and
event_holds (is an event of the newer record this change, whole or in part); then
logged_changes, owed and the comparisons that decide whether a command sent again is the
one that was saved.
"""

import collections
import copy

from . import clock, grading, store
from .errors import EttaError

RECORD = "record"
AMEND = "amend"
RELABEL = "relabel"

# How a record already holds a change to one question (held_changes).
SAME = "same"
OTHER = "other"

# The fields of a question's first result that entry 1 keeps (the two marks only when set).
_RESULT_FIELDS = ("verdict", "score", "pattern", "note", "feedback", "overridden",
                  "set_aside", "not_transfer")
# The event types that commit a change, and where the record keeps each one's questions.
_VIEW_OF = {"quiz_amend": "amended", "quiz_relabel": "relabeled"}
_COMMAND_OF = {"quiz_amend": AMEND, "quiz_relabel": RELABEL}


# --- writing -----------------------------------------------------------------------------

def begin(quiz, judgments, felt):
    """Start the log of a quiz that `quiz record` has just graded: entry 1, the recording.

    `quiz` holds its "recorded_at" and its "results" as first graded; `judgments` is
    {question id: judgment} as the tutor sent it, keyed by the quiz's own question ids. A
    judgment that is not an object counted for nothing and is left out."""
    quiz["log"] = [{
        "n": 1, "command": RECORD, "at": quiz["recorded_at"],
        "judgments": {qid: copy.deepcopy(judgment) for qid, judgment in judgments.items()
                      if isinstance(judgment, dict)},
        "felt": felt,
        "results": {result["id"]: {name: copy.deepcopy(result[name]) for name in _RESULT_FIELDS
                                   if name in result}
                    for result in quiz["results"]}}]


def add(quiz, command, changes, at):
    """Add the entry of a correction (AMEND) or a relabel (RELABEL) that has just been
    applied to `quiz`, and return its number.

    `changes` is {question id: the change as sent}, and `at` the time the command is saved
    (ISO text). A record without a log is left without one, and None is returned."""
    log = _log_of(quiz)
    if log is None:
        return None
    entry = {"n": len(log) + 1, "command": command, "at": at,
             "changes": {qid: copy.deepcopy(change) for qid, change in changes.items()}}
    log.append(entry)
    return entry["n"]


def event_fields(quiz):
    """The payload fields for the event that commits the entry `add` has just made:
    {"log_n", "changes"}. Empty for a record without a log, whose events stay as an earlier
    engine wrote them."""
    log = _log_of(quiz)
    if log is None or log[-1].get("command") not in (AMEND, RELABEL):
        return {}
    return {"log_n": log[-1]["n"], "changes": copy.deepcopy(log[-1]["changes"])}


def _log_of(record):
    """The record's log when it has one that starts with the recording, else None."""
    log = record.get("log")
    if (isinstance(log, list) and log and all(isinstance(entry, dict) for entry in log)
            and log[0].get("command") == RECORD):
        return log
    return None


# --- reading: the entries of any record ----------------------------------------------------

def entries(record):
    """The entries of a quiz record, oldest first: copies, for reading.

    From the log when the record has one. A record without one gives an entry 1 that holds
    only what is known of the recording (its time and "felt"; the judgments were never
    stored), then one "amend" entry for each time found in "amended" and one "relabel" entry
    for each time found in "relabeled", since one command stamps all its questions with one
    time. Such an entry has "n": None, and its changes are worked out by the earlier-format
    rules (_amend_changes, _relabel_changes).

    A record with a log may still hold a question in "amended" or "relabeled" that no entry
    covers (an earlier engine changed it): each is given an entry the same way, placed by
    its time."""
    log = _log_of(record)
    if log is None:
        found = [{"n": 1, "command": RECORD, "at": record.get("recorded_at"), "felt": record.get("felt")}]
    else:
        found = copy.deepcopy(log)
    covered = set((entry.get("command"), qid) for entry in found
                  for qid in (entry.get("changes") or {}))
    for entry in _earlier_format_entries(record, covered):
        later = [index for index, other in enumerate(found)
                 if index > 0 and str(other.get("at") or "") > str(entry["at"] or "")]
        found.insert(later[0] if later else len(found), entry)
    return found


def _earlier_format_entries(record, covered):
    """The "amend" and "relabel" entries worked out from "amended" and "relabeled", for the
    questions not in `covered` (a set of (command, question id)); oldest first."""
    groups = {}
    for command, view in ((AMEND, "amended"), (RELABEL, "relabeled")):
        for qid, kept in _dict(record.get(view)).items():
            if isinstance(kept, dict) and (command, qid) not in covered:
                groups.setdefault((str(kept.get("at") or ""), command), []).append(qid)
    found = []
    for (at, command), qids in sorted(groups.items()):
        qids = sorted(qids, key=_position_in(record))
        changes = _amend_changes(record, qids) if command == AMEND else _relabel_changes(record, qids)
        found.append({"n": None, "command": command, "at": at or None, "changes": changes})
    return found


def _position_in(record):
    """A sort key that puts question ids in the order of the record's questions."""
    order = [question.get("id") for question in record.get("questions") or [] if isinstance(question, dict)]
    return lambda qid: order.index(qid) if qid in order else len(order)


def _amend_changes(record, names):
    """The changes quiz amend needs to repeat an amendment of these questions, from the record.

    The earlier-format rule: an amendment raised a free response to the score the result now
    holds, made any other question correct, or added a lowering mark; so each change is the
    basis "amended" keeps, with that score or the verdict "correct", and the result's
    present feedback."""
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


def _relabel_changes(record, names):
    """The changes that repeat a relabel of these questions, from the record alone: the
    label and note the result holds now, and the reason "relabeled" keeps. The label of an
    answer corrected to right since is no longer in the record, and stays unknown (None)."""
    relabeled = _dict(record.get("relabeled"))
    results = {result.get("id"): result for result in record.get("results") or [] if isinstance(result, dict)}
    changes = {}
    for qid in names:
        kept, result = relabeled.get(qid), results.get(qid)
        if isinstance(kept, dict) and isinstance(result, dict):
            changes[qid] = _without_none({"basis": RELABEL, "error_pattern": result.get("pattern"),
                                          "note": result.get("note"), "reason": kept.get("reason")})
    return changes


# --- reading: the first grading ------------------------------------------------------------

def first_judgments(record, first_patterns):
    """{"judgments": {question id: judgment}} that give, question by question, the result the
    record held when it was first recorded, or None when they cannot be made to.

    For a record with a log they are the judgments the tutor sent, from entry 1, and the
    result they must give again is entry 1's. For a record without one they are worked
    backward from the record as it stands (an amended question as it stood before the
    amendment, a relabeled one under its first label), which is what the replay did before
    the log existed; `first_patterns` is then {question id: the pattern the quiz's first
    event logged} (patterns_in), for the questions amended since.

    Nothing is taken on trust: each judgment is run through grading.apply_judgment here,
    under the checker as it is now, and the record is refused unless that gives the first
    result again: the same verdict, score and pattern, and the two marks that lower what a
    right answer counts for ("set_aside" and "not_transfer"), which decide the score and the
    credit as much as the verdict does. A record of a shape this code does not expect (a
    question that is not an object, a result without a verdict, a record changed by hand)
    is refused the same way, by the exceptions caught below."""
    questions = record.get("questions")
    answers = record.get("answers")
    results = {result.get("id"): result for result in record.get("results") or [] if isinstance(result, dict)}
    amended = record.get("amended") if isinstance(record.get("amended"), dict) else {}
    relabeled = _dict(record.get("relabeled"))
    log = _log_of(record)
    if not isinstance(questions, list) or not isinstance(answers, dict):
        return None
    out = {}
    try:
        for question in questions:
            qid = question.get("id")
            result = results.get(qid)
            if result is None or qid not in answers:
                return None
            if log is not None:
                judgment = _judgment_as_sent(question, answers[qid], log[0])
            else:
                first = _first_result(qid, result, amended, relabeled, first_patterns)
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


def override_basis(record, qid):
    """The basis the tutor gave when it overrode the answer key for one question at first
    grading ("key_error" or "equivalent_answer"), from entry 1 of the log. None when the key
    was not overridden then, and for a record without a log, which never stored the basis."""
    log = _log_of(record)
    if log is None:
        return None
    if not _dict(_dict(log[0].get("results")).get(qid)).get("overridden"):
        return None
    return _dict(_dict(log[0].get("judgments")).get(qid)).get("basis")


def patterns_in(payload):
    """{question id: pattern} as a quiz_record or testout_failed event logged them: the
    error patterns of the first grading, before any amendment."""
    return {entry.get("id"): entry.get("pattern") for entry in _dict(payload).get("questions") or []
            if isinstance(entry, dict)}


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
    kept = recording["results"][qid]
    first = _FirstResult(kept["verdict"], kept["score"], kept["pattern"], kept["note"],
                         bool(kept["overridden"]), kept.get("set_aside") or None, bool(kept.get("not_transfer")))
    objective = grading.grade_objective(question, answer)
    again = grading.apply_judgment(question, objective, judgment)
    if not _gives_again(again, first, _override_still_needed(first, objective)):
        return None
    return judgment


def _first_result(qid, result, amended, relabeled, first_patterns):
    """The _FirstResult of one question, from its result in a record without a log. For a
    question amended since, the verdict and score are the ones the amendment kept as "was",
    the pattern is the one the quiz_record event logged, and the note and the override are
    gone (an amended result no longer holds them). For a question relabeled since, the
    pattern and the note are the ones the relabel kept as "was". None when the amendment did
    not keep what the result was."""
    verdict, score = result.get("verdict"), result.get("score")
    pattern, note = result.get("pattern"), result.get("note")
    overridden = bool(result.get("overridden"))
    if qid in amended:
        was = amended[qid].get("was") if isinstance(amended[qid], dict) else None
        if not isinstance(was, dict):
            return None
        verdict, score, overridden = was.get("verdict"), was.get("score"), False
        pattern, note = first_patterns.get(qid), None
    labeled = relabeled.get(qid).get("was") if isinstance(relabeled.get(qid), dict) else None
    if isinstance(labeled, dict):
        pattern, note = labeled.get("pattern"), labeled.get("note")
    set_aside, not_transfer = _first_marks(result, amended.get(qid))
    return _FirstResult(verdict, score, pattern, note, overridden, set_aside, not_transfer)


def _judgment_repeating(question, answer, result, first):
    """The judgment that makes the engine give one question's first result again: a dict (empty
    when the answer key alone gives it), or None when no judgment does."""
    objective = grading.grade_objective(question, answer)
    judgment = _judgment_for(objective, result, first)
    again = grading.apply_judgment(question, objective, judgment)
    if not _gives_again(again, first, _override_still_needed(first, objective)):
        return None
    return judgment


def _override_still_needed(first, objective):
    """Whether an override the tutor made at first grading must still show as one. Not when
    the checker reads this answer better than when it was recorded (a mixed number, an
    option typed in its own letter case): what the tutor had to override then, the key now
    credits or leaves to the tutor's verdict."""
    return first.overridden and not (objective is not None and objective["verdict"] != "incorrect")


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


def _gives_again(again, first, override_needed):
    """Whether a result graded again is the first result: the same verdict, score and pattern,
    still an override where one is still needed, and the same two lowering marks."""
    return ((again["verdict"], again["score"], again["pattern"]) == (first.verdict, first.score, first.pattern)
            and (not override_needed or again["overridden"])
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


# --- reading: one change, for the replay -----------------------------------------------------

def event_ref(event_type, payload, saved_at):
    """What a replay keeps of a quiz_amend or quiz_relabel event so that it can send the
    event's change again later without going back to the event (changes_of reads it). Plain
    JSON values only.

    `saved_at` is the event's own time, the one the record stamps on the questions the
    command changed (for an event that was itself replayed, not the time it was replayed
    from)."""
    payload = _dict(payload)
    ref = {"command": _COMMAND_OF[event_type], "saved_at": saved_at}
    if isinstance(payload.get("changes"), dict):
        ref["changes"] = copy.deepcopy(payload["changes"])
    elif event_type == "quiz_relabel":
        # An earlier engine's relabel event names its own questions and their new labels.
        ref["labels"] = [{"id": item.get("id"), "now": item.get("now"), "reason": item.get("reason")}
                         for item in payload.get("relabeled") or [] if isinstance(item, dict)]
    return ref


def changes_of(ref, record):
    """{question id: change} that the event behind `ref` (event_ref) committed, to be sent to
    `quiz amend` again. `record` is the quiz record that went with the event.

    They are the event's own copy of what was sent, when it carries one. For an event from
    an earlier engine they are worked out: a correction's from the questions the record
    stamps with the event's time (_amend_changes); a relabel's from the labels the event
    names, with the note the record still holds beside each. Empty when the record does not
    hold them (its file was behind the history)."""
    ref = _dict(ref)
    if isinstance(ref.get("changes"), dict):
        return copy.deepcopy(ref["changes"])
    if ref.get("command") == RELABEL:
        return _labels_as_changes(record, ref.get("labels") or [])
    saved_at = _time_key(ref.get("saved_at"))
    names = [qid for qid, kept in _dict(record.get("amended")).items()
             if saved_at and isinstance(kept, dict) and _time_key(kept.get("at")) == saved_at]
    return _amend_changes(record, sorted(names, key=_position_in(record)))


def _labels_as_changes(record, labels):
    """The changes that repeat an earlier engine's relabel, from the labels its event names
    ({"id", "now", "reason"}). The note is the one the record's result still holds under
    that label; the event never carried it."""
    results = {result.get("id"): result for result in record.get("results") or [] if isinstance(result, dict)}
    changes = {}
    for item in labels:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        result = results.get(item["id"]) or {}
        note = result.get("note") if result.get("pattern") == item.get("now") else None
        changes[item["id"]] = _without_none({"basis": RELABEL, "error_pattern": item.get("now"),
                                             "note": note, "reason": item.get("reason")})
    return changes


def held_changes(record, changes):
    """{question id: SAME or OTHER} for each of `changes` that `record` already holds a change
    of the same kind for (a correction for a correction, a relabel for a relabel): SAME when
    it decides the same thing (_decides), OTHER when it does not. A question the record
    holds no such change for is left out.

    A mistake that already carries the label a relabel would give it counts as SAME, even
    when no entry says who gave it (a record replayed before relabels were carried)."""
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


def same_as_event(event_type, mine, theirs):
    """Whether two quiz_amend (or two quiz_relabel) payloads of one quiz and one second hold
    the same change, so that the second device's event is the first's own, already there.

    `theirs` must hold every question of `mine` with the same change as sent: two devices
    that changed different questions in one second, or one question in two ways, made two
    changes. Events from an earlier engine are compared on what they carry: a correction's
    questions with their bases, a relabel's questions with their new labels."""
    mine, theirs = _dict(mine), _dict(theirs)
    ours, held = mine.get("changes"), theirs.get("changes")
    if isinstance(ours, dict) and isinstance(held, dict):
        return all(qid in held and _as_sent(held[qid]) == _as_sent(change) for qid, change in ours.items())
    if event_type == "quiz_relabel":
        ours, held = _labels(mine), _labels(theirs)
        return all(held.get(qid) == label for qid, label in ours.items())
    ours, held = _dict(mine.get("amended")), _dict(theirs.get("amended"))
    return all(qid in held and _basis(held[qid]) == _basis(change) for qid, change in ours.items())


def event_holds(event_type, payload, changes):
    """Whether a quiz_amend or quiz_relabel event (its payload) committed at least one of
    `changes` ({question id: change as sent}) the same way.

    This is how a replay knows its own change again after it was carried in part: the
    replayed event holds only the questions that were sent, so same_as_event, which asks for
    all of them, does not match it. An event from an earlier engine is read on what it
    carries, as in same_as_event: a relabel's questions with their new labels, a
    correction's questions (every one corrected so far) with their bases."""
    payload = _dict(payload)
    sent = payload.get("changes")
    if isinstance(sent, dict):
        return any(qid in sent and _as_sent(sent[qid]) == _as_sent(change) for qid, change in changes.items())
    if event_type == "quiz_relabel":
        labels = _labels(payload)
        return any(labels.get(qid) is not None
                   and labels[qid] == grading.sanitize_pattern(_dict(change).get("error_pattern"))
                   for qid, change in changes.items())
    held = _dict(payload.get("amended"))
    return any(qid in held and _basis(held[qid]) == _basis(change) for qid, change in changes.items())


def _labels(payload):
    """{question id: its new label} of a quiz_relabel payload."""
    return {item.get("id"): item.get("now") for item in payload.get("relabeled") or [] if isinstance(item, dict)}


def _as_sent(change):
    """The part of a change as sent that decides what it does: its basis with the verdict
    and score of a correction, or the new label of a relabel. The words that go with it
    (feedback, note, reason) are left out."""
    change = _dict(change)
    return (change.get("basis"), change.get("verdict"), change.get("score"),
            grading.sanitize_pattern(change.get("error_pattern")))


def _decides(record, qid, change):
    """(basis, outcome) of one change to one question of `record`: what it decides, whatever
    words went with it. The outcome is the new label for a relabel, nothing for a basis that
    only lowers what a right answer counts for, and otherwise the score the question is
    raised to: the score sent for a free response, 1 for any other question."""
    change = _dict(change)
    basis = change.get("basis")
    if basis == RELABEL:
        return basis, grading.sanitize_pattern(change.get("error_pattern"))
    if basis in ("repeat", "not_transfer"):
        return basis, None
    kinds = {question.get("id"): question.get("type") for question in record.get("questions") or []
             if isinstance(question, dict)}
    score = change.get("score")
    if kinds.get(qid) == "free_response" and score is not None:
        return basis, float(score) if grading.usable_score(score) else score
    return basis, 1.0


def _basis(change):
    """The basis of one change ("key_error", "repeat", "relabel" and so on), or None when
    the change is not an object."""
    return change.get("basis") if isinstance(change, dict) else None


# --- a record file behind its history ---------------------------------------------------------

def logged_changes(home):
    """{quiz id: its quiz_amend and quiz_relabel events, oldest first} from this folder's own
    history (events an import brought from another device are summaries, and are left out).

    The whole history is read, whatever the dates: a change is filed under the learner's day
    when it was saved, which a change of time zone can put before the day of the quiz."""
    found = {}
    for event in store.iter_events(home):
        payload = event.get("payload")
        if (event.get("type") in _VIEW_OF and not event.get("compact")
                and isinstance(payload, dict) and isinstance(payload.get("quiz_id"), str)):
            found.setdefault(payload["quiz_id"], []).append(event)
    return found


def owed(home, quiz):
    """The oldest change to a recorded quiz that the history holds and the quiz's record file
    does not show, or None: {"event", "key": "amended" or "relabeled", "ids": question ids,
    "changes": the changes as sent, or None when the event does not carry them}.

    That is what `quiz amend` leaves when the change was saved and the record file could not
    be written just after (or the save itself was cut short after the history line). The
    record file is then behind the learner's record: grading from it again would count the
    change twice. Instead the same command, sent again, finishes the file step."""
    return owed_among(quiz, logged_changes(home).get(quiz["quiz_id"]) or [])


def owed_among(quiz, events):
    """`owed`, given the quiz's quiz_amend and quiz_relabel events, oldest first.

    An event that names its entry ("log_n", with the changes it committed) is looked for in
    the record's log (_owed_by_entry). An event without them, or any event of a record
    without a log, is compared as before the log existed, by the questions it names
    (_owed_by_questions). An earlier-format amendment's event names every question amended
    so far, not only its own, so of those only the newest one counts."""
    log = _log_of(quiz)
    waiting, newest_amend = [], None
    for event in events:
        key = _VIEW_OF[event["type"]]
        if log is not None and _names_its_entry(event["payload"]):
            item = _owed_by_entry(quiz, log, event, key)
        else:
            item = _owed_by_questions(quiz, event, key)
            if key == "amended":
                newest_amend = item
                continue
        if item is not None:
            waiting.append(item)
    if newest_amend is not None:
        waiting.append(newest_amend)
    return min(waiting, key=lambda item: item["event"]["seq"]) if waiting else None


def _names_its_entry(payload):
    """Whether a change event says which log entry it committed: a whole number under
    "log_n", with the changes of that entry beside it."""
    number = payload.get("log_n")
    return bool(_dict(payload.get("changes"))) and isinstance(number, int) and not isinstance(number, bool)


def _owed_by_entry(quiz, log, event, key):
    """What `owed` returns for one event that names its log entry, or None when the record
    file shows the event's change.

    The file shows it when its log reaches the entry's number. It also shows it when the
    log stops short and the record's own view ("amended" or "relabeled", `key`) holds every
    question the event changed: an earlier engine finished the interrupted change. That
    engine writes the views and saves the record whole, so the log is kept but never gets
    the entry (`entries` fills it in by the earlier-format rules). A question is corrected
    once and relabeled once, so a view that holds the question holds this change. Without
    this second rule such a quiz would be counted as behind for good: the same command sent
    again would be refused, because the question is already changed."""
    payload = event["payload"]
    sent = payload["changes"]
    if payload["log_n"] <= len(log):
        return None
    view = _dict(quiz.get(key))
    if all(qid in view for qid in sent):
        return None
    return {"event": event, "key": key, "ids": list(sent), "changes": sent}


def _owed_by_questions(quiz, event, key):
    """What `owed` returns for one event compared as before the log existed, or None when
    the record's view (`key`) holds every question the event names: an amendment's event
    names its questions under "amended", a relabel's event lists them under "relabeled"."""
    payload = event["payload"]
    if key == "amended":
        logged = list(_dict(payload.get("amended")))
    else:
        logged = [item.get("id") for item in payload.get("relabeled") or [] if isinstance(item, dict)]
    view = _dict(quiz.get(key))
    ids = [qid for qid in logged if isinstance(qid, str) and qid not in view]
    return {"event": event, "key": key, "ids": ids, "changes": None} if ids else None


def same_command(quiz, waiting, key, named):
    """Is the command just sent the change that waits for its files (`waiting`, from owed)?

    `key` is "amended" or "relabeled" and `named` {question id: change} as sent now. It must
    be a change of the same kind to the same questions, and, when the event kept what was
    sent then, decide the same thing for each of them (_decides): a retry with another
    score or another label is another change, not this one. An earlier engine's event did
    not keep what was sent; quizflow then compares the amendment once it is worked out
    again (same_amendment)."""
    if waiting["key"] != key or sorted(named) != sorted(waiting["ids"]):
        return False
    sent = waiting.get("changes")
    if not sent:
        return True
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


def _without_none(item):
    """A copy of a dict without its None values."""
    return {key: value for key, value in item.items() if value is not None}


def _time_key(text):
    """ISO time text in one form ("" when it is not a time), so equal times compare equal."""
    when = clock.parse_iso(text.strip()) if isinstance(text, str) else None
    return clock.iso(when) if when is not None else ""
