"""Regression tests for the faults an outside audit found in the answer checker.

Each class pins one finding. Every fault either credited a wrong answer with no one
looking (and a keyed "correct" cannot be taken back at recording), or marked a right one
wrong:

- G1   a typed option matched in any letter case ("5 mW" for the option "5 MW"), and of two
       options that differ only in case, whichever came first
- G2   a blank matched the key "=", and "<" matched "<="
- G3   "1 1/2" was read as 11/2 (so it matched 5.5, and did not match 1.5)
- G4   1/(1/0) was read as 0
- G5   a free-response score outside 0 to 1 was held to the range (10 became full credit)
- G6   two spellings of one question id in one file ("q1" and "1"): the last one won
- GM1  any tiny number matched a key of exactly 0
- GM2  two different ten-digit whole numbers were equal within the tolerance
- GM3  a score too large for a float, and an id written with a superscript digit, each
       ended in an internal error

`AuditSheet` runs the audit's own six-question sheet through the command line, and
`StillAccepted` checks that nothing that was rightly accepted is now refused. `Replay`
checks that the shared record's replay, which grades stored records again with the
current checker, still rebuilds a record written before these fixes and one written after.
"""

import copy
import json
import os
import sys
import unittest

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import ettalib  # noqa: E402
from ettalib import grading, mathq, quizlog, quizschema  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_cli import FIRST, CliCase, at  # noqa: E402
from test_quizflow_support import answers_for, judgments_for, one_transfer, standard_quiz  # noqa: E402


# --- building questions --------------------------------------------------------------------

def fill(prompt, key, **extra):
    """A fill-in question as the tutor writes it; `key` is one accepted answer or a list."""
    question = {"type": "fill_in_blank", "prompt": prompt, "blanks": [key] if isinstance(key, str) else key,
                "explanation": "See the definition.", "difficulty": 1}
    question.update(extra)
    return question


def choice(prompt, texts, right, **extra):
    """A multiple-choice question with these option texts (lettered a, b, c, d in order)."""
    question = {"type": "multiple_choice", "prompt": prompt, "explanation": "See the definition.",
                "difficulty": 1, "options": [{"text": text, "isCorrect": text == right} for text in texts]}
    question.update(extra)
    return question


def written(prompt):
    return {"type": "free_response", "prompt": prompt, "rubric": "One point for each of the four steps.",
            "explanation": "See the definition.", "difficulty": 2}


def canonical(question, qid="q1"):
    """`question` as the engine keeps it once a quiz is sealed (grading reads this form)."""
    out = dict(question, id=qid, is_transfer=bool(question.get("is_transfer")))
    if "options" in out:
        out["options"] = [dict(option, id="abcd"[index]) for index, option in enumerate(out["options"])]
    return out


TRANSFER = fill("A hike of 2 km ends with another 5 km. What total distance in km?", "7", is_transfer=True)
MEGAWATTS = ["5 MW", "50 MW", "500 W", "5 kW"]

# The audit's sheet: a test-out in which only the last answer is right.
AUDIT_SHEET = [
    choice("Which is equal to 5 million watts?", MEGAWATTS, "5 MW"),
    fill("Compute 11 divided by 2.", "5.5"),
    fill("Which relation holds between 2/4 and 0.5? Enter <, = or >.", "="),
    fill("What is 3 minus 3?", "0"),
    fill("Which of <, <=, =, >=, > means strictly less than?", "<"),
    TRANSFER,
]
AUDIT_ANSWERS = {"q1": "5 mW", "q2": "1 1/2", "q3": "", "q4": "1/(1/0)", "q5": "<=", "q6": "7"}
RIGHT_ANSWERS = {"q1": "5 MW", "q2": "5.5", "q3": "=", "q4": "0", "q5": "<", "q6": "7"}


def compare(answer, *accepted, **options):
    return mathq.compare(answer, list(accepted), **options)


class SheetCase(CliCase):
    """A learner's folder and one quiz, driven through the command line."""

    def open_quiz(self, questions, kind="testout"):
        self.init()
        # C325: the warning this quiz draws is accepted.
        return self.etta("quiz", "new", "--accept-warnings",
                         FIRST, "--kind", kind, "--file", self.write("quiz.json", questions))

    def open_standard_quiz(self):
        """The ten-question quiz of the other quiz tests: q6 and q7 fill-ins, q8 a free response."""
        self.quiz = standard_quiz()
        self.placed()
        # C325: the warning this quiz draws is accepted.
        return self.etta("quiz", "new", "--accept-warnings",
                         FIRST, "--kind", "standard", "--file", self.write("quiz.json", self.quiz))

    def submit(self, answers, *flags):
        return self.etta("quiz", "submit", "--file", self.write("answers.json", {"answers": answers}), *flags)

    def record(self, judgments=None):
        if judgments is None:
            return self.etta("quiz", "record", now=at(5))
        return self.etta("quiz", "record", "--file", self.write("judgments.json", {"judgments": judgments}),
                         now=at(5))

    def files(self):
        """Every file in the learner's folder with its bytes."""
        found = {}
        for folder, _, names in os.walk(self.home):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as handle:
                    found[os.path.relpath(path, self.home)] = handle.read()
        return found

    def refused(self, code, *args, **kwargs):
        """The command is refused with `code` and leaves every file exactly as it was."""
        before = self.files()
        reply = self.fails(code, *args, **kwargs)
        self.assertEqual(self.files(), before, "a refused command changed the learner's folder")
        return reply

    def refused_file(self, code, command, name, content, *args):
        return self.refused(code, "quiz", command, *(args + ("--file", self.write(name, content))), now=at(6))

    @staticmethod
    def ids(items):
        return [item["id"] for item in items]

    def full_review(self, quiz_id):
        return {entry["id"]: entry for entry in self.etta("quiz", "review", quiz_id)["review"]}

    def stored(self, quiz_id):
        """The quiz record as it lies in the learner's folder."""
        for folder, _, names in os.walk(os.path.join(self.home, "quizzes")):
            if quiz_id + ".json" in names:
                with open(os.path.join(folder, quiz_id + ".json"), encoding="utf-8") as handle:
                    return json.load(handle)
        self.fail("no record of %s" % quiz_id)


class WorkingCopy(unittest.TestCase):

    def test_these_tests_run_the_engine_beside_them(self):
        here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        self.assertTrue(os.path.realpath(ettalib.__file__).startswith(os.path.realpath(_paths.SCRIPTS_DIR) + os.sep))
        if not os.environ.get("ETTA_SCRIPTS_DIR") and not os.environ.get("ETTA_SKILL_DIR") \
                and not os.environ.get("ETTA_PLUGIN_DIR"):
            self.assertTrue(os.path.realpath(_paths.SCRIPTS_DIR).startswith(here + os.sep), _paths.SCRIPTS_DIR)


# --- the audit's table, end to end ---------------------------------------------------------

class AuditSheet(SheetCase):

    def test_only_the_right_answer_is_credited_and_every_blank_scores_zero(self):
        new = self.open_quiz(AUDIT_SHEET)
        submitted = self.submit(AUDIT_ANSWERS)
        self.assertEqual(submitted["auto_correct"], ["q6"], "the key credits the one right answer and no other")
        self.assertEqual(submitted["blank"], ["q3"])
        self.assertEqual(self.ids(submitted["to_verify"]), ["q1", "q2"])
        self.assertEqual(self.ids(submitted["to_judge"]), ["q4", "q5"])
        shown = {item["id"]: item["learner_answer"] for item in submitted["to_verify"] + submitted["to_judge"]}
        self.assertEqual(shown, {"q1": "5 mW", "q2": "1 1/2", "q4": "1/(1/0)", "q5": "<="},
                         "the tutor is shown what the learner wrote, not an option's text")

        # The two answers the checker could not read wait for the tutor, and a blank cannot be credited.
        self.assertIn("q4", self.refused("E_MISSING_JUDGMENT", "quiz", "record", now=at(4))["message"])
        wrong = {"q4": {"verdict": "incorrect"}, "q5": {"verdict": "incorrect"}}
        for attempt in ({"override": "correct", "basis": "key_error"}, {"verdict": "correct"}):
            self.refused_file("E_BAD_JUDGMENT", "record", "judgments.json", {"judgments": dict(wrong, q3=attempt)})

        result = self.record(wrong)
        self.assertEqual(result["quiz_id"], new["quiz_id"])
        self.assertEqual(result["score"], {"correct": 1, "total": 6, "percent": 17})
        self.assertIs(result["passed"], False)
        self.assertEqual((result["mastery"]["before"], result["mastery"]["after"]), (0.0, 0.0))
        self.assertEqual((result["xp"], result["unlocked"]), ([], []))
        review = self.full_review(result["quiz_id"])
        self.assertEqual({qid: entry["verdict"] for qid, entry in review.items()},
                         {"q1": "incorrect", "q2": "incorrect", "q3": "incorrect", "q4": "incorrect",
                          "q5": "incorrect", "q6": "correct"})
        self.assertEqual((review["q1"]["your_answer"], review["q3"]["your_answer"]), ("5 mW", "(blank)"))
        scores = {entry["id"]: entry["score"] for entry in self.stored(result["quiz_id"])["results"]}
        for qid in submitted["blank"]:
            self.assertEqual(scores[qid], 0.0, "%s was left blank" % qid)
        self.assertEqual(scores, {"q1": 0.0, "q2": 0.0, "q3": 0.0, "q4": 0.0, "q5": 0.0, "q6": 1.0})

    def test_the_same_sheet_answered_right_is_six_of_six(self):
        self.open_quiz(AUDIT_SHEET)
        submitted = self.submit(RIGHT_ANSWERS)
        self.assertEqual(submitted["auto_correct"], ["q1", "q2", "q3", "q4", "q5", "q6"])
        self.assertEqual((submitted["blank"], submitted["to_verify"], submitted["to_judge"]), ([], [], []))
        result = self.record()
        self.assertEqual(result["score"], {"correct": 6, "total": 6, "percent": 100})
        self.assertIs(result["passed"], True)


# --- G1: the text of an option ---------------------------------------------------------------

class OptionText(SheetCase):

    def grade(self, texts, right, answer, **extra):
        return grading.grade_objective(canonical(choice("Which?", texts, right, **extra)), answer)

    def test_a_typed_value_matches_an_option_only_in_its_own_letter_case(self):
        for texts in (["5 mW", "5 MW", "500 W", "5 kW"], ["5 MW", "5 mW", "500 W", "5 kW"]):
            right = self.grade(texts, "5 MW", "5 MW")
            self.assertEqual((right["verdict"], right["learner_answer"]), ("correct", "5 MW"), texts)
            wrong = self.grade(texts, "5 MW", "5 mW")
            self.assertEqual((wrong["verdict"], wrong["learner_answer"]), ("incorrect", "5 mW"), texts)
        for texts in (["g", "G", "k", "K"], ["G", "g", "K", "k"]):
            self.assertEqual(self.grade(texts, "G", "G")["verdict"], "correct", texts)
            self.assertEqual(self.grade(texts, "G", "g")["verdict"], "incorrect", texts)
            self.assertEqual(self.grade(texts, "G", "K")["learner_answer"], "K", texts)

    def test_another_letter_case_is_kept_as_typed_for_the_tutor(self):
        graded = self.grade(MEGAWATTS, "5 MW", "5 mW")
        self.assertEqual((graded["verdict"], graded["score"]), ("incorrect", 0.0))
        self.assertEqual(graded["learner_answer"], "5 mW", "not rewritten to the option it resembles")
        self.assertEqual(graded["correct_answer"], "5 MW")

    def test_a_wrong_options_label_is_not_put_on_an_answer_that_only_resembles_it(self):
        question = canonical(choice("Which?", MEGAWATTS, "5 MW"))
        question["options"][3]["misconception"] = "kilo_for_mega"
        self.assertEqual(grading.grade_objective(question, "5 kW")["misconception"], "kilo_for_mega")
        self.assertIsNone(grading.grade_objective(question, "5 KW")["misconception"])

    def test_letters_and_exact_text_still_match(self):
        for answer in ("a", "A", "(a)", "a)", "A.", "5 MW", " 5 MW ", "5  MW", "5\tMW"):
            graded = self.grade(MEGAWATTS, "5 MW", answer)
            self.assertEqual((graded["verdict"], graded["learner_answer"]), ("correct", "5 MW"), answer)
        self.assertEqual(self.grade(MEGAWATTS, "5 MW", "d")["learner_answer"], "5 kW")
        self.assertEqual(self.grade(["No solution", "One", "Two", "Many"], "No solution", "No solution")["verdict"],
                         "correct")

    def test_two_options_that_differ_only_in_case_are_not_called_the_same_text(self):
        twins = [choice("Which is 5 million watts (item %d)?" % n, ["5 mW", "5 MW", "500 W", "5 kW"], "5 MW")
                 for n in range(1, 6)] + [TRANSFER]
        _, warnings = quizschema.validate(twins, "testout")
        self.assertEqual([text for text in warnings if "same text" in text], [])
        same = [dict(twins[0], options=[{"text": "5 MW", "isCorrect": True}, {"text": "5  MW"},
                                        {"text": "500 W"}, {"text": "5 kW"}])] + twins[1:]
        # C326: once only a warning; a new quiz with two options of one text is now refused.
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(same, "testout")
        self.assertIn("- q1: options a and b have the same text", caught.exception.message)
        _, warnings = quizschema.validate(same, "testout", repeats_refused=False)
        self.assertEqual([text[:40] for text in warnings if "same text" in text],
                         ["q1: options a and b have the same text: "])

    def test_through_the_command_line_in_both_orders(self):
        prompts = ["Which is 5 million watts?", "Which power is 5 000 000 W?", "Pick 5 megawatts.",
                   "Which is 5 thousandths of a watt?", "Which system has no solution?"]
        quiz = [choice(prompts[0], ["5 mW", "5 MW", "500 W", "5 kW"], "5 MW"),
                choice(prompts[1], ["5 MW", "5 mW", "500 W", "5 kW"], "5 MW"),
                choice(prompts[2], MEGAWATTS, "5 MW"),
                choice(prompts[3], ["5 mW", "5 MW", "500 W", "5 kW"], "5 mW"),
                choice(prompts[4], ["no solution", "one solution", "two solutions", "many solutions"],
                       "no solution"),
                TRANSFER]
        new = self.open_quiz(quiz)
        self.assertEqual([text for text in new.get("warnings", []) if "same text" in text], [])
        submitted = self.submit({"q1": "5 MW", "q2": "5 mW", "q3": "5 mW", "q4": "5 mW", "q5": "No Solution",
                                 "q6": "7"})
        self.assertEqual(submitted["auto_correct"], ["q1", "q4", "q6"])
        self.assertEqual({item["id"]: item["learner_answer"] for item in submitted["to_verify"]},
                         {"q2": "5 mW", "q3": "5 mW", "q5": "No Solution"})
        # The capitalized words are the right option: the tutor credits them, as the notes say.
        result = self.record({"q5": {"override": "correct", "basis": "equivalent_answer"}})
        self.assertEqual(result["score"], {"correct": 4, "total": 6, "percent": 67})
        review = self.full_review(result["quiz_id"])
        self.assertEqual([review[qid]["your_answer"] for qid in ("q1", "q2", "q3", "q5")],
                         ["5 MW", "5 mW", "5 mW", "No Solution"])


# --- G2: blanks and relation signs -----------------------------------------------------------

class BlanksAndRelationSigns(SheetCase):

    def test_a_blank_is_never_correct_whatever_the_key(self):
        for key in ("=", "==", "4", "undefined", "$", " ", ""):
            for blank in ("", "   ", "\t", None):
                self.assertEqual(compare(blank, key), "incorrect", (blank, key))
        graded = grading.grade_objective(canonical(fill("Enter <, = or >.", "=")), "")
        self.assertEqual((graded["verdict"], graded["score"], graded["learner_answer"]), ("incorrect", 0.0, "(blank)"))

    def test_the_equals_sign_itself_is_still_an_answer(self):
        self.assertEqual(compare("=", "="), "correct")
        self.assertEqual(compare(" = ", "="), "correct")
        self.assertEqual(compare("==", "=="), "correct")
        self.assertEqual(compare("=", "<"), "uncertain")

    def test_strict_and_inclusive_relation_signs_are_different_answers(self):
        for answer, key in (("<", "<="), ("<=", "<"), (">", ">="), (">=", ">"), ("!", "!="), ("!=", "!"),
                            ("==", "="), ("=", "=="), ("x <", "x <="), ("x >= 3", "x > 3")):
            self.assertEqual(compare(answer, key), "uncertain", (answer, key))
        for answer, key in (("<=", "<="), (">=", ">="), ("!=", "!="), ("< =", "<="), ("x<=3", "x <= 3")):
            self.assertEqual(compare(answer, key), "correct", (answer, key))

    def test_a_trailing_equals_sign_after_an_expression_is_still_dropped(self):
        self.assertEqual(compare("4 =", "4"), "correct")
        self.assertEqual(compare("2x+1 =", "2x+1"), "correct")
        self.assertEqual(compare("x = 4", "4"), "correct")
        self.assertEqual(mathq.normalize("No Solution=="), "nosolution")
        self.assertTrue(mathq.equivalent("4=", "4"))

    def test_every_way_of_leaving_a_question_blank_scores_zero(self):
        prompts = ["2/4 __ 0.5", "3/6 __ 0.5", "4/8 __ 0.5", "5/10 __ 0.5", "6/12 __ 0.5"]
        quiz = [fill("Enter <, = or >: %s" % prompt, "=") for prompt in prompts] + [TRANSFER]
        self.open_quiz(quiz)
        answers = {"q1": "", "q2": "   ", "q3": None, "q5": "=", "q6": "7"}        # q4 is not in the file
        self.refused_file("E_INCOMPLETE", "submit", "answers.json", {"answers": answers})
        submitted = self.submit(answers, "--blank-rest")
        self.assertEqual(submitted["blank"], ["q1", "q2", "q3", "q4"])
        self.assertEqual(submitted["auto_correct"], ["q5", "q6"])
        self.assertEqual((submitted["to_verify"], submitted["to_judge"]), ([], []))
        result = self.record()
        self.assertEqual(result["score"], {"correct": 2, "total": 6, "percent": 33})
        results = {entry["id"]: entry for entry in self.stored(result["quiz_id"])["results"]}
        for qid in submitted["blank"]:
            self.assertEqual((results[qid]["verdict"], results[qid]["score"], results[qid]["learner_answer"]),
                             ("incorrect", 0.0, "(blank)"), qid)

    def test_the_wrong_relation_sign_comes_to_the_tutor(self):
        quiz = [fill("x is at most 3: x __ 3", "<="), fill("x is less than 3: x __ 3", "<"),
                fill("x is at least 3: x __ 3", ">="), fill("x is more than 3: x __ 3", ">"),
                fill("x is not 3: x __ 3", "!="), TRANSFER]
        self.open_quiz(quiz)
        submitted = self.submit({"q1": "<", "q2": "<=", "q3": ">", "q4": ">", "q5": "!=", "q6": "7"})
        self.assertEqual(submitted["auto_correct"], ["q4", "q5", "q6"])
        self.assertEqual(self.ids(submitted["to_judge"]), ["q1", "q2", "q3"])
        self.refused("E_MISSING_JUDGMENT", "quiz", "record", now=at(4))
        result = self.record({qid: {"verdict": "incorrect"} for qid in ("q1", "q2", "q3")})
        self.assertEqual(result["score"], {"correct": 3, "total": 6, "percent": 50})


# --- G3: mixed numbers and numbers side by side -----------------------------------------------

class MixedNumbers(SheetCase):

    def test_a_mixed_number_is_never_read_with_its_digits_run_together(self):
        self.assertEqual(compare("1 1/2", "5.5"), "incorrect")
        self.assertEqual(compare("1 1/2", "11/2"), "incorrect")
        self.assertEqual(compare("2 1/4", "5.25"), "incorrect")
        self.assertEqual(compare("1\u00a01/2", "5.5"), "incorrect")         # a non-breaking space
        self.assertEqual(compare("-1 1/2", "-5.5"), "incorrect")
        self.assertIsNone(mathq.numeric_value("3 4"))

    def test_a_mixed_number_is_read_as_one(self):
        for answer, key in (("1 1/2", "1.5"), ("1 1/2", "3/2"), ("2 1/4", "2.25"), ("-1 1/2", "-1.5"),
                            ("- 1 1/2", "-3/2"), ("1  1/2", "1.5"), ("1 1 / 2", "1.5"), ("1\u00a01/2", "1.5"),
                            ("x = 1 1/2", "1.5"), ("$2 1/3$", "7/3"), ("0 1/2", "0.5"), ("10 3/8", "10.375"),
                            ("1 1/2", "1 1/2"), ("1 2/4", "1 1/2")):
            self.assertEqual(compare(answer, key), "correct", (answer, key))
        self.assertEqual(mathq.numeric_value("3 3/8"), 3.375)
        self.assertEqual(mathq.numeric_value("-2 1/4"), -2.25)
        self.assertEqual(compare("1 1/2", "1.49", tolerance=0.01), "correct")
        self.assertEqual(compare("1 1/2", "1.4", tolerance=0.01), "incorrect")

    def test_a_key_written_as_a_mixed_number_is_read_the_same_way(self):
        self.assertEqual(compare("5.5", "5 1/2"), "correct")
        self.assertEqual(compare("11/2", "5 1/2"), "correct")
        self.assertEqual(compare("25.5", "5 1/2"), "incorrect", "the key is not 51/2")
        self.assertEqual(compare("51/2", "1.5", "3/2", "5 1/2"), "incorrect")
        self.assertEqual(compare("5.5", "1.5", "3/2", "1 1/2"), "incorrect")

    def test_other_numbers_side_by_side_are_not_a_number(self):
        for answer, key in (("3 4", "34"), ("3 4", "7"), ("1 000", "1000"), ("1 3/2", "2.5"), ("1 1/0", "1"),
                            ("1 .5", "1.5"), ("1 1/2 + 1", "2.5"), ("2 1/2 1/2", "2.5"), ("1.5 1/2", "2")):
            self.assertEqual(compare(answer, key), "uncertain", (answer, key))
        # Another accepted form that reads cleanly still decides.
        self.assertEqual(compare("1000", "1 000", "1000"), "correct")
        self.assertEqual(compare("999", "1 000", "1000"), "incorrect")

    def test_the_text_comparison_keeps_the_gap_between_two_numbers(self):
        self.assertEqual(compare("1 1/2 m", "11/2 m"), "uncertain")
        self.assertEqual(compare("3 4 m", "34 m"), "uncertain")
        self.assertEqual(compare("1 1/2 m", "1 1/2 m"), "correct")
        self.assertEqual(compare("1  1/2 m", "1 1/2 m"), "correct")
        self.assertEqual(compare("1 1/2m", "1 1/2 m"), "correct")

    def test_through_the_command_line(self):
        quiz = [fill("What is 3 divided by 2?", ["1.5", "3/2"]), fill("What is 11 divided by 2?", "5.5"),
                fill("Write 11/2 as a mixed number.", "5 1/2"), fill("Write 51/2 as a decimal.", "25.5"),
                fill("What is 30 plus 4?", "34"), TRANSFER]
        new = self.open_quiz(quiz)
        # C398: the sheet has one transfer question, which now draws a warning of its own.
        self.assertEqual(new.get("warnings", []), [one_transfer("testout")],
                         "a mixed number is a key the checker reads")
        submitted = self.submit({"q1": "1 1/2", "q2": "1 1/2", "q3": "5.5", "q4": "5 1/2", "q5": "3 4", "q6": "7"})
        self.assertEqual(submitted["auto_correct"], ["q1", "q3", "q6"])
        self.assertEqual(self.ids(submitted["to_verify"]), ["q2", "q4"])
        self.assertEqual(self.ids(submitted["to_judge"]), ["q5"])
        result = self.record({"q5": {"verdict": "incorrect"}})
        self.assertEqual(result["score"], {"correct": 3, "total": 6, "percent": 50})


# --- G4: arithmetic that leaves the real numbers on the way -----------------------------------

class UndefinedArithmetic(unittest.TestCase):

    def test_a_value_reached_through_infinity_is_not_credited(self):
        for answer, key in (("1/(1/0)", "0"), ("5+1/(1/0)", "5"), ("2^(-(1/0))", "0"), ("1/(0^-1)", "0"),
                            ("sqrt(-1)^0", "1"), ("1/" + "9" * 400, "0"), ("1/(10^308+10^308)", "0"),
                            ("1/(10^200*10^200)", "0"), ("1/10^400", "0"), ("0*(1/0)+3", "3")):
            self.assertIsNone(mathq.numeric_value(answer), answer)
            self.assertEqual(compare(answer, key), "uncertain", (answer, key))
        self.assertEqual(compare("1/0", "0"), "uncertain")

    def test_the_port_of_the_app_still_follows_floating_point(self):
        # `evaluate` follows floating point unless it is asked for finite steps, which is what
        # grading reads (C327: it is no longer a port of the app in anything else).
        self.assertEqual(mathq.evaluate("1/(1/0)"), 0.0)
        self.assertIsNone(mathq.evaluate("1/(1/0)", finite_steps=True))
        self.assertEqual(mathq.evaluate("1/(1/2)", finite_steps=True), 2.0)

    def test_nested_fractions_and_powers_that_stay_finite_are_read(self):
        for answer, key in (("1/(1/2)", "2"), ("1/(1/(1/4))", "0.25"), ("2^-2", "0.25"), ("-2^2", "-4"),
                            ("(1/2)/(1/4)", "2"), ("10^300/10^299", "10"), ("sqrt(16)/(1/2)", "8"),
                            ("0/5", "0"), ("2^0.5", "sqrt(2)")):
            self.assertEqual(compare(answer, key), "correct", (answer, key))
        self.assertEqual(compare("9.8", "9.81", tolerance=0.01), "correct")


# --- GM1 and GM2: a key of zero, and neighboring whole numbers --------------------------------

class ZeroAndWholeNumbers(SheetCase):

    def test_a_tiny_number_is_not_credited_for_a_key_of_zero(self):
        for answer in ("1.6*10^(-19)", "6.67*10^(-11)", "10^(-10)", "0.0000000001", "-10^(-12)", "sqrt(2)^2-2"):
            self.assertEqual(compare(answer, "0"), "uncertain", answer)
        self.assertEqual(compare("1.6*10^(-19)", "5", "0"), "uncertain")

    def test_zero_itself_and_a_plain_miss_are_still_decided(self):
        for answer in ("0", "0.0", "-0", "5-5", "0/7", "0*3", "1/2-0.5"):
            self.assertEqual(compare(answer, "0"), "correct", answer)
        for answer in ("0.00000001", "0.001", "1", "-3"):
            self.assertEqual(compare(answer, "0"), "incorrect", answer)
        # C054: this was "incorrect". A tolerance took the answer past the rule for a key of 0,
        # though a relative tolerance allows nothing around 0; now the tutor decides, as
        # without one.
        self.assertEqual(compare("1.6*10^(-19)", "0", tolerance=0.01), "uncertain")
        self.assertEqual(compare("0", "0", tolerance=0.01), "correct")

    def test_a_tolerance_does_not_take_the_tutor_out_of_a_key_of_zero(self):
        # C054. Failed before the fix: with a tolerance each of these was "incorrect", so
        # rounding residue was marked wrong by the key.
        for answer in ("sqrt(2)^2-2", "sqrt(3)^2-3", "sqrt(5)^2-5", "1.6*10^(-19)", "-10^(-12)"):
            for tolerance in (None, 0.01, 0.05):
                self.assertEqual(compare(answer, "0", tolerance=tolerance), "uncertain", (answer, tolerance))
                self.assertEqual(compare(answer, "0.0", tolerance=tolerance), "uncertain", (answer, tolerance))
        for answer in ("0", "0.0", "-0", "5-5", "1/2-0.5", "0.1+0.2-0.3", "1-0.9-0.1"):
            self.assertEqual(compare(answer, "0", tolerance=0.01), "correct", answer)
        for answer in ("0.00000001", "0.001", "1", "-3"):
            self.assertEqual(compare(answer, "0", tolerance=0.01), "incorrect", answer)
        # Another accepted answer still decides when the tolerance reaches it.
        self.assertEqual(compare("5.01", "0", "5", tolerance=0.01), "correct")
        self.assertEqual(compare("sqrt(2)^2-2", "5", "0", tolerance=0.01), "uncertain")
        self.assertEqual(compare("6", "5", "0", tolerance=0.01), "incorrect")

    def test_two_different_whole_numbers_are_never_equal(self):
        for answer, key in (("1000000008", "1000000007"), ("1000000001", "1000000000"),
                            ("123456789013", "123456789012"), ("10^12+1", "10^12"), ("3628801", "3628800")):
            self.assertEqual(compare(answer, key), "incorrect", (answer, key))

    def test_whole_numbers_reached_by_decimal_arithmetic_still_match(self):
        for answer, key in (("1000000007.0", "1000000007"), ("10^9+7", "1000000007"), ("0.1*30", "3"),
                            ("1/3*3", "1"), ("0.1+0.2", "0.3"), ("3.0000000000001", "3"),
                            ("1000000000001", "1000000000000.5")):
            self.assertEqual(compare(answer, key), "correct", (answer, key))

    def test_through_the_command_line(self):
        quiz = [fill("Net force on the cart, in N?", "0"), fill("Net field at the midpoint, in N/C?", "0"),
                fill("What is 10^9 + 7?", "1000000007"), fill("What is 10^9 + 9?", "1000000009"),
                fill("What is 5 minus 5?", "0"), TRANSFER]
        self.open_quiz(quiz)
        submitted = self.submit({"q1": "1.6*10^(-19)", "q2": "sqrt(2)^2-2", "q3": "1000000008",
                                 "q4": "1000000009", "q5": "0", "q6": "7"})
        self.assertEqual(submitted["auto_correct"], ["q4", "q5", "q6"])
        self.assertEqual(self.ids(submitted["to_judge"]), ["q1", "q2"])
        self.assertEqual(self.ids(submitted["to_verify"]), ["q3"])
        result = self.record({"q1": {"verdict": "incorrect"}, "q2": {"verdict": "correct"}})
        self.assertEqual(result["score"], {"correct": 4, "total": 6, "percent": 67})

    def test_a_key_of_zero_with_a_tolerance_through_the_command_line(self):
        # C054. Failed before the fix: q1 and q2 came back in to_verify, marked wrong by the key.
        quiz = [fill("Net force on the cart, in N?", "0", tolerance=0.01),
                fill("Net field at the midpoint, in N/C?", "0", tolerance=0.01),
                fill("Net charge of the atom, in C?", "0", tolerance=0.01),
                fill("Net torque on the beam, in N m?", "0", tolerance=0.01),
                fill("Net flux through the closed box, in Wb?", "0"), TRANSFER]
        self.open_quiz(quiz)
        submitted = self.submit({"q1": "sqrt(2)^2-2", "q2": "1.6*10^(-19)", "q3": "0", "q4": "0.001",
                                 "q5": "sqrt(2)^2-2", "q6": "7"})
        self.assertEqual(submitted["auto_correct"], ["q3", "q6"])
        self.assertEqual(self.ids(submitted["to_judge"]), ["q1", "q2", "q5"], "with a tolerance as without")
        self.assertEqual(self.ids(submitted["to_verify"]), ["q4"])
        result = self.record({"q1": {"verdict": "correct"}, "q2": {"verdict": "incorrect"},
                              "q5": {"verdict": "correct"}})
        self.assertEqual(result["score"], {"correct": 4, "total": 6, "percent": 67})


# --- G5 and GM3: a free response's score ------------------------------------------------------

HUGE = 10 ** 400                    # a whole number too large for a float
BAD_SCORES = (10, 2, 50, 82, 1.0001, 1.0000001, -1, -0.0001, HUGE, -HUGE, float("inf"), float("-inf"),
              float("nan"), True, False, "0.8", None, [0.8])


class Scores(SheetCase):

    def test_only_a_number_from_0_to_1_is_a_score(self):
        for score in (0, 1, 0.0, 1.0, 0.25, 0.69, 0.7):
            self.assertIs(grading.usable_score(score), True, score)
        for score in BAD_SCORES:
            self.assertIs(grading.usable_score(score), False, score)

    def test_a_score_outside_the_range_is_refused_not_held_to_it(self):
        question = canonical(written("Explain."))
        for score in BAD_SCORES:
            with self.assertRaises(EttaError, msg=repr(score)[:20]) as caught:
                grading.apply_judgment(question, None, {"score": score})
            self.assertEqual(caught.exception.code, "E_MISSING_JUDGMENT")
            self.assertIn("a number from 0 to 1", caught.exception.message)
        self.assertIn("outside 0 to 1", grading.judgment_problem(question, None, {"score": 10}))
        self.assertNotIn("outside", grading.judgment_problem(question, None, {}))

    def test_the_pass_mark_and_both_ends_still_work(self):
        question = canonical(written("Explain."))
        for score, verdict in ((0, "incorrect"), (0.69, "incorrect"), (0.7, "correct"), (1, "correct")):
            final = grading.apply_judgment(question, None, {"score": score})
            self.assertEqual((final["score"], final["verdict"]), (float(score), verdict))

    def judgments(self, score):
        """A judgments file whose q8 (the free response) has this score, as JSON text."""
        return '{"judgments": {"q8": {"score": %s}}}' % score

    def test_record_refuses_the_score_and_changes_nothing(self):
        self.open_standard_quiz()
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(self.quiz)))
        for score in ("10", "2", "50", "1.0001", "-1", "true", str(HUGE), '"0.8"'):
            reply = self.refused_file("E_MISSING_JUDGMENT", "record", "judgments.json", self.judgments(score))
            self.assertIn("q8", reply["message"])
        # C405: a number that is not finite is now refused when the file is read, wherever it
        # stands in it (E_BAD_FILE, which names the same place), before the score is looked at.
        for score in ("1e999", "-1e999", "NaN"):
            reply = self.refused_file("E_BAD_FILE", "record", "judgments.json", self.judgments(score))
            self.assertIn("q8.score", reply["message"])
        self.assertIn("outside 0 to 1", self.refused_file("E_MISSING_JUDGMENT", "record", "judgments.json",
                                                         self.judgments("10"))["message"])
        result = self.etta("quiz", "record", "--file", self.write("judgments.json", self.judgments("0.69")),
                           now=at(7))
        self.assertEqual(result["score"], {"correct": 9, "total": 10, "percent": 90,
                                           "partial_credit": [{"question": 8, "score": 0.69, "counted": "wrong"}]})

    def test_amend_refuses_the_score_and_changes_nothing(self):
        self.open_standard_quiz()
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(self.quiz)))
        first = self.etta("quiz", "record", "--file", self.write("judgments.json", self.judgments("0.25")),
                          now=at(5))
        self.assertEqual(first["score"]["correct"], 9)
        for score in ("10", "2", "50", "1.0001", "-1", "true", str(HUGE), '"0.8"'):
            reply = self.refused_file("E_BAD_AMEND", "amend", "changes.json",
                                      '{"q8": {"basis": "regrade", "score": %s}}' % score, first["quiz_id"])
            self.assertIn("q8", reply["message"])
        # C405: as in the test above, the file is refused for such a number when it is read.
        for score in ("1e999", "NaN"):
            reply = self.refused_file("E_BAD_FILE", "amend", "changes.json",
                                      '{"q8": {"basis": "regrade", "score": %s}}' % score, first["quiz_id"])
            self.assertIn("q8.score", reply["message"])
        amended = self.etta("quiz", "amend", first["quiz_id"], "--file",
                            self.write("changes.json", {"q8": {"basis": "regrade", "score": 0.7}}), now=at(8))
        self.assertEqual(amended["score"]["correct"], 10)
        self.assertEqual(self.stored(first["quiz_id"])["results"][7]["score"], 0.7)


# --- C405: odd values in a file the tutor wrote ------------------------------------------------

class OddValuesInAFile(SheetCase):
    """C405: a list where a word belongs, a number that is not finite and a whole number
    hundreds of digits long each stopped a quiz command as an internal error. Each is refused
    with a message that names the place, the quiz stays open, and a corrected file is taken."""

    def answered(self):
        self.open_standard_quiz()
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(self.quiz)))

    def judgments(self, entry):
        """The judgments of the standard quiz as JSON text, with `entry` (JSON text) for q8."""
        return '{"judgments": {"q8": %s}}' % entry

    def test_a_list_as_set_aside_is_refused(self):
        self.answered()
        reply = self.refused_file("E_BAD_JUDGMENT", "record", "judgments.json",
                                  self.judgments('{"score": 1, "set_aside": ["repeat"]}'))
        self.assertIn('q8: "set_aside" takes only "repeat"', reply["message"])

    def test_a_number_that_is_not_finite_is_refused_wherever_it_stands(self):
        self.answered()
        before = self.files()
        for written_as, read_as in (("NaN", "NaN"), ("Infinity", "Infinity"), ("-Infinity", "-Infinity"),
                                    ("1e999", "Infinity"), ("-1e999", "-Infinity")):
            with self.subTest(number=written_as):
                reply = self.refused_file("E_BAD_FILE", "record", "judgments.json",
                                          self.judgments('{"score": 1, "feedback": %s}' % written_as))
                self.assertIn("judgments.json", reply["message"])
                self.assertIn("judgments.q8.feedback", reply["message"])
                self.assertIn(read_as, reply["message"])
                self.assertIn("Nothing was changed", reply["fix"])
                reply = self.refused_file("E_BAD_FILE", "record", "judgments.json",
                                          '{"judgments": {"q8": {"score": 1}}, "extra": [0, {"x": %s}]}' % written_as)
                self.assertIn("extra[1].x", reply["message"])
        self.assertEqual(self.files(), before, "a refused file leaves the folder as it was")
        self.assertEqual(self.etta("quiz", "status")["phase"], "awaiting_judgment")
        result = self.etta("quiz", "record", "--file",
                           self.write("judgments.json", self.judgments('{"score": 1, "feedback": "Good."}')),
                           now=at(7))
        self.assertEqual(result["score"]["correct"], 10)

    def test_a_file_that_is_one_number_that_is_not_finite_is_refused(self):
        self.answered()
        reply = self.refused_file("E_BAD_FILE", "record", "judgments.json", "NaN")
        self.assertIn("NaN", reply["message"])

    def test_a_number_deep_inside_lists_is_refused_in_a_message_of_ordinary_length(self):
        self.answered()
        reply = self.refused_file("E_BAD_FILE", "record", "judgments.json", "[" * 400 + "NaN" + "]" * 400)
        self.assertIn("[0][0][0]", reply["message"])
        self.assertIn('"...', reply["message"])
        self.assertLess(len(reply["message"]), 400)

    def test_a_tolerance_hundreds_of_digits_long_is_refused(self):
        self.placed()
        quiz = standard_quiz()
        (fill_in,) = [question for question in quiz if question["type"] == "fill_in_blank"][:1]
        fill_in["tolerance"] = HUGE
        reply = self.refused("E_BAD_QUIZ", "quiz", "new", "--accept-warnings", FIRST, "--kind", "standard",
                             "--file", self.write("quiz.json", quiz))
        self.assertIn("tolerance", json.dumps(reply))
        self.assertIs(self.etta("quiz", "status")["pending"], False)


# --- G6 and GM3: one entry for each question --------------------------------------------------

class OneEntryPerQuestion(SheetCase):

    def setUp(self):
        super().setUp()
        self.open_standard_quiz()
        self.answers = answers_for(self.quiz)["answers"]            # every answer right

    def twice(self, first, second, wrong="a"):
        """The answers with q1 given under two spellings, the right one and a wrong one."""
        answers = dict(self.answers)
        del answers["q1"]
        ordered = {first[0]: first[1], second[0]: second[1]}
        ordered.update(answers)
        return {"answers": ordered}

    def test_two_spellings_of_one_question_in_a_file_are_refused(self):
        for pair in ((("q1", "a"), ("1", "b")), (("q1", "b"), ("1", "a")), (("1", "b"), ("q1", "a")),
                     (("q1", "b"), (" Q1 ", "a")), (("q1", "b"), ("01", "a")), (("Q1", "a"), ("q1", "b"))):
            for command in ("save", "submit"):
                reply = self.refused_file("E_BAD_FILE", command, "answers.json", self.twice(*pair))
                self.assertIn("q1", reply["message"])
                self.assertIn("more than once", reply["message"])

    def test_a_key_written_twice_in_a_file_is_refused(self):
        # C030: JSON allows it, and a reader keeps the last value and never shows the first,
        # so an answer or a judgment could be replaced without a word.
        rest = ", ".join('"q%d": "b"' % n for n in range(2, 11))
        for command in ("save", "submit"):
            reply = self.refused_file("E_BAD_FILE", command, "answers.json",
                                      '{"answers": {"q1": "a", "q1": "b", %s}}' % rest)
            self.assertIn('the key "q1" more than once', reply["message"])
            self.assertIn("Nothing was changed", reply["fix"])
        self.etta("quiz", "submit", "--file", self.write("answers.json", {"answers": self.answers}))
        for text in ('{"judgments": {"q8": {"score": 0.2}, "q8": {"score": 1}}}',
                     '{"judgments": {"q8": {"score": 0.2, "score": 1}}}',
                     '{"felt": "ok", "judgments": {"q8": {"score": 1}}, "felt": "hard"}'):
            reply = self.refused_file("E_BAD_FILE", "record", "judgments.json", text)
            self.assertIn("more than once", reply["message"])
        first = self.etta("quiz", "record", "--file",
                          self.write("judgments.json", {"judgments": {"q8": {"score": 0.2}}}), now=at(7))
        reply = self.refused_file("E_BAD_FILE", "amend", "changes.json",
                                  '{"q8": {"basis": "regrade", "score": 0.3}, "q8": {"basis": "regrade", "score": 1}}',
                                  first["quiz_id"])
        self.assertIn('the key "q8" more than once', reply["message"])
        # A quiz file, at any depth, and a file of the learner's words.
        quiz = json.dumps(standard_quiz("B")).replace('"difficulty": 2', '"difficulty": 2, "difficulty": 5', 1)
        reply = self.refused("E_BAD_FILE", "quiz", "new", FIRST, "--kind", "review", "--file",
                             self.write("quiz.json", quiz), now=at(9))
        self.assertIn('the key "difficulty" more than once', reply["message"])
        reply = self.refused("E_BAD_FILE", "note", "--file",
                             self.write("note.json", '{"text": "Likes graphs.", "text": "Dislikes graphs."}'), now=at(9))
        self.assertIn('the key "text" more than once', reply["message"])

    def test_one_spelling_of_any_kind_is_still_taken(self):
        answers = dict(self.answers)
        answers["01"] = answers.pop("q1")
        answers[" Q2 "] = answers.pop("q2")
        answers["3"] = answers.pop("q3")
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", {"answers": answers}))
        self.assertEqual(submitted["auto_correct"], ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q9", "q10"])

    def test_a_digit_that_is_not_an_ordinary_digit_is_an_unknown_question(self):
        for key in ("\u00b2", "q\u00b2", "\u0663", "9" * 5000):
            answers = dict(self.answers)
            answers[key] = "b"
            reply = self.refused_file("E_UNKNOWN_QUESTION", "submit", "answers.json", {"answers": answers})
            self.assertIn("q1 to q10", reply["fix"])

    def test_a_later_file_still_replaces_a_saved_answer(self):
        self.etta("quiz", "save", "--file", self.write("answers.json", {"answers": {"q1": "a", "q2": "b"}}))
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", {"answers": self.answers}))
        self.assertIn("q1", submitted["auto_correct"], "the submitted b replaced the saved a")

    def test_judgments_and_changes_that_name_a_question_twice_are_refused(self):
        self.etta("quiz", "submit", "--file", self.write("answers.json", {"answers": self.answers}))
        for judgments in ({"q8": {"score": 0.2, "error_pattern": "no_reasoning"}, "8": {"score": 1}},
                          {"8": {"score": 1}, "q8": {"score": 0.2, "error_pattern": "no_reasoning"}},
                          {"q8": {"score": 0.2}, "Q8": {"score": 1}}):
            reply = self.refused_file("E_BAD_FILE", "record", "judgments.json", {"judgments": judgments})
            self.assertIn("q8", reply["message"])
        first = self.etta("quiz", "record", "--file",
                          self.write("judgments.json", {"judgments": {"8": {"score": 0.2}}}), now=at(7))
        self.assertEqual(first["score"]["correct"], 9)
        changes = {"q8": {"basis": "regrade", "score": 0.3}, "08": {"basis": "regrade", "score": 1}}
        self.refused_file("E_BAD_FILE", "amend", "changes.json", changes, first["quiz_id"])
        amended = self.etta("quiz", "amend", first["quiz_id"], "--file",
                            self.write("changes.json", {"08": {"basis": "regrade", "score": 1}}), now=at(8))
        self.assertEqual(amended["score"]["correct"], 10)


# --- nothing that was rightly accepted is now refused -----------------------------------------

class StillAccepted(SheetCase):

    ACCEPTED = (
        # fractions and decimals
        ("1/2", "0.5"), ("0.50", "1/2"), ("$1/2$", "0.5"), ("x = 1 / 2", "0.5"), ("3/4", "0.75"), ("6/8", "3/4"),
        ("-1/2", "-0.5"), ("7/3", "7/3"), ("(1+2)/4", "0.75"), ("1/(1/2)", "2"), (".5", "0.5"), ("5.", "5"),
        # powers and roots
        ("2^3", "8"), ("2^-2", "0.25"), ("2^3^2", "512"), ("(-2)^2", "4"), ("-2^2", "-4"), ("sqrt(16)", "4"),
        ("sqrt(2)/2", "1/sqrt(2)"), ("2*pi", "6.283185307179586"), ("e^2", "7.38905609893065"),
        # negative numbers
        ("-4", "-4"), ("- 4", "-4"), ("-(3-5)", "2"), ("3 - 5", "-2"), ("-0.5", "-1/2"), ("--3", "3"),
        ("2*-3", "-6"), ("x = -4", "-4"),
        # scientific notation as the notes tell the tutor to write it
        ("6.67*10^(-11)", "6.67*10^(-11)"), ("6.67 * 10^(-11)", "6.67*10^(-11)"), ("6.67*10^-11", "6.67*10^(-11)"),
        ("45*10^(-11)", "4.5*10^(-10)"), ("3*10^8", "300000000"), ("3.0 * 10^8", "3*10^8"),
        ("1.6*10^(-19)", "1.6*10^(-19)"), ("6.02*10^23", "6.02*10^23"), ("300,000,000", "3*10^8"),
        # thousands separators, spaces around operators
        ("1,000", "1000"), ("12,345,678.5", "12345678.5"), ("1 + 2", "3"), ("2 * (3 + 4)", "14"),
        ("1 / 2", "0.5"), ("2 ^ 3", "8"), ("( 1 + 2 ) / 4", "0.75"), ("10 - 3 - 2", "5"),
        # units and other text, matched as written
        ("5 MW", "5 MW"), ("5MW", "5 MW"), ("3.77 m/s", "3.77 m/s"), ("9.8 m/s^2", "9.8 m/s^2"),
        ("12 kg", "12kg"), ("2x + 1", "2x+1"), ("undefined", "undefined"), ("(1, 2)", "(1,2)"),
        ("x = 2 or x = 3", "x=2 or x=3"), ("no solution", "no solution"), ("y = 2x + 1", "y=2x+1"),
        ("4 =", "4"), ("<=", "<="), ("=", "="),
    )

    def test_right_answers_are_still_marked_right(self):
        for answer, key in self.ACCEPTED:
            self.assertEqual(compare(answer, key), "correct", (answer, key))

    def test_measured_answers_within_the_tolerance_are_still_right(self):
        for answer, key in (("9.8", "9.81"), ("9.81", "9.8"), ("6.7*10^(-11)", "6.67*10^(-11)"),
                            ("3*10^8", "2.998*10^8"), ("-9.8", "-9.81"), ("1/3", "0.333")):
            self.assertEqual(compare(answer, key, tolerance=0.01), "correct", (answer, key))
        self.assertEqual(compare("9.5", "9.81", tolerance=0.01), "incorrect")
        self.assertEqual(compare("6.67*10^(-10)", "6.67*10^(-11)", tolerance=0.01), "incorrect")

    def test_wrong_and_unreadable_answers_are_sorted_as_before(self):
        for answer, key in (("5", "4"), ("1/3", "1/2"), ("-4", "4"), ("4.5*10^(-11)", "4.5*10^(-10)"),
                            ("0", "8.85*10^(-12)"), ("1000001", "1000000")):
            self.assertEqual(compare(answer, key), "incorrect", (answer, key))
        for answer, key in (("2pi", "2*pi"), ("6.67e-11", "6.67*10^(-11)"), ("(1, 2)", "(2, 1)"),
                            ("x=4 or x=-4", "4"), ("four", "4"), ("5 mW", "5 MW"), ("3.77", "3.77 m/s"),
                            ("0,5", "0.5")):
            self.assertEqual(compare(answer, key), "uncertain", (answer, key))

    def test_a_sheet_of_right_answers_in_many_forms_is_credited_in_full(self):
        quiz = [fill("What is 3 divided by 4?", ["3/4", "0.75"]), fill("What is 2 to the power -2?", "0.25"),
                fill("What is 3 minus 7?", "-4"),
                fill("G in N m^2/kg^2, to 3 significant figures?", "6.67*10^(-11)", tolerance=0.01),
                fill("The speed, with its unit?", "3.77 m/s"),
                choice("Which is 5 million watts?", MEGAWATTS, "5 MW"), TRANSFER]
        self.open_quiz(quiz)
        submitted = self.submit({"q1": "6/8", "q2": "1/4", "q3": "- 4", "q4": "6.674 * 10^(-11)",
                                 "q5": "3.77 m/s", "q6": "5 MW", "q7": "7"})
        self.assertEqual(submitted["auto_correct"], ["q1", "q2", "q3", "q4", "q5", "q6", "q7"])
        self.assertEqual(self.record()["score"], {"correct": 7, "total": 7, "percent": 100})


# --- replay grades stored records again -------------------------------------------------------

def record_of(question, answer, verdict, overridden=False, pattern=None, sent=None):
    """The part of a stored quiz record that replay grades again: one question, its answer,
    the result the record holds, and the log's first entry with the judgment the tutor sent
    for it (`sent`; none when the checker of the day settled the question by itself)."""
    result = {"id": "q1", "verdict": verdict, "score": 1.0 if verdict == "correct" else 0.0,
              "pattern": pattern, "note": None, "feedback": None, "overridden": overridden}
    return {"questions": [canonical(question)], "answers": {"q1": answer}, "results": [result],
            "log": [{"n": 1, "command": "record", "at": "2026-03-02T10:00:00Z", "felt": None,
                     "judgments": {} if sent is None else {"q1": sent},
                     "results": {"q1": {name: value for name, value in result.items() if name != "id"}}}]}


class Replay(SheetCase):
    """quizlog.first_judgments gives, for the replay, the judgments the tutor sent when a quiz
    was recorded, from the record's log, after checking that they give the record's first
    results again under the current checker; None when they do not (the quiz is then named
    as not carried). Nothing is worked out for a judgment that was never sent, nor for a
    record without a log (C165: the rules that did were removed)."""

    def assertCarried(self, record, expected):
        rebuilt = quizlog.first_judgments(record)
        self.assertEqual(rebuilt, {"judgments": expected})
        for question in record["questions"]:
            qid = question["id"]
            stored = [result for result in record["results"] if result["id"] == qid][0]
            again = grading.apply_judgment(question, grading.grade_objective(question, record["answers"][qid]),
                                           rebuilt["judgments"].get(qid))
            self.assertEqual((again["verdict"], again["score"]), (stored["verdict"], stored["score"]), qid)

    def assertNotCarried(self, record):
        self.assertIsNone(quizlog.first_judgments(record))

    def assertCreditedAsThen(self, record):
        """The record is carried with no judgment for q1, which is named as an answer the
        key credited at first grading: `quiz record` repeats that credit in a replay."""
        self.assertEqual(quizlog.first_judgments(record), {"judgments": {}, "key_credited": ["q1"]})

    def test_a_result_the_old_checker_credited_by_itself_is_not_given_a_judgment_nobody_sent(self):
        # C165: these were carried by a judgment worked out from the result (a wrong key, or
        # the tutor's verdict). The tutor sent none, so none is sent now.
        #
        # C412, C431: this test once required more, that such a quiz be named as not carried
        # ("the checker no longer gives the first result by itself"). A sitting the learner
        # sat and passed was then dropped whenever the checker was made stricter. The quiz is
        # now carried: still with no judgment, and with the answer named as one the key
        # credited then, so that the sitting keeps the score it had.
        self.assertCreditedAsThen(record_of(choice("Which?", MEGAWATTS, "5 MW"), "5 mW", "correct"))
        self.assertCreditedAsThen(record_of(fill("11 divided by 2?", "5.5"), "1 1/2", "correct"))
        self.assertCreditedAsThen(record_of(fill("10^9 + 7?", "1000000007"), "1000000008", "correct"))
        self.assertCreditedAsThen(record_of(fill("x is at most 3", "<="), "<", "correct"))
        self.assertCreditedAsThen(record_of(fill("30 plus 4?", "34"), "3 4", "correct"))
        self.assertCreditedAsThen(record_of(fill("3 minus 3?", "0"), "1/(1/0)", "correct"))
        self.assertCreditedAsThen(record_of(fill("Net force in N?", "0"), "1.6*10^(-19)", "correct"))
        # What the checker still credits by itself is carried with nothing to send.
        self.assertCarried(record_of(fill("11 divided by 2?", "5.5"), "5 1/2", "correct"), {})

    def test_an_answer_the_key_of_1_15_credited_and_the_checker_now_leaves_to_the_tutor_is_credited_as_then(self):
        # C412: the question typed back inside parentheses. C431: a sum that is not 0.
        # Version 1.15.0 credited both by the key, so the tutor was never asked and sent
        # nothing; the checker now leaves both to the tutor. C446: 1.16.0 credited the third.
        for prompt, key, answer in (("Compute 3*4+2^3", "20", "(3*4+2^3)"),
                                    ("Calculate 7 minus 7", "0", "1 + 10^(-20) - 1"),
                                    ("Write 3/8 as a decimal", "0.375", "3/(8)")):
            question = fill(prompt, key)
            self.assertEqual(grading.grade_objective(canonical(question), answer)["verdict"], "uncertain")
            self.assertCreditedAsThen(record_of(question, answer, "correct"))

    def test_an_answer_the_key_credited_and_the_checker_now_marks_wrong_is_credited_as_then(self):
        # C445: exactly 5/2, credited by 1.16.0 against a key of 2 because its float is 2.0.
        question, answer = fill("Calculate 9 minus 7", "2"), "(10^16 + 2.5) - 10^16"
        self.assertEqual(grading.grade_objective(canonical(question), answer)["verdict"], "incorrect")
        self.assertCreditedAsThen(record_of(question, answer, "correct"))

    def test_only_an_answer_the_key_credited_with_nothing_sent_is_repeated_as_it_was(self):
        # C412, C431: the rule above is for that case alone. Everything else must still
        # give its first result again under the checker as it is now.
        typed_back = fill("Compute 3*4+2^3", "20")
        credited = record_of(typed_back, "(3*4+2^3)", "correct")
        self.assertCreditedAsThen(credited)

        def changed(change):
            record = copy.deepcopy(credited)
            change(record)
            return record

        def first(record):
            return record["log"][0]["results"]["q1"]

        # Something was sent for it: a verdict, a note for the learner, a mark.
        for sent in ({"verdict": "incorrect", "error_pattern": "types_the_question_back"},
                     {"feedback": "Work it out."}, {"set_aside": "repeat"}, {"not_transfer": True}):
            self.assertNotCarried(changed(lambda record: record["log"][0]["judgments"].update(q1=sent)))
        # The first result is not the key's plain credit.
        for field, value in (("verdict", "incorrect"), ("score", 0.0), ("score", 0.5), ("overridden", True),
                             ("set_aside", "repeat"), ("not_transfer", True), ("pattern", "a_label"),
                             ("note", "typed the question back")):
            with self.subTest(field=field, value=value):
                self.assertNotCarried(changed(lambda record: first(record).update({field: value})))
        # The key marked it wrong then, and the checker now leaves it to the tutor: nobody
        # sent a verdict, and none is made up.
        self.assertNotCarried(record_of(typed_back, "(3*4+2^3)", "incorrect"))
        self.assertNotCarried(record_of(fill("30 plus 4?", "34"), "3 4", "incorrect"))
        # A written answer is never the key's to credit, and a blank is nobody's.
        self.assertNotCarried(record_of(written("Explain why 3*4+2^3 is 20."), "Powers come first.", "correct"))
        self.assertNotCarried(record_of(typed_back, "", "correct"))
        # The tutor credited it then (the checker of the day left it to the tutor), and the
        # checker now marks it wrong: the verdict that was sent is no override.
        self.assertNotCarried(record_of(fill("3 plus 4?", "7"), "8", "correct", sent={"verdict": "correct"}))

    def test_an_answer_the_tutor_credited_and_the_key_now_credits_is_carried_with_what_was_sent(self):
        # The other way round (C412): 1.15.0 sent "(-3)" and "3/4" to the tutor as the
        # question typed back, the tutor credited them, and the checker now credits them by
        # the key. The verdict is sent as it was, and nothing is named as credited then.
        sent = {"verdict": "correct"}
        for question, answer in ((fill("Compute 5 + (-3) - 5.", "-3"), "(-3)"),
                                 (fill("Which is larger, 3/4 or 2/3?", "(3/4)"), "3/4")):
            self.assertEqual(grading.grade_objective(canonical(question), answer)["verdict"], "correct")
            record = record_of(question, answer, "correct", sent=sent)
            self.assertEqual(quizlog.first_judgments(record), {"judgments": {"q1": sent}})
            self.assertCarried(record, {"q1": sent})

    def test_a_wrong_result_the_checker_now_leaves_to_the_tutor_is_carried_as_wrong(self):
        # The tutor's judgment said the answer was wrong and why; the checker now leaves the
        # verdict to the tutor, and the verdict that was sent settles it.
        wrong = {"verdict": "incorrect", "error_pattern": "adds_the_digits"}
        self.assertCarried(record_of(fill("3 plus 4?", "7"), "3 4", "incorrect", pattern="adds_the_digits",
                                     sent=wrong), {"q1": wrong})
        self.assertCarried(record_of(fill("3 plus 2?", "5"), "1/(1/0)", "incorrect", pattern="adds_the_digits",
                                     sent=wrong), {"q1": wrong})
        # C165: a judgment that named the mistake and no verdict is sent as it was, and no
        # verdict is added to it.
        self.assertNotCarried(record_of(fill("3 plus 4?", "7"), "3 4", "incorrect", pattern="adds_the_digits",
                                        sent={"error_pattern": "adds_the_digits"}))

    def test_an_answer_the_tutor_had_to_override_and_the_key_now_reads_is_carried(self):
        # Recorded as incorrect by the old key and overridden by the tutor; the key now agrees.
        # The override is sent as it was (C165: it was once left out as no longer needed).
        override = {"override": "correct", "basis": "key_error"}
        self.assertCarried(record_of(fill("3 divided by 2?", ["1.5", "3/2"]), "1 1/2", "correct", overridden=True,
                                     sent=override), {"q1": override})
        self.assertCarried(record_of(fill("Write 11/2 as a mixed number.", "5 1/2"), "5.5", "correct",
                                     overridden=True, sent=override), {"q1": override})
        self.assertCarried(record_of(choice("Which?", ["5 mW", "5 MW", "500 W", "5 kW"], "5 MW"), "5 MW", "correct",
                                     overridden=True, sent=override), {"q1": override})
        # ... or leaves it to the tutor's verdict.
        self.assertCarried(record_of(fill("1000?", "1000"), "1 000", "correct", overridden=True, sent=override),
                           {"q1": override})
        # An override the key still needs is still an override.
        self.assertCarried(record_of(fill("3 divided by 2?", "1.5"), "3", "correct", overridden=True, sent=override),
                           {"q1": override})

    def test_a_credited_blank_cannot_be_made_again(self):
        # The old checker matched a blank to the key "=". Nothing can credit a blank now, so
        # the quiz is named as not carried, never replayed with a different result.
        self.assertNotCarried(record_of(fill("Enter <, = or >.", "="), "", "correct"))

    def test_a_record_written_after_the_fixes_is_rebuilt_exactly(self):
        self.open_quiz(AUDIT_SHEET)
        self.submit(dict(AUDIT_ANSWERS, q1="5 megawatts", q2="5 1/2"))
        judgments = {"q1": {"override": "correct", "basis": "equivalent_answer"},
                     "q4": {"verdict": "incorrect", "error_pattern": "divides_by_zero"},
                     "q5": {"verdict": "correct"}}
        result = self.record(judgments)
        self.assertEqual(result["score"], {"correct": 4, "total": 6, "percent": 67})
        record = self.stored(result["quiz_id"])
        # The record keeps what the tutor sent, so that is what is given back: the override
        # with the basis it had.
        self.assertEqual(quizlog.first_judgments(record), {"judgments": judgments})
        self.assertCarried(record, judgments)
        # C165: without its log the record gives no judgments at all. They were once worked
        # out from the results, with an override's basis taken to be a wrong key.
        del record["log"]
        self.assertFalse(quizlog.has_log(record))
        self.assertNotCarried(record)


if __name__ == "__main__":
    unittest.main()
