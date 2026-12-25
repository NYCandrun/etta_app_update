"""gamify.py: XP (with the day book and review bonuses), levels, the day streak
(gamification.rs tests carried over), the weekly rhythm, module/domain completion
bonuses and badges."""

import copy
import json
import os
import unittest
from datetime import date, timedelta

from test_flows_core_support import HomeCase, NOW, TODAY, days_from_today, quizzed, real, seeded

from ettalib import constants as C
from ettalib import gamify, store


def blank_state(**settings):
    return store.new_state(settings, {}, NOW)


class StreakRustTests(unittest.TestCase):
    """The streak tests of src-tauri/src/gamification.rs, same names and dates."""

    def test_streak_advances_then_holds_same_day(self):
        state = blank_state()
        gamify.touch_streak(state, "2026-06-10")
        self.assertEqual(state["streak"]["current"], 1)
        gamify.touch_streak(state, "2026-06-11")
        self.assertEqual(state["streak"]["current"], 2)
        gamify.touch_streak(state, "2026-06-11")   # same day again: no change
        self.assertEqual(state["streak"]["current"], 2)
        self.assertEqual(state["streak"]["longest"], 2)

    def test_clock_rollback_does_not_reset_streak_or_rewind_date(self):
        state = blank_state()
        gamify.touch_streak(state, "2026-06-10")
        gamify.touch_streak(state, "2026-06-11")
        self.assertEqual(state["streak"]["current"], 2)

        gamify.touch_streak(state, "2026-06-09")   # the clock rolls back two days
        self.assertEqual(state["streak"]["current"], 2, "rollback must not reset")
        self.assertEqual(state["streak"]["last_active"], "2026-06-11",
                         "rollback must not rewind last_active")

        gamify.touch_streak(state, "2026-06-12")   # the clock recovers
        self.assertEqual(state["streak"]["current"], 3)

    def test_streak_resets_after_large_gap(self):
        state = blank_state()
        gamify.touch_streak(state, "2026-06-01")
        gamify.touch_streak(state, "2026-06-10")
        self.assertEqual(state["streak"]["current"], 1)
        self.assertEqual(state["streak"]["longest"], 1)

    def test_xp_total_is_sum_of_events(self):
        state = blank_state()
        gamify.award(state, 10, "lesson:alg_001", TODAY)
        gamify.award(state, 20, "quiz:alg_001", TODAY)
        self.assertEqual(state["xp"]["total"], 30)

    def test_already_awarded_guards_one_shot(self):
        state = blank_state()
        self.assertEqual(store.row(state, "alg_001")["awards"], "")
        self.assertIsNotNone(gamify.award_once_concept(state, "alg_001", "l", 10, "lesson:alg_001", TODAY))
        self.assertIn("l", store.row(state, "alg_001")["awards"])
        self.assertIsNone(gamify.award_once_concept(state, "alg_001", "l", 10, "lesson:alg_001", TODAY))
        self.assertEqual(state["xp"]["total"], 10)


class StreakTests(unittest.TestCase):
    def test_first_ever_day_starts_at_one(self):
        state = blank_state()
        gamify.touch_streak(state, date(2026, 12, 21))
        self.assertEqual(state["streak"], {"current": 1, "longest": 1, "last_active": "2026-12-21",
                                           "previous_active": None})

    def test_one_missed_day_resets_because_there_are_no_freezes(self):
        state = blank_state()
        gamify.touch_streak(state, "2026-06-10")
        gamify.touch_streak(state, "2026-06-11")
        gamify.touch_streak(state, "2026-06-13")   # gap of 2
        self.assertEqual(state["streak"]["current"], 1)
        self.assertEqual(state["streak"]["longest"], 2, "the best run is remembered")

    def test_the_study_day_before_the_last_is_kept(self):
        state = blank_state()
        gamify.touch_streak(state, "2026-12-10")
        gamify.touch_streak(state, "2026-12-10")      # the same day again moves nothing
        self.assertIsNone(state["streak"]["previous_active"])
        gamify.touch_streak(state, "2026-12-21")
        self.assertEqual((state["streak"]["last_active"], state["streak"]["previous_active"]),
                         ("2026-12-21", "2026-12-10"))   # so a greeting can say eleven days away

    def test_month_and_year_boundaries_count_as_one_day(self):
        state = blank_state()
        for day in ("2026-12-30", "2026-12-31", "2027-01-01"):
            gamify.touch_streak(state, day)
        self.assertEqual(state["streak"]["current"], 3)

    def test_unreadable_last_date_restarts_at_one(self):
        state = blank_state()
        state["streak"] = {"current": 7, "longest": 9, "last_active": "not a date"}
        gamify.touch_streak(state, "2026-12-21")
        self.assertEqual(state["streak"], {"current": 1, "longest": 9, "last_active": "2026-12-21",
                                           "previous_active": None})

    def test_current_streak_shows_zero_once_a_day_was_missed(self):
        state = blank_state()
        state["streak"] = {"current": 5, "longest": 5, "last_active": "2026-12-19"}
        self.assertEqual(gamify.current_streak(state, "2026-12-19"), 5)
        self.assertEqual(gamify.current_streak(state, "2026-12-20"), 5, "today is still open")
        self.assertEqual(gamify.current_streak(state, "2026-12-21"), 0, "a whole day was missed")
        self.assertEqual(state["streak"]["current"], 5, "reading never changes the stored streak")
        self.assertEqual(gamify.current_streak(blank_state(), "2026-12-21"), 0)


class AwardTests(unittest.TestCase):
    def test_award_returns_amount_and_reason(self):
        state = blank_state()
        self.assertEqual(gamify.award(state, 20, "quiz:alg_001", TODAY), {"amount": 20, "reason": "quiz:alg_001"})

    def test_nothing_to_award_returns_none(self):
        state = blank_state()
        self.assertIsNone(gamify.award(state, 0, "x", TODAY))
        self.assertIsNone(gamify.award(state, -5, "x", TODAY))
        self.assertEqual(state["xp"]["total"], 0)

    def test_each_flag_is_independent_and_stored_in_fixed_order(self):
        state = blank_state()
        self.assertEqual(gamify.award_once_concept(state, "alg_001", "m", C.MASTERED_XP, "mastered:alg_001", TODAY),
                         {"amount": C.MASTERED_XP, "reason": "mastered:alg_001"})
        gamify.award_once_concept(state, "alg_001", "l", C.LESSON_XP, "lesson:alg_001", TODAY)
        gamify.award_once_concept(state, "alg_001", "q", C.QUIZ_XP, "quiz:alg_001", TODAY)
        self.assertEqual(state["concepts"]["alg_001"], {"awards": "lqm"})
        self.assertEqual(state["xp"]["total"], C.MASTERED_XP + C.LESSON_XP + C.QUIZ_XP)
        for flag in "lqm":
            self.assertIsNone(gamify.award_once_concept(state, "alg_001", flag, 99, "again", TODAY))
        self.assertEqual(state["xp"]["total"], C.MASTERED_XP + C.LESSON_XP + C.QUIZ_XP)

    def test_flags_are_per_concept(self):
        state = blank_state()
        gamify.award_once_concept(state, "alg_001", "l", 10, "lesson:alg_001", TODAY)
        self.assertIsNotNone(gamify.award_once_concept(state, "alg_002", "l", 10, "lesson:alg_002", TODAY))
        self.assertEqual(state["xp"]["total"], 20)

    def test_unknown_flag_is_a_programming_error(self):
        state = blank_state()
        for flag in ("x", "", "lq"):
            with self.assertRaises(ValueError):
                gamify.award_once_concept(state, "alg_001", flag, 10, "x", TODAY)
        self.assertEqual(state["xp"]["total"], 0)

    def test_the_rest_of_the_row_is_kept(self):
        state = blank_state()
        quizzed(state, "alg_001", mastery=0.9)
        before = store.row(state, "alg_001")
        gamify.award_once_concept(state, "alg_001", "q", 20, "quiz:alg_001", TODAY)
        after = store.row(state, "alg_001")
        self.assertEqual(after.pop("awards"), "q")
        before.pop("awards")
        self.assertEqual(after, before)


class LevelTests(unittest.TestCase):
    def test_level_boundaries(self):
        step = C.LEVEL_STEP
        cases = [
            (0, 1, 0), (1, 1, 1), (step - 1, 1, step - 1),
            (step, 2, 0), (3 * step - 1, 2, 2 * step - 1),      # level 2 costs 2 * step
            (3 * step, 3, 0), (6 * step - 1, 3, 3 * step - 1),  # level 3 costs 3 * step
            (6 * step, 4, 0),
        ]
        for xp, number, into in cases:
            with self.subTest(xp=xp):
                got = gamify.level(xp)
                self.assertEqual((got["level"], got["xp_into_level"]), (number, into))
                self.assertEqual(got["xp_for_next"], number * step)
                self.assertEqual(got["title"], C.LEVEL_TITLES[number - 1])

    def test_first_and_last_titles(self):
        self.assertEqual(gamify.level(0)["title"], "Curious Novice")
        top = len(C.LEVEL_TITLES)
        xp_for_top = C.LEVEL_STEP * sum(range(1, top))       # reach the last titled level
        self.assertEqual(gamify.level(xp_for_top - 1)["level"], top - 1)
        got = gamify.level(xp_for_top)
        self.assertEqual((got["level"], got["title"]), (top, "Etta Virtuoso"))

    def test_levels_past_the_last_title_keep_counting_with_the_same_title(self):
        top = len(C.LEVEL_TITLES)
        xp = C.LEVEL_STEP * sum(range(1, top + 1))           # one level past the last title
        got = gamify.level(xp)
        self.assertEqual((got["level"], got["title"], got["xp_into_level"]),
                         (top + 1, C.LEVEL_TITLES[-1], 0))
        self.assertEqual(gamify.level(10 ** 7)["title"], C.LEVEL_TITLES[-1])

    def test_levels_never_go_down_as_xp_grows(self):
        last = 0
        for xp in range(0, 30 * C.LEVEL_STEP, 37):
            got = gamify.level(xp)
            self.assertGreaterEqual(got["level"], last)
            self.assertTrue(0 <= got["xp_into_level"] < got["xp_for_next"])
            last = got["level"]

    def test_missing_or_negative_xp_is_level_one(self):
        for xp in (None, -50):
            self.assertEqual(gamify.level(xp)["level"], 1)
            self.assertEqual(gamify.level(xp)["xp_into_level"], 0)


class WeekSummaryTests(unittest.TestCase):
    """2026-12-21 is a Monday; the week before runs Mon 14th to Sun 20th."""

    def state_with_days(self, days, days_per_week=3, seconds=600):
        state = blank_state(days_per_week=days_per_week)
        state["activity"]["seconds"] = {day: seconds for day in days}
        return state

    def test_empty_history(self):
        got = gamify.week_summary(blank_state(), TODAY)
        self.assertEqual(got, {"active_days_this_week": 0, "days_per_week": C.DAYS_PER_WEEK_DEFAULT,
                               "minutes_this_week": 0, "week_streak": 0})

    def test_sunday_belongs_to_the_week_that_started_on_monday(self):
        state = self.state_with_days(["2026-12-14", "2026-12-17", "2026-12-20"])
        sunday = gamify.week_summary(state, "2026-12-20")
        self.assertEqual(sunday["active_days_this_week"], 3)
        self.assertEqual(sunday["minutes_this_week"], 30)
        self.assertEqual(sunday["week_streak"], 1, "this week already meets the plan")

        monday = gamify.week_summary(state, "2026-12-21")
        self.assertEqual(monday["active_days_this_week"], 0, "a new week starts on Monday")
        self.assertEqual(monday["minutes_this_week"], 0)
        self.assertEqual(monday["week_streak"], 1, "last week still counts")

    def test_week_streak_counts_back_until_a_week_misses_the_plan(self):
        days = ["2026-12-21", "2026-12-22",                              # this week: 2 so far
                "2026-12-14", "2026-12-16", "2026-12-20",                # last week: 3
                "2026-12-07", "2026-12-08", "2026-12-10", "2026-12-13",  # the week before: 4
                "2026-12-01", "2026-12-05",                              # then only 2: the run stops
                "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"]  # older good week is not counted
        state = self.state_with_days(days)
        got = gamify.week_summary(state, "2026-12-23")
        self.assertEqual(got["active_days_this_week"], 2)
        self.assertEqual(got["week_streak"], 2)

        state["activity"]["seconds"]["2026-12-23"] = 900                # third active day this week
        got = gamify.week_summary(state, "2026-12-23")
        self.assertEqual(got["active_days_this_week"], 3)
        self.assertEqual(got["week_streak"], 3, "the current week joins the run once it is met")
        self.assertEqual(got["minutes_this_week"], 10 + 10 + 15)

    def test_a_missed_last_week_breaks_the_run_even_if_this_week_is_met(self):
        state = self.state_with_days(["2026-12-21", "2026-12-22", "2026-12-23",
                                      "2026-12-07", "2026-12-08", "2026-12-09"])
        self.assertEqual(gamify.week_summary(state, "2026-12-23")["week_streak"], 1)

    def test_week_across_the_new_year(self):
        # Mon 2026-12-28 .. Sun 2027-01-03 is one week.
        state = self.state_with_days(["2026-12-28", "2026-12-31", "2027-01-02"])
        got = gamify.week_summary(state, date(2027, 1, 3))
        self.assertEqual((got["active_days_this_week"], got["week_streak"]), (3, 1))
        self.assertEqual(gamify.week_summary(state, date(2027, 1, 4))["active_days_this_week"], 0)

    def test_a_day_with_no_study_time_is_not_active(self):
        state = self.state_with_days(["2026-12-21"])
        state["activity"]["seconds"]["2026-12-22"] = 0
        self.assertEqual(gamify.week_summary(state, "2026-12-23")["active_days_this_week"], 1)

    def test_days_per_week_comes_from_settings(self):
        state = self.state_with_days(["2026-12-21"], days_per_week=1)
        got = gamify.week_summary(state, "2026-12-21")
        self.assertEqual((got["days_per_week"], got["week_streak"]), (1, 1))

    def test_minutes_are_the_sum_of_the_daily_estimates(self):
        state = blank_state()
        state["activity"]["seconds"] = {"2026-12-21": 89, "2026-12-22": 91, "2026-12-20": 6000}
        got = gamify.week_summary(state, "2026-12-22")
        self.assertEqual(got["minutes_this_week"],
                         store.minutes_on(state, "2026-12-21") + store.minutes_on(state, "2026-12-22"))
        self.assertEqual(got["minutes_this_week"], 1 + 2)

    def test_a_long_unbroken_history_ends_where_the_data_ends(self):
        days = [(TODAY - timedelta(days=n)).isoformat() for n in range(C.ACTIVITY_DAYS_KEPT)]
        state = self.state_with_days(days, days_per_week=7)
        got = gamify.week_summary(state, date(2026, 12, 27))     # the Sunday ending this week
        self.assertEqual(got["active_days_this_week"], 1)
        self.assertGreaterEqual(got["week_streak"], 55)
        self.assertLessEqual(got["week_streak"], C.ACTIVITY_DAYS_KEPT // 7 + 1)

    def test_a_learner_of_four_days_a_week_is_counted_for_every_week_kept(self):
        # It used to stop at 59 weeks, whatever the days a week.
        weeks = C.ACTIVITY_DAYS_KEPT // 4
        days = [(date(2026, 12, 21) - timedelta(days=7 * week - n)).isoformat()
                for week in range(1, weeks + 1) for n in (0, 1, 3, 5)]
        got = gamify.week_summary(self.state_with_days(days, days_per_week=4), date(2026, 12, 21))
        self.assertEqual(got["week_streak"], weeks)


class DayBookTests(unittest.TestCase):
    def test_award_books_xp_on_its_day(self):
        state = blank_state()
        gamify.award(state, 10, "lesson:alg_001", "2026-12-20")
        gamify.award(state, 20, "quiz:alg_001", date(2026, 12, 21))
        gamify.award(state, 5, "review:alg_002", "2026-12-21")
        self.assertEqual(state["xp"]["by_day"], {"2026-12-20": 10, "2026-12-21": 25})
        self.assertEqual(state["xp"]["total"], 35)
        self.assertEqual(gamify.xp_on(state, TODAY), 25)
        self.assertEqual(gamify.xp_on(state, "2026-12-19"), 0)

    def test_nothing_awarded_books_nothing(self):
        state = blank_state()
        gamify.award(state, 0, "x", TODAY)
        self.assertNotIn("by_day", state["xp"])

    def test_only_the_newest_days_are_kept(self):
        state = blank_state()
        first = TODAY - timedelta(days=C.XP_DAYS_KEPT + 5)
        for n in range(C.XP_DAYS_KEPT + 6):
            gamify.award(state, 1, "x", first + timedelta(days=n))
        kept = sorted(state["xp"]["by_day"])
        self.assertEqual(len(kept), C.XP_DAYS_KEPT)
        self.assertEqual(kept[-1], TODAY.isoformat())
        self.assertEqual(kept[0], (TODAY - timedelta(days=C.XP_DAYS_KEPT - 1)).isoformat())
        self.assertEqual(state["xp"]["total"], C.XP_DAYS_KEPT + 6, "the total keeps everything")

    def test_an_older_day_is_booked_without_dropping_newer_ones(self):
        state = blank_state()
        gamify.award(state, 7, "x", TODAY)
        gamify.award(state, 3, "x", TODAY - timedelta(days=2))   # e.g. an amend of an older quiz
        self.assertEqual(state["xp"]["by_day"], {days_from_today(-2): 3, TODAY.isoformat(): 7})

    def test_damaged_book_is_replaced_not_trusted(self):
        state = blank_state()
        state["xp"]["by_day"] = ["not", "a", "dict"]
        gamify.award(state, 4, "x", TODAY)
        self.assertEqual(state["xp"]["by_day"], {TODAY.isoformat(): 4})
        state["xp"]["by_day"]["junk"] = 9
        gamify.award(state, 1, "x", TODAY)
        self.assertEqual(state["xp"]["by_day"], {TODAY.isoformat(): 5})

    def test_without_a_day_the_learners_clock_is_used(self):
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-21T23:30:00Z"     # already the 22nd at UTC+2
        try:
            state = blank_state(utc_offset_minutes=120)
            gamify.award(state, 6, "x")
        finally:
            if previous is None:
                os.environ.pop("ETTA_NOW", None)
            else:
                os.environ["ETTA_NOW"] = previous
        self.assertEqual(state["xp"]["by_day"], {"2026-12-22": 6})

    def test_seven_day_average_leaves_today_out(self):
        state = blank_state()
        for n in range(1, 8):
            gamify.award(state, 10 * n, "x", TODAY - timedelta(days=n))   # 10 .. 70 over the last week
        gamify.award(state, 500, "x", TODAY - timedelta(days=8))           # outside the week
        gamify.award(state, 999, "x", TODAY)                               # today: not in the average
        self.assertEqual(gamify.xp_average(state, TODAY), 40)
        state = blank_state()
        gamify.award(state, 10, "x", TODAY - timedelta(days=1))
        self.assertEqual(gamify.xp_average(state, TODAY), 1, "10 / 7 rounds to 1")
        gamify.award(state, 1, "x", TODAY - timedelta(days=2))
        self.assertEqual(gamify.xp_average(state, TODAY), 2, "11 / 7 = 1.57 rounds up")
        self.assertEqual(gamify.xp_average(blank_state(), TODAY), 0)


class ReviewXpTests(unittest.TestCase):
    def before(self, held_for, attempts=2, interval=6):
        return {"attempts": attempts, "interval": interval,
                "last_attempt": days_from_today(-held_for) if held_for is not None else None}

    def test_plain_review_and_the_two_bonuses(self):
        cases = [(0, C.REVIEW_XP), (6, C.REVIEW_XP), (7, C.REVIEW_XP + C.REVIEW_BONUS_7_XP),
                 (29, C.REVIEW_XP + C.REVIEW_BONUS_7_XP), (30, C.REVIEW_XP + C.REVIEW_BONUS_30_XP),
                 (200, C.REVIEW_XP + C.REVIEW_BONUS_30_XP)]
        for held_for, amount in cases:
            with self.subTest(held_for=held_for):
                state = blank_state()
                got = gamify.award_review(state, "alg_001", self.before(held_for), True, TODAY)
                self.assertEqual(got, {"amount": amount, "reason": "review:alg_001"})
                self.assertEqual(state["xp"]["by_day"], {TODAY.isoformat(): amount})

    def test_a_review_not_passed_earns_nothing_and_leaves_the_day_open(self):
        state = blank_state()
        self.assertIsNone(gamify.award_review(state, "alg_001", self.before(40), False, TODAY))
        self.assertEqual(state["xp"]["total"], 0)
        self.assertNotIn("alg_001", state["concepts"])
        self.assertIsNotNone(gamify.award_review(state, "alg_001", self.before(40), True, TODAY))

    def test_once_per_concept_per_day(self):
        state = blank_state()
        gamify.award_review(state, "alg_001", self.before(10), True, TODAY)
        self.assertIsNone(gamify.award_review(state, "alg_001", self.before(0), True, TODAY))
        self.assertEqual(store.row(state, "alg_001")["review_xp_date"], TODAY.isoformat())
        self.assertIsNotNone(gamify.award_review(state, "alg_002", self.before(0), True, TODAY))
        tomorrow = TODAY + timedelta(days=1)
        self.assertIsNotNone(gamify.award_review(state, "alg_001", self.before(1), True, tomorrow))
        self.assertEqual(state["xp"]["total"],
                         C.REVIEW_XP + C.REVIEW_BONUS_7_XP + C.REVIEW_XP + C.REVIEW_XP)

    def test_the_rest_of_the_row_is_kept(self):
        state = blank_state()
        quizzed(state, "alg_001", mastery=0.9, attempts=3)
        before = store.row(state, "alg_001")
        gamify.award_review(state, "alg_001", before, True, TODAY)
        after = store.row(state, "alg_001")
        self.assertEqual(after.pop("review_xp_date"), TODAY.isoformat())
        before.pop("review_xp_date", None)
        self.assertEqual(after, before)

    def test_days_held(self):
        self.assertEqual(gamify.held_days(self.before(12), TODAY), 12)
        self.assertEqual(gamify.held_days(self.before(None, interval=31), TODAY), 31,
                         "an import with no quiz date falls back to its interval")
        self.assertEqual(gamify.held_days(self.before(12, attempts=0), TODAY), 0,
                         "a placed concept's first quiz is not a held review")
        self.assertEqual(gamify.held_days(self.before(-3), TODAY), 0, "a clock that moved back")
        self.assertEqual(gamify.held_days(None, TODAY), 0)


class SummaryTests(unittest.TestCase):
    def test_summary_shape(self):
        state = blank_state(daily_goal_minutes=45, days_per_week=2)
        state["xp"]["total"] = C.LEVEL_STEP + 30
        state["xp"]["by_day"] = {TODAY.isoformat(): 30, days_from_today(-1): 70}
        state["streak"] = {"current": 3, "longest": 8, "last_active": days_from_today(-1)}
        state["activity"]["seconds"] = {TODAY.isoformat(): 1500}
        got = gamify.summary(state, TODAY)
        self.assertEqual(got["xp"], C.LEVEL_STEP + 30)
        self.assertEqual(got["level"], gamify.level(C.LEVEL_STEP + 30))
        self.assertEqual(got["level"]["level"], 2)
        self.assertEqual(got["xp_today"], 30)
        self.assertEqual(got["xp_7day_average"], 10)
        self.assertEqual(got["streak"], {"current": 3, "longest": 8, "last_study_day": "2026-12-20"})
        self.assertEqual(got["week"], gamify.week_summary(state, TODAY))
        self.assertEqual(got["minutes_today"], 25)
        self.assertEqual(got["goal_minutes"], 45)
        self.assertIs(got["break_suggested"], False)
        self.assertEqual(set(got), {"xp", "level", "xp_today", "xp_7day_average", "streak", "week",
                                    "minutes_today", "goal_minutes", "break_suggested"})

    def test_a_break_is_suggested_after_a_long_day(self):
        state = blank_state()
        state["activity"]["seconds"] = {TODAY.isoformat(): C.BREAK_AFTER_MINUTES * 60 - 31}
        self.assertIs(gamify.summary(state, TODAY)["break_suggested"], False)
        state["activity"]["seconds"] = {TODAY.isoformat(): C.BREAK_AFTER_MINUTES * 60 - 30}
        self.assertIs(gamify.summary(state, TODAY)["break_suggested"], True, "minutes round half up")

    def test_summary_of_a_new_learner(self):
        got = gamify.summary(blank_state(), TODAY)
        self.assertEqual(got["xp"], 0)
        self.assertEqual((got["xp_today"], got["xp_7day_average"]), (0, 0))
        self.assertEqual(got["streak"], {"current": 0, "longest": 0, "last_study_day": None})
        self.assertEqual(got["minutes_today"], 0)
        self.assertEqual(got["goal_minutes"], C.GOAL_DEFAULT)
        self.assertIs(got["break_suggested"], False)

    def test_a_part_one_state_without_a_day_book(self):
        state = blank_state()
        state["xp"] = {"total": 130, "modules": [], "domains": [], "projects": []}
        got = gamify.summary(state, TODAY)
        self.assertEqual((got["xp"], got["xp_today"], got["xp_7day_average"]), (130, 0, 0))


class CompletionTests(HomeCase):
    MODULE = "alg_m02"          # alg_003, alg_004

    def test_module_bonus_when_every_concept_is_completed_and_placed_concepts_count(self):
        state = self.new_state()
        concepts = self.cur.module_concepts(self.MODULE)
        self.assertEqual(concepts, ["alg_003", "alg_004"])
        seeded(state, "alg_003")                    # placed, never quizzed
        quizzed(state, "alg_004", mastery=0.86)

        earned = gamify.check_completions(state, self.cur, "alg_004", TODAY)
        # the grant says how many of the module's concepts are placed and not yet checked
        self.assertEqual(earned, [{"amount": C.MODULE_XP, "reason": "module:" + self.MODULE,
                                   "title": "Expressions", "placed": 1, "of": 2}])
        self.assertEqual(state["xp"]["total"], C.MODULE_XP)
        self.assertEqual(state["xp"]["by_day"], {TODAY.isoformat(): C.MODULE_XP})
        self.assertEqual(state["xp"]["modules"], [self.MODULE])
        self.assertEqual(state["xp"]["domains"], [])

        # once only, however often it is checked, and it survives a save and reload
        self.assertEqual(gamify.check_completions(state, self.cur, "alg_004", TODAY), [])
        self.assertEqual(gamify.check_completions(state, self.cur, "alg_003", TODAY), [])
        store.commit(self.home, state, "test", {}, NOW)
        state = self.reload()
        self.assertEqual(gamify.check_completions(state, self.cur, "alg_004", TODAY), [])
        self.assertEqual(state["xp"]["total"], C.MODULE_XP)

    def test_no_bonus_while_one_concept_is_unfinished(self):
        state = self.new_state()
        quizzed(state, "alg_003", mastery=0.9)
        quizzed(state, "alg_004", mastery=0.79)          # attempted but under the gate
        self.assertEqual(gamify.check_completions(state, self.cur, "alg_004", TODAY), [])
        self.assertEqual(state["xp"], {"total": 0, "modules": [], "domains": [], "projects": []})

        state["concepts"].pop("alg_004")                 # not started at all
        self.assertEqual(gamify.check_completions(state, self.cur, "alg_003", TODAY), [])

    def test_domain_bonus_with_the_last_module(self):
        state = self.new_state()
        domain = "trigonometry"
        concepts = self.cur.domain_concepts(domain)
        for cid in self.cur.closure(domain):        # the domain and all it depends on
            seeded(state, cid)
        last = concepts[-1]
        state["concepts"].pop(last)
        last_module = self.cur.meta(last)["module"]

        # everything but one concept: neither its module nor the domain is complete
        self.assertEqual(gamify.check_completions(state, self.cur, last, TODAY), [])
        # another, already complete, module of the same domain earns its own bonus only
        first_module = self.cur.meta(concepts[0])["module"]
        self.assertEqual([e["reason"] for e in gamify.check_completions(state, self.cur, concepts[0], TODAY)],
                         ["module:" + first_module])

        quizzed(state, last, mastery=0.9)
        earned = gamify.check_completions(state, self.cur, last, TODAY)
        module_size = len(self.cur.module_concepts(last_module))
        self.assertEqual(earned, [
            {"amount": C.MODULE_XP, "reason": "module:" + last_module,
             "title": self.cur.meta(last)["module_title"], "placed": module_size - 1, "of": module_size},
            {"amount": C.DOMAIN_XP, "reason": "domain:trigonometry", "title": "Trigonometry",
             "placed": len(concepts) - 1, "of": len(concepts)},
        ])
        self.assertEqual(state["xp"]["total"], 2 * C.MODULE_XP + C.DOMAIN_XP)
        self.assertEqual(state["xp"]["domains"], ["trigonometry"])
        self.assertEqual(gamify.check_completions(state, self.cur, last, TODAY), [])

        store.commit(self.home, state, "test", {}, NOW)
        saved = self.reload()
        self.assertEqual(saved["xp"], {"total": 2 * C.MODULE_XP + C.DOMAIN_XP,
                                       "modules": [first_module, last_module],
                                       "domains": ["trigonometry"], "projects": [],
                                       "by_day": {TODAY.isoformat(): 2 * C.MODULE_XP + C.DOMAIN_XP}})

    def test_a_module_bonus_says_how_many_of_its_concepts_are_placed(self):
        state = self.new_state()
        for cid in ("alg_001", "alg_002", "alg_003", "alg_004", "alg_005", "alg_006",
                    "alg_007", "alg_008", "alg_009"):
            seeded(state, cid)
        quizzed(state, "alg_010", mastery=0.9)          # the fourth concept of Quadratics, by quiz
        earned = gamify.check_completions(state, self.cur, "alg_010", TODAY)
        self.assertEqual(earned, [{"amount": C.MODULE_XP, "reason": "module:alg_m04",
                                   "title": "Quadratics", "placed": 3, "of": 4}])

    def test_domain_bonus_is_given_even_if_its_module_bonus_was_given_earlier(self):
        state = self.new_state()
        for cid in self.cur.closure("trigonometry"):
            seeded(state, cid)
        last = self.cur.domain_concepts("trigonometry")[-1]
        state["xp"]["modules"].append(self.cur.meta(last)["module"])
        earned = gamify.check_completions(state, self.cur, last, TODAY)
        self.assertEqual([e["reason"] for e in earned], ["domain:trigonometry"])

def ids_in_order(cur):
    return list(cur.ids())


class XpWordsTests(HomeCase):
    """Each XP grant says what it was for, in plain words (`what`, added by the command line)."""

    def test_each_reason_in_words(self):
        cases = [({"reason": "lesson:alg_001"}, "Real Numbers lesson finished"),
                 ({"reason": "quiz:alg_002"}, "First quiz on Order of Operations"),
                 ({"reason": "review:alg_003"}, "Variables and Expressions review passed"),
                 ({"reason": "mastered:alg_004"}, "Combining Like Terms completed"),
                 ({"reason": "module:alg_m04", "title": "Quadratics"}, "Quadratics module complete"),
                 ({"reason": "module:alg_m02"}, "Expressions module complete"),
                 ({"reason": "domain:trigonometry", "title": "Trigonometry"}, "Trigonometry complete"),
                 ({"reason": "milestone"}, "Monthly milestone review")]
        for grant, words in cases:
            with self.subTest(reason=grant["reason"]):
                self.assertEqual(gamify.xp_words(grant, self.cur), words)

    def test_label_xp_adds_what_in_place_and_leaves_other_values_alone(self):
        items = [{"amount": 10, "reason": "lesson:alg_001"}, "not a grant"]
        gamify.label_xp(items, self.cur)
        self.assertEqual(items, [{"amount": 10, "reason": "lesson:alg_001",
                                  "what": "Real Numbers lesson finished"}, "not a grant"])
        gamify.label_xp(None, self.cur)          # nothing to label


class BadgeListTests(unittest.TestCase):
    def test_the_older_apps_fifteen_keep_their_ids_and_names(self):
        by_id = {badge["id"]: badge for badge in gamify.BADGES}
        older = [("first_step", "First Step", "Complete your first quiz"),
                 ("streak_3", "Three-Day Streak", "Study for 3 days in a row"),
                 ("streak_7", "Week Warrior", "Study for 7 days in a row"),
                 ("streak_30", "Monthly Marathon", "Study for 30 days in a row"),
                 ("mastery_1", "First Mastery", "Master your first concept"),
                 ("mastery_10", "Decathlon", "Master 10 concepts"),
                 ("mastery_50", "Half Century", "Master 50 concepts"),
                 ("attempts_100", "Persistent Learner", "Complete 100 quiz attempts"),
                 # placed concepts count toward these, and the wording says so
                 ("module_5", "Module Maven", "Complete 5 modules (placed concepts count)"),
                 ("module_15", "Curriculum Conqueror", "Complete 15 modules (placed concepts count)"),
                 ("domain_algebra", "Algebra Graduate",
                  "Complete every algebra concept (placed ones count until checked)"),
                 ("domain_precalculus", "Precalculus Pro",
                  "Complete every precalculus concept (placed ones count until checked)"),
                 ("domain_trigonometry", "Trig Titan",
                  "Complete every trigonometry concept (placed ones count until checked)")]
        for badge_id, name, requirement in older:
            self.assertEqual((by_id[badge_id]["name"], by_id[badge_id]["requirement"]), (name, requirement))
        # the XP badges keep their ids and names; the amount is scaled to the plugin's levels
        scale = C.LEVEL_STEP // 100
        self.assertEqual((by_id["xp_100"]["name"], by_id["xp_100"]["requirement"]),
                         ("Century Club", "Earn %d XP" % (100 * scale)))
        self.assertEqual((by_id["xp_1000"]["name"], by_id["xp_1000"]["requirement"]),
                         ("XP Master", "Earn %d XP" % (1000 * scale)))

    def test_one_badge_per_subject_and_the_four_new_ones(self):
        ids = [badge["id"] for badge in gamify.BADGES]
        self.assertEqual(len(ids), len(set(ids)))
        for domain in C.DOMAIN_ORDER:
            self.assertIn("domain_" + domain, ids)
        for badge_id in ("first_project", "perfect_quiz", "capstone_1", "milestone_1"):
            self.assertIn(badge_id, ids)
        self.assertEqual(len(ids), 15 - 3 + len(C.DOMAIN_ORDER) + 4)
        for badge in gamify.BADGES:
            self.assertEqual(set(badge), {"id", "name", "requirement", "category"})
            self.assertTrue(badge["name"] and badge["requirement"])

    def test_every_subject_badge_names_a_subject_of_the_shipped_curriculum(self):
        subjects = [entry["domain"] for entry in real().domains()]
        for badge in gamify.BADGES:
            if badge["id"].startswith("domain_"):
                self.assertIn(badge["id"][len("domain_"):], subjects)


class BadgeTests(HomeCase):
    def setUp(self):
        super().setUp()
        self.state = self.new_state()

    def check(self, event=None):
        return [badge["id"] for badge in gamify.check_badges(self.state, self.cur, TODAY, event)]

    def test_a_new_learner_has_none_and_nothing_is_stored_but_the_empty_book(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.state["badges"], {})
        listed = gamify.badges(self.state)
        self.assertEqual([b["id"] for b in listed], [b["id"] for b in gamify.BADGES])
        self.assertTrue(all(b["earned"] is None and b["requirement"] for b in listed))

    def test_first_quiz_and_first_mastery(self):
        quizzed(self.state, "alg_001", mastery=0.5)
        got = gamify.check_badges(self.state, self.cur, TODAY)
        self.assertEqual(got, [{"id": "first_step", "name": "First Step",
                                "requirement": "Complete your first quiz", "category": "special",
                                "earned": TODAY.isoformat()}])
        quizzed(self.state, "alg_001", mastery=0.85)
        self.assertEqual(self.check(), ["mastery_1"])
        self.assertEqual(self.state["badges"], {"first_step": TODAY.isoformat(),
                                                "mastery_1": TODAY.isoformat()})
        self.assertEqual(self.check(), [], "each badge is earned once")

    def test_placed_concepts_are_not_mastered(self):
        for cid in ("alg_001", "alg_002", "alg_003"):
            seeded(self.state, cid)
        self.assertEqual(self.check(), [])

    def test_earned_badges_stay_with_their_first_date(self):
        quizzed(self.state, "alg_001", mastery=0.9)
        self.check()
        later = TODAY + timedelta(days=5)
        quizzed(self.state, "alg_001", mastery=0.2)             # slipped since
        self.assertEqual(gamify.check_badges(self.state, self.cur, later), [])
        self.assertEqual(self.state["badges"]["mastery_1"], TODAY.isoformat())
        earned = {b["id"]: b["earned"] for b in gamify.badges(self.state)}
        self.assertEqual(earned["mastery_1"], TODAY.isoformat())
        self.assertIsNone(earned["streak_3"])

    def test_streak_xp_and_quiz_count_thresholds(self):
        self.state["streak"] = {"current": 2, "longest": 7, "last_active": TODAY.isoformat()}
        self.state["xp"]["total"] = 100 * (C.LEVEL_STEP // 100) - 1
        self.assertEqual(self.check(), ["streak_3", "streak_7"])
        self.state["xp"]["total"] += 1
        self.assertEqual(self.check(), ["xp_100"])
        quizzed(self.state, "alg_001", mastery=0.5, attempts=99)
        self.assertEqual(self.check(), ["first_step"])
        quizzed(self.state, "alg_002", mastery=0.5, attempts=1)
        self.assertEqual(self.check(), ["attempts_100"])

    def test_modules_need_every_concept_completed_and_one_quizzed(self):
        for cid in ("alg_001", "alg_002", "alg_003"):
            seeded(self.state, cid)
        quizzed(self.state, "alg_004", mastery=0.9)
        found = gamify._BadgeFacts(self.state, self.cur, TODAY, None)
        self.assertEqual(found.get("modules"), 1, "alg_m02 counts; alg_m01 was only placed")

    def test_a_subject_badge_and_the_capstone(self):
        for cid in self.cur.closure("trigonometry"):
            seeded(self.state, cid)
        self.assertEqual(self.check(), [])
        quizzed(self.state, "trig_005", mastery=0.9)            # the capstone, quizzed
        self.assertEqual(self.check(), ["first_step", "mastery_1", "domain_trigonometry", "capstone_1"])

    def test_perfect_quiz_from_the_event_or_from_a_recent_quiz(self):
        self.assertEqual(self.check(event={"kind": "placement", "percent": 100}), [])
        self.assertEqual(self.check(event={"kind": "mixed", "percent": 99}), [])
        quizzed(self.state, "alg_001", mastery=0.8, recent=[{"date": TODAY.isoformat(), "kind": "mixed",
                                                             "percent": 100}])
        self.assertNotIn("perfect_quiz", self.check(), "one concept's part of a sheet is not a quiz")
        self.assertEqual(self.check(event={"kind": "mixed", "percent": 100}), ["perfect_quiz"])

        self.state["concepts"], self.state["badges"] = {}, {}
        quizzed(self.state, "alg_001", mastery=1.0, recent=[{"date": TODAY.isoformat(), "kind": "standard",
                                                             "percent": 100}])
        self.assertIn("perfect_quiz", self.check())

    def test_project_and_milestone_badges(self):
        self.state["projects"] = {"alg_proj_02": {"status": "submitted", "score": 60}}
        self.assertEqual(self.check(), [])
        self.state["projects"]["alg_proj_02"]["status"] = "passed"
        self.assertEqual(self.check(), ["first_project"])
        self.state["milestones"] = {"last": TODAY.isoformat(), "count": 1}
        self.assertEqual(self.check(), ["milestone_1"])

    def test_unknown_ids_and_a_damaged_book_do_no_harm(self):
        self.state["concepts"]["zz_999"] = {"attempts": 3, "mastery": 0.9}   # another curriculum's id
        self.state["badges"] = "garbage"
        self.assertEqual(self.check(), ["first_step"], "its quizzes still count; its mastery does not")
        self.assertEqual(self.state["badges"], {"first_step": TODAY.isoformat()})

    def test_badges_are_saved_with_the_state(self):
        quizzed(self.state, "alg_001", mastery=0.9)
        self.check()
        store.commit(self.home, self.state, "test", {}, NOW)
        self.assertEqual(self.reload()["badges"], {"first_step": TODAY.isoformat(),
                                                   "mastery_1": TODAY.isoformat()})

    def test_check_only_reads_except_for_the_badge_book(self):
        quizzed(self.state, "alg_001", mastery=0.9)
        before = copy.deepcopy(self.state)
        self.check()
        self.state.pop("badges")
        before.pop("badges", None)
        self.assertEqual(self.state, before)

    def test_a_badge_earned_by_a_count_shows_how_far_along_the_learner_is(self):
        for cid in ids_in_order(self.cur)[:9]:
            quizzed(self.state, cid, mastery=0.9)         # nine concepts completed by quiz
        listed = {badge["id"]: badge for badge in gamify.badges(self.state, self.cur, TODAY)}
        self.assertEqual(listed["mastery_10"]["name"], "Decathlon")
        self.assertEqual(listed["mastery_10"]["progress"], "9 of 10")
        self.assertIsNone(listed["mastery_10"]["earned"])
        self.assertNotIn("progress", listed["first_project"])      # not earned by a count
        # without the curriculum and the day, the listing is as before
        self.assertNotIn("progress", {badge["id"]: badge for badge in gamify.badges(self.state)}["mastery_10"])

    def test_badges_listing_is_small_enough_to_print(self):
        # Only `ETTA badges` prints it, when asked: the requirements say that placed concepts count.
        size = len(json.dumps(gamify.badges(self.state, self.cur, TODAY), separators=(",", ":")).encode("utf-8"))
        self.assertLess(size, 6 * 1024)


if __name__ == "__main__":
    unittest.main()
