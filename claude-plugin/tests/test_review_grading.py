"""Fixes from the outside review of how answers are checked and quiz files are read.

Each test class names the fault it guards against and holds the controls that must keep
working beside it:

  1. The American English check refused ordinary American mathematics and physics, and
     advised misspellings. The sentences live in test_american_english.py (this file is
     scanned for British spelling itself, so it cannot hold the words); here every one
     goes through the check a quiz goes through.
  2. A multiple-choice answer typed as "b) 12" was marked wrong, and so was the letter
     alone when the quiz gave its option ids as "A)".
  3. One visible question passed the check for repeats when its hidden key was spelled
     another way.
  4. A comma was read as a thousands separator where it was not one.
  5. A key given as a bare number came out in e-notation, which the checker cannot read;
     and so did a learner's answer given as a bare number in the answers file.
  6. Two different whole numbers too large for a float were called equal, and a number too
     small for a float was called 0.
"""

import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import test_american_english as sentences  # noqa: E402  (the sentences only; its tests run from that file)
from test_quizflow_support import (  # noqa: E402
    CAPSTONE, FIRST, QuizCase, answers_for, choice_quiz, judgments_for, later, standard_quiz)
from ettalib import grading, mathq, quizflow, quizschema, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402


def choice(ids=("a", "b", "c", "d"), texts=("3", "12", "14", "8"), right=1, prompt="What is 3 times 4?"):
    """A multiple-choice question whose right option is the one at index `right`."""
    return {"type": "multiple_choice", "prompt": prompt,
            "options": [{"id": option_id, "text": text, "isCorrect": place == right}
                        for place, (option_id, text) in enumerate(zip(ids, texts))],
            "explanation": "", "difficulty": 1}


def blank(prompt, key, **more):
    """A fill-in question; `key` is one accepted answer or a list of them."""
    question = {"type": "fill_in_blank", "prompt": prompt,
                "blanks": key if isinstance(key, list) else [key], "explanation": "", "difficulty": 1}
    question.update(more)
    return question


def sealed(*questions):
    """(canonical questions, warnings) for a test-out made of `questions`, filled up to six
    with plain questions, the last two of them transfer questions (C398: one alone, as this
    helper once had it, now draws a warning, since the plan asks a test-out for two)."""
    quiz = list(questions)
    while len(quiz) < 6:
        quiz.append(blank("Filler %d: compute %d plus 1." % (len(quiz), len(quiz)), str(len(quiz) + 1)))
    quiz[-2:] = [dict(question, is_transfer=True) for question in quiz[-2:]]
    return quizschema.validate(quiz, "testout")


def refusal(*questions):
    """The message of the E_BAD_QUIZ that a test-out made of `questions` draws."""
    try:
        sealed(*questions)
    except EttaError as error:
        if error.code != "E_BAD_QUIZ":
            raise
        return error.message
    raise AssertionError("the quiz was accepted")


def verdict(question, answer):
    return grading.grade_objective(question, answer)["verdict"]


# --- 1: American English in a quiz --------------------------------------------------------

class AmericanEnglishInAQuizTest(unittest.TestCase):
    """The engine refuses a quiz on these rules without reading the sentence, so a rule that
    fires on correct American wording costs a rewrite, and its advice can be a misspelling."""

    def with_text(self, field, text):
        """A standard quiz with `text` in one field of its first question."""
        quiz = standard_quiz("American")
        if field == "option":
            options = [dict(option) for option in quiz[0]["options"]]
            options[2]["text"] = text
            quiz[0] = dict(quiz[0], options=options)
        else:
            quiz[0] = dict(quiz[0], **{field: text})
        return quiz

    def test_ordinary_american_sentences_are_accepted_in_a_prompt(self):
        accepted = sentences.ORDINARY_AMERICAN + sentences.HOUSE_STYLE_ONLY
        self.assertGreater(len(accepted), 80)
        for sentence in accepted:
            with self.subTest(sentence=sentence):
                questions, _warnings = quizschema.validate(self.with_text("prompt", sentence), "standard")
                self.assertEqual(questions[0]["prompt"], sentence)

    def test_they_are_accepted_in_an_option_an_explanation_and_a_rubric_too(self):
        for field in ("option", "explanation"):
            for sentence in sentences.ORDINARY_AMERICAN[:12] + sentences.HOUSE_STYLE_ONLY:
                with self.subTest(field=field, sentence=sentence):
                    quizschema.validate(self.with_text(field, sentence), "standard")
        for sentence in sentences.ORDINARY_AMERICAN[:12] + sentences.HOUSE_STYLE_ONLY:
            with self.subTest(field="rubric", sentence=sentence):
                quiz = standard_quiz("American")
                quiz[7] = dict(quiz[7], rubric=sentence)
                quizschema.validate(quiz, "standard")

    def test_british_wording_is_still_refused_and_the_american_form_is_given(self):
        for sentence, use in sentences.BRITISH_IN_A_QUIZ:
            with self.subTest(sentence=sentence):
                with self.assertRaises(EttaError) as caught:
                    quizschema.validate(self.with_text("prompt", sentence), "standard")
                self.assertEqual(caught.exception.code, "E_BAD_QUIZ")
                self.assertIn("q1: is not in American English; use: ", caught.exception.message)
                self.assertIn(use, caught.exception.message)


# --- 2: multiple-choice answers and option ids --------------------------------------------

class LetterWithItsTextTest(unittest.TestCase):
    """A learner who types the letter and the option's text beside it has chosen that option."""

    QUESTION = choice()

    def test_the_letter_with_its_own_text_is_credited(self):
        # Failed before the fix: each was marked wrong and left for the tutor to override.
        for answer in ("b) 12", "b. 12", "(b) 12", "B: 12", "B)  12", "b.) 12", "Option B: 12", "option b) 12"):
            with self.subTest(answer=answer):
                result = grading.grade_objective(self.QUESTION, answer)
                self.assertEqual(result["verdict"], "correct")
                self.assertEqual(result["learner_answer"], "12", "shown as the option's text")

    def test_the_letter_with_another_options_text_is_left_for_the_tutor(self):
        for answer in ("b) 14", "c) 12", "b) 12 or 14", "b) twelve", "b) b"):
            with self.subTest(answer=answer):
                result = grading.grade_objective(self.QUESTION, answer)
                self.assertEqual(result["verdict"], "incorrect")
        # What cannot be read as one option is shown as typed, so the tutor can verify it.
        self.assertEqual(grading.grade_objective(self.QUESTION, "b) 14")["learner_answer"], "b) 14")

    def test_a_wrong_letter_with_its_own_text_is_that_wrong_option(self):
        question = copy.deepcopy(self.QUESTION)
        question["options"][2]["misconception"] = "adds_two"
        result = grading.grade_objective(question, "c) 14")
        self.assertEqual((result["verdict"], result["learner_answer"], result["misconception"]),
                         ("incorrect", "14", "adds_two"))

    def test_the_forms_that_worked_before_still_work(self):
        for answer in ("b", "B", "(b)", "b)", "B.", "b:", "12", " b "):
            with self.subTest(answer=answer):
                self.assertEqual(verdict(self.QUESTION, answer), "correct")
        for answer in ("a", "c)", "14", "(d)"):
            with self.subTest(answer=answer):
                self.assertEqual(verdict(self.QUESTION, answer), "incorrect")
        self.assertEqual(verdict(self.QUESTION, "option b"), "correct")
        self.assertEqual(verdict(self.QUESTION, "Option C"), "incorrect")

    def test_an_option_whose_text_holds_a_colon_or_a_period_is_matched_whole(self):
        question = choice(texts=("x = 3. Then y = 1", "ratio 3: 4", "4.5 m", "none"))
        for answer, wanted in (("ratio 3: 4", "correct"), ("b) ratio 3: 4", "correct"),
                               ("x = 3. Then y = 1", "incorrect"), ("c) 4.5 m", "incorrect"),
                               ("a) ratio 3: 4", "incorrect")):
            with self.subTest(answer=answer):
                self.assertEqual(verdict(question, answer), wanted)


class OptionIdsAsWrittenTest(unittest.TestCase):
    """Ids written with their punctuation are kept bare, so the letter the learner types
    names the option."""

    def test_ids_are_normalized_to_the_bare_letter(self):
        # Failed before the fix: the ids were kept as written, and "b" was marked wrong.
        for written in (("A)", "B)", "C)", "D)"), ("(a)", "(b)", "(c)", "(d)"), ("A.", "B.", "C.", "D."),
                        ("a:", "b:", "c:", "d:"), ("Option A", "Option B", "Option C", "Option D"),
                        ("option (a)", "option (b)", "option (c)", "option (d)"), (" a ", "b", "c", "d")):
            with self.subTest(written=written):
                questions, _warnings = sealed(choice(ids=written))
                question = questions[0]
                ids = [option["id"] for option in question["options"]]
                self.assertEqual([option_id.lower() for option_id in ids], ["a", "b", "c", "d"])
                self.assertEqual([option["id"] for option in quizschema.redact(questions)[0]["options"]], ids,
                                 "the learner is shown the bare letter")
                for answer in ("b", "B", "B)", "(b)", "b. 12", written[1]):
                    self.assertEqual(verdict(question, answer), "correct", answer)
                self.assertEqual(verdict(question, "c"), "incorrect")

    def test_two_ids_that_are_the_same_letter_are_refused(self):
        said = refusal(choice(ids=("A)", "(a)", "c", "d")))
        self.assertIn("q1: option ids must be unique", said)

    def test_an_id_of_punctuation_alone_gets_the_letter_of_its_place(self):
        questions, _warnings = sealed(choice(ids=("()", ".", "", ":")))
        self.assertEqual([option["id"] for option in questions[0]["options"]], ["a", "b", "c", "d"])

    def test_plain_ids_are_kept_as_they_were(self):
        for written in (("a", "b", "c", "d"), ("A", "B", "C", "D"), ("1", "2", "3", "4"), ("i", "ii", "iii", "iv")):
            with self.subTest(written=written):
                questions, _warnings = sealed(choice(ids=written, texts=("x", "y", "z", "w")))
                self.assertEqual([option["id"] for option in questions[0]["options"]], list(written))

    def test_a_quiz_recorded_with_the_old_ids_is_graded_the_same_when_read_again(self):
        """A replay validates a recorded quiz again. Its ids are now bare, and the answer
        recorded beside them ("B)") still names the same option."""
        recorded = choice(ids=("A)", "B)", "C)", "D)"))
        questions, _warnings = sealed(recorded)
        self.assertEqual(verdict(recorded, "B)"), "correct", "as it was graded when it was sat")
        self.assertEqual(verdict(questions[0], "B)"), "correct")
        self.assertEqual(verdict(questions[0], "A)"), "incorrect")

    def test_ids_and_texts_that_can_be_confused_are_still_only_warned_about(self):
        _questions, warnings = sealed(choice(ids=("1", "2", "3", "4"), texts=("3", "4", "1", "2")))
        self.assertIn('q1: option text "3" is also another option\'s id; a typed "3" will be read as the id',
                      warnings)
        # C326: two options with one text are no longer only warned about in a new quiz.
        with self.assertRaises(EttaError) as caught:
            sealed(choice(texts=("5", "5", "6", "7")))
        self.assertIn("- q1: options a and b have the same text", caught.exception.message)


# --- 3: what makes two questions the same question ----------------------------------------

class SameQuestionWhateverTheKeyTest(unittest.TestCase):
    """A question is what the learner sees: its prompt, its figure and its options."""

    def marks(self, *questions, **how):
        return quizschema.question_fingerprints(list(questions), **how)

    def test_the_spelling_of_the_key_does_not_make_a_new_question(self):
        # Failed before the fix: each of these pairs had two fingerprints.
        for first, second in ((["2"], ["2.0"]), (["4"], ["4", "4.0"]), (["1/2"], ["0.5"]), (["x"], ["y"])):
            with self.subTest(first=first, second=second):
                one, two = self.marks(blank("Evaluate 1 + 1.", first), blank("Evaluate 1 + 1.", second))
                self.assertEqual(one, two)
                one, two = self.marks(blank("Evaluate 1 + 1.", first), blank("evaluate  1 + 1.", second),
                                      keep_case=True)
                self.assertNotEqual(one, two, "inside one quiz the letter case still counts")

    def test_what_the_learner_sees_still_tells_questions_apart(self):
        plain = blank("What is the slope of the line shown?", "2")
        drawn = dict(plain, chart={"type": "function", "expr": "2*x"})
        other = dict(plain, chart={"type": "function", "expr": "3*x"})
        first, second, third = self.marks(plain, drawn, other)
        self.assertEqual(len({first, second, third}), 3, "a new figure is a new question")
        first, second = self.marks(choice(), choice(texts=("3", "12", "14", "9")))
        self.assertNotEqual(first, second, "new options are a new question")
        first, second = self.marks(choice(), choice(texts=("8", "14", "12", "3"), right=2))
        self.assertEqual(first, second, "the same options in another order are not")
        first, second = self.marks(blank("Evaluate 1 + 1.", "2"), blank("Evaluate 1 + 2.", "2"))
        self.assertNotEqual(first, second)

    def test_ten_copies_of_one_problem_with_respelled_keys_are_refused(self):
        # Failed before the fix: accepted with no warning, and ten right answers passed.
        quiz = [blank("Evaluate 1 + 1.", "2." + "0" * count, is_transfer=True) for count in range(1, 11)]
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(quiz, "testout")
        self.assertEqual(caught.exception.code, "E_BAD_QUIZ")
        self.assertIn("The quiz has 9 problem(s)", caught.exception.message)
        self.assertIn("q10 repeats q1 word for word", caught.exception.message)

    def test_one_prompt_twice_with_an_extra_accepted_form_is_refused(self):
        said = refusal(blank("What is 2 squared?", ["4"]), blank("What is 2 squared?", ["4", "4.0"]))
        self.assertIn("q2 repeats q1 word for word", said)

    def test_a_replay_still_only_warns(self):
        quiz = [blank("What is 2 squared?", ["4"]), blank("What is 2 squared?", ["4.0"])]
        quiz += [blank("Filler %d: compute %d plus 1." % (n, n), str(n + 1)) for n in range(2, 6)]
        quiz[-1]["is_transfer"] = True
        _questions, warnings = quizschema.validate(quiz, "testout", repeats_refused=False)
        self.assertEqual(warnings, ["q2 repeats q1 word for word: every question of a quiz must be a "
                                    "different question"])

    def test_one_prompt_with_other_options_or_another_case_is_still_accepted(self):
        sealed(choice(), choice(texts=("3", "12", "14", "9")))
        sealed(blank("Find f(3).", "9"), blank("Find F(3).", "27"))


class SeenBeforeWhateverTheKeyTest(QuizCase):
    """The same check against earlier quizzes: the review of a recorded quiz showed the
    learner the answer, however the next quiz spells its key."""

    def earlier(self):
        quiz = standard_quiz("A")
        quiz[5] = blank("What is 7 squared? Give a single number.", "49")
        self.new(quiz=quiz)
        answers = answers_for(quiz)
        answers["answers"]["q6"] = "49"
        self.submit(answers)
        self.record(judgments_for(quiz))

    def again(self, key, prompt="What is 7 squared? Give a single number."):
        quiz = standard_quiz("B 102")
        quiz[5] = blank(prompt, key)
        return quiz

    def test_a_recorded_question_with_its_key_respelled_is_refused(self):
        # Failed before the fix: only the first of these was refused.
        self.earlier()
        for key in ("49", "49.0", ["49", "7^2"], "forty-nine"):
            with self.subTest(key=key):
                error = self.assertRaisesCode("E_STALE_QUIZ", self.new, quiz=self.again(key), now=later(days=3))
                self.assertEqual(error.message, "q6 repeats a question word for word from the Real Number "
                                                "System quiz of 2026-12-21.")

    def test_a_new_problem_is_accepted(self):
        self.earlier()
        quiz = self.again("64", "What is 8 squared? Give a single number.")
        self.assertEqual(self.new(quiz=quiz, now=later(days=3))["n"], 10)

    def test_a_capstone_test_out_of_one_problem_cannot_place_a_subject(self):
        quiz = [dict(blank("Evaluate 1 + 1.", "2." + "0" * count, is_transfer=True), concept_id=FIRST)
                for count in range(1, 11)]
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, CAPSTONE, "testout", quiz)
        self.assertIn("q2 repeats q1 word for word", error.message)
        self.assertEqual(self.new(FIRST, "testout", choice_quiz("T", 8))["n"], 8)


# --- 4: commas ----------------------------------------------------------------------------

class CommasTest(unittest.TestCase):
    """A comma is a thousands separator only where it can be nothing else."""

    def test_a_leading_zero_group_is_not_a_thousands_separator(self):
        # Failed before the fix: "0,125" was read as 125 and credited.
        self.assertIsNone(mathq.numeric_value("0,125"))
        self.assertEqual(mathq.compare("0,125", ["125"]), "uncertain")
        self.assertEqual(mathq.compare("0,125", ["0.125"]), "uncertain")
        self.assertEqual(mathq.compare("00,125", ["125"]), "uncertain")
        self.assertEqual(verdict(blank("How many grams?", "125"), "0,125"), "uncertain")

    def test_one_comma_in_parentheses_may_be_a_point(self):
        # Failed before the fix: "2100" was credited for the point (2,100).
        for key, answer in (("(2,100)", "2100"), ("(1,234)", "1234"), ("(3,500)", "3500"),
                            ("(-2,100)", "-2100"), ("( 2,100 )", "2100"), ("x = (2,100)", "2100")):
            with self.subTest(key=key):
                self.assertIsNone(mathq.numeric_value(key))
                self.assertEqual(mathq.compare(answer, [key]), "uncertain")
                self.assertEqual(mathq.compare(key, [answer]), "uncertain")
        self.assertEqual(mathq.compare("(2,100)", ["(2,100)"]), "correct")
        self.assertEqual(mathq.compare("(2, 100)", ["(2,100)"]), "correct")
        self.assertEqual(mathq.compare("(2,100)", ["(2, 100)"]), "correct")
        self.assertEqual(mathq.compare("(2,101)", ["(2,100)"]), "uncertain")

    def test_a_point_whose_second_part_has_decimals_may_be_a_point_too(self):
        # C055. Failed before the fix: "(2,100.5)" was read as 2100.5 and credited, while
        # "(2,100)" already went to the tutor.
        for key, answer in (("(2,100.5)", "2100.5"), ("(1,234.5)", "1234.5"), ("(-2,100.5)", "-2100.5"),
                            ("(2,100.50)", "2100.5"), ("( 2,100.5 )", "2100.5"), ("(12,345.5)", "12345.5"),
                            ("(2,100.)", "2100"), ("x = (2,100.5)", "2100.5")):
            with self.subTest(key=key):
                self.assertIsNone(mathq.numeric_value(key))
                self.assertEqual(mathq.compare(answer, [key]), "uncertain")
                self.assertEqual(mathq.compare(key, [answer]), "uncertain")
        self.assertEqual(mathq.compare("(2,100.5)", ["(2, 100.5)"]), "correct")
        self.assertEqual(mathq.compare("(2, 100.5)", ["(2,100.5)"]), "correct")
        self.assertEqual(verdict(blank("What is 2000 + 100.5?", "2100.5"), "(2,100.5)"), "uncertain")
        for text, value in (("(2,000.5)", 2000.5), ("$1,250.50", 1250.5), ("(1,234,567.5)", 1234567.5),
                            ("(2100.5)", 2100.5), ("2,100.5", 2100.5), ("(12,000.5)*2", 24001), ("($2,100.5)", 2100.5)):
            with self.subTest(text=text):
                self.assertEqual(mathq.numeric_value(text), value)

    def test_thousands_separators_are_still_read(self):
        for text, value in (("1,000", 1000), ("12,345,678", 12345678), ("$1,250.50", 1250.5),
                            ("-2,100", -2100), ("2,100", 2100), ("(1,000)", 1000), ("(12,000)*2", 24000),
                            ("(1,234,567)", 1234567), ("(2100)", 2100)):
            with self.subTest(text=text):
                self.assertEqual(mathq.numeric_value(text), value)
        self.assertEqual(mathq.compare("1,000", ["1000"]), "correct")
        self.assertEqual(mathq.compare("1000", ["1,000"]), "correct")
        self.assertEqual(mathq.compare("1,001", ["1000"]), "incorrect")
        self.assertEqual(mathq.compare("(1, 2)", ["(1,2)"]), "correct")
        self.assertEqual(mathq.compare("12", ["(1, 2)"]), "uncertain")

    def test_the_parser_has_no_looser_reading_of_a_comma(self):
        # C327: this pinned the prototype app's parser, which `evaluate` and `equivalent`
        # kept beside the corrected reading: 125, 2100 and True. There is one reading now.
        self.assertIsNone(mathq.evaluate("0,125"))
        self.assertIsNone(mathq.evaluate("(2,100)"))
        self.assertFalse(mathq.equivalent("(2,100)", "2100"))

    def test_a_key_that_may_be_a_pair_or_a_list_draws_a_warning(self):
        questions, warnings = sealed(blank("Give both roots, smaller first.", "2,100"),
                                     blank("Give the point as (x, y).", "(2,100)"),
                                     # C333: one value in each list (two values in one list
                                     # now draw a warning of their own).
                                     blank("How many in all?", ["1,000", "1000"]),
                                     blank("How many altogether?", ["12,000", "$12,000.00"]))
        self.assertEqual(warnings, [
            'q1: blank "2,100": the checker reads this as the one number 2100; a pair or a list of values '
            "belongs in a free_response",
            'q2: blank "(2,100)": the checker will compare this as text; consider free_response or add '
            "equivalent forms"])
        self.assertEqual(questions[0]["blanks"], ["2,100"], "the key is kept as it was written")
        self.assertEqual(verdict(questions[1], "2100"), "uncertain")
        self.assertEqual(verdict(questions[1], "(2, 100)"), "correct")
        self.assertEqual(verdict(questions[2], "1000"), "correct")
        self.assertEqual(verdict(questions[3], "12000"), "correct")


# --- 5: a key given as a bare number ------------------------------------------------------

class NumberKeysTest(unittest.TestCase):
    """JSON holds 0.00001 as a number, and Python prints it as 1e-05, which the checker
    does not read."""

    def key_of(self, value, **more):
        questions, warnings = sealed(blank("Give the value.", [value], **more))
        return questions[0], warnings

    def test_a_small_or_large_number_is_stored_in_a_form_the_checker_reads(self):
        # Failed before the fix: the key was "1e-05", compared as text, and the right
        # answer came back for the tutor to judge.
        for value, stored, right in ((0.00001, "1*10^(-5)", "0.00001"), (6.67e-11, "6.67*10^(-11)", "6.67*10^(-11)"),
                                     (1e20, "1*10^(20)", "10^20"), (-2.5e-7, "-2.5*10^(-7)", "-0.00000025"),
                                     (1.5e300, "1.5*10^(300)", "15*10^299")):
            with self.subTest(value=value):
                question, warnings = self.key_of(value)
                self.assertEqual(question["blanks"], [stored])
                self.assertEqual(warnings, [])
                self.assertEqual(verdict(question, right), "correct")
                self.assertEqual(verdict(question, stored), "correct")
                self.assertEqual(verdict(question, "7"), "incorrect")
                self.assertEqual(grading.accepted_text(question), stored)

    def test_the_tolerance_of_such_a_key_is_kept(self):
        question, warnings = self.key_of(6.67e-11, tolerance=0.01)
        self.assertEqual((question["blanks"], question["tolerance"], warnings), (["6.67*10^(-11)"], 0.01, []))
        self.assertEqual(verdict(question, "6.7*10^(-11)"), "correct")
        self.assertEqual(verdict(question, "6.67*10^(-10)"), "incorrect")

    def test_ordinary_numbers_are_stored_as_before(self):
        for value, stored in ((4, "4"), (0.5, "0.5"), (-3, "-3"), (0.0001, "0.0001"), (2.0, "2.0"),
                              (100000000000000000, "100000000000000000"), (1e15, "1000000000000000.0")):
            with self.subTest(value=value):
                self.assertEqual(self.key_of(value)[0]["blanks"], [stored])
        self.assertEqual(self.key_of(json.loads("1e-05"))[0]["blanks"], ["1*10^(-5)"])

    def test_a_known_wrong_answer_given_as_a_number_is_read_the_same_way(self):
        wrong = [{"answer": 6.67e-10, "misconception": "power_of_ten_slip"}]
        question, _warnings = self.key_of(6.67e-11, common_wrong=wrong)
        self.assertEqual(question["common_wrong"][0]["answer"], "6.67*10^(-10)")
        result = grading.grade_objective(question, "6.67*10^(-10)")
        self.assertEqual((result["verdict"], result["misconception"]), ("incorrect", "power_of_ten_slip"))

    def test_a_key_written_as_text_in_e_notation_is_left_alone_and_warned_about(self):
        question, warnings = self.key_of("6.67e-11")
        self.assertEqual(question["blanks"], ["6.67e-11"])
        self.assertEqual(warnings, ['q1: blank "6.67e-11": the checker will compare this as text; consider '
                                    "free_response or add equivalent forms"])
        self.assertEqual(verdict(question, "6.67*10^(-11)"), "uncertain", "the tutor judges it")


# --- 6: whole numbers a float cannot hold, and numbers too small for one ------------------

class NumberAnswersTest(QuizCase):
    """C056: the same for a learner's answer. An answers file may hold 0.00001 as a JSON
    number; it was kept as "1e-05", which no learner typed and the checker does not read, so
    the answer came back for the tutor to judge although the key held the same number. An
    answer and an accepted answer are made text by one function (quizschema.number_text)."""

    NUMBERS = ((0.00001, "1*10^(-5)"), (6.67e-11, "6.67*10^(-11)"), (1e20, "1*10^(20)"),
               (-2.5e-7, "-2.5*10^(-7)"), (1.5e300, "1.5*10^(300)"))
    PLAIN = ((12, "12"), (-4, "-4"), (0.5, "0.5"), (0, "0"), (123456789012, "123456789012"),
             (0.0001, "0.0001"), (2.50, "2.5"))

    def test_one_function_makes_a_number_text_for_a_key_and_for_an_answer(self):
        for value, text in self.NUMBERS + self.PLAIN:
            with self.subTest(value=value):
                self.assertEqual(quizschema.number_text(value), text)
                self.assertEqual(quizflow._answer_text("q1", value), text)
                questions, warnings = sealed(blank("Give the value.", [value]))
                self.assertEqual((questions[0]["blanks"], warnings), ([text], []))
                self.assertNotIn("e", text)

    def test_text_is_kept_as_the_learner_wrote_it(self):
        # Only a bare number is rewritten: what was typed is trimmed and nothing more, so an
        # answer in e-notation that the learner did type still comes to the tutor as typed.
        for typed in ("1e-05", " 6.67e-11 ", "0.00001", "x = 4"):
            self.assertEqual(quizflow._answer_text("q1", typed), typed.strip())
        self.assertEqual(quizflow._answer_text("q1", None), "")
        for other in (True, ["1"], {"a": 1}):
            with self.assertRaises(EttaError) as caught:
                quizflow._answer_text("q1", other)
            self.assertEqual(caught.exception.code, "E_BAD_ANSWERS")

    def sit_numbers(self, given):
        """A standard quiz whose two fill-in questions are keyed 0.00001 and 6.67e-11, with
        `given` for the answers to them. Returns (the submit reply, the answers file)."""
        quiz = standard_quiz("A")
        quiz[5] = blank("One hundred-thousandth as a decimal?", [0.00001])
        quiz[6] = blank("G in N m^2/kg^2, to 3 significant figures?", [6.67e-11], tolerance=0.01)
        self.new(quiz=quiz)
        answers = answers_for(quiz)
        answers["answers"].update(given)
        answers = json.loads(json.dumps(answers))          # as the file holds them
        return quiz, self.submit(answers)

    def test_a_number_in_the_answers_file_is_stored_as_the_accepted_answer_is(self):
        # Failed before the fix: q6 was stored "1e-05" and q7 "6.67e-11", and both waited for
        # the tutor's verdict against keys that held the very same numbers.
        quiz, submitted = self.sit_numbers({"q6": 0.00001, "q7": 6.67e-11})
        pending = store.read_pending(self.home)
        self.assertEqual((pending["answers"]["q6"], pending["answers"]["q7"]), ("1*10^(-5)", "6.67*10^(-11)"))
        self.assertIn("q6", submitted["auto_correct"])
        self.assertIn("q7", submitted["auto_correct"])
        self.assertNotIn("q6", [item["id"] for item in submitted["to_judge"]])
        self.assertNotIn("q7", [item["id"] for item in submitted["to_judge"]])
        reply = self.record(judgments_for(quiz))
        shown = {entry["id"]: entry for entry in quizflow.review(self.home, reply["quiz_id"])["review"]}
        self.assertEqual((shown["q6"]["your_answer"], shown["q6"]["verdict"]), ("1*10^(-5)", "correct"))
        self.assertEqual((shown["q7"]["your_answer"], shown["q7"]["verdict"]), ("6.67*10^(-11)", "correct"))
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertEqual((record["answers"]["q6"], record["answers"]["q7"]), ("1*10^(-5)", "6.67*10^(-11)"))
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Your answer:** 1*10^(-5)", report)
        for text in (json.dumps(record), report, json.dumps(reply)):
            self.assertNotIn("1e-05", text)
            self.assertNotIn("6.67e-11", text)

    def test_a_wrong_number_is_marked_wrong_by_the_key_and_kept_readably_as_a_mistake(self):
        quiz, submitted = self.sit_numbers({"q6": 0.00002, "q7": 6.67e-11})
        self.assertNotIn("q6", submitted["auto_correct"])
        reply = self.record(judgments_for(quiz, wrong=("q6",)))
        shown = {entry["id"]: entry for entry in reply["review"]}
        self.assertEqual((shown["q6"]["your_answer"], shown["q6"]["verdict"]), ("2*10^(-5)", "incorrect"))
        self.assertEqual([(mistake["a"], mistake["correct"]) for mistake in self.row()["mistakes"]],
                         [("2*10^(-5)", "1*10^(-5)")])

    def test_an_answer_saved_partway_is_stored_the_same_way(self):
        quiz = standard_quiz("A")
        quiz[5] = blank("One hundred-thousandth as a decimal?", [0.00001])
        self.new(quiz=quiz)
        quizflow.save(self.home, self.state, {"answers": {"q6": 0.00001}}, later(minutes=1))
        self.assertEqual(store.read_pending(self.home)["saved_answers"], {"q6": "1*10^(-5)"})
        submitted = self.submit({"answers": {key: value for key, value in answers_for(quiz)["answers"].items()
                                             if key != "q6"}})
        self.assertEqual(store.read_pending(self.home)["answers"]["q6"], "1*10^(-5)")
        self.assertIn("q6", submitted["auto_correct"])


class TheQuestionTypedBackInParenthesesTest(QuizCase):
    """C412: for "Compute 3*4+2^3." the plain restatement went to the tutor, who marks it
    wrong (judging.md), while "(3*4+2^3)" was credited by the checker like the computed 20.
    With one other miss that was the difference between 6 of 8, not a pass, and 7 of 8, a pass."""

    def sat(self, answer):
        """(the submit reply, the record reply) of eight questions: q1 asks for 3*4+2^3 and is
        answered with `answer`, q8 is missed. The tutor marks a restatement wrong when asked."""
        QuizCase.setUp(self)
        quiz = choice_quiz("A", 8, 2)
        quiz[0] = blank("Compute 3*4+2^3.", "20", explanation="12 + 8 = 20.")
        self.new(quiz=quiz)
        answers = answers_for(quiz, wrong=("q8",))
        answers["answers"]["q1"] = answer
        submitted = self.submit(answers)
        asked = [item["id"] for item in submitted["to_judge"]] == ["q1"]
        judgments = {"q1": {"verdict": "incorrect", "error_pattern": "restates_the_question"}} if asked else None
        return submitted, self.record(judgments)

    def test_it_goes_to_the_tutor_as_the_plain_restatement_does(self):
        # The first answer went to the tutor in 1.15.0 already; the other three were credited
        # there, and fail this test on that engine.
        for answer in ("3*4+2^3", "(3*4+2^3)", "((3*4+2^3))", "( 3*4 + 2^3 )"):
            with self.subTest(answer=answer):
                submitted, reply = self.sat(answer)
                self.assertNotIn("q1", submitted["auto_correct"])
                self.assertEqual([(item["id"], item["learner_answer"], item["note"])
                                  for item in submitted["to_judge"]], [("q1", answer, quizflow.RESTATES_NOTE)])
                self.assertEqual((reply["score"], reply["passed"]),
                                 ({"correct": 6, "total": 8, "percent": 75}, False))

    def test_it_does_wherever_the_parentheses_stand(self):
        # C446: 1.16.0 credited each of these, and the quiz was passed with 7 of 8.
        for answer in ("3*4+(2^3)", "(3*4)+2^3", "3*(4)+2^(3)", "x = (3*4)+(2^3)"):
            with self.subTest(answer=answer):
                submitted, reply = self.sat(answer)
                self.assertEqual([(item["id"], item["learner_answer"], item["note"])
                                  for item in submitted["to_judge"]], [("q1", answer, quizflow.RESTATES_NOTE)])
                self.assertEqual((reply["score"], reply["passed"]),
                                 ({"correct": 6, "total": 8, "percent": 75}, False))

    def test_the_note_lets_a_value_read_off_the_prompt_be_right(self):
        # "What is the slope of y = (3/4)x + 2?", keyed 0.75 and answered 3/4, is a right answer.
        # The old note told the tutor only when to doubt it.
        QuizCase.setUp(self)
        quiz = choice_quiz("A", 8, 2)
        quiz[0] = blank("What is the slope of $y = (3/4)x + 2$?", "0.75", explanation="It multiplies x.")
        self.new(quiz=quiz)
        answers = answers_for(quiz)
        answers["answers"]["q1"] = "3/4"
        note = self.submit(answers)["to_judge"][0]["note"]
        self.assertIn("incorrect only if the question asked for that expression to be worked out or rewritten", note)
        self.assertIn("a slope of 3/4 read off y = (3/4)x + 2 is correct", note)

    def test_a_long_decimal_for_an_exact_key_goes_to_the_tutor_with_a_note_of_its_own(self):
        for answer, listed in (("0.8660254038", True), ("sqrt(3)/2", False)):
            with self.subTest(answer=answer):
                QuizCase.setUp(self)
                quiz = choice_quiz("A", 8, 2)
                quiz[0] = blank("What is the exact value of $\\sin 60^\\circ$?", "sqrt(3)/2",
                                explanation="Half of sqrt(3).")
                self.new(quiz=quiz)
                answers = answers_for(quiz)
                answers["answers"]["q1"] = answer
                submitted = self.submit(answers)
                self.assertEqual("q1" in submitted["auto_correct"], not listed)
                self.assertEqual([(item["id"], item["note"]) for item in submitted["to_judge"]],
                                 [("q1", quizflow.DECIMAL_NOTE)] if listed else [])
                reply = self.record({"q1": {"verdict": "incorrect", "note": "gave a decimal"}} if listed else None)
                self.assertEqual(reply["score"]["correct"], 7 if listed else 8)

    def test_the_note_says_only_what_the_checker_could_tell(self):
        # C446: without its parentheses "3-(x-2)" reads like the mistake "3-x-2". C447: of an
        # answer the checker cannot read, the note said that it equals the key in value.
        for answer, note in (("3 - x - 2", None), ("3 - (x - 2)", quizflow.REPEATS_NOTE)):
            with self.subTest(answer=answer):
                QuizCase.setUp(self)
                quiz = choice_quiz("A", 8, 2)
                quiz[0] = blank("Simplify 3 - (x - 2).", "5 - x", explanation="3 - x + 2 = 5 - x.")
                self.new(quiz=quiz)
                answers = answers_for(quiz)
                answers["answers"]["q1"] = answer
                item, = self.submit(answers)["to_judge"]
                self.assertEqual((item["id"], item.get("note")), ("q1", note))

    def test_the_computed_answer_is_credited_with_or_without_parentheses(self):
        # A control: 1.15.0 credited these too, so this test passes with or without the fix.
        # It holds the fix to the question typed back, and fails if it reaches further.
        for answer in ("20", "(20)", "(12+8)"):
            with self.subTest(answer=answer):
                submitted, reply = self.sat(answer)
                self.assertIn("q1", submitted["auto_correct"])
                self.assertEqual(submitted["to_judge"], [])
                self.assertEqual((reply["score"], reply["passed"]),
                                 ({"correct": 7, "total": 8, "percent": 88}, True))


class WholeNumbersInDigitsTest(unittest.TestCase):
    """Two whole numbers written out in digits are the same number or they are not."""

    def test_large_whole_numbers_one_apart_are_different(self):
        # Failed before the fix: each of these was "correct".
        for key, answer in (("1125899906842624", "1125899906842625"), ("9007199254740993", "9007199254740992"),
                            ("1000000000000000001", "1000000000000000000"),
                            ("2432902008176640000", "2432902008176640001"),
                            ("1234567800000000", "1234567800000001"),
                            ("1,125,899,906,842,624", "1,125,899,906,842,625"),
                            ("1125899906842624", "x = 1125899906842625"), ("$9007199254740993$", "9007199254740992"),
                            ("-9007199254740993", "-9007199254740992"), ("9" * 40, "9" * 39 + "8")):
            with self.subTest(key=key):
                self.assertEqual(mathq.compare(answer, [key]), "incorrect")
                self.assertEqual(mathq.compare(key, [answer]), "incorrect")
                self.assertEqual(mathq.compare(key, [key]), "correct")

    def test_the_same_whole_number_written_another_way_is_still_right(self):
        for key, answer in (("1125899906842624", "2^50"), ("1125899906842624", "1,125,899,906,842,624"),
                            ("1125899906842624", "1125899906842624.0"), ("82*10^14", "8.2*10^15"),
                            ("9007199254740992", "x = 9007199254740992"), ("1000", "1,000"), ("007", "7"),
                            ("12", "$12$"), ("-5", "- 5"), ("0", "-0"), ("3", "3.0"), ("3", "6/2")):
            with self.subTest(key=key, answer=answer):
                self.assertEqual(mathq.compare(answer, [key]), "correct")

    def test_small_whole_numbers_are_decided_as_before(self):
        self.assertEqual(mathq.compare("1000000008", ["1000000007"]), "incorrect")
        self.assertEqual(mathq.compare("5", ["0"]), "incorrect")
        self.assertEqual(mathq.compare("0", ["5"]), "incorrect")
        self.assertEqual(mathq.compare("0", ["0"]), "correct")
        self.assertEqual(mathq.compare("4", ["3", "4"]), "correct")
        self.assertEqual(mathq.compare("4", ["four", "4"]), "correct")

    def test_a_tolerance_still_applies_to_whole_numbers(self):
        self.assertEqual(mathq.compare("101", ["100"], 0.05), "correct")
        self.assertEqual(mathq.compare("110", ["100"], 0.05), "incorrect")
        self.assertEqual(mathq.compare("9007199254740992", ["9007199254740993"], 0.01), "correct")

    def test_a_very_long_run_of_digits_is_never_an_error(self):
        self.assertEqual(mathq.compare("0" * 5000 + "7", ["7"]), "correct")
        self.assertEqual(mathq.compare("7", ["0" * 5000 + "7"]), "correct")
        self.assertEqual(mathq.compare("9" * 5000, ["7"]), "uncertain")
        self.assertEqual(mathq.compare("7", ["9" * 5000]), "uncertain")


class WholeNumbersWorkedOutTest(unittest.TestCase):
    """Two different whole numbers are not the same answer because a float rounds one to the
    other, however they are written (C050). Digits against digits was already exact; a
    trailing ".0", a product or a power went through floats."""

    def test_a_different_whole_number_is_not_credited(self):
        # Failed before the fix: each of these was "correct", and the tutor could not take
        # the credit back.
        for answer, key in (("9007199254740992.0", "9007199254740993"), ("4503599627370496*2", "9007199254740993"),
                            ("(10^16 + 1) - 10^16", "0"), ("2^60+1", "1152921504606846976"),
                            ("4503599627370500.0", "4503599627370496"), ("10^20+1", "10^20"),
                            ("100000000000000000001", "10^20"), ("2^53+1", "2^53"),
                            ("8199999999999999", "8.2*10^15"), ("3^40", "12157665459056928800"),
                            ("x = 2^53 + 1", "$2^53$"), ("9,007,199,254,740,992.0", "9007199254740993"),
                            ("-2^60-1", "-1152921504606846976"), ("10^300+1", "10^300")):
            with self.subTest(answer=answer, key=key):
                self.assertEqual(mathq.compare(answer, [key]), "incorrect")
        self.assertEqual(verdict(blank("What is 2^60 + 2?", "1152921504606846978"), "2^60+1"), "incorrect")

    def test_the_same_whole_number_written_another_way_is_still_right(self):
        for answer, key in (("8.2*10^15", "82*10^14"), ("10^20", "1*10^(20)"), ("15*10^299", "1.5*10^(300)"),
                            ("2^60+1", "1152921504606846977"), ("4503599627370496*2", "9007199254740992"),
                            ("9007199254740992.0", "9007199254740992"), ("0.1*3*10^17", "3*10^16"),
                            ("(2^54+2)/2", "2^53+1"), ("10^300", "10^150*10^150"), ("1/3*3", "1"),
                            ("0.1*30", "3"), ("2^-2*4", "1"), ("(10^16 + 2) - 10^16", "6/3"),
                            ("3^40", "12157665459056928801"), ("10^9+7", "1000000007")):
            with self.subTest(answer=answer, key=key):
                self.assertEqual(mathq.compare(answer, [key]), "correct")

    def test_what_has_no_exact_whole_value_is_decided_as_before(self):
        # A root, pi, a power that is not whole, a result that is not whole: floats decide.
        for answer, key in (("sqrt(4)*2^53", "2^54"), ("2^53+0.5", "2^53"), ("2^0.5*2^0.5*2^53", "2^54"),
                            ("1000000000.5", "1000000001"), ("0.1+0.2", "0.3"), ("2*pi", "6.283185307179586"),
                            ("9007199254740992.5", "9007199254740993.5")):
            with self.subTest(answer=answer, key=key):
                self.assertEqual(mathq.compare(answer, [key]), "correct")

    def test_a_tolerance_still_applies(self):
        self.assertEqual(mathq.compare("9007199254740992.0", ["9007199254740993"], 0.01), "correct")
        self.assertEqual(mathq.compare("2^60+1", ["1152921504606846976"], 0.01), "correct")

    def test_another_accepted_answer_can_still_match(self):
        self.assertEqual(mathq.compare("2^53+1", ["2^53", "9007199254740993"]), "correct")
        self.assertEqual(mathq.compare("2^53+1", ["2^53", "nine quadrillion"]), "incorrect")

    def test_the_exact_check_gives_up_on_a_value_too_long_to_carry(self):
        # Each squaring doubles the digits of the exact value: thirty of them would be a number
        # of 10^11 digits. The check stops and the float comparison stands; it is never an
        # error and never slow. (Thirty, where this test had forty: since C303 the parser reads
        # nothing nested more than mathq.DEPTH_MAX deep, and forty brackets are past it.)
        answer = "1+1/10^300"
        for _ in range(30):
            answer = "(%s)^2" % answer
        self.assertEqual(mathq.compare(answer, ["1"]), "correct")
        self.assertEqual(mathq.compare("7^(10^15)/7^(10^15)", ["1"]), "uncertain", "infinity on the way")
        self.assertEqual(mathq.compare("2^(2^10)/2^(2^10-1)*2^53", ["2^54"]), "uncertain")
        self.assertEqual(mathq.compare("0" * 5000 + "7.0", ["7"]), "correct")
        self.assertEqual(mathq.compare("7*1", ["0" * 5000 + "7"]), "correct")
        self.assertEqual(mathq.compare("5/0*0+2^53", ["2^53"]), "uncertain")
        self.assertEqual(mathq.compare("0^0*2^53", ["2^53"]), "uncertain")
        self.assertEqual(mathq.compare("0^0", ["1"]), "uncertain", "an unfinished limit goes to the tutor")
        self.assertEqual(mathq.compare("2^53/(2-2+1)", ["2^53"]), "correct")


class TooSmallForAFloatTest(unittest.TestCase):
    """A product, quotient or power of numbers that are not 0 is not 0, whatever a float
    makes of it."""

    def test_an_underflow_goes_to_the_tutor(self):
        # Failed before the fix: "10^(-400)" was credited for a key of 0, while the same
        # number written "1/10^400" already went to the tutor.
        for answer in ("10^(-400)", "1/10^400", "10^(-200)*10^(-200)", "10^(-200)/10^200",
                       "-10^(-400)", "0.1^400", "3 + 10^(-400) - 3", "sqrt(10^(-400))"):
            with self.subTest(answer=answer):
                self.assertIsNone(mathq.numeric_value(answer))
                self.assertEqual(mathq.compare(answer, ["0"]), "uncertain")
                self.assertEqual(mathq.compare(answer, ["0"], 0.01), "uncertain")
        self.assertEqual(verdict(blank("Compute 3 - 3.", "0"), "10^(-400)"), "uncertain")

    def test_a_real_zero_is_still_a_zero(self):
        for answer in ("0", "0*5", "5*0", "0/5", "0^2", "0*10^(-40)", "3 - 3", "(2 - 2)*7", "-0", "0.0"):
            with self.subTest(answer=answer):
                self.assertEqual(mathq.numeric_value(answer), 0)
                self.assertEqual(mathq.compare(answer, ["0"]), "correct")

    def test_small_numbers_a_float_can_hold_are_read_as_before(self):
        self.assertEqual(mathq.compare("10^(-300)", ["10^(-300)"]), "correct")
        self.assertEqual(mathq.compare("6.67*10^(-11)", ["6.67/10^11"]), "correct")
        self.assertEqual(mathq.compare("10^(-300)", ["0"]), "uncertain", "tiny against a key of 0: the tutor")
        self.assertEqual(mathq.compare("10^(-300)", ["10^(-299)"]), "incorrect")

    def test_the_app_parser_itself_is_unchanged(self):
        self.assertEqual(mathq.evaluate("10^(-400)"), 0)
        self.assertTrue(mathq.equivalent("10^(-400)", "0"))
        self.assertIsNone(mathq.evaluate("10^(-400)", finite_steps=True))


if __name__ == "__main__":
    unittest.main()
