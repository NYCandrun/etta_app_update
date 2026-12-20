"""Validates a quiz the tutor has written, before the learner sees it.

Port of the desktop app's `ai/quiz_schema.rs` (repair what has an obvious fix,
reject the rest, never silently zero a question) plus authoring checks that
matter for mastery: question counts per quiz kind, at least one transfer
question, answers the checker can actually compare, figures that can be drawn,
and, on sheets that cover several concepts, questions that match the plan.

`validate` returns the canonical questions (ids q1..qN, with the answer key).
`redact` is the only view of them that may be shown to the learner.
"""

import collections
import copy
import hashlib
import json
import re

from . import chart, constants, mathq
from .errors import EttaError

QUESTION_TYPES = ("multiple_choice", "fill_in_blank", "free_response")
FREE_TEXT_ALIASES = ("short_answer", "open_ended", "essay")  # repaired to free_response
DEFAULT_RUBRIC = "Grade for correctness and completeness."
KINDS_NEEDING_TRANSFER = ("standard", "review", "testout")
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
PUBLIC_KEYS = ("id", "type", "prompt", "options", "figure")
_CHART_FENCE = re.compile(r"(```|~~~)\s*etta-chart", re.IGNORECASE)
# A fill-in is compared by VALUE, so "sqrt(50)" is accepted for 5*sqrt(2) and 45000
# for 4.5*10^4. A prompt that asks for a form is testing the form: warn.
_FORM_WORDS = re.compile(r"\b(simplif\w*|simplest|lowest terms|reduce|rationali[sz]\w*|"
                         r"scientific notation|standard form|exact form|expand|factori[sz]\w*|"
                         r"in the form)\b", re.IGNORECASE)


def validate(raw, kind, expect_concepts=None, phase_of=None):
    """Check and repair a quiz. Returns (canonical questions, warnings).

    `raw` is the parsed quiz file: a list of questions or {"questions": [...]}
    (JSON text is accepted too). Raises EttaError E_BAD_QUIZ listing every
    problem found, so the quiz can be fixed in one pass.

    `expect_concepts`: for placement, the probe ids (one question each); for a
    mixed or milestone sheet, the planned concept ids. `phase_of(concept_id)`
    gives the curriculum phase a question belongs to (concept_id is None on a
    quiz about one concept); it is only used for authoring warnings.
    """
    if kind not in constants.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", 'Unknown quiz kind "%s".' % kind,
                        "Use one of: %s." % ", ".join(constants.QUIZ_KINDS))
    problems, warnings, questions = [], [], []
    items = _question_list(raw, problems)
    if items is not None:
        for number, item in enumerate(items, start=1):
            qid = "q%d" % number
            question, found, noticed = _repair_question(item, qid, kind, phase_of)
            problems.extend("%s: %s" % (qid, text) for text in found)
            warnings.extend("%s: %s" % (qid, text) for text in noticed)
            if not found:
                questions.append(question)
        _check_whole_quiz(items, questions, kind, expect_concepts, problems, warnings)
    if problems:
        lines = ["The quiz has %d problem(s):" % len(problems)]
        lines.extend("- " + text for text in problems)
        raise EttaError("E_BAD_QUIZ", "\n".join(lines),
                        "Rewrite the quiz file fixing these and call quiz new again")
    return questions, warnings


def redact(questions):
    """Learner-safe view: id, type, prompt, option id/text, and the drawn figure
    ({"path", "table"}) once `quiz new` has added one. Nothing from the key."""
    safe = []
    for question in questions:
        item = {"id": question["id"], "type": question["type"], "prompt": question["prompt"]}
        if question.get("options") is not None:
            item["options"] = [{"id": option["id"], "text": option["text"]}
                               for option in question["options"]]
        if isinstance(question.get("figure"), dict):
            item["figure"] = {key: question["figure"][key] for key in ("path", "table")
                              if key in question["figure"]}
        safe.append(item)
    return safe


def content_hash(questions):
    """Fingerprint of a quiz's prompts, used to refuse serving the same quiz
    twice. Question order, letter case and spacing do not change it. A question
    with a figure is fingerprinted with its chart too, so "What is the slope of
    the line shown?" over a new line is a new question."""
    prompts = sorted(_hashed_text(q) for q in questions)
    return hashlib.sha256("\n".join(prompts).encode("utf-8")).hexdigest()


def question_fingerprints(questions):
    """One fingerprint per question, in order: its prompt (case and spacing ignored) with
    what it offers or accepts (option texts, blanks, chart). A prompt reused with new
    options or a new figure is a new question; the same question in another order or
    with its options shuffled is not."""
    out = []
    for question in questions:
        parts = [_hashed_text(question)]
        options = question.get("options") or []
        parts.append("|".join(sorted(" ".join(str(o.get("text", "")).split()).lower()
                                     for o in options if isinstance(o, dict))))
        parts.append("|".join(sorted(" ".join(str(b).split()).lower() for b in question.get("blanks") or [])))
        out.append(hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest())
    return out


def _hashed_text(question):
    text = " ".join(str(question.get("prompt", "")).split()).lower()
    if question.get("chart") is not None:
        text += " " + json.dumps(question["chart"], sort_keys=True, separators=(",", ":"))
    return text


# --- reading the file ----------------------------------------------------------

def _question_list(raw, problems):
    if isinstance(raw, str):
        try:
            raw = json.loads(_without_code_fence(raw))
        except ValueError as err:
            problems.append("quiz output is not valid JSON: %s" % err)
            return None
    if isinstance(raw, dict):
        raw = raw.get("questions")
    if not isinstance(raw, list):
        problems.append("quiz output must be a JSON array")
        return None
    return raw


def _without_code_fence(text):
    text = text.strip()
    for fence in ("```json", "```"):
        while text.startswith(fence):
            text = text[len(fence):]
    while text.endswith("```"):
        text = text[:-3]
    return text.strip()


# --- one question --------------------------------------------------------------

def _repair_question(item, qid, kind, phase_of=None):
    """Returns (canonical question, problems, warnings) for one question."""
    problems, warnings = [], []
    if not isinstance(item, dict):
        return None, ["not a JSON object"], warnings

    qtype = item.get("type")
    if not isinstance(qtype, str):
        problems.append("missing string type")
    elif qtype in FREE_TEXT_ALIASES:
        qtype = "free_response"
    elif qtype not in QUESTION_TYPES:
        # Never guessed and never auto-zeroed: the author must fix it.
        problems.append('unsupported question type "%s"' % qtype)

    prompt = item.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        problems.append("missing string prompt")
        prompt = ""
    explanation = item.get("explanation")
    if not isinstance(explanation, str):
        explanation = ""

    question = {"id": qid, "type": qtype, "prompt": prompt.strip()}
    if kind in KINDS_WITH_CONCEPTS:
        concept_id = item.get("concept_id")
        if isinstance(concept_id, str) and concept_id.strip():
            question["concept_id"] = concept_id.strip()
        else:
            problems.append("%s question missing concept_id" % kind)

    if qtype == "multiple_choice":
        question["options"] = _repair_options(item.get("options"), problems, warnings)
    elif qtype == "fill_in_blank":
        question["blanks"] = _repair_blanks(item.get("blanks"), problems, warnings)
        tolerance = _repair_tolerance(item, question["blanks"], problems, warnings)
        if tolerance is not None:
            question["tolerance"] = tolerance
        elif _measured(phase_of, question.get("concept_id")):
            numbers = [blank for blank in question["blanks"] if mathq.numeric_value(blank) is not None]
            if numbers:
                warnings.append('blank "%s" is a measured quantity with no "tolerance": an answer '
                                'rounded differently will be marked wrong; add "tolerance": 0.01 '
                                "(1%%) or list the accepted forms" % numbers[0])
        form = _FORM_WORDS.search(question["prompt"])
        if form:
            warnings.append('the prompt asks for a form ("%s"), but a fill-in is compared by value, so the '
                            "unsimplified or unconverted answer is marked correct too; use "
                            "multiple_choice or free_response for a question about the form" % form.group(0))
        common_wrong = _repair_common_wrong(item.get("common_wrong"), question["blanks"],
                                            warnings, question.get("tolerance"))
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

    shown = [prompt, explanation] + [o["text"] for o in question.get("options") or []]
    if any(_CHART_FENCE.search(text) for text in shown):
        problems.append('contains an etta-chart block; text is never drawn, so put the figure in '
                        'the question\'s "chart" field (or keep charts for lessons)')
    if item.get("chart") is not None:
        figure = _repair_chart(item["chart"], problems, warnings)
        if figure is not None:
            question["chart"] = figure
    return question, problems, warnings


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
    if not any(mathq.numeric_value(blank) is not None for blank in blanks):
        warnings.append('"tolerance" only applies to numeric answers, and no accepted answer here '
                        "is a number")
    return float(value)


def _repair_chart(raw, problems, warnings):
    """The question's figure spec, checked as strictly as `quiz new` will draw it.

    Kept as written (a copy): `quiz new` draws it into charts/<quiz_id>-<qid>.svg.
    """
    spec, found, noticed = chart.check(raw)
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
    """Accepts is_transfer and isTransfer; only a real JSON true counts."""
    flag = item["is_transfer"] if "is_transfer" in item else item.get("isTransfer")
    return flag is True


def _repair_options(raw_options, problems, warnings):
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
        if not isinstance(option_id, str) or not option_id.strip():
            option_id = _letter(position)
        flag = raw["isCorrect"] if "isCorrect" in raw else raw.get("is_correct")
        option = {"id": option_id.strip(), "text": text.strip(), "isCorrect": flag is True}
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
    texts = [option["text"].lower() for option in options]
    if len(set(texts)) != len(texts):
        warnings.append("two options have the same text")
    for option in options:
        if any(option["text"].lower() == other for other in ids if other != option["id"].lower()):
            warnings.append('option text "%s" is also another option\'s id; a typed "%s" will be '
                            "read as the id" % (option["text"], option["text"]))
    return options


def _letter(position):
    return "abcdefghijklmnopqrstuvwxyz"[position] if position < 26 else "opt%d" % (position + 1)


def _answer_text(value):
    """An accepted answer as text. A bare JSON number is repaired to its text."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _repair_blanks(raw_blanks, problems, warnings):
    if not isinstance(raw_blanks, list):
        problems.append("fill_in_blank missing blanks array")
        return []
    blanks = [text for text in (_answer_text(value) for value in raw_blanks) if text]
    if not blanks:
        problems.append("fill_in_blank has no acceptable answers")
    for blank in blanks:
        symbols = any(not (ch.isalnum() or ch == " ") for ch in blank)
        if symbols and mathq.numeric_value(blank) is None:
            warnings.append('blank "%s": the checker will compare this as text; consider '
                            "free_response or add equivalent forms" % blank)
    return blanks


def _repair_common_wrong(raw, blanks, warnings, tolerance=None):
    """Optional known wrong answers, each tagged with the misconception behind it."""
    kept = []
    if raw is None:
        return kept
    for entry in raw if isinstance(raw, list) else [raw]:
        entry = entry if isinstance(entry, dict) else {}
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

def _check_whole_quiz(items, questions, kind, expect_concepts, problems, warnings):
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

    if kind == "standard" and len(set(q["type"] for q in questions)) == 1:
        warnings.append("every question is %s; mix at least two question types"
                        % questions[0]["type"])

    if kind in PER_CONCEPT_TARGET and expect_concepts is not None:
        _check_plan(items, kind, expect_concepts, problems)

    if kind == "placement" and expect_concepts is not None:
        expected = collections.Counter(expect_concepts)
        named = [item.get("concept_id") for item in items if isinstance(item, dict)]
        got = collections.Counter(cid.strip() for cid in named if isinstance(cid, str) and cid.strip())
        if got != expected:
            detail = []
            if expected - got:
                detail.append("missing " + ", ".join(sorted((expected - got).elements())))
            if got - expected:
                detail.append("not expected " + ", ".join(sorted((got - expected).elements())))
            problems.append("placement needs one question per probe concept: " + "; ".join(detail))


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
