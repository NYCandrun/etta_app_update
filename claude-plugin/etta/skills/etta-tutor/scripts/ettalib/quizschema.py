"""Validates a quiz the tutor has written, before the learner sees it.

Port of the desktop app's `ai/quiz_schema.rs` (repair what has an obvious fix,
reject the rest, never silently zero a question) plus authoring checks that
matter for mastery: question counts per quiz kind, at least one transfer
question, answers the checker can actually compare, figures that can be drawn,
and, on sheets that cover several concepts, questions that match the plan.

`validate` returns the canonical questions (ids q1..qN, with the answer key).
`redact` is the only view of them that may be shown to the learner.
`question_fingerprints` and `loose_fingerprints` let the quiz flow refuse a
question the learner has already seen answered, word for word or reworded.

What this module owns: the canonical form of a question, which is what the quiz
flow seals, grades and stores. Its keys, in this order: "id", "type", "prompt",
"concept_id" (only where a question names its concept), then "options"
(multiple_choice: {"id", "text", "isCorrect", "misconception" on a wrong option}),
or "blanks" with "tolerance" and "common_wrong" when given (fill_in_blank), or
"rubric" (free_response); then "explanation", "difficulty", "is_transfer", and
"chart" when the question has a figure. `quiz new` adds "figure" once it is drawn.

What it must never do: read or write a file, look at the learner's record, change
the object it was given, or let anything from the answer key into `redact`.

What a reviewer should hold it to:
- Every problem of a quiz is reported in one E_BAD_QUIZ, in question order, each
  question's own problems before those of the quiz as a whole; questions are returned
  only when no problem at all was found.
- A problem stops the quiz. A warning does not stop it here: `quizflow.new` holds a new
  quiz back on one (E_QUIZ_WARNINGS) unless its caller accepts the warnings. The order of
  both lists is part of what `quiz new` prints.
- A key it does not know is never dropped without a word: in a question, an option or a
  common_wrong entry it is a problem that names the key (QUESTION_KEYS, OPTION_KEYS,
  COMMON_WRONG_KEYS), because a misspelled "tolerance" or "misconception" is otherwise
  lost in silence.
- A check added after quizzes were already recorded refuses a new quiz only: with
  `repeats_refused` False (a recorded quiz brought into the record again) what it finds
  is a warning, so a quiz an earlier engine accepted can still be carried.
- The fingerprints of earlier quizzes are made again from their recorded questions at
  each comparison and are never stored, so both sides always use the same recipe.

Reading order: `validate`, then `_repair_question` and the `_repair_*` helpers it
calls, then `_check_whole_quiz`, `_check_plan` and `_check_repeats`; `redact` and the
fingerprints stand on their own.
"""

import collections
import copy
import decimal
import hashlib
import json
import math
import re
from typing import Dict, List, Optional, Tuple, cast

from . import american, chart, constants, grading, mathq, typed
from .errors import EttaError

QUESTION_TYPES = ("multiple_choice", "fill_in_blank", "free_response")
FREE_TEXT_ALIASES = ("short_answer", "open_ended", "essay")  # repaired to free_response
DEFAULT_RUBRIC = "Grade for correctness and completeness."
KINDS_NEEDING_TRANSFER = ("standard", "review", "testout")
# The transfer questions the brief's plan asks for where it asks for more than the one a
# quiz is refused without (brief.QUIZ_MIX gives the same numbers; a test compares them).
# Fewer is a warning: transfer answers carry a quarter of mastery.
USUAL_TRANSFER = {"standard": 2, "testout": 2}
# With at least this many multiple-choice questions, the right option always in one place
# is a pattern a learner can answer by.
SAME_PLACE_MIN = 4
# Kinds whose every question names the concept it tests ("concept_id").
KINDS_WITH_CONCEPTS = ("placement", "mixed", "milestone")
# Sheets that cover several planned concepts, with the questions each one gets:
# the kind's per-concept target from constants, one either side of it.
PER_CONCEPT_TARGET = {"mixed": constants.MIXED_QUESTIONS_PER_CONCEPT,
                      "milestone": constants.MILESTONE_QUESTIONS_PER_CONCEPT}
PER_CONCEPT_SLACK = 1
# Curriculum phases of the physics subjects, where answers are measured
# quantities and a numeric blank should say how close is close enough (SPEC-2 3.2).
MEASURED_PHASES = (3, 4)
USUAL_OPTION_COUNT = 4
# Every key a question may hold as the tutor writes it, in the order a message lists them,
# and the further ones that are read or carried: the other spelling of "is_transfer", and
# "id" and "figure", which a question already made canonical holds.
QUESTION_KEYS = ("type", "prompt", "concept_id", "options", "blanks", "tolerance", "common_wrong",
                 "rubric", "explanation", "difficulty", "is_transfer", "chart")
QUESTION_KEYS_ALSO_READ = ("isTransfer", "id", "figure")
OPTION_KEYS = ("id", "text", "isCorrect", "misconception")
OPTION_KEYS_ALSO_READ = ("is_correct",)
COMMON_WRONG_KEYS = ("answer", "misconception")
_CHART_FENCE = re.compile(r"(```|~~~)\s*etta-chart", re.IGNORECASE)
# A fill-in is compared by VALUE, so "sqrt(50)" is accepted for 5*sqrt(2) and 45000
# for 4.5*10^4. A prompt that tells the learner what form to give the answer in may be
# testing the form: warn. Only instructions about the answer count ("a simplified income
# tax" is not one), and a prompt that asks for one number or one part of the result
# (a coefficient, a real part) is not testing the form at all.
_FORM_WORDS = re.compile(r"\b(simplify|simplified form|simplest form|lowest terms|in scientific notation|"
                         r"in standard form|in exact form|factori[sz]e|rationali[sz]e the denominator|"
                         r"expand)\b", re.IGNORECASE)
_ASKS_FOR_A_PART = re.compile(r"\b(coefficient|single number|real part|imaginary part|the value of|"
                              r"constant term)\b", re.IGNORECASE)
# A prompt that names the precision of the answer ("to one decimal place", "to 3 significant
# figures"): a tolerance wider than half a unit in that last place accepts wrong answers.
_PRECISION = re.compile(r"\b(\d+|one|two|three|four|five|six)\s+(decimal\s+places?|significant\s+figures?)\b",
                        re.IGNORECASE)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_EXACT = re.compile(r"exact", re.IGNORECASE)
# The numbers written in a prompt, for the loose fingerprint: a thousands separator is
# part of the number, a sign is not (spacing around a minus varies with the wording).
_PROMPT_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+")
# In an accepted answer, a comma with a number after it that could stand alone: "2,100" may
# be the two values 2 and 100, where "2,000" can only be two thousand.
_MAY_BE_A_LIST = re.compile(r",[1-9]")
# A gap the learner is to fill, as a prompt draws one: a run of underscores.
_GAP = re.compile(r"_{2,}")
# Two accepted answers further apart than this, relative to the larger, are two different
# values and not two ways of writing one ("0.33" for "1/3" is within it). A question's own
# tolerance is used in its place when it has one.
SAME_ANSWER_TOLERANCE = 0.02


def validate(raw, kind, expect_concepts=None, phase_of=None, tagged=None,
             repeats_refused=True) -> Tuple[List[typed.Question], List[str]]:
    """Check and repair a quiz. Returns (canonical questions, warnings).

    `raw` is the parsed quiz file: a list of questions or {"questions": [...]}
    (JSON text is accepted too). Raises EttaError E_BAD_QUIZ listing every
    problem found, so the quiz can be fixed in one pass.

    `expect_concepts`: for placement, the probe ids (one question each); for a
    mixed or milestone sheet, the planned concept ids. `phase_of(concept_id)`
    gives the curriculum phase a question belongs to (concept_id is None on a
    quiz about one concept); it is only used for authoring warnings.

    `tagged`: on a quiz about one concept that may name the concept each question
    tests (a test-out on a subject's capstone), the concept ids a question's
    optional "concept_id" may name; None means questions name no concept.

    `repeats_refused`: True for a quiz that is new. False is for a quiz that was already
    sat and recorded and is being brought into the record again (the sync modules' replay),
    perhaps by an engine that did not yet make these checks, and makes each of them a
    warning: a question that repeats another question of the same quiz word for word, a
    key that is not known, an "is_transfer" that is not true or false, two options
    with the same text, and a fill-in with two gaps keyed with two different values.
    """
    if kind not in constants.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", 'Unknown quiz kind "%s".' % kind,
                        "Use one of: %s." % ", ".join(constants.QUIZ_KINDS))
    problems: List[str] = []
    warnings: List[str] = []
    questions: List[typed.Question] = []
    items = _question_list(raw, problems)
    if items is not None:
        for number, item in enumerate(items, start=1):
            qid = "q%d" % number
            question, found, noticed = _repair_question(item, qid, kind, phase_of, tagged, repeats_refused)
            problems.extend("%s: %s" % (qid, text) for text in found)
            warnings.extend("%s: %s" % (qid, text) for text in noticed)
            if not found:
                questions.append(question)
        _check_whole_quiz(items, questions, kind, expect_concepts, problems, warnings, repeats_refused)
        _check_repeats(questions, problems if repeats_refused else warnings)
    if problems:
        lines = ["The quiz has %d problem(s):" % len(problems)]
        lines.extend("- " + text for text in problems)
        raise EttaError("E_BAD_QUIZ", "\n".join(lines),
                        "Rewrite the quiz file fixing these and call quiz new again.")
    return questions, warnings


def redact(questions: List[typed.Question]) -> List[typed.PublicQuestion]:
    """Learner-safe view: id, type, prompt, option id/text, and the drawn figure
    ({"path", "table"}) once `quiz new` has added one. Nothing from the key."""
    safe = []
    for question in questions:
        item: typed.PublicQuestion = {"id": question["id"], "type": question["type"], "prompt": question["prompt"]}
        if question.get("options") is not None:
            item["options"] = [{"id": option["id"], "text": option["text"]}
                               for option in question["options"]]
        if isinstance(question.get("figure"), dict):
            # A drawn figure holds both (chart.figure); nothing else it may hold is shown.
            item["figure"] = cast(typed.Figure, {key: question["figure"][key] for key in ("path", "table")
                                                 if key in question["figure"]})
        safe.append(item)
    return safe


def content_hash(questions: List[typed.Question]) -> str:
    """Fingerprint of a quiz's prompts, used to refuse serving the same quiz
    twice. Question order, letter case and spacing do not change it. A question
    with a figure is fingerprinted with its chart too, so "What is the slope of
    the line shown?" over a new line is a new question."""
    prompts = sorted(_hashed_text(q) for q in questions)
    return hashlib.sha256("\n".join(prompts).encode("utf-8")).hexdigest()


def question_fingerprints(questions: List[typed.Question], keep_case=False):
    """One fingerprint per question, in order, made from what the learner sees: its prompt
    (case and spacing ignored), its figure (chart) and its option texts. A prompt reused with
    new options or a new figure is a new question; the same question in another order or
    with its options shuffled is not. The accepted answers are left out, because the learner
    never sees them: one problem keyed "2" and again keyed "2.0" is one question.

    With `keep_case` the letter case counts (spacing still does not): the form the check
    inside one quiz uses, where "Find f(3)" and "Find F(3)" are two questions."""
    fold = (lambda text: text) if keep_case else (lambda text: text.lower())
    out = []
    for question in questions:
        parts = [_hashed_text(question, keep_case)]
        options = question.get("options") or []
        parts.append("|".join(sorted(fold(" ".join(str(o.get("text", "")).split()))
                                     for o in options if isinstance(o, dict))))
        out.append(hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest())
    return out


def loose_fingerprints(questions: List[typed.Question]):
    """One fingerprint per question, in order, or None: what stays the same when a question
    is copied under new wording. It is made from the numbers in the prompt (sorted), the
    option texts (sorted, case and spacing ignored), the keyed answer (the right option's
    text, or the first accepted blank) and the figure, if any. It is made only when the
    prompt holds at least two numbers, or the question has options and a number appears in
    its prompt or its options: a prompt with one number or none and no options is too
    little to tell a copy from a new question, and so are options made only of words
    ("yes" and "no", or the names of four laws) under a prompt without numbers, which many
    different questions share."""
    out: List[Optional[str]] = []
    for question in questions:
        numbers = sorted(_number_key(found) for found in _PROMPT_NUMBER.findall(str(question.get("prompt", ""))))
        options = [option for option in question.get("options") or [] if isinstance(option, dict)]
        numbered = bool(numbers) or any(_PROMPT_NUMBER.search(str(option.get("text", ""))) for option in options)
        if len(numbers) < 2 and not (options and numbered):
            out.append(None)
            continue
        parts = ["numbers " + " ".join(numbers),
                 "options " + "|".join(sorted(_folded(option.get("text", "")) for option in options)),
                 "key " + _folded(_keyed_answer(question))]
        if question.get("chart") is not None:
            parts.append("chart " + json.dumps(question["chart"], sort_keys=True, separators=(",", ":")))
        out.append(hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest())
    return out


def _keyed_answer(question: typed.Question):
    """The answer the key holds: the right option's text, or the first accepted blank."""
    for option in question.get("options") or []:
        if isinstance(option, dict) and option.get("isCorrect"):
            return option.get("text", "")
    blanks = question.get("blanks") or []
    return blanks[0] if blanks else ""


def _number_key(text):
    """A number as written, reduced to one form: "1,000.50" and "1000.5" are the same."""
    text = text.replace(",", "")
    whole, _point, fraction = text.partition(".")
    whole = whole.lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    return whole + ("." + fraction if fraction else "")


def _folded(text):
    """`text` as the loose fingerprint reads it: single spaces, lower case."""
    return " ".join(str(text).split()).lower()


def _hashed_text(question: typed.Question, keep_case=False):
    """What stands for a question in a fingerprint: its prompt with single spaces (in lower
    case unless `keep_case`), followed by its chart when it has one."""
    text = " ".join(str(question.get("prompt", "")).split())
    if not keep_case:
        text = text.lower()
    if question.get("chart") is not None:
        text += " " + json.dumps(question["chart"], sort_keys=True, separators=(",", ":"))
    return text


# --- reading the file ----------------------------------------------------------

def _question_list(raw, problems):
    """The list of questions in a quiz file, or None (with the reason added to `problems`)
    when the file is not JSON or holds no list. Accepts the parsed file or its text, a bare
    list or {"questions": [...]}."""
    if isinstance(raw, str):
        try:
            raw = json.loads(_without_code_fence(raw), object_pairs_hook=_each_key_once)
        except ValueError as err:
            problems.append("quiz output is not valid JSON: %s" % err)
            return None
    if isinstance(raw, dict):
        raw = raw.get("questions")
    if not isinstance(raw, list):
        problems.append("quiz output must be a JSON array")
        return None
    return raw


def _each_key_once(pairs):
    """The object as json.loads would build it, refused when one key comes twice: the last
    value would replace the first without a word."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("an object gives the key %s more than once" % json.dumps(key))
        out[key] = value
    return out


def _without_code_fence(text):
    """`text` without the markdown code fence a model may wrap JSON in."""
    text = text.strip()
    for fence in ("```json", "```"):
        while text.startswith(fence):
            text = text[len(fence):]
    while text.endswith("```"):
        text = text[:-3]
    return text.strip()


# --- one question --------------------------------------------------------------

def _repair_question(item, qid, kind, phase_of=None, tagged=None, fresh=True):
    """Returns (canonical question, problems, warnings) for one question.

    The question is built in the key order the module docstring gives, and the problems
    and warnings are listed in the order the checks below are made: keys that are not
    known, type, prompt, concept, what the type holds, tolerance out of place, the transfer
    flag, wording, figure. With a problem the question is still returned, unfinished;
    `validate` drops it. `fresh` is False for a quiz that was already recorded: what a
    newer check finds is then a warning (see `validate`, `repeats_refused`)."""
    problems, warnings = [], []
    if not isinstance(item, dict):
        return None, ["not a JSON object"], warnings
    newer = problems if fresh else warnings     # where a check added since goes
    _unknown_keys(item, QUESTION_KEYS, QUESTION_KEYS_ALSO_READ, "", newer)

    qtype = _repair_type(item, problems)
    prompt = item.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        problems.append("missing string prompt")
        prompt = ""
    explanation = item.get("explanation")
    if not isinstance(explanation, str):
        explanation = ""

    question = {"id": qid, "type": qtype, "prompt": prompt.strip()}
    concept_id = _repair_concept_id(item, kind, tagged, problems)
    if concept_id:
        question["concept_id"] = concept_id

    if qtype == "multiple_choice":
        question["options"] = _repair_options(item.get("options"), problems, warnings, newer)
    elif qtype == "fill_in_blank":
        question["blanks"] = _repair_blanks(item.get("blanks"), problems, warnings)
        tolerance = _repair_tolerance(item, question["blanks"], problems, warnings)
        measured = _measured(phase_of, question.get("concept_id"))
        if tolerance is not None:
            question["tolerance"] = tolerance
            if not measured:
                # Physics answers are measured quantities and keep their usual 1%.
                precision = _precision_warning(question["prompt"], question["blanks"], tolerance)
                if precision:
                    warnings.append(precision)
        elif measured and not _EXACT.search(question["prompt"]):
            # A key of exactly 0 is left out: a relative tolerance does nothing for it (C054).
            numbers = [blank for blank in question["blanks"] if mathq.numeric_value(blank) not in (None, 0)]
            if numbers:
                warnings.append('blank "%s" has no "tolerance": if this is a measured quantity, an answer '
                                'rounded differently will be marked wrong: add "tolerance": 0.01; ignore '
                                "this for an exact value such as a unit conversion or a count" % numbers[0])
        else:
            rounded = _rounded_key_warning(question["prompt"], question["blanks"])
            if rounded:
                warnings.append(rounded)
        apart = _answers_apart(question["blanks"], tolerance)
        if apart:
            gaps = len(_GAP.findall(question["prompt"]))
            if gaps >= 2:
                newer.append('the prompt has %d gaps and blanks "%s" and "%s" are different values: either '
                             'one alone would earn full credit, because "blanks" lists the ways of writing '
                             "one answer; ask for one value in each question, or use a free_response"
                             % ((gaps,) + apart))
            else:
                # Only a warning: "give one solution" with both roots listed is a fair question.
                warnings.append('blanks "%s" and "%s" are different values, and either one alone earns '
                                'full credit: "blanks" lists the ways of writing one answer, so ask for '
                                "two values in a free_response or in two questions" % apart)
        form = _form_warning(question["prompt"])
        if form:
            warnings.append(form)
        common_wrong = _repair_common_wrong(item.get("common_wrong"), question["blanks"],
                                            warnings, question.get("tolerance"), newer)
        if common_wrong:
            question["common_wrong"] = common_wrong
    elif qtype == "free_response":
        rubric = item.get("rubric")
        has_rubric = isinstance(rubric, str) and rubric.strip()
        question["rubric"] = rubric.strip() if has_rubric else DEFAULT_RUBRIC
    if qtype != "fill_in_blank" and item.get("tolerance") is not None:
        warnings.append('"tolerance" only applies to fill_in_blank questions; it was ignored')
    question["explanation"] = explanation
    question["difficulty"] = _difficulty(item.get("difficulty"))
    question["is_transfer"] = _is_transfer(item)
    flag = item["is_transfer"] if "is_transfer" in item else item.get("isTransfer")
    if flag is not None and not isinstance(flag, bool):
        # Only a real true counts, so "true" in quotes would silently make an ordinary question.
        newer.append('"is_transfer" must be true or false, not %s' % json.dumps(flag))

    shown = [prompt, explanation] + [o["text"] for o in question.get("options") or []]
    _check_wording(shown, question.get("rubric"), problems)
    if item.get("chart") is not None:
        figure = _repair_chart(item["chart"], problems, warnings)
        if figure is not None:
            question["chart"] = figure
    return question, problems, warnings


def _unknown_keys(item, known, also_read, where, found):
    """Add to `found` one line for each key of `item` that is neither in `known` (the keys the
    tutor writes, which the line lists) nor in `also_read`. `where` leads the line ("option
    b: "). A key that is not read is a field that is lost: a misspelled "tolerance" leaves a
    question without one."""
    for key in item:
        if key not in known and key not in also_read:
            found.append('%sunknown key %s: it would not be read, so correct its name or remove it '
                         "(the keys are %s)" % (where, json.dumps(key), ", ".join(known)))


def _repair_type(item, problems):
    """The question's type, a free-text alias repaired to "free_response". A missing or
    unsupported type is a problem, and is returned as it was written."""
    qtype = item.get("type")
    if not isinstance(qtype, str):
        problems.append("missing string type")
    elif qtype in FREE_TEXT_ALIASES:
        qtype = "free_response"
    elif qtype not in QUESTION_TYPES:
        # Never guessed and never auto-zeroed: the author must fix it.
        problems.append('unsupported question type "%s"' % qtype)
    return qtype


def _repair_concept_id(item, kind, tagged, problems):
    """The concept a question names ("concept_id", trimmed), or None when it names none or
    may not name one.

    On a placement check and on a sheet (KINDS_WITH_CONCEPTS) every question must name its
    concept: a missing one is a problem. On a quiz about one concept a "concept_id" is read
    only when `tagged` lists the concepts a question may name (a test-out on a subject's
    capstone); one outside that list is a problem, and none at all is fine."""
    concept_id = item.get("concept_id")
    named = concept_id.strip() if isinstance(concept_id, str) else ""
    if kind in KINDS_WITH_CONCEPTS:
        if not named:
            problems.append("%s question missing concept_id" % kind)
        return named or None
    if tagged is None or not named:
        return None
    if named not in tagged:
        problems.append("concept_id %s is not a concept this test-out covers (a concept of its "
                        "subject, or one a pass would place)" % named)
        return None
    return named


def _form_warning(prompt):
    """A warning when the prompt tells the learner what form to give the answer in (and does
    not ask for one part of the result): a fill-in is compared by value, so the form is not
    tested. Else None."""
    form = _FORM_WORDS.search(prompt)
    if form and not _ASKS_FOR_A_PART.search(prompt):
        return ('the prompt says "%s": if this blank asks for the expression itself, an equal but '
                "unsimplified answer is accepted too; use multiple_choice or free_response to "
                "test the form" % form.group(0))
    return None


def _check_wording(shown, rubric, problems):
    """Problems with the text the learner will read (`shown`: the prompt, the explanation
    and the option texts) and with the rubric: a chart written as text, and British spelling."""
    if any(_CHART_FENCE.search(text) for text in shown):
        problems.append('contains an etta-chart block; text is never drawn, so put the figure in '
                        'the question\'s "chart" field (or keep charts for lessons)')
    # Etta is written in American English, and a quiz is the tutor's own writing: refused here,
    # it is rewritten before the learner sees it. Accepted answers ("blanks") are not checked,
    # because a learner may type a British spelling and still be right.
    use = american.american_forms(shown + [rubric])
    if use:
        problems.append("is not in American English; use: %s" % "; ".join(use))


def _precision_warning(prompt, blanks, tolerance):
    """A warning when the prompt names the precision of the answer and the tolerance is wider
    than half a unit in that last place, relative to the first numeric blank; else None."""
    found = _PRECISION.search(prompt)
    if not found:
        return None
    word = found.group(1).lower()
    places = int(word) if word.isdigit() else _NUMBER_WORDS[word]
    values = [(blank, mathq.numeric_value(blank)) for blank in blanks]
    values = [(blank, value) for blank, value in values if value is not None and value != 0]
    if not values:
        return None
    blank, value = values[0]
    size = abs(value)
    if found.group(2).lower().startswith("decimal"):
        unit = 10.0 ** -places
    else:
        if places < 1:
            return None
        unit = 10.0 ** (math.floor(math.log10(size)) - places + 1)
    limit = unit / 2.0 / size
    if tolerance <= limit:
        return None
    decimals = max(0, -int(math.floor(math.log10(unit) + 0.5)))
    if unit / size <= tolerance * (1 + 1e-9):
        example = "(%s would pass for %s)" % ("%.*f" % (decimals, value - unit), blank)
    elif 0.6 * unit / size <= tolerance:
        example = ("(%s, which is %s to the precision asked, would pass for %s)"
                   % ("%.*f" % (decimals + 1, value - 0.6 * unit), "%.*f" % (decimals, value - unit), blank))
    else:
        example = "(an answer just over half a unit in the last place from %s would pass)" % blank
    shown = ("%.*f" % (max(1, -int(math.floor(math.log10(limit))) + 1), limit)).rstrip("0").rstrip(".")
    return ("the tolerance accepts answers that are wrong at the precision the prompt asks for %s; drop it "
            "or keep it under %s" % (example, shown))


def _rounded_key_warning(prompt, blanks):
    """A warning when the prompt names the precision of the answer and the first numeric blank,
    rounded to that precision, would not be accepted (1.414 for a key of sqrt(2), with no
    tolerance): the answer the prompt asks for would be marked wrong. Else None."""
    found = _PRECISION.search(prompt)
    if not found:
        return None
    word = found.group(1).lower()
    places = int(word) if word.isdigit() else _NUMBER_WORDS[word]
    values = [(blank, mathq.numeric_value(blank)) for blank in blanks]
    values = [(blank, value) for blank, value in values if value is not None and value != 0]
    if not values:
        return None
    blank, value = values[0]
    # The exact value where there is one: a float may have lost the digits asked for (C445).
    fraction = mathq.exact_value(blank)
    exact = (decimal.Decimal(repr(value)) if fraction is None
             else decimal.Decimal(fraction.numerator) / fraction.denominator)
    if found.group(2).lower().startswith("decimal"):
        last_place = -places
    elif places < 1:
        return None
    else:
        last_place = exact.adjusted() - places + 1
    try:
        # A half goes up, as a learner rounds it by hand.
        rounded = exact.quantize(decimal.Decimal(1).scaleb(last_place), rounding=decimal.ROUND_HALF_UP)
    except decimal.InvalidOperation:      # more digits than the context holds: nothing to say
        return None
    # "f" writes every digit ("1400" for 1.4E+3), whatever their number: a mass of 10^30 kg has
    # more of them than the context could hold in a second quantize.
    text = format(rounded, "f")
    if mathq.compare(text, blanks) == "correct":
        return None
    return ('the prompt asks for %s, but %s would be marked wrong for "%s": add "%s" to blanks'
            % (" ".join(found.group(0).split()), text, blank, text))


def _measured(phase_of, concept_id):
    """True when the question's subject is one where answers are measured quantities."""
    if phase_of is None:
        return False
    return phase_of(concept_id) in MEASURED_PHASES


def _repair_tolerance(item, blanks, problems, warnings):
    """The question's relative tolerance, or None when it has none (or a bad one)."""
    value = item.get("tolerance")
    if value is None:
        return None
    if not mathq.usable_tolerance(value) or value > constants.TOLERANCE_MAX:
        problems.append('"tolerance" must be a relative tolerance above 0 and at most %g '
                        "(0.01 means within 1%% of the accepted value)" % constants.TOLERANCE_MAX)
        return None
    values = [value for value in (mathq.numeric_value(blank) for blank in blanks) if value is not None]
    if not values:
        warnings.append('"tolerance" only applies to numeric answers, and no accepted answer here '
                        "is a number")
    elif not any(values):
        # C054: within 1% of 0 is 0 itself.
        warnings.append('"tolerance" is relative, so it allows nothing around an accepted answer of 0: '
                        "an answer that is not exactly 0 goes to you to judge")
    return float(value)


def _repair_chart(raw, problems, warnings):
    """The question's figure spec, checked as strictly as `quiz new` will draw it.

    Kept as written (a copy): `quiz new` draws it into charts/<quiz_id>-<qid>.svg.
    """
    spec, found, noticed = chart.check(raw)
    if spec is not None and not found:
        found, drawn = chart.drawn_faults(spec, figure=True)
        noticed = noticed + chart.repeated_tick_labels(spec) + drawn
    if spec is None or found:
        problems.append("chart: " + ("; ".join(found) if found else "it cannot be drawn"))
        return None
    warnings.extend("chart: " + text for text in noticed)
    return copy.deepcopy(raw)


def _difficulty(value):
    """The question's difficulty from 1 to 5: 1 when it is not a whole number, otherwise
    held to that range."""
    if isinstance(value, bool) or not isinstance(value, int):
        value = 1
    return min(5, max(1, value))


def _is_transfer(item):
    """Accepts is_transfer and isTransfer; only a real JSON true counts."""
    flag = item["is_transfer"] if "is_transfer" in item else item.get("isTransfer")
    return flag is True


def _repair_options(raw_options, problems, warnings, newer=None):
    """The options of a multiple-choice question, each {"id", "text", "isCorrect"} and, on
    a wrong option that gives one, "misconception". An id is kept bare ("A)" is "A"), and an
    option without an id gets the letter of its place. An option that cannot be read is a
    problem and is left out. Fewer than two options, two options with one id or one text,
    and anything but exactly one correct option are problems too; the warnings are about
    options that will confuse the checker or the learner, a wrong one equal in value to the
    right one among them. `newer` is the list a check added since quizzes
    were first recorded adds to (`problems` unless given: see `_repair_question`)."""
    newer = problems if newer is None else newer
    if not isinstance(raw_options, list):
        problems.append("multiple_choice missing options array")
        return []
    options = []
    for position, raw in enumerate(raw_options):
        if not isinstance(raw, dict):
            problems.append("option is not an object")
            continue
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            problems.append("option missing text")
            continue
        option_id = raw.get("id")
        if isinstance(option_id, str):
            # "A)", "(a)", "A." and "Option A" are the id "A": the learner types the letter.
            option_id = grading.bare_option_id(option_id)
        if not isinstance(option_id, str) or not option_id:
            option_id = _letter(position)
        flag = raw["isCorrect"] if "isCorrect" in raw else raw.get("is_correct")
        option = {"id": option_id.strip(), "text": text.strip(), "isCorrect": flag is True}
        _unknown_keys(raw, OPTION_KEYS, OPTION_KEYS_ALSO_READ, "option %s: " % option["id"], newer)
        misconception = raw.get("misconception")
        if isinstance(misconception, str) and misconception.strip() and not option["isCorrect"]:
            option["misconception"] = misconception.strip()
        options.append(option)

    if len(raw_options) < 2:
        problems.append("multiple_choice needs at least 2 options (found %d)" % len(raw_options))
    ids = [option["id"].lower() for option in options]
    if len(set(ids)) != len(ids):
        problems.append("option ids must be unique (give every option an id, or none)")
    correct = sum(1 for option in options if option["isCorrect"])
    if correct != 1:
        problems.append("multiple_choice must have exactly one correct option (found %d)" % correct)

    if len(raw_options) != USUAL_OPTION_COUNT:
        warnings.append("has %d options; %d is usual" % (len(raw_options), USUAL_OPTION_COUNT))
    # The same text as grading matches a typed answer on: "mW" and "MW" are two options.
    texts = [grading.option_text(option["text"]) for option in options]
    for text in sorted(set(texts), key=texts.index):
        twins = [option["id"] for option, own in zip(options, texts) if own == text]
        if len(twins) > 1:
            newer.append("options %s have the same text: only one of them can be the right answer, so "
                         "make every option different" % _listed(twins))
    right = next((text for option, text in zip(options, texts) if option["isCorrect"]), None)
    for option, text in zip(options, texts):
        if (correct == 1 and not option["isCorrect"] and text != right
                and mathq.compare(text, [right]) == "correct"):
            # Only a warning: a question may properly ask which of two equal forms is simplified.
            warnings.append("option %s (%s) equals the correct option (%s) in value, so a learner who "
                            "picks it is marked wrong: change it, unless the question asks which form "
                            "is right" % (option["id"], text, right))
    for option in options:
        if any(option["text"].lower() == other for other in ids if other != option["id"].lower()):
            warnings.append('option text "%s" is also another option\'s id; a typed "%s" will be '
                            "read as the id" % (option["text"], option["text"]))
    return options


def _listed(names):
    """Names as a sentence lists them: "a and b", "a, c and d"."""
    return names[0] if len(names) == 1 else "%s and %s" % (", ".join(names[:-1]), names[-1])


def _letter(position):
    """The id given to an option that has none: a, b, c ... by its place, then "opt27" on."""
    return "abcdefghijklmnopqrstuvwxyz"[position] if position < 26 else "opt%d" % (position + 1)


def number_text(value):
    """A bare JSON number as the text that is kept, for an accepted answer and for a learner's
    answer alike (quizflow stores an answer through here). str() writes a very small or very
    large number in e-notation ("6.67e-11"), which the checker does not read and no learner
    typed, so it is stored as "6.67*10^(-11)"."""
    mantissa, e_notation, exponent = str(value).partition("e")
    return "%s*10^(%d)" % (mantissa, int(exponent)) if e_notation else mantissa


def _answer_text(value):
    """An accepted answer as text. A bare JSON number is repaired to its text."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return number_text(value)
    return ""


def _repair_blanks(raw_blanks, problems, warnings):
    """The accepted answers of a fill-in question as texts, empty ones dropped. None left is
    a problem; one that holds symbols or a digit and cannot be read as a number ("2pi",
    "1e5") draws a warning, because it will be compared as text, and so does one that is
    read as a number and may have been meant as a pair or a list ("2,100")."""
    if not isinstance(raw_blanks, list):
        problems.append("fill_in_blank missing blanks array")
        return []
    blanks = [text for text in (_answer_text(value) for value in raw_blanks) if text]
    if not blanks:
        problems.append("fill_in_blank has no acceptable answers")
    for blank in blanks:
        symbols = any(ch.isdigit() or not (ch.isalnum() or ch == " ") for ch in blank)
        value = mathq.numeric_value(blank)
        if symbols and value is None:
            warnings.append('blank "%s": the checker will compare this as text; consider '
                            "free_response or add equivalent forms" % blank)
        elif value is not None and _MAY_BE_A_LIST.search(blank):
            warnings.append('blank "%s": the checker reads this as the one number %s; a pair or a '
                            "list of values belongs in a free_response" % (blank, blank.replace(",", "")))
    return blanks


def _answers_apart(blanks, tolerance):
    """The first two accepted answers that are different numbers, as a pair of texts, or
    None. Different means further apart than the question's tolerance, or than
    SAME_ANSWER_TOLERANCE when it has none, relative to the larger of the two. Answers
    that are not read as numbers are left alone: nothing tells two texts apart."""
    allowed = tolerance if tolerance is not None else SAME_ANSWER_TOLERANCE
    read = [(blank, mathq.numeric_value(blank)) for blank in blanks]
    read = [(blank, value) for blank, value in read if value is not None]
    for place, (first, value) in enumerate(read):
        for other, other_value in read[place + 1:]:
            if abs(value - other_value) > allowed * max(abs(value), abs(other_value)):
                return first, other
    return None


def _repair_common_wrong(raw, blanks, warnings, tolerance=None, newer=None):
    """Optional known wrong answers, each tagged with the misconception behind it. A key an
    entry may not hold goes to `newer` (the warnings unless given: see `_repair_question`)."""
    kept = []
    if raw is None:
        return kept
    for entry in raw if isinstance(raw, list) else [raw]:
        entry = entry if isinstance(entry, dict) else {}
        _unknown_keys(entry, COMMON_WRONG_KEYS, (), "common_wrong: ", warnings if newer is None else newer)
        answer = _answer_text(entry.get("answer"))
        misconception = entry.get("misconception")
        if not answer or not isinstance(misconception, str) or not misconception.strip():
            warnings.append("ignored a common_wrong entry without an answer and a misconception")
        elif blanks and mathq.compare(answer, blanks, tolerance) == "correct":
            warnings.append('ignored common_wrong answer "%s": it equals an accepted answer%s'
                            % (answer, " within the tolerance" if tolerance else ""))
        else:
            kept.append({"answer": answer, "misconception": misconception.strip()})
    return kept


# --- the quiz as a whole -------------------------------------------------------

def _check_whole_quiz(items, questions, kind, expect_concepts, problems, warnings, fresh=True):
    """What only the whole quiz can show: how many questions the kind takes, the transfer
    questions it needs or allows, a mix of question types, the right options not all in
    one place, and, where the engine chose the concepts, that the questions match them.
    Counted over `items` (every question as written); `questions` holds only those without
    a problem. The two warnings that compare a quiz with the plan it was written from (the
    usual number of transfer questions, the place of the right options) are for a new quiz
    only (`fresh`): a recorded quiz that is brought in again cannot be written again."""
    count = len(items)
    _target, minimum, maximum = constants.QUIZ_KINDS[kind]
    if count < constants.MIN_QUESTIONS:
        problems.append("quiz has too few questions (%d < %d)" % (count, constants.MIN_QUESTIONS))
    elif not minimum <= count <= maximum:
        if minimum == maximum:
            wanted = "exactly %d" % minimum
        else:
            wanted = "%d to %d" % (minimum, maximum)
        problems.append("a %s quiz needs %s questions (found %d)" % (kind, wanted, count))

    transfers = sum(1 for item in items if isinstance(item, dict) and _is_transfer(item))
    if kind in KINDS_NEEDING_TRANSFER and not transfers:
        problems.append('mastery needs transfer evidence: mark at least one question that '
                        'applies the idea in a new setting with "is_transfer": true')
    if kind == "check" and transfers > constants.CHECK_TRANSFER_MAX:
        problems.append("a check measures what placement assumed, so it asks at most %d transfer "
                        "question(s) (found %d)" % (constants.CHECK_TRANSFER_MAX, transfers))
    if fresh and 0 < transfers < USUAL_TRANSFER.get(kind, 0):
        warnings.append("a %s quiz usually has %d transfer questions (found %d): transfer answers carry "
                        "a quarter of mastery, so follow the plan's mix unless there is a reason not to"
                        % (kind, USUAL_TRANSFER[kind], transfers))

    if kind == "standard" and len(set(q["type"] for q in questions)) == 1:
        warnings.append("every question is %s; mix at least two question types"
                        % questions[0]["type"])

    if fresh:
        same_place = _same_place_warning(questions)
        if same_place:
            warnings.append(same_place)

    if kind in PER_CONCEPT_TARGET and expect_concepts is not None:
        _check_plan(items, kind, expect_concepts, problems)

    if kind == "placement" and expect_concepts is not None:
        _check_probes(items, expect_concepts, problems)


def _same_place_warning(questions: List[typed.Question]):
    """A warning when the quiz has SAME_PLACE_MIN or more multiple-choice questions and the
    right option of every one sits in the same place; else None."""
    places = [place for q in questions if q["type"] == "multiple_choice"
              for place, option in enumerate(q["options"]) if option["isCorrect"]]
    if len(places) < SAME_PLACE_MIN or len(set(places)) != 1:
        return None
    return ("the right option is %s in all %d multiple-choice questions: vary its place, so that the "
            "pattern cannot be answered instead of the questions"
            % (_ordinal_place(places[0]), len(places)))


def _ordinal_place(place):
    """The place of an option in words: 0 is "the first", 1 "the second"; past the fifth, a number."""
    words = ("first", "second", "third", "fourth", "fifth")
    return "the " + words[place] if place < len(words) else "number %d" % (place + 1)


def _check_probes(items, probes, problems):
    """A placement check asks one question about each probe concept, and about nothing else."""
    expected = collections.Counter(probes)
    named = [item.get("concept_id") for item in items if isinstance(item, dict)]
    got = collections.Counter(cid.strip() for cid in named if isinstance(cid, str) and cid.strip())
    if got != expected:
        detail = []
        if expected - got:
            detail.append("missing " + ", ".join(sorted((expected - got).elements())))
        if got - expected:
            detail.append("not expected " + ", ".join(sorted((got - expected).elements())))
        problems.append("placement needs one question per probe concept: " + "; ".join(detail))


def _check_repeats(questions: List[typed.Question], found):
    """Every question of a quiz is a different one: the same question twice (the same prompt
    with the same options and figure, as question_fingerprints reads them, however its
    accepted answers are spelled) measures one thing twice, and on a test-out it counts
    twice toward the pass. Only the exact fingerprint is used: two questions of one quiz may
    well share their numbers. Letter case counts here: a symbol's case can be the whole
    difference between two questions (f and F, g and G, v and V), and "word for word" must
    be true of what is refused."""
    first: Dict[str, str] = {}
    for question, mark in zip(questions, question_fingerprints(questions, keep_case=True)):
        if mark in first:
            found.append("%s repeats %s word for word: every question of a quiz must be a different "
                         "question" % (question["id"], first[mark]))
        else:
            first[mark] = question["id"]


def per_concept_range(kind):
    """(fewest, most) questions each planned concept gets on a mixed or milestone sheet."""
    target = PER_CONCEPT_TARGET[kind]
    return max(1, target - PER_CONCEPT_SLACK), target + PER_CONCEPT_SLACK


def _check_plan(items, kind, planned, problems):
    """Every question of a mixed or milestone sheet tests a planned concept, and every
    planned concept gets its share of questions."""
    planned = list(planned)
    counts = collections.Counter()
    for number, item in enumerate(items, start=1):
        cid = item.get("concept_id") if isinstance(item, dict) else None
        if not isinstance(cid, str) or not cid.strip():
            continue        # already reported as missing
        cid = cid.strip()
        if cid in planned:
            counts[cid] += 1
        else:
            problems.append("q%d: concept_id %s is not in the plan (%s)" % (number, cid, ", ".join(planned)))
    fewest, most = per_concept_range(kind)
    for cid in planned:
        if not fewest <= counts[cid] <= most:
            problems.append("%s has %d question(s); a %s sheet asks %d to %d about each planned concept"
                            % (cid, counts[cid], kind, fewest, most))
