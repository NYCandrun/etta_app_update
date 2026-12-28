"""SM-2 spaced-repetition scheduling: when a concept comes back for review.

Ease is how well this learner keeps a concept: the factor its interval grows by. Intervals are in days. Nothing here
changes a row: the quiz flow stores the fields returned.
"""

import math

from . import clock
from . import constants as C
from . import mastery as mastery_calc


def grow(interval, ease):
    if interval <= 1:
        days = C.FIRST_GROWTH_DAYS
    else:
        # Half up: Python's round() would take 2.5 to 2.
        days = int(math.floor(interval * ease + 0.5))
    return max(C.INTERVAL_MIN, min(C.INTERVAL_MAX, days))


def apply(quality, ease, interval):
    """(new ease, new interval) for one review."""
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


def share_passed(n_correct, n_total):
    """Whether one concept's share of a mixed quiz is a pass. PASS_FRACTION would allow no slip in so few questions."""
    if n_total <= 0:
        return False
    if n_total >= C.MIXED_SHARE_MIN_QUESTIONS:
        return n_total - n_correct <= C.MIXED_SHARE_SLIPS
    return n_correct == n_total


def is_pass(n_correct, n_total, share=False):
    if n_total <= 0:
        return False
    if share:
        return share_passed(n_correct, n_total)
    return n_correct / n_total >= C.PASS_FRACTION


def update_etta2(row, n_correct, n_total, felt, today, mastery_after, share=False):
    """One schedule update for a recorded quiz: (fields to write onto the concept row, quality).

    `row` is the concept before the quiz, `mastery_after` its mastery including this quiz, and `felt` the
    learner's own report ("hard", "ok" or None). `share` marks one concept's share of a mixed quiz."""
    if n_total <= 0:
        raise ValueError("a quiz needs at least one question")
    old_ease = row.get("ease", C.EASE_DEFAULT)
    old_interval = row.get("interval", 1)
    today_text = _iso(today)
    same_day = row.get("last_attempt") == today_text

    fraction = n_correct / n_total
    passed, slipped_share = _passed(n_correct, n_total, share)
    new_streak = _streak_after(row.get("streak", 0), passed, same_day)
    quality = _quality(fraction, passed, felt, slipped_share, new_streak)

    base = _held_interval(row, old_interval, today)
    early = _early(row, today)
    if quality == "hard" and not passed:
        ease, interval = _ease_down(old_ease), max(C.INTERVAL_MIN, base // 2)
        if early:
            # A miss never moves the review later than already planned.
            interval = min(interval, clock.days_between(today_text, row.get("due")))
    else:
        ease, interval = apply(quality, old_ease, base)

    if (early and not same_day and passed and felt != "hard"
            and row.get("attempts", 0) >= 1 and not _retaught(row, today)):
        # A pass before the due date never brings the next review sooner, unless the concept had faded (the
        # quiz felt hard, or the lesson was taken again) or was only placed (its date was an estimate).
        days_left = clock.days_between(today_text, row.get("due"))
        interval = max(interval, min(C.INTERVAL_MAX, days_left))

    if not mastery_calc.at_gate(mastery_after):
        interval = C.INTERVAL_MIN

    if (passed and felt != "hard" and row.get("attempts", 0) >= 1 and not early
            and mastery_calc.round_mastery(mastery_after) >= C.EXPERT_MASTERY):
        interval = min(C.INTERVAL_MAX, max(interval, C.EXPERT_MIN_INTERVAL_DAYS))

    if same_day:
        # Must stay last: a second quiz on one day may shorten the interval but never lengthen it.
        interval = min(interval, old_interval)
        ease = min(ease, old_ease)

    return _fields(row, ease, interval, new_streak, today, passed), quality


def update_milestone(row, all_right, today, mastery_after):
    """(fields, quality) for one concept after its questions in a milestone review. A wrong answer never moves
    the coming review later. A review already due moves to tomorrow, whatever the answers, since the milestone
    has just asked about the concept."""
    day = _iso(today)
    if all_right:
        fields, quality = {"ease": min(C.EASE_MAX, row["ease"] + C.MILESTONE_EASE_UP),
                           "last_attempt": day, "last_correct": day}, "held"
        if not _early(row, today):
            fields["due"] = _iso(clock.add_days(today, C.INTERVAL_MIN))
    else:
        held = row.get("interval") or C.INTERVAL_MIN
        interval = max(C.INTERVAL_MIN, int(held * C.MILESTONE_SLIP_INTERVAL_FACTOR))
        due = clock.add_days(today, interval)
        was_due = clock.parse_date(row.get("due"))
        if was_due is not None and was_due < due:
            due = max(was_due, clock.add_days(today, C.INTERVAL_MIN))
        fields, quality = {"ease": max(C.EASE_MIN, row["ease"] - C.MILESTONE_EASE_DOWN),
                           "interval": interval, "due": _iso(due), "last_attempt": day}, "slipped"
    if not mastery_calc.at_gate(mastery_after):
        fields.update(interval=C.INTERVAL_MIN, due=_iso(clock.add_days(today, C.INTERVAL_MIN)))
    return fields, quality


def _passed(n_correct, n_total, share):
    """(passed, slipped). Slipped: a share of a mixed quiz that passed with a wrong answer. It is never "easy"."""
    passed = is_pass(n_correct, n_total, share)
    return passed, bool(share) and passed and n_correct < n_total


def _streak_after(old_streak, passed, same_day):
    if not passed:
        return 0
    if same_day:
        return max(1, old_streak)     # the streak counts days, not quizzes
    return old_streak + 1


def _quality(fraction, passed, felt, slipped_share, new_streak):
    if fraction < C.FAIL_FRACTION and not passed:
        return "failed"
    if not passed or felt == "hard":
        return "hard"
    if not slipped_share and new_streak >= C.EASY_STREAK and fraction >= C.EASY_FRACTION:
        return "easy"
    return "good"


def _held_interval(row, old_interval, today):
    """The interval to grow from: before the due date, only the part of it that has passed."""
    due = clock.parse_date(row.get("due"))
    if due is None or row.get("last_attempt") == _iso(today):
        return old_interval
    began = clock.add_days(due, -old_interval)
    passed = clock.days_between(began, today)
    return max(C.INTERVAL_MIN, min(old_interval, passed))


def _early(row, today):
    due = clock.parse_date(row.get("due"))
    return due is not None and clock.parse_date(_iso(today)) < due


def _retaught(row, today):
    """Whether the lesson was finished again after the last quiz. `today` is the day of the quiz being graded:
    `quiz amend` may grade it again later, and a lesson finished since then does not count."""
    lesson_done = clock.parse_date(row.get("lesson_done"))
    last_attempt = clock.parse_date(row.get("last_attempt"))
    return (lesson_done is not None and last_attempt is not None
            and last_attempt < lesson_done <= clock.parse_date(_iso(today)))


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
