"""quizflow, SPEC-2 section 3: the gate and the retry, recent and completed_on, review XP,
projects and badges in the reply, figures, tolerance, the check, test-outs on a
capstone, late placement, and the mixed and milestone sheets (plan, new, record, amend).

Runs on the small curriculum of test_quizflow_support (known shape)."""

import copy
import json
import unittest
from unittest import mock

from test_quizflow_support import (
    CAPSTONE, CUR, FIRST, FIRST_TITLE, KEY_NUMBER, PHYSICS, SECOND, START, TODAY,
    QuizCase, answers_for, apart_from_same_place, choice_quiz, completed_row, day, fib, judgments_for,
    later, mc, same_place, sheet, standard_quiz, varied)
from ettalib import constants as C
from ettalib import brief, gamify, mastery, placement, quizflow, quizschema, session, sm2, store

KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
LINE = {"title": "A line", "funcs": [{"expr": "2*x + 1", "label": "f"}], "domain": [-3, 3]}


def recent_pass(offset=-6, kind="standard"):
    return [{"date": day(offset), "kind": kind, "percent": 100}]


# A quiz written fresh after another on the same concept carries a number of its own in
# its tag ("R 118"): the support fixture gives every multiple-choice question the same
# options and answer, so without it the fresh-questions check would see a reworded copy.

class SheetCase(QuizCase):
    """Helpers for mixed and milestone sheets."""

    def plan(self, kind, now=START):
        return quizflow.plan(self.home, self.state, CUR, kind, now)

    def amend(self, quiz_id, changes, now=START):
        return quizflow.amend(self.home, self.state, CUR, quiz_id, changes, now)

    def sit_sheet(self, kind, concepts, per_concept, wrong=(), tag="S", now=START):
        quiz = sheet(tag, concepts, per_concept)
        started = quizflow.new(self.home, self.state, CUR, None, kind, quiz, now)
        self.submit(answers_for(quiz, wrong), now)
        reply = self.record(judgments_for(quiz, wrong), now=now)
        return started, quiz, reply


# --- the gate, the retry, recent, completed_on -------------------------------------------

class GateAndRetry(SheetCase):

    # The owner removed the daily limit on quizzes (telling a learner who wants to keep going
    # to stop is bad teaching). These tests used to assert that a third quiz on the same day
    # was refused; they now assert that the plan offers one retry and never refuses another,
    # and that what protects the record without blocking the learner still holds.

    def test_the_plan_offers_one_retry_a_day_and_never_refuses_another(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))           # 0.6: not complete
        first = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"),
                         now=later(minutes=10))
        self.assertEqual(first["retry"]["available"], False, "the retry offered today is taken")
        self.assertNotIn("retry is available", first["say"])
        self.assertIn("comes back for a short review tomorrow", first["say"])
        for n, kind in enumerate(("retry", "review", "standard"), 2):
            quiz = {"retry": choice_quiz("Q 117", 4, 0), "review": choice_quiz("V 122", 5),
                    "standard": standard_quiz("S 119")}[kind]
            reply = self.sit(kind=kind, quiz=quiz, wrong=("q1", "q2"), now=later(minutes=10 * n))
            self.assertEqual(reply["kind"], kind)
            self.assertEqual(self.row()["due"], day(1), "it still comes back tomorrow")
        self.assertEqual(self.row()["retries"], {"date": TODAY, "n": 4})

    def test_a_second_quiz_of_any_kind_takes_the_offered_retry_and_another_is_allowed(self):
        # A same-day review is as much a second go as a retry: it uses up the offer, not a limit.
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        second = self.sit(kind="review", quiz=choice_quiz("V 122", 5), wrong=("q5",), now=later(minutes=10))
        self.assertIs(second["retry"]["available"], False)
        self.assertEqual(self.new(kind="retry", quiz=choice_quiz("R 118", 4, 0), now=later(minutes=20))["kind"],
                         "retry")

    def test_a_concept_completed_on_a_third_quiz_today_still_comes_back_tomorrow(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q1", "q10"))           # 0.725: not complete
        second = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1",), now=later(minutes=10))
        self.assertIs(second["gate"]["cleared"], False)
        reply = self.sit(kind="retry", quiz=choice_quiz("Q 117", 5, 2), now=later(minutes=20))
        self.assertIs(reply["gate"]["cleared"], True)
        self.assertEqual((self.row()["interval"], self.row()["due"]), (C.INTERVAL_MIN, day(1)),
                         "a pass on a third quiz the same day never pushes the review out")
        self.assertEqual(self.row()["streak"], 1, "nor does it add to the pass streak")

    def test_every_quiz_the_same_day_still_needs_fresh_questions(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"), now=later(minutes=10))
        self.assertRaisesCode("E_STALE_QUIZ", self.new, kind="retry", quiz=choice_quiz("R 118", 4, 0),
                              now=later(minutes=20))
        self.assertEqual(self.new(kind="retry", quiz=choice_quiz("Fresh 199", 4, 0),
                                  now=later(minutes=20))["kind"], "retry")

    def test_recent_keeps_the_newest_quizzes(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        retry = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1",))
        review = self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        last = self.sit(kind="review", quiz=choice_quiz("W 123", 5), wrong=("q1",), now=later(days=2))
        recent = self.row()["recent"]
        self.assertEqual(len(recent), C.RECENT_QUIZZES_KEPT)
        self.assertEqual(recent, [
            {"date": day(2), "kind": "review", "percent": 80, "quiz_id": last["quiz_id"], "passed": True},
            {"date": day(1), "kind": "review", "percent": 100, "quiz_id": review["quiz_id"], "passed": True},
            {"date": TODAY, "kind": "retry", "percent": 75, "quiz_id": retry["quiz_id"], "passed": False}])
        self.assertEqual(len(self.row()["quiz_ids"]), 4, "the fresh-questions check keeps more than recent")
        self.assertEqual(self.saved()["concepts"][FIRST]["recent"], recent)

    def test_the_start_of_the_day_is_kept_when_a_quiz_pushes_an_older_one_out(self):
        # The weekly new-topic rule reads the quizzes as they stood at the start of the day.
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        self.sit(kind="review", quiz=choice_quiz("V 122", 5), wrong=("q1",), now=later(days=1))
        self.sit(kind="review", quiz=choice_quiz("W 123", 5), wrong=("q1",), now=later(days=2))
        self.assertNotIn("recent_at_day_start", self.row())
        start = self.row()["recent"]
        self.sit(kind="review", quiz=choice_quiz("X 124", 5), wrong=("q1", "q2", "q3"), now=later(days=3))
        reply = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1",),
                         now=later(days=3, minutes=10))
        kept = {"date": day(3), "recent": start}
        self.assertEqual(self.row()["recent_at_day_start"], kept)
        self.assertEqual(self.saved()["concepts"][FIRST]["recent_at_day_start"], kept)
        self.assertEqual(session.recent_before(self.row(), later(days=3).date()), start)
        # amending the day's last quiz grades it again and keeps the start of the day
        self.amend(reply["quiz_id"], {"q1": KEY_ERROR}, now=later(days=3, minutes=20))
        self.assertEqual(self.row()["recent_at_day_start"], kept)

    def test_completed_on_is_the_first_day_it_was_completed(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q1", "q10"))          # 0.725: not yet
        self.assertNotIn("completed_on", self.row())
        self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        self.assertEqual(self.row()["completed_on"], day(1))
        self.sit(kind="review", quiz=choice_quiz("W 123", 5), now=later(days=7))
        self.assertEqual(self.row()["completed_on"], day(1))

    def test_a_state_written_before_part_2_still_records(self):
        # Part 1 rows have no recent and no completed_on, and closed the pending file with a marker.
        self.set_rows({FIRST: completed_row(due=day(0), streak=1, attempts=1, last_quiz=None)})
        store.write_pending(self.home, {"quiz_id": None, "closed": {"quiz_id": "q-1", "how": "recorded"}})
        reply = self.sit(kind="review", quiz=choice_quiz("V", 5))
        self.assertEqual(self.row()["recent"], [{"date": TODAY, "kind": "review", "percent": 100,
                                                 "quiz_id": reply["quiz_id"], "passed": True}])
        self.assertNotIn("completed_on", self.row(), "it was completed before quizzes kept the date")
        self.assertEqual(reply["gate"], {"cleared": True, "newly": False, "mastery": 1.0})
        self.assertIn("stays complete", reply["say"])

    def test_a_failed_test_out_has_a_gate_that_says_nothing_changed(self):
        reply = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2", "q3"))
        self.assertEqual(reply["gate"], {"cleared": False, "newly": False, "mastery": 0.0,
                                         "why": "The test-out was not passed, so nothing about it has changed."})
        self.assertIs(reply["retry"]["available"], False)
        self.assertNotIn("credited", reply)

    def test_the_row_counts_todays_retries(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        self.assertNotIn("retries", self.row())
        reply = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"))
        self.assertEqual(self.row()["retries"], {"date": TODAY, "n": 1})
        self.assertEqual(self.saved()["concepts"][FIRST]["retries"], {"date": TODAY, "n": 1})
        # Amending the retry re-grades the same quiz: it is still one retry.
        self.amend(reply["quiz_id"], {"q1": KEY_ERROR})
        self.assertEqual(self.row()["retries"], {"date": TODAY, "n": 1})
        # The next day starts a new count.
        self.sit(kind="retry", quiz=choice_quiz("S 119", 4, 0), wrong=("q1", "q2"), now=later(days=1))
        self.assertEqual(self.row()["retries"], {"date": day(1), "n": 1})

    def test_questions_from_any_quiz_on_the_concept_today_are_refused(self):
        # With no daily limit, "fresh questions" must cover every quiz taken today, not only
        # the last one: the first quiz's review showed its answers an hour ago.
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"), now=later(minutes=10))
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=standard_quiz("A"), now=later(minutes=20))
        self.assertEqual(error.message, "These are the same questions as the Real Number System quiz of 2026-12-21.")
        reused = standard_quiz("B 102")
        reused[2] = standard_quiz("A")[2]
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=reused, now=later(minutes=20))
        self.assertIn("q3 repeats a question", error.message)
        # on a later day the last few quizzes still count, not only the last one
        self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=standard_quiz("A"), now=later(days=1))
        self.assertEqual(self.new(quiz=standard_quiz("B 102"), now=later(days=1))["kind"], "standard")

    def test_the_retry_field_decides_the_offer_even_when_recent_has_moved_on(self):
        # "recent" keeps only the newest quizzes, so it cannot be the only witness.
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        row = store.row(self.state, FIRST)
        row["recent"] = []
        row["retries"] = {"date": TODAY, "n": C.RETRIES_OFFERED_PER_DAY}
        store.set_row(self.state, FIRST, row)
        self.assertIs(session.retry_available(self.state, CUR, FIRST, TODAY), False)
        row["retries"] = {"date": day(-1), "n": C.RETRIES_OFFERED_PER_DAY + 3}      # yesterday's count is spent
        store.set_row(self.state, FIRST, row)
        self.assertIs(session.retry_available(self.state, CUR, FIRST, TODAY), True)
        self.assertEqual(self.new(kind="retry", quiz=choice_quiz("Q 117", 4, 0))["kind"], "retry")

    def test_a_retired_engine_profile_setting_does_not_change_the_offer(self):
        self.state["settings"]["engine_profile"] = "exact"
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        reply = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1",), now=later(minutes=10))
        self.assertIs(reply["retry"]["available"], False)


class ReviewExperience(QuizCase):

    def test_a_long_held_review_earns_the_bonus(self):
        self.set_rows({FIRST: completed_row(last_attempt=day(-40), due=day(0), interval=40, streak=3)})
        reply = self.sit(kind="review", quiz=choice_quiz("V", 5))
        self.assertEqual(reply["xp"], [{"amount": C.REVIEW_XP + C.REVIEW_BONUS_30_XP, "reason": "review:alg_001"}])

    def test_a_failed_review_earns_no_review_xp(self):
        self.set_rows({FIRST: completed_row(due=day(0))})
        reply = self.sit(kind="review", quiz=choice_quiz("V", 5), wrong=("q1", "q2", "q3"))
        self.assertEqual(reply["xp"], [])
        self.assertNotIn("review_xp_date", self.row())


class ProjectsAndBadges(QuizCase):

    def test_one_badge_is_a_badge_and_two_are_badges(self):
        # C440: "Badge earned: First Step and First Mastery." named two under a singular label.
        both = self.sit(quiz=standard_quiz("A"), wrong=("q1",))
        self.assertEqual([badge["name"] for badge in both["badges"]], ["First Step", "First Mastery"])
        self.assertTrue(both["say"].endswith(" Badges earned: First Step and First Mastery."), both["say"])
        self.assertNotIn("Badge earned", both["say"])
        QuizCase.setUp(self)
        one = self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2", "q3"))
        self.assertEqual([badge["name"] for badge in one["badges"]], ["First Step"])
        self.assertTrue(one["say"].endswith(" Badge earned: First Step."), one["say"])
        self.assertNotIn("Badges earned", one["say"])
        three = [{"name": name} for name in ("First Step", "First Mastery", "Week One")]
        self.assertEqual(quizflow._say_news({"kind": "standard", "badges": three}),
                         " Badges earned: First Step, First Mastery and Week One.")

    def test_one_project_is_a_project_and_two_are_projects(self):
        # C440, the same label for projects: "New project open: A and B."
        opened = [{"id": "alg_proj_01", "title": "Order Matters"}, {"id": "alg_proj_02", "title": "Number Lines"}]
        self.assertEqual(quizflow._say_news({"kind": "standard", "projects_unlocked": opened[:1]}),
                         " New project open: Order Matters.")
        self.assertEqual(quizflow._say_news({"kind": "standard", "projects_unlocked": opened}),
                         " New projects open: Order Matters and Number Lines.")

    def test_a_project_opens_when_its_last_concept_completes(self):
        self.sit(quiz=standard_quiz("A"))
        reply = self.sit(cid=SECOND, quiz=standard_quiz("B"))
        self.assertEqual(reply["projects_unlocked"], [{"id": "alg_proj_01", "title": "Order Matters"}])
        self.assertIn("New project open: Order Matters.", reply["say"])
        again = self.sit(cid=SECOND, kind="review", quiz=choice_quiz("C 103", 5), now=later(days=6))
        self.assertEqual(again["projects_unlocked"], [])

    def test_badges_are_earned_once_and_saved(self):
        first = self.sit(quiz=standard_quiz("A"))
        ids = [badge["id"] for badge in first["badges"]]
        self.assertIn("perfect_quiz", ids)
        for badge in first["badges"]:
            self.assertEqual(badge["earned"], TODAY)
        self.assertEqual(self.saved()["badges"], self.state["badges"])
        second = self.sit(cid=SECOND, quiz=standard_quiz("B"))
        self.assertFalse(set(ids) & set(badge["id"] for badge in second["badges"]))
        record = store.load_quiz_record(self.home, first["quiz_id"])
        self.assertEqual(record["badges"], ids)


# --- figures and tolerance ----------------------------------------------------------------

class Figures(QuizCase):

    def quiz(self):
        quiz = standard_quiz("F")
        quiz[0] = dict(mc("What is the slope of the line shown?"), chart=LINE)
        return quiz

    def test_a_figure_is_drawn_for_the_learner(self):
        reply = self.new(quiz=self.quiz())
        path = "charts/%s-q1.svg" % reply["quiz_id"]
        self.assertIn(path, reply["dirty"])
        self.assertDirtyExists(reply)
        self.assertIn("<svg", self.read(path))
        figure = reply["questions"][0]["figure"]
        self.assertEqual(figure["path"], path)
        self.assertIn("| x | f |", figure["table"])
        self.assertIn("| 3 | 7 |", figure["table"])
        self.assertEqual(reply["warnings"], [same_place(7)])    # C398: the fixture's own, and no other
        self.assertNotIn("2*x", json.dumps(reply["questions"]), "the formula is not given away")
        self.assertNotIn("chart", reply["questions"][0])
        self.assertNotIn("figure", reply["questions"][1])
        self.assertEqual(store.read_pending(self.home)["public"], reply["questions"])

    def test_the_report_shows_the_figure(self):
        quiz = self.quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",)))
        reply = self.record(judgments_for(quiz))
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("![Figure for question 1](../../charts/%s-q1.svg)" % reply["quiz_id"], report)
        self.assertIn("| x | f |", report)
        self.assertEqual(reply["review"][0]["figure"]["path"], "charts/%s-q1.svg" % reply["quiz_id"])

    def test_discarding_removes_the_figure(self):
        started = self.new(quiz=self.quiz())
        path = "charts/%s-q1.svg" % started["quiz_id"]
        reply = quizflow.discard(self.home, self.state, START)
        self.assertEqual(sorted(reply["removed"]), sorted([path, "pending/quiz.json"]))
        self.assertFalse(self.exists(path))

    def test_an_expired_quiz_loses_its_figure_when_replaced(self):
        started = self.new(quiz=self.quiz())
        path = "charts/%s-q1.svg" % started["quiz_id"]
        reply = self.new(quiz=standard_quiz("B"), now=later(hours=C.PENDING_QUIZ_TTL_HOURS + 1))
        self.assertEqual(reply["removed"], [path])
        self.assertFalse(self.exists(path))

    def test_a_figure_that_cannot_be_drawn_stops_the_quiz(self):
        quiz = self.quiz()
        quiz[0]["chart"] = {"funcs": [{"expr": "2*x"}, {"expr": "sin(((x"}]}
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, quiz=quiz)
        self.assertIn("q1: chart:", error.message)
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertFalse(self.exists("charts"))

    def test_a_figure_with_nothing_on_it_stops_the_quiz(self):
        """C123: the curve lies outside the window the spec chose, so the frame would be empty."""
        quiz = self.quiz()
        quiz[0]["chart"] = {"funcs": [{"expr": "x+100"}], "domain": [0, 1], "range": [0, 1]}
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, quiz=quiz)
        self.assertIn("q1: chart: function 1 does not show", error.message)
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertFalse(self.exists("charts"))

    def test_a_figure_drawn_as_a_different_curve_is_named_in_a_warning(self):
        """C334: 440 waves in one plot come out as 40 smooth ones; the tutor is told."""
        quiz = self.quiz()
        quiz[0]["chart"] = {"funcs": [{"expr": "sin(2*pi*440*x)"}], "domain": [0, 1]}
        reply = self.new(quiz=varied(quiz))
        self.assertEqual(len(reply["warnings"]), 1)
        self.assertIn("q1: chart: function 1 changes too fast to be drawn", reply["warnings"][0])
        self.assertIn("charts/%s-q1.svg" % reply["quiz_id"], reply["dirty"])

    def test_a_data_figure_lists_every_row(self):
        """C121: the table is all a learner has where the picture cannot be shown."""
        quiz = self.quiz()
        points = [[1, 2], [2, 3], [3, 5], [4, 9.0001], [5, 9.0003], [6, 3], [7, 2], [8, 1]]
        quiz[0]["chart"] = {"kind": "line", "data": [{"points": points}]}
        table = self.new(quiz=quiz)["questions"][0]["figure"]["table"]
        self.assertIn("| 4 | 9.0001 |", table)
        self.assertIn("| 5 | 9.0003 |", table)
        self.assertNotIn("rows shown", table)

    def test_the_same_prompt_over_a_new_figure_is_not_stale(self):
        quiz = self.quiz()
        self.sit(quiz=quiz)
        other = standard_quiz("G 107")       # fresh questions, but q1's prompt is the same over a new line
        other[0] = dict(mc("What is the slope of the line shown?"), chart=LINE)
        other[0]["chart"] = dict(LINE, funcs=[{"expr": "3*x - 2", "label": "f"}])
        self.assertEqual(self.new(quiz=other, now=later(days=6))["n"], 10)


class Tolerance(QuizCase):

    def quiz(self):
        quiz = standard_quiz("T")
        quiz[5] = dict(fib("g = ____ m/s^2"), blanks=["9.81"], tolerance=0.01,
                       common_wrong=[{"answer": "-9.81", "misconception": "sign_of_g"}])
        quiz[6] = dict(fib("Simplify 2x + 1 + 0 = ____"), blanks=["2x+1"],
                       common_wrong=[{"answer": "2x-1", "misconception": "sign_slip"}])
        return quiz

    def test_answers_within_the_tolerance_are_right(self):
        quiz = self.quiz()
        self.new(quiz=quiz)
        answers = answers_for(quiz)
        answers["answers"]["q6"] = "9.8"
        answers["answers"]["q7"] = "2x - 1"
        reply = self.submit(answers)
        self.assertIn("q6", reply["auto_correct"])
        judged = {item["id"]: item for item in reply["to_judge"]}
        # A text answer the checker cannot read keeps the misconception it matched.
        self.assertEqual(judged["q7"]["misconception"], "sign_slip")

    def test_the_tutor_sees_the_tolerance(self):
        quiz = self.quiz()
        self.new(quiz=quiz)
        answers = answers_for(quiz)
        answers["answers"]["q6"] = "-9.8"
        reply = self.submit(answers)
        verify = {item["id"]: item for item in reply["to_verify"]}
        self.assertEqual(verify["q6"]["key"], "9.81 (within 1%)")
        self.assertEqual(verify["q6"]["tolerance"], 0.01)
        self.assertEqual(verify["q6"]["misconception"], "sign_of_g")
        answers["answers"]["q6"] = "about ten"
        judged = {item["id"]: item for item in self.submit(answers)["to_judge"]}
        self.assertEqual(judged["q6"]["tolerance"], 0.01)
        self.assertEqual(judged["q6"]["accepted"], ["9.81"])

    def test_physics_quizzes_are_warned_about_numbers_without_a_tolerance(self):
        # The algebra under mech_001 is placed: a test-out vouches only for its own subject.
        self.set_rows({cid: {"seeded": True, "mastery": C.SEED_MASTERY}
                       for cid in CUR.ancestors(PHYSICS) if CUR.domain(cid) == "algebra"})
        quiz = choice_quiz("P", 7, 2) + [fib("v = ____ m/s")]
        reply = self.new(cid=PHYSICS, kind="testout", quiz=quiz)
        warnings = apart_from_same_place(reply["warnings"], 7)      # C398: the fixture's own
        self.assertEqual(len(warnings), 1)
        self.assertIn('q8: blank "%s" has no "tolerance": if this is a measured quantity' % KEY_NUMBER, warnings[0])
        quizflow.discard(self.home, self.state, START)
        quiz[-1]["tolerance"] = 0.02
        self.assertEqual(self.new(cid=PHYSICS, kind="testout", quiz=quiz)["warnings"], [same_place(7)])
        quizflow.discard(self.home, self.state, START)
        self.assertEqual(self.new(cid="alg_010", kind="testout", quiz=choice_quiz("Q", 7, 2) + [fib("x = ____")])
                         ["warnings"], [same_place(7)], "algebra answers are exact")


# --- the check ------------------------------------------------------------------------------

class Check(QuizCase):

    def setUp(self):
        super().setUp()
        placed = {"seeded": True, "seeded_by": "placement", "mastery": C.SEED_MASTERY, "due": day(60),
                  "last_correct": day(-10)}
        self.set_rows({"alg_001": placed, "alg_002": placed, "alg_003": placed})

    def test_a_check_is_only_for_a_placed_concept_never_quizzed(self):
        error = self.assertRaisesCode("E_NOT_PLACED", self.new, cid="alg_004", kind="check", quiz=choice_quiz("C", 6, 1))
        self.assertEqual(error.fix, "Use --kind standard.")
        self.sit(cid="alg_002", kind="check", quiz=choice_quiz("C", 6, 1))
        # A refresher on a placed topic: the short check is its next quiz, not a review or a full quiz.
        error = self.assertRaisesCode("E_NOT_ATTEMPTED", self.new, cid="alg_003", kind="review",
                                      quiz=choice_quiz("R", 5, 1))
        self.assertEqual(error.fix, "Use --kind check (6 questions).")
        self.assertRaisesCode("E_NOT_PLACED", self.new, cid="alg_002", kind="check", quiz=choice_quiz("D", 6, 1))

    def test_a_check_asks_six_questions_and_at_most_one_transfer(self):
        self.assertRaisesCode("E_BAD_QUIZ", self.new, cid="alg_003", kind="check", quiz=choice_quiz("C", 5, 1))
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, cid="alg_003", kind="check",
                                      quiz=choice_quiz("C", 6, 2))
        self.assertIn("at most 1 transfer", error.message)

    def test_a_check_that_holds(self):
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1), wrong=("q1",))
        self.assertEqual(reply["score"]["correct"], 5)
        row = self.row("alg_003")
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(len(row["window"]), 6)
        self.assertEqual(row["recent"], [{"date": TODAY, "kind": "check", "percent": 83,
                                          "quiz_id": reply["quiz_id"], "passed": True}])
        self.assertEqual(row["completed_on"], TODAY)
        self.assertEqual(reply["mastery"]["status_before"], "completed")
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(reply["gate"]["cleared"], True)
        self.assertEqual(reply["gate"]["newly"], True, "checked for the first time")
        self.assertEqual(reply["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_003"},
                                       {"amount": C.MASTERED_XP, "reason": "mastered:alg_003"}])
        self.assertTrue(reply["say"].startswith("5 of 6 right - Variables and Expressions holds up, so "
                                                "placement was right about it. Variables and Expressions comes "
                                                "back for review on "), reply["say"])
        self.assertNotIn("relocked", reply)

    def test_a_check_that_does_not_hold_locks_what_builds_on_it(self):
        before = session.statuses(self.state, CUR, START.date())
        self.assertEqual(before["alg_004"]["status"], "available")
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1), wrong=("q1", "q2"))
        self.assertEqual(reply["mastery"]["status_after"], "in_progress")
        self.assertEqual(reply["gate"]["cleared"], False)
        self.assertEqual([item["id"] for item in reply["relocked"]], ["alg_004", "alg_005"])
        self.assertIs(reply["retry"]["available"], False, "a check that did not hold up needs a lesson")
        self.assertEqual(reply["say"].split(" Badge earned:")[0],
                         "4 of 6 right - Variables and Expressions needs some work: placement counted it as "
                         "known, but this check says otherwise. You'll want Variables and Expressions first, "
                         "because Properties of Operations and Combining Like Terms build on it, though you "
                         "can go straight on if you'd rather. If we stop here, Variables and Expressions comes "
                         "back as a lesson next time.")
        self.assertNotIn("retry", reply["say"])
        self.assertEqual(reply["xp"], [], "no review XP for a check that was not passed")
        self.assertEqual(session.status(self.state, CUR, "alg_004", START.date())["status"], "locked")

    def test_after_a_failed_check_next_up_names_its_lesson_not_a_retry(self):
        # A check has no retry (its reply says so): the placed concept it showed was never
        # learned needs its first lesson, so next_up names that, as the plan will show it.
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1), wrong=("q1", "q2"))
        self.assertEqual(session.build(self.state, CUR, START.date())["queue"], [],
                         "nothing else is open today in this small course")
        self.assertIs(reply["retry"]["available"], False)
        nxt = reply["next_up"]
        self.assertEqual((nxt["kind"], nxt["id"], nxt["on"]), ("relearn", "alg_003", day(1)))
        self.assertIs(nxt["after_check"], True)
        self.assertIn("its check showed it was never learned", nxt["why"])
        self.assertIn("comes back as a lesson next time", reply["say"])
        # A learner who wants another quiz now may still take one (there is no daily limit);
        # after it, the concept comes back tomorrow.
        retried = self.sit(cid="alg_003", kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"))
        self.assertIs(retried["retry"]["available"], False)
        nxt = retried["next_up"]
        self.assertEqual((nxt["id"], nxt["on"]), ("alg_003", day(1)))
        self.assertIn(nxt["kind"], ("review", "relearn"))
        self.assertIn("comes back tomorrow", nxt["why"])

    def test_a_failed_check_names_no_retry_anywhere(self):
        # C382: the quiz reply, its next_up and the resume line (`status` and the dashboard
        # print it) agree, with the lesson never given and with it already given.
        for taught in (False, True):
            with self.subTest(taught=taught):
                self.setUp()
                if taught:
                    self.set_rows({"alg_003": {"lesson_started": day(-2), "lesson_done": day(-2)}})
                reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1),
                                 wrong=("q1", "q2", "q3", "q4", "q5", "q6"))
                self.assertIs(reply["retry"]["available"], False)
                self.assertEqual((reply["next_up"]["id"], reply["next_up"]["kind"]), ("alg_003", "relearn"))
                self.assertEqual(reply["next_up"].get("after_check"), None if taught else True)
                self.assertNotIn("retry", reply["say"])
                resume = session.resume(self.state, CUR, START.date())
                self.assertEqual((resume["id"], resume["step"]), ("alg_003", "review"))
                self.assertNotIn("retry is still available", resume["reason"])
                self.assertIs(session.retry_available(self.state, CUR, "alg_003", START.date()), False)
        self.assertIn("comes back next time, re-taught before it is quizzed again", reply["say"])

    def test_a_check_one_answer_short_is_not_a_failed_check(self):
        # C087: six right answers, one set aside as a repeat: "5 of 5 right" was reported as
        # "needs some work ... this check says otherwise", with no retry and a lesson queued.
        quiz = choice_quiz("C", 6, 1)
        self.new(cid="alg_003", kind="check", quiz=quiz)
        self.submit(answers_for(quiz))
        reply = self.record({"judgments": {"q2": {"set_aside": "repeat"}}})
        self.assertEqual(reply["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertEqual((reply["passed"], reply["gate"]["cleared"]), (True, False))
        self.assertEqual([item["id"] for item in reply["relocked"]], ["alg_004", "alg_005"])
        self.assertEqual((reply["retry"]["available"], reply["retry"]["can_complete"]), (True, True))
        self.assertEqual((reply["next_up"]["id"], reply["next_up"]["kind"]), ("alg_003", "retry"))
        # C440: this split on " Badge earned:", the label two badges were once named under.
        self.assertEqual(reply["say"].split(" Badges earned:")[0],
                         "5 of 5 right - nothing here says placement was wrong about Variables and "
                         "Expressions, but with the repeated question set aside the check is 1 answer short "
                         "of the 6 it takes to count it as complete. A short 4-question retry is available "
                         "now if you'd like another go: 4 of 4 on it would complete Variables and "
                         "Expressions. Variables and Expressions also comes back for a short review "
                         "tomorrow. Until then Properties of Operations and Combining Like Terms wait.")
        self.assertIs(session.failed_check(self.row("alg_003")), False)
        tomorrow = session.build(self.state, CUR, day(1))["queue"][0]
        self.assertEqual((tomorrow["id"], tomorrow["kind"], tomorrow["refresh"]), ("alg_003", "review", False))
        retried = self.sit(cid="alg_003", kind="retry", quiz=choice_quiz("R 118", 4, 0))
        self.assertEqual(retried["gate"], {"cleared": True, "newly": True, "mastery": 1.0})
        self.assertEqual([item["id"] for item in retried["unlocked"]], ["alg_004", "alg_005"])

    def test_a_check_one_answer_short_for_a_wrong_key_says_so(self):
        # C037: the same check with the question left out because its key was wrong: the
        # sentence must not call it a repeated question.
        quiz = choice_quiz("C", 6, 1)
        self.new(cid="alg_003", kind="check", quiz=quiz)
        self.submit(answers_for(quiz))
        reply = self.record({"judgments": {"q2": {"set_aside": "invalid"}}})
        self.assertEqual(reply["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertEqual((reply["passed"], reply["gate"]["cleared"]), (True, False))
        self.assertTrue(reply["say"].startswith(
            "5 of 5 right - nothing here says placement was wrong about Variables and Expressions, but with "
            "the question whose answer key was wrong set aside the check is 1 answer short of the 6 it takes "
            "to count it as complete."), reply["say"])
        self.assertNotIn("repeated", reply["say"])

    def test_a_check_that_holds_leaves_what_it_unlocked_next(self):
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1))
        self.assertEqual(reply["next_up"]["kind"], "new")
        self.assertIn("alg_003", CUR.prereqs(reply["next_up"]["id"]))

    def test_a_check_names_the_test_out_that_placed_the_concept(self):
        self.set_rows({"alg_003": {"seeded_by": "q-20261218-150000-alg_010"}})
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1))
        self.assertIn("so the Solving One-Variable Linear Equations test-out on Friday, December 18 was "
                      "right about it.", reply["say"])

    def test_a_test_out_whose_title_begins_with_the_is_named_with_one_article(self):
        # C440: "so the The Coordinate Plane test-out on Friday, December 18 was right".
        self.assertEqual(CUR.meta("alg_019")["title"], "The Coordinate Plane")
        self.set_rows({"alg_003": {"seeded_by": "q-20261218-150000-alg_019"}})
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1))
        self.assertIn("so the Coordinate Plane test-out on Friday, December 18 was right about it.", reply["say"])
        self.assertNotIn("the The", reply["say"])

    def test_a_check_of_a_row_that_does_not_say_who_placed_it(self):
        row = store.row(self.state, "alg_003")
        del row["seeded_by"]
        store.set_row(self.state, "alg_003", row)
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1), wrong=("q1", "q2"))
        self.assertIn("placement or a test-out counted it as known", reply["say"])

    def test_a_failed_check_under_a_lesson_begun_says_what_comes_next_time(self):
        self.set_rows({"alg_004": {"lesson_started": day(-1)}})
        reply = self.sit(cid="alg_003", kind="check", quiz=choice_quiz("C", 6, 1), wrong=("q1", "q2"))
        self.assertTrue(reply["say"].split(" Badge earned:")[0].endswith(
            "If we stop here, Variables and Expressions comes back as a lesson next time. Next time: a short "
            "lesson on Variables and Expressions first, then the quiz on Properties of Operations you "
            "started."), reply["say"])


class SayingWhenAndWhatNext(QuizCase):

    def test_days_are_named_in_english(self):
        today = START.date()
        self.assertEqual([quizflow._when(day(n), today) for n in (0, 1, -1)], ["today", "tomorrow", "yesterday"])
        self.assertEqual(quizflow._when(day(6), today), "on Sunday, December 27")
        self.assertEqual(quizflow._when(day(400), today), "on Tuesday, January 25, 2028")

    def test_the_next_sentence_names_the_item_and_its_day(self):
        item = {"id": "alg_004", "title": "Properties of Operations", "kind": "new"}
        self.assertEqual(quizflow._next_sentence(item, START.date()), " Next: a lesson on Properties of Operations.")
        self.assertEqual(quizflow._next_sentence(dict(item, kind="review", on=day(2)), START.date()),
                         " Next: a review of Properties of Operations, on Wednesday, December 23.")
        self.assertEqual(quizflow._next_sentence(None, START.date()), "")

# --- test-out on a capstone, placement taken later -------------------------------------------

class CapstoneTestOut(QuizCase):

    def test_a_pass_places_the_whole_subject(self):
        self.sit(quiz=standard_quiz("A"))                  # started work is never credited
        expected = placement.subject_credit_ids(self.state, CUR, CAPSTONE)
        self.assertNotIn(FIRST, expected)
        self.assertNotIn(CAPSTONE, expected)
        reply = self.sit(cid=CAPSTONE, kind="testout", quiz=choice_quiz("T", 10, 2), wrong=("q1",))
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["credited"], {"n": len(expected), "by_domain": {"algebra": len(expected)}})
        for cid in expected:
            row = self.row(cid)
            self.assertEqual((row["seeded"], row["attempts"]), (True, 0), cid)
        self.assertEqual(self.row(FIRST)["attempts"], 1)
        self.assertEqual(self.row(CAPSTONE)["attempts"], 1)
        self.assertIn("%d concepts are now marked as placed (not yet verified by a quiz), all in Algebra."
                      % len(expected), reply["say"])
        for cid in expected:
            self.assertEqual(self.row(cid)["seeded_by"], reply["quiz_id"], "the test-out that placed it")
        opened = [item["id"] for item in reply["unlocked"]]
        self.assertIn("trig_001", opened)
        self.assertIn(PHYSICS, opened)
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertEqual(record["credited"], reply["credited"])
        self.assertEqual(record["subject_credit"], "algebra")
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])

    def test_a_credit_across_subjects_names_each_subject(self):
        expected = placement.subject_credit_ids(self.state, CUR, "trig_010")
        by_domain = {}
        for cid in expected:
            by_domain[CUR.domain(cid)] = by_domain.get(CUR.domain(cid), 0) + 1
        self.assertEqual(set(by_domain), {"algebra", "trigonometry"})
        reply = self.sit(cid="trig_010", kind="testout", quiz=choice_quiz("T", 10, 2))
        self.assertIn("%d concepts are now marked as placed (not yet verified by a quiz): %d in Algebra and %d "
                      "in Trigonometry." % (len(expected), by_domain["algebra"], by_domain["trigonometry"]),
                      reply["say"])

    def test_a_learner_holding_the_earlier_subject_hears_only_the_capstones_subject(self):
        self.set_rows({cid: completed_row() for cid in CUR.domain_concepts("algebra")})
        expected = placement.subject_credit_ids(self.state, CUR, "trig_010")
        reply = self.sit(cid="trig_010", kind="testout", quiz=choice_quiz("T", 10, 2))
        self.assertIn("%d concepts are now marked as placed (not yet verified by a quiz), all in Trigonometry."
                      % len(expected), reply["say"])
        self.assertNotIn("in Algebra", reply["say"])

    def test_a_wrong_answer_on_a_question_naming_its_concept_is_kept_on_that_concept(self):
        quiz = choice_quiz("T", 10, 2)
        quiz[0] = dict(quiz[0], concept_id="alg_004")
        reply = self.sit(cid=CAPSTONE, kind="testout", quiz=quiz, wrong=("q1",))
        self.assertIs(reply["passed"], True)
        self.assertEqual([mistake["q"] for mistake in self.row("alg_004")["mistakes"]], ["T item 1"])
        self.assertEqual(self.row(CAPSTONE)["mistakes"], [], "the capstone keeps only its own questions' mistakes")
        # 1.20.0: the pass does not place the topic it showed to be missing, and the learner hears that.
        self.assertIs(self.row("alg_004")["seeded"], False)
        self.assertEqual(reply["credited"]["n"], len(CUR.domain_concepts("algebra")) - 2)
        self.assertIn("Answered wrong, so not placed: %s. It comes up as a lesson in the usual order, or next "
                      "if you ask. If a miss was only a slip, a short test-out on that topic settles it."
                      % CUR.meta("alg_004")["title"], reply["say"])
        self.assertNotIn("Subject bonus for Algebra:", reply["say"], "it comes with the topic still to learn")
        # What the reply offers is accepted the same day.
        again = self.sit(cid="alg_004", kind="testout", quiz=choice_quiz("Slip 300", 8, 2))
        self.assertIs(again["passed"], True)
        self.assertGreaterEqual(self.row("alg_004")["mastery"], C.GATE)

    def test_a_miss_on_a_topic_placed_before_is_named_too(self):
        # The starting check had placed it: the pass left it counted as known, and the reply said nothing.
        row = dict(store.row(self.state, "alg_004"), seeded=True, seeded_by="placement", mastery=0.85)
        store.set_row(self.state, "alg_004", row)
        quiz = choice_quiz("T", 10, 2)
        quiz[0] = dict(quiz[0], concept_id="alg_004")
        reply = self.sit(cid=CAPSTONE, kind="testout", quiz=quiz, wrong=("q1",))
        self.assertIn("Answered wrong, though already counted as known: %s. Ask for a lesson or a short check "
                      "on it to make sure." % CUR.meta("alg_004")["title"], reply["say"])
        self.assertNotIn("so not placed", reply["say"])

    def test_a_slip_is_offered_a_test_out_only_where_one_is_open(self):
        # The first topic of trigonometry rests on the topic of algebra missed beside it.
        quiz = choice_quiz("T", 10, 2)
        quiz[0], quiz[1] = dict(quiz[0], concept_id="alg_002"), dict(quiz[1], concept_id="trig_001")
        reply = self.sit(cid="trig_010", kind="testout", quiz=quiz, wrong=("q1", "q2"))
        self.assertIs(reply["passed"], True)
        self.assertIn("Answered wrong, so not placed: %s and %s. They come up as lessons in the usual order, "
                      "or next if you ask." % (CUR.meta("alg_002")["title"], CUR.meta("trig_001")["title"]),
                      reply["say"])
        self.assertNotIn("a short test-out on that topic", reply["say"])
        self.assertRaisesCode("E_TESTOUT_TOO_FAR", self.new, cid="trig_001", kind="testout",
                              quiz=choice_quiz("U", 8, 2))

    def test_a_test_out_already_passed_is_not_offered_for_the_topic_missed_on_it(self):
        # The first topic of trigonometry rests on the topic missed.
        quiz = choice_quiz("T", 10, 2)
        quiz[0] = dict(quiz[0], concept_id="alg_002")
        self.sit(cid=CAPSTONE, kind="testout", quiz=quiz, wrong=("q1",))
        error = self.assertRaisesCode("E_TESTOUT_TOO_FAR", self.new, cid="trig_001", kind="testout",
                                      quiz=choice_quiz("U", 8, 2))
        self.assertIn("Teach, review or test out of %s first;" % CUR.meta("alg_002")["title"], error.fix)
        self.assertNotIn(CAPSTONE, session.testout_offer(self.state, CUR, "trig_001", TODAY))
        got = brief.build(self.state, CUR, "trig_001", "explain", TODAY)
        self.assertEqual([item["clear_with"] for item in got["learner"]["blocked_by"]], ["a lesson"])
        self.assertNotIn("testouts", got["route"])

    def test_a_few_missing_topics_are_named_beside_the_subjects_test_out(self):
        # One missing topic of algebra sent a learner far along to a test-out on all of algebra.
        need = [cid for cid in CUR.ancestors("trig_001") if CUR.domain(cid) == "algebra"]
        self.set_rows({cid: completed_row() for cid in need[1:]})
        error = self.assertRaisesCode("E_TESTOUT_TOO_FAR", self.new, cid="trig_001", kind="testout",
                                      quiz=choice_quiz("U", 8, 2))
        self.assertIn("Teach, review or test out of %s first, or place Algebra with its capstone's test-out (quiz new %s"
                      % (CUR.meta(need[0])["title"], CAPSTONE), error.fix)
        # "I already know this" asks the brief first, and a locked lesson its own refusal: the same words.
        advice = error.fix.split(";")[0]
        note = brief.build(self.state, CUR, "trig_001", "testout", TODAY)["plan"]["notes"][0]
        self.assertIn(advice, note)
        self.assertIn(advice, session.testout_offer(self.state, CUR, "trig_001", TODAY))
        # With many missing, a list of them helps nobody: the subject's own test-out alone.
        far = [cid for cid in CUR.ids() if CUR.kind(cid) != "capstone" and CUR.domain(cid) != "algebra"
               and sum(CUR.domain(aid) == "algebra" for aid in CUR.ancestors(cid)) > session.NAMES_SAID_MAX][0]
        self.assertIn(" yet. Place Algebra with its capstone's test-out (quiz new %s" % CAPSTONE,
                      session.testout_offer(self.state, CUR, far, TODAY))
        # Algebra that was learned and is long overdue is reviewed: its test-out credits only what is new.
        learned = [aid for aid in CUR.ancestors(far) if CUR.domain(aid) == "algebra"]
        state = copy.deepcopy(self.state)
        for cid in learned:
            store.set_row(state, cid, dict(store.row(state, cid), **completed_row(due="2026-11-01")))
        self.assertIn(" yet. Teach, review or test out of ", session.testout_offer(state, CUR, far, TODAY))
        # A test-out that was not passed today or lately is not offered while it is closed.
        state = copy.deepcopy(self.state)
        store.set_row(state, CAPSTONE, dict(store.row(state, CAPSTONE), quiz_ids=["q-1"],
                                            testouts={"date": TODAY, "n": 1}))
        self.assertNotIn(CAPSTONE, session.testout_offer(state, CUR, far, TODAY))

    def test_a_question_may_name_only_a_concept_the_test_out_covers(self):
        quiz = choice_quiz("T", 10, 2)
        quiz[0] = dict(quiz[0], concept_id="trig_001")
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, cid=CAPSTONE, kind="testout", quiz=quiz)
        self.assertIn("trig_001 is not a concept this test-out covers", error.message)

    def test_a_short_capstone_test_out_is_warned_about(self):
        # Each question names the concept it tests, spread over the subject's three modules:
        # a test-out whose questions name none, or sit in one module, draws its own warning.
        spread = ["alg_001", "alg_006", "alg_019"]

        def tagged(n):
            return [dict(question, concept_id=spread[index % 3])
                    for index, question in enumerate(choice_quiz("T", n, 2))]

        reply = self.new(cid=CAPSTONE, kind="testout", quiz=tagged(8))
        warnings = apart_from_same_place(reply["warnings"], 8)      # C398: the fixture's own
        self.assertEqual(len(warnings), 1)
        self.assertIn("places the whole subject", warnings[0])
        quizflow.discard(self.home, self.state, START)
        self.assertEqual(self.new(cid=CAPSTONE, kind="testout", quiz=tagged(10))["warnings"], [same_place(10)])

    def test_an_ordinary_test_out_reports_what_it_credited(self):
        reply = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2))
        self.assertEqual(reply["credited"], {"n": 7, "by_domain": {"algebra": 7}})
        self.assertEqual(reply["seeded"], 7)

    def test_the_brief_counts_what_a_pass_places_as_the_quiz_flow_places_it(self):
        # C028: what a pass on one concept's test-out places was worked out twice, by the
        # brief and by the quiz flow. Both ask placement.concept_credit_ids: a lesson begun
        # and a concept already quizzed are left alone by both.
        self.sit(quiz=standard_quiz("A"))                          # alg_001 quizzed
        self.set_rows({"alg_003": {"lesson_started": day(-1)}})    # a lesson begun
        expected = placement.concept_credit_ids(self.state, CUR, "alg_010")
        self.assertEqual(sorted(expected), ["alg_002", "alg_005", "alg_006", "alg_007", "alg_008"])
        notes = brief.build(self.state, CUR, "alg_010", "testout", START.date(), home=self.home)["plan"]["notes"]
        self.assertIn("A pass (80% or more) also marks 5 unstarted prerequisites as placed, unverified.", notes)
        reply = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2))
        self.assertEqual(reply["credited"]["n"], len(expected))
        self.assertEqual(sorted(cid for cid in CUR.ids() if self.row(cid)["seeded"]), sorted(expected))
        self.assertIs(self.row("alg_003")["seeded"], False)


class OneStatementOfAPass(QuizCase):
    """C028: what a pass is was compared with the passing score in the schedule and again in
    the quiz flow. Both ask sm2.is_pass, so every account of one quiz gives the same answer."""

    def accounts(self, reply):
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        row = self.row()
        return {"reply": reply["passed"], "record": record["passed"],
                "review": quizflow.review(self.home, reply["quiz_id"], CUR)["passed"],
                "recent": session.quiz_passed(row["recent"][0]), "last": session.last_quiz_passed(row),
                "streak": row["streak"] > 0, "report": " - Pass\n" in report}

    def test_every_account_of_a_quiz_at_the_passing_score_says_a_pass(self):
        reply = self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2"))
        self.assertEqual(reply["score"]["percent"], 80)
        self.assertEqual(set(self.accounts(reply).values()), {True}, self.accounts(reply))

    def test_every_account_of_a_quiz_under_the_passing_score_says_no_pass(self):
        reply = self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2", "q3"))
        self.assertEqual(reply["score"]["percent"], 70)
        self.assertEqual(set(self.accounts(reply).values()), {False}, self.accounts(reply))

    def test_every_account_follows_the_one_function(self):
        # Ten of ten, with the one function answering "not a pass": no account says a pass.
        with mock.patch.object(sm2, "is_pass", return_value=False):
            reply = self.sit(quiz=standard_quiz("A"))
            accounts = self.accounts(reply)
        self.assertEqual(reply["score"]["percent"], 100)
        self.assertEqual(set(accounts.values()), {False}, accounts)


class TestOutsCountedOnce(QuizCase):
    """C028: how many test-outs a concept has had today was counted twice. The plan read the
    row's `testouts` counter or its `recent` quizzes, whichever said more; `quiz new` read the
    counter alone. Both ask session.counted_today, so the plan never leaves out a test-out
    that `quiz new` would take, nor offers one it would refuse."""

    CID = "alg_010"

    def ask(self):
        self.state["requests"] = [{"id": self.CID, "kind": "testout", "date": TODAY}]
        store.commit(self.home, self.state, "test_setup", {}, START)

    def planned_testouts(self, now=START):
        built = session.build(self.state, CUR, now.date())
        return [item["id"] for item in built["queue"] if item["kind"] == "testout"]

    def test_the_plan_and_quiz_new_agree_when_only_the_rows_quizzes_remember_the_test_out(self):
        self.ask()
        self.assertEqual(self.planned_testouts(), [self.CID], "open before any test-out")
        self.set_rows({self.CID: {"recent": [{"date": TODAY, "kind": "testout", "percent": 50, "passed": False}]}})
        row = self.row(self.CID)
        self.assertIsNone(row.get("testouts"), "no counter: only `recent` remembers it")
        self.assertEqual(session.counted_today(row, session.TESTOUT_KIND, START.date()), C.TESTOUTS_PER_DAY)
        self.assertEqual(self.planned_testouts(), [], "the plan holds no test-out on it today")
        error = self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.CID, kind="testout",
                                      quiz=choice_quiz("T", 8, 2))
        self.assertIn("was already tested out of today", error.message)
        # The next day both count none.
        self.assertEqual(session.counted_today(row, session.TESTOUT_KIND, later(days=1).date()), 0)
        self.assertEqual(self.planned_testouts(later(days=1)), [self.CID])
        self.new(cid=self.CID, kind="testout", quiz=choice_quiz("T", 8, 2), now=later(days=1))

    def test_the_plan_and_quiz_new_agree_when_only_the_counter_remembers_it(self):
        self.ask()
        self.set_rows({self.CID: {"testouts": {"date": TODAY, "n": 1}, "quiz_ids": ["q-20261221-140000-alg_010"]}})
        self.assertEqual(session.counted_today(self.row(self.CID), session.TESTOUT_KIND, START.date()), 1)
        self.assertEqual(self.planned_testouts(), [])
        self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.CID, kind="testout",
                              quiz=choice_quiz("T", 8, 2))

    def test_quiz_new_and_the_plan_follow_the_one_count(self):
        # With the one function saying the day's test-outs are used, both refuse a concept
        # whose row remembers none; with it saying none, both take one the row remembers.
        self.ask()
        with mock.patch.object(session, "counted_today", return_value=C.TESTOUTS_PER_DAY):
            self.assertEqual(self.planned_testouts(), [])
            self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.CID, kind="testout",
                                  quiz=choice_quiz("T", 8, 2))
        self.set_rows({self.CID: {"recent": [{"date": TODAY, "kind": "testout", "percent": 50, "passed": False}]}})
        with mock.patch.object(session, "counted_today", return_value=0):
            self.assertEqual(self.planned_testouts(), [self.CID])
            self.new(cid=self.CID, kind="testout", quiz=choice_quiz("T", 8, 2))

    def test_a_test_out_that_was_sat_counts_once_for_both(self):
        self.ask()
        self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2", "q3"))
        row = self.row(self.CID)
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1})
        self.assertEqual(session.counted_today(row, session.TESTOUT_KIND, START.date()), 1)
        self.assertEqual(self.planned_testouts(), [])
        self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.CID, kind="testout",
                              quiz=choice_quiz("U 119", 8, 2))


class TestOutBeforePlacement(QuizCase):
    placed = False

    def test_a_capstone_test_out_passed_before_placement_finishes_onboarding(self):
        self.assertFalse(self.state["onboarding"]["complete"])
        reply = self.sit(cid=CAPSTONE, kind="testout", quiz=choice_quiz("T", 10, 2))
        self.assertIs(reply["passed"], True)
        self.assertEqual(self.state["onboarding"], {"complete": True, "placement": {
            "date": TODAY, "correct": 0, "total": 0, "passed": [], "rung": 0, "seeded": reply["seeded"],
            "skipped": True, "by_testout": reply["quiz_id"]}})
        self.assertEqual(self.saved()["onboarding"], self.state["onboarding"])
        self.assertIs(placement.placed(self.state), False, "a placement can still be taken later")


class LatePlacement(QuizCase):
    placed = False

    def placement_quiz(self):
        return [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]

    def test_placement_may_be_taken_after_a_skip_and_only_adds(self):
        placement.skip(self.home, self.state, CUR, START)
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))          # FIRST quizzed, not complete
        quiz = self.placement_quiz()
        started = self.new(cid=None, kind="placement", quiz=quiz)
        self.assertEqual(started["title"], "Placement check")
        self.submit(answers_for(quiz, wrong=("q3", "q4", "q5", "q6")))
        reply = self.record(None)
        self.assertGreater(reply["seeded"], 0)
        self.assertIs(self.row(FIRST)["seeded"], False, "quiz history is never overwritten")
        self.assertEqual(self.row(FIRST)["attempts"], 1)
        self.assertIs(self.row("alg_010")["seeded"], True)
        error = self.assertRaisesCode("E_ALREADY_PLACED", self.new, cid=None, kind="placement",
                                      quiz=self.placement_quiz())
        self.assertIn("capstone", error.fix)


# --- mixed sheets ---------------------------------------------------------------------------

class AdviceAfterTwoMisses(SheetCase):
    """The quiz result never implies the learner has to stop for the day, and after the
    second miss in a row on a concept the same day it carries the advice itself (a different
    angle, a break, or something else for a while), leaving the choice to the learner."""

    ADVICE = ("two misses on %s today" % FIRST_TITLE, "different angle", "take a break",
              "switch to something else", "Your choice", "another quiz now is fine too",
              "fresh questions")

    def assertNeverSaysStop(self, say):
        # The review that comes back later is "also", never the only way on.
        self.assertIn("also comes back", say)
        self.assertEqual(say.count("comes back"), say.count("also comes back"), say)
        for words in ("for today", "come back tomorrow", "that's it", "no more"):
            self.assertNotIn(words, say)

    def test_a_first_miss_offers_the_retry_now_and_no_advice(self):
        reply = self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2", "q3", "q4", "q5"))
        self.assertIs(reply["passed"], False)
        self.assertNotIn("missed_twice_today", reply)
        self.assertIn("4-question retry (one of them using the idea in a new setting) is available now",
                      reply["say"])
        self.assertNotIn("two misses", reply["say"])
        self.assertNeverSaysStop(reply["say"])

    def test_the_second_miss_the_same_day_carries_the_advice_in_the_result(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2", "q3", "q4", "q5"))
        second = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"),
                          now=later(minutes=10))
        self.assertIs(second["missed_twice_today"], True)
        for words in self.ADVICE:
            self.assertIn(words, second["say"])
        self.assertNeverSaysStop(second["say"])
        # advice, not a lock: a third quiz is accepted
        self.assertEqual(self.new(kind="retry", quiz=choice_quiz("Q 117", 4, 0), now=later(minutes=20))["kind"],
                         "retry")

    def test_a_pass_that_does_not_complete_never_says_stop(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        retry = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1",), now=later(minutes=10))
        self.assertIs(retry["retry"]["available"], False)
        self.assertNotIn("missed_twice_today", retry)
        self.assertIn("Another quiz now is fine if you'd like one", retry["say"])
        self.assertNeverSaysStop(retry["say"])

    def test_no_advice_after_a_pass_in_between_or_a_miss_on_another_day(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2", "q3", "q4", "q5"))
        nextday = self.sit(kind="review", quiz=choice_quiz("V 122", 5), wrong=("q1", "q2", "q3"),
                           now=later(days=1))
        self.assertIs(nextday["passed"], False)
        self.assertNotIn("missed_twice_today", nextday, "the first miss was yesterday")
        self.assertNotIn("two misses", nextday["say"])
        self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), now=later(days=1, minutes=10))      # a pass
        third = self.sit(kind="review", quiz=choice_quiz("W 123", 5), wrong=("q1", "q2", "q3"),
                         now=later(days=1, minutes=20))
        self.assertNotIn("missed_twice_today", third, "a pass came in between")
        self.assertNotIn("two misses", third["say"])

    def test_a_missed_mixed_share_then_a_missed_quiz_the_same_day_brings_the_advice(self):
        # A share of a mixed sheet counts by its "passed" mark, as in the brief.
        due = ["alg_001", "alg_002", "alg_003", "alg_019"]
        self.set_rows({cid: completed_row(due=day(0), recent=recent_pass()) for cid in due})
        planned = [item["id"] for item in self.plan("mixed")["concepts"]]
        weak = planned[0]
        _started, _quiz, sheet_reply = self.sit_sheet("mixed", planned, 3, wrong=("q1", "q2"))
        self.assertTrue(all("missed_twice_today" not in item for item in sheet_reply["concepts"]))
        reply = self.sit(cid=weak, kind="retry", quiz=choice_quiz("R", 4, 0), wrong=("q1", "q2"),
                         now=later(minutes=15))
        self.assertIs(reply["missed_twice_today"], True)
        self.assertIn("two misses on %s today" % CUR.meta(weak)["title"], reply["say"])
        self.assertNeverSaysStop(reply["say"])


class Mixed(SheetCase):
    settings = {"daily_goal_minutes": 60}
    DUE = ["alg_001", "alg_002", "alg_003", "alg_019"]

    def setUp(self):
        super().setUp()
        self.set_rows({cid: completed_row(due=day(0), recent=recent_pass()) for cid in self.DUE})

    def planned(self):
        return [item["id"] for item in self.plan("mixed")["concepts"]]

    def test_the_report_of_a_mixed_review_names_no_pass_for_the_sheet(self):
        # C027: a mixed review is judged topic by topic. The report once said "Pass" or "Not
        # a pass yet" by the whole sheet's 80%, which could contradict what the learner was told.
        concepts = self.planned()
        _, _, reply = self.sit_sheet("mixed", concepts, 3, wrong=("q1", "q2", "q4"))
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Score: 9 of 12 right (75%)**\n\nA mixed review has no pass of its own: each topic "
                      "is judged on its own questions.\n", report)
        self.assertNotIn("Pass", report)
        self.assertNotIn("Not a pass", report)
        self.assertIn("Needs another look", reply["say"])
        # C028: the report gave no outcome for a topic, so it could not be checked against
        # what the learner was told. It has one line per topic, in the sheet's order, straight
        # after that sentence and before the first question.
        lines = ["- %s: %s" % (CUR.meta(cid)["title"], words) for cid, words in zip(concepts, (
            "1 of 3 right - not passed yet", "2 of 3 right - passed", "3 of 3 right - passed",
            "3 of 3 right - passed"))]
        self.assertIn("is judged on its own questions.\n\n%s\n\n## Question 1 - Incorrect\n" % "\n".join(lines),
                      report)
        self.assertEqual(self.topic_lines(report), lines)

    @staticmethod
    def topic_lines(report):
        """The report's lines before its first question that begin a list item."""
        return [line for line in report.split("\n## Question 1")[0].split("\n") if line.startswith("- ")]

    def test_quiz_review_of_a_mixed_sheet_gives_each_topics_outcome(self):
        # C028: `quiz review` gave only the whole sheet's "passed", which decides nothing and
        # could say the opposite of what the learner was told about a topic. Here the sheet
        # is over the passing score (10 of 12) while the first topic did not pass (1 of 3).
        concepts = self.planned()
        _, _, reply = self.sit_sheet("mixed", concepts, 3, wrong=("q1", "q2"))
        review = quizflow.review(self.home, reply["quiz_id"], CUR)
        self.assertIs(review["passed"], True, "the whole sheet against the passing score")
        self.assertEqual(review["concepts"], [
            {"id": concepts[0], "title": CUR.meta(concepts[0])["title"],
             "score": {"correct": 1, "total": 3, "percent": 33}, "passed": False}] + [
            {"id": cid, "title": CUR.meta(cid)["title"],
             "score": {"correct": 3, "total": 3, "percent": 100}, "passed": True} for cid in concepts[1:]])
        for share in review["concepts"]:
            self.assertEqual(list(share), ["id", "title", "score", "passed"])
        # Each account of a topic says the same: the record reply, the row and the review.
        told = [{key: item[key] for key in ("id", "title", "score", "passed")} for item in reply["concepts"]]
        self.assertEqual(review["concepts"], told)
        self.assertEqual([self.row(cid)["recent"][0]["passed"] for cid in concepts],
                         [share["passed"] for share in review["concepts"]])
        self.assertEqual(list(review), ["quiz_id", "kind", "title", "concepts", "date", "score", "passed", "review"])
        # Without the curriculum the topics are there by id alone.
        self.assertEqual(quizflow.review(self.home, reply["quiz_id"])["concepts"],
                         [{key: share[key] for key in ("id", "score", "passed")} for share in review["concepts"]])

    def test_one_slip_in_a_topics_three_questions_is_a_pass_in_every_account(self):
        # The share rule (sm2.is_pass with `share`): 2 of 3 is 67%, under the passing score,
        # and still a pass for a topic of a mixed sheet. The reply, the row, the review and
        # the report all say so.
        concepts = self.planned()
        _, _, reply = self.sit_sheet("mixed", concepts, 3, wrong=("q1",))
        review = quizflow.review(self.home, reply["quiz_id"], CUR)
        self.assertEqual((review["concepts"][0]["score"]["percent"], review["concepts"][0]["passed"]), (67, True))
        self.assertIs(reply["concepts"][0]["passed"], True)
        self.assertIs(self.row(concepts[0])["recent"][0]["passed"], True)
        self.assertIn("- %s: 2 of 3 right - passed\n" % CUR.meta(concepts[0])["title"],
                      self.read("quizzes/2026-12/%s.md" % reply["quiz_id"]))

    def test_the_review_and_the_report_follow_a_correction(self):
        concepts = self.planned()
        title = CUR.meta(concepts[0])["title"]
        _, _, reply = self.sit_sheet("mixed", concepts, 3, wrong=("q1", "q2"))
        path = "quizzes/2026-12/%s.md" % reply["quiz_id"]
        self.assertIn("- %s: 1 of 3 right - not passed yet\n" % title, self.read(path))
        amended = self.amend(reply["quiz_id"], {"q1": KEY_ERROR})
        self.assertIs(amended["concepts"][0]["passed"], True)
        share = quizflow.review(self.home, reply["quiz_id"], CUR)["concepts"][0]
        self.assertEqual((share["score"]["correct"], share["score"]["total"], share["passed"]), (2, 3, True))
        report = self.read(path)
        self.assertIn("- %s: 2 of 3 right - passed\n" % title, report)
        self.assertNotIn("not passed yet", report)
        self.assertEqual(len(self.topic_lines(report)), len(concepts))

    def test_every_account_of_a_topic_asks_the_one_function(self):
        # C028: the rule is stated once (quizflow._passed_on), so an account that worked the
        # outcome out for itself would not follow it. With the function answering the
        # opposite of the rule, every account says the opposite.
        concepts = self.planned()
        real = quizflow._passed_on
        with mock.patch.object(quizflow, "_passed_on", side_effect=lambda quiz, cid: not real(quiz, cid)):
            _, _, reply = self.sit_sheet("mixed", concepts, 3, wrong=("q1", "q2"))
            review = quizflow.review(self.home, reply["quiz_id"], CUR)
        expected = [True, False, False, False]
        self.assertEqual([item["passed"] for item in reply["concepts"]], expected)
        self.assertEqual([self.row(cid)["recent"][0]["passed"] for cid in concepts], expected)
        self.assertEqual([share["passed"] for share in review["concepts"]], expected)
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertEqual([line.endswith(" - passed") for line in self.topic_lines(report)], expected)
        self.assertIn("Needs another look: %s" % CUR.meta(concepts[1])["title"], reply["say"])

    def test_a_quiz_on_one_concept_has_no_topics_in_its_review_or_report(self):
        reply = self.sit(kind="review", quiz=choice_quiz("V 131", 5), wrong=("q1", "q2"))
        review = quizflow.review(self.home, reply["quiz_id"], CUR)
        self.assertNotIn("concepts", review)
        self.assertIs(review["passed"], False)
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Score: 3 of 5 right (60%)** - Not a pass yet\n\n## Question 1", report)

    def test_the_plan_is_todays_plain_reviews(self):
        built = session.build(self.state, CUR, START.date())
        out = self.plan("mixed")
        self.assertEqual([item["id"] for item in out["concepts"]], built["mixed_option"]["concepts"])
        self.assertEqual(sorted(item["id"] for item in out["concepts"]), sorted(self.DUE))
        self.assertEqual(out["title"], "Mixed review")
        self.assertEqual(out["date"], TODAY)
        first = out["concepts"][0]
        self.assertEqual(set(first), {"id", "title", "objectives", "error_patterns", "mistakes"})
        self.assertEqual(out["questions"], {"per_concept": C.MIXED_QUESTIONS_PER_CONCEPT,
                                            "per_concept_range": list(quizschema.per_concept_range("mixed")),
                                            "total": 4 * C.MIXED_QUESTIONS_PER_CONCEPT,
                                            "min": 4 * quizschema.per_concept_range("mixed")[0],
                                            "max": C.QUIZ_KINDS["mixed"][2]})
        self.assertEqual(out["dirty"], ["pending/quiz.json"])
        status = quizflow.status(self.home, self.state, START)
        self.assertEqual((status["phase"], status["quiz_id"]), ("planned", None),
                         "a plan is reported, but it is not a quiz in progress")

    def test_the_plan_shows_a_kept_mistake_without_the_names_of_its_quiz_answers(self):
        # C301: a kept mistake names the quiz answers it counts ("source", "also"). Those are
        # for a correction to find it by; the plan shows the tutor the mistake as before.
        weak = self.DUE[0]
        shown = {"date": day(-3), "q": "An earlier question", "a": "5", "correct": "7",
                 "pattern": "sign_slip", "transfer": False, "count": 2}
        kept = dict(shown, source={"quiz": "q-20261218-150000-" + weak, "q": "q1"},
                    also=[{"quiz": "q-20261218-150000-" + weak, "q": "q2"}])
        self.set_rows({weak: completed_row(due=day(0), recent=recent_pass(), mistakes=[kept])})
        planned = [item for item in self.plan("mixed")["concepts"] if item["id"] == weak]
        self.assertEqual([item["mistakes"] for item in planned], [[shown]])
        self.assertEqual(self.row(weak)["mistakes"], [kept], "the row itself keeps the names")

    def test_the_plan_shows_the_newest_mistake_that_is_not_settled(self):
        # The newest mistake was handed over months after the quizzes that settled it, with nothing to say so.
        weak = self.DUE[0]
        def mistake(ago, pattern):
            return {"date": day(-ago), "q": "An earlier question", "a": "5", "correct": "7",
                    "pattern": pattern, "transfer": False}
        def planned(*mistakes):
            self.set_rows({weak: completed_row(due=day(0), mistakes=list(mistakes), recent=[
                dict(recent_pass()[0], date=day(-2)), dict(recent_pass()[0], date=day(-9))])})
            return [item["mistakes"] for item in self.plan("mixed")["concepts"] if item["id"] == weak][0]
        self.assertEqual(planned(mistake(30, "sign_slip")), [])
        self.assertEqual(planned(mistake(3, "sign_slip")), [mistake(3, "sign_slip")])
        self.assertEqual(planned(mistake(3, "sign_slip"), mistake(30, "unit_slip")),
                         [mistake(3, "sign_slip")])

    def test_too_few_reviews_for_a_sheet(self):
        self.set_rows({cid: {"due": day(5)} for cid in self.DUE[1:]})
        error = self.assertRaisesCode("E_NOT_ENOUGH_DUE", self.plan, "mixed")
        self.assertIn("at least %d" % C.MIXED_MIN_DUE, error.message)

    def test_only_sheets_are_planned(self):
        error = self.assertRaisesCode("E_BAD_KIND", self.plan, "standard")
        # C443: once 'standard', as Python writes it.
        self.assertEqual(error.message, 'Only mixed and milestone sheets are planned, not "standard".')

    def test_a_sheet_needs_todays_plan_and_no_concept(self):
        quiz = sheet("S", self.DUE, 3)
        self.assertRaisesCode("E_NO_PLAN", quizflow.new, self.home, self.state, CUR, None, "mixed", quiz, START)
        self.plan("mixed")
        self.assertRaisesCode("E_USAGE", quizflow.new, self.home, self.state, CUR, FIRST, "mixed", quiz, START)
        self.assertRaisesCode("E_NO_PLAN", quizflow.new, self.home, self.state, CUR, None, "milestone",
                              sheet("S", self.DUE, 2), START)
        self.assertRaisesCode("E_NO_PLAN", quizflow.new, self.home, self.state, CUR, None, "mixed", quiz,
                              later(days=1))

    def test_a_sheet_off_the_plan_is_refused(self):
        planned = self.planned()
        quiz = sheet("S", planned[:3] + ["alg_004"], 3)
        error = self.assertRaisesCode("E_BAD_QUIZ", quizflow.new, self.home, self.state, CUR, None,
                                      "mixed", quiz, START)
        self.assertIn("concept_id alg_004 is not in the plan", error.message)
        self.assertIn("%s has 0 question(s)" % planned[3], error.message)

    def test_a_plan_is_refused_while_a_quiz_is_pending(self):
        self.new(quiz=standard_quiz("Z"), cid="alg_004")
        self.assertRaisesCode("E_QUIZ_PENDING", self.plan, "mixed")

    def test_quiz_status_reports_a_stored_plan(self):
        planned = self.planned()
        status = quizflow.status(self.home, self.state, START)
        self.assertEqual((status["pending"], status["phase"], status["kind"], status["quiz_id"]),
                         (True, "planned", "mixed", None))
        self.assertEqual(status["plan"], {"kind": "mixed", "date": TODAY, "concepts": planned})
        self.assertIn("quiz new --kind mixed", status["next_step"])
        self.assertNotIn("stale", status)
        # the next day it is still reported, as a plan that can no longer be used
        stale = quizflow.status(self.home, self.state, later(days=1))
        self.assertIs(stale["stale"], True)
        self.assertIn("quiz plan --kind mixed", stale["next_step"])
        # a plan is not a quiz: nothing to resume, nothing to submit
        self.assertIsNone(session.resume(self.state, CUR, START.date(), pending=status))
        self.assertRaisesCode("E_NO_PENDING_QUIZ", self.submit, {"q1": "x"})

    def test_a_quiz_that_does_not_use_the_plan_replaces_it_and_says_so(self):
        planned = self.planned()
        started = self.new(cid=planned[0], kind="review", quiz=choice_quiz("V", 5))
        self.assertEqual(started["plan_replaced"], {"kind": "mixed", "date": TODAY, "concepts": planned})
        self.assertTrue(any("replaced today's stored mixed plan" in w for w in started["warnings"]))
        self.assertEqual(quizflow.status(self.home, self.state, START)["quiz_id"], started["quiz_id"])

    def test_the_sheet_itself_uses_the_plan_and_replaces_nothing(self):
        planned = self.planned()
        started = quizflow.new(self.home, self.state, CUR, None, "mixed", sheet("S", planned, 3), START)
        self.assertNotIn("plan_replaced", started)

    def test_planning_again_says_what_it_replaced(self):
        first = self.planned()
        self.assertNotIn("plan_replaced", self.plan("mixed"), "the same plan again replaces nothing")
        self.set_rows({first[-1]: {"due": day(5)}})
        again = self.plan("mixed")
        self.assertEqual(again["plan_replaced"]["concepts"], first)

    def test_starting_the_sheet(self):
        planned = self.planned()
        quiz = sheet("S", planned, 3)
        started = quizflow.new(self.home, self.state, CUR, None, "mixed", quiz, START)
        self.assertEqual(started["quiz_id"], "q-20261221-150000-mixed")
        self.assertIsNone(started["concept"])
        self.assertEqual(started["title"], "Mixed review")
        self.assertEqual(started["concepts"], planned)
        self.assertNotIn("concept_id", json.dumps(started["questions"]))
        status = quizflow.status(self.home, self.state, START)
        self.assertEqual((status["title"], status["concepts"]), ("Mixed review", planned))
        self.assertEqual(self.events("quiz_new")[0]["payload"]["concepts"], planned)

    def test_recording_updates_each_concept_on_its_own_answers(self):
        planned = self.planned()
        rows_before = {cid: self.row(cid) for cid in planned}
        # The first concept's questions are q1-q3: two of them wrong.
        started, quiz, reply = self.sit_sheet("mixed", planned, 3, wrong=("q1", "q2"))
        self.assertEqual(reply["score"], {"correct": 10, "total": 12, "percent": 83})
        self.assertNotIn("gate", reply)
        outcomes = {item["id"]: item for item in reply["concepts"]}
        self.assertEqual(list(outcomes), planned)
        weak = planned[0]
        self.assertEqual(outcomes[weak]["score"], {"correct": 1, "total": 3, "percent": 33})
        self.assertIs(outcomes[weak]["passed"], False)
        for cid in planned:
            expected, quality = sm2.update_etta2(rows_before[cid], 1 if cid == weak else 3, 3, None,
                                                 TODAY, self.row(cid)["mastery"])
            for field, value in expected.items():
                self.assertEqual(self.row(cid)[field], value, (cid, field))
            self.assertEqual(outcomes[cid]["schedule"]["quality"], quality)
            self.assertEqual(self.row(cid)["last_quiz"], reply["quiz_id"])
            self.assertEqual(len(self.row(cid)["window"]), len(rows_before[cid]["window"]) + 3)
            self.assertEqual(self.row(cid)["recent"][0],
                             {"date": TODAY, "kind": "mixed", "percent": 33 if cid == weak else 100,
                              "quiz_id": reply["quiz_id"], "passed": cid != weak})
            self.assertEqual(self.row(cid)["quiz_ids"][0], reply["quiz_id"])
            self.assertIn("gate", outcomes[cid])
            self.assertIn("retry", outcomes[cid])
        self.assertEqual(len(self.row(weak)["mistakes"]), 1, "two misses, one diagnosed misconception")
        self.assertEqual(self.row(weak)["mistakes"][0]["count"], 2)
        self.assertTrue(all(m["transfer"] is False for m in self.row(weak)["mistakes"]))
        # Review XP for each concept passed, none for the one missed.
        self.assertEqual(sorted(grant["reason"] for grant in reply["xp"]),
                         sorted("review:" + cid for cid in planned[1:]))
        self.assertIn("on the mixed review.", reply["say"])
        self.assertIn("Needs another look: %s (1 of 3, back" % CUR.meta(weak)["title"], reply["say"])
        self.assertEqual(reply["removed"], ["pending/quiz.json"])
        payload = self.events("quiz_record")[0]["payload"]
        self.assertEqual(payload["concepts"], planned)
        self.assertEqual(set(payload["quality"]), set(planned))
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertEqual(sorted(record["per_concept"]), sorted(planned))
        self.assertEqual(record["per_concept"][weak]["before"], rows_before[weak])
        self.assertEqual(record["per_concept"][weak]["after"], self.row(weak))
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertEqual(reply["next_up"]["kind"], "new", "the reviews on the sheet are done")

    def test_amending_a_sheet_reworks_only_the_concepts_it_touches(self):
        planned = self.planned()
        rows_before = {cid: self.row(cid) for cid in planned}
        started, quiz, reply = self.sit_sheet("mixed", planned, 3, wrong=("q1", "q2", "q4"))
        untouched = {cid: self.row(cid) for cid in planned[2:]}
        amended = self.amend(reply["quiz_id"], {"q1": KEY_ERROR, "q2": KEY_ERROR})
        self.assertEqual(amended["amended"], ["q1", "q2"])
        self.assertEqual([item["id"] for item in amended["concepts"]], [planned[0]])
        self.assertEqual(amended["score"]["correct"], 11)
        expected, _ = sm2.update_etta2(rows_before[planned[0]], 3, 3, None, TODAY, self.row(planned[0])["mastery"])
        for field, value in expected.items():
            self.assertEqual(self.row(planned[0])[field], value, field)
        self.assertEqual(self.row(planned[0])["recent"][0],
                         {"date": TODAY, "kind": "mixed", "percent": 100, "quiz_id": reply["quiz_id"],
                          "passed": True})
        self.assertEqual(len(self.row(planned[0])["recent"]), 2, "listed once")
        self.assertEqual(self.row(planned[0])["mistakes"], [])
        for cid, row in untouched.items():
            self.assertEqual(self.row(cid), row)
        # Review XP for the concept now passed, once.
        self.assertEqual(amended["xp"], [{"amount": C.REVIEW_XP, "reason": "review:%s" % planned[0]}])
        # Once a concept is quizzed again, its part of the sheet can no longer be amended,
        # but another concept's part still can.
        self.sit(cid=planned[1], kind="review", quiz=choice_quiz("V", 5), now=later(hours=1))
        error = self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, reply["quiz_id"], {"q4": KEY_ERROR})
        self.assertIn("%s (%s) has been quizzed since" % (CUR.meta(planned[1])["title"], planned[1]),
                      error.message)

    def test_a_corrected_sheet_says_everything_held_up_only_when_every_topic_did(self):
        # The correction grades one topic again, and "Everything held up" was said of that one alone.
        planned = self.planned()
        _, _, reply = self.sit_sheet("mixed", planned, 3, wrong=("q1", "q2", "q4", "q5"))
        said = self.amend(reply["quiz_id"], {"q1": KEY_ERROR})["say"]
        self.assertIn("9 of 12 right on the mixed review. Held up: %s (one slip on %s)."
                      % ((CUR.meta(planned[0])["title"],) * 2), said)
        self.assertNotIn("Everything", said)
        said = self.amend(reply["quiz_id"], {"q4": KEY_ERROR})["say"]
        self.assertIn("10 of 12 right on the mixed review. Everything held up", said)

    def test_a_wrongly_keyed_question_is_left_out_of_its_concepts_share_of_a_sheet(self):
        # C037: on a sheet the question leaves the share of its own concept, and no other
        # concept is touched.
        planned = self.planned()
        started, quiz, reply = self.sit_sheet("mixed", planned, 3)
        untouched = {cid: self.row(cid) for cid in planned[1:]}
        window = self.row(planned[0])["window"]
        amended = self.amend(reply["quiz_id"], {"q1": {"basis": "invalid"}})
        self.assertEqual([item["id"] for item in amended["concepts"]], [planned[0]])
        self.assertEqual((amended["score"]["correct"], amended["score"]["total"]),
                         (reply["score"]["correct"] - 1, reply["score"]["total"] - 1))
        self.assertEqual(len(self.row(planned[0])["window"]), len(window) - 1)
        self.assertEqual(self.row(planned[0])["recent"][0]["percent"], 100)
        for cid, row in untouched.items():
            self.assertEqual(self.row(cid), row)
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("## Question 1 - Not counted (left out: the answer key was wrong)", report)
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, reply["quiz_id"],
                                      {"q2": {"basis": "invalid"}, "q3": {"basis": "invalid"}})
        self.assertIn("Every question on %s was set aside" % planned[0], error.message)

    def test_a_question_from_an_earlier_quiz_on_one_concept_is_refused_on_the_sheet(self):
        earlier = choice_quiz("V 122", 5)
        self.sit(kind="review", quiz=earlier)
        self.set_rows({FIRST: {"due": day(0)}})
        planned = self.planned()
        self.assertIn(FIRST, planned)
        quiz = sheet("S", planned, 3)
        first = [n for n, q in enumerate(quiz) if q["concept_id"] == FIRST][0]
        quiz[first] = dict(earlier[1], concept_id=FIRST)
        error = self.assertRaisesCode("E_STALE_QUIZ", quizflow.new, self.home, self.state, CUR, None, "mixed",
                                      quiz, START)
        self.assertEqual(error.message, "q%d repeats a question word for word from the Real Number System "
                                        "quiz of 2026-12-21." % (first + 1))

    def test_a_share_that_passes_keeps_the_topic_complete(self):
        # 0.85 before; a share of three with its question in a new setting missed passes (one
        # slip), and the last 20 answers then give 0.79, which used to take the topic away.
        window = [1] * 13 + [3] * 5 + [2] * 2
        self.set_rows({FIRST: {"window": window, "mastery": mastery.composite(window), "completed_on": day(-90)}})
        planned = self.planned()
        quiz = sheet("S", planned, 3, transfer_first=True)
        slip = "q%d" % ([n for n, q in enumerate(quiz) if q["concept_id"] == FIRST][0] + 1)
        quizflow.new(self.home, self.state, CUR, None, "mixed", quiz, START)
        self.submit(answers_for(quiz, wrong=(slip,)))
        reply = self.record(judgments_for(quiz))
        outcome = [item for item in reply["concepts"] if item["id"] == FIRST][0]
        self.assertIs(outcome["passed"], True)
        self.assertLess(mastery.composite(self.row()["window"]), C.GATE)
        self.assertEqual((outcome["mastery"]["after"], outcome["gate"]["cleared"]), (C.GATE, True))
        self.assertIn("Everything held up (one slip on Real Number System).", reply["say"])

    def test_a_share_that_completed_a_topic_only_until_its_correction_is_named(self):
        # Two of three pass and complete it; one of two, once a right answer is left out, do not.
        window = [1] * 9 + [0] * 5 + [3] * 2
        self.set_rows({FIRST: {"window": window, "mastery": mastery.composite(window)}})
        planned = self.planned()
        quiz = sheet("S", planned, 3)
        mine = ["q%d" % (n + 1) for n, q in enumerate(quiz) if q["concept_id"] == FIRST]
        _, quiz, reply = self.sit_sheet("mixed", planned, 3, wrong=mine[:1])
        self.assertEqual(self.row()["mastery"], C.GATE)
        said = self.amend(reply["quiz_id"], {mine[1]: {"basis": "invalid"}})["say"]
        self.assertIn("Needs another look: Real Number System (1 of 2; no longer complete: mastery 75%, under "
                      "the 80% it needs; back tomorrow).", said)

# --- the milestone --------------------------------------------------------------------------

class Milestone(SheetCase):
    # Twelve completed concepts in two subjects; trig ones reviewed longest ago.
    DONE = {"alg_001": -20, "alg_002": -9, "alg_003": -8, "alg_004": -7, "alg_005": -6, "alg_006": -5,
            "alg_007": -4, "alg_008": -3, "alg_019": -2, "alg_020": -1, "trig_001": -25, "trig_002": -24}

    def setUp(self):
        super().setUp()
        self.set_rows({cid: completed_row(last_attempt=day(offset), last_correct=day(offset), due=day(30),
                                          interval=30, recent=recent_pass(offset))
                       for cid, offset in self.DONE.items()})

    def test_the_report_of_a_milestone_names_no_pass(self):
        # C027: a milestone review has no passing score.
        chosen = [item["id"] for item in self.plan("milestone")["concepts"]]
        _, quiz, reply = self.sit_sheet("milestone", chosen, 2)
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Score: %d of %d right (100%%)**\n\nA milestone review has no passing score.\n"
                      % (len(quiz), len(quiz)), report)
        self.assertNotIn("Pass", report)
        # C028: one line per topic, with no word about passing (a milestone has no passing score).
        lines = ["- %s: 2 of 2 right" % CUR.meta(cid)["title"] for cid in chosen]
        self.assertIn("has no passing score.\n\n%s\n\n## Question 1 - Correct\n" % "\n".join(lines), report)
        self.assertNotIn("passed", report)

    def test_quiz_review_of_a_milestone_gives_each_topics_score_and_no_pass(self):
        # C028: each topic with its own score, as the record reply told it. A milestone's two
        # questions are not a pass or a fail, so no topic carries "passed".
        chosen = [item["id"] for item in self.plan("milestone")["concepts"]]
        _, quiz, reply = self.sit_sheet("milestone", chosen, 2, wrong=("q1",))
        review = quizflow.review(self.home, reply["quiz_id"], CUR)
        self.assertEqual(review["concepts"], [
            {"id": chosen[0], "title": CUR.meta(chosen[0])["title"],
             "score": {"correct": 1, "total": 2, "percent": 50}}] + [
            {"id": cid, "title": CUR.meta(cid)["title"],
             "score": {"correct": 2, "total": 2, "percent": 100}} for cid in chosen[1:]])
        for share in review["concepts"]:
            self.assertEqual(list(share), ["id", "title", "score"])
        self.assertEqual([share["score"] for share in review["concepts"]],
                         [item["score"] for item in reply["concepts"]])
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("\n- %s: 1 of 2 right\n- %s: 2 of 2 right\n"
                      % (CUR.meta(chosen[0])["title"], CUR.meta(chosen[1])["title"]), report)
        self.assertNotIn("passed", report)

    def test_the_plan_picks_the_longest_unseen_of_each_subject_then_overall(self):
        out = self.plan("milestone")
        chosen = [item["id"] for item in out["concepts"]]
        self.assertEqual(len(chosen), C.MILESTONE_MAX_CONCEPTS)
        oldest = sorted(self.DONE, key=lambda cid: self.DONE[cid])
        self.assertEqual(set(chosen), set(oldest[:C.MILESTONE_MAX_CONCEPTS]))
        self.assertEqual(chosen, sorted(chosen, key=CUR.position), "in course order")
        self.assertEqual(out["questions"]["per_concept"], C.MILESTONE_QUESTIONS_PER_CONCEPT)
        self.assertEqual(out["questions"]["total"],
                         min(C.QUIZ_KINDS["milestone"][2], len(chosen) * C.MILESTONE_QUESTIONS_PER_CONCEPT))

    def test_every_subject_touched_gets_a_place(self):
        self.set_rows({"trig_001": {"last_attempt": day(-1)}, "trig_002": {"last_attempt": day(-1)}})
        chosen = [item["id"] for item in self.plan("milestone")["concepts"]]
        self.assertTrue({"trig_001", "trig_002"} & set(chosen), "the subject's longest unseen is kept")

    def test_not_due_before_enough_concepts_are_completed(self):
        self.set_rows({cid: {"mastery": 0.5, "window": [1, 0] * 5} for cid in list(self.DONE)[:3]})
        error = self.assertRaisesCode("E_MILESTONE_NOT_DUE", self.plan, "milestone")
        self.assertIn("needs %d completed concepts" % C.MILESTONE_MIN_COMPLETED, error.message)

    def record_one(self, wrong=()):
        chosen = [item["id"] for item in self.plan("milestone")["concepts"]]
        before = {cid: self.row(cid) for cid in chosen}
        started, quiz, reply = self.sit_sheet("milestone", chosen, C.MILESTONE_QUESTIONS_PER_CONCEPT, wrong)
        return chosen, before, reply

    def test_recording_nudges_the_ease_and_counts_the_milestone(self):
        chosen, before, reply = self.record_one(wrong=("q1",))      # the first concept slips
        slipped, held = chosen[0], chosen[1:]
        row = self.row(slipped)
        self.assertAlmostEqual(row["ease"], before[slipped]["ease"] - C.MILESTONE_EASE_DOWN)
        # The owner's decision: one wrong answer in two is weak evidence, so a slip halves
        # the interval (30 days to 15) rather than resetting it to 1 day, as it used to.
        # The interval matches the due date, so the review that follows grows from the
        # day of the milestone.
        self.assertEqual(row["interval"], int(30 * C.MILESTONE_SLIP_INTERVAL_FACTOR))
        self.assertEqual(row["due"], day(int(30 * C.MILESTONE_SLIP_INTERVAL_FACTOR)))
        for field in ("attempts", "streak"):
            self.assertEqual(row[field], before[slipped][field], field)
        for cid in held:
            row = self.row(cid)
            self.assertAlmostEqual(row["ease"], min(C.EASE_MAX, before[cid]["ease"] + C.MILESTONE_EASE_UP))
            for field in ("due", "attempts", "interval", "streak"):
                self.assertEqual(row[field], before[cid][field], (cid, field))
            self.assertEqual(row["last_attempt"], TODAY)
            self.assertEqual(row["recent"][0], {"date": TODAY, "kind": "milestone", "percent": 100,
                                                "quiz_id": reply["quiz_id"]})
            self.assertEqual(len(row["window"]), len(before[cid]["window"]) + C.MILESTONE_QUESTIONS_PER_CONCEPT)
        self.assertEqual(self.state["milestones"], {"last": TODAY, "count": 1})
        self.assertIn({"amount": C.MILESTONE_XP, "reason": "milestone"}, reply["xp"])
        self.assertEqual(reply["milestone"], {"count": 1, "next_on": day(C.MILESTONE_EVERY_DAYS)})
        self.assertIn("milestone_1", [badge["id"] for badge in reply["badges"]])
        self.assertIn("on the milestone review (number 1).", reply["say"])
        self.assertEqual(day(15), "2027-01-05")
        self.assertIn("Needs another look: %s (1 of 2, back on Tuesday, January 5)"
                      % CUR.meta(slipped)["title"], reply["say"])
        self.assertEqual(self.saved()["milestones"], self.state["milestones"])
        # Not due again for a month.
        error = self.assertRaisesCode("E_MILESTONE_NOT_DUE", self.plan, "milestone", now=later(days=1))
        self.assertIn(day(C.MILESTONE_EVERY_DAYS), error.message)
        self.assertEqual(len(self.plan("milestone", now=later(days=C.MILESTONE_EVERY_DAYS))["concepts"]),
                         C.MILESTONE_MAX_CONCEPTS)

    def test_a_slip_halves_the_interval_and_never_pushes_a_review_out(self):
        today = START.date()

        def slip(interval, due):
            row = completed_row(interval=interval, due=due, ease=2.5)
            # C344: the milestone rule lives with the rest of the schedule, in sm2
            fields, quality = sm2.update_milestone(row, False, today, row["mastery"])
            self.assertEqual(quality, "slipped")
            self.assertAlmostEqual(fields["ease"], 2.5 - C.MILESTONE_EASE_DOWN)
            return fields["interval"], fields["due"]

        self.assertEqual(C.MILESTONE_SLIP_INTERVAL_FACTOR, 0.5)
        self.assertEqual(slip(40, day(10)), (20, day(10)), "due sooner already: that date stays")
        self.assertEqual(slip(40, day(30)), (20, day(20)), "halved, from the milestone")
        self.assertEqual(slip(9, day(9)), (4, day(4)))
        self.assertEqual(slip(3, day(3)), (C.INTERVAL_MIN, day(1)))
        self.assertEqual(slip(1, day(1)), (C.INTERVAL_MIN, day(1)), "never below one day")
        self.assertEqual(slip(20, day(-3)), (10, day(1)), "overdue: back tomorrow, not today")
        self.assertEqual(slip(20, None), (10, day(10)))

    def test_amending_a_milestone_is_exact_and_never_counts_it_twice(self):
        chosen, before, reply = self.record_one(wrong=("q1",))
        xp = self.xp()
        amended = self.amend(reply["quiz_id"], {"q1": KEY_ERROR})
        row = self.row(chosen[0])
        self.assertAlmostEqual(row["ease"], min(C.EASE_MAX, before[chosen[0]]["ease"] + C.MILESTONE_EASE_UP))
        self.assertEqual(row["due"], before[chosen[0]]["due"])
        self.assertEqual(self.state["milestones"], {"last": TODAY, "count": 1})
        self.assertNotIn({"amount": C.MILESTONE_XP, "reason": "milestone"}, amended["xp"])
        self.assertEqual(self.xp(), xp + sum(grant["amount"] for grant in amended["xp"]))
        self.assertEqual(amended["score"]["correct"], amended["score"]["total"])


if __name__ == "__main__":
    unittest.main()
