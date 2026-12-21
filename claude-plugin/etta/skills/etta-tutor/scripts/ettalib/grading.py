"""Turns a learner's answers into verdicts.

Port of the desktop app's `grading/mod.rs`, in two steps:

1. `grade_objective` checks multiple-choice and fill-in-the-blank answers
   against the answer key. A typed answer the checker cannot read comes back
   "uncertain" rather than wrong.
2. `apply_judgement` merges in the tutor's judgement: a score for free
   responses, a decision on "uncertain" answers, and (only in the learner's
   favour) an override when the key was wrong or the answer was equivalent.
   Two marks can only lower what a right answer counts for: "set_aside":
   "repeat" leaves out a question that repeated an earlier one (the learner had
   seen its answer), and "not_transfer": true counts a transfer question that
   did not really use the idea in a new setting as an ordinary question.

Correctness always comes from the canonical question, never from the caller.
"""

import math

from . import constants, mathq
from .errors import EttaError

BLANK = "(blank)"
OVERRIDE_BASES = ("key_error", "equivalent_answer")
# "set_aside" reasons a judgement may give, and what the report says about each.
SET_ASIDE = {"repeat": "left out: repeated an earlier question"}
NOT_TRANSFER_NOTE = "counted as an ordinary question"


# --- step 1: the answer key --------------------------------------------------

def grade_objective(question, answer):
    """Grade one answer against the key.

    Returns {"verdict", "score", "correct_answer", "learner_answer",
    "misconception"}. A free response returns None (the tutor scores it),
    unless it was left blank, which is simply incorrect.
    """
    text = "" if answer is None else str(answer).strip()
    kind = question.get("type")
    if kind == "multiple_choice":
        result = _grade_multiple_choice(question, text)
    elif kind == "fill_in_blank":
        result = _grade_fill_in_blank(question, text)
    elif text:
        return None
    else:
        result = _result("incorrect", None, text)
    if not text:
        result["learner_answer"] = BLANK
    return result


def _result(verdict, correct_answer, learner_answer, misconception=None):
    score = {"correct": 1.0, "incorrect": 0.0}.get(verdict)  # None while uncertain
    return {
        "verdict": verdict,
        "score": score,
        "correct_answer": correct_answer,
        "learner_answer": learner_answer,
        "misconception": misconception,
    }


def _grade_multiple_choice(question, text):
    options = question.get("options") or []
    correct = next((option for option in options if option.get("isCorrect")), None)
    chosen = _chosen_option(options, text)
    is_correct = chosen is not None and chosen is correct
    misconception = None
    if chosen is not None and not is_correct:
        misconception = chosen.get("misconception")
    return _result(
        "correct" if is_correct else "incorrect",
        # The option's TEXT, not its id: reviews show the human-readable answer.
        correct["text"] if correct else None,
        chosen["text"] if chosen else text,
        misconception,
    )


def _chosen_option(options, text):
    """The option the learner meant: its id ("b", "B", "(b)", "b)", "B.") or,
    failing that, its exact text. Ids win when both could match."""
    if not text:
        return None
    typed = text.lower()
    bare = typed.lstrip("(").rstrip(").:").strip()
    for candidate in (typed, bare):
        for option in options:
            if candidate and str(option.get("id", "")).lower() == candidate:
                return option
    for option in options:
        if _fold(option.get("text", "")) == _fold(text):
            return option
    return None


def _fold(text):
    return " ".join(str(text).split()).lower()


def _grade_fill_in_blank(question, text):
    blanks = question.get("blanks") or []
    tolerance = question.get("tolerance")
    verdict = mathq.compare(text, blanks, tolerance)
    misconception = None
    if text and verdict != "correct":
        # A known wrong answer is recognised within the same tolerance, and its
        # misconception travels with the result whether the verdict is
        # "incorrect" (a number) or "uncertain" (text the tutor must judge).
        for wrong in question.get("common_wrong") or []:
            if mathq.compare(text, [wrong.get("answer", "")], tolerance) == "correct":
                misconception = wrong.get("misconception")
                break
    return _result(verdict, accepted_text(question), text, misconception)


def accepted_text(question):
    """The accepted answers of a fill-in question as the learner will read them:
    "4 or 4.0", with the tolerance spelled out when there is one ("9.81 (within 1%)")."""
    blanks = question.get("blanks") or []
    if not blanks:
        return None
    text = " or ".join(blanks)
    tolerance = question.get("tolerance")
    if mathq.usable_tolerance(tolerance):
        text += " (within %s)" % tolerance_text(tolerance)
    return text


def tolerance_text(tolerance):
    """A relative tolerance as a percentage: 0.01 -> "1%", 0.005 -> "0.5%"."""
    return "%g%%" % (float(tolerance) * 100)


def explanation_feedback(question):
    """The question's explanation, or None when it is empty. Only safe to show
    after grading: it usually spells out the answer."""
    return _clean(question.get("explanation"))


# --- step 2: the tutor's judgement -------------------------------------------

def judgement_problem(question, objective, judgement):
    """Why `judgement` cannot settle this question, or None when it can.

    A free response needs {"score": 0..1}; an "uncertain" fill-in-the-blank
    needs {"verdict": "correct" | "incorrect"}. Everything else is already
    settled by the key.
    """
    judgement = judgement if isinstance(judgement, dict) else {}
    qid = question.get("id", "?")
    if objective is None:
        if _usable_score(judgement.get("score")):
            return None
        return '%s is a free response and needs {"score": a number from 0 to 1}' % qid
    if objective.get("verdict") == "uncertain":
        if _adjudicated_verdict(judgement) is not None:
            return None
        return ('%s could not be checked automatically and needs '
                '{"verdict": "correct" or "incorrect"}' % qid)
    return None


def apply_judgement(question, objective, judgement):
    """Final result for one question: {"verdict", "score", "feedback",
    "pattern", "note", "overridden"}, plus "set_aside": "repeat" or
    "not_transfer": True when the judgement asks for them (right answers only).

    `objective` is what `grade_objective` returned (None for a free response).
    """
    judgement = judgement if isinstance(judgement, dict) else {}
    missing = judgement_problem(question, objective, judgement)
    if missing:
        raise EttaError("E_MISSING_JUDGEMENT", missing,
                        "Add a judgement for this question and call quiz record again.")

    overridden = False
    if objective is None:
        score = min(1.0, max(0.0, float(judgement["score"])))
        verdict = "correct" if score >= constants.FREE_RESPONSE_PASS else "incorrect"
    elif objective["verdict"] == "uncertain":
        verdict = _adjudicated_verdict(judgement)
        score = 1.0 if verdict == "correct" else 0.0
    else:
        verdict, score = objective["verdict"], objective["score"]
        if _override_to_correct(question, objective, judgement):
            verdict, score, overridden = "correct", 1.0, True

    pattern = note = None
    if verdict == "incorrect":
        pattern = (sanitize_pattern(judgement.get("error_pattern"))
                   or sanitize_pattern((objective or {}).get("misconception")))
        note = _clean(judgement.get("note"), one_line=True)
    out = {
        "verdict": verdict,
        "score": score,
        "feedback": _clean(judgement.get("feedback")),
        "pattern": pattern,
        "note": note,
        "overridden": overridden,
    }
    out.update(lowering_marks(question, verdict, judgement))
    return out


def lowering_marks(question, verdict, judgement):
    """{"set_aside": "repeat"} and/or {"not_transfer": True} from a judgement, checked.

    Both only ever lower what an answer counts for, so they are taken on a right answer
    alone: on a wrong or blank one they would change nothing but the record's honesty,
    and they are refused (E_BAD_JUDGEMENT). "not_transfer" on a question that is not a
    transfer question changes nothing and is left out.
    """
    judgement = judgement if isinstance(judgement, dict) else {}
    qid = question.get("id", "?")
    out = {}
    reason = judgement.get("set_aside")
    if reason is not None:
        if reason not in SET_ASIDE:
            raise EttaError("E_BAD_JUDGEMENT",
                            '%s: "set_aside" takes only %s, not %r.' % (qid, " or ".join(
                                '"%s"' % key for key in SET_ASIDE), reason),
                            'Write "set_aside": "repeat" for a question that repeated an earlier one, '
                            "or leave it out.")
        _refuse_unless_right(qid, verdict, '"set_aside"')
        out["set_aside"] = reason
    flag = judgement.get("not_transfer")
    if flag is not None and flag is not False:
        if flag is not True:
            raise EttaError("E_BAD_JUDGEMENT", '%s: "not_transfer" must be true.' % qid,
                            'Write "not_transfer": true, or leave it out.')
        _refuse_unless_right(qid, verdict, '"not_transfer"')
        if question.get("is_transfer"):
            out["not_transfer"] = True
    return out


def _refuse_unless_right(qid, verdict, what):
    if verdict != "correct":
        raise EttaError("E_BAD_JUDGEMENT",
                        "%s was not answered right, so %s cannot apply: it only lowers what a right "
                        "answer counts for, and a wrong or blank answer already counts for nothing." % (qid, what),
                        "Remove %s from this judgement and call quiz record again." % what)


def _usable_score(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not math.isnan(value)


def _adjudicated_verdict(judgement):
    """The tutor's decision on an uncertain answer. {"override": "correct"} is
    read as the same decision, since nothing was decided yet to override."""
    for key in ("verdict", "override"):
        if judgement.get(key) in ("correct", "incorrect"):
            return judgement[key]
    return None


def _override_to_correct(question, objective, judgement):
    """True when the tutor validly overrides a keyed "incorrect" to "correct".

    Overrides only ever help the learner: an answer the key marked correct
    stays correct, so a wrong key can never cost the learner a mark.
    """
    qid = question.get("id", "?")
    override = judgement.get("override")
    fix = ('To change a keyed verdict use {"override": "correct", "basis": "key_error" or '
           '"equivalent_answer"}; otherwise remove "override"/"verdict" from this judgement.')
    if objective["verdict"] == "correct":
        if "incorrect" in (override, judgement.get("verdict")):
            raise EttaError(
                "E_BAD_JUDGEMENT",
                "%s matched the answer key; a correct answer cannot be overridden to incorrect." % qid,
                "Remove the override for this question and call quiz record again.")
        return False
    if override is None:
        if judgement.get("verdict") == "correct":
            raise EttaError(
                "E_BAD_JUDGEMENT",
                '%s was marked incorrect by the answer key; "verdict" alone cannot change that.' % qid,
                fix)
        return False
    if override == "incorrect":
        return False
    if objective.get("learner_answer") == BLANK:
        # Mastery comes only from the learner's own answers: a non-answer has nothing to credit.
        raise EttaError(
            "E_BAD_JUDGEMENT",
            "%s was left blank; there is nothing to credit." % qid,
            "Remove the override for this question and call quiz record again.")
    if override != "correct" or judgement.get("basis") not in OVERRIDE_BASES:
        raise EttaError(
            "E_BAD_JUDGEMENT",
            "%s has an override without a valid basis." % qid,
            fix)
    return True


def sanitize_pattern(text):
    """A stored error-pattern label: no < > or backticks, single spaces, capped
    in length. These labels are fed back into later lessons, so anything that
    looks like markup is dropped. Empty -> None."""
    if not isinstance(text, str):
        return None
    kept = "".join(ch for ch in text if ch not in "<>`")
    collapsed = " ".join(kept.split())
    return collapsed[:constants.ERROR_PATTERN_MAX_CHARS] or None


def _clean(text, one_line=False):
    if not isinstance(text, str):
        return None
    text = " ".join(text.split()) if one_line else text.strip()
    return text or None
