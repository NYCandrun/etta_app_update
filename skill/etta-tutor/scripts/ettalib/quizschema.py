"""Validates a quiz the tutor has written, before the learner sees it.

Port of the desktop app's `ai/quiz_schema.rs` (repair what has an obvious fix,
reject the rest, never silently zero a question) plus authoring checks that
matter for mastery: question counts per quiz kind, at least one transfer
question, and answers the checker can actually compare.

`validate` returns the canonical questions (ids q1..qN, with the answer key).
`redact` is the only view of them that may be shown to the learner.
"""

import collections
import hashlib
import json
import re

from . import constants, mathq
from .errors import EttaError

QUESTION_TYPES = ("multiple_choice", "fill_in_blank", "free_response")
FREE_TEXT_ALIASES = ("short_answer", "open_ended", "essay")  # repaired to free_response
DEFAULT_RUBRIC = "Grade for correctness and completeness."
KINDS_NEEDING_TRANSFER = ("standard", "review", "testout")
USUAL_OPTION_COUNT = 4
_CHART_FENCE = re.compile(r"(```|~~~)\s*etta-chart", re.IGNORECASE)


def validate(raw, kind, expect_concepts=None):
    """Check and repair a quiz. Returns (canonical questions, warnings).

    `raw` is the parsed quiz file: a list of questions or {"questions": [...]}
    (JSON text is accepted too). Raises EttaError E_BAD_QUIZ listing every
    problem found, so the quiz can be fixed in one pass.
    """
    if kind not in constants.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", 'Unknown quiz kind "%s".' % kind,
                        "Use one of: %s." % ", ".join(constants.QUIZ_KINDS))
    problems, warnings, questions = [], [], []
    items = _question_list(raw, problems)
    if items is not None:
        for number, item in enumerate(items, start=1):
            qid = "q%d" % number
            question, found, noticed = _repair_question(item, qid, kind)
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
    """Learner-safe view: id, type, prompt and option id/text. Nothing from the key."""
    safe = []
    for question in questions:
        item = {"id": question["id"], "type": question["type"], "prompt": question["prompt"]}
        if question.get("options") is not None:
            item["options"] = [{"id": option["id"], "text": option["text"]}
                               for option in question["options"]]
        safe.append(item)
    return safe


def content_hash(questions):
    """Fingerprint of a quiz's prompts, used to refuse serving the same quiz
    twice. Question order, letter case and spacing do not change it."""
    prompts = sorted(" ".join(str(q.get("prompt", "")).split()).lower() for q in questions)
    return hashlib.sha256("\n".join(prompts).encode("utf-8")).hexdigest()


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

def _repair_question(item, qid, kind):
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
    if qtype == "multiple_choice":
        question["options"] = _repair_options(item.get("options"), problems, warnings)
    elif qtype == "fill_in_blank":
        question["blanks"] = _repair_blanks(item.get("blanks"), problems, warnings)
        common_wrong = _repair_common_wrong(item.get("common_wrong"), question["blanks"], warnings)
        if common_wrong:
            question["common_wrong"] = common_wrong
    elif qtype == "free_response":
        rubric = item.get("rubric")
        has_rubric = isinstance(rubric, str) and rubric.strip()
        question["rubric"] = rubric.strip() if has_rubric else DEFAULT_RUBRIC
    question["explanation"] = explanation
    question["difficulty"] = _difficulty(item.get("difficulty"))
    question["is_transfer"] = _is_transfer(item)

    shown = [prompt, explanation] + [o["text"] for o in question.get("options") or []]
    if any(_CHART_FENCE.search(text) for text in shown):
        problems.append("contains an etta-chart block; charts belong in lessons and "
                        "explanations, not in quiz questions")

    if kind == "placement":
        concept_id = item.get("concept_id")
        if isinstance(concept_id, str) and concept_id.strip():
            question["concept_id"] = concept_id.strip()
        else:
            problems.append("placement question missing concept_id")
    return question, problems, warnings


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


def _repair_common_wrong(raw, blanks, warnings):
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
        elif blanks and mathq.compare(answer, blanks) == "correct":
            warnings.append('ignored common_wrong answer "%s": it equals an accepted answer' % answer)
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

    if kind in KINDS_NEEDING_TRANSFER:
        if not any(isinstance(item, dict) and _is_transfer(item) for item in items):
            problems.append('mastery needs transfer evidence: mark at least one question that '
                            'applies the idea in a new setting with "is_transfer": true')

    if kind == "standard" and len(set(q["type"] for q in questions)) == 1:
        warnings.append("every question is %s; mix at least two question types"
                        % questions[0]["type"])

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
