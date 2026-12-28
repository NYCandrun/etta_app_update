"""quizflow: starting a quiz, the pending quiz, submitting answers, discarding.

Recording is in test_quizflow_record.py, amending in test_quizflow_amend.py, and
the part 2 additions (sheets, checks, figures, the gate) in test_quizflow_part2.py.

The support fixture gives every multiple-choice question the same four options and the
same right answer, so two quizzes on one concept whose prompts held the same numbers
would look like one question reworded. A quiz written fresh after another on the same
concept therefore carries a number of its own in its tag ("B 102", not "B").
"""

import json
import os
import unittest
from unittest import mock

from test_quizflow_support import (
    CUR, FIRST, FIRST_TITLE, KEY_MISCONCEPTION, KEY_NUMBER, KEY_RUBRIC, SECOND, START,
    QuizCase, answers_for, apart_from_same_place, choice_quiz, completed_row, day, fib, free, judgments_for,
    later, mc, same_place, standard_quiz, varied)
from ettalib import constants as C
from ettalib import quizflow, store


class NewQuiz(QuizCase):

    def test_a_quiz_that_draws_a_warning_is_held_back_when_asked(self):
        # C325: the command line asks for this, so that a warning is read while the quiz file
        # can still be corrected. Nothing is sealed and nothing is written.
        before = (self.history_text(), self.saved())
        error = self.assertRaisesCode("E_QUIZ_WARNINGS", quizflow.new, self.home, self.state, CUR, FIRST,
                                      "standard", standard_quiz(), START, accept_warnings=False)
        self.assertEqual(error.message, "The quiz was not sealed. It draws 1 warning(s):\n- " + same_place(7))
        self.assertIn("--accept-warnings", error.fix)
        self.assertIn("quiz new again", error.fix)
        self.assertEqual((self.history_text(), self.saved()), before)
        self.assertFalse(self.exists("pending/quiz.json"))
        self.assertFalse(quizflow.status(self.home, self.state, START)["pending"])
        # The same file with the warning accepted is sealed, and the reply still carries it.
        self.assertEqual(self.new()["warnings"], [same_place(7)])

    def test_a_quiz_without_a_warning_is_sealed_at_once(self):
        # C325
        reply = quizflow.new(self.home, self.state, CUR, FIRST, "standard", varied(standard_quiz()), START,
                             accept_warnings=False)
        self.assertEqual(reply["warnings"], [])
        self.assertTrue(self.exists("pending/quiz.json"))

    def test_a_problem_or_a_repeat_is_reported_before_a_warning(self):
        # C325: a refusal that needs the file rewritten anyway comes first.
        self.sit()
        self.assertRaisesCode("E_STALE_QUIZ", quizflow.new, self.home, self.state, CUR, FIRST, "retry",
                              standard_quiz()[:4] + [mc("A apply 9", transfer=True)], later(hours=1),
                              accept_warnings=False)
        self.assertRaisesCode("E_BAD_QUIZ", quizflow.new, self.home, self.state, CUR, FIRST, "retry",
                              standard_quiz("B")[:2], later(hours=1), accept_warnings=False)

    def test_reply_is_the_learner_view_only(self):
        reply = self.new()
        self.assertEqual(reply["quiz_id"], "q-20261221-150000-alg_001")
        self.assertEqual(reply["kind"], "standard")
        self.assertEqual(reply["concept"], {"id": FIRST, "title": FIRST_TITLE})
        self.assertEqual(reply["n"], 10)
        # C398: the fixture's right option is always "b", which now draws a warning of its own.
        self.assertEqual(reply["warnings"], [same_place(7)])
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
        second = self.new(kind="retry", quiz=choice_quiz("B 102", 4))   # same second, same concept
        self.assertEqual(first["quiz_id"], "q-20261221-150000-alg_001")
        self.assertEqual(second["quiz_id"], "q-20261221-150000-alg_001-2")

    def test_unknown_kind(self):
        error = self.assertRaisesCode("E_BAD_KIND", self.new, kind="final")
        self.assertEqual(error.message, 'Unknown quiz kind "final".')     # C443: once 'final'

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
        warnings = apart_from_same_place(reply["warnings"], 10)     # C398: the fixture's own
        self.assertEqual(len(warnings), 1)
        self.assertIn("multiple_choice", warnings[0])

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
        self.assertEqual(self.new(quiz=standard_quiz("B 102"))["n"], 10)   # fresh questions are fine

    def test_stale_check_survives_a_lost_quiz_record(self):
        quiz = standard_quiz("A")
        reply = self.sit(quiz=quiz)
        os.remove(os.path.join(self.home, "quizzes", "2026-12", reply["quiz_id"] + ".json"))
        self.assertEqual(self.new(quiz=quiz)["n"], 10)


def plate(prompt):
    """A rectangle's area from its perimeter (34) and diagonal (13): the sides are 5 and 12."""
    return dict(fib(prompt), blanks=["60"])


def smallest_set(number):
    return dict(mc("What is the smallest of these sets that contains %s?" % number), options=[
        {"id": "a", "text": "the natural numbers", "isCorrect": False},
        {"id": "b", "text": "the integers", "isCorrect": True},
        {"id": "c", "text": "the rational numbers", "isCorrect": False},
        {"id": "d", "text": "the real numbers", "isCorrect": False}])


def prime_choice(prompt):
    return dict(mc(prompt), options=[{"id": "a", "text": "4", "isCorrect": False},
                                     {"id": "b", "text": "7", "isCorrect": True},
                                     {"id": "c", "text": "9", "isCorrect": False},
                                     {"id": "d", "text": "15", "isCorrect": False}])


class FreshQuestions(QuizCase):
    """A question the learner has seen answered is refused, word for word or reworded, from
    any of the last few quizzes on the concept, not only the last one."""

    def test_a_question_from_the_third_last_quiz_is_refused(self):
        first = standard_quiz("A")
        self.sit(quiz=first, wrong=("q9", "q10"))
        self.sit(kind="review", quiz=choice_quiz("V 122", 5), wrong=("q1",), now=later(days=1))
        self.sit(kind="review", quiz=choice_quiz("W 123", 5), wrong=("q1",), now=later(days=2))
        reused = standard_quiz("B 102")
        reused[2] = first[2]
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=reused, now=later(days=3))
        self.assertEqual(error.message, "q3 repeats a question word for word from the Real Number System "
                                        "quiz of 2026-12-21.")
        self.assertEqual(len(self.row()["quiz_ids"]), 3)
        self.assertEqual(self.new(quiz=standard_quiz("B 102"), now=later(days=3))["n"], 10)

    def test_a_reworded_copy_with_the_same_numbers_and_answer_is_refused(self):
        first = standard_quiz("A")
        first[5] = plate("A rectangular plate has a perimeter of 34 cm and a diagonal of 13 cm. "
                         "What is its area in square centimeters?")
        self.sit(quiz=first)
        reworded = standard_quiz("B 102")
        reworded[5] = plate("A metal sheet is cut as a rectangle whose diagonal measures 13 cm and whose "
                            "perimeter is 34 cm. Find its area in square centimeters.")
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=reworded, now=later(days=6))
        # C331: the message says what matched, not what the author did (a different problem
        # with the same numbers and answer is matched too), and what will clear it.
        self.assertEqual(error.message, "q6 has the same numbers or options and the same answer as a question "
                                        "from the Real Number System quiz of 2026-12-21: change the numbers; "
                                        "a new setting alone is not enough.")
        self.assertIn("with new numbers", error.fix)
        self.assertNotIn("or a new setting", error.fix)

    def test_a_derivation_asked_again_without_its_formulas_is_accepted(self):
        # "Derive the quadratic formula" is the objective: it has no other numbers to be asked
        # with, and the refusal asked only for new numbers.
        prompt = "Derive $x = (-b + \\sqrt{b^2 - 4ac})/(2a)$ from $ax^2 + bx + c = 0$."
        first = standard_quiz("A")
        first[7] = dict(first[7], prompt=prompt)
        self.sit(quiz=first)
        again = standard_quiz("B 102")
        again[7] = dict(again[7], prompt=prompt.replace("Derive", "Show how to get"))
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=again, now=later(days=6))
        self.assertIn("ask again for the same derivation in other words, with its formulas left out", error.fix)
        again[7]["prompt"] = "Complete the square on the general quadratic equation to derive the quadratic formula."
        self.assertEqual(self.new(quiz=again, now=later(days=6))["n"], 10)

    def test_a_quiz_whose_title_begins_with_the_is_named_with_one_article(self):
        # C440: "from the The Coordinate Plane quiz of ...". A title that brings its own
        # article gives it up after "the", in each of the three messages.
        self.set_rows({FIRST: completed_row()})
        cid = "alg_019"
        self.assertEqual(CUR.meta(cid)["title"], "The Coordinate Plane")
        first = standard_quiz("A")
        first[5] = plate("A rectangular plate has a perimeter of 34 cm and a diagonal of 13 cm. "
                         "What is its area in square centimeters?")
        self.sit(cid=cid, quiz=first)
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, cid=cid, quiz=first, now=later(days=6))
        self.assertEqual(error.message, "These are the same questions as the Coordinate Plane quiz of 2026-12-21.")
        reused = standard_quiz("B 102")
        reused[2] = first[2]
        reused[5] = plate("A metal sheet is cut as a rectangle whose diagonal measures 13 cm and whose "
                          "perimeter is 34 cm. Find its area in square centimeters.")
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, cid=cid, quiz=reused, now=later(days=6))
        self.assertEqual(error.message,
                         "q3 repeats a question word for word from the Coordinate Plane quiz of 2026-12-21. "
                         "q6 has the same numbers or options and the same answer as a question from the "
                         "Coordinate Plane quiz of 2026-12-21: change the numbers; a new setting alone is "
                         "not enough.")
        self.assertNotIn("the The", error.message)

    def test_the_same_options_and_answer_under_a_new_prompt_are_refused(self):
        first = standard_quiz("A")
        first[0] = prime_choice("Which of these numbers is prime?")
        self.sit(quiz=first)
        again = standard_quiz("B 102")
        again[0] = prime_choice("Pick the number that has exactly two factors.")
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=again, now=later(days=6))
        # C331: reworded as above.
        self.assertTrue(error.message.startswith("q1 has the same numbers or options and the same answer as a "
                                                 "question from the Real Number System quiz"), error.message)

    def test_an_earlier_record_that_cannot_be_read_is_said(self):
        # C033: on a working copy that holds only some quiz records the check compared with
        # fewer quizzes than it names, and said nothing. Now the quiz is held back (C325)
        # until the records are copied in, or sealed with the warning when it is accepted.
        first = self.sit(quiz=standard_quiz("A"))
        second = self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        for reply in (first, second):
            os.remove(os.path.join(self.home, "quizzes", "2026-12", reply["quiz_id"] + ".json"))
        fresh = varied(standard_quiz("B 102"))
        warning = ("the fresh-questions check could not read 2 earlier quiz records (quizzes/2026-12/%s.json, "
                   "quizzes/2026-12/%s.json), so these questions were not compared with them: on a working "
                   "copy, copy those files in from the learner's folder and call quiz new again"
                   % (second["quiz_id"], first["quiz_id"]))
        error = self.assertRaisesCode("E_QUIZ_WARNINGS", quizflow.new, self.home, self.state, CUR, FIRST,
                                      "standard", fresh, later(days=3), accept_warnings=False)
        self.assertIn(warning, error.message)
        self.assertEqual(self.new(quiz=fresh, now=later(days=3))["warnings"], [warning])

    def test_with_every_earlier_record_there_nothing_is_said(self):
        # C033
        self.sit(quiz=standard_quiz("A"))
        self.assertEqual(self.new(quiz=varied(standard_quiz("B 102")), now=later(days=3))["warnings"], [])

    def test_the_same_word_options_over_a_new_number_are_a_new_question(self):
        first = standard_quiz("A")
        first[0] = smallest_set("-3")
        self.sit(quiz=first)
        again = standard_quiz("B 102")
        again[0] = smallest_set("-8")
        self.assertEqual(self.new(quiz=again, now=later(days=6))["n"], 10)

    def test_a_row_saved_before_quiz_ids_were_kept_still_checks_its_last_quiz(self):
        quiz = standard_quiz("A")
        self.sit(quiz=quiz)
        row = store.row(self.state, FIRST)
        del row["quiz_ids"]
        store.set_row(self.state, FIRST, row)
        self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=quiz, now=later(days=6))
        reply = self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=6))
        self.assertEqual(self.row()["quiz_ids"], [reply["quiz_id"], "q-20261221-150000-alg_001"],
                         "the list starts from the last quiz the row remembers")


class HowToAnswer(QuizCase):
    """quiz new says how to answer, from the question types alone: it never hints at a key."""

    def test_the_same_types_give_the_same_words_whatever_the_keys(self):
        # The right option is b and the blank "4" in one quiz, option c and "46" in the other.
        one = [mc("A choose 1"), dict(fib("A fill 2"), blanks=["4"]), mc("A apply 3", transfer=True)]
        other = [dict(mc("B choose 1"), options=[dict(option, isCorrect=option["id"] == "c")
                                                 for option in mc("B choose 1")["options"]]),
                 dict(fib("B fill 2"), blanks=["46"]), mc("B apply 3", transfer=True)]
        said = self.new(quiz=one + [mc("A item %d" % n) for n in range(4, 11)])["say"]
        quizflow.discard(self.home, self.state, START)
        again = self.new(quiz=other + [mc("B item %d" % n) for n in range(4, 11)])["say"]
        self.assertEqual(said, again)
        self.assertFalse(any(ch.isdigit() for ch in said), said)
        self.assertEqual(said, quizflow.how_to_answer({"multiple_choice", "fill_in_blank"}))

    def test_a_written_question_changes_the_words(self):
        with_free = quizflow.how_to_answer({"multiple_choice", "fill_in_blank", "free_response"})
        self.assertEqual(with_free,
                         "Answer all of them in one reply, numbered to match the questions: the letter for a "
                         "multiple-choice question, a number for a fill-in, your work for a written answer. "
                         # The teaching check on 1.14 (finding 3): "working" as a noun is British.
                         "Work on paper is welcome, and a photo of it is fine. If you're unsure of one, "
                         "give it your best try and say so: one left blank counts as wrong.")
        self.assertNotEqual(with_free, quizflow.how_to_answer({"multiple_choice", "fill_in_blank"}))
        self.assertEqual(self.new()["say"], with_free)

    def test_one_question_at_a_time_asks_for_one_answer_per_reply(self):
        said = quizflow.how_to_answer({"multiple_choice"}, "one")
        self.assertTrue(said.startswith("Answer one question per reply"), said)


class SaveAnswers(QuizCase):
    """quiz save keeps the answers given so far when the learner stops partway."""

    def setUp(self):
        super().setUp()
        self.started = self.new(kind="standard", quiz=standard_quiz())

    def test_saved_answers_show_in_the_status_without_the_key(self):
        reply = quizflow.save(self.home, self.state, {"answers": {"q1": "b", "q6": "12"}}, START)
        self.assertEqual(reply["saved"], ["q1", "q6"])
        self.assertEqual(reply["answered"], ["q1", "q6"])
        self.assertEqual(len(reply["missing"]), 8)
        self.assertDirtyExists(reply)
        status = quizflow.status(self.home, self.state, later(minutes=5))
        self.assertEqual(status["phase"], "awaiting_answers")
        self.assertEqual(status["answered"], ["q1", "q6"])
        self.assertEqual(status["saved_answers"], {"q1": "b", "q6": "12"})
        self.assertNoKey(status)
        self.assertNotIn("verdict", json.dumps(status))
        event = self.events("quiz_save")[0]
        self.assertEqual(event["payload"], {"quiz_id": self.started["quiz_id"], "saved": ["q1", "q6"],
                                            "answered": 2})
        self.assertNotIn('"12"', self.history_text(), "the history never keeps the learner's words")

    def test_submit_starts_from_the_saved_answers_and_the_file_replaces_them(self):
        answers = answers_for(standard_quiz())["answers"]
        first = {qid: answers[qid] for qid in ("q1", "q2", "q3", "q4", "q5")}
        first["q1"] = "a"
        quizflow.save(self.home, self.state, first, START)
        quizflow.save(self.home, self.state, {"q2": "a"}, later(minutes=1))      # replaces the saved q2
        rest = {qid: answers[qid] for qid in ("q6", "q7", "q8", "q9", "q10")}
        rest["q2"] = "b"                                                        # the file wins
        reply = self.submit(rest, now=later(minutes=2))
        self.assertEqual([item["id"] for item in reply["to_verify"]], ["q1"])
        self.assertEqual(reply["blank"], [])
        recorded = self.record(judgments_for(standard_quiz()), now=later(minutes=3))
        self.assertEqual(recorded["score"]["correct"], 9)
        self.assertNotIn("saved_answers", store.read_pending(self.home) or {})

    def test_a_file_in_both_forms_at_once_is_refused_and_nothing_is_saved(self):
        # C442: quiz save reads the answers file as quiz submit does, and dropped the same way.
        error = self.assertRaisesCode("E_BAD_FILE", quizflow.save, self.home, self.state,
                                      {"answers": {"q1": "b"}, "q6": "12"}, START)
        self.assertEqual(error.message, 'The answers file holds "answers" and, beside it, "q6": beside "answers" '
                                        'nothing is read, so "q6" would be dropped.')
        error = self.assertRaisesCode("E_BAD_FILE", quizflow.save, self.home, self.state, {"answers": "b"}, START)
        self.assertEqual(error.message, 'The answers file holds "answers": "b", which is not a JSON object '
                                        "keyed by question id.")
        self.assertIn("Nothing was changed.", error.fix)
        status = quizflow.status(self.home, self.state, later(minutes=5))
        self.assertEqual((status["phase"], status["answered"]), ("awaiting_answers", []))
        self.assertEqual(self.events("quiz_save"), [])
        self.assertEqual(quizflow.save(self.home, self.state, {"q1": "b", "q6": "12"}, START)["saved"], ["q1", "q6"])
        self.assertEqual(quizflow.save(self.home, self.state, {"answers": {"q2": "b"}}, START)["saved"], ["q2"])

    def test_the_two_commands_ask_one_function_what_the_file_holds(self):
        with mock.patch.object(quizflow, "_answers_given", side_effect=quizflow._answers_given) as asked:
            quizflow.save(self.home, self.state, {"answers": {"q1": "b"}}, START)
            self.submit(answers_for(standard_quiz()))
        self.assertEqual(asked.call_count, 2)

    def test_saving_is_refused_once_the_answers_are_in(self):
        self.submit(answers_for(standard_quiz()))
        self.assertRaisesCode("E_ANSWERS_IN", quizflow.save, self.home, self.state, {"q1": "b"}, START)

    def test_saving_does_not_extend_the_quiz_and_discard_still_drops_it(self):
        quizflow.save(self.home, self.state, {"q1": "b"}, later(hours=40))
        expired = later(hours=C.PENDING_QUIZ_TTL_HOURS)
        self.assertRaisesCode("E_QUIZ_EXPIRED", quizflow.save, self.home, self.state, {"q2": "b"}, expired)
        self.assertRaisesCode("E_QUIZ_EXPIRED", self.submit, answers_for(standard_quiz()), now=expired)
        reply = quizflow.discard(self.home, self.state, expired)
        self.assertEqual(reply["discarded"], self.started["quiz_id"])
        self.assertFalse(self.exists("pending/quiz.json"))

    def test_discard_after_a_save_drops_the_saved_answers_too(self):
        quizflow.save(self.home, self.state, {"q1": "b"}, START)
        quizflow.discard(self.home, self.state, START)
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertEqual(self.new(quiz=standard_quiz())["n"], 10)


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

    def test_a_quiz_left_unfinished_is_still_there_at_the_next_sitting(self):
        # It ended after 48 hours: whoever studies every other evening, twice a week or once a
        # week lost the answers they had saved.
        first = self.new()
        quizflow.save(self.home, self.state, {"answers": {"q1": "b", "q2": "a"}}, START)
        for back in (later(days=2, minutes=20), later(days=4), later(days=7, hours=5)):
            status = quizflow.status(self.home, self.state, back)
            self.assertEqual((status["pending"], status["quiz_id"]), (True, first["quiz_id"]), back)
        self.submit(answers_for(standard_quiz()), now=later(days=7, hours=5))
        self.assertTrue(quizflow.status(self.home, self.state, later(days=19))["pending"])

    def test_a_quiz_expires_when_its_time_is_over(self):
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
        self.assertEqual(second["quiz_id"], "q-20261231-150000-alg_001")
        self.assertDirtyExists(second)
        kinds = [event["type"] for event in self.events()][-3:]
        self.assertEqual(kinds, ["quiz_new", "quiz_expired", "quiz_new"])
        self.assertEqual(self.events("quiz_expired")[0]["payload"]["quiz_id"], first["quiz_id"])
        self.assertEqual(self.state["concepts"], {}, "an expired quiz carries no penalty")
        self.assertEqual(quizflow.status(self.home, self.state, expired)["quiz_id"], second["quiz_id"])

    def test_an_expired_quiz_with_saved_answers_is_said_not_dropped_in_silence(self):
        # C380: a quiz expires, and saving does not extend that. What was missing is the
        # notice: status names the answers that were never graded, and so does the quiz or
        # the plan that replaces the expired one.
        first = self.new()
        quizflow.save(self.home, self.state, {"answers": {"q1": "b", "q2": "a", "q6": "12"}}, later(hours=1))
        expired = later(hours=C.PENDING_QUIZ_TTL_HOURS)
        self.assertEqual(quizflow.status(self.home, self.state, expired),
                         {"pending": False, "expired": first["quiz_id"], "title": FIRST_TITLE,
                          "started": "2026-12-21", "saved": 3, "next_step": quizflow.EXPIRED_HINT})
        notice = ("the quiz started on 2026-12-21 (%s) expired with 3 saved answers, which were never "
                  "graded: tell the learner before presenting this one" % FIRST_TITLE)
        second = self.new(quiz=varied(standard_quiz("B")), now=expired)
        self.assertEqual(second["warnings"], [notice])

    def test_a_plan_that_replaces_an_expired_quiz_with_saved_answers_says_so(self):
        # C380
        self.new()
        quizflow.save(self.home, self.state, {"answers": {"q1": "b"}}, later(hours=1))
        self.set_rows({cid: completed_row(due=day(2)) for cid in (FIRST, SECOND, "alg_003")})
        reply = quizflow.plan(self.home, self.state, CUR, "mixed", later(hours=C.PENDING_QUIZ_TTL_HOURS))
        self.assertEqual(reply["warnings"],
                         ["the quiz started on 2026-12-21 (%s) expired with 1 saved answer, which was never "
                          "graded: tell the learner before presenting this one" % FIRST_TITLE])

    def test_an_expired_quiz_without_saved_answers_draws_no_notice(self):
        # C380: nothing of the learner's was lost.
        self.new()
        expired = later(hours=C.PENDING_QUIZ_TTL_HOURS)
        self.assertEqual(self.new(quiz=varied(standard_quiz("B")), now=expired)["warnings"], [])

    def test_submitting_restarts_the_clock(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz), now=later(hours=C.PENDING_QUIZ_TTL_HOURS - 8))
        # past its time since it was made, but only 10 hours after the learner handed it in
        reply = self.record(judgments_for(quiz), now=later(hours=C.PENDING_QUIZ_TTL_HOURS + 2))
        self.assertEqual(reply["score"]["correct"], 10)

    def test_an_expired_bad_replacement_leaves_the_old_quiz_alone(self):
        self.new()
        expired = later(hours=C.PENDING_QUIZ_TTL_HOURS + 1)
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

    def test_status_while_awaiting_judgment(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",), blank=("q2", "q8")))
        status = quizflow.status(self.home, self.state, START)
        self.assertEqual(status["phase"], "awaiting_judgment")
        self.assertEqual(status["answered"], ["q1", "q3", "q4", "q5", "q6", "q7", "q9", "q10"])
        self.assertIn("quiz record", status["next_step"])
        self.assertNoKey(status)
        self.assertNotIn("verdict", json.dumps(status))


# The fix line of an answers file in both of its forms at once (C442, C444).
ANSWERS_IN_ONE_FORM = ('Put every answer inside "answers", and remove a key that is not a question id; or write '
                       'the bare {"q1": ..., "q2": ...} with no "answers" key. Then run the command again. '
                       "Nothing was changed.")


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

    def test_a_choice_that_names_no_option_comes_with_the_options_to_decide_it(self):
        # C330: "I think b" is marked wrong by the key and listed for the tutor, who once saw
        # only the typed answer and the right option's text, not which letter was which.
        answers = answers_for(self.quiz)
        answers["answers"].update({"q1": "I think b", "q2": "a", "q3": "b?"})
        reply = self.submit(answers)
        named_none, named_a, also_none = reply["to_verify"]
        self.assertEqual(named_none, {
            "id": "q1", "type": "multiple_choice", "prompt": "A choose 1", "learner_answer": "I think b",
            "key": "second choice", "explanation": "KEY-EXPLANATION for A choose 1",
            "options": [{"id": "a", "text": "first choice"}, {"id": "b", "text": "second choice"},
                        {"id": "c", "text": "third choice"}, {"id": "d", "text": "fourth choice"}],
            "key_id": "b", "note": quizflow.NO_OPTION_NOTE})
        self.assertIn("override", quizflow.NO_OPTION_NOTE)
        self.assertEqual((also_none["id"], also_none["key_id"]), ("q3", "b"))
        # An answer that named an option is listed as before.
        self.assertEqual(named_a["id"], "q2")
        for key in ("options", "key_id", "note"):
            self.assertNotIn(key, named_a)
        judgments = judgments_for(self.quiz)
        judgments["judgments"]["q1"] = {"override": "correct", "basis": "equivalent_answer"}
        judgments["judgments"]["q3"] = {"override": "correct", "basis": "equivalent_answer"}
        self.assertEqual(self.record(judgments)["score"]["correct"], 9)

    def test_the_prompts_own_expression_written_back_comes_to_the_tutor_with_a_note(self):
        # C324: "3*4+2^3" for "Compute 3*4+2^3" equals the key and shows no work. It is not
        # credited by the checker; the tutor judges it, and may mark it wrong.
        quizflow.discard(self.home, self.state, START)
        quiz = standard_quiz("N")
        quiz[5] = dict(fib("N: compute 3*4+2^3."), blanks=["20"])
        quiz[6] = dict(fib("N: compute 5*4+2^3."), blanks=["28"])
        self.new(quiz=quiz)
        answers = answers_for(quiz)
        answers["answers"].update({"q6": "3 * 4 + 2^3", "q7": "20+8"})
        reply = self.submit(answers)
        self.assertEqual(reply["auto_correct"], ["q1", "q2", "q3", "q4", "q5", "q7", "q9", "q10"])
        self.assertEqual(reply["to_judge"][0],
                         {"id": "q6", "type": "fill_in_blank", "prompt": "N: compute 3*4+2^3.",
                          "learner_answer": "3 * 4 + 2^3", "accepted": ["20"],
                          "explanation": "KEY-EXPLANATION for N: compute 3*4+2^3.", "note": quizflow.RESTATES_NOTE})
        self.assertNotIn("note", reply["to_judge"][1])
        self.assertRaisesCode("E_MISSING_JUDGMENT", self.record, {"q8": {"score": 1}})
        judgments = {"q6": {"verdict": "incorrect", "error_pattern": "restates_the_question"}, "q8": {"score": 1}}
        result = self.record(judgments)
        self.assertEqual(result["score"]["correct"], 9)
        self.assertEqual([entry["verdict"] for entry in result["review"] if entry["id"] in ("q6", "q7")],
                         ["incorrect", "correct"])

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

    def test_a_file_in_both_forms_at_once_is_refused_and_names_what_it_would_drop(self):
        # C442: {"answers": {...}, "q9": ..., "q10": ...} was read as its "answers" alone, and the
        # answers beside them were dropped without a word (a blank, or E_INCOMPLETE for answers
        # the file held).
        answers = answers_for(self.quiz)
        mixed = {"answers": dict(answers["answers"]), "Q9": answers["answers"]["q9"],
                 "q10": answers["answers"]["q10"]}
        del mixed["answers"]["q9"], mixed["answers"]["q10"]
        for blank_rest in (False, True):
            error = self.assertRaisesCode("E_BAD_FILE", self.submit, mixed, blank_rest=blank_rest)
            self.assertEqual(error.message,
                             'The answers file holds "answers" and, beside it, "Q9" and "q10": beside '
                             '"answers" nothing is read, so "Q9" and "q10" would be dropped.')
            # C444: the fix line once said only to put what stands beside "answers" inside it
            # ("Put every answer inside "answers", or write the bare ... with no "answers" key,
            # and run the command again."), which is wrong for a key that is no answer.
            self.assertEqual(error.fix, ANSWERS_IN_ONE_FORM)
        self.assertEqual(quizflow.status(self.home, self.state, START)["phase"], "awaiting_answers")
        self.assertEqual(self.events("quiz_submit"), [])
        self.assertEqual(self.submit(answers)["auto_correct"],
                         ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q9", "q10"])

    def test_what_stands_beside_the_answers_and_is_no_answer_is_to_be_removed(self):
        # C444: a tutor wrote the quiz id, or a note, beside "answers". The refusal said to put
        # it inside "answers", where it is refused again as a question the quiz does not have.
        answers = answers_for(self.quiz)
        beside = {"quiz_id": "q-20261221-150000-alg_001", "notes": "typed on the phone"}
        error = self.assertRaisesCode("E_BAD_FILE", self.submit, dict(answers, **beside))
        self.assertEqual(error.message,
                         'The answers file holds "answers" and, beside it, "quiz_id" and "notes": beside '
                         '"answers" nothing is read, so "quiz_id" and "notes" would be dropped.')
        self.assertEqual(error.fix, ANSWERS_IN_ONE_FORM)
        self.assertIn("remove a key that is not a question id", error.fix)
        self.assertRaisesCode("E_UNKNOWN_QUESTION", self.submit, {"answers": dict(answers["answers"], **beside)})
        self.assertEqual(self.events("quiz_submit"), [])
        self.assertEqual(self.submit(answers)["auto_correct"],
                         ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q9", "q10"])

    def test_answers_that_are_not_an_object_are_refused_by_name(self):
        # C442: {"answers": "b"} was refused as a question this quiz does not have, named
        # "answers" ("This quiz has q1 to q10"), which says nothing of what is wrong.
        for held, shown in (("b", '"b"'), (["b", "4"], '["b", "4"]'), (None, "null"), (7, "7"), (True, "true")):
            error = self.assertRaisesCode("E_BAD_FILE", self.submit, {"answers": held}, blank_rest=True)
            self.assertEqual(error.message, 'The answers file holds "answers": %s, which is not a JSON object '
                                            "keyed by question id." % shown)
            self.assertEqual(error.fix, 'Write {"answers": {"q1": ..., "q2": ...}}, or the bare {"q1": ..., '
                                        '"q2": ...}, and run the command again. Nothing was changed.')
        self.assertEqual(quizflow.status(self.home, self.state, START)["phase"], "awaiting_answers")
        self.assertEqual(self.events("quiz_submit"), [])

    def test_each_of_the_two_forms_of_the_file_is_still_read(self):
        answers = answers_for(self.quiz)
        self.assertEqual(self.submit(answers)["auto_correct"], self.submit(answers["answers"])["auto_correct"])
        self.assertEqual(len(self.submit({"answers": {}}, blank_rest=True)["blank"]), 10)
        self.assertEqual(len(self.submit({}, blank_rest=True)["blank"]), 10)

    def test_a_file_in_both_forms_is_read_in_a_replay_as_it_was_read_then(self):
        # The check is for a file that is new. A replay sends what an engine already took.
        answers = answers_for(self.quiz)
        with store.replay_origin("2026-12-20T15:00:00Z"):
            reply = self.submit(dict(answers, q1="what an older engine dropped"))
        self.assertIn("q1", reply["auto_correct"])

    def test_an_answer_that_is_not_text_is_refused(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q8"] = ["part one", "part two"]
        error = self.assertRaisesCode("E_BAD_ANSWERS", self.submit, answers)
        self.assertIn("q8", error.message)
        self.assertRaisesCode("E_BAD_FILE", self.submit, ["b"] * 10)

    def test_an_answer_over_the_limit_is_refused_not_cut(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q8"] = "  " + "x" * (C.ANSWER_MAX_CHARS + 500)
        error = self.assertRaisesCode("E_BAD_ANSWERS", self.submit, answers)
        self.assertIn("q8", error.message)
        answers["answers"]["q8"] = "  " + "x" * C.ANSWER_MAX_CHARS + "  "    # the spaces around it do not count
        reply = self.submit(answers)
        self.assertEqual(len(reply["to_judge"][0]["learner_answer"]), C.ANSWER_MAX_CHARS)

    def test_submitting_again_replaces_the_answers(self):
        everything = tuple("q%d" % n for n in range(1, 11))
        first = self.submit(answers_for(self.quiz, wrong=everything))
        self.assertEqual(first["auto_correct"], [])
        second = self.submit(answers_for(self.quiz))
        self.assertEqual(len(second["auto_correct"]), 9)
        result = self.record(judgments_for(self.quiz))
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


WITHOUT = "(this part is left out of the file)"


class AQuizFileOfTheWrongShape(QuizCase):
    """C124: a quiz-in-progress file that is valid JSON but not what the engine writes for a quiz
    was an internal error (a TypeError) in quiz status, quiz discard, quiz new and quiz submit.
    It is a damaged file, and gets the reply and the clean-up a damaged file gets."""

    SHAPES = ({"public": 5}, {"public": ["q1"]}, {"public": [{"prompt": "a question with no id"}]},
              {"public": None}, {"quiz_id": None}, {"quiz_id": 7}, {"kind": None}, {"kind": ["standard"]},
              {"sealed": 5}, {"sealed": ["x"]}, {"answers": "x"}, {"answers": [5]}, {"concepts": 5},
              {"title": WITHOUT})

    def spoil(self, changes):
        """Start a quiz, then put wrong parts into its file (WITHOUT takes a part out)."""
        if self.exists("pending/quiz.json"):
            os.remove(os.path.join(self.home, "pending", "quiz.json"))
        self.new(quiz=standard_quiz("W %d" % self.SHAPES.index(changes)))
        pending = json.loads(self.read("pending/quiz.json"))
        pending.update(changes)
        store.write_pending(self.home, {key: value for key, value in pending.items() if value != WITHOUT})

    def test_status_says_damaged(self):
        for changes in self.SHAPES:
            self.spoil(changes)
            self.assertEqual(quizflow.status(self.home, self.state, later(minutes=5)), quizflow.DAMAGED, changes)

    def test_discard_clears_it(self):
        for changes in self.SHAPES:
            self.spoil(changes)
            reply = quizflow.discard(self.home, self.state, later(minutes=5))
            self.assertEqual((reply["discarded"], reply["damaged"]), (None, True), changes)
            self.assertEqual(reply["removed"], ["pending/quiz.json"], changes)
            self.assertEqual(quizflow.status(self.home, self.state, later(minutes=5)), {"pending": False})

    def test_a_new_quiz_replaces_it_and_says_so(self):
        for number, changes in enumerate(self.SHAPES):
            self.spoil(changes)
            reply = self.new(quiz=varied(standard_quiz("N %d" % (200 + number))), now=later(minutes=5))
            self.assertEqual(reply["warnings"], [quizflow.DAMAGED_WARNING], changes)
            self.assertEqual(quizflow.status(self.home, self.state, later(minutes=6))["quiz_id"], reply["quiz_id"])

    def test_answers_to_it_are_refused_as_a_damaged_quiz(self):
        quiz = standard_quiz()
        for changes in self.SHAPES:
            self.spoil(changes)
            error = self.assertRaisesCode("E_PENDING_CORRUPT", self.submit, answers_for(quiz), later(minutes=5))
            self.assertIn("quiz discard", error.fix)

    def test_a_whole_quiz_and_a_stored_plan_are_not_damaged(self):
        started = self.new()
        self.assertEqual(quizflow.status(self.home, self.state, later(minutes=5))["quiz_id"], started["quiz_id"])
        store.write_pending(self.home, {"plan": {"kind": "mixed", "concepts": [FIRST], "date": "2026-12-21"}})
        self.assertEqual(quizflow.status(self.home, self.state, later(minutes=5))["phase"], "planned")


class Discard(QuizCase):

    def test_discard_drops_the_quiz_without_penalty(self):
        quiz = standard_quiz()
        started = self.new(quiz=quiz)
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
