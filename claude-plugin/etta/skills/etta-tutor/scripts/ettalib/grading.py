"""Turns a learner's answers into verdicts.

Port of the desktop app's `grading/mod.rs`, in two steps:

1. `grade_objective` checks multiple-choice and fill-in-the-blank answers
   against the answer key. A typed answer the checker cannot read comes back
   "uncertain" rather than wrong, and so does one that equals the key in value
   but only writes back an expression the prompt shows, wherever its parentheses
   stand (`restates_prompt`).
2. `apply_judgment` merges in the tutor's judgment: a score for free
   responses, a decision on "uncertain" answers, and (only in the learner's
   favor) an override when the key was wrong or the answer was equivalent.
   Two marks change what an answer counts for. "set_aside" leaves a right
   answer out of the count, for one of the reasons in SET_ASIDE: "repeat", the
   question repeated an earlier one (the learner had seen its answer), or
   "invalid", the question or its answer key was wrong, so the credit the key
   gave is not counted, for the learner or against. "not_transfer": true counts
   a transfer question that did not really use the idea in a new setting as an
   ordinary question, whatever the answer was.

Correctness always comes from the canonical question, never from the caller.

What this module owns: the verdict on one answer to one question, and the shape of
the two results built from it (the key's, and the final one with the judgment in).
It never reads or writes a file and knows nothing about scores, mastery or the
learner's record: quizflow puts the results of a whole quiz together.

What it must never do: let a judgment lower a keyed "correct" to "incorrect" (a right
answer under a wrong key is set aside, never marked wrong), credit
a blank, guess a verdict the checker could not reach (that is "uncertain", for the
tutor), or hold a free response's score to the range 0 to 1 instead of refusing it.

What a reviewer should hold it to:
- `grade_objective` returns None only for an answered question the key cannot check
  (a free response).
- `apply_judgment` raises exactly when `judgment_problem` names a problem, or when a
  judgment asks for something not allowed (E_BAD_JUDGMENT); it never changes its
  arguments.
- An override needs "override": "correct" and a basis in OVERRIDE_BASES, and only ever
  raises a keyed "incorrect".
- "pattern" and "note" are kept on wrong answers only.

Reading order: `grade_objective` and its two graders; `judgment_problem`, then
`apply_judgment` with `_override_to_correct` and `lowering_marks`; the text helpers last.
"""

import json
import re
from typing import Optional, cast

from . import constants, mathq, restate, typed
from .errors import EttaError

BLANK = "(blank)"
# An expression still to be worked out: an operation, a fraction bar, a power or a root. A
# minus that only leads the answer is a sign, not an operation.
_UNWORKED = re.compile(r"[+*/^]|sqrt|\u221a|(?<=.)-")
_LATEX_FRACTION = re.compile(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}")
_SAME_SIGN = (("\\times", "*"), ("\\cdot", "*"), ("\u00d7", "*"), ("\u00b7", "*"), ("**", "^"),
              ("\\div", "/"), ("\u00f7", "/"), ("\u2212", "-"), ("\u2013", "-"))
# A typed answer that names an option and then gives its text: "b) 12", "(b) 12", "B. 12", "b: 12".
_ID_THEN_TEXT = re.compile(r"(.+?)[).:]\s+(\S.*)\Z", re.DOTALL)
OVERRIDE_BASES = ("key_error", "equivalent_answer")
# "set_aside" reasons a judgment may give, and what the report says about each. "invalid" is
# not the basis "key_error": that one credits an answer the key wrongly marked wrong, this
# one leaves out an answer the key wrongly marked right (or a question that had no answer).
SET_ASIDE = {"repeat": "left out: repeated an earlier question",
             "invalid": "left out: the answer key was wrong"}
NOT_TRANSFER_NOTE = "counted as an ordinary question"


# --- step 1: the answer key --------------------------------------------------

def grade_objective(question: typed.Question, answer) -> Optional[typed.KeyedResult]:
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


def _result(verdict, correct_answer, learner_answer, misconception=None) -> typed.KeyedResult:
    """The key's result for one answer, in the shape `grade_objective` returns. The score
    follows the verdict: 1.0, 0.0, or None while the verdict is "uncertain"."""
    score = {"correct": 1.0, "incorrect": 0.0}.get(verdict)  # None while uncertain
    return {
        "verdict": verdict,
        "score": score,
        "correct_answer": correct_answer,
        "learner_answer": learner_answer,
        "misconception": misconception,
    }


def credited(objective: typed.KeyedResult) -> typed.KeyedResult:
    """The key's result for an answer as it was when the key credited it: `objective`, what
    the checker says of the answer now, with the credit in place of its verdict. For a quiz
    recorded once and recorded again by a replay, where the checker has been made stricter
    in between (quizlog.first_judgments names the answers)."""
    return _result("correct", objective["correct_answer"], objective["learner_answer"])


def _grade_multiple_choice(question: typed.Question, text) -> typed.KeyedResult:
    """Right only when the option the learner chose is the one option marked correct. A
    wrong option's misconception travels with the result; an answer that names no option
    is incorrect and is shown as typed."""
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


def names_no_option(question: typed.Question, text):
    """Whether a typed multiple-choice answer names none of the options ("I think b", "b?"):
    the key marks it incorrect as typed, and the tutor decides which option was meant."""
    return bool(text) and _chosen_option(question.get("options") or [], text) is None


def _chosen_option(options, text):
    """The option the learner meant: its id ("b", "B", "(b)", "b)", "B.", "option b") or,
    failing that, its exact text. Ids win when both could match. An id followed by a text
    ("b) 12") is that option only when the text is the option's own.

    The text must match in letter case too (`option_text`). An answer that matches no
    option that way is left as the learner typed it, marked incorrect and shown to
    the tutor to verify, who credits it when it equals the right option."""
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
    """An option id without what a writer or a learner puts around it: "b)", "(b)", "b.",
    "b:" and "Option b" are all "b". The letter case is kept."""
    bare = text.strip().lstrip("(").rstrip(").:").strip()
    if bare.lower().startswith("option "):
        bare = bare[len("option "):].lstrip("( ")
    return bare


def option_text(text):
    """An option's text as it is matched: runs of white space made one space, nothing else.

    Letter case is kept, because it carries meaning in a unit or a symbol (mW and MW, g
    and G). Ignoring it credited "5 mW" for the option "5 MW" and, when both were
    offered, picked whichever came first."""
    return " ".join(str(text).split())


def _grade_fill_in_blank(question: typed.Question, text) -> typed.KeyedResult:
    """mathq.compare's verdict on a typed answer ("correct", "incorrect" or "uncertain"),
    with the misconception of a known wrong answer when the answer is one. An answer equal
    to the key that only writes back the prompt's own expression is "uncertain" too."""
    blanks = question.get("blanks") or []
    tolerance = question.get("tolerance")
    verdict = mathq.compare(text, blanks, tolerance)
    if verdict == "correct" and restates_prompt(question, text):
        verdict = "uncertain"
    misconception = None
    if text and verdict != "correct":
        # A known wrong answer is recognized within the same tolerance, and its
        # misconception travels with the result whether the verdict is
        # "incorrect" (a number) or "uncertain" (text the tutor must judge).
        for wrong in question.get("common_wrong") or []:
            if mathq.compare(text, [wrong.get("answer", "")], tolerance) == "correct":
                misconception = wrong.get("misconception")
                break
    return _result(verdict, accepted_text(question), text, misconception)


def equals_key(question: typed.Question, text):
    """Whether a fill-in answer matches an accepted answer, by value or as text."""
    return mathq.compare(text, question.get("blanks") or [], question.get("tolerance")) == "correct"


def restates_prompt(question: typed.Question, text):
    """Whether a fill-in answer is an expression still to be worked out that the prompt
    itself shows ("3*4+2^3" for "Compute 3*4+2^3", "3/8" for "Write 3/8 as a decimal").
    When its value equals the key's, the checker would credit a question typed back; the
    tutor decides instead. An answer written as the key writes it is never one ("3/4" for
    "Which is larger, 3/4 or 2/3?"), and neither is a number with only a sign.

    It is looked for twice: as text (_stands_in), then as an expression, wherever its
    parentheses stand and however the prompt's LaTeX writes it ("3/(8)"; restate.repeats).
    The first finds a part of an expression too, and says nothing sure of an answer whose
    value is not known to be the key's: "x+1/2+1" is a mistake, not a prompt's LaTeX for
    "(x+1)/2+1" typed back. It is asked only about an answer equal to the key. quizflow asks
    about the others as well.

    The same numbers and signs in another order ("2^3+3*4") are not looked for."""
    blanks = question.get("blanks") or []
    prompt = question.get("prompt")
    # Parentheses around the whole of an answer or of an accepted answer are looked through:
    # "(3*4+2^3)" works out no more than "3*4+2^3" does, and "(3/4)" is the key's "3/4".
    answer = _unwrapped(_plain_signs(text))
    if not _UNWORKED.search(answer) or answer in [_unwrapped(_plain_signs(blank)) for blank in blanks]:
        return False
    if _stands_in(prompt, answer) and equals_key(question, text):
        return True
    return restate.repeats(text, prompt) and not any(restate.same(text, blank) for blank in blanks)


def _stands_in(prompt, answer):
    """Whether `answer` (from _plain_signs) stands in the prompt as text, and not as a part of a
    longer number: "1/2" is not in "11/22"."""
    return re.search(r"(?<![\d.])%s(?!\d)" % re.escape(answer), _plain_signs(prompt)) is not None


def _plain_signs(text):
    """`text` in lower case without spaces or dollar signs, a LaTeX fraction written with a
    bar, and each sign of multiplication, division and subtraction written one way."""
    text = _LATEX_FRACTION.sub(r"\1/\2", str(text or "").lower())
    for other, sign in _SAME_SIGN:
        text = text.replace(other, sign)
    return re.sub(r"[\s$]", "", text)


def _unwrapped(text):
    """`text` without the parentheses that enclose all of it, however many pairs:
    "((3*4+2^3))" is "3*4+2^3". "(1+2)*(3+4)" is left as it is: its first parenthesis
    closes before the end, so the two at its ends are not a pair."""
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


def explanation_feedback(question: typed.Question):
    """The question's explanation, or None when it is empty. Only safe to show
    after grading: it usually spells out the answer."""
    return _clean(question.get("explanation"))


# --- step 2: the tutor's judgment -------------------------------------------

def judgment_problem(question: typed.Question, objective: Optional[typed.KeyedResult], judgment):
    """Why `judgment` cannot settle this question, or None when it can.

    A free response needs {"score": 0..1}; an "uncertain" fill-in-the-blank
    needs {"verdict": "correct" | "incorrect"}. Everything else is already
    settled by the key.
    """
    judgment = judgment if isinstance(judgment, dict) else {}
    qid = question.get("id", "?")
    if objective is None:
        score = judgment.get("score")
        if usable_score(score):
            return None
        needs = '%s is a free response and needs {"score": a number from 0 to 1}' % qid
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            # A percentage or a count of rubric points, most likely: refused, never cut down to 1.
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
    """Final result for one question: {"verdict", "score", "feedback",
    "pattern", "note", "overridden"}, plus "set_aside": a reason in SET_ASIDE (a
    right answer only) or "not_transfer": True when the judgment asks for them.

    `objective` is what `grade_objective` returned (None for a free response).
    """
    judgment = judgment if isinstance(judgment, dict) else {}
    missing = judgment_problem(question, objective, judgment)
    if missing:
        raise EttaError("E_MISSING_JUDGMENT", missing,
                        "Add a judgment for this question and call quiz record again.")

    overridden = False
    if objective is None:
        score = float(judgment["score"])  # from 0 to 1: judgment_problem refused anything else
        verdict = "correct" if score >= constants.FREE_RESPONSE_PASS else "incorrect"
    elif objective["verdict"] == "uncertain":
        verdict = _adjudicated_verdict(judgment)
        score = 1.0 if verdict == "correct" else 0.0
    else:
        # The key gave a verdict, so it gave the score with it (None only while "uncertain").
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
    return out


def lowering_marks(question: typed.Question, verdict, judgment) -> typed.LoweringMarks:
    """{"set_aside": a reason in SET_ASIDE} and/or {"not_transfer": True} from a judgment,
    checked.

    "set_aside" leaves a right answer out of the count, so it is taken on a right answer
    alone and refused on a wrong or blank one (E_BAD_JUDGMENT). "not_transfer" corrects
    the question's label, so it is taken whatever the answer was: a miss in a new setting
    counts for more than an ordinary miss. On a question that is not a transfer question
    it changes nothing and is left out.
    """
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
        _refuse_unless_right(qid, verdict, reason)
        out["set_aside"] = reason
    flag = judgment.get("not_transfer")
    if flag is not None and flag is not False:
        if flag is not True:
            raise EttaError("E_BAD_JUDGMENT", '%s: "not_transfer" must be true.' % qid,
                            'Write "not_transfer": true, or leave it out.')
        if question.get("is_transfer"):
            out["not_transfer"] = True
    return out


def _refuse_unless_right(qid, verdict, reason):
    """Raise E_BAD_JUDGMENT when "set_aside" is put on an answer that is not right."""
    if verdict != "correct":
        fix = 'Remove "set_aside" from this judgment and call quiz record again.'
        if reason == "invalid":
            fix = ('If the key was wrong and the learner\'s answer was right, credit it instead with '
                   '{"override": "correct", "basis": "key_error"} (a written answer: with its "score"). '
                   'Otherwise remove "set_aside" from this judgment and call quiz record again.')
        raise EttaError("E_BAD_JUDGMENT",
                        '%s was not answered right, so "set_aside" cannot apply: it leaves a right '
                        "answer out of the count." % qid, fix)


def usable_score(value):
    """True for a score a free response may be given: a number from 0 to 1, not a bool.

    Anything outside that range is refused rather than held to it: a 10 or an 82 is a
    count of rubric points or a percentage, and holding it to 1 would turn any such slip
    into full credit. The value is compared, never converted first, so a whole number too
    large for a float (and infinity, and NaN) is simply not usable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return 0 <= value <= 1


def _adjudicated_verdict(judgment):
    """The tutor's decision on an uncertain answer. {"override": "correct"} is
    read as the same decision, since nothing was decided yet to override."""
    for key in ("verdict", "override"):
        if judgment.get(key) in ("correct", "incorrect"):
            return judgment[key]
    return None


def _override_to_correct(question: typed.Question, objective: typed.KeyedResult, judgment):
    """True when the tutor validly overrides a keyed "incorrect" to "correct".

    Overrides only ever help the learner: an answer the key marked correct
    stays correct, so a wrong key can never cost the learner a mark. Credit a
    wrong key gave is taken out of the count with "set_aside": "invalid"
    (lowering_marks), which leaves the verdict as it is.
    """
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
        # Mastery comes only from the learner's own answers: a non-answer has nothing to credit.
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
    """A stored error-pattern label: no < > or backticks, single spaces, capped
    in length. These labels are fed back into later lessons, so anything that
    looks like markup is dropped. Empty -> None."""
    if not isinstance(text, str):
        return None
    kept = "".join(ch for ch in text if ch not in "<>`")
    collapsed = " ".join(kept.split())
    return collapsed[:constants.ERROR_PATTERN_MAX_CHARS] or None


def _clean(text, one_line=False):
    """Text from a judgment, trimmed (with `one_line`, every run of white space made one
    space); None for anything that is not a string or is empty."""
    if not isinstance(text, str):
        return None
    text = " ".join(text.split()) if one_line else text.strip()
    return text or None
