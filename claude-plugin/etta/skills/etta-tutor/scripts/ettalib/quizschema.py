"""Validates and repairs a quiz the tutor has written, before the learner sees it.

`validate` returns the questions in the form that is sealed, graded and stored, answer key included. The learner may
be shown only what `redact` gives. Every problem of a quiz is reported at once, so that it can be fixed in one pass.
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
# Transfer questions the plan asks for; constants.QUIZ_MIX holds the same numbers.
USUAL_TRANSFER = {"standard": 2, "testout": 2}
# From this many multiple-choice questions on, a right option always in the same place draws a warning.
SAME_PLACE_MIN = 4
KINDS_WITH_CONCEPTS = ("placement", "mixed", "milestone")
# Questions about each planned concept of a sheet, give or take PER_CONCEPT_SLACK.
PER_CONCEPT_TARGET = {"mixed": constants.MIXED_QUESTIONS_PER_CONCEPT,
                      "milestone": constants.MILESTONE_QUESTIONS_PER_CONCEPT}
PER_CONCEPT_SLACK = 1
# Curriculum phases of the physics subjects, where a numeric blank should have a tolerance.
MEASURED_PHASES = (3, 4)
USUAL_OPTION_COUNT = 4
QUESTION_KEYS = ("type", "prompt", "concept_id", "options", "blanks", "tolerance", "common_wrong",
                 "rubric", "explanation", "difficulty", "is_transfer", "chart")
QUESTION_KEYS_ALSO_READ = ("isTransfer", "id", "figure")
OPTION_KEYS = ("id", "text", "isCorrect", "misconception")
OPTION_KEYS_ALSO_READ = ("is_correct",)
COMMON_WRONG_KEYS = ("answer", "misconception")
_CHART_FENCE = re.compile(r"(```|~~~)\s*etta-chart", re.IGNORECASE)
# A fill-in is compared by value ("sqrt(50)" is accepted for 5*sqrt(2)), so a prompt that asks for a form, such as
# "simplify", draws a warning, unless it asks for one number or one part of the result.
_FORM_WORDS = re.compile(r"\b(simplify|simplified (?:form|fraction)|simplest (?:\w+ )?(?:form|terms)|"
                         r"lowest terms|reduced? (?:the )?(?:form|fraction)|"
                         r"reduce \$?(?:\d+ ?/ ?\d+|\\[dt]?frac)|as a (?:single power|power of)|"
                         r"in scientific notation|in standard form|in exact form|factori[sz]e|"
                         r"rationali[sz]e the denominator|expand)\b", re.IGNORECASE)
_ASKS_FOR_A_PART = re.compile(r"\b(coefficient|single number|real part|imaginary part|the value of|"
                              r"constant term)\b", re.IGNORECASE)
_PRECISION = re.compile(r"\b(\d+|one|two|three|four|five|six)\s+"
                        r"(decimal\s+places?|significant\s+(?:figures?|digits?)|sig\.?\s*figs?)\b", re.IGNORECASE)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_NEAREST_PLACES = {"tenth": 1, "hundredth": 2, "cent": 2, "thousandth": 3, "whole number": 0, "whole": 0,
                   "integer": 0, "degree": 0, "dollar": 0}
_NEAREST = re.compile(r"\bnearest\s+(%s)\b" % "|".join(_NEAREST_PLACES), re.IGNORECASE)
_EXACT = re.compile(r"exact", re.IGNORECASE)
# For loose_fingerprints. The sign is left out, because the spacing around a minus varies with the wording.
_PROMPT_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+")
# "2,100" may be the two values 2 and 100; "2,000" can only be two thousand.
_MAY_BE_A_LIST = re.compile(r",[1-9]")
_GAP = re.compile(r"_{2,}")
# Accepted answers further apart than this, relative to the larger, are two values and not two ways of writing one.
SAME_ANSWER_TOLERANCE = 0.02


def validate(raw, kind, expect_concepts=None, phase_of=None, tagged=None,
             repeats_refused=True) -> Tuple[List[typed.Question], List[str]]:
    """Check and repair a quiz. Returns (canonical questions, warnings) or raises E_BAD_QUIZ.

    `raw`: the parsed quiz file or its text.
    `expect_concepts`: a placement check's probe ids, or a sheet's planned concept ids.
    `phase_of(concept_id)`: the curriculum phase. The id is None on a quiz about one concept.
    `tagged`: the concept ids a capstone test-out's questions may name. None: questions name no concept.
    `repeats_refused`: False when a replay sends in a quiz already recorded. Repeated questions, and what newer checks
    find, are then only warnings."""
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
                        "Fix these, write the whole quiz to a new file, and call quiz new again.")
    return questions, warnings


def redact(questions: List[typed.Question]) -> List[typed.PublicQuestion]:
    """What a learner may see of the questions: nothing from the key."""
    safe = []
    for question in questions:
        item: typed.PublicQuestion = {"id": question["id"], "type": question["type"], "prompt": question["prompt"]}
        if question.get("options") is not None:
            item["options"] = [{"id": option["id"], "text": option["text"]}
                               for option in question["options"]]
        if isinstance(question.get("figure"), dict):
            item["figure"] = cast(typed.Figure, {key: question["figure"][key] for key in ("path", "table")
                                                 if key in question["figure"]})
        safe.append(item)
    return safe


def content_hash(questions: List[typed.Question]) -> str:
    """Fingerprint of a whole quiz. Question order, letter case and spacing do not change it."""
    prompts = sorted(_hashed_text(q) for q in questions)
    return hashlib.sha256("\n".join(prompts).encode("utf-8")).hexdigest()


def question_fingerprints(questions: List[typed.Question], keep_case=False):
    """One fingerprint per question of what the learner sees: prompt, chart, and option texts in any order. With
    `keep_case`, "Find f(3)" and "Find F(3)" are two questions."""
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
    """One fingerprint per question of what a reworded copy keeps: numbers, options, chart and answer. None where
    there is too little of that to tell a copy from a new question."""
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
    for option in question.get("options") or []:
        if isinstance(option, dict) and option.get("isCorrect"):
            return option.get("text", "")
    blanks = question.get("blanks") or []
    return blanks[0] if blanks else ""


def _number_key(text):
    """A number as written, in one form: "1,000.50" and "1000.5" are the same."""
    text = text.replace(",", "")
    whole, _point, fraction = text.partition(".")
    whole = whole.lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    return whole + ("." + fraction if fraction else "")


def _folded(text):
    return " ".join(str(text).split()).lower()


def _hashed_text(question: typed.Question, keep_case=False):
    text = " ".join(str(question.get("prompt", "")).split())
    if not keep_case:
        text = text.lower()
    if question.get("chart") is not None:
        text += " " + json.dumps(question["chart"], sort_keys=True, separators=(",", ":"))
    return text


# --- reading the file ----------------------------------------------------------

def _question_list(raw, problems):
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
    """A json.loads hook that refuses a repeated key. By itself json.loads silently keeps the last value."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("an object gives the key %s more than once" % json.dumps(key))
        out[key] = value
    return out


def _without_code_fence(text):
    text = text.strip()
    for fence in ("```json", "```"):
        while text.startswith(fence):
            text = text[len(fence):]
    while text.endswith("```"):
        text = text[:-3]
    return text.strip()


# --- one question --------------------------------------------------------------

def _repair_question(item, qid, kind, phase_of=None, tagged=None, fresh=True):
    """(canonical question, problems, warnings). The question is incomplete when there are problems. `fresh` is
    validate's `repeats_refused`."""
    problems, warnings = [], []
    if not isinstance(item, dict):
        return None, ["not a JSON object"], warnings
    newer = problems if fresh else warnings     # for checks that quizzes already recorded may fail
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
                # A measured physics answer keeps its usual 1% tolerance.
                precision = _precision_warning(question["prompt"], question["blanks"], tolerance)
                if precision:
                    warnings.append(precision)
        elif measured and not _EXACT.search(question["prompt"]):
            # An accepted answer of 0 is skipped: a relative tolerance does nothing for it.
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
        # Only JSON true counts: "true" in quotes would silently make an ordinary question.
        newer.append('"is_transfer" must be true or false, not %s' % json.dumps(flag))

    shown = [prompt, explanation] + [o["text"] for o in question.get("options") or []]
    _check_wording(shown, question.get("rubric"), problems)
    if item.get("chart") is not None:
        figure = _repair_chart(item["chart"], problems, warnings)
        if figure is not None:
            question["chart"] = figure
    return question, problems, warnings


def _unknown_keys(item, known, also_read, where, found):
    for key in item:
        if key not in known and key not in also_read:
            found.append('%sunknown key %s: it would not be read, so correct its name or remove it '
                         "(the keys are %s)" % (where, json.dumps(key), ", ".join(known)))


def _repair_type(item, problems):
    qtype = item.get("type")
    if not isinstance(qtype, str):
        problems.append("missing string type")
    elif qtype in FREE_TEXT_ALIASES:
        qtype = "free_response"
    elif qtype not in QUESTION_TYPES:
        problems.append('unsupported question type "%s"' % qtype)
    return qtype


def _repair_concept_id(item, kind, tagged, problems):
    """The concept a question names, or None. On a quiz about one concept it is read only when `tagged` lists the
    concepts a question may name."""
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
    form = _FORM_WORDS.search(prompt)
    if form and not _ASKS_FOR_A_PART.search(prompt):
        return ('the prompt says "%s": if this blank asks for the expression itself, an equal but '
                "unsimplified answer is accepted too; use multiple_choice or free_response to "
                "test the form" % form.group(0))
    return None


def _check_wording(shown, rubric, problems):
    if any(_CHART_FENCE.search(text) for text in shown):
        problems.append('contains an etta-chart block; text is never drawn, so put the figure in '
                        'the question\'s "chart" field (or keep charts for lessons)')
    # Accepted answers are not checked: a learner may type a British spelling and still be right.
    use = american.american_forms(shown + [rubric])
    if use:
        problems.append("is not in American English; use: %s" % "; ".join(use))


def _asked_precision(prompt):
    """The precision a prompt names, or None: (its words, digits, whether those are decimal places)."""
    found = _NEAREST.search(prompt)
    if found:
        place = found.group(1).lower()
        return "the nearest " + place, _NEAREST_PLACES[place], True
    found = _PRECISION.search(prompt)
    if not found:
        return None
    number, unit = found.group(1).lower(), found.group(2).lower()
    digits, decimal_places = _NUMBER_WORDS.get(number) or int(number), unit.startswith("decimal")
    if digits < 1 and not decimal_places:
        return None
    return " ".join(found.group(0).split()), digits, decimal_places


def _precision_warning(prompt, blanks, tolerance):
    """A warning when the tolerance is wider than half a unit in the last place the prompt asks for, else None."""
    asked = _asked_precision(prompt)
    if not asked:
        return None
    _words, places, decimal_places = asked
    values = [(blank, mathq.numeric_value(blank)) for blank in blanks]
    values = [(blank, value) for blank, value in values if value is not None and value != 0]
    if not values:
        return None
    blank, value = values[0]
    size = abs(value)
    if decimal_places:
        unit = 10.0 ** -places
    else:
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
    """A warning when the first numeric blank, rounded as the prompt asks, would be marked wrong (1.414 for a key of
    sqrt(2) without a tolerance), else None."""
    asked = _asked_precision(prompt)
    if not asked:
        return None
    words, places, decimal_places = asked
    values = [(blank, mathq.numeric_value(blank)) for blank in blanks]
    values = [(blank, value) for blank, value in values if value is not None and value != 0]
    if not values:
        return None
    blank, value = values[0]
    # The exact value where there is one: a float may have lost the digits asked for.
    fraction = mathq.exact_value(blank)
    exact = (decimal.Decimal(repr(value)) if fraction is None
             else decimal.Decimal(fraction.numerator) / fraction.denominator)
    last_place = -places if decimal_places else exact.adjusted() - places + 1
    try:
        # A half goes up, as a learner rounds it by hand.
        rounded = exact.quantize(decimal.Decimal(1).scaleb(last_place), rounding=decimal.ROUND_HALF_UP)
    except decimal.InvalidOperation:      # more digits than the context holds
        return None
    # "1400", not "1.4E+3".
    text = format(rounded, "f")
    if mathq.compare(text, blanks) == "correct":
        return None
    return ('the prompt asks for %s, but %s would be marked wrong for "%s": add "%s" to blanks'
            % (words, text, blank, text))


def _measured(phase_of, concept_id):
    if phase_of is None:
        return False
    return phase_of(concept_id) in MEASURED_PHASES


def _repair_tolerance(item, blanks, problems, warnings):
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
        warnings.append('"tolerance" is relative, so it allows nothing around an accepted answer of 0: '
                        "an answer that is not exactly 0 goes to you to judge")
    return float(value)


def _repair_chart(raw, problems, warnings):
    """A copy of the chart spec as written, or None when it has a fault or cannot be drawn."""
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
    if isinstance(value, bool) or not isinstance(value, int):
        value = 1
    return min(5, max(1, value))


def _is_transfer(item):
    flag = item["is_transfer"] if "is_transfer" in item else item.get("isTransfer")
    return flag is True


def _repair_options(raw_options, problems, warnings, newer=None):
    """The options that can be used. `newer`: see _repair_question."""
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
    # Compared as grading matches a typed answer: "mW" and "MW" are two options.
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
            # Only a warning: a question may ask which of two equal forms is simplified.
            warnings.append("option %s (%s) equals the correct option (%s) in value, so a learner who "
                            "picks it is marked wrong: change it, unless the question asks which form "
                            "is right" % (option["id"], text, right))
    for option in options:
        said = grading.bare_option_id(option["text"].replace("$", "")).lower()      # "$a$" and "(a)" too
        if said in ids and said != option["id"].lower():
            warnings.append('option text "%s" is also another option\'s id; a typed "%s" will be '
                            "read as the id" % (option["text"], said))
    return options


def _listed(names):
    """"a and b", "a, c and d"."""
    return names[0] if len(names) == 1 else "%s and %s" % (", ".join(names[:-1]), names[-1])


def _letter(position):
    return "abcdefghijklmnopqrstuvwxyz"[position] if position < 26 else "opt%d" % (position + 1)


def number_text(value):
    """A JSON number as text the checker reads. str() writes a very small or large one as "6.67e-11", which becomes
    "6.67*10^(-11)"."""
    mantissa, e_notation, exponent = str(value).partition("e")
    return "%s*10^(%d)" % (mantissa, int(exponent)) if e_notation else mantissa


def _answer_text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return number_text(value)
    return ""


def _repair_blanks(raw_blanks, problems, warnings):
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
    """The first two accepted answers that are different numbers, or None."""
    allowed = tolerance if tolerance is not None else SAME_ANSWER_TOLERANCE
    read = [(blank, mathq.numeric_value(blank)) for blank in blanks]
    read = [(blank, value) for blank, value in read if value is not None]
    for place, (first, value) in enumerate(read):
        for other, other_value in read[place + 1:]:
            if abs(value - other_value) > allowed * max(abs(value), abs(other_value)):
                return first, other
    return None


def _repair_common_wrong(raw, blanks, warnings, tolerance=None, newer=None):
    """The known wrong answers that can be used. `newer`: see _repair_question."""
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
    """The checks that need the whole quiz. Counts use `items`, every question as written, because `questions` holds
    only those without a problem. A quiz already recorded (not `fresh`) skips the warnings about too few transfer
    questions and a right option always in one place."""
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
    places = [place for q in questions if q["type"] == "multiple_choice"
              for place, option in enumerate(q["options"]) if option["isCorrect"]]
    if len(places) < SAME_PLACE_MIN or len(set(places)) != 1:
        return None
    return ("the right option is %s in all %d multiple-choice questions: vary its place, so that the "
            "pattern cannot be answered instead of the questions"
            % (_ordinal_place(places[0]), len(places)))


def _ordinal_place(place):
    words = ("first", "second", "third", "fourth", "fifth")
    return "the " + words[place] if place < len(words) else "number %d" % (place + 1)


def _check_probes(items, probes, problems):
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
    """Report a question asked twice. Letter case counts: it can be the whole difference (g and G)."""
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
