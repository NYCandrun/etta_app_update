"""Mastery score for one concept, computed from its window of recent answers.

A window entry is a small int: bit 0 = answered correctly, bit 1 = it was a
transfer question (0 wrong, 1 correct, 2 wrong transfer, 3 correct transfer).
Only the newest WINDOW answers count.

    mastery = 0.75 * accuracy + 0.25 * transfer

accuracy  share of the window answered correctly
transfer  accuracy on the "transfer" questions (the idea used in a new
          setting); while the window holds fewer than MIN_TRANSFER_ROWS of
          them it is taken to be the plain accuracy
While the window holds fewer than MIN_EVIDENCE_ROWS answers the score is capped
just under the gate, and the result is rounded to MASTERY_DECIMALS places so
that a comparison with GATE never turns on a floating-point crumb.

(The desktop apps also scored "consistency" as 1 - 4p(1-p). That term is a
function of accuracy alone - it scored 8/10 at 0.36 and 0/10 at 1.0 - so the
engine leaves it out.)

The helpers at the end say how mastery is shown (`shown`, `percent_shown`) and
what perfect answers could still do for a concept not complete yet
(`retry_transfer_needed`, `outlook`), so the tutor never has to guess.
"""

import math

from . import constants as C

CORRECT_BIT = 1
TRANSFER_BIT = 2
PERCENT = 100               # a mastery of 1.0 is shown as 100%
SHOWN_DECIMALS = 2          # mastery shown as a decimal keeps this many places
PERFECT_QUIZZES_MAX = 5     # outlook counts perfect reviews up to this many, then gives up
REVIEW_TRANSFER = 1         # a review asks one question in a new setting (the brief's plan)
PRACTICE_TRANSFER = 1       # a retry that cannot complete the concept asks one in a new setting


def entry(correct, transfer):
    """Encode one graded answer as a window entry."""
    return (CORRECT_BIT if correct else 0) | (TRANSFER_BIT if transfer else 0)


def push_window(window, correct, transfer):
    """A new window with this answer added at the end, trimmed to the newest WINDOW."""
    return (list(window) + [entry(correct, transfer)])[-C.WINDOW:]


def composite(window):
    """Mastery in 0..1 for a window of answers; an empty window is 0.0."""
    window = list(window)[-C.WINDOW:]
    n = len(window)
    if n == 0:
        return 0.0
    accuracy = sum(1 for a in window if a & CORRECT_BIT) / n
    transfer_rows = [a for a in window if a & TRANSFER_BIT]

    # One transfer answer is too little to swing a quarter of the score.
    if len(transfer_rows) >= C.MIN_TRANSFER_ROWS:
        transfer = _accuracy(transfer_rows)
    else:
        transfer = accuracy
    score = _clamp01(C.W_ACCURACY_ETTA2 * accuracy + C.W_TRANSFER_ETTA2 * transfer)
    if n < C.MIN_EVIDENCE_ROWS:
        # A handful of answers cannot clear the unlock gate.
        score = min(score, C.MIN_EVIDENCE_CAP)
    return round_mastery(score)


def round_mastery(value):
    """Mastery rounded to MASTERY_DECIMALS places, half away from zero (never Python's round)."""
    scale = 10 ** C.MASTERY_DECIMALS
    return math.floor(float(value) * scale + 0.5) / scale


def at_gate(value):
    """True when a mastery value clears GATE once rounded (the engine's comparison rule)."""
    return round_mastery(value) >= C.GATE


def band(mastery):
    """Coarse level used to pitch explanations and question difficulty."""
    if mastery < C.BAND_LOW:
        return "low"
    if mastery <= C.BAND_MID:
        return "mid"
    return "high"


def decayed(mastery, days, ease):
    """Mastery after `days` of forgetting; a higher ease forgets more slowly.

    `days` of None, zero or less means no decay. The engine counts the days a
    review is overdue (see session.py), not the days since the last quiz.
    """
    if days is None or days <= 0:
        return _clamp01(mastery)
    factor = math.exp(-float(days) / (C.DECAY_TAU_DAYS * max(ease, 1.0)))
    return _clamp01(mastery * factor)


def shown(value, completed):
    """Mastery for display: two decimal places, rounded half up, but never at or above
    the gate while the concept is not completed (0.7996 shows as 0.79, not 0.80), so a
    shown number never claims a completion the engine has not granted."""
    scale = 10 ** SHOWN_DECIMALS
    hundredths = _scaled(value, scale)
    if not completed and hundredths >= _scaled(C.GATE, scale):
        hundredths = _scaled(C.GATE, scale) - 1
    return hundredths / float(scale)


def percent_shown(value, completed):
    """Mastery as a whole percentage by the same rule as `shown`: rounded half up, and
    never the gate's percentage or more while the concept is not completed (0.7996 is 79)."""
    percent = _scaled(value, PERCENT)
    if not completed and percent >= _scaled(C.GATE, PERCENT):
        percent = _scaled(C.GATE, PERCENT) - 1
    return percent


def _scaled(value, scale):
    """`value` times `scale`, rounded half up to a whole number. The product is cleaned to
    MASTERY_DECIMALS places first (0.725 * 100 is 72.4999... in floating point)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        value = 0.0
    value = max(0.0, min(1.0, float(value)))
    return int(math.floor(round(value * scale, C.MASTERY_DECIMALS) + 0.5))


def retry_transfer_needed(window, n):
    """The fewest questions in a new setting, k from 0 to n, such that the window extended
    by n right answers, k of them transfer questions, reaches the gate. None when no k does.

    More transfer questions do not always help: while the window holds fewer than
    MIN_TRANSFER_ROWS of them the transfer term is the plain accuracy, so the count is
    searched from 0 upwards rather than assumed."""
    for k in range(0, n + 1):
        if at_gate(_after_right_answers(window, n, k)):
            return k
    return None


def outlook(window, completed, retry_n=C.QUIZ_KINDS["retry"][0], retry_max=C.QUIZ_KINDS["retry"][2],
            review_n=C.QUIZ_KINDS["review"][0]):
    """What perfect answers could still do for a concept not complete yet; None once it is.

    {"retry": {"n", "n_transfer", "best", "completes"},
     "review": {"n", "best", "completes_with"},
     "perfect_quizzes_needed"}

    retry   a retry of `retry_n` questions; when no mix of them can complete the concept,
            one of `retry_max` questions if that can. `n_transfer` is the fewest questions
            in a new setting that let n right answers complete it; when none can, the
            retry is practice of `retry_n` questions, PRACTICE_TRANSFER of them in a new
            setting. `best` is the mastery n right answers of that mix would give.
    review  a five-question review with one question in a new setting (the brief's plan):
            `best` is the mastery five right answers would give, and
            `completes_with` is "4 of 5 with the transfer question right" when that would
            reach the gate, else "5 of 5" when that would, else None.
    perfect_quizzes_needed  the fewest perfect five-question reviews (one transfer question
            each) that reach the gate, up to PERFECT_QUIZZES_MAX; None beyond that.

    Forgetting is left out: it lowers only a review that is overdue.
    """
    if completed:
        return None
    window = list(window or [])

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
    """Mastery after n right answers, k of them in a new setting."""
    return _after_answers(window, [(True, i < k) for i in range(n)])


def _after_answers(window, answers):
    grown = list(window)
    for correct, transfer in answers:
        grown = push_window(grown, correct, transfer)
    return composite(grown)


def _accuracy(rows):
    return sum(1 for a in rows if a & CORRECT_BIT) / len(rows)


def _clamp01(x):
    return max(0.0, min(1.0, x))
