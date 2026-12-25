"""Mastery score for one concept, computed from its window of recent answers.

A window entry is a small int: 0 wrong, 1 correct, 2 wrong transfer, 3 correct transfer (a transfer
question uses the idea in a new setting). Only the newest WINDOW answers count.

    mastery = 0.75 * accuracy + 0.25 * accuracy on the transfer questions

The result is rounded to MASTERY_DECIMALS places, so that a comparison with GATE never turns on a
floating-point crumb.
"""

import math

from . import constants as C

CORRECT_BIT = 1
TRANSFER_BIT = 2
PERCENT = 100
SHOWN_DECIMALS = 2
PERFECT_QUIZZES_MAX = 5
REVIEW_TRANSFER = C.REVIEW_TRANSFER
PRACTICE_TRANSFER = C.PRACTICE_TRANSFER


def entry(correct, transfer):
    return (CORRECT_BIT if correct else 0) | (TRANSFER_BIT if transfer else 0)


def push_window(window, correct, transfer):
    return (list(window) + [entry(correct, transfer)])[-C.WINDOW:]


def composite(window):
    window = list(window)[-C.WINDOW:]
    n = len(window)
    if n == 0:
        return 0.0
    accuracy = sum(1 for a in window if a & CORRECT_BIT) / n
    transfer_rows = [a for a in window if a & TRANSFER_BIT]

    # One transfer answer is too little to swing a quarter of the score.
    if len(transfer_rows) >= C.MIN_TRANSFER_ROWS:
        transfer = share_right(transfer_rows)
    else:
        transfer = accuracy
    score = _clamp01(C.W_ACCURACY_ETTA2 * accuracy + C.W_TRANSFER_ETTA2 * transfer)
    if n < C.MIN_EVIDENCE_ROWS:
        # A handful of answers cannot clear the unlock gate.
        score = min(score, C.MIN_EVIDENCE_CAP)
    return round_mastery(score)


def round_mastery(value):
    """Rounded half up; Python's round() would take a half to the even neighbor."""
    scale = 10 ** C.MASTERY_DECIMALS
    return math.floor(float(value) * scale + 0.5) / scale


def at_gate(value):
    """The engine's comparison with GATE: the value is always rounded first."""
    return round_mastery(value) >= C.GATE


def band(mastery):
    """Coarse level used to pitch explanations and question difficulty."""
    if mastery < C.BAND_LOW:
        return "low"
    if mastery <= C.BAND_MID:
        return "mid"
    return "high"


def decayed(mastery, days, ease):
    """Mastery after forgetting. `days` counts the days a review is overdue, not the days since the last
    quiz."""
    if days is None or days <= 0:
        return _clamp01(mastery)
    factor = math.exp(-float(days) / (C.DECAY_TAU_DAYS * max(ease, 1.0)))
    return _clamp01(mastery * factor)


def shown(value, completed):
    """Mastery for display, rounded half up, but never at or above the gate while the concept is not
    completed (0.7996 shows as 0.79), so a shown number never claims a completion the engine has not
    granted."""
    scale = 10 ** SHOWN_DECIMALS
    hundredths = _scaled(value, scale)
    if not completed and hundredths >= _scaled(C.GATE, scale):
        hundredths = _scaled(C.GATE, scale) - 1
    return hundredths / float(scale)


def percent_shown(value, completed):
    """Mastery as a whole percentage, by the same rule as `shown`."""
    percent = _scaled(value, PERCENT)
    if not completed and percent >= _scaled(C.GATE, PERCENT):
        percent = _scaled(C.GATE, PERCENT) - 1
    return percent


def _scaled(value, scale):
    """Rounded half up. The product is cleaned to MASTERY_DECIMALS places first (0.725 * 100 is 72.4999...
    in floating point)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        value = 0.0
    value = max(0.0, min(1.0, float(value)))
    return int(math.floor(round(value * scale, C.MASTERY_DECIMALS) + 0.5))


def retry_transfer_needed(window, n, one_pass=False):
    """The fewest transfer questions among n right answers that bring the window to the gate, or None when
    no number does. Searched from 0 upward, because more of them do not always help: under
    MIN_TRANSFER_ROWS the transfer term is the plain accuracy. With `one_pass` any passed quiz completes the
    concept (session.one_pass_completes): one of them at most, where they are what falls short."""
    for k in range(0, n + 1):
        if at_gate(_after_right_answers(window, n, k)):
            return min(k, PRACTICE_TRANSFER) if one_pass else k
    return 0 if one_pass else None


def outlook(window, completed, retry_n=C.QUIZ_KINDS["retry"][0], retry_max=C.QUIZ_KINDS["retry"][2],
            review_n=C.QUIZ_KINDS["review"][0], one_pass=False):
    """What perfect answers could still do for a concept not complete yet; None once it is. Forgetting is
    left out: it lowers only a review that is overdue.

    The retry has `retry_n` questions, or `retry_max` when only that can complete the concept; when
    neither can, it is practice. "n_transfer" of its questions are transfer questions. "best" is the
    mastery that all right answers would give, "completes_with" the lowest score that reaches the gate (4
    or 5 of 5), and "perfect_quizzes_needed" the fewest perfect reviews that do, None beyond
    PERFECT_QUIZZES_MAX. With `one_pass` any passed quiz completes the concept."""
    if completed:
        return None
    window = list(window or [])
    if one_pass:
        k = retry_transfer_needed(window, retry_n, True)
        return {"retry": {"n": retry_n, "n_transfer": k, "completes": True,
                          "best": max(C.GATE, _after_right_answers(window, retry_n, k))},
                "review": {"n": review_n, "completes_with": "%d of %d" % (review_n - 1, review_n),
                           "best": max(C.GATE, _after_right_answers(window, review_n, REVIEW_TRANSFER))},
                "perfect_quizzes_needed": 1}

    n, k = retry_n, retry_transfer_needed(window, retry_n)
    if k is None and retry_max > retry_n:
        wider = retry_transfer_needed(window, retry_max)
        if wider is not None:
            n, k = retry_max, wider
    if k is None:
        k_used = min(PRACTICE_TRANSFER, n)
    else:
        k_used = k
    retry = {"n": n, "n_transfer": k_used, "best": _after_right_answers(window, n, k_used),
             "completes": k is not None}

    transfer = min(REVIEW_TRANSFER, review_n)
    review_best = _after_right_answers(window, review_n, transfer)
    if at_gate(_after_answers(window, [(True, True)] * transfer
                              + [(True, False)] * (review_n - transfer - 1) + [(False, False)])):
        completes_with = "%d of %d with the transfer question right" % (review_n - 1, review_n)
    elif at_gate(_after_right_answers(window, review_n, transfer)):
        completes_with = "%d of %d" % (review_n, review_n)
    else:
        completes_with = None

    needed, grown = None, list(window)
    for count in range(1, PERFECT_QUIZZES_MAX + 1):
        for i in range(review_n):
            grown = push_window(grown, True, i < transfer)
        if at_gate(composite(grown)):
            needed = count
            break
    return {"retry": retry,
            "review": {"n": review_n, "best": review_best, "completes_with": completes_with},
            "perfect_quizzes_needed": needed}


def _after_right_answers(window, n, k):
    """Mastery after n right answers, k of them to transfer questions."""
    return _after_answers(window, [(True, i < k) for i in range(n)])


def _after_answers(window, answers):
    grown = list(window)
    for correct, transfer in answers:
        grown = push_window(grown, correct, transfer)
    return composite(grown)


def share_right(rows):
    return sum(1 for a in rows if a & CORRECT_BIT) / len(rows)


def _clamp01(x):
    return max(0.0, min(1.0, x))
