"""SM-2 spaced-repetition scheduling: when a concept comes back for review.

Each concept carries an ease (how durable it is for this learner, 1.3..3.5)
and an interval in days (1..180). One update is made per recorded quiz: the
quiz is graded by its fraction correct, run through the SM-2 table the
desktop apps used (`apply`), and then the chat-tutor rules documented in
`update_etta2` are applied.

That is the update after every quiz but one. A concept's share of a milestone sheet has
a rule of its own, `update_milestone`; `quizflow._schedule_update` chooses between the
two and has no rule of its own. The first review date of a placed concept is set where
it is placed (`placement.mark`).

This module works out the schedule fields of a concept's row after a quiz: ease,
interval, due, streak, attempts, last_attempt and last_correct. It never touches mastery
or the window of answers (the mastery module's), reads no file and writes nothing: every
function is a calculation, and `update_etta2` returns the fields for the quiz flow to write.

What a reviewer should hold this module to:
  - `update_etta2` applies its rules in the order its docstring lists them; the order
    is the behavior (the same-day guard must stay last);
  - a concept left under the gate comes back the next day;
  - a second quiz on one day never lengthens the interval or raises the ease, and a
    pass then leaves a streak of one or more as it is;
  - a pass before the due date that leaves the concept held never brings the next review
    sooner than it already was, unless the learner said it felt hard, took the lesson again
    since the last quiz, or had never been quizzed on the concept;
  - a quiz that is not a pass never moves the next review later than it already was;
  - intervals are whole days, rounded half up as the desktop apps rounded them (`grow`);
    for a row whose stored values are in range, the interval stays within INTERVAL_MIN
    and INTERVAL_MAX and the ease within EASE_MIN and EASE_MAX.

Reading order: `grow` and `apply` (the table), `share_passed` and `is_pass` (the one
statement of what a pass is, which the quiz flow asks too), then `update_etta2`
with the three decisions it names (`_passed`, `_streak_after`, `_quality`), the two
readings of the review date (`_held_interval`, `_early`) and `_retaught`.
"""

import math

from . import clock
from . import constants as C
from . import mastery as mastery_calc

QUALITIES = ("failed", "hard", "good", "easy")


def grow(interval, ease):
    """The next interval after a successful review: from 1 day to 6, then times the ease."""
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


def share_passed(n_correct, n_total):
    """Did the learner pass one concept's share of a mixed sheet?

    A share is small (2 to 4 questions), so PASS_FRACTION alone would demand
    perfection where a five-question review allows one slip. On a share of
    MIXED_SHARE_MIN_QUESTIONS or more, MIXED_SHARE_SLIPS wrong answer still
    passes; a smaller share must be all right.
    """
    if n_total <= 0:
        return False
    if n_total >= C.MIXED_SHARE_MIN_QUESTIONS:
        return n_total - n_correct <= C.MIXED_SHARE_SLIPS
    return n_correct == n_total


def is_pass(n_correct, n_total, share=False):
    """Is this many answers right, out of the `n_total` that count, a pass? PASS_FRACTION of
    them or more; for one concept's share of a mixed sheet (`share`), by share_passed.
    Never with no answer counted. The schedule (update_etta2) and the quiz flow's account
    of a quiz's outcome both ask here."""
    if n_total <= 0:
        return False
    if share:
        return share_passed(n_correct, n_total)
    return n_correct / n_total >= C.PASS_FRACTION


def update_etta2(row, n_correct, n_total, felt, today, mastery_after, share=False):
    """One schedule update for a recorded quiz.

    `felt` is the learner's own report ("hard", "ok" or None). `mastery_after`
    is the concept's mastery including this quiz; `row` is the concept as it
    stood before the quiz. `share` marks one concept's share of a mixed sheet,
    judged by `share_passed` (a slip that still passes is "good", never "easy").
    Returns (fields to write onto the concept row, quality).

    Growth starts from the days actually held: the stored interval, or the part
    of it that has passed when the review comes before its due date. A review
    taken early (a re-teach the learner asked for) therefore grows from the
    time it was really held, not from a wait that never happened, and the
    expert rule's push applies only to a review taken on or after its due date. A second
    pass on the same day does not add to the streak, so cramming cannot earn
    an "easy" later.

    Rules, in order: the quality from the fraction right (and `felt`); the
    app's SM-2 table, or half the interval for a near miss (before the due date, no
    more than the days it had left, so a miss never moves the review later); a pass
    before the due date keeps at least the days it had left (the comment there names
    the exceptions); back tomorrow while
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
    same_day = row.get("last_attempt") == today_text

    fraction = n_correct / n_total
    passed, slipped_share = _passed(n_correct, n_total, share)
    new_streak = _streak_after(row.get("streak", 0), passed, same_day)
    quality = _quality(fraction, passed, felt, slipped_share, new_streak)

    base = _held_interval(row, old_interval, today)
    early = _early(row, today)
    if quality == "hard" and not passed:
        # A near miss: do not start over, but come back in half the time.
        ease, interval = _ease_down(old_ease), max(C.INTERVAL_MIN, base // 2)
        if early:
            # Taken late in the interval, half the days held is more than the days left: a
            # miss is no reason to see the concept later than was already planned.
            interval = min(interval, clock.days_between(today_text, row.get("due")))
    else:
        ease, interval = apply(quality, old_ease, base)

    if (early and not same_day and passed and felt != "hard"
            and row.get("attempts", 0) >= 1 and not _retaught(row, today)):
        # A pass before the due date is extra practice. It is weak evidence, so it grows only
        # from the days held, but it is no sign of forgetting, so the next review never comes
        # sooner than it already was: the interval is at least the days left to the old date.
        # Three cases keep the shorter interval. The learner said the quiz felt hard, or took
        # the lesson again since the last quiz: both say the concept had faded. Or this is a
        # placed concept's first quiz: its date was an estimate at placement, not a wait a
        # quiz had earned.
        days_left = clock.days_between(today_text, row.get("due"))
        interval = max(interval, min(C.INTERVAL_MAX, days_left))

    if not mastery_calc.at_gate(mastery_after):
        # Not yet held, so it returns tomorrow for a short review.
        interval = C.INTERVAL_MIN

    if (passed and felt != "hard" and row.get("attempts", 0) >= 1 and not early
            and mastery_calc.round_mastery(mastery_after) >= C.EXPERT_MASTERY):
        # The older app's expert rule, made honest: a concept this solid is not
        # skipped, but its next review is pushed out at least this far.
        interval = min(C.INTERVAL_MAX, max(interval, C.EXPERT_MIN_INTERVAL_DAYS))

    if same_day:
        # A second quiz on the same day is cramming, not spaced recall: it may
        # shorten the schedule but never push the next review further out.
        interval = min(interval, old_interval)
        ease = min(ease, old_ease)

    return _fields(row, ease, interval, new_streak, today, passed), quality


def update_milestone(row, all_right, today, mastery_after):
    """The schedule of a concept after its share of a milestone sheet: (fields, quality).
    The milestone rule nudges the schedule in proportion and never pushes a review out.

    All right: ease up by MILESTONE_EASE_UP (capped), the due date unchanged.
    Anything wrong (one wrong answer in two is weak evidence, so this is a slip, not a
    reset): ease down by MILESTONE_EASE_DOWN (floored), and the interval multiplied by
    MILESTONE_SLIP_INTERVAL_FACTOR (halved, never below INTERVAL_MIN). The review comes
    that many days after the milestone, or sooner if it was already due sooner, and
    never before tomorrow, since the milestone has just asked about it.
    Attempts and streak are left alone; the dates record the sitting.

    One rule stands above these: the milestone's answers count toward mastery, and when
    they leave it under the gate (`mastery_after`) the concept is no longer held and
    whatever rests on it waits. As after every other quiz (update_etta2) it comes back
    tomorrow with an interval of INTERVAL_MIN, however long its interval was. This also
    covers the rare milestone answered all right that still lowers mastery, because
    older right answers left the window.
    """
    day = _iso(today)
    if all_right:
        fields, quality = {"ease": min(C.EASE_MAX, row["ease"] + C.MILESTONE_EASE_UP),
                           "last_attempt": day, "last_correct": day}, "held"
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
    """(passed, slipped): whether the quiz was a pass (is_pass), and whether it was a share of
    a mixed sheet that passed with a wrong answer (which may be "good" but never "easy")."""
    passed = is_pass(n_correct, n_total, share)
    return passed, bool(share) and passed and n_correct < n_total


def _streak_after(old_streak, passed, same_day):
    """The streak after this quiz: 0 after a miss; one more after a pass, unless the concept
    was already quizzed today, when it stays as it is (at least 1)."""
    if not passed:
        return 0
    if same_day:
        return max(1, old_streak)     # one sitting: the streak counts days of spaced recall
    return old_streak + 1


def _quality(fraction, passed, felt, slipped_share, new_streak):
    """The quality SM-2 is given for one quiz: "failed" (under FAIL_FRACTION), "hard" (any
    other miss, or a pass the learner said felt hard), "easy" (a clean pass at EASY_FRACTION
    or more with a streak of EASY_STREAK), else "good"."""
    if fraction < C.FAIL_FRACTION and not passed:
        return "failed"
    if not passed or felt == "hard":
        return "hard"
    if not slipped_share and new_streak >= C.EASY_STREAK and fraction >= C.EASY_FRACTION:
        return "easy"
    return "good"


def _held_interval(row, old_interval, today):
    """The interval to grow from: the stored one, or, when the review comes before its
    due date, the part of it that has actually passed (due - interval is when it began).
    A second quiz on the same day keeps the stored one (the same-day guard rules there)."""
    due = clock.parse_date(row.get("due"))
    if due is None or row.get("last_attempt") == _iso(today):
        return old_interval
    began = clock.add_days(due, -old_interval)
    passed = clock.days_between(began, today)
    return max(C.INTERVAL_MIN, min(old_interval, passed))


def _early(row, today):
    """True when the concept had a review date still ahead of `today`."""
    due = clock.parse_date(row.get("due"))
    return due is not None and clock.parse_date(_iso(today)) < due


def _retaught(row, today):
    """True when the learner finished the lesson again ("teach me X again") on a day after
    the concept's last quiz, and no later than `today`, the day of the quiz being graded.

    The upper end matters when a quiz is graded again on a later day (quiz amend puts the
    schedule back as it stood before the quiz but keeps the row's lesson dates): a lesson
    finished again since the quiz came after it and says nothing about that quiz. The row
    keeps one lesson date, so two rare cases stay imprecise: a lesson finished again on
    the day of the quiz but after it counts, and a lesson taken again both before the quiz
    and after it is forgotten when that quiz is corrected.
    """
    lesson_done = clock.parse_date(row.get("lesson_done"))
    last_attempt = clock.parse_date(row.get("last_attempt"))
    return (lesson_done is not None and last_attempt is not None
            and last_attempt < lesson_done <= clock.parse_date(_iso(today)))


def _ease_down(ease):
    """The ease after a miss or a hard quiz: EASE_DOWN lower, never under EASE_MIN."""
    return max(ease - C.EASE_DOWN, C.EASE_MIN)


def _iso(day):
    """The day as "YYYY-MM-DD", whether it came as a date or already as text."""
    return day if isinstance(day, str) else day.isoformat()


def _fields(row, ease, interval, new_streak, today, counts_as_correct):
    """The schedule fields to write onto the concept's row after a quiz. `last_correct` moves
    to today only when the quiz was a pass."""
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
