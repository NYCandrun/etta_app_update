"""SM-2 spaced-repetition scheduling: when a concept comes back for review.

Each concept carries an ease (how durable it is for this learner, 1.3..3.5)
and an interval in days (1..180). One update is made per recorded quiz: the
quiz is graded by its fraction correct, run through the SM-2 table the
desktop apps used (`apply`), and then the chat-tutor rules documented in
`update_etta2` are applied.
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


def update_etta2(row, n_correct, n_total, felt, today, mastery_after):
    """One schedule update for a recorded quiz.

    `felt` is the learner's own report ("hard", "ok" or None). `mastery_after`
    is the concept's mastery including this quiz; `row` is the concept as it
    stood before the quiz. Returns (fields to write onto the concept row, quality).

    Rules, in order: the quality from the fraction right (and `felt`); the
    app's SM-2 table, or half the interval for a near miss; back tomorrow while
    mastery is under the gate; the expert rule (a passed quiz on a concept
    quizzed before, leaving mastery at EXPERT_MASTERY or more, waits at least
    EXPERT_MIN_INTERVAL_DAYS - unless the learner said it felt hard, which is
    a reason to see it again sooner, not later); and last the same-day guard, so a second quiz on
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

    if (passed and felt != "hard" and row.get("attempts", 0) >= 1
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
