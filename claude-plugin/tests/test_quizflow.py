"""quizflow: starting a quiz, the pending quiz, submitting answers, discarding.

Recording is in test_quizflow_record.py, amending in test_quizflow_amend.py, and
the part 2 additions (sheets, checks, figures, the gate) in test_quizflow_part2.py.
"""

import json
import os
import unittest

from test_quizflow_support import (
    CUR, FIRST, FIRST_TITLE, KEY_MISCONCEPTION, KEY_NUMBER, KEY_RUBRIC, SECOND, START,
    QuizCase, answers_for, choice_quiz, fib, free, judgements_for, later, mc, standard_quiz)
from ettalib import constants as C
from ettalib import quizflow, store


class NewQuiz(QuizCase):

    def test_reply_is_the_learner_view_only(self):
        reply = self.new()
        self.assertEqual(reply["quiz_id"], "q-20261221-150000-alg_001")
        self.assertEqual(reply["kind"], "standard")
        self.assertEqual(reply["concept"], {"id": FIRST, "title": FIRST_TITLE})
        self.assertEqual(reply["n"], 10)
        self.assertEqual(reply["warnings"], [])
        self.assertEqual([q["id"] for q in reply["questions"]], ["q%d" % n for n in range(1, 11)])
        self.assertEqual(reply["questions"][0],
                         {"id": "q1", "type": "multiple_choice", "prompt": "A choose 1",
                          "options": [{"id": "a", "text": "first choice"}, {"id": "b", "text": "second choice"},
                                      {"id": "c", "text": "third choice"}, {"id": "d", "text": "fourth choice"}]})
        self.assertEqual(reply["questions"][5], {"id": "q6", "type": "fill_in_blank", "prompt": "A fill 6"})
        self.assertEqual(reply["questions"][7], {"id": "q8", "type": "free_response", "prompt": "A explain 8"})
        self.assertNoKey(reply)

    def test_the_key_is_sealed_in_the_pending_file(self):
        reply = self.new()
        self.assertDirtyExists(reply)
        self.assertIn("pending/quiz.json", reply["dirty"])
        self.assertIn("state.json", reply["dirty"])
        self.assertNoKey(self.read("pending/quiz.json"))
        pending = store.read_pending(self.home)
        self.assertEqual(pending["quiz_id"], reply["quiz_id"])
        self.assertEqual(pending["public"], reply["questions"])
        self.assertIsNone(pending["answers"])
        self.assertIsNone(pending["objective"])
        self.assertEqual(pending["date"], "2026-12-21")
        sealed = store.unseal(pending["sealed"])
        self.assertTrue(sealed[0]["options"][1]["isCorrect"])
        self.assertEqual(sealed[5]["blanks"], [KEY_NUMBER])

    def test_one_quiz_new_event_and_nothing_changes_on_the_concept(self):
        reply = self.new()
        events = self.events("quiz_new")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"],
                         {"quiz_id": reply["quiz_id"], "kind": "standard", "concept": FIRST, "n": 10})
        self.assertEqual(self.state["concepts"], {})
        self.assertNoKey(self.history_text())

    def test_quiz_id_uses_the_learners_local_time(self):
        self.state["settings"]["utc_offset_minutes"] = -300
        reply = self.new()
        self.assertEqual(reply["quiz_id"], "q-20261221-100000-alg_001")

    def test_quiz_id_never_repeats_a_recorded_quiz(self):
        first = self.sit(quiz=standard_quiz("A"))
        second = self.new(kind="retry", quiz=choice_quiz("B", 4))   # same second, same concept
        self.assertEqual(first["quiz_id"], "q-20261221-150000-alg_001")
        self.assertEqual(second["quiz_id"], "q-20261221-150000-alg_001-2")

    def test_unknown_kind(self):
        self.assertRaisesCode("E_BAD_KIND", self.new, kind="final")

    def test_unknown_concept(self):
        self.assertRaisesCode("E_UNKNOWN_CONCEPT", self.new, cid="alg_999")

    def test_a_concept_quiz_needs_a_concept(self):
        self.assertRaisesCode("E_NO_CONCEPT", self.new, cid=None)

    def test_a_bad_quiz_is_rejected_and_nothing_is_pending(self):
        quiz = standard_quiz()
        quiz[0]["options"][0]["isCorrect"] = True       # two correct options
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, quiz=quiz)
        self.assertIn("q1", error.message)
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertEqual(self.events("quiz_new"), [])

    def test_a_quiz_without_a_transfer_question_is_rejected(self):
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, quiz=choice_quiz("A", 10, transfers=0))
        self.assertIn("transfer", error.message)

    def test_authoring_warnings_are_passed_on(self):
        reply = self.new(quiz=choice_quiz("A", 10, transfers=2))
        self.assertEqual(len(reply["warnings"]), 1)
        self.assertIn("multiple_choice", reply["warnings"][0])

    def test_a_locked_concept_is_refused_with_what_blocks_it(self):
        for kind in ("standard", "review", "retry"):
            error = self.assertRaisesCode("E_LOCKED", self.new, cid=SECOND, kind=kind,
                                          quiz=choice_quiz("A", 4))
            self.assertIn(FIRST_TITLE, error.message)
            self.assertIn("testout", error.fix)
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})

    def test_review_and_retry_need_an_earlier_quiz(self):
        for kind, n in (("review", 5), ("retry", 4)):
            error = self.assertRaisesCode("E_NOT_ATTEMPTED", self.new, kind=kind, quiz=choice_quiz("A", n))
            self.assertIn("standard", error.fix)

    def test_testout_is_only_for_a_concept_never_quizzed(self):
        self.sit()
        self.assertRaisesCode("E_ALREADY_ATTEMPTED", self.new, kind="testout", quiz=choice_quiz("B", 8, 2))

    def test_identical_retake_is_stale(self):
        quiz = standard_quiz("A")
        self.sit(quiz=quiz)
        self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=quiz)
        shuffled = [dict(q, prompt=q["prompt"].upper()) for q in reversed(quiz)]
        self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=shuffled)
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertEqual(self.new(quiz=standard_quiz("B"))["n"], 10)   # fresh questions are fine

    def test_stale_check_survives_a_lost_quiz_record(self):
        quiz = standard_quiz("A")
        reply = self.sit(quiz=quiz)
        os.remove(os.path.join(self.home, "quizzes", "2026-12", reply["quiz_id"] + ".json"))
        self.assertEqual(self.new(quiz=quiz)["n"], 10)


class PendingQuiz(QuizCase):

    def test_a_second_quiz_is_refused_while_one_is_pending(self):
        first = self.new()
        error = self.assertRaisesCode("E_QUIZ_PENDING", self.new, quiz=standard_quiz("B"), now=later(hours=3))
        self.assertIn(first["quiz_id"], error.message)
        self.assertIn("3.0 hours", error.message)
        self.assertIn("quiz discard", error.fix)
        self.assertEqual(store.read_pending(self.home)["quiz_id"], first["quiz_id"])

    def test_pending_is_checked_before_the_new_quiz_is_validated(self):
        self.new()
        self.assertRaisesCode("E_QUIZ_PENDING", self.new, quiz=[])

    def test_a_quiz_expires_after_48_hours(self):
        first = self.new()
        almost = later(hours=C.PENDING_QUIZ_TTL_HOURS, minutes=-1)
        expired = later(hours=C.PENDING_QUIZ_TTL_HOURS)
        self.assertRaisesCode("E_QUIZ_PENDING", self.new, quiz=standard_quiz("B"), now=almost)
        self.assertTrue(quizflow.status(self.home, self.state, almost)["pending"])

        self.assertEqual(quizflow.status(self.home, self.state, expired),
                         {"pending": False, "expired": first["quiz_id"]})
        error = self.assertRaisesCode("E_QUIZ_EXPIRED", self.submit, answers_for(standard_quiz()), now=expired)
        self.assertIn("quiz new", error.fix)

        second = self.new(quiz=standard_quiz("B"), now=expired)
        self.assertEqual(second["quiz_id"], "q-20261223-150000-alg_001")
        self.assertDirtyExists(second)
        kinds = [event["type"] for event in self.events()][-3:]
        self.assertEqual(kinds, ["quiz_new", "quiz_expired", "quiz_new"])
        self.assertEqual(self.events("quiz_expired")[0]["payload"]["quiz_id"], first["quiz_id"])
        self.assertEqual(self.state["concepts"], {}, "an expired quiz carries no penalty")
        self.assertEqual(quizflow.status(self.home, self.state, expired)["quiz_id"], second["quiz_id"])

    def test_submitting_restarts_the_clock(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz), now=later(hours=40))
        # 50 hours after it was made, but only 10 after the learner handed it in.
        reply = self.record(judgements_for(quiz), now=later(hours=50))
        self.assertEqual(reply["score"]["correct"], 10)

    def test_an_expired_bad_replacement_leaves_the_old_quiz_alone(self):
        self.new()
        expired = later(hours=49)
        self.assertRaisesCode("E_BAD_QUIZ", self.new, quiz=[], now=expired)
        self.assertEqual(self.events("quiz_expired"), [])

    def test_status_with_nothing_pending(self):
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})

    def test_status_while_awaiting_answers(self):
        reply = self.new()
        status = quizflow.status(self.home, self.state, later(minutes=90))
        self.assertEqual(status, {"pending": True, "quiz_id": reply["quiz_id"], "kind": "standard",
                                  "concept": {"id": FIRST, "title": FIRST_TITLE}, "title": FIRST_TITLE,
                                  "age_hours": 1.5,
                                  "phase": "awaiting_answers", "questions": reply["questions"],
                                  "answered": []})
        self.assertNoKey(status)

    def test_status_while_awaiting_judgement(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",), blank=("q2", "q8")))
        status = quizflow.status(self.home, self.state, START)
        self.assertEqual(status["phase"], "awaiting_judgement")
        self.assertEqual(status["answered"], ["q1", "q3", "q4", "q5", "q6", "q7", "q9", "q10"])
        self.assertIn("quiz record", status["next_step"])
        self.assertNoKey(status)
        self.assertNotIn("verdict", json.dumps(status))


class Submit(QuizCase):

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.quiz[6] = dict(fib("A fill 7"), common_wrong=[{"answer": "5", "misconception": "off_by_some"}])
        self.new(quiz=self.quiz)

    def test_answers_are_sorted_into_the_tutors_lists(self):
        answers = answers_for(self.quiz, wrong=("q1", "q7"), blank=("q2",))
        answers["answers"]["q6"] = "x = 31337 or x = -31337"          # the checker cannot read this
        reply = self.submit(answers)
        self.assertEqual(reply["quiz_id"], "q-20261221-150000-alg_001")
        self.assertEqual(reply["auto_correct"], ["q3", "q4", "q5", "q9", "q10"])
        self.assertEqual(reply["blank"], ["q2"])
        self.assertEqual(reply["to_verify"], [
            {"id": "q1", "type": "multiple_choice", "prompt": "A choose 1",
             "learner_answer": "first choice", "key": "second choice",
             "explanation": "KEY-EXPLANATION for A choose 1", "misconception": KEY_MISCONCEPTION},
            {"id": "q7", "type": "fill_in_blank", "prompt": "A fill 7", "learner_answer": "5",
             "key": KEY_NUMBER, "explanation": "KEY-EXPLANATION for A fill 7",
             "misconception": "off_by_some"}])
        self.assertEqual(reply["to_judge"], [
            {"id": "q6", "type": "fill_in_blank", "prompt": "A fill 6",
             "learner_answer": "x = 31337 or x = -31337", "accepted": [KEY_NUMBER],
             "explanation": "KEY-EXPLANATION for A fill 6"},
            {"id": "q8", "type": "free_response", "prompt": "A explain 8",
             "learner_answer": "my reasoning for q8", "rubric": KEY_RUBRIC + ": 1 point for the idea.",
             "explanation": "KEY-EXPLANATION for A explain 8"}])
        self.assertEqual(reply["instructions"], quizflow.INSTRUCTIONS)
        self.assertTrue(reply["instructions"].startswith("Do not reveal anything yet."))
        self.assertDirtyExists(reply)

    def test_what_is_stored_stays_sealed_and_out_of_the_history(self):
        answers = answers_for(self.quiz, wrong=("q1", "q6", "q7"))   # so no answer happens to spell the key
        answers["answers"]["q8"] = "zebra-42 is my reasoning"
        self.submit(answers)
        pending_text = self.read("pending/quiz.json")
        self.assertNoKey(pending_text)
        self.assertNotIn("incorrect", pending_text)
        self.assertIn("zebra-42", pending_text)             # the learner's own words are kept as they are
        self.assertNotIn("zebra-42", self.history_text())
        event = self.events("quiz_submit")[0]
        self.assertEqual(event["payload"], {"quiz_id": "q-20261221-150000-alg_001", "answered": 10, "blank": 0})
        self.assertEqual(self.state["concepts"], {}, "submitting grades nothing into the record")

    def test_missing_answers_are_listed_and_nothing_is_stored(self):
        answers = {"q1": "b", "q3": "b"}
        error = self.assertRaisesCode("E_INCOMPLETE", self.submit, answers)
        self.assertIn("q2, q4, q5, q6, q7, q8, q9, q10", error.message)
        self.assertNotIn("q1,", error.message)
        self.assertIn("--blank-rest", error.fix)
        self.assertEqual(quizflow.status(self.home, self.state, START)["phase"], "awaiting_answers")
        self.assertEqual(self.events("quiz_submit"), [])

    def test_blank_rest_counts_the_missing_ones_as_blank(self):
        reply = self.submit({"q1": "b", "q3": "b"}, blank_rest=True)
        self.assertEqual(reply["auto_correct"], ["q1", "q3"])
        self.assertEqual(reply["blank"], ["q2", "q4", "q5", "q6", "q7", "q8", "q9", "q10"])
        self.assertEqual(reply["to_verify"], [])
        self.assertEqual(reply["to_judge"], [], "a blank free response needs no score")
        result = self.record()
        self.assertEqual(result["score"], {"correct": 2, "total": 10, "percent": 20})
        self.assertEqual(result["review"][1]["your_answer"], "(blank)")

    def test_unknown_question_ids_are_refused(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q11"] = "b"
        error = self.assertRaisesCode("E_UNKNOWN_QUESTION", self.submit, answers)
        self.assertIn("q11", error.message)
        self.assertIn("q10", error.fix)

    def test_bare_object_and_loose_ids_are_accepted(self):
        answers = answers_for(self.quiz)["answers"]
        answers["Q1 "] = answers.pop("q1")
        answers["2"] = answers.pop("q2")
        answers["q6"] = 31337                     # a JSON number
        reply = self.submit(answers)              # no {"answers": ...} wrapper
        self.assertEqual(reply["auto_correct"], ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q9", "q10"])

    def test_an_answer_that_is_not_text_is_refused(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q8"] = ["part one", "part two"]
        error = self.assertRaisesCode("E_BAD_ANSWERS", self.submit, answers)
        self.assertIn("q8", error.message)
        self.assertRaisesCode("E_BAD_FILE", self.submit, ["b"] * 10)

    def test_long_answers_are_truncated(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q8"] = "  " + "x" * (C.ANSWER_MAX_CHARS + 500)
        reply = self.submit(answers)
        self.assertEqual(len(reply["to_judge"][0]["learner_answer"]), C.ANSWER_MAX_CHARS)

    def test_submitting_again_replaces_the_answers(self):
        everything = tuple("q%d" % n for n in range(1, 11))
        first = self.submit(answers_for(self.quiz, wrong=everything))
        self.assertEqual(first["auto_correct"], [])
        second = self.submit(answers_for(self.quiz))
        self.assertEqual(len(second["auto_correct"]), 9)
        result = self.record(judgements_for(self.quiz))
        self.assertEqual(result["score"]["correct"], 10)
        self.assertEqual(self.row()["attempts"], 1)
        self.assertEqual(len(self.events("quiz_submit")), 2)

    def test_judging_returns_the_lists_again_without_changing_anything(self):
        self.assertRaisesCode("E_NOT_SUBMITTED", quizflow.judging, self.home, self.state, START)
        submitted = self.submit(answers_for(self.quiz, wrong=("q1", "q7")))
        events_before = len(self.events())
        again = quizflow.judging(self.home, self.state, later(hours=5))
        submitted.pop("dirty")
        self.assertEqual(again, submitted)
        self.assertEqual(len(self.events()), events_before)

    def test_nothing_to_submit_to(self):
        quizflow.discard(self.home, self.state, START)
        error = self.assertRaisesCode("E_NO_PENDING_QUIZ", self.submit, answers_for(self.quiz))
        self.assertIn("quiz new", error.fix)


class Discard(QuizCase):

    def test_discard_drops_the_quiz_without_penalty(self):
        quiz = standard_quiz()
        started = self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1", "q2", "q3", "q4", "q5")))
        reply = quizflow.discard(self.home, self.state, later(minutes=5))
        self.assertEqual(reply["discarded"], started["quiz_id"])
        self.assertDirtyExists(reply)
        self.assertNotIn("pending/quiz.json", reply["dirty"])
        self.assertEqual(reply["removed"], ["pending/quiz.json"])
        self.assertFalse(self.exists("pending/quiz.json"))
        self.assertEqual(quizflow.status(self.home, self.state, later(minutes=5)), {"pending": False})
        self.assertEqual(self.state["concepts"], {})
        self.assertEqual(self.state["xp"]["total"], 0)
        self.assertEqual(self.events("quiz_discard")[0]["payload"],
                         {"quiz_id": started["quiz_id"], "kind": "standard", "concept": FIRST})
        self.assertEqual(self.saved()["concepts"], {})

    def test_a_closed_marker_left_by_part_1_holds_no_quiz(self):
        # Part 1 overwrote the file with a marker instead of deleting it.
        store.write_pending(self.home, {"quiz_id": None, "closed": {"quiz_id": "q-x", "how": "recorded"}})
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertRaisesCode("E_NO_PENDING_QUIZ", quizflow.discard, self.home, self.state, START)
        self.assertEqual(self.new()["n"], 10)

    def test_nothing_to_discard(self):
        self.assertRaisesCode("E_NO_PENDING_QUIZ", quizflow.discard, self.home, self.state, START)

    def test_a_new_quiz_can_follow_a_discard(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        quizflow.discard(self.home, self.state, START)
        self.assertEqual(self.new(quiz=quiz)["n"], 10)     # never recorded, so not a stale retake

    def test_an_expired_quiz_can_still_be_discarded(self):
        started = self.new()
        reply = quizflow.discard(self.home, self.state, later(days=5))
        self.assertEqual(reply["discarded"], started["quiz_id"])


class OtherKindsStart(QuizCase):

    def test_testout_may_start_on_a_locked_concept(self):
        reply = self.new(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2))
        self.assertEqual(reply["concept"]["id"], "alg_010")
        self.assertEqual(reply["quiz_id"], "q-20261221-150000-alg_010")

    def test_question_counts_follow_the_kind(self):
        self.sit()
        for kind, n in (("review", 3), ("retry", 6), ("standard", 7)):
            self.assertRaisesCode("E_BAD_QUIZ", self.new, kind=kind, quiz=choice_quiz("N", n))

    def test_placement_is_refused_once_placed(self):
        self.state["onboarding"]["placement"] = {"date": "2026-12-01", "correct": 3, "total": 6,
                                                 "passed": [], "rung": 1, "seeded": 4, "skipped": False}
        self.assertRaisesCode("E_ALREADY_PLACED", self.new, cid=None, kind="placement", quiz=[mc("p")] * 6)

    def test_free_response_only_quiz_starts(self):
        quiz = [free("F %d" % n, transfer=n == 4) for n in range(1, 5)]
        self.sit()
        reply = self.new(kind="retry", quiz=quiz)
        self.assertEqual([q["type"] for q in reply["questions"]], ["free_response"] * 4)
        self.assertNoKey(reply)


if __name__ == "__main__":
    unittest.main()
