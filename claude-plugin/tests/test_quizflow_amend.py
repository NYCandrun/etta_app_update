"""quizflow: amending a recorded quiz after the learner (rightly) disputes a result.
Amending a mixed or milestone sheet is tested in test_quizflow_part2.py."""

import unittest

from test_quizflow_support import (
    CUR, FIRST, OPENED_BY_FIRST, START, TODAY, QuizCase, answers_for, choice_quiz, day,
    judgements_for, later, mc, standard_quiz)
from ettalib import constants as C
from ettalib import placement, quizflow, sm2, store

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
                                            "status_before": "in_progress", "status_after": "completed"})
        self.assertEqual(reply["gate"], {"cleared": True, "newly": True, "mastery": 1.0})
        self.assertEqual(reply["schedule"], {"quality": "good", "interval_days": 6, "next_review": day(6)})
        self.assertEqual([item["id"] for item in reply["unlocked"]], OPENED_BY_FIRST)
        self.assertEqual(reply["next_up"]["id"], "alg_002")
        self.assertIn("is now complete", reply["say"])
        self.assertEqual(reply["review"][9], {"id": "q10", "prompt": "A apply 10", "verdict": "correct",
                                              "your_answer": "first choice"})
        self.assertDirtyExists(reply)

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
        self.assertEqual(row["recent"], [{"date": TODAY, "kind": "standard", "percent": 100}],
                         "the quiz is listed once, with its new score")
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
        self.assertIn("**Score: 9 of 10 (90%)** - Pass", report)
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
        second = self.sit(kind="retry", quiz=choice_quiz("B", 4, 0), wrong=("q1",))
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
        self.assertIn("Next review in 3 days (2026-12-27)", reply["say"])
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
        self.assertEqual(self.first["score"], {"correct": 6, "total": 10, "percent": 65})
        self.assertIs(self.first["passed"], False)

    def test_a_verdict_only_moves_up(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "incorrect", "basis": "regrade"}})
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q4": KEY_ERROR})     # q4 was already correct
        self.assertIn("only raise", error.message)

    def test_a_basis_is_required(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "correct"}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": {"verdict": "correct", "basis": "learner_insisted"}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": "correct"})

    def test_unknown_question_quiz_or_empty_changes(self):
        self.assertUnchangedAfter("E_UNKNOWN_QUESTION", {"q11": KEY_ERROR})
        self.assertUnchangedAfter("E_BAD_AMEND", {})
        self.assertRaisesCode("E_UNKNOWN_QUIZ", self.amend, "q-20200101-000000-alg_001", {"q1": KEY_ERROR})

    def test_one_bad_change_stops_them_all(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q1": KEY_ERROR, "q4": KEY_ERROR})
        self.assertNotIn("amended", store.load_quiz_record(self.home, self.quiz_id))

    def test_two_changes_at_once_can_turn_a_fail_into_a_pass(self):
        reply = self.amend(self.quiz_id, {"q1": KEY_ERROR, "q2": {"verdict": "correct", "basis": "equivalent_answer"}})
        self.assertEqual(reply["amended"], ["q1", "q2"])
        self.assertEqual(reply["score"], {"correct": 8, "total": 10, "percent": 85})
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
        self.assertEqual(reply["score"], {"correct": 7, "total": 10, "percent": 68})
        self.assertEqual(reply["review"][7]["verdict"], "correct")
        self.assertEqual(self.row()["window"][7], 1)
        self.assertNotIn("A explain 8", [m["q"] for m in self.row()["mistakes"]])

    def test_free_response_raised_but_still_short(self):
        reply = self.amend(self.quiz_id, {"q8": {"basis": "regrade", "score": 0.6}})
        self.assertEqual(reply["score"], {"correct": 6, "total": 10, "percent": 66})
        self.assertEqual(reply["review"][7]["verdict"], "incorrect")
        self.assertEqual(reply["review"][7]["pattern"], "no_reasoning")
        self.assertEqual(self.row()["window"][7], 0)

    def test_free_response_score_cannot_go_down_or_contradict_the_verdict(self):
        self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.4}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.5}})
        self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": "0.9"}})
        error = self.assertUnchangedAfter("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.6, "verdict": "correct"}})
        self.assertIn("contradicts", error.message)

    def test_free_response_marked_correct_without_a_score_gets_full_marks(self):
        reply = self.amend(self.quiz_id, {"q8": {"verdict": "correct", "basis": "regrade"}})
        self.assertEqual(reply["score"], {"correct": 7, "total": 10, "percent": 70})

    def test_xp_is_never_taken_back(self):
        xp_before = self.xp()
        reply = self.amend(self.quiz_id, {"q1": KEY_ERROR})
        self.assertEqual(reply["xp"], [])
        self.assertEqual(self.xp(), xp_before)
        self.assertNotIn("level", reply)


class AmendAReview(AmendCase):

    def test_the_review_is_regraded_on_top_of_the_first_quiz(self):
        self.sit(quiz=standard_quiz("A"))
        before_review = self.row()
        review = self.sit(kind="review", quiz=choice_quiz("B", 5), wrong=("q1",), now=later(days=6))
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
        self.sit(quiz=standard_quiz("A"), now=later(days=1))
        self.assertRaisesCode("E_AMEND_TOO_LATE", self.amend, failed["quiz_id"], {"q1": KEY_ERROR})

    def test_a_passed_testout_amended_does_not_seed_again(self):
        passed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q8",))
        self.assertEqual(passed["mastery"]["status_after"], "in_progress")
        reply = self.amend(passed["quiz_id"], {"q8": KEY_ERROR})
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


if __name__ == "__main__":
    unittest.main()
