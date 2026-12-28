"""quizflow: amending a recorded quiz after the learner (rightly) disputes a result, after
the tutor sees that a right answer should count for less, or to relabel a mistake.
Amending a mixed or milestone sheet is tested in test_quizflow_part2.py.

A quiz written fresh after another on the same concept carries a number of its own in
its tag ("B 102"): the support fixture gives every multiple-choice question the same
options and answer, so without it the fresh-questions check would see a reworded copy.
"""

import unittest
from unittest import mock

from test_quizflow_support import (
    CUR, FIRST, KEY_EXPLANATION, KEY_MISCONCEPTION, OPENED_BY_FIRST, START, TODAY, QuizCase, answers_for, choice_quiz,
    completed_row, day, free, judgments_for, later, mc, standard_quiz, with_set)
from ettalib import constants as C
from ettalib import placement, quizflow, session, shape, sm2, store

KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
BOTH = {"q1": KEY_ERROR, "q10": KEY_ERROR}


class AmendCase(QuizCase):

    def amend(self, quiz_id, changes, now=START):
        return quizflow.amend(self.home, self.state, CUR, quiz_id, changes, now)


class KeyError_(AmendCase):
    """Eight of ten, one of the misses a transfer question (0.725, under the gate); then the
    key turns out to be wrong."""

    def setUp(self):
        super().setUp()
        self.first = self.sit(wrong=("q1", "q10"))
        self.quiz_id = self.first["quiz_id"]

    def test_a_key_error_flips_the_verdict_and_everything_that_follows(self):
        self.assertEqual(self.first["mastery"]["status_after"], "in_progress")
        reply = self.amend(self.quiz_id, BOTH, now=later(minutes=10))
        self.assertEqual(reply["amended"], ["q1", "q10"])
        self.assertEqual(reply["quiz_id"], self.quiz_id)
        self.assertEqual(reply["score"], {"correct": 10, "total": 10, "percent": 100})
        self.assertEqual(reply["mastery"], {"before": 0.73, "after": 1.0,
                                            "status_before": "in_progress", "status_after": "completed",
                                            "why": "With the correction, this quiz counts 10 answers (10 right), "
                                                   "so mastery rose from 73% to 100%."})
        self.assertEqual(reply["gate"], {"cleared": True, "newly": True, "mastery": 1.0})
        self.assertEqual(reply["schedule"], {"quality": "good", "interval_days": 6, "next_review": day(6)})
        self.assertEqual([item["id"] for item in reply["unlocked"]], OPENED_BY_FIRST)
        self.assertEqual(reply["next_up"]["id"], "alg_002")
        self.assertIn("is now complete", reply["say"])
        self.assertEqual(reply["review"][9], {"id": "q10", "prompt": "A apply 10", "verdict": "correct",
                                              "your_answer": "first choice"})
        self.assertDirtyExists(reply)

    def test_a_correction_made_days_later_says_the_review_is_due_today(self):
        # It used to say that the topic "comes back for a short review yesterday".
        for days in (2, 4):
            with self.subTest(days=days):
                QuizCase.setUp(self)
                quiz_id = self.sit(wrong=("q1", "q9", "q10"))["quiz_id"]
                reply = self.amend(quiz_id, {"q1": KEY_ERROR}, now=later(days=days))
                self.assertEqual((self.row()["due"], reply["schedule"]["next_review"]), (day(1), day(days)))
                self.assertTrue(reply["say"].endswith(
                    "Real Number System also comes back for a short review today."), reply["say"])
        self.setUp()
        self.assertIn("Real Number System comes back for review today.",
                      self.amend(self.quiz_id, BOTH, now=later(days=30))["say"])

    def test_the_row_is_worked_out_again_from_before_the_quiz(self):
        self.amend(self.quiz_id, BOTH)
        row = self.row()
        self.assertEqual(row["attempts"], 1, "an amended quiz is still one attempt")
        self.assertEqual(row["window"], [1] * 8 + [3, 3])
        self.assertEqual(row["mastery"], 1.0)
        self.assertEqual(row["streak"], 1)
        self.assertEqual(row["interval"], 6)
        self.assertEqual(row["due"], day(6))
        self.assertEqual(row["mistakes"], [])
        self.assertEqual(row["last_quiz"], self.quiz_id)
        self.assertEqual(row["recent"], [{"date": TODAY, "kind": "standard", "percent": 100,
                                          "quiz_id": self.quiz_id, "passed": True}],
                         "the quiz is listed once, with its new score")
        self.assertEqual(row["quiz_ids"], [self.quiz_id], "and once among the quizzes kept for fresh questions")
        self.assertEqual(row["completed_on"], TODAY)
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])

    def test_newly_earned_xp_is_granted_and_none_is_repeated(self):
        self.assertEqual(self.xp(), C.QUIZ_XP)
        reply = self.amend(self.quiz_id, {"q10": KEY_ERROR})
        self.assertEqual(reply["xp"], [{"amount": C.MASTERED_XP, "reason": "mastered:alg_001"}])
        self.assertEqual(self.xp(), C.QUIZ_XP + C.MASTERED_XP)
        self.assertEqual(self.row()["awards"], "qm")
        record = store.load_quiz_record(self.home, self.quiz_id)
        self.assertEqual([grant["reason"] for grant in record["xp"]], ["quiz:alg_001", "mastered:alg_001"])

    def test_one_quiz_amend_event(self):
        self.amend(self.quiz_id, BOTH)
        events = self.events("quiz_amend")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["n_correct"], 10)
        self.assertEqual(events[0]["payload"]["quiz_id"], self.quiz_id)
        self.assertEqual(len(self.events("quiz_record")), 1)

    def test_record_and_report_are_updated(self):
        self.assertNotIn("Amended", self.read("quizzes/2026-12/%s.md" % self.quiz_id))
        self.amend(self.quiz_id, {"q10": dict(KEY_ERROR, feedback="You were right: (a) is correct.")},
                   now=later(minutes=10))
        record = store.load_quiz_record(self.home, self.quiz_id)
        self.assertEqual(record["amended"], {"q10": {"basis": "key_error", "at": "2026-12-21T15:10:00Z",
                                                     "was": {"verdict": "incorrect", "score": 0.0}}})
        self.assertEqual(record["results"][0]["verdict"], "incorrect", "q1 was not amended")
        result = record["results"][9]
        self.assertEqual((result["verdict"], result["score"], result["overridden"]), ("correct", 1.0, True))
        self.assertIsNone(result["pattern"])
        self.assertEqual(record["before"]["attempts"], 0, "the before-row is kept for another amendment")
        self.assertEqual(record["after"], self.row())
        report = self.read("quizzes/2026-12/%s.md" % self.quiz_id)
        self.assertIn("**Score: 9 of 10 right (90%)** - Pass", report)
        self.assertIn("## Question 10 - Correct", report)
        self.assertIn("**Feedback:** You were right: (a) is correct.", report)
        self.assertIn("**Amended:** result raised after a second look (the answer key was wrong).", report)
        self.assertEqual(quizflow.review(self.home, self.quiz_id)["score"]["correct"], 9)

    def test_a_question_cannot_be_amended_twice(self):
        self.amend(self.quiz_id, {"q10": KEY_ERROR})
        before = self.saved()
        error = self.assertRaisesCode("E_ALREADY_AMENDED", self.amend, self.quiz_id, {"q10": KEY_ERROR})
        self.assertIn("q10", error.message)
        self.assertEqual(self.saved(), before)

    def test_only_the_most_recent_quiz_can_be_amended(self):
        second = self.sit(kind="retry", quiz=choice_quiz("B 102", 4, 0), wrong=("q1",))
        before = self.saved()
        error = self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, self.quiz_id, {"q10": KEY_ERROR})
        self.assertIn(self.quiz_id, error.message)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.amend(second["quiz_id"], {"q1": KEY_ERROR})["score"]["correct"], 4)

    def test_amending_days_later_keeps_the_quiz_date(self):
        reply = self.amend(self.quiz_id, {"q10": KEY_ERROR}, now=later(days=3))
        row = self.row()
        self.assertEqual(row["last_attempt"], TODAY)
        self.assertEqual(row["due"], day(6))
        self.assertIn("Real Number System comes back for review on Sunday, December 27", reply["say"])
        self.assertEqual(self.state["streak"]["last_active"], TODAY, "amending is not a study day")
        self.assertEqual(store.load_quiz_record(self.home, self.quiz_id)["date"], TODAY)

    def test_what_is_not_the_quizs_to_undo_is_kept(self):
        row = self.row()
        row["lesson_done"] = TODAY
        row["explain"] = {"rungs": 2, "worked": "analogy"}
        project_note = {"date": day(1), "q": "Project: Number Line Art", "pattern": "mislabels_zero"}
        row["mistakes"] = [project_note] + row["mistakes"]
        store.set_row(self.state, FIRST, row)
        self.amend(self.quiz_id, BOTH, now=later(days=1))
        row = self.row()
        self.assertEqual(row["lesson_done"], TODAY)
        self.assertEqual(row["explain"], {"rungs": 2, "worked": "analogy"})
        self.assertEqual(row["mistakes"], [project_note])


class AmendRules(AmendCase):

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.new(quiz=self.quiz)
        self.submit(answers_for(self.quiz, wrong=("q1", "q2", "q3")))
        self.first = self.record({"q8": {"score": 0.5, "error_pattern": "no_reasoning"}})
        self.quiz_id = self.first["quiz_id"]

    def assertUnchangedAfter(self, code, changes):
        before = self.saved()
        error = self.assertRaisesCode(code, self.amend, self.quiz_id, changes)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.events("quiz_amend"), [])
        return error

    def test_setup_is_a_fail(self):
        self.assertEqual(self.first["score"], {"correct": 6, "total": 10, "percent": 60, "partial_credit": [
            {"question": 8, "score": 0.5, "counted": "wrong"}]})
        self.assertIs(self.first["passed"], False)

    def test_a_verdict_only_moves_up(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "incorrect", "basis": "regrade"}})
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q4": KEY_ERROR})     # q4 was already correct
        self.assertIn("only raise", error.message)

    def test_a_basis_is_required(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "correct"}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "correct", "basis": "learner_insisted"}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": "correct"})
        # A basis of the wrong kind is refused like any other that is not known (it stopped the engine).
        for basis in (["key_error"], {"key_error": True}, 5, None):
            error = self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "correct", "basis": basis}})
            self.assertIn("q1 needs a basis", error.message)

    def test_unknown_question_quiz_or_empty_changes(self):
        self.assertUnchangedAfter("E_UNKNOWN_QUESTION", {"q11": KEY_ERROR})
        self.assertUnchangedAfter("E_BAD_AMEND", {})
        self.assertRaisesCode("E_UNKNOWN_QUIZ", self.amend, "q-20200101-000000-alg_001", {"q1": KEY_ERROR})

    def test_a_number_that_is_not_finite_anywhere_in_the_changes_is_refused(self):
        # C040: such a number (1e999 or NaN in the file) was saved to the history, could
        # not be written to the quiz's record, and blocked every later change to the quiz.
        relabel = {"basis": "relabel", "error_pattern": "misreads_the_question", "reason": "the work shows it"}
        for value in (float("inf"), float("-inf"), float("nan")):
            for changes in ({"q1": dict(KEY_ERROR, score=value)},
                            {"q1": dict(KEY_ERROR, extra={"deep": [1, value]})},
                            {"q1": KEY_ERROR, "q2": dict(KEY_ERROR, weight=value)},
                            {"q1": dict(relabel, weight=value)}):
                error = self.assertUnchangedAfter("E_BAD_AMEND", changes)
                self.assertIn("cannot be saved", error.message)
                self.assertIn("Nothing was changed", error.fix)
        self.assertEqual(self.events("quiz_relabel"), [])
        self.assertNotIn("Infinity", self.history_text())
        self.assertNotIn("NaN", self.history_text())
        self.assertNotIn("amended", store.load_quiz_record(self.home, self.quiz_id))
        self.assertEqual(self.amend(self.quiz_id, {"q1": KEY_ERROR})["score"]["correct"], 7)
        self.assertEqual(self.amend(self.quiz_id, {"q2": relabel})["relabeled"], ["q2"])
        self.assertEqual(quizflow.records_behind(self.home), [])

    def test_a_key_that_is_not_read_is_refused_by_name(self):
        # C031: a misspelled "feedback" or "note" was dropped without a word, and a question
        # is corrected or relabeled only once, so the words were lost for good.
        relabel = {"basis": "relabel", "error_pattern": "misreads_the_question", "reason": "the work shows it"}
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q1": dict(KEY_ERROR, feedbak="You were right."),
                                                          "q2": dict(KEY_ERROR, override="correct")})
        self.assertEqual(error.message, 'These changes hold keys that are not read: q1 "feedbak", '
                                        'q2 "override" (write "verdict").')
        self.assertEqual(error.fix, "A correction holds only: basis, verdict, score, feedback. A relabel holds "
                                    "only: basis, error_pattern, note, reason. Correct the names and send the "
                                    "changes again. Nothing was changed.")
        # Each kind of change has its own keys: a relabel takes no feedback, a correction no note.
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q2": dict(relabel, notes="read + as x", feedback="x")})
        self.assertEqual(error.message, 'These changes hold keys that are not read: q2 "notes" (write "note"), '
                                        'q2 "feedback".')
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q1": dict(KEY_ERROR, note="a slip", reason="r")})
        self.assertIn('q1 "note", q1 "reason"', error.message)
        self.assertEqual(self.events("quiz_relabel"), [])
        # Every key that is read is still taken.
        self.assertEqual(self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.75, "verdict": "correct",
                                                          "feedback": "The reasoning is there."}})["amended"], ["q8"])
        self.assertEqual(self.amend(self.quiz_id, {"q2": dict(relabel, note="read + as x")})["relabeled"], ["q2"])

    def test_a_change_brought_in_from_another_copy_of_the_record_keeps_its_keys(self):
        # C031: the check is for a change that is new. One an engine already accepted is replayed as it is.
        with store.replay_origin("2026-12-20T15:00:00Z"):
            self.assertEqual(self.amend(self.quiz_id, {"q1": dict(KEY_ERROR, feedbak="x")})["amended"], ["q1"])

    # --- C421: a change that says something `quiz amend` does not do ------------------------

    def test_feedback_that_is_not_text_is_refused_not_dropped(self):
        # It was dropped, and the feedback of the first grading was taken out with it: a
        # question is corrected once, so the words could not be sent again.
        for value, shown in ((["You were right."], '["You were right."]'), (7, "7"), ({"en": "x"}, '{"en": "x"}')):
            error = self.assertUnchangedAfter("E_BAD_AMEND", {"q1": dict(KEY_ERROR, feedback=value)})
            self.assertEqual(error.message, 'q1: "feedback" takes only text, not %s.' % shown)
            self.assertIn("Nothing was changed", error.fix)
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q4": {"basis": "repeat", "feedback": ["x"]}})
        self.assertEqual(error.message, 'q4: "feedback" takes only text, not ["x"].')
        # null is no feedback, as leaving it out is.
        self.assertEqual(self.amend(self.quiz_id, {"q1": dict(KEY_ERROR, feedback=None)})["amended"], ["q1"])

    def test_a_score_on_an_answer_that_is_not_written_is_refused_when_it_says_otherwise(self):
        # The score was ignored: {"verdict": "correct", "score": 0.5} made a wrong choice right.
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q1": dict(KEY_ERROR, score=0.5)})
        self.assertEqual(error.message, 'q1: its change says two things: "verdict": "correct", and "score": 0.5, '
                                        "which counts as incorrect (a written answer counts as right from 0.7).")
        self.assertEqual(error.fix, 'q1 is not a written answer, so only its "verdict" is read: leave "score" '
                                    "out, or send no change for it if the answer is wrong. Nothing was changed.")
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q1": dict(KEY_ERROR, score="high")})
        self.assertEqual(error.message, 'q1: "score" takes only a number from 0 to 1, not "high".')
        # A score that says what the verdict says changes nothing and is let through, as before.
        reply = self.amend(self.quiz_id, {"q1": dict(KEY_ERROR, score=1)})
        self.assertEqual((reply["amended"], reply["score"]["correct"]), (["q1"], 7))

    def test_one_bad_change_stops_them_all(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": KEY_ERROR, "q4": KEY_ERROR})
        self.assertNotIn("amended", store.load_quiz_record(self.home, self.quiz_id))

    def test_two_changes_at_once_can_turn_a_fail_into_a_pass(self):
        reply = self.amend(self.quiz_id, {"q1": KEY_ERROR, "q2": {"verdict": "correct", "basis": "equivalent_answer"}})
        self.assertEqual(reply["amended"], ["q1", "q2"])
        self.assertEqual(reply["score"], {"correct": 8, "total": 10, "percent": 80, "partial_credit": [
            {"question": 8, "score": 0.5, "counted": "wrong"}]})
        self.assertIs(reply["passed"], True)
        row = self.row()
        self.assertEqual((row["attempts"], row["streak"], row["last_correct"]), (1, 1, TODAY))
        self.assertEqual([m["q"] for m in row["mistakes"]], ["A choose 3", "A explain 8"])
        # A third question of the same quiz can still be amended later.
        again = self.amend(self.quiz_id, {"q3": KEY_ERROR})
        self.assertEqual(again["score"]["correct"], 9)
        self.assertEqual(self.row()["attempts"], 1)
        self.assertEqual(sorted(store.load_quiz_record(self.home, self.quiz_id)["amended"]), ["q1", "q2", "q3"])

    def test_free_response_regraded_over_the_bar(self):
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.8}})
        self.assertEqual(reply["score"], {"correct": 7, "total": 10, "percent": 70, "partial_credit": [
            {"question": 8, "score": 0.8, "counted": "right"}]})
        self.assertEqual(reply["review"][7]["verdict"], "correct")
        self.assertEqual(self.row()["window"][7], 1)
        self.assertNotIn("A explain 8", [m["q"] for m in self.row()["mistakes"]])

    def test_free_response_raised_but_still_short(self):
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.6}})
        self.assertEqual(reply["score"], {"correct": 6, "total": 10, "percent": 60, "partial_credit": [
            {"question": 8, "score": 0.6, "counted": "wrong"}]})
        self.assertEqual(reply["review"][7]["verdict"], "incorrect")
        self.assertEqual(reply["review"][7]["pattern"], "no_reasoning")
        self.assertEqual(self.row()["window"][7], 0)

    def test_free_response_score_cannot_go_down_or_contradict_the_verdict(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.4}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.5}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": "0.9"}})
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.6, "verdict": "correct"}})
        self.assertIn("contradicts", error.message)

    def test_a_refused_score_under_the_bar_is_never_named_as_the_bar(self):
        # C422: the refusal printed the score to two decimal places, so a 0.699 sent with
        # "verdict": "correct" read "a score of 0.70 is incorrect (0.70 is needed)". A score
        # that two places cannot hold is named in full, as it was sent.
        for score, named in ((0.699, "0.699"), (16 / 23.0, "0.6956521739130435"), (0.6951, "0.6951"),
                             (0.7 * 3 / 3, "0.6999999999999998"), (0.6, "0.60"), (0.69, "0.69")):
            error = self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": score,
                                                                     "verdict": "correct"}})
            # C443: this once required the verdict as Python writes it ('correct').
            self.assertEqual(error.message, 'q8: a score of %s is incorrect (0.70 is needed), which contradicts '
                                            '"verdict": "correct".' % named)
        # The other way round is said the same way, and the bar itself is a pass.
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.7049,
                                                                 "verdict": "incorrect"}})
        self.assertEqual(error.message, 'q8: a score of 0.7049 is correct (0.70 is needed), which contradicts '
                                        '"verdict": "incorrect".')         # C443: once 'incorrect'
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.7, "verdict": "correct"}})
        self.assertEqual(reply["score"]["partial_credit"], [{"question": 8, "score": 0.7, "counted": "right"}])

    def test_free_response_marked_correct_without_a_score_gets_full_marks(self):
        reply = self.amend(self.quiz_id, {"q8": {"verdict": "correct", "basis": "regrade"}})
        self.assertEqual(reply["score"], {"correct": 7, "total": 10, "percent": 70})

    def test_xp_is_never_taken_back(self):
        xp_before = self.xp()
        reply = self.amend(self.quiz_id, {"q1": KEY_ERROR})
        self.assertEqual(reply["xp"], [])
        self.assertEqual(self.xp(), xp_before)
        self.assertNotIn("level", reply)


class AmendFeedback(AmendCase):
    """C172, C043: the feedback written at first grading explains a wrong verdict. A
    correction that makes the answer right does not leave it beside the word "Correct"."""

    FIRST_WORDS = {"q1": "Not quite: (b) is right because of the sign.",
                   "q8": "Incorrect: you did not say it is a ratio of integers."}

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.new(quiz=self.quiz)
        self.submit(answers_for(self.quiz, wrong=("q1", "q2")))
        self.first = self.record({"q1": {"feedback": self.FIRST_WORDS["q1"]},
                                  "q8": {"score": 0.4, "error_pattern": "no_reasoning",
                                         "feedback": self.FIRST_WORDS["q8"]}})
        self.quiz_id = self.first["quiz_id"]

    def views(self, reply, number):
        """What the correction's reply, `quiz review`, the record and the report hold for
        one question: (the two review entries, the stored result, the report's section)."""
        report = self.read("quizzes/2026-12/%s.md" % self.quiz_id)
        section = report.split("## Question %d - " % number)[1].split("## Question")[0]
        return ([reply["review"][number - 1], quizflow.review(self.home, self.quiz_id)["review"][number - 1]],
                store.load_quiz_record(self.home, self.quiz_id)["results"][number - 1], section)

    def test_the_first_grading_shows_its_feedback(self):
        self.assertEqual(self.first["review"][0]["feedback"], self.FIRST_WORDS["q1"])
        self.assertEqual(self.first["review"][7]["feedback"], self.FIRST_WORDS["q8"])

    def test_a_score_only_regrade_over_the_bar_drops_the_words_for_the_wrong_verdict(self):
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.8}})
        entries, result, section = self.views(reply, 8)
        for entry in entries:
            self.assertEqual(entry["verdict"], "correct")
            self.assertNotIn("feedback", entry)
        self.assertIsNone(result["feedback"])
        self.assertTrue(section.startswith("Correct"), section)
        self.assertNotIn("Incorrect", section)
        self.assertNotIn("**Feedback:**", section)
        self.assertIn("**Amended:** result raised after a second look (regraded).", section)
        first = store.load_quiz_record(self.home, self.quiz_id)["log"][0]["results"]["q8"]
        self.assertEqual(first["feedback"], self.FIRST_WORDS["q8"], "the first wording stays in the log")

    def test_a_verdict_only_key_error_drops_them_too(self):
        reply = self.amend(self.quiz_id, {"q1": KEY_ERROR})
        entries, result, section = self.views(reply, 1)
        for entry in entries:
            self.assertEqual(entry["verdict"], "correct")
            self.assertNotIn("feedback", entry)
        self.assertIsNone(result["feedback"])
        self.assertNotIn("Not quite", section)

    def test_feedback_sent_with_the_correction_replaces_the_first(self):
        words = "You were right: a ratio of integers is what you described."
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.8, "feedback": words}})
        entries, result, section = self.views(reply, 8)
        self.assertEqual([entry["feedback"] for entry in entries], [words, words])
        self.assertEqual(result["feedback"], words)
        self.assertIn("**Feedback:** " + words, section)
        self.assertNotIn(self.FIRST_WORDS["q8"], section)

    def test_a_regrade_that_leaves_the_answer_wrong_keeps_its_feedback(self):
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.6}})
        entries, result, section = self.views(reply, 8)
        self.assertEqual([entry["verdict"] for entry in entries], ["incorrect", "incorrect"])
        self.assertEqual([entry["feedback"] for entry in entries], [self.FIRST_WORDS["q8"]] * 2)
        self.assertEqual(result["feedback"], self.FIRST_WORDS["q8"])
        self.assertIn("**Feedback:** " + self.FIRST_WORDS["q8"], section)

    def test_the_advice_of_a_refused_correction_names_feedback(self):
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, self.quiz_id, {"q1": {"verdict": "correct"}})
        self.assertIn('"feedback"', error.fix)


class ReportOfAWrongKey(AmendCase):
    """C036: a question's explanation was written with its key. When the answer is credited
    because that key was wrong, at first grading or by a correction, the report does not
    print the explanation beside "Correct"; a line says the key was wrong or unclear."""

    KEY_LINE = ("**Answer key:** the key for this question was wrong or unclear, so its explanation is left "
                "out; your answer was counted as right.")

    def sat(self, judgments):
        """A quiz with q6 and q7 (fill-ins) answered against the key. Returns its id."""
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q6", "q7")))
        return self.record(dict({"q8": {"score": 1.0}}, **judgments))["quiz_id"]

    def section(self, quiz_id, number):
        report = self.read("quizzes/2026-12/%s.md" % quiz_id)
        return report.split("## Question %d - " % number)[1].split("## Question")[0]

    def test_an_override_at_first_grading_for_a_wrong_key_leaves_the_explanation_out(self):
        quiz_id = self.sat({"q6": {"override": "correct", "basis": "key_error"},
                            "q7": {"override": "correct", "basis": "key_error",
                                   "feedback": "The answer is 5; my key was wrong."}})
        for number in (6, 7):
            section = self.section(quiz_id, number)
            self.assertTrue(section.startswith("Correct"), section)
            self.assertNotIn("**Explanation:**", section)
            self.assertNotIn(KEY_EXPLANATION, section)
            self.assertIn(self.KEY_LINE, section)
        self.assertNotIn("**Feedback:**", self.section(quiz_id, 6))
        self.assertTrue(self.section(quiz_id, 7).rstrip().endswith(
            self.KEY_LINE + "\n\n**Feedback:** The answer is 5; my key was wrong."))
        self.assertIn("**Explanation:** %s for A choose 1" % KEY_EXPLANATION, self.section(quiz_id, 1),
                      "every other question keeps its explanation")

    def test_a_correction_for_a_wrong_key_leaves_the_explanation_out(self):
        quiz_id = self.sat({})
        self.assertIn("**Explanation:** %s for A fill 7" % KEY_EXPLANATION, self.section(quiz_id, 7))
        self.amend(quiz_id, {"q7": dict(KEY_ERROR, feedback="The midpoint is -4, as you wrote.")})
        section = self.section(quiz_id, 7)
        self.assertNotIn("**Explanation:**", section)
        self.assertTrue(section.rstrip().endswith(
            self.KEY_LINE + "\n\n**Feedback:** The midpoint is -4, as you wrote.\n\n"
            "**Amended:** result raised after a second look (the answer key was wrong)."), section)
        self.assertIn("**Explanation:** %s for A fill 6" % KEY_EXPLANATION, self.section(quiz_id, 6),
                      "the question still wrong keeps its explanation")

    def test_an_equivalent_answer_keeps_the_explanation(self):
        quiz_id = self.sat({"q6": {"override": "correct", "basis": "equivalent_answer"}})
        self.amend(quiz_id, {"q7": {"verdict": "correct", "basis": "equivalent_answer"}})
        for number in (6, 7):
            section = self.section(quiz_id, number)
            self.assertTrue(section.startswith("Correct"), section)
            self.assertIn("**Explanation:** %s for A fill %d" % (KEY_EXPLANATION, number), section)
            self.assertNotIn("**Answer key:**", section)

    def test_a_record_without_its_log_is_not_corrected_or_relabeled(self):
        # C165: such a record was once corrected by rules that worked the commands out from
        # what it held, and its report kept the explanation of an override whose basis was
        # unknown. Every record now has its log; one that lost it is refused whole.
        quiz_id = self.sat({"q6": {"override": "correct", "basis": "key_error"},
                            "q7": {"error_pattern": "sign_slip"}})
        record = store.load_quiz_record(self.home, quiz_id)
        del record["log"]
        store.save_quiz_record(self.home, record)
        report = self.read("quizzes/2026-12/%s.md" % quiz_id)
        events = len(list(store.iter_events(self.home)))
        for changes in ({"q7": {"basis": "relabel", "error_pattern": "order_of_operations",
                                "reason": "the work shows the order"}},
                        {"q7": KEY_ERROR}):
            error = self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, quiz_id, changes)
            self.assertIn("does not hold the log of what was sent", error.message)
            self.assertIn("Nothing was changed.", error.fix)
        self.assertEqual(store.load_quiz_record(self.home, quiz_id), record, "no log is made up for it")
        self.assertEqual(self.read("quizzes/2026-12/%s.md" % quiz_id), report)
        self.assertEqual(len(list(store.iter_events(self.home))), events, "and nothing is saved")

    def test_the_review_never_held_the_explanation_of_a_credited_answer(self):
        quiz_id = self.sat({"q6": {"override": "correct", "basis": "key_error"}})
        reply = self.amend(quiz_id, {"q7": KEY_ERROR})
        for review in (reply["review"], quizflow.review(self.home, quiz_id)["review"]):
            self.assertNoKey([review[5], review[6]])


class AmendWrittenAnswers(AmendCase):

    def test_a_regrade_that_stays_under_the_bar_changes_only_the_partial_credit(self):
        self.sit(quiz=standard_quiz("A"))
        quiz = choice_quiz("V 122", 5)
        quiz[4] = free("V explain 5", transfer=True)
        self.new(kind="review", quiz=quiz, now=later(days=6))
        self.submit(answers_for(quiz), now=later(days=6))
        first = self.record({"q5": {"score": 0.25}}, now=later(days=6))
        self.assertEqual(first["score"]["partial_credit"], [{"question": 5, "score": 0.25, "counted": "wrong"}])
        reply = self.amend(first["quiz_id"], {"q5": {"basis": "regrade", "score": 0.5}}, now=later(days=6))
        self.assertEqual(reply["score"], {"correct": 4, "total": 5, "percent": 80, "partial_credit": [
            {"question": 5, "score": 0.5, "counted": "wrong"}]})
        report = self.read("quizzes/2026-12/%s.md" % first["quiz_id"])
        self.assertIn("**Score: 4 of 5 right (80%)** - Pass", report)
        self.assertIn("Partial credit: question 5 earned 0.5 of its credit (counted as wrong).", report)


    def test_a_score_that_stands_under_the_bar_is_never_named_as_the_bar(self):
        # C422: "an amendment can only raise a result (it stands at incorrect, score 0.70)" was
        # said of a written answer that stood at 0.699, which is why it was incorrect.
        quiz = standard_quiz("A")
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        first = self.record({"q8": {"score": 0.699}})
        self.assertEqual(first["score"]["partial_credit"], [{"question": 8, "score": 0.699, "counted": "wrong"}])
        for score in (0.699, 0.6951, 0.5):
            error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"],
                                          {"q8": {"basis": "regrade", "score": score}})
            self.assertEqual(error.message, "q8: an amendment can only raise a result (it stands at incorrect, "
                                            "score 0.699).")
        report = self.read("quizzes/2026-12/%s.md" % first["quiz_id"])
        self.assertIn("Partial credit: question 8 earned just under 0.7 of its credit (counted as wrong).", report)
        # A regrade that stays under the bar is still shown under it, and one at the bar as the bar.
        reply = self.amend(first["quiz_id"], {"q8": {"basis": "regrade", "score": 0.6999}})
        self.assertEqual(reply["score"]["partial_credit"], [{"question": 8, "score": 0.6999, "counted": "wrong"}])
        report = self.read("quizzes/2026-12/%s.md" % first["quiz_id"])
        self.assertIn("Partial credit: question 8 earned just under 0.7 of its credit (counted as wrong).", report)


class AmendLowering(AmendCase):
    """An answer the tutor sees was counted wrongly: a right answer repeated an earlier
    question (right answers only), or a question did not really use the idea in a new
    setting (whatever its answer was, C042)."""

    def test_a_repeat_is_left_out_and_mastery_is_worked_out_again(self):
        first = self.sit(wrong=("q1", "q10"))                              # 0.725
        reply = self.amend(first["quiz_id"], {"q3": {"basis": "repeat"}})
        self.assertEqual(reply["score"], {"correct": 7, "total": 9, "percent": 78})
        self.assertIs(reply["passed"], False)
        row = self.row()
        self.assertEqual(row["window"], [0] + [1] * 6 + [3, 2])
        self.assertLess(row["mastery"], 0.725)
        self.assertEqual(row["attempts"], 1)
        report = self.read("quizzes/2026-12/%s.md" % first["quiz_id"])
        self.assertIn("## Question 3 - Correct (left out: repeated an earlier question)", report)
        self.assertIn("**Amended:** after a second look, it repeated an earlier question, so it is left out.",
                      report)

    def test_a_repeat_on_a_wrong_answer_is_refused(self):
        first = self.sit(wrong=("q1", "q10"))
        before = self.saved()
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {"q1": {"basis": "repeat"}})
        self.assertIn("q1 was not answered right", error.message)
        self.assertEqual(self.saved(), before)

    def test_a_wrong_key_that_credited_a_wrong_answer_is_left_out_afterward(self):
        # C037: the false credit could not be taken back after the quiz either. Basis
        # "invalid" leaves the question out, counting neither way, and says why truly.
        first = self.sit(wrong=("q1", "q10"))                              # 0.725
        before_xp = self.xp()
        reply = self.amend(first["quiz_id"], {"q3": {"basis": "invalid",
                                                     "feedback": "My key was wrong: the answer is 11."}})
        self.assertEqual(reply["amended"], ["q3"])
        self.assertEqual(reply["score"], {"correct": 7, "total": 9, "percent": 78})
        self.assertIs(reply["passed"], False)
        row = self.row()
        self.assertEqual(row["window"], [0] + [1] * 6 + [3, 2])
        self.assertLess(row["mastery"], 0.725)
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(self.xp(), before_xp, "XP already given is never taken back")
        record = store.load_quiz_record(self.home, first["quiz_id"])
        result = [item for item in record["results"] if item["id"] == "q3"][0]
        self.assertEqual((result["verdict"], result["score"], result["set_aside"]), ("correct", 1.0, "invalid"))
        self.assertEqual(record["amended"]["q3"]["basis"], "invalid")
        self.assertEqual(record["amended"]["q3"]["was"], {"verdict": "correct", "score": 1.0})
        entry = [item for item in reply["review"] if item["id"] == "q3"][0]
        self.assertEqual(entry["counted"], "left out: the answer key was wrong")
        section = self.read("quizzes/2026-12/%s.md" % first["quiz_id"]).split("## Question 3 - ")[1]
        section = section.split("## Question")[0]
        self.assertTrue(section.startswith("Not counted (left out: the answer key was wrong)\n"), section)
        self.assertNotIn("**Explanation:**", section)
        self.assertNotIn("repeated", section)
        self.assertTrue(section.rstrip().endswith(
            "**Answer key:** this question or its answer key was wrong, so its explanation is left out; the "
            "question counts neither for nor against you.\n\n"
            "**Feedback:** My key was wrong: the answer is 11.\n\n"
            "**Amended:** after a second look, the question or its answer key was wrong, so it is left "
            "out."), section)
        event = self.events("quiz_amend")[0]["payload"]
        self.assertEqual(event["amended"], {"q3": {"basis": "invalid", "was": {"verdict": "correct", "score": 1.0}}})
        self.assertEqual(event["questions"][2], {"id": "q3", "verdict": "correct", "set_aside": "invalid"})
        self.assertRaisesCode("E_ALREADY_AMENDED", self.amend, first["quiz_id"], {"q3": {"basis": "repeat"}})

    def test_invalid_leaves_out_a_faulty_question_the_learner_missed(self):
        """Nobody could answer it. It used to stay a miss, and one left blank could not even be credited."""
        first = self.sit(wrong=("q1", "q2"))
        self.assertEqual(len(self.row()["mistakes"]), 1)            # both have one pattern
        reply = self.amend(first["quiz_id"], {qid: {"basis": "invalid", "feedback": "No such triangle exists."}
                                              for qid in ("q1", "q2")})
        self.assertEqual(reply["score"], {"correct": 8, "total": 8, "percent": 100})
        self.assertEqual((self.row()["mistakes"], len(self.row()["window"])), ([], 8))
        section = self.read("quizzes/2026-12/%s.md" % first["quiz_id"]).split("## Question 1 - ")[1]
        section = section.split("## Question")[0]
        self.assertTrue(section.startswith("Not counted (left out: the answer key was wrong)"), section)
        for gone in ("**Correct answer:**", "**Pattern to watch:**", "**Explanation:**"):
            self.assertNotIn(gone, section)
        self.assertIn("**Feedback:** No such triangle exists.", section)

    def test_invalid_never_lowers_a_verdict(self):
        # C037 (the owner's decision): a neutral removal only. A keyed-correct answer is
        # never turned into a wrong one.
        first = self.sit(wrong=("q1", "q10"))
        before = self.saved()
        for change in ({"verdict": "incorrect", "basis": "key_error"}, {"verdict": "incorrect", "basis": "regrade"},
                       {"verdict": "incorrect", "basis": "guessed"}):
            error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {"q3": change})
            if change["basis"] != "guessed":
                self.assertIn('basis "invalid" leaves it out, counting neither way', error.message)
        self.assertEqual(self.saved(), before)
        reply = self.amend(first["quiz_id"], {"q3": {"basis": "invalid"}})
        record = store.load_quiz_record(self.home, first["quiz_id"])
        result = [item for item in record["results"] if item["id"] == "q3"][0]
        self.assertEqual((result["verdict"], result["score"]), ("correct", 1.0), "left out, not marked wrong")
        self.assertEqual(reply["score"]["total"], 9)

    def test_a_question_already_left_out_is_not_left_out_twice(self):
        # C037: one reason per question, whichever it was.
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        judgments = judgments_for(quiz)
        judgments["judgments"].update({"q2": {"set_aside": "repeat"}, "q3": {"set_aside": "invalid"}})
        first = self.record(judgments)
        for qid, basis in (("q2", "invalid"), ("q3", "repeat"), ("q3", "invalid")):
            error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {qid: {"basis": basis}})
            self.assertEqual(error.message, "%s is already left out." % qid)

    def test_a_written_answer_scored_too_high_is_left_out_not_scored_down(self):
        # C039 (the owner's decision): a written-answer score is never lowered; when the
        # question itself was at fault the answer is left out.
        first = self.sit(wrong=("q1",))
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"],
                                      {"q8": {"basis": "regrade", "score": 0.5}})
        self.assertIn("can only raise a result", error.message)
        reply = self.amend(first["quiz_id"], {"q8": {"basis": "invalid"}})
        self.assertEqual(reply["score"], {"correct": 8, "total": 9, "percent": 89})
        result = [item for item in store.load_quiz_record(self.home, first["quiz_id"])["results"]
                  if item["id"] == "q8"][0]
        self.assertEqual((result["score"], result["set_aside"]), (1.0, "invalid"))

    def test_marking_every_question_a_repeat_is_refused(self):
        # C386: a correction that would leave the quiz with nothing to score is refused
        # whole, and the record stays as it was.
        first = self.sit()
        before = self.saved()
        changes = {"q%d" % number: {"basis": "repeat"} for number in range(1, 11)}
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], changes)
        self.assertIn("Every question was set aside", error.message)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.events("quiz_amend"), [])
        del changes["q10"]
        reply = self.amend(first["quiz_id"], changes)
        self.assertEqual(reply["score"], {"correct": 1, "total": 1, "percent": 100})

    # --- C421: a basis that changes no verdict, sent with a verdict the answer does not have ---
    # {"basis": "not_transfer", "verdict": "correct"} on a missed question replied
    # "amended": ["q9"] and left q9 wrong: the basis corrects the label only
    # (test_a_miss_wrongly_flagged_as_a_new_setting_becomes_an_ordinary_miss, and amending.md:
    # these bases "need no verdict"). A question is corrected once, so the credit the tutor
    # had meant was then refused for good (E_ALREADY_AMENDED).

    FIX = ('A question is corrected only once, so send the one change that is meant: a correction that raises '
           'the result (basis key_error, equivalent_answer or regrade) without this basis, or this basis '
           'with "verdict" and "score" left out. Nothing was changed.')

    def test_a_basis_that_changes_no_verdict_is_refused_with_a_verdict_the_answer_does_not_have(self):
        first = self.sit(wrong=("q3", "q9"))
        before = self.saved()
        for qid, change, message in (
                ("q9", {"basis": "not_transfer", "verdict": "correct"},
                 'q9: basis not_transfer changes neither the verdict nor the score, and the change gives '
                 '"verdict": "correct" for an answer that stands as incorrect.'),
                ("q10", {"basis": "not_transfer", "verdict": "incorrect", "feedback": "Not a new setting."},
                 'q10: basis not_transfer changes neither the verdict nor the score, and the change gives '
                 '"verdict": "incorrect" for an answer that stands as correct.'),
                ("q4", {"basis": "invalid", "verdict": "incorrect"},
                 'q4: basis invalid changes neither the verdict nor the score, and the change gives '
                 '"verdict": "incorrect" for an answer that stands as correct.'),
                ("q8", {"basis": "repeat", "score": 0.5},
                 'q8: basis repeat changes neither the verdict nor the score, and the change gives '
                 '"score": 0.5 for an answer that stands as correct, score 1.00.')):
            error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {qid: change})
            self.assertEqual(error.message, message)
            self.assertEqual(error.fix, self.FIX)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.events("quiz_amend"), [])
        # Refused, so nothing was used up: the credit that was meant can still be sent.
        reply = self.amend(first["quiz_id"], {"q9": KEY_ERROR})
        self.assertEqual((reply["amended"], reply["score"]["correct"]), (["q9"], 9))

    def test_a_basis_that_changes_no_verdict_takes_the_verdict_the_answer_already_has(self):
        first = self.sit(wrong=("q3", "q9"))
        reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer", "verdict": "incorrect"},
                                              "q4": {"basis": "invalid", "verdict": "correct", "score": 1}})
        self.assertEqual(reply["amended"], ["q9", "q4"])
        self.assertEqual(reply["score"], {"correct": 7, "total": 9, "percent": 78})

    def test_such_a_change_an_older_engine_took_is_replayed_as_it_was_read_then(self):
        # The check is for a change that is new: one in the history is applied as it was then.
        first = self.sit(wrong=("q3", "q9"))
        with store.replay_origin("2026-12-20T15:00:00Z"):
            reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer", "verdict": "correct",
                                                         "feedback": ["x"]}})
        self.assertEqual(reply["amended"], ["q9"])
        result = [item for item in store.load_quiz_record(self.home, first["quiz_id"])["results"]
                  if item["id"] == "q9"][0]
        self.assertEqual((result["verdict"], result["not_transfer"]), ("incorrect", True))

    def test_a_lowering_mark_that_raises_mastery_says_why(self):
        # C079: 8 of 10 with one of the two new-setting answers right is 73%. Marking that
        # right answer "not really a new setting" leaves one new-setting answer, which is
        # too few to score on its own, so mastery follows the plain share right: 80%, and the
        # topic completes. The formula is as documented; the result did not explain the rise.
        first = self.sit(wrong=("q1", "q10"))
        self.assertEqual((self.row()["mastery"], first["gate"]["cleared"]), (0.725, False))
        reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer"}})
        self.assertEqual(reply["score"], {"correct": 8, "total": 10, "percent": 80})
        self.assertEqual((self.row()["mastery"], reply["gate"]["cleared"]), (0.8, True))
        self.assertEqual(reply["mastery"]["why"],
                         "With the correction, this quiz counts 10 answers (8 right), so mastery rose from 73% "
                         "to 80%; only 1 answer in a new setting is left, too few to score on its own, so "
                         "mastery follows the plain share of answers right.")
        self.assertEqual(self.row()["window"], [0] + [1] * 8 + [2])

    def test_a_lowering_mark_that_lowers_mastery_keeps_the_plain_sentence(self):
        # C079: the added clause is only for a rise.
        first = self.sit(wrong=("q1",))
        reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer"}})
        self.assertEqual(reply["mastery"]["why"], "With the correction, this quiz counts 10 answers (9 right), "
                                                  "so mastery fell from 93% to 90%.")

    def test_not_in_a_new_setting_is_worked_out_again_from_before_the_quiz(self):
        first = self.sit(wrong=("q1",))                                    # 0.925
        self.assertEqual(self.row()["window"], [0] + [1] * 7 + [3, 3])
        reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer"}})
        row = self.row()
        self.assertEqual(row["window"], [0] + [1] * 8 + [3])
        self.assertEqual(row["mastery"], 0.9)
        self.assertEqual((row["attempts"], len(row["recent"])), (1, 1))
        self.assertEqual(reply["mastery"]["before"], 0.93)
        self.assertEqual(reply["mastery"]["after"], 0.9)
        self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {"q5": {"basis": "not_transfer"}})

    def test_a_miss_wrongly_flagged_as_a_new_setting_becomes_an_ordinary_miss(self):
        # C042: basis "not_transfer" was refused on a wrong answer, so a miss on a question
        # the tutor had wrongly flagged kept the concept at 73% for good. Corrected, the same
        # answers give 80%, the concept completes and what it opens is unlocked.
        first = self.sit(wrong=("q3", "q9"))
        self.assertEqual((self.row()["mastery"], first["gate"]["cleared"]), (0.725, False))
        reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer"}})
        self.assertEqual(reply["score"], {"correct": 8, "total": 10, "percent": 80})
        self.assertEqual(self.row()["window"], [1, 1, 0] + [1] * 5 + [0, 3])
        self.assertEqual((self.row()["mastery"], reply["gate"]["cleared"]), (0.8, True))
        self.assertEqual([item["id"] for item in reply["unlocked"]], OPENED_BY_FIRST)
        record = store.load_quiz_record(self.home, first["quiz_id"])
        self.assertEqual(record["amended"]["q9"]["was"], {"verdict": "incorrect", "score": 0.0})
        result = [item for item in record["results"] if item["id"] == "q9"][0]
        self.assertEqual((result["verdict"], result["not_transfer"]), ("incorrect", True))
        section = self.read("quizzes/2026-12/%s.md" % first["quiz_id"]).split("## Question 9 - ")[1]
        self.assertTrue(section.startswith("Incorrect"), section)
        self.assertIn("**Amended:** after a second look, it did not really use the idea in a new setting, so "
                      "it counts as an ordinary question.", section)

    def test_a_blank_wrongly_flagged_as_a_new_setting_is_corrected_too(self):
        # C042
        quiz = standard_quiz()
        first = self.sit(quiz=quiz, wrong=("q3",), blank=("q9",))
        reply = self.amend(first["quiz_id"], {"q9": {"basis": "not_transfer"}})
        self.assertEqual(self.row()["window"], [1, 1, 0] + [1] * 5 + [0, 3])
        self.assertEqual(reply["mastery"]["after"], 0.8)
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {"q3": {"basis": "not_transfer"}})
        self.assertIn("q3 was not counted as a question in a new setting", error.message)


class Relabel(AmendCase):
    """A mistake's label can be corrected on any recorded quiz still on file; nothing else
    changes."""

    CHANGE = {"basis": "relabel", "error_pattern": "misreads_the_question",
              "note": "read the sum as a product", "reason": "the working shows a misreading, not a slip"}

    def test_a_relabel_on_an_older_quiz_moves_one_count_and_changes_nothing_else(self):
        first = self.sit(wrong=("q1", "q2"))                               # both key_misconception
        self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        self.assertEqual(self.row()["mistakes"][0]["count"], 2)
        row_before = self.row()
        reply = self.amend(first["quiz_id"], {"q1": self.CHANGE}, now=later(days=1, hours=1))
        self.assertEqual(reply["relabeled"], ["q1"])
        row = self.row()
        for field in ("window", "mastery", "due", "interval", "ease", "recent", "attempts"):
            self.assertEqual(row[field], row_before[field], field)
        by_pattern = {mistake["pattern"]: mistake for mistake in row["mistakes"]}
        self.assertEqual(set(by_pattern), {KEY_MISCONCEPTION, "misreads_the_question"})
        self.assertNotIn("count", by_pattern[KEY_MISCONCEPTION])
        self.assertEqual(by_pattern["misreads_the_question"]["note"], "read the sum as a product")
        record = store.load_quiz_record(self.home, first["quiz_id"])
        self.assertEqual(record["results"][0]["verdict"], "incorrect")
        self.assertEqual(record["results"][0]["pattern"], "misreads_the_question")
        self.assertEqual(record["relabeled"]["q1"]["was"]["pattern"], KEY_MISCONCEPTION)
        event = self.events("quiz_relabel")[0]
        self.assertEqual(event["payload"]["relabeled"], [{"id": "q1", "was": KEY_MISCONCEPTION,
                                                           "now": "misreads_the_question",
                                                           "reason": self.CHANGE["reason"]}])
        report = self.read("quizzes/2026-12/%s.md" % first["quiz_id"])
        self.assertIn("**Pattern to watch:** misreads the question - read the sum as a product", report)
        self.assertIn("**Relabeled:** the mistake was first labeled key misconception; the working shows a "
                      "misreading, not a slip.", report)
        error = self.assertRaisesCode("E_ALREADY_AMENDED", self.amend, first["quiz_id"], {"q1": self.CHANGE})
        self.assertIn("relabeled once", error.message)

    def test_the_old_label_takes_another_of_the_quizs_mistakes_as_its_example(self):
        # C046: q1 was the example kept for the label q1 and q2 shared. Relabeled, q1 stayed
        # the question, answer and right answer shown under the label it no longer has.
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1", "q2")))
        judgments = judgments_for(quiz)
        judgments["judgments"]["q1"] = {"note": "what q1 showed"}
        judgments["judgments"]["q2"] = {"note": "what q2 showed"}
        first = self.record(judgments)
        shared = self.row()["mistakes"][0]
        self.assertEqual((shared["q"], shared["note"], shared["count"]), ("A choose 1", "what q1 showed", 2))
        self.amend(first["quiz_id"], {"q1": self.CHANGE}, now=later(hours=1))
        by_pattern = {mistake["pattern"]: mistake for mistake in self.row()["mistakes"]}
        self.assertEqual(by_pattern["misreads_the_question"]["q"], "A choose 1")
        # C301: each kept mistake names the quiz answer it shows ("source"), and a relabel
        # moves the answer by that name. The record's own copy of the row is no longer moved
        # with it: the correction below finds the quiz's mistakes on the row by their source.
        self.assertEqual(by_pattern["misreads_the_question"]["source"], {"quiz": first["quiz_id"], "q": "q1"})
        self.assertEqual(by_pattern[KEY_MISCONCEPTION],
                         {"date": TODAY, "q": "A choose 2", "a": "first choice", "correct": "second choice",
                          "pattern": KEY_MISCONCEPTION, "note": "what q2 showed", "transfer": False,
                          "source": {"quiz": first["quiz_id"], "q": "q2"}})
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        # A correction afterward still takes each of the quiz's mistakes off once.
        self.amend(first["quiz_id"], {"q2": KEY_ERROR}, now=later(hours=2))
        self.assertEqual([mistake["pattern"] for mistake in self.row()["mistakes"]], ["misreads_the_question"])

    def test_with_no_other_example_in_the_quiz_the_old_label_shows_none(self):
        # C046: the label was seen in an earlier quiz too, whose example the newer one
        # replaced. Nothing of the relabeled question is left under it.
        first = self.sit(wrong=("q1",))
        second = self.sit(kind="retry", quiz=choice_quiz("B 102", 4, 0), wrong=("q1",), now=later(days=1))
        kept = self.row()["mistakes"][0]
        self.assertEqual((kept["q"], kept["count"]), ("B 102 item 1", 2))
        self.amend(second["quiz_id"], {"q1": self.CHANGE}, now=later(days=1, hours=1))
        by_pattern = {mistake["pattern"]: mistake for mistake in self.row()["mistakes"]}
        self.assertEqual(by_pattern["misreads_the_question"]["q"], "B 102 item 1")
        # C301: the entry still names the earlier quiz's answer, the one it counts ("also").
        self.assertEqual(by_pattern[KEY_MISCONCEPTION],
                         {"date": day(1), "pattern": KEY_MISCONCEPTION,
                          "also": [{"quiz": first["quiz_id"], "q": "q1"}]})
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])

    def test_an_example_from_another_quiz_stays_when_an_older_mistake_is_relabeled(self):
        first = self.sit(wrong=("q1",))
        second = self.sit(kind="retry", quiz=choice_quiz("B 102", 4, 0), wrong=("q1",), now=later(days=1))
        self.amend(first["quiz_id"], {"q1": self.CHANGE}, now=later(days=1, hours=1))
        by_pattern = {mistake["pattern"]: mistake for mistake in self.row()["mistakes"]}
        # C301: the entry names the quiz answer it shows ("source").
        self.assertEqual(by_pattern[KEY_MISCONCEPTION],
                         {"date": day(1), "q": "B 102 item 1", "a": "first choice", "correct": "second choice",
                          "pattern": KEY_MISCONCEPTION, "transfer": False,
                          "source": {"quiz": second["quiz_id"], "q": "q1"}})

    def test_an_older_mistake_relabeled_into_a_newer_pattern_keeps_the_newer_date_and_note(self):
        first = self.sit(wrong=("q1",))
        quiz = choice_quiz("B 102", 5)
        self.new(kind="review", quiz=quiz, now=later(days=7))
        self.submit(answers_for(quiz, ("q1",)), later(days=7))
        self.record({"judgments": {"q1": {"error_pattern": "misreads_the_question", "note": "seen again"}}},
                    now=later(days=7))
        for n in (14, 21):
            self.sit(kind="review", quiz=choice_quiz("C %d" % (n * 97), 5), now=later(days=n))
            self.assertIs(self.row()["recent"][0]["passed"], True)
        self.amend(first["quiz_id"], {"q1": self.CHANGE}, now=later(days=21, hours=1))
        kept = [entry for entry in self.row()["mistakes"] if entry["pattern"] == "misreads_the_question"][0]
        self.assertEqual((kept["date"], kept["count"], kept["note"]), (day(7), 2, "seen again"))

    def test_a_relabel_is_refused_on_a_right_answer(self):
        first = self.sit(wrong=("q1",))
        before = self.saved()
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, first["quiz_id"], {"q2": self.CHANGE})
        self.assertIn("no mistake to relabel", error.message)
        self.assertEqual(self.saved(), before)


class AmendATestOut(QuizCase):

    def test_a_pass_that_a_correction_leaves_with_fewer_than_six_answers_is_taken_back(self):
        # C089: setting right answers aside afterward leaves "5 of 5 right", which is too
        # little to place anything, so the pass and its placements go back.
        quiz = choice_quiz("T", 8, 2)
        reply = self.sit(cid="alg_010", kind="testout", quiz=quiz)
        self.assertEqual((reply["passed"], reply["seeded"]), (True, 7))
        amended = quizflow.amend(self.home, self.state, CUR, reply["quiz_id"],
                                 {qid: {"basis": "repeat"} for qid in ("q1", "q2", "q3")}, later(minutes=30))
        self.assertEqual(amended["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertIs(amended["passed"], False)
        self.assertTrue(amended["say"].startswith(
            "5 of 5 right, but a test-out needs 6 answers that count and this one has 5 with the repeated "
            "questions set aside, so with the correction it is no longer a pass. Solving One-Variable Linear "
            "Equations goes back to where it was before the test-out, and the 7 concepts it had marked as "
            "placed are no longer placed."), amended["say"])
        self.assertEqual([cid for cid, row in self.state["concepts"].items() if row.get("seeded")], [])
        self.assertEqual(self.row("alg_010")["attempts"], 0)


    def test_a_pass_that_rested_on_a_wrongly_keyed_answer_is_taken_back_with_its_placements(self):
        # C037: eight of ten passed the test-out and placed seven concepts, but one of the
        # eight was credited by a wrong key. Left out, it is 7 of 9: no longer a pass, and
        # what the pass placed goes back.
        quiz = choice_quiz("T", 10, 2)
        reply = self.sit(cid="alg_010", kind="testout", quiz=quiz, wrong=("q1", "q2"))
        self.assertEqual((reply["score"]["percent"], reply["passed"], reply["seeded"]), (80, True, 7))
        amended = quizflow.amend(self.home, self.state, CUR, reply["quiz_id"],
                                 {"q3": {"basis": "invalid"}}, later(minutes=30))
        self.assertEqual(amended["score"], {"correct": 7, "total": 9, "percent": 78})
        self.assertIs(amended["passed"], False)
        self.assertEqual(amended["taken_back"]["n"], 7)
        self.assertTrue(amended["say"].startswith(
            "7 of 9 right - not enough to test out of Solving One-Variable Linear Equations (80% needed), so "
            "with the correction it is no longer a pass. Solving One-Variable Linear Equations goes back to "
            "where it was before the test-out, and the 7 concepts it had marked as placed are no longer "
            "placed."), amended["say"])
        self.assertEqual([cid for cid, row in self.state["concepts"].items() if row.get("seeded")], [])
        self.assertEqual(self.row("alg_010")["attempts"], 0)
        saved = store.load(self.home)["concepts"]
        self.assertEqual([cid for cid, row in saved.items() if row.get("seeded")], [])

    def test_wrong_keys_that_leave_fewer_than_six_answers_take_the_pass_back_too(self):
        # C037 with C089: the pass needs six answers that count, whatever left the others
        # out, and the sentence gives the true reason.
        quiz = choice_quiz("T", 8, 2)
        reply = self.sit(cid="alg_010", kind="testout", quiz=quiz)
        self.assertEqual((reply["passed"], reply["seeded"]), (True, 7))
        amended = quizflow.amend(self.home, self.state, CUR, reply["quiz_id"],
                                 {qid: {"basis": "invalid"} for qid in ("q1", "q2", "q3")}, later(minutes=30))
        self.assertEqual(amended["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertIs(amended["passed"], False)
        self.assertTrue(amended["say"].startswith(
            "5 of 5 right, but a test-out needs 6 answers that count and this one has 5 with the questions "
            "whose answer key was wrong set aside, so with the correction it is no longer a pass. Solving "
            "One-Variable Linear Equations goes back to where it was before the test-out, and the 7 concepts "
            "it had marked as placed are no longer placed."), amended["say"])
        self.assertEqual([cid for cid, row in self.state["concepts"].items() if row.get("seeded")], [])


class AmendAReview(AmendCase):

    def test_the_review_is_regraded_on_top_of_the_first_quiz(self):
        self.sit(quiz=standard_quiz("A"))
        before_review = self.row()
        review = self.sit(kind="review", quiz=choice_quiz("B 102", 5), wrong=("q1",), now=later(days=6))
        xp_after_review = self.xp()
        self.assertEqual(self.row()["attempts"], 2)

        reply = self.amend(review["quiz_id"], {"q1": KEY_ERROR}, now=later(days=6, hours=1))
        expected, quality = sm2.update_etta2(before_review, 5, 5, None, day(6), 1.0)
        row = self.row()
        for field, value in expected.items():
            self.assertEqual(row[field], value, field)
        self.assertEqual(quality, reply["schedule"]["quality"])
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["window"], [1] * 8 + [3, 3] + [1] * 4 + [3])
        self.assertEqual(row["review_xp_date"], day(6))
        self.assertEqual(self.xp(), xp_after_review, "review XP for that day is not given twice")
        self.assertEqual(reply["unlocked"], [], "nothing new opened: it was already complete")


    def test_a_lesson_taken_again_after_the_quiz_does_not_bring_the_review_sooner(self):
        # C081: a review passed 3 days into a 180-day interval keeps its date. The lesson is
        # finished again the next day, and then the quiz is corrected in the learner's favor:
        # the lesson came after the quiz, so the date still holds (it used to move to 8 days out).
        self.set_rows({FIRST: completed_row(interval=180, due=day(177), last_attempt=day(-3),
                                            last_correct=day(-3), lesson_done=day(-40))})
        review = self.sit(kind="review", quiz=choice_quiz("B 102", 5), wrong=("q1",))
        self.assertEqual(self.row()["due"], day(177))
        row = self.row()
        row["lesson_done"] = day(1)
        store.set_row(self.state, FIRST, row)
        reply = self.amend(review["quiz_id"], {"q1": KEY_ERROR}, now=later(days=1, hours=1))
        self.assertEqual(reply["score"]["correct"], 5)
        self.assertEqual((self.row()["due"], self.row()["lesson_done"]), (day(177), day(1)))
        self.assertEqual(reply["schedule"]["next_review"], day(177))

    def test_a_lesson_taken_again_before_the_quiz_still_brings_the_review_sooner(self):
        # C081: the deliberate rule is untouched, on first grading and after a correction.
        self.set_rows({FIRST: completed_row(interval=180, due=day(177), last_attempt=day(-3),
                                            last_correct=day(-3), lesson_done=day(-1))})
        review = self.sit(kind="review", quiz=choice_quiz("B 102", 5), wrong=("q1",))
        sooner = self.row()["due"]
        self.assertLess(sooner, day(30))
        reply = self.amend(review["quiz_id"], {"q1": KEY_ERROR}, now=later(days=1, hours=1))
        self.assertEqual((reply["schedule"]["next_review"], self.row()["due"]), (sooner, sooner))


class ATestOutACorrectionLeavesTooShort(AmendCase):
    """C413: 4 of 6 on a test-out is not a pass, and the sitting counts against the day and
    the growing wait. When a correction then leaves a right answer out for a wrong key, 3 of
    5 are left: too few answers for a test-out to count at all (amending.md: "does not count
    against the day: a fresh test-out can follow at once"), and the reply said so. But the
    row kept the day's count and the quiz among those the wait counts, so the next
    `quiz new --kind testout` was refused (E_TESTOUT_LIMIT) until tomorrow, or for three days
    after an earlier failure. The same answer left out when the quiz was first recorded was
    never counted. Each test here takes the next real quiz."""

    CID = "alg_010"
    RIGHT_AWAY = "A fresh test-out on it can be taken right away, with new questions."

    def failed_earlier(self):
        """An earlier test-out on the concept, 4 of 6 on the first day: one failure the wait counts."""
        return self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("S 31", 6, 2), wrong=("q1", "q2"))

    def left_short(self, route, now):
        """A test-out of six with two wrong, and q3 left out for a wrong key: by a correction
        ("amend") or when it is first recorded ("direct"). Returns the last reply."""
        quiz = choice_quiz("T 47", 6, 2)
        self.new(self.CID, "testout", quiz, now)
        self.submit(answers_for(quiz, ("q1", "q2")), now)
        if route == "direct":
            return self.record({"q3": {"set_aside": "invalid"}}, now=now)
        first = self.record(now=now)
        self.assertEqual((first["score"]["correct"], first["score"]["total"], first["passed"]), (4, 6, False))
        self.assertIn("Another test-out on it opens ", first["say"])
        self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, self.CID, "testout", choice_quiz("U 53", 6, 2), now)
        return self.amend(first["quiz_id"], {"q3": {"basis": "invalid"}}, now=now + (later(minutes=20) - START))

    def rows_by_route(self, earlier, now):
        """{route: (the reply, the concept's row)} of left_short by each route, each in a home
        of its own, after an earlier failure when `earlier`."""
        out = {}
        for route in ("direct", "amend"):
            QuizCase.setUp(self)
            if earlier:
                self.failed_earlier()
            out[route] = (self.left_short(route, now), self.row(self.CID))
        return out

    def assertOpenAtOnce(self, reply, now):
        """The reply promises a fresh test-out at once, and the next real one is taken."""
        self.assertEqual((reply["score"], reply["passed"]),
                         ({"correct": 3, "total": 5, "percent": 60}, False))
        self.assertTrue(reply["say"].endswith(self.RIGHT_AWAY), reply["say"])
        self.assertIsNone(session.testout_waits(self.state, CUR, self.CID, now.date()))
        made = self.new(self.CID, "testout", choice_quiz("V 59", 6, 2), now + (later(minutes=40) - START))
        self.assertEqual(len(made["questions"]), 6)
        self.assertEqual(store.load(self.home)["concepts"], self.state["concepts"])

    def test_the_fresh_test_out_it_promises_is_taken_the_same_day(self):
        by_route = self.rows_by_route(earlier=False, now=START)
        (direct, direct_row), (amended, row) = by_route["direct"], by_route["amend"]
        self.assertEqual(amended["say"], direct["say"])
        self.assertEqual(row, direct_row, "the same row whichever way the answer was left out")
        self.assertEqual((row.get("testouts"), row.get("quiz_ids"), row["last_testout"]),
                         (None, None, amended["quiz_id"]))
        self.assertOpenAtOnce(amended, START)

    def test_after_an_earlier_failure_too_and_the_wait_stays_the_earlier_ones(self):
        tomorrow = later(days=1)
        by_route = self.rows_by_route(earlier=True, now=tomorrow)
        (direct, direct_row), (amended, row) = by_route["direct"], by_route["amend"]
        self.assertEqual(amended["say"], direct["say"])
        self.assertEqual(row, direct_row)
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1}, "the earlier failure, and it alone")
        self.assertEqual(len(row["quiz_ids"]), 1)
        self.assertNotIn(amended["quiz_id"], row["quiz_ids"])
        self.assertEqual(row["last_testout"], amended["quiz_id"], "its questions are still not asked again")
        self.assertOpenAtOnce(amended, tomorrow)

    def test_a_test_out_sat_after_it_counts_as_the_second_not_the_third(self):
        # The wait grows with each test-out that was not passed: one day, then three. The one
        # left too short is not one of them.
        tomorrow = later(days=1)
        self.failed_earlier()
        self.left_short("amend", tomorrow)
        reply = self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("W 61", 6, 2), wrong=("q1", "q2"),
                         now=later(days=1, hours=1))
        self.assertTrue(reply["say"].endswith("Another test-out on it opens on Friday, December 25, "
                                              "with new questions."), reply["say"])
        self.assertEqual(session.testout_waits(self.state, CUR, self.CID, tomorrow.date()).isoformat(), day(4))

    def test_a_second_correction_that_leaves_it_too_short_takes_the_count_back_as_well(self):
        # The first correction leaves the test-out long enough: it still counts. The record's
        # copy of the row before the quiz must outlast that correction for the second.
        self.failed_earlier()
        tomorrow = later(days=1)
        quiz = choice_quiz("T 47", 8, 2)
        failed = self.sit(cid=self.CID, kind="testout", quiz=quiz, wrong=("q1", "q2", "q3", "q4"), now=tomorrow)
        once = self.amend(failed["quiz_id"], {"q1": KEY_ERROR}, now=later(days=1, minutes=10))
        self.assertEqual((once["score"]["correct"], once["score"]["total"], once["passed"]), (5, 8, False))
        self.assertTrue(once["say"].endswith("Another test-out on it opens on Friday, December 25, "
                                             "with new questions."), once["say"])
        self.assertEqual(self.row(self.CID)["testouts"], {"date": day(1), "n": 1})
        self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, self.CID, "testout", choice_quiz("U 53", 6, 2),
                              later(days=1, minutes=15))
        twice = self.amend(failed["quiz_id"], {qid: {"basis": "invalid"} for qid in ("q5", "q6", "q7")},
                           now=later(days=1, minutes=20))
        self.assertEqual((twice["score"]["correct"], twice["score"]["total"], twice["passed"]), (2, 5, False))
        self.assertTrue(twice["say"].endswith(self.RIGHT_AWAY), twice["say"])
        row = self.row(self.CID)
        self.assertEqual((row["testouts"], len(row["quiz_ids"]), row["last_testout"]),
                         ({"date": TODAY, "n": 1}, 1, failed["quiz_id"]))
        self.new(self.CID, "testout", choice_quiz("V 59", 6, 2), later(days=1, minutes=40))

    def test_a_corrected_test_out_that_is_long_enough_still_counts(self):
        failed = self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("T 47", 8, 2),
                          wrong=("q1", "q2", "q3"))
        reply = self.amend(failed["quiz_id"], {"q4": {"basis": "invalid"}}, now=later(minutes=20))
        self.assertEqual((reply["score"]["correct"], reply["score"]["total"], reply["passed"]), (4, 7, False))
        self.assertTrue(reply["say"].endswith("Another test-out on it opens tomorrow, with new questions."),
                        reply["say"])
        row = self.row(self.CID)
        self.assertEqual((row["testouts"], row["quiz_ids"], row["last_testout"]),
                         ({"date": TODAY, "n": 1}, [failed["quiz_id"]], failed["quiz_id"]))
        error = self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, self.CID, "testout",
                                      choice_quiz("U 53", 6, 2), later(minutes=40))
        self.assertIn("test out tomorrow with fresh questions", error.fix)
        self.new(self.CID, "testout", choice_quiz("U 53", 6, 2), later(days=1))

    # The review's second finding: a failed test-out that one correction raised to a pass and
    # a second then cut short went back by the other branch of `amend`, which put back
    # `quiz_ids` and left the day's count: the fresh test-out was refused until tomorrow.
    SAT = ("testouts", "quiz_ids", "last_testout", "short_testouts")
    REPEATS = {qid: {"basis": "repeat"} for qid in ("q4", "q5", "q6")}

    def six_of_eight(self):
        failed = self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("T 47", 8, 2), wrong=("q1", "q2"))
        self.assertEqual((failed["score"]["correct"], failed["passed"]), (6, False))
        self.assertEqual(self.row(self.CID)["testouts"], {"date": TODAY, "n": 1})
        return failed["quiz_id"]

    def assertNotCountedAndWhole(self, quiz_id, reply):
        self.assertEqual((reply["score"]["correct"], reply["score"]["total"], reply["passed"]), (4, 5, False))
        row = self.row(self.CID)
        self.assertEqual([row.get(field) for field in self.SAT], [None, None, quiz_id, [quiz_id]],
                         "the sitting is off both counts, and still named so its questions stay out")
        self.assertEqual((row["attempts"], row.get("last_quiz"), row["seeded"]), (0, None, False))
        self.assertIsNone(session.testout_waits(self.state, CUR, self.CID, START.date()))
        made = self.new(self.CID, "testout", choice_quiz("V 59", 6, 2), later(hours=3))
        self.assertEqual(len(made["questions"]), 6)
        return row

    def test_a_fail_raised_to_a_pass_and_then_cut_short_does_not_count_either(self):
        quiz_id = self.six_of_eight()
        passed = self.amend(quiz_id, {"q1": KEY_ERROR}, now=later(hours=1))
        self.assertEqual((passed["score"]["correct"], passed["passed"]), (7, True))
        short = self.amend(quiz_id, self.REPEATS, now=later(hours=2))
        self.assertIn("so with the correction it is no longer a pass.", short["say"])
        self.assertNotCountedAndWhole(quiz_id, short)

    def test_the_same_two_corrections_the_other_way_round_leave_the_same_sitting(self):
        quiz_id = self.six_of_eight()
        short = self.amend(quiz_id, self.REPEATS, now=later(hours=1))
        self.assertEqual((short["score"]["correct"], short["score"]["total"], short["passed"]), (3, 5, False))
        self.assertTrue(short["say"].endswith(self.RIGHT_AWAY), short["say"])
        raised = self.amend(quiz_id, {"q1": KEY_ERROR}, now=later(hours=2))
        self.assertTrue(raised["say"].endswith(self.RIGHT_AWAY), raised["say"])
        other_way = self.assertNotCountedAndWhole(quiz_id, raised)
        QuizCase.setUp(self)
        quiz_id = self.six_of_eight()
        self.amend(quiz_id, {"q1": KEY_ERROR}, now=later(hours=1))
        one_way = self.assertNotCountedAndWhole(quiz_id, self.amend(quiz_id, self.REPEATS, now=later(hours=2)))
        self.assertEqual([one_way.get(field) for field in self.SAT], [other_way.get(field) for field in self.SAT])

    def test_a_pass_cut_under_the_bar_and_then_cut_short_does_not_count_either(self):
        # First a fail that is long enough, which counts from then on; then too short.
        quiz = choice_quiz("T 47", 10, 2)
        passed = self.sit(cid=self.CID, kind="testout", quiz=quiz, wrong=("q1", "q2"))
        self.assertTrue(passed["passed"])
        failed = self.amend(passed["quiz_id"], {qid: {"basis": "invalid"} for qid in ("q4", "q5", "q6")},
                            now=later(hours=1))
        self.assertEqual((failed["score"]["correct"], failed["score"]["total"], failed["passed"]), (5, 7, False))
        row = self.row(self.CID)
        self.assertEqual([row.get(field) for field in self.SAT],
                         [{"date": TODAY, "n": 1}, [passed["quiz_id"]], passed["quiz_id"], None])
        self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, self.CID, "testout", choice_quiz("U 53", 6, 2),
                              later(hours=1, minutes=30))
        short = self.amend(passed["quiz_id"], {qid: {"basis": "repeat"} for qid in ("q7", "q8")},
                           now=later(hours=2))
        self.assertEqual((short["score"]["correct"], short["score"]["total"], short["passed"]), (3, 5, False))
        self.assertTrue(short["say"].endswith(self.RIGHT_AWAY), short["say"])
        row = self.row(self.CID)
        self.assertEqual([row.get(field) for field in self.SAT],
                         [None, None, passed["quiz_id"], [passed["quiz_id"]]])
        self.new(self.CID, "testout", choice_quiz("V 59", 6, 2), later(hours=3))

    def test_the_promise_and_quiz_new_ask_one_function(self):
        # Whatever the one function says, the reply names it and quiz new follows it: the
        # sentence is never worked out from the corrected score while quiz new reads the row.
        friday, tomorrow = later(days=4).date(), later(days=1)
        self.failed_earlier()
        reply = self.left_short("direct", tomorrow)
        self.assertTrue(reply["say"].endswith(self.RIGHT_AWAY), reply["say"])
        QuizCase.setUp(self)
        self.failed_earlier()
        quiz = choice_quiz("T 47", 6, 2)
        self.new(self.CID, "testout", quiz, tomorrow)
        self.submit(answers_for(quiz, ("q1", "q2")), tomorrow)
        with mock.patch.object(session, "testout_waits", return_value=friday):
            reply = self.record({"q3": {"set_aside": "invalid"}}, now=tomorrow)
            self.assertTrue(reply["say"].endswith(
                "Nothing has changed: Solving One-Variable Linear Equations stays where it was in the "
                "course. A fresh test-out on it can be taken on Friday, December 25, with new questions."),
                reply["say"])
            error = self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, self.CID, "testout",
                                          choice_quiz("V 59", 6, 2), later(days=1, minutes=40))
            self.assertIn("test out on Friday, December 25 with fresh questions", error.fix)
        QuizCase.setUp(self)
        failed = self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("T 47", 6, 2), wrong=("q1", "q2"))
        self.assertIsNotNone(session.testout_waits(self.state, CUR, self.CID, START.date()))
        with mock.patch.object(session, "testout_waits", return_value=None):
            self.assertNotIn("Another test-out on it opens", self.amend(
                failed["quiz_id"], {"q1": dict(KEY_ERROR, feedback="x")}, now=later(minutes=5))["say"])
            QuizCase.setUp(self)
            self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("T 47", 6, 2), wrong=("q1", "q2"))
            self.new(self.CID, "testout", choice_quiz("V 59", 6, 2), later(minutes=40))


class AmendSpecialKinds(AmendCase):

    def test_a_failed_testout_can_be_amended_into_a_pass(self):
        failed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2"))
        self.assertIs(failed["passed"], False)
        self.assertEqual(set(self.state["concepts"]), {"alg_010"})
        self.assertEqual(self.row("alg_010")["attempts"], 0, "a failed test-out keeps only what it showed")
        reply = self.amend(failed["quiz_id"], {"q1": KEY_ERROR})
        self.assertEqual(reply["score"], {"correct": 7, "total": 8, "percent": 88})
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["seeded"], 7)
        self.assertEqual(reply["mastery"]["status_before"], "locked")
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(self.row("alg_010")["attempts"], 1)
        self.assertEqual(self.row("alg_010")["last_quiz"], failed["quiz_id"])
        self.assertIs(self.row("alg_008")["seeded"], True)
        self.assertEqual([m["q"] for m in self.row("alg_010")["mistakes"]], ["T item 2"],
                         "the failed test-out's mistakes are replaced by the amended result's")
        self.assertEqual([grant["reason"] for grant in reply["xp"]], ["quiz:alg_010", "mastered:alg_010"])
        self.assertEqual([event["type"] for event in self.events()][-2:], ["testout_failed", "quiz_amend"])

    def test_a_failed_testout_that_still_fails_stays_without_effect(self):
        failed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2", "q3"))
        reply = self.amend(failed["quiz_id"], {"q1": KEY_ERROR})
        self.assertEqual(reply["score"]["correct"], 6)
        self.assertIs(reply["passed"], False)
        row = self.row("alg_010")
        self.assertEqual((row["attempts"], row["mastery"], row["window"], row["due"]), (0, 0.0, [], None))
        self.assertEqual([m["q"] for m in row["mistakes"]], ["T item 2"], "q2 and q3 share a pattern")
        self.assertEqual(row["mistakes"][0]["count"], 2)
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1}, "an amend is not another test-out")
        self.assertIn("Nothing has changed", reply["say"])

    def test_a_failed_testout_cannot_be_amended_once_the_concept_was_quizzed(self):
        failed = self.sit(kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2"))
        self.sit(quiz=standard_quiz("B 102"), now=later(days=1))
        self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, failed["quiz_id"], {"q1": KEY_ERROR})

    def test_a_passed_testout_amended_does_not_seed_again(self):
        passed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 10, 2), wrong=("q1", "q10"))
        self.assertEqual(passed["mastery"]["status_after"], "in_progress")
        reply = self.amend(passed["quiz_id"], {"q10": KEY_ERROR})
        self.assertNotIn("seeded", reply)
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(len(store.load_quiz_record(self.home, passed["quiz_id"])["seeded"]), 7)


class AmendPlacement(AmendCase):
    placed = False

    def test_a_placement_check_cannot_be_amended(self):
        quiz = [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]
        self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q2",)))
        reply = self.record(None)
        error = self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, reply["quiz_id"], {"q2": KEY_ERROR})
        self.assertIn("testout", error.fix)

    def test_a_placement_check_takes_no_question_left_out_for_a_wrong_key_either(self):
        # C037: its credit is provisional; the refusal's advice is the way to put it right.
        quiz = [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]
        self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q2",)))
        reply = self.record(None)
        error = self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, reply["quiz_id"], {"q1": {"basis": "invalid"}})
        self.assertIn("teach that concept and quiz it", error.fix)

    def test_the_refusal_covers_credit_given_too_generously_and_a_relabel(self):
        # C041: the refusal named only what to do about missing credit, and the
        # instructions said a relabel works on any recorded quiz.
        quiz = [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]
        self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q2",)))
        reply = self.record(None)
        before = self.saved()
        for changes in ({"q2": KEY_ERROR}, {"q1": {"basis": "repeat"}}, {"q2": Relabel.CHANGE}):
            error = self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, reply["quiz_id"], changes)
            self.assertIn("corrected or relabeled", error.message)
            self.assertIn("did not credit", error.fix)
            self.assertIn("quiz new CONCEPT --kind testout", error.fix)
            self.assertIn("credited a concept they do not know", error.fix)
            self.assertIn("quiz new CONCEPT --kind standard", error.fix)
        self.assertEqual(self.saved(), before)


class AShortTestOutsQuestionsAreNotAskedAgain(AmendCase):
    """C413, the review's first finding: a test-out too short to count was remembered in the
    row's `last_testout` alone, which the next test-out overwrites. So once another test-out
    was sat, `quiz new` took the short one's very questions again, whose answers its review
    had shown the learner, and a passed test-out places a chain of concepts. The correction
    that leaves a counted test-out too short takes it out of `quiz_ids` (it no longer counts
    toward the wait), so the same happened there, where 1.15.0 refused. Such a test-out is
    now kept in the row's `short_testouts` as well, which the fresh-questions check reads and
    neither the day's count nor the wait does."""

    CID = "alg_010"
    TITLE = "Solving One-Variable Linear Equations"
    REPEATS = {qid: {"basis": "repeat"} for qid in ("q4", "q5", "q6")}

    def short_by_a_correction(self, quiz):
        """Day 0: a test-out, 5 of 8, which counts; then a correction leaves 5 answers."""
        failed = self.sit(cid=self.CID, kind="testout", quiz=quiz, wrong=("q1", "q2", "q3"))
        self.assertEqual(self.row(self.CID)["quiz_ids"], [failed["quiz_id"]])
        amended = self.amend(failed["quiz_id"], self.REPEATS, now=later(hours=1))
        self.assertEqual((amended["score"]["correct"], amended["score"]["total"]), (2, 5))
        return failed["quiz_id"]

    def short_when_recorded(self, quiz):
        """Day 0: a test-out of 8 with three questions set aside as repeats when it is recorded."""
        self.new(self.CID, "testout", quiz)
        self.submit(answers_for(quiz, ("q1",)))
        reply = self.record({qid: {"set_aside": "repeat"} for qid in self.REPEATS})
        self.assertEqual((reply["score"]["correct"], reply["score"]["total"], reply["passed"]), (4, 5, False))
        return reply["quiz_id"]

    def assertItsQuestionsStayOut(self, route):
        first = with_set(choice_quiz("T 47", 8, 2), 100)
        short_id = route(first)
        row = self.row(self.CID)
        self.assertEqual((row.get("testouts"), row.get("quiz_ids"), row["last_testout"], row["short_testouts"]),
                         (None, None, short_id, [short_id]))
        # Day 1: a fresh test-out, which is taken at once and fails. It is now the row's last.
        second = self.sit(cid=self.CID, kind="testout", quiz=with_set(choice_quiz("U 53", 8, 2), 200),
                          wrong=("q1", "q2", "q3"), now=later(days=1))
        row = self.row(self.CID)
        self.assertEqual((row["testouts"], row["quiz_ids"], row["last_testout"], row["short_testouts"]),
                         ({"date": day(1), "n": 1}, [second["quiz_id"]], second["quiz_id"], [short_id]))
        # The short one counts toward neither the day nor the wait: one failure, one day.
        self.assertTrue(second["say"].endswith("Another test-out on it opens tomorrow, with new questions."),
                        second["say"])
        self.assertIsNone(session.testout_waits(self.state, CUR, self.CID, later(days=2).date()))
        # Day 8: the first test-out's questions, word for word, and then one of them among new ones.
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, self.CID, "testout", first, later(days=8))
        self.assertEqual(error.message, "These are the same questions as the %s test-out of %s."
                         % (self.TITLE, TODAY))
        mostly_new = with_set(choice_quiz("V 59", 8, 2), 300)
        mostly_new[2] = first[2]
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, self.CID, "testout", mostly_new, later(days=8))
        self.assertEqual(error.message, "q3 repeats a question word for word from the %s test-out of %s."
                         % (self.TITLE, TODAY))
        self.new(self.CID, "testout", with_set(choice_quiz("V 59", 8, 2), 300), later(days=8))

    def test_one_a_correction_left_too_short_stays_out_after_the_next_test_out(self):
        self.assertItsQuestionsStayOut(self.short_by_a_correction)

    def test_one_too_short_when_it_was_recorded_stays_out_after_the_next_test_out(self):
        # The same gap, older than C413: nothing but `last_testout` ever named this sitting.
        self.assertItsQuestionsStayOut(self.short_when_recorded)

    def test_a_correction_sent_again_keeps_it_once(self):
        short_id = self.short_by_a_correction(with_set(choice_quiz("T 47", 8, 2), 100))
        self.amend(short_id, {"q8": {"basis": "not_transfer"}}, now=later(hours=2))
        row = self.row(self.CID)
        self.assertEqual((row.get("testouts"), row.get("quiz_ids"), row["last_testout"], row["short_testouts"]),
                         (None, None, short_id, [short_id]))

    def test_the_row_keeps_the_newest_few(self):
        ids = []
        for n in range(C.QUIZ_IDS_KEPT + 2):
            quiz = with_set(choice_quiz("T 47", 8, 2), 100 * (n + 1))
            self.new(self.CID, "testout", quiz, later(hours=n))
            self.submit(answers_for(quiz, ("q1",)), later(hours=n))
            ids.append(self.record({qid: {"set_aside": "repeat"} for qid in self.REPEATS},
                                   now=later(hours=n))["quiz_id"])
        self.assertEqual(self.row(self.CID)["short_testouts"], ids[::-1][:C.QUIZ_IDS_KEPT])

    def test_a_row_of_1_15_which_has_no_such_list_works_as_it_did(self):
        # A row an earlier engine wrote names a short test-out in `last_testout` only.
        first = with_set(choice_quiz("T 47", 8, 2), 100)
        short_id = self.short_when_recorded(first)
        row = self.row(self.CID)
        del row["short_testouts"]
        self.state["concepts"][self.CID] = {name: value for name, value in row.items()
                                            if name in ("last_testout", "mistakes")}
        store.commit(self.home, self.state, "test_setup", {}, START)
        self.assertNotIn("short_testouts", self.saved()["concepts"][self.CID])
        self.assertRaisesCode("E_STALE_QUIZ", self.new, self.CID, "testout", first, later(hours=1))
        again = self.short_when_recorded(with_set(choice_quiz("U 53", 8, 2), 200))
        self.assertEqual(self.row(self.CID)["short_testouts"], [again])
        self.assertEqual(shape.problems(self.saved()), [])
        self.assertEqual(shape.undeclared(self.saved()), [])

    def test_a_test_out_that_counts_is_not_on_the_list(self):
        failed = self.sit(cid=self.CID, kind="testout", quiz=choice_quiz("T 47", 8, 2), wrong=("q1", "q2", "q3"))
        self.assertNotIn("short_testouts", self.row(self.CID))
        self.amend(failed["quiz_id"], {"q4": {"basis": "invalid"}}, now=later(minutes=20))
        self.assertNotIn("short_testouts", self.row(self.CID))


if __name__ == "__main__":
    unittest.main()
