"""Mastery score for one concept, computed from its window of recent answers.

    mastery = 0.50 * accuracy + 0.25 * consistency + 0.25 * transfer

accuracy     share of the window answered correctly
consistency  how steady the results are (1 for all right or all wrong, 0 for a coin flip)
transfer     accuracy on the "transfer" questions (the idea used in a new setting)

A window entry is a small int: bit 0 = answered correctly, bit 1 = it was a
transfer question (0 wrong, 1 correct, 2 wrong transfer, 3 correct transfer).

Profile "exact" is the desktop app's formula (adaptive/mastery_calc.rs).
Profile "etta2" changes three things, each marked below.
"""

import math

from . import constants as C
from .errors import EttaError

CORRECT_BIT = 1
TRANSFER_BIT = 2

# Not tunables, just arithmetic: a right/wrong series with accuracy p has
# variance p * (1 - p), which is largest (0.25) at p = 0.5.
MAX_VARIANCE = 0.25
COIN_FLIP_ACCURACY = 0.5


def check_profile(profile):
    if profile not in C.PROFILES:
        raise EttaError(
            "E_BAD_PROFILE",
            "Unknown engine profile %r." % (profile,),
            "Use one of: %s." % ", ".join(C.PROFILES),
        )
    return profile


def entry(correct, transfer):
    """Encode one graded answer as a window entry."""
    return (CORRECT_BIT if correct else 0) | (TRANSFER_BIT if transfer else 0)


def push_window(window, correct, transfer):
    """A new window with this answer added at the end, trimmed to the newest WINDOW."""
    return (list(window) + [entry(correct, transfer)])[-C.WINDOW:]


def composite(window, profile=C.DEFAULT_PROFILE):
    """Mastery in 0..1 for a window of answers; an empty window is 0.0."""
    check_profile(profile)
    window = list(window)[-C.WINDOW:]
    n = len(window)
    if n == 0:
        return 0.0
    etta2 = profile == "etta2"

    accuracy = sum(1 for a in window if a & CORRECT_BIT) / n

    variance = accuracy * (1.0 - accuracy)
    consistency = 1.0 - (variance / MAX_VARIANCE)
    if etta2 and accuracy < COIN_FLIP_ACCURACY:
        # etta2 (1): "consistently wrong" earns nothing. In the app's formula a
        # learner at 0/10 scores higher than one at 1/10; this keeps mastery
        # from ever dropping when an answer turns from wrong to right.
        consistency = 0.0

    transfer_rows = [a for a in window if a & TRANSFER_BIT]
    # etta2 (2): one transfer answer is too little to swing a quarter of the
    # score, so the transfer term waits for MIN_TRANSFER_ROWS of them.
    rows_needed = C.MIN_TRANSFER_ROWS if etta2 else 1
    if len(transfer_rows) >= rows_needed:
        transfer = sum(1 for a in transfer_rows if a & CORRECT_BIT) / len(transfer_rows)
    else:
        transfer = accuracy

    score = C.W_ACCURACY * accuracy + C.W_CONSISTENCY * consistency + C.W_TRANSFER * transfer
    score = _clamp01(score)
    if etta2 and n < C.MIN_EVIDENCE_ROWS:
        # etta2 (3): a handful of answers cannot clear the unlock gate.
        score = min(score, C.MIN_EVIDENCE_CAP)
    return score


def band(mastery):
    """Coarse level used to pitch explanations and question difficulty."""
    if mastery < C.BAND_LOW:
        return "low"
    if mastery <= C.BAND_MID:
        return "mid"
    return "high"


def effective_exact(mastery, days, ease):
    """Mastery after `days` of forgetting; a higher ease forgets more slowly.

    `days` of None, zero or less means no decay. (Named for the app's
    effective_mastery; etta2 uses the same curve but counts days overdue.)
    """
    if days is None or days <= 0:
        return _clamp01(mastery)
    factor = math.exp(-float(days) / (C.DECAY_TAU_DAYS * max(ease, 1.0)))
    return _clamp01(mastery * factor)


def _clamp01(x):
    return max(0.0, min(1.0, x))
