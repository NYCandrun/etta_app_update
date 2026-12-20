"""SM-2 spaced-repetition scheduling: when a concept comes back for review.

Each concept carries an ease (how durable it is for this learner, 1.3..3.5)
and an interval in days (1..180). One update is made per recorded quiz.

Profile "exact" ports the desktop app (adaptive/sm2.rs and the single update
in commands_m3.rs): only a perfect quiz counts as correct and answer latency
can mark it "hard". Profile "etta2" grades the quiz by its fraction correct
and adds the chat-tutor rules documented in `update_etta2`.
"""

import math

from . import clock
from . import constants as C
from . import mastery as mastery_calc

QUALITIES = ("failed", "hard", "good", "easy")


def grow(interval, ease):
    """The next interval after a successful review: 1 -> 6 days, then x ease."""
    if interval <= 1:
        days = C.FIRST_GROWTH_DAYS
    else:
        # Rust's round() is half-away-from-zero; Python's round() is not.
        days = int(math.floor(interval * ease + 0.5))
    return max(C.INTERVAL_MIN, min(C.INTERVAL_MAX, days))


def apply(quality, ease, interval):
    """The app's SM-2 table: (new ease, new interval) for one review."""
    if quality == "failed":
        return _ease_down(ease), C.INTERVAL_MIN
    if quality == "hard":
        new_ease = _ease_down(ease)
    elif quality == "good":
        new_ease = ease
    elif quality == "easy":
        new_ease = min(ease + C.EASE_UP, C.EASE_MAX)
    else:
        raise ValueError("unknown quality %r" % (quality,))
    return new_ease, grow(interval, new_ease)


def latency_threshold_ms(tier):
    """exact only: a correct answer slower than this is "hard" (20 s at tier 1, +10 s per tier)."""
    tier = max(1, min(5, int(tier)))
    return C.LATENCY_BASE_MS + (tier - 1) * C.LATENCY_PER_TIER_MS


def classify_exact(all_correct, new_streak, max_latency_ms, threshold_ms):
    """exact only: quiz outcome -> quality, in the app's order of checks."""
    if not all_correct:
        return "failed"
    if new_streak >= C.EASY_STREAK:
        return "easy"
    if max_latency_ms is not None and max_latency_ms > threshold_ms:
        return "hard"
    return "good"


def update_exact(row, answers_correct, max_latency_ms, tier, today):
    """One schedule update for a recorded quiz, as the desktop app does it.

    Returns (fields to write onto the concept row, quality).
    """
    all_correct = all(answers_correct)
    new_streak = row.get("streak", 0) + 1 if all_correct else 0
    quality = classify_exact(all_correct, new_streak, max_latency_ms, latency_threshold_ms(tier))
    ease, interval = apply(quality, row.get("ease", C.EASE_DEFAULT), row.get("interval", 1))
    return _fields(row, ease, interval, new_streak, today, all_correct), quality


def update_etta2(row, n_correct, n_total, felt, today, mastery_after):
    """One schedule update for a recorded quiz under the etta2 profile.

    `felt` is the learner's own report ("hard", "ok" or None). `mastery_after`
    is the concept's mastery including this quiz; `row` is the concept as it
    stood before the quiz. Returns (fields to write onto the concept row, quality).

    Rules, in order: the quality from the fraction right (and `felt`); the
    app's SM-2 table, or half the interval for a near miss; back tomorrow while
    mastery is under the gate; the expert rule (a passed quiz on a concept
    quizzed before, leaving mastery at EXPERT_MASTERY or more, waits at least
    EXPERT_MIN_INTERVAL_DAYS); and last the same-day guard, so a second quiz on
    one day never pushes the next review further out.
    """
    if n_total <= 0:
        raise ValueError("a quiz needs at least one question")
    old_ease = row.get("ease", C.EASE_DEFAULT)
    old_interval = row.get("interval", 1)
    today_text = _iso(today)

    fraction = n_correct / n_total
    passed = fraction >= C.PASS_FRACTION
    new_streak = row.get("streak", 0) + 1 if passed else 0

    if fraction < C.FAIL_FRACTION:
        quality = "failed"
    elif not passed or felt == "hard":
        quality = "hard"
    elif new_streak >= C.EASY_STREAK and fraction >= C.EASY_FRACTION:
        quality = "easy"
    else:
        quality = "good"

    if quality == "hard" and not passed:
        # A near miss: do not start over, but come back in half the time.
        ease, interval = _ease_down(old_ease), max(C.INTERVAL_MIN, old_interval // 2)
    else:
        ease, interval = apply(quality, old_ease, old_interval)

    if not mastery_calc.at_gate(mastery_after):
        # Not yet held, so it returns tomorrow for a short review.
        interval = C.INTERVAL_MIN

    if (passed and row.get("attempts", 0) >= 1
            and mastery_calc.round_mastery(mastery_after) >= C.EXPERT_MASTERY):
        # The older app's expert rule, made honest: a concept this solid is not
        # skipped, but its next review is pushed out at least this far.
        interval = min(C.INTERVAL_MAX, max(interval, C.EXPERT_MIN_INTERVAL_DAYS))

    if row.get("last_attempt") == today_text:
        # A second quiz on the same day is cramming, not spaced recall: it may
        # shorten the schedule but never push the next review further out.
        interval = min(interval, old_interval)
        ease = min(ease, old_ease)

    return _fields(row, ease, interval, new_streak, today, passed), quality


def _ease_down(ease):
    return max(ease - C.EASE_DOWN, C.EASE_MIN)


def _iso(day):
    return day if isinstance(day, str) else day.isoformat()


def _fields(row, ease, interval, new_streak, today, counts_as_correct):
    today_text = _iso(today)
    return {
        "ease": ease,
        "interval": interval,
        "due": clock.add_days(today, interval).isoformat(),
        "streak": new_streak,
        "attempts": row.get("attempts", 0) + 1,
        "last_attempt": today_text,
        "last_correct": today_text if counts_as_correct else row.get("last_correct"),
    }
