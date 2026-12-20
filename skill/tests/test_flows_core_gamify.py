"""gamify.py: XP, levels, the day streak (gamification.rs tests carried over),
the weekly rhythm and module/domain completion bonuses."""

import unittest
from datetime import date, timedelta

from test_flows_core_support import CUR, HomeCase, NOW, TODAY, days_from_today, quizzed, seeded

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
        gamify.award(state, 10, "lesson:alg_001")
        gamify.award(state, 20, "quiz:alg_001")
        self.assertEqual(state["xp"]["total"], 30)

    def test_already_awarded_guards_one_shot(self):
        state = blank_state()
        self.assertEqual(store.row(state, "alg_001")["awards"], "")
        self.assertIsNotNone(gamify.award_once_concept(state, "alg_001", "l", 10, "lesson:alg_001"))
        self.assertIn("l", store.row(state, "alg_001")["awards"])
        self.assertIsNone(gamify.award_once_concept(state, "alg_001", "l", 10, "lesson:alg_001"))
        self.assertEqual(state["xp"]["total"], 10)


class StreakTests(unittest.TestCase):
    def test_first_ever_day_starts_at_one(self):
        state = blank_state()
        gamify.touch_streak(state, date(2026, 12, 21))
        self.assertEqual(state["streak"], {"current": 1, "longest": 1, "last_active": "2026-12-21"})

    def test_one_missed_day_resets_because_there_are_no_freezes(self):
        state = blank_state()
        gamify.touch_streak(state, "2026-06-10")
        gamify.touch_streak(state, "2026-06-11")
        gamify.touch_streak(state, "2026-06-13")   # gap of 2
        self.assertEqual(state["streak"]["current"], 1)
        self.assertEqual(state["streak"]["longest"], 2, "the best run is remembered")

    def test_month_and_year_boundaries_count_as_one_day(self):
        state = blank_state()
        for day in ("2026-12-30", "2026-12-31", "2027-01-01"):
            gamify.touch_streak(state, day)
        self.assertEqual(state["streak"]["current"], 3)

    def test_unreadable_last_date_restarts_at_one(self):
        state = blank_state()
        state["streak"] = {"current": 7, "longest": 9, "last_active": "not a date"}
        gamify.touch_streak(state, "2026-12-21")
        self.assertEqual(state["streak"], {"current": 1, "longest": 9, "last_active": "2026-12-21"})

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
        self.assertEqual(gamify.award(state, 20, "quiz:alg_001"), {"amount": 20, "reason": "quiz:alg_001"})

    def test_nothing_to_award_returns_none(self):
        state = blank_state()
        self.assertIsNone(gamify.award(state, 0, "x"))
        self.assertIsNone(gamify.award(state, -5, "x"))
        self.assertEqual(state["xp"]["total"], 0)

    def test_each_flag_is_independent_and_stored_in_fixed_order(self):
        state = blank_state()
        self.assertEqual(gamify.award_once_concept(state, "alg_001", "m", C.MASTERED_XP, "mastered:alg_001"),
                         {"amount": C.MASTERED_XP, "reason": "mastered:alg_001"})
        gamify.award_once_concept(state, "alg_001", "l", C.LESSON_XP, "lesson:alg_001")
        gamify.award_once_concept(state, "alg_001", "q", C.QUIZ_XP, "quiz:alg_001")
        self.assertEqual(state["concepts"]["alg_001"], {"awards": "lqm"})
        self.assertEqual(state["xp"]["total"], C.MASTERED_XP + C.LESSON_XP + C.QUIZ_XP)
        for flag in "lqm":
            self.assertIsNone(gamify.award_once_concept(state, "alg_001", flag, 99, "again"))
        self.assertEqual(state["xp"]["total"], C.MASTERED_XP + C.LESSON_XP + C.QUIZ_XP)

    def test_flags_are_per_concept(self):
        state = blank_state()
        gamify.award_once_concept(state, "alg_001", "l", 10, "lesson:alg_001")
        self.assertIsNotNone(gamify.award_once_concept(state, "alg_002", "l", 10, "lesson:alg_002"))
        self.assertEqual(state["xp"]["total"], 20)

    def test_unknown_flag_is_a_programming_error(self):
        state = blank_state()
        for flag in ("x", "", "lq"):
            with self.assertRaises(ValueError):
                gamify.award_once_concept(state, "alg_001", flag, 10, "x")
        self.assertEqual(state["xp"]["total"], 0)

    def test_the_rest_of_the_row_is_kept(self):
        state = blank_state()
        quizzed(state, "alg_001", mastery=0.9)
        before = store.row(state, "alg_001")
        gamify.award_once_concept(state, "alg_001", "q", 20, "quiz:alg_001")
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


class SummaryTests(unittest.TestCase):
    def test_summary_shape(self):
        state = blank_state(daily_goal_minutes=45, days_per_week=2)
        state["xp"]["total"] = C.LEVEL_STEP + 30
        state["streak"] = {"current": 3, "longest": 8, "last_active": days_from_today(-1)}
        state["activity"]["seconds"] = {TODAY.isoformat(): 1500}
        got = gamify.summary(state, TODAY)
        self.assertEqual(got["xp"], C.LEVEL_STEP + 30)
        self.assertEqual(got["level"], gamify.level(C.LEVEL_STEP + 30))
        self.assertEqual(got["level"]["level"], 2)
        self.assertEqual(got["streak"], {"current": 3, "longest": 8})
        self.assertEqual(got["week"], gamify.week_summary(state, TODAY))
        self.assertEqual(got["minutes_today"], 25)
        self.assertEqual(got["goal_minutes"], 45)
        self.assertEqual(set(got), {"xp", "level", "streak", "week", "minutes_today", "goal_minutes"})

    def test_summary_of_a_new_learner(self):
        got = gamify.summary(blank_state(), TODAY)
        self.assertEqual(got["xp"], 0)
        self.assertEqual(got["streak"], {"current": 0, "longest": 0})
        self.assertEqual(got["minutes_today"], 0)
        self.assertEqual(got["goal_minutes"], C.GOAL_DEFAULT)


class CompletionTests(HomeCase):
    MODULE = "alg_m01"

    def test_module_bonus_when_every_concept_is_completed_and_placed_concepts_count(self):
        state = self.new_state()
        concepts = CUR.module_concepts(self.MODULE)
        self.assertEqual(len(concepts), 5)
        for cid in concepts[:-1]:
            seeded(state, cid)                      # placed, never quizzed
        last = concepts[-1]
        quizzed(state, last, mastery=0.86)

        earned = gamify.check_completions(state, CUR, last, TODAY)
        self.assertEqual(earned, [{"amount": C.MODULE_XP, "reason": "module:" + self.MODULE,
                                   "title": "Numbers and Operations"}])
        self.assertEqual(state["xp"]["total"], C.MODULE_XP)
        self.assertEqual(state["xp"]["modules"], [self.MODULE])
        self.assertEqual(state["xp"]["domains"], [])

        # once only, however often it is checked, and it survives a save and reload
        self.assertEqual(gamify.check_completions(state, CUR, last, TODAY), [])
        self.assertEqual(gamify.check_completions(state, CUR, concepts[0], TODAY), [])
        store.commit(self.home, state, "test", {}, NOW)
        state = self.reload()
        self.assertEqual(gamify.check_completions(state, CUR, last, TODAY), [])
        self.assertEqual(state["xp"]["total"], C.MODULE_XP)

    def test_no_bonus_while_one_concept_is_unfinished(self):
        state = self.new_state()
        concepts = CUR.module_concepts(self.MODULE)
        for cid in concepts[:-1]:
            quizzed(state, cid, mastery=0.9)
        quizzed(state, concepts[-1], mastery=0.79)          # attempted but under the gate
        self.assertEqual(gamify.check_completions(state, CUR, concepts[-1], TODAY), [])
        self.assertEqual(state["xp"], {"total": 0, "modules": [], "domains": [], "projects": []})

        state["concepts"].pop(concepts[-1])                 # not started at all
        self.assertEqual(gamify.check_completions(state, CUR, concepts[0], TODAY), [])

    def test_domain_bonus_with_the_last_module(self):
        state = self.new_state()
        domain = "trigonometry"
        concepts = CUR.domain_concepts(domain)
        self.assertEqual(len(concepts), 28)
        for cid in CUR.closure(domain):                     # the domain and all it depends on
            seeded(state, cid)
        last = concepts[-1]
        state["concepts"].pop(last)
        last_module = CUR.meta(last)["module"]

        # everything but one concept: neither its module nor the domain is complete
        self.assertEqual(gamify.check_completions(state, CUR, last, TODAY), [])
        # another, already complete, module of the same domain earns its own bonus only
        first_module = CUR.meta(concepts[0])["module"]
        self.assertEqual([e["reason"] for e in gamify.check_completions(state, CUR, concepts[0], TODAY)],
                         ["module:" + first_module])

        quizzed(state, last, mastery=0.9)
        earned = gamify.check_completions(state, CUR, last, TODAY)
        self.assertEqual(earned, [
            {"amount": C.MODULE_XP, "reason": "module:" + last_module,
             "title": CUR.meta(last)["module_title"]},
            {"amount": C.DOMAIN_XP, "reason": "domain:trigonometry", "title": "Trigonometry"},
        ])
        self.assertEqual(state["xp"]["total"], 2 * C.MODULE_XP + C.DOMAIN_XP)
        self.assertEqual(state["xp"]["domains"], ["trigonometry"])
        self.assertEqual(gamify.check_completions(state, CUR, last, TODAY), [])

        store.commit(self.home, state, "test", {}, NOW)
        saved = self.reload()
        self.assertEqual(saved["xp"], {"total": 2 * C.MODULE_XP + C.DOMAIN_XP,
                                       "modules": [first_module, last_module],
                                       "domains": ["trigonometry"], "projects": []})

    def test_domain_bonus_is_given_even_if_its_module_bonus_was_given_earlier(self):
        state = self.new_state()
        for cid in CUR.closure("trigonometry"):
            seeded(state, cid)
        last = CUR.domain_concepts("trigonometry")[-1]
        state["xp"]["modules"].append(CUR.meta(last)["module"])
        earned = gamify.check_completions(state, CUR, last, TODAY)
        self.assertEqual([e["reason"] for e in earned], ["domain:trigonometry"])

    def test_exact_profile_uses_its_own_idea_of_completed(self):
        state = self.new_state()
        concepts = CUR.module_concepts(self.MODULE)
        for cid in concepts:
            # quizzed 40 days ago: still "completed" for etta2 (mastery 0.9, review not yet
            # due), but faded under the gate for the exact profile
            quizzed(state, cid, mastery=0.9, last_days_ago=40, due_in=20)
        self.assertEqual(gamify.check_completions(state, CUR, concepts[0], TODAY, "exact"), [])
        self.assertEqual(len(gamify.check_completions(state, CUR, concepts[0], TODAY, "etta2")), 1)


if __name__ == "__main__":
    unittest.main()
