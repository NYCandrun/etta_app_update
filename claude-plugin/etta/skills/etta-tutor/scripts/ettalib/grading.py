"""Turns a learner's answers into verdicts, one question at a time.

1. `grade_objective` checks an answer against the answer key. A typed answer it cannot settle comes back
   "uncertain", never as a guess: one the checker cannot read, one that only writes back an
   expression the prompt shows (`restates_prompt`), or a long decimal for an exact key (`_long_decimal`).
2. `apply_judgment` merges in the tutor's judgment: a score for a free response, a decision on an
   "uncertain" answer, an override of a keyed "incorrect", and the marks "set_aside" and "not_transfer".

Rules that must hold:
- A judgment never turns a keyed "correct" into "incorrect". A right answer under a wrong key is left out
  of the count instead ("set_aside").
- A blank is never credited.
- Nothing here reads or writes a file, or changes its arguments.
"""

import json
import re
from typing import Optional, cast

from . import constants, mathq, restate, typed
from .errors import EttaError

BLANK = "(blank)"
# An expression still to be worked out: it holds an operation, a fraction bar, a power or a root. A
# minus that only leads the answer is a sign, not an operation.
_UNWORKED = re.compile(r"[+*/^]|sqrt|\u221a|(?<=.)-")
_LATEX_FRACTION = re.compile(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}")
_SAME_SIGN = (("\\times", "*"), ("\\cdot", "*"), ("\u00d7", "*"), ("\u00b7", "*"), ("**", "^"),
              ("\\div", "/"), ("\u00f7", "/"), ("\u2212", "-"), ("\u2013", "-"))
# An option's id and then its text: "b) 12", "(b) 12", "B. 12", "b: 12".
_ID_THEN_TEXT = re.compile(r"(.+?)[).:]\s+(\S.*)\Z", re.DOTALL)
OVERRIDE_BASES = ("key_error", "equivalent_answer")
# The reasons "set_aside" takes, and what the report says about each. "invalid" is for an answer the key
# wrongly marked right, or a question that had no answer. An answer the key wrongly marked wrong is
# credited by an override instead ("key_error").
SET_ASIDE = {"repeat": "left out: repeated an earlier question",
             "invalid": "left out: the answer key was wrong"}
NOT_TRANSFER_NOTE = "counted as an ordinary question"


# --- step 1: the answer key --------------------------------------------------

def grade_objective(question: typed.Question, answer) -> Optional[typed.KeyedResult]:
    """Grade one answer against the key. Returns None only for an answered free response, which
    the tutor scores; a blank is incorrect whatever the type."""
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


def _result(verdict, correct_answer, learner_answer, misconception=None) -> typed.KeyedResult:
    score = {"correct": 1.0, "incorrect": 0.0}.get(verdict)
    return {
        "verdict": verdict,
        "score": score,
        "correct_answer": correct_answer,
        "learner_answer": learner_answer,
        "misconception": misconception,
    }


def credited(objective: typed.KeyedResult) -> typed.KeyedResult:
    """`objective` with the key's credit in place of its verdict. For an old quiz recorded again
    by a replay, when the checker has been made stricter since (quizlog.first_judgments)."""
    return _result("correct", objective["correct_answer"], objective["learner_answer"])


def _grade_multiple_choice(question: typed.Question, text) -> typed.KeyedResult:
    options = question.get("options") or []
    correct = next((option for option in options if option.get("isCorrect")), None)
    chosen = _chosen_option(options, text)
    is_correct = chosen is not None and chosen is correct
    misconception = None
    if chosen is not None and not is_correct:
        misconception = chosen.get("misconception")
    return _result(
        "correct" if is_correct else "incorrect",
        # The option's text, not its id: this is what a review shows.
        correct["text"] if correct else None,
        chosen["text"] if chosen else text,
        misconception,
    )


def names_no_option(question: typed.Question, text):
    """Whether a typed multiple-choice answer names none of the options ("I think b", "b?"). The
    key marks it incorrect, and the tutor decides which option was meant."""
    return bool(text) and _chosen_option(question.get("options") or [], text) is None


def _chosen_option(options, text):
    """The option the learner meant: by its id ("b", "(b)", "option b"), else by its exact text,
    else by both ("b) 12", only when the text is that option's own). None when it is none of them."""
    if not text:
        return None
    typed = text.lower()
    for candidate in (typed, bare_option_id(typed)):
        for option in options:
            if candidate and str(option.get("id", "")).lower() == candidate:
                return option
    for option in options:
        if option_text(option.get("text", "")) == option_text(text):
            return option
    both = _ID_THEN_TEXT.match(text)
    if both:
        named, said = bare_option_id(both.group(1).lower()), option_text(both.group(2))
        for option in options:
            if str(option.get("id", "")).lower() == named and option_text(option.get("text", "")) == said:
                return option
    return None


def bare_option_id(text):
    """An option id without what is put around it: "b)", "(b)", "b." and "Option b" are all "b"."""
    bare = text.strip().lstrip("(").rstrip(").:").strip()
    if bare.lower().startswith("option "):
        bare = bare[len("option "):].lstrip("( ")
    return bare


def option_text(text):
    """An option's text as it is matched. Letter case is kept, because it carries meaning in a
    unit or a symbol: "5 mW" is not "5 MW"."""
    return " ".join(str(text).split())


def _grade_fill_in_blank(question: typed.Question, text) -> typed.KeyedResult:
    blanks = question.get("blanks") or []
    tolerance = question.get("tolerance")
    verdict = mathq.compare(text, blanks, tolerance)
    if verdict == "correct" and (restates_prompt(question, text) or _long_decimal(question, text)):
        verdict = "uncertain"
    misconception = None
    if text and verdict != "correct":
        for wrong in question.get("common_wrong") or []:
            if mathq.compare(text, [wrong.get("answer", "")], tolerance) == "correct":
                misconception = wrong.get("misconception")
                break
    return _result(verdict, accepted_text(question), text, misconception)


def _long_decimal(question: typed.Question, text):
    """Whether an answer equal to the key only within the checker's tolerance is a decimal that is not
    the key's own value ("0.8660254038" for sqrt(3)/2). The question may ask for the exact value."""
    said = mathq.exact_value(text) if "." in text else None
    return (said is not None and not mathq.usable_tolerance(question.get("tolerance"))
            and said not in [mathq.exact_value(blank) for blank in question.get("blanks") or []])


def equals_key(question: typed.Question, text):
    return mathq.compare(text, question.get("blanks") or [], question.get("tolerance")) == "correct"


def restates_prompt(question: typed.Question, text):
    """Whether a fill-in answer is an expression still to be worked out that the prompt itself
    shows ("3*4+2^3" for "Compute 3*4+2^3"). Its value may equal the key's, so the checker would
    credit a question typed back. An answer written as the key writes it is never one ("3/4" for
    "Which is larger, 3/4 or 2/3?").

    It is looked for as text (_stands_in) and as an expression (restate.repeats). The first also
    finds a part of an expression, so it counts only for an answer equal to the key: "x+1/2+1" for
    a prompt's "(x+1)/2+1" is a mistake, not the prompt typed back. The same numbers and signs in
    another order ("2^3+3*4") are not looked for."""
    blanks = question.get("blanks") or []
    prompt = question.get("prompt")
    # Parentheses around the whole of an answer change nothing: "(3/4)" is the key's "3/4".
    answer = _unwrapped(_plain_signs(text))
    if not _UNWORKED.search(answer) or answer in [_unwrapped(_plain_signs(blank)) for blank in blanks]:
        return False
    if _stands_in(prompt, answer) and equals_key(question, text):
        return True
    return restate.repeats(text, prompt) and not any(restate.same(text, blank) for blank in blanks)


def _stands_in(prompt, answer):
    """Whether `answer` stands in the prompt as text, and not as a part of a longer number:
    "1/2" is not in "11/22"."""
    return re.search(r"(?<![\d.])%s(?!\d)" % re.escape(answer), _plain_signs(prompt)) is not None


def _plain_signs(text):
    """`text` in lower case, without spaces or dollar signs, with each sign written one way."""
    text = _LATEX_FRACTION.sub(r"\1/\2", str(text or "").lower())
    for other, sign in _SAME_SIGN:
        text = text.replace(other, sign)
    return re.sub(r"[\s$]", "", text)


def _unwrapped(text):
    """`text` without the parentheses that enclose all of it. In "(1+2)*(3+4)" the two at the ends
    are not a pair, so it is left as it is."""
    while len(text) >= 2 and text[0] == "(" and text[-1] == ")":
        depth = 0
        for place, char in enumerate(text):
            depth += (char == "(") - (char == ")")
            if depth == 0:
                break
        if place != len(text) - 1:
            break
        text = text[1:-1]
    return text


def accepted_text(question: typed.Question):
    """The accepted answers as the learner reads them: "9.81 (within 1%)", "4 or 4.0"."""
    blanks = question.get("blanks") or []
    if not blanks:
        return None
    text = " or ".join(blanks)
    tolerance = question.get("tolerance")
    if mathq.usable_tolerance(tolerance):
        text += " (within %s)" % tolerance_text(tolerance)
    return text


def tolerance_text(tolerance):
    return "%g%%" % (float(tolerance) * 100)


def explanation_feedback(question: typed.Question):
    """The question's explanation, or None. Only safe to show after grading: it usually spells out
    the answer."""
    return _clean(question.get("explanation"))


# --- step 2: the tutor's judgment -------------------------------------------

def judgment_problem(question: typed.Question, objective: Optional[typed.KeyedResult], judgment):
    """Why `judgment` cannot settle this question, or None when it can. A free response needs a
    "score", an "uncertain" answer a "verdict"; the key has settled everything else."""
    judgment = judgment if isinstance(judgment, dict) else {}
    qid = question.get("id", "?")
    if objective is None:
        score = judgment.get("score")
        if usable_score(score):
            return None
        needs = '%s is a free response and needs {"score": a number from 0 to 1}' % qid
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            # Most likely a percentage or a count of points.
            needs += (", the fraction of rubric points earned (the score given is outside "
                      "0 to 1, so nothing was recorded)")
        return needs
    if objective.get("verdict") == "uncertain":
        if _adjudicated_verdict(judgment) is not None:
            return None
        return ('%s could not be checked automatically and needs '
                '{"verdict": "correct" or "incorrect"}' % qid)
    return None


def apply_judgment(question: typed.Question, objective: Optional[typed.KeyedResult], judgment) -> typed.Graded:
    """The final result for one question. `objective` is what `grade_objective` returned.

    Refuses with E_MISSING_JUDGMENT what `judgment_problem` names, and with E_BAD_JUDGMENT a judgment
    that asks for something not allowed. "pattern" and "note" are kept on a wrong answer only."""
    judgment = judgment if isinstance(judgment, dict) else {}
    missing = judgment_problem(question, objective, judgment)
    if missing:
        raise EttaError("E_MISSING_JUDGMENT", missing,
                        "Add a judgment for this question and call quiz record again.")

    overridden = False
    if objective is None:
        score = float(judgment["score"])
        verdict = "correct" if score >= constants.FREE_RESPONSE_PASS else "incorrect"
    elif objective["verdict"] == "uncertain":
        verdict = _adjudicated_verdict(judgment)
        score = 1.0 if verdict == "correct" else 0.0
    else:
        verdict, score = objective["verdict"], cast(float, objective["score"])
        if _override_to_correct(question, objective, judgment):
            verdict, score, overridden = "correct", 1.0, True

    pattern = note = None
    if verdict == "incorrect":
        pattern = (sanitize_pattern(judgment.get("error_pattern"))
                   or sanitize_pattern(objective.get("misconception") if objective else None))
        note = _clean(judgment.get("note"), one_line=True)
    out: typed.Graded = {
        "verdict": verdict,
        "score": score,
        "feedback": _clean(judgment.get("feedback")),
        "pattern": pattern,
        "note": note,
        "overridden": overridden,
    }
    out.update(lowering_marks(question, verdict, judgment))
    if out.get("set_aside"):                    # a faulty question shows no mistake of the learner's
        out["pattern"] = out["note"] = None
    return out


def lowering_marks(question: typed.Question, verdict, judgment) -> typed.LoweringMarks:
    """The marks a judgment asks for, checked (E_BAD_JUDGMENT).

    "set_aside" leaves an answer out of the count: "repeat" a right one only, "invalid" any, since nobody
    can be held to a question that was itself wrong.
    "not_transfer" corrects the question's label, so it is taken whatever the answer was: a miss on
    a transfer question counts for more than an ordinary miss."""
    judgment = judgment if isinstance(judgment, dict) else {}
    qid = question.get("id", "?")
    out: typed.LoweringMarks = {}
    reason = judgment.get("set_aside")
    if reason is not None:
        if not isinstance(reason, str) or reason not in SET_ASIDE:
            raise EttaError("E_BAD_JUDGMENT",
                            '%s: "set_aside" takes only %s, not %s.' % (qid, " or ".join(
                                '"%s"' % key for key in SET_ASIDE), json.dumps(reason)),
                            'Write "set_aside": "repeat" for a question that repeated an earlier one, '
                            '"set_aside": "invalid" for a question whose answer key (or the question '
                            "itself) was wrong, or leave it out.")
        if reason == "repeat" and verdict != "correct":
            raise EttaError("E_BAD_JUDGMENT",
                            '%s was not answered right, so "set_aside": "repeat" cannot apply: it leaves a right '
                            "answer out of the count." % qid,
                            'Remove "set_aside" from this judgment and call quiz record again.')
        out["set_aside"] = reason
    flag = judgment.get("not_transfer")
    if flag is not None and flag is not False:
        if flag is not True:
            raise EttaError("E_BAD_JUDGMENT", '%s: "not_transfer" must be true.' % qid,
                            'Write "not_transfer": true, or leave it out.')
        if question.get("is_transfer"):
            out["not_transfer"] = True
    return out


def usable_score(value):
    """Whether a free response may be given this score: a number from 0 to 1, not a bool.

    A number outside the range is refused, never held to it: a 10 or an 82 is a count of points or a
    percentage, and holding it to 1 would turn the slip into full credit. It is compared without being
    converted, so a whole number too large for a float is refused too."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return 0 <= value <= 1


def _adjudicated_verdict(judgment):
    """The tutor's decision on an uncertain answer, or None. {"override": "correct"} is read as the
    same decision, since there is no verdict yet to override."""
    for key in ("verdict", "override"):
        if judgment.get(key) in ("correct", "incorrect"):
            return judgment[key]
    return None


def _override_to_correct(question: typed.Question, objective: typed.KeyedResult, judgment):
    """Whether the tutor validly overrides a keyed "incorrect" to "correct" (with a basis in
    OVERRIDE_BASES). Raises E_BAD_JUDGMENT for an override that is not allowed."""
    qid = question.get("id", "?")
    override = judgment.get("override")
    fix = ('To change a keyed verdict use {"override": "correct", "basis": "key_error" or '
           '"equivalent_answer"}; otherwise remove "override"/"verdict" from this judgment.')
    if objective["verdict"] == "correct":
        if "incorrect" in (override, judgment.get("verdict")):
            raise EttaError(
                "E_BAD_JUDGMENT",
                "%s matched the answer key; a correct answer cannot be overridden to incorrect." % qid,
                "Remove the override for this question and call quiz record again. If the key was wrong, "
                'so that this answer should not have been credited, write "set_aside": "invalid" instead: '
                "the question then counts neither for nor against the learner.")
        return False
    if override is None:
        if judgment.get("verdict") == "correct":
            raise EttaError(
                "E_BAD_JUDGMENT",
                '%s was marked incorrect by the answer key; "verdict" alone cannot change that.' % qid,
                fix)
        return False
    if override == "incorrect":
        return False
    if objective.get("learner_answer") == BLANK:
        raise EttaError(
            "E_BAD_JUDGMENT",
            "%s was left blank; there is nothing to credit." % qid,
            "Remove the override for this question and call quiz record again.")
    if override != "correct" or judgment.get("basis") not in OVERRIDE_BASES:
        raise EttaError(
            "E_BAD_JUDGMENT",
            "%s has an override without a valid basis." % qid,
            fix)
    return True


def sanitize_pattern(text):
    """A mistake's label as it is stored, or None. It is shown again in later lessons, so < > and
    backticks, which could be read as markup, are dropped."""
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
