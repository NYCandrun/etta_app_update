"""Mastery score for one concept, computed from its window of recent answers.

A window entry is a small int: bit 0 = answered correctly, bit 1 = it was a
transfer question (0 wrong, 1 correct, 2 wrong transfer, 3 correct transfer).
Only the newest WINDOW answers count.

Profile "etta2" (the default):

    mastery = 0.75 * accuracy + 0.25 * transfer

accuracy  share of the window answered correctly
transfer  accuracy on the "transfer" questions (the idea used in a new
          setting); while the window holds fewer than MIN_TRANSFER_ROWS of
          them it is taken to be the plain accuracy
While the window holds fewer than MIN_EVIDENCE_ROWS answers the score is capped
just under the gate, and the result is rounded to MASTERY_DECIMALS places so
that a comparison with GATE never turns on a floating-point crumb.

Profile "exact" is the desktop app's formula (adaptive/mastery_calc.rs):

    mastery = 0.50 * accuracy + 0.25 * consistency + 0.25 * transfer

where consistency = 1 - 4p(1-p). That term is a function of accuracy alone
(it scores 8/10 at 0.36 and 0/10 at 1.0), which is why etta2 drops it.
"""

import math

from . import constants as C
from .errors import EttaError

CORRECT_BIT = 1
TRANSFER_BIT = 2

# Not a tunable, just arithmetic: a right/wrong series with accuracy p has
# variance p * (1 - p), which is largest (0.25) at p = 0.5.
MAX_VARIANCE = 0.25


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
    accuracy = sum(1 for a in window if a & CORRECT_BIT) / n
    transfer_rows = [a for a in window if a & TRANSFER_BIT]

    if profile == "exact":
        consistency = 1.0 - (accuracy * (1.0 - accuracy) / MAX_VARIANCE)
        transfer = _accuracy(transfer_rows) if transfer_rows else accuracy
        score = C.W_ACCURACY * accuracy + C.W_CONSISTENCY * consistency + C.W_TRANSFER * transfer
        return _clamp01(score)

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
    """True when a mastery value clears GATE once rounded (etta2's comparison rule)."""
    return round_mastery(value) >= C.GATE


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


def _accuracy(rows):
    return sum(1 for a in rows if a & CORRECT_BIT) / len(rows)


def _clamp01(x):
    return max(0.0, min(1.0, x))
