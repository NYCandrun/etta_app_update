"""Tests for quizschema: quiz validation/repair, the learner-safe view, the hash, the
fingerprints that keep questions fresh and the authoring warnings; and for the grading
marks that only lower what a right answer counts for.

QuizSchemaRustTests carries the test cases of the desktop app's
ai/quiz_schema.rs.
"""

import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants, grading, quizschema  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402


def free(prompt="a", **extra):
    question = {"id": "q1", "type": "free_response", "prompt": prompt, "rubric": "r",
                "explanation": "", "difficulty": 1}
    question.update(extra)
    return question


def mc(prompt="Pick one.", **extra):
    question = {
        "type": "multiple_choice", "prompt": prompt,
        "options": [
            {"id": "a", "text": "3", "isCorrect": False, "misconception": "off_by_one"},
            {"id": "b", "text": "4", "isCorrect": True},
            {"id": "c", "text": "5", "isCorrect": False},
            {"id": "d", "text": "8", "isCorrect": False, "misconception": "doubled"},
        ],
        "explanation": "2 + 2 = 4.", "difficulty": 2, "is_transfer": False,
    }
    question.update(extra)
    return question


def fib(prompt="x = ____", **extra):
    question = {"type": "fill_in_blank", "prompt": prompt, "blanks": ["4", "4.0"],
                "common_wrong": [{"answer": "-4", "misconception": "sign_error"}],
                "explanation": "Take the positive root.", "difficulty": 1, "is_transfer": False}
    question.update(extra)
    return question


def right_at(question, place):
    """A copy of a multiple-choice question with its right option at `place` (0 to 3)."""
    out = copy.deepcopy(question)
    for index, option in enumerate(out["options"]):
        option["isCorrect"] = index == place
        if option["isCorrect"]:
            option.pop("misconception", None)
    return out


def quiz(n, transfer=1):
    """A valid mixed quiz of n questions, the last `transfer` of them transfer questions.
    The right option moves from one multiple-choice question to the next (C398: all in one
    place draws a warning, which `mc` alone would)."""
    makers = [mc, fib, free]
    questions = [makers[i % 3](prompt="Question %d" % (i + 1)) for i in range(n)]
    questions = [right_at(q, i % 4) if q["type"] == "multiple_choice" else q for i, q in enumerate(questions)]
    for question in questions[n - transfer:]:
        question["is_transfer"] = True
    return questions


def sized(kind, n):
    """A valid quiz of `kind` with `n` questions, and the concepts it expects: one probe per
    question for a placement, and for a sheet as few planned concepts as the per-concept
    limits allow, the questions shared out in turn."""
    raw = quiz(n)
    if kind == "placement":
        expect = ["alg_%03d" % (i + 1) for i in range(n)]
    elif kind in quizschema.PER_CONCEPT_TARGET:
        _fewest, most = quizschema.per_concept_range(kind)
        expect = ["alg_%03d" % (i + 1) for i in range(max(1, -(-n // most)))]
    else:
        return raw, None
    for i, question in enumerate(raw):
        question["concept_id"] = expect[i % len(expect)]
    return raw, expect


SAME_TEXT = ("options a and b have the same text: only one of them can be the right answer, so make "
             "every option different")


class Base(unittest.TestCase):
    def problems(self, raw, kind="retry", expect_concepts=None):
        """The E_BAD_QUIZ message for a quiz that must be rejected."""
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(raw, kind, expect_concepts)
        self.assertEqual(caught.exception.code, "E_BAD_QUIZ")
        # C372: the advice now ends with a period, as every fix line does.
        # The whole quiz to a new file: an edit of the old one can be shown to the learner,
        # with the lines around it (references/quizzes.md, "The quiz file").
        self.assertEqual(caught.exception.fix,
                         "Fix these, write the whole quiz to a new file, and call quiz new again.")
        return caught.exception.message


class QuizSchemaRustTests(Base):
    def test_short_answer_is_repaired_to_free_response(self):
        raw = """[
          {"id":"q1","type":"free_response","prompt":"a","rubric":"r",
           "explanation":"","difficulty":1,"is_transfer":false},
          {"id":"q2","type":"short_answer","prompt":"Define a limit.",
           "explanation":"...","difficulty":2,"is_transfer":false},
          {"id":"q3","type":"free_response","prompt":"c","rubric":"r",
           "explanation":"","difficulty":1,"is_transfer":false}
        ]"""
        questions, _ = quizschema.validate(raw, "retry")
        self.assertEqual(len(questions), 3)
        self.assertEqual(questions[1]["type"], "free_response")
        self.assertEqual(questions[1]["rubric"], "Grade for correctness and completeness.")

    def test_other_free_text_aliases_are_repaired(self):
        raw = [free("a", type="open_ended"), free("b", type="essay"), free("c")]
        questions, _ = quizschema.validate(raw, "retry")
        self.assertEqual([q["type"] for q in questions], ["free_response"] * 3)

    def test_empty_or_too_small_quiz_is_rejected(self):
        self.assertIn("too few questions", self.problems("[]"))
        self.assertIn("too few questions (2 < 3)", self.problems([free("a"), free("b")]))
        three, _ = quizschema.validate([free("a"), free("b"), free("c")], "retry")
        self.assertEqual(len(three), constants.MIN_QUESTIONS)

    def test_duplicate_ids_are_renumbered(self):
        dup = [free("a", id="q1"), free("b", id="q2"), free("c", id="q2")]
        questions, _ = quizschema.validate(dup, "retry")
        self.assertEqual([q["id"] for q in questions], ["q1", "q2", "q3"])
        # The canonical quiz passes validation again unchanged.
        again, _ = quizschema.validate(json.dumps(questions), "retry")
        self.assertEqual(again, questions)

    def test_markdown_fenced_json_is_tolerated(self):
        inner = json.dumps([free("a"), free("b"), free("c")], indent=1)
        self.assertEqual(len(quizschema.validate("```json\n%s\n```" % inner, "retry")[0]), 3)
        self.assertEqual(len(quizschema.validate("```\n%s\n```" % inner, "retry")[0]), 3)

    def test_unknown_type_is_rejected_not_zeroed(self):
        raw = [{"id": "q1", "type": "matching", "prompt": "x", "explanation": "", "difficulty": 1}]
        self.assertIn('q1: unsupported question type "matching"', self.problems(raw))

    def test_multiple_choice_requires_exactly_one_correct(self):
        two_correct = mc(options=[{"id": "a", "text": "x", "isCorrect": True},
                                  {"id": "b", "text": "y", "isCorrect": True}])
        message = self.problems([two_correct, free("b"), free("c")])
        self.assertIn("q1: multiple_choice must have exactly one correct option (found 2)", message)
        none_correct = mc(options=[{"id": "a", "text": "x"}, {"id": "b", "text": "y"}])
        self.assertIn("(found 0)", self.problems([none_correct, free("b"), free("c")]))


class InputShapeTests(Base):
    def test_accepts_list_or_questions_object(self):
        raw = [free("a"), free("b"), free("c")]
        from_list, _ = quizschema.validate(raw, "retry")
        from_object, _ = quizschema.validate({"questions": raw}, "retry")
        self.assertEqual(from_list, from_object)

    def test_must_be_a_list(self):
        for raw in [{"quiz": []}, {"questions": "nope"}, 7, None]:
            self.assertIn("must be a JSON array", self.problems(raw))
        self.assertIn("not valid JSON", self.problems("[{oops"))

    def test_a_key_given_twice_in_quiz_text_is_refused(self):
        # C030: the second value would replace the first without a word.
        text = json.dumps([free("a"), free("b"), free("c")]).replace('"prompt": "a"', '"prompt": "a", "prompt": "z"')
        self.assertIn('an object gives the key "prompt" more than once', self.problems(text))

    def test_unknown_kind(self):
        with self.assertRaises(EttaError) as caught:
            quizschema.validate([free("a"), free("b"), free("c")], "pop")
        self.assertEqual(caught.exception.code, "E_BAD_KIND")

    def test_input_is_not_modified(self):
        raw = quiz(4)
        before = copy.deepcopy(raw)
        quizschema.validate(raw, "retry")
        self.assertEqual(raw, before)


class QuestionRuleTests(Base):
    def one(self, question):
        """Validate `question` as q1 of a small quiz and return its canonical form."""
        questions, _ = quizschema.validate([question, free("b"), free("c")], "retry")
        return questions[0]

    def test_canonical_multiple_choice(self):
        self.assertEqual(self.one(mc()), {
            "id": "q1", "type": "multiple_choice", "prompt": "Pick one.",
            "options": [
                {"id": "a", "text": "3", "isCorrect": False, "misconception": "off_by_one"},
                {"id": "b", "text": "4", "isCorrect": True},
                {"id": "c", "text": "5", "isCorrect": False},
                {"id": "d", "text": "8", "isCorrect": False, "misconception": "doubled"},
            ],
            "explanation": "2 + 2 = 4.", "difficulty": 2, "is_transfer": False,
        })

    def test_canonical_fill_in_blank(self):
        self.assertEqual(self.one(fib()), {
            "id": "q1", "type": "fill_in_blank", "prompt": "x = ____",
            "blanks": ["4", "4.0"],
            "common_wrong": [{"answer": "-4", "misconception": "sign_error"}],
            "explanation": "Take the positive root.", "difficulty": 1, "is_transfer": False,
        })

    def test_canonical_free_response(self):
        self.assertEqual(self.one(free("Why?", id="zzz", rubric=" Names the rule. ")), {
            "id": "q1", "type": "free_response", "prompt": "Why?", "rubric": "Names the rule.",
            "explanation": "", "difficulty": 1, "is_transfer": False,
        })

    def test_canonical_questions_grade(self):
        question = self.one(mc())
        self.assertEqual(grading.grade_objective(question, "B")["verdict"], "correct")
        self.assertEqual(grading.grade_objective(question, "d")["misconception"], "doubled")
        question = self.one(fib())
        self.assertEqual(grading.grade_objective(question, "-4")["misconception"], "sign_error")

    def test_prompt_is_required(self):
        for prompt in [None, "", "   ", 12]:
            message = self.problems([free(prompt), free("b"), free("c")])
            self.assertIn("q1: missing string prompt", message)

    def test_type_is_required(self):
        question = free("a")
        del question["type"]
        self.assertIn("q1: missing string type", self.problems([question, free("b"), free("c")]))
        self.assertIn("q2: not a JSON object", self.problems([free("a"), "what is 2+2?", free("c")]))

    def test_defaults(self):
        question = self.one({"type": "free_response", "prompt": "Why?"})
        self.assertEqual(question["explanation"], "")
        self.assertEqual(question["difficulty"], 1)
        self.assertFalse(question["is_transfer"])
        self.assertEqual(question["rubric"], "Grade for correctness and completeness.")
        self.assertEqual(self.one(free(rubric="  "))["rubric"], quizschema.DEFAULT_RUBRIC)

    def test_difficulty_is_clamped(self):
        for given, kept in [(0, 1), (-2, 1), (3, 3), (5, 5), (9, 5), ("4", 1), (2.0, 1),
                            (None, 1), (True, 1)]:
            self.assertEqual(self.one(free(difficulty=given))["difficulty"], kept, given)

    def test_transfer_flag_spellings(self):
        self.assertTrue(self.one(free(is_transfer=True))["is_transfer"])
        self.assertTrue(self.one(free(isTransfer=True))["is_transfer"])
        # As in the app: is_transfer, when present, is the one that is read.
        self.assertFalse(self.one(free(is_transfer=None, isTransfer=True))["is_transfer"])

    def test_a_transfer_flag_that_is_not_true_or_false_is_refused(self):
        # C031: "yes" (and "true" in quotes) used to make an ordinary question without a word.
        # Only a real true counts, as before; a new quiz that writes anything else is now refused.
        for flag in ("yes", "true", 1):
            message = self.problems([free(is_transfer=flag), free("b"), free("c")])
            self.assertIn('q1: "is_transfer" must be true or false, not %s' % json.dumps(flag), message)
            self.assertIn("q1: ", self.problems([free(isTransfer=flag), free("b"), free("c")]))
        # A quiz that was already recorded is still read, with a warning, and the flag is false.
        questions, warnings = quizschema.validate([free(is_transfer="yes"), free("b"), free("c")],
                                                  "retry", repeats_refused=False)
        self.assertFalse(questions[0]["is_transfer"])
        self.assertEqual(warnings, ['q1: "is_transfer" must be true or false, not "yes"'])

    def test_a_key_that_is_not_known_is_refused_by_name(self):
        # C031: a misspelled field was dropped in silence, and the question lost what it held.
        keys = ("type, prompt, concept_id, options, blanks, tolerance, common_wrong, rubric, "
                "explanation, difficulty, is_transfer, chart")
        message = self.problems([fib(tolerence=0.01), free("b", explantion="x"), free("c")])
        self.assertIn('- q1: unknown key "tolerence": it would not be read, so correct its name or '
                      "remove it (the keys are %s)" % keys, message)
        self.assertIn('- q2: unknown key "explantion"', message)
        self.assertIn("The quiz has 2 problem(s):", message)
        for misnamed in ("commonWrong", "common_wrongs", "transfer", "answer", "Prompt"):
            self.assertIn('q1: unknown key "%s"' % misnamed,
                          self.problems([fib(**{misnamed: 1}), free("b"), free("c")]))

    def test_a_key_that_is_not_known_in_an_option_or_a_common_wrong_entry_is_refused(self):
        # C031
        options = [{"id": "a", "text": "x", "isCorrect": True},
                   {"id": "b", "text": "y", "misconcepton": "slip"},
                   {"text": "z", "is_correct": False, "note": "n"}, {"text": "w"}]
        message = self.problems([mc(options=options), free("b"), free("c")])
        self.assertIn('- q1: option b: unknown key "misconcepton": it would not be read, so correct its '
                      "name or remove it (the keys are id, text, isCorrect, misconception)", message)
        self.assertIn('- q1: option c: unknown key "note"', message)
        self.assertIn("The quiz has 2 problem(s):", message)
        wrongs = [{"answer": "-4", "misconception": "sign_error", "label": "x"}]
        self.assertIn('- q1: common_wrong: unknown key "label": it would not be read, so correct its '
                      "name or remove it (the keys are answer, misconception)",
                      self.problems([fib(common_wrong=wrongs), free("b"), free("c")]))

    def test_every_key_the_engine_reads_or_writes_is_known(self):
        # C031: both spellings that are read, and a question already made canonical ("id",
        # and "figure" once drawn), as a recorded quiz brought into the record again holds it.
        raw = [mc(isTransfer=True, options=[{"id": "a", "text": "x", "is_correct": True},
                                            {"id": "b", "text": "y", "isCorrect": False,
                                             "misconception": "slip"},
                                            {"text": "z"}, {"text": "w"}]),
               fib(tolerance=0.01, concept_id="alg_001"), free("c", figure={"path": "charts/x.svg"})]
        questions, warnings = quizschema.validate(raw, "retry")
        self.assertEqual(warnings, [])
        again, warnings = quizschema.validate(copy.deepcopy(questions), "retry")
        self.assertEqual(warnings, [])
        self.assertEqual([q["type"] for q in again], [q["type"] for q in questions])

    def test_an_unknown_key_in_a_recorded_quiz_is_only_a_warning(self):
        # C031: a quiz an earlier engine accepted can still be brought into the record again.
        raw = [fib(tolerence=0.01), mc(options=[{"text": "x", "isCorrect": True, "why": "w"},
                                                {"text": "y"}, {"text": "z"}, {"text": "v"}]),
               free("c")]
        questions, warnings = quizschema.validate(raw, "retry", repeats_refused=False)
        self.assertEqual(len(questions), 3)
        self.assertEqual([text.split(":")[0] + ":" + text.split(":")[1] for text in warnings],
                         ['q1: unknown key "tolerence"', "q2: option a"])

    def test_is_correct_spellings(self):
        question = self.one(mc(options=[{"id": "a", "text": "x", "is_correct": True},
                                        {"id": "b", "text": "y", "isCorrect": False}]))
        self.assertEqual([o["isCorrect"] for o in question["options"]], [True, False])

    def test_option_ids_are_assigned_when_missing(self):
        question = self.one(mc(options=[{"text": "w"}, {"text": "x", "isCorrect": True},
                                        {"text": "y"}, {"text": "z"}]))
        self.assertEqual([o["id"] for o in question["options"]], ["a", "b", "c", "d"])
        self.assertEqual(grading.grade_objective(question, "b")["verdict"], "correct")

    def test_option_ids_must_be_unique(self):
        clash = mc(options=[{"id": "a", "text": "x", "isCorrect": True},
                            {"id": "A", "text": "y"}])
        self.assertIn("q1: option ids must be unique", self.problems([clash, free("b"), free("c")]))

    def test_options_must_be_well_formed(self):
        right = {"id": "b", "text": "y", "isCorrect": True}
        cases = [
            (mc(options=None), "multiple_choice missing options array"),
            (mc(options=[right]), "multiple_choice needs at least 2 options (found 1)"),
            (mc(options=["x", right]), "option is not an object"),
            (mc(options=[{"id": "a"}, right]), "option missing text"),
            (mc(options=[{"id": "a", "text": "  "}, right]), "option missing text"),
        ]
        for question, expected in cases:
            self.assertIn("q1: " + expected, self.problems([question, free("b"), free("c")]))

    def test_correct_option_keeps_no_misconception(self):
        question = self.one(mc(options=[
            {"id": "a", "text": "x", "isCorrect": True, "misconception": "oops"},
            {"id": "b", "text": "y", "misconception": "  "}]))
        self.assertNotIn("misconception", question["options"][0])
        self.assertNotIn("misconception", question["options"][1])

    def test_blanks_rules(self):
        self.assertIn("q1: fill_in_blank missing blanks array",
                      self.problems([fib(blanks="4"), free("b"), free("c")]))
        for blanks in [[], ["", "  "], [None, {}]]:
            self.assertIn("q1: fill_in_blank has no acceptable answers",
                          self.problems([fib(blanks=blanks), free("b"), free("c")]))
        self.assertEqual(self.one(fib(blanks=[" 1/2 ", "", None, 0.5, 3]))["blanks"],
                         ["1/2", "0.5", "3"])

    def test_common_wrong_is_optional_and_cleaned(self):
        self.assertNotIn("common_wrong", self.one(fib(common_wrong=None)))
        self.assertNotIn("common_wrong", self.one(fib(common_wrong=[])))
        questions, warnings = quizschema.validate([
            fib(common_wrong=[{"answer": -4, "misconception": " sign_error "},
                              {"answer": "16"}, "8",
                              {"answer": "8/2", "misconception": "none_really"}]),
            free("b"), free("c")], "retry")
        self.assertEqual(questions[0]["common_wrong"],
                         [{"answer": "-4", "misconception": "sign_error"}])
        self.assertEqual(len([w for w in warnings if "common_wrong" in w]), 3)
        self.assertTrue(any('"8/2"' in w and "equals an accepted answer" in w for w in warnings))

    def test_every_problem_is_listed_at_once(self):
        message = self.problems([
            {"type": "matching", "prompt": ""},
            mc(options=[{"text": "x", "isCorrect": True}, {"text": "y", "isCorrect": True}]),
            fib(blanks=[]),
            free("ok"),
        ], "standard")
        for expected in ["The quiz has 6 problem(s):",
                         '- q1: unsupported question type "matching"',
                         "- q1: missing string prompt",
                         "- q2: multiple_choice must have exactly one correct option (found 2)",
                         "- q3: fill_in_blank has no acceptable answers",
                         "- a standard quiz needs 8 to 12 questions (found 4)",
                         "- mastery needs transfer evidence"]:
            self.assertIn(expected, message)

    def test_etta_chart_block_is_rejected(self):
        fence = '```etta-chart\n{"funcs":[{"expr":"x^2"}]}\n```'
        with_chart = [
            free("Look at this:\n" + fence),
            free("Or this:\n~~~ etta-chart\n{}\n~~~"),
            free("a", explanation=fence),
            mc(options=[{"text": fence, "isCorrect": True}, {"text": "y"}]),
        ]
        for question in with_chart:
            message = self.problems([question, free("b"), free("c")])
            self.assertIn("q1: contains an etta-chart block", message)
            self.assertIn('"chart" field', message, "the message says where a figure goes")
        # Mentioning the word, or another fenced block, is fine.
        self.one(free("What does an etta-chart show?\n```python\nprint(1)\n```"))


class WholeQuizRuleTests(Base):
    def test_count_limits_per_kind(self):
        # The limits come from constants; every kind the quiz flow serves has them.
        self.assertLessEqual({"placement", "retry", "review", "standard", "testout",
                              "mixed", "milestone", "check"}, set(constants.QUIZ_KINDS))
        for kind, (_target, minimum, maximum) in constants.QUIZ_KINDS.items():
            for n in (minimum, maximum):
                raw, expect = sized(kind, n)
                questions, _ = quizschema.validate(raw, kind, expect)
                self.assertEqual(len(questions), n, kind)
                self.assertEqual([q["id"] for q in questions], ["q%d" % i for i in range(1, n + 1)])
            for n in (minimum - 1, maximum + 1):
                raw, expect = sized(kind, n)
                message = self.problems(raw, kind, expect)
                if n < constants.MIN_QUESTIONS:
                    self.assertIn("too few questions", message)
                else:
                    self.assertIn("a %s quiz needs" % kind, message)
                    self.assertIn("(found %d)" % n, message)

    def test_count_messages(self):
        self.assertIn("a standard quiz needs 8 to 12 questions (found 13)",
                      self.problems(quiz(13), "standard"))
        self.assertIn("a placement quiz needs exactly 6 questions (found 5)",
                      self.problems(quiz(5), "placement"))

    def test_transfer_is_required_for_mastery_kinds(self):
        sizes = {"standard": 10, "review": 5, "testout": 8}
        for kind, n in sizes.items():
            message = self.problems(quiz(n, transfer=0), kind)
            self.assertIn("mastery needs transfer evidence", message)
            self.assertIn("The quiz has 1 problem(s):", message)
            questions, _ = quizschema.validate(quiz(n, transfer=1), kind)
            self.assertEqual(sum(q["is_transfer"] for q in questions), 1)

    def test_transfer_is_not_required_for_retry_or_placement(self):
        quizschema.validate(quiz(4, transfer=0), "retry")
        raw = quiz(6, transfer=0)
        for i, question in enumerate(raw):
            question["concept_id"] = "alg_%03d" % i
        quizschema.validate(raw, "placement", ["alg_%03d" % i for i in range(6)])

    def test_isTransfer_spelling_counts_as_transfer_evidence(self):
        raw = quiz(5, transfer=0)
        raw[0]["isTransfer"] = True
        del raw[0]["is_transfer"]
        quizschema.validate(raw, "review")


class PlacementTests(Base):
    PROBES = ["alg_010", "alg_025", "alg_042", "alg_051", "precalc_001", "trig_007"]

    def placement(self, concept_ids):
        raw = quiz(len(concept_ids), transfer=0)
        for question, concept_id in zip(raw, concept_ids):
            if concept_id is not None:
                question["concept_id"] = concept_id
        return raw

    def test_valid_placement_keeps_concept_ids_in_any_order(self):
        shuffled = list(reversed(self.PROBES))
        questions, _ = quizschema.validate(self.placement(shuffled), "placement", self.PROBES)
        self.assertEqual([q["concept_id"] for q in questions], shuffled)

    def test_every_question_needs_a_concept_id(self):
        ids = list(self.PROBES)
        ids[2] = None
        message = self.problems(self.placement(ids), "placement", self.PROBES)
        self.assertIn("q3: placement question missing concept_id", message)
        self.assertIn("missing alg_042", message)

    def test_multiset_must_match(self):
        ids = list(self.PROBES)
        ids[5] = "alg_010"                      # alg_010 twice, trig_007 never
        message = self.problems(self.placement(ids), "placement", self.PROBES)
        self.assertIn("placement needs one question per probe concept: "
                      "missing trig_007; not expected alg_010", message)

    def test_multiset_counts_duplicates(self):
        expect = ["alg_010", "alg_010", "alg_025", "alg_042", "alg_051", "trig_007"]
        quizschema.validate(self.placement(expect), "placement", expect)
        self.assertIn("missing alg_010; not expected precalc_001",
                      self.problems(self.placement(self.PROBES), "placement", expect))

    def test_other_kinds_drop_concept_id(self):
        raw = quiz(4)
        raw[0]["concept_id"] = "alg_010"
        questions, _ = quizschema.validate(raw, "retry")
        self.assertNotIn("concept_id", questions[0])


class WarningTests(Base):
    def warnings(self, raw, kind="retry"):
        return quizschema.validate(raw, kind)[1]

    def test_clean_quiz_has_no_warnings(self):
        self.assertEqual(self.warnings(quiz(10, transfer=2), "standard"), [])

    def test_standard_quiz_with_one_question_type(self):
        # C398: the right option moves, and two questions are transfer questions, so that this
        # quiz draws only the warning the test is about.
        raw = [right_at(mc(prompt="Question %d" % i), i % 4) for i in range(8)]
        raw[0]["is_transfer"] = raw[1]["is_transfer"] = True
        self.assertEqual(self.warnings(raw, "standard"),
                         ["every question is multiple_choice; mix at least two question types"])
        # Only the standard quiz is linted for this.
        self.assertEqual(self.warnings(raw[:5], "review"), [])

    def test_fewer_transfer_questions_than_the_plan_asks_for(self):
        # C398: the plan's mix asks a standard quiz and a test-out for two.
        expected = ("a %s quiz usually has 2 transfer questions (found 1): transfer answers carry a "
                    "quarter of mastery, so follow the plan's mix unless there is a reason not to")
        self.assertEqual(self.warnings(quiz(10, transfer=1), "standard"), [expected % "standard"])
        self.assertEqual(self.warnings(quiz(8, transfer=1), "testout"), [expected % "testout"])
        for kind, n, transfer in (("standard", 10, 2), ("standard", 10, 3), ("testout", 8, 2),
                                  ("review", 5, 1), ("retry", 4, 1), ("retry", 4, 0), ("check", 6, 1)):
            self.assertEqual(self.warnings(quiz(n, transfer=transfer), kind), [], (kind, transfer))
        # A recorded quiz that a replay brings in again cannot be written again: no warning.
        self.assertEqual(quizschema.validate(quiz(10, transfer=1), "standard", repeats_refused=False)[1], [])

    def test_the_usual_transfer_counts_are_the_plans(self):
        # C398: the brief's plan and this warning must name the same numbers.
        from ettalib import brief
        for kind, count in quizschema.USUAL_TRANSFER.items():
            self.assertEqual(brief.QUIZ_MIX[kind]["transfer"], count, kind)
        for kind in quizschema.KINDS_NEEDING_TRANSFER:
            self.assertEqual(brief.QUIZ_MIX[kind]["transfer"], quizschema.USUAL_TRANSFER.get(kind, 1), kind)

    def test_the_right_option_always_in_one_place(self):
        # C398
        same = [mc(prompt="Question %d" % i) for i in range(4)] + [free("f", is_transfer=True)]
        self.assertEqual(self.warnings(same), [
            "the right option is the second in all 4 multiple-choice questions: vary its place, so that "
            "the pattern cannot be answered instead of the questions"])
        first = [right_at(question, 0) for question in same[:4]] + same[4:]
        self.assertIn("the right option is the first in all 4", self.warnings(first)[0])
        # Three questions are too few to call a pattern, and one in another place breaks it.
        self.assertEqual(self.warnings(same[1:]), [])
        self.assertEqual(self.warnings([right_at(same[0], 3)] + same[1:]), [])
        # A recorded quiz that a replay brings in again cannot be written again: no warning.
        self.assertEqual(quizschema.validate(same, "retry", repeats_refused=False)[1], [])

    def test_option_count(self):
        three = mc(options=[{"text": "x", "isCorrect": True}, {"text": "y"}, {"text": "z"}])
        self.assertEqual(self.warnings([three, free("b"), free("c")]),
                         ["q1: has 3 options; 4 is usual"])

    def test_text_compared_blank_is_named(self):
        found = self.warnings([fib(blanks=["2x+1", "1+2x", "4", "undefined", "no solution"]),
                               free("b"), fib(prompt="P", blanks=["(1, 2)"])])
        self.assertEqual(found, [
            'q1: blank "2x+1": the checker will compare this as text; consider free_response '
            "or add equivalent forms",
            'q1: blank "1+2x": the checker will compare this as text; consider free_response '
            "or add equivalent forms",
            'q3: blank "(1, 2)": the checker will compare this as text; consider free_response '
            "or add equivalent forms",
        ])

    def test_a_blank_with_a_digit_that_is_not_read_as_a_number_is_named(self):
        """C056: "2pi" and "1e5" look like numbers and are compared as text."""
        found = self.warnings([fib(blanks=["2pi"]), free("b"), fib(prompt="P", blanks=["1e5"]),
                               fib(prompt="Q", blanks=["undefined"])])
        self.assertEqual(found, [
            'q1: blank "2pi": the checker will compare this as text; consider free_response '
            "or add equivalent forms",
            'q3: blank "1e5": the checker will compare this as text; consider free_response '
            "or add equivalent forms",
        ])

    def test_a_tolerance_on_an_answer_of_zero_is_named(self):
        """C054: a relative tolerance allows nothing around 0."""
        found = self.warnings([fib(blanks=["0"], tolerance=0.01), free("b"),
                               fib(prompt="P", blanks=["0.5", "1/2"], tolerance=0.01)])
        self.assertEqual(found, ['q1: "tolerance" is relative, so it allows nothing around an accepted answer '
                                 "of 0: an answer that is not exactly 0 goes to you to judge"])

    def test_readable_blanks_do_not_warn(self):
        # C333: each blank in a question of its own. They used to share one list, which now
        # draws a warning of its own: one list holds the ways of writing ONE answer.
        blanks = ["1/2", "-4", "sqrt(2)/2", "2*pi", "x = 4", "$3.50", "1,000", "2^3"]
        for blank in blanks:
            question = fib(blanks=[blank], common_wrong=None)
            self.assertEqual(self.warnings([question, free("b"), free("c")]), [], blank)

    def test_two_different_values_in_one_list_of_blanks_draw_a_warning(self):
        # C333: either alone earned full credit, with nobody shown the half answer.
        both_roots = fib(prompt="Solve x^2 = 9. Give both solutions.", blanks=["3", "-3"], common_wrong=None)
        self.assertEqual(self.warnings([both_roots, free("b"), free("c")]), [
            'q1: blanks "3" and "-3" are different values, and either one alone earns full credit: '
            '"blanks" lists the ways of writing one answer, so ask for two values in a free_response '
            "or in two questions"])
        # Ways of writing one answer, a rounded form included, are what the list is for.
        for blanks in (["4", "4.0", "x = 4"], ["1/3", "0.33", "0.333"], ["pi", "3.14", "22/7"],
                       ["0.5", "1/2", "$0.50$"], ["Paris", "Madrid"], ["2x+1", "3"]):
            question = fib(blanks=blanks, common_wrong=None)
            found = [text for text in self.warnings([question, free("b"), free("c")]) if "different values" in text]
            self.assertEqual(found, [], blanks)
        # With a tolerance, two values further apart than it allows are two values.
        close = fib(blanks=["9.8", "9.81"], tolerance=0.01, common_wrong=None)
        self.assertEqual(self.warnings([close, free("b"), free("c")]), [])
        apart = fib(blanks=["9.8", "10"], tolerance=0.01, common_wrong=None)
        self.assertIn('q1: blanks "9.8" and "10" are different values',
                      self.warnings([apart, free("b"), free("c")])[0])

    def test_one_answer_for_each_of_two_gaps_is_refused(self):
        # C333: "x = ___ and y = ___" keyed ["2", "3"] credited "2" alone in full.
        two_gaps = fib(prompt="Solve x+y=5, x-y=-1. x = ___ and y = ___", blanks=["2", "3"], common_wrong=None)
        expected = ('q1: the prompt has 2 gaps and blanks "2" and "3" are different values: either one '
                    'alone would earn full credit, because "blanks" lists the ways of writing one answer; '
                    "ask for one value in each question, or use a free_response")
        self.assertIn("- " + expected, self.problems([two_gaps, free("b"), free("c")]))
        # A recorded quiz that a replay brings in again is only warned about.
        self.assertEqual(quizschema.validate([two_gaps, free("b"), free("c")], "retry",
                                             repeats_refused=False)[1], [expected])
        # Two gaps for two ways of writing one answer are fine, and so is one gap.
        same = fib(prompt="x = ___ (or ___ as a decimal)", blanks=["1/2", "0.5"], common_wrong=None)
        self.assertEqual(self.warnings([same, free("b"), free("c")]), [])

    def test_ambiguous_options(self):
        # C326: two options with one text were only warned about, and the learner who picked
        # the twin of the right one was marked wrong. A new quiz is refused; a recorded one
        # that a replay brings in again keeps the warning.
        same_text = mc(options=[{"text": "x m", "isCorrect": True}, {"text": "x  m"},
                                {"text": "y"}, {"text": "z"}])
        self.assertIn("- q1: " + SAME_TEXT, self.problems([same_text, free("b"), free("c")]))
        self.assertEqual(quizschema.validate([same_text, free("b"), free("c")], "retry",
                                             repeats_refused=False)[1], ["q1: " + SAME_TEXT])
        # Letter case tells two options apart (g and G, mW and MW), as it does when a typed
        # answer is matched; this pair used to be reported as the same text.
        case_differs = mc(options=[{"text": "x", "isCorrect": True}, {"text": "X"},
                                   {"text": "y"}, {"text": "z"}])
        self.assertEqual(self.warnings([case_differs, free("b"), free("c")]), [])
        text_is_an_id = mc(options=[{"id": "a", "text": "b", "isCorrect": True},
                                    {"id": "b", "text": "m"}, {"id": "c", "text": "x"},
                                    {"id": "d", "text": "y"}])
        found = self.warnings([text_is_an_id, free("b"), free("c")])
        self.assertEqual(len(found), 1)
        self.assertIn('option text "b" is also another option\'s id', found[0])

    def test_a_letter_that_is_another_option_s_id_is_found_as_a_learner_would_type_it(self):
        # A triangle's sides named $a$, $b$ and $c$: the learner types "a" for the side a, and
        # is given option a, which reads $c$. Only the bare letter used to be noticed.
        for written in ("$c$", "(c)", "c)", "c", "$(c)$"):
            quiz = [mc(options=[{"text": written, "isCorrect": True}, {"text": "x"}, {"text": "y"}, {"text": "z"}]),
                    free("b"), free("c")]
            found = self.warnings(quiz)
            self.assertEqual(found, ['q1: option text "%s" is also another option\'s id; a typed "c" will be '
                                     "read as the id" % written])
        # The letter of its own place, a letter no option has, and ordinary texts are left alone.
        for written in ("$a$", "(a)", "$m$", "$2c$", "c + 1"):
            quiz = [mc(options=[{"text": written, "isCorrect": True}, {"text": "x"}, {"text": "y"}, {"text": "z"}]),
                    free("b"), free("c")]
            self.assertEqual(self.warnings(quiz), [], written)


class EqualOptionTests(Base):
    """C326: a wrong option equal in value to the right one marks a right answer wrong."""

    def warnings(self, options, right=0):
        question = mc(options=[{"text": text, "isCorrect": place == right}
                               for place, text in enumerate(options)])
        return quizschema.validate([question, free("b"), free("c")], "retry")[1]

    def test_a_wrong_option_equal_in_value_to_the_right_one_draws_a_warning(self):
        self.assertEqual(self.warnings(["1/2", "0.5", "2", "1/4"]), [
            "q1: option b (0.5) equals the correct option (1/2) in value, so a learner who picks it is "
            "marked wrong: change it, unless the question asks which form is right"])
        found = self.warnings(["0.75", "$3/4$", "6/8", "4/3"], right=1)
        self.assertEqual([text[:15] for text in found], ["q1: option a (0", "q1: option c (6"])

    def test_options_that_differ_in_value_or_are_not_numbers_draw_none(self):
        self.assertEqual(self.warnings(["1/2", "1/3", "2", "0.25"]), [])
        self.assertEqual(self.warnings(["x + 1", "1 + x", "x", "1"]), [])
        self.assertEqual(self.warnings(["5 mW", "5 MW", "500 W", "5 kW"], right=1), [])
        # Two wrong options may be equal to each other: neither is marked right.
        self.assertEqual(self.warnings(["3", "1/2", "0.5", "4"]), [])

    def test_three_options_with_one_text_are_named_once_each(self):
        twins = mc(options=[{"text": "7", "isCorrect": True}, {"text": "8"}, {"text": "7"}, {"text": " 7 "}])
        message = self.problems([twins, free("b"), free("c")])
        self.assertIn("- q1: options a, c and d have the same text: only one of them can be the right "
                      "answer, so make every option different", message)
        self.assertNotIn("equals the correct option", message)


class FormQuestionWarningTests(Base):
    """A fill-in is compared by value, so one whose prompt tells the learner what form to
    give the answer in is flagged; one that asks for a single number or part is not."""

    def test_a_fill_in_that_asks_for_a_form_warns(self):
        for prompt in ("Simplify sqrt(50) to simplest radical form.", "Write 6/16 in lowest terms.",
                       "Write 45000 in scientific notation.", "Simplify 6/8.",
                       "Rationalize the denominator of 1/sqrt(2).", "Reduce $12/16$.", "Reduce 12/16.",
                       "Reduce $\\frac{12}{16}$.", "Reduce the fraction 12/16.", "Write 12/16 as a reduced fraction.",
                       "Give sqrt(50) in simplest radical form.", "Write 12/16 as a simplified fraction.",
                       "Write $2^3 \\cdot 2^4$ as a single power of 2.", "Write 81 as a power of 3."):
            found = quizschema.validate([fib(prompt=prompt), free("b"), free("c")], "retry")[1]
            self.assertEqual(len(found), 1, prompt)
            self.assertIn("if this blank asks for the expression itself, an equal but unsimplified answer is "
                          "accepted too; use multiple_choice or free_response to test the form", found[0])
            self.assertTrue(found[0].startswith("q1: the prompt says \""))
        found = quizschema.validate([fib(prompt="Expand (x + 3)(x - 2).", blanks=["x^2 + x - 6"],
                                         common_wrong=None), free("b"), free("c")], "retry")[1]
        self.assertEqual(len(found), 2)
        self.assertIn('the prompt says "Expand"', found[1])

    def test_a_prompt_that_asks_for_one_number_or_part_does_not_warn(self):
        for prompt in ("A simplified income tax takes 20% of income over 10000. What is the tax on 25000?",
                       "Expand (2x - 3)(x + 4). Give the coefficient of x as a single number.",
                       "Write z = (3 + i)(2 - i) in the form a + bi and give the real part.",
                       "Expand (x+1)^2 and give the constant term.", "Find the reduced mass of the pair in kg.",
                       "By how much does friction reduce the speed, in m/s?", "Which is the simplest prime?",
                       "A store will reduce $40 by 15%. What is the new price?", "Find the power, in watts."):
            found = quizschema.validate([fib(prompt=prompt), free("b"), free("c")], "retry")[1]
            self.assertEqual(found, [], prompt)

    def test_the_same_words_in_other_question_types_and_ordinary_prompts_do_not(self):
        self.assertEqual(quizschema.validate([mc(prompt="Simplify sqrt(50)."), free("Simplify it."),
                                              fib(prompt="Solve 2x = 8. x = ____")], "retry")[1], [])


class RedactTests(Base):
    KEY_MATERIAL = ["isCorrect", "is_correct", "blanks", "rubric", "explanation",
                    "misconception", "common_wrong", "difficulty", "is_transfer",
                    "isTransfer", "concept_id", "answer"]

    def test_redact_shape(self):
        questions, _ = quizschema.validate([mc(), fib(), free("Why?")], "retry")
        self.assertEqual(quizschema.redact(questions), [
            {"id": "q1", "type": "multiple_choice", "prompt": "Pick one.",
             "options": [{"id": "a", "text": "3"}, {"id": "b", "text": "4"},
                         {"id": "c", "text": "5"}, {"id": "d", "text": "8"}]},
            {"id": "q2", "type": "fill_in_blank", "prompt": "x = ____"},
            {"id": "q3", "type": "free_response", "prompt": "Why?"},
        ])

    def test_redact_leaks_nothing_from_the_key(self):
        raw = [
            mc(prompt="Pick one.", explanation="SECRET_EXPLANATION"),
            fib(blanks=["31337"], explanation="SECRET_EXPLANATION",
                common_wrong=[{"answer": "90210", "misconception": "SECRET_LABEL"}]),
            free("Why?", rubric="SECRET_RUBRIC", explanation="SECRET_EXPLANATION",
                 is_transfer=True),
            mc(prompt="Another.", options=[
                {"text": "w", "isCorrect": True},
                {"text": "v", "misconception": "SECRET_LABEL"},
                {"text": "u"}, {"text": "t"}]),
            fib(prompt="y = ____", blanks=["31337"]),
            free("How?", rubric="SECRET_RUBRIC"),
        ]
        for question, concept_id in zip(raw, PlacementTests.PROBES):
            question["concept_id"] = concept_id
        questions, _ = quizschema.validate(raw, "placement", PlacementTests.PROBES)
        canonical = json.dumps(questions)
        safe = json.dumps(quizschema.redact(questions))
        for word in self.KEY_MATERIAL + ["SECRET", "31337", "90210", "true", "false",
                                         "off_by_one", "alg_010"]:
            self.assertNotIn(word, safe, word)
        # The canonical form does hold all of it, so the check above is not vacuous.
        for word in ["isCorrect", "blanks", "rubric", "explanation", "misconception",
                     "common_wrong", "SECRET_RUBRIC", "31337", "alg_010"]:
            self.assertIn(word, canonical, word)

    def test_redact_allows_only_known_keys(self):
        questions, _ = quizschema.validate(quiz(10, transfer=2), "standard")
        for item in quizschema.redact(questions):
            self.assertLessEqual(set(item), {"id", "type", "prompt", "options", "figure"})
            for option in item.get("options", []):
                self.assertEqual(set(option), {"id", "text"})

    def test_redact_does_not_change_the_canonical_questions(self):
        questions, _ = quizschema.validate(quiz(4), "retry")
        before = copy.deepcopy(questions)
        safe = quizschema.redact(questions)
        safe[0]["options"][0]["text"] = "changed"
        self.assertEqual(questions, before)


class ContentHashTests(Base):
    def test_order_independent(self):
        questions, _ = quizschema.validate(quiz(10, transfer=2), "standard")
        digest = quizschema.content_hash(questions)
        self.assertRegex(digest, "^[0-9a-f]{64}$")
        self.assertEqual(quizschema.content_hash(list(reversed(questions))), digest)
        self.assertEqual(quizschema.content_hash(questions[3:] + questions[:3]), digest)

    def test_same_before_and_after_validation_and_redaction(self):
        raw = quiz(10, transfer=2)
        questions, _ = quizschema.validate(raw, "standard")
        self.assertEqual(quizschema.content_hash(raw), quizschema.content_hash(questions))
        self.assertEqual(quizschema.content_hash(quizschema.redact(questions)),
                         quizschema.content_hash(questions))

    def test_ignores_case_and_spacing_only(self):
        a = [free("What is  2 + 2?"), free("Define a limit.")]
        b = [free("define a limit."), free(" what is 2 + 2?\n")]
        self.assertEqual(quizschema.content_hash(a), quizschema.content_hash(b))

    def test_different_prompts_differ(self):
        a = [free("What is 2 + 2?"), free("Define a limit.")]
        self.assertNotEqual(quizschema.content_hash(a),
                            quizschema.content_hash([free("What is 2 + 3?"), free("Define a limit.")]))
        self.assertNotEqual(quizschema.content_hash(a), quizschema.content_hash(a[:1]))
        # Two prompts are not confused with one prompt containing both.
        self.assertNotEqual(quizschema.content_hash([free("a"), free("b")]),
                            quizschema.content_hash([free("a b")]))
        self.assertNotEqual(quizschema.content_hash([free("a"), free("a")]),
                            quizschema.content_hash([free("a")]))

    def test_answers_do_not_affect_the_hash(self):
        self.assertEqual(quizschema.content_hash([fib(blanks=["4"])]),
                         quizschema.content_hash([fib(blanks=["5"])]))



# --- part 2: tolerance, figures, checks, sheets ---------------------------------------

LINE = {"title": "A line", "funcs": [{"expr": "2*x + 1", "label": "f"}], "domain": [-3, 3]}


class ToleranceSchemaTests(Base):
    def one(self, question, kind="retry", phase_of=None):
        questions, warnings = quizschema.validate([question, free("b"), free("c")], kind,
                                                  phase_of=phase_of)
        return questions[0], warnings

    def test_a_tolerance_is_kept_on_a_numeric_fill_in(self):
        question, warnings = self.one(fib(blanks=["9.81"], tolerance=0.01, common_wrong=None))
        self.assertEqual(question["tolerance"], 0.01)
        self.assertEqual(warnings, [])
        question, _ = self.one(fib(blanks=["9.81"], tolerance=constants.TOLERANCE_MAX))
        self.assertEqual(question["tolerance"], constants.TOLERANCE_MAX)

    def test_a_tolerance_out_of_range_is_an_error(self):
        for bad in (0, -0.01, constants.TOLERANCE_MAX * 2, True, "0.01", float("nan")):
            message = self.problems([fib(blanks=["9.81"], tolerance=bad), free("b"), free("c")])
            self.assertIn('q1: "tolerance" must be a relative tolerance above 0 and at most', message)

    def test_a_tolerance_where_it_cannot_apply_is_noted(self):
        _, warnings = self.one(fib(blanks=["north"], tolerance=0.01, common_wrong=None))
        self.assertIn("no accepted answer here is a number", " ".join(warnings))
        question, warnings = self.one(mc(tolerance=0.01))
        self.assertNotIn("tolerance", question)
        self.assertIn('"tolerance" only applies to fill_in_blank questions', " ".join(warnings))

    def test_a_common_wrong_answer_within_the_tolerance_is_dropped(self):
        question, warnings = self.one(fib(blanks=["9.81"], tolerance=0.01, common_wrong=[
            {"answer": "9.8", "misconception": "rounded"}, {"answer": "-9.81", "misconception": "sign"}]))
        self.assertEqual(question["common_wrong"], [{"answer": "-9.81", "misconception": "sign"}])
        self.assertIn("within the tolerance", " ".join(warnings))

    def test_measured_quantities_in_physics_subjects_are_warned_about(self):
        physics = lambda concept_id: 3     # noqa: E731
        algebra = lambda concept_id: 1     # noqa: E731
        _, warnings = self.one(fib(blanks=["9.81"], common_wrong=None), phase_of=physics)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0], 'q1: blank "9.81" has no "tolerance": if this is a measured quantity, an '
                                      'answer rounded differently will be marked wrong: add "tolerance": 0.01; '
                                      "ignore this for an exact value such as a unit conversion or a count")
        self.assertEqual(self.one(fib(blanks=["9.81"], common_wrong=None), phase_of=algebra)[1], [])
        self.assertEqual(self.one(fib(blanks=["9.81"], tolerance=0.01, common_wrong=None),
                                  phase_of=physics)[1], [])
        self.assertEqual(self.one(fib(blanks=["north"], common_wrong=None), phase_of=physics)[1], [])
        # C054: a key of exactly 0 is left out; a relative tolerance would do nothing for it.
        self.assertEqual(self.one(fib(blanks=["0"], common_wrong=None), phase_of=physics)[1], [])
        # Phase 4 too; on a sheet each question's own concept decides.
        seen = []
        raw = [dict(fib(blanks=["1.5"], common_wrong=None), concept_id="astro_001"),
               dict(fib(prompt="y = ____", blanks=["2.5"], common_wrong=None), concept_id="alg_001")]
        raw += [dict(right_at(mc(prompt="m%d" % i), i), concept_id=cid)      # C398: the right option moves
                for i, cid in enumerate(["astro_001", "alg_001"] * 2)]

        def phase_of(concept_id):
            seen.append(concept_id)
            return 4 if concept_id.startswith("astro") else 1
        _, warnings = quizschema.validate(raw, "mixed", ["astro_001", "alg_001"], phase_of)
        self.assertEqual([w[:3] for w in warnings], ["q1:"])
        self.assertIn("astro_001", seen)


    def test_an_exact_conversion_is_not_warned_about(self):
        physics = lambda concept_id: 3     # noqa: E731
        question = fib(prompt="Convert 2.5 km to meters, giving the exact value. ____", blanks=["2500"],
                       common_wrong=None)
        self.assertEqual(self.one(question, phase_of=physics)[1], [])


class PrecisionWarningTests(Base):
    """A tolerance wider than the precision the prompt asks for accepts wrong answers."""

    one = ToleranceSchemaTests.one

    def test_a_tolerance_wider_than_one_decimal_place_warns_with_real_numbers(self):
        prompt = "Give the answer to one decimal place. ____"
        _, warnings = self.one(fib(prompt=prompt, blanks=["13.2"], tolerance=0.01, common_wrong=None))
        self.assertEqual(warnings, ["q1: the tolerance accepts answers that are wrong at the precision the prompt "
                                    "asks for (13.1 would pass for 13.2); drop it or keep it under 0.0038"])
        _, warnings = self.one(fib(prompt=prompt, blanks=["13.2"], tolerance=0.003, common_wrong=None))
        self.assertEqual(warnings, [])

    def test_significant_figures_written_as_a_word_are_read(self):
        prompt = "Give the answer to two significant figures. ____"
        _, warnings = self.one(fib(prompt=prompt, blanks=["0.047"], tolerance=0.05, common_wrong=None))
        self.assertEqual(len(warnings), 1)
        self.assertIn("(0.046 would pass for 0.047)", warnings[0])

    def test_physics_answers_keep_their_usual_tolerance(self):
        physics = lambda concept_id: 3     # noqa: E731
        prompt = "Give the answer to 3 significant figures. ____"
        _, warnings = self.one(fib(prompt=prompt, blanks=["13.2"], tolerance=0.01, common_wrong=None),
                               phase_of=physics)
        self.assertEqual(warnings, [])

    def test_the_other_common_ways_to_name_a_precision_are_read(self):
        for asked, key, tolerance, passes in (
                ("to the nearest tenth", "13.2", 0.01, "13.1 would pass for 13.2"),
                ("to the nearest hundredth", "2.65", 0.01, "2.64 would pass for 2.65"),
                ("to the nearest cent", "14.99", 0.01, "14.98 would pass for 14.99"),
                ("to the nearest whole number", "120", 0.01, "119 would pass for 120"),
                ("to 3 sig figs", "2.65", 0.01, "2.64 would pass for 2.65"),
                ("to 3 sig. figs.", "2.65", 0.01, "2.64 would pass for 2.65"),
                ("to three significant digits", "2.65", 0.01, "2.64 would pass for 2.65")):
            with self.subTest(asked=asked):
                _, warnings = self.one(fib(prompt="Give the length %s. ____" % asked, blanks=[key],
                                           tolerance=tolerance, common_wrong=None))
                self.assertEqual(len(warnings), 1)
                self.assertIn(passes, warnings[0])
        # Coarser or finer than these, and no rounding at all: not read, so never read as something else.
        for prompt in ("Round 13.2 to the nearest ten. ____", "Give it to the nearest hundred. ____",
                       "Give it to the nearest ten thousandth. ____", "Which tenth is it nearest to? ____",
                       "How far is the nearest star, in light-years? ____"):
            with self.subTest(prompt=prompt):
                _, warnings = self.one(fib(prompt=prompt, blanks=["13.2"], tolerance=0.01, common_wrong=None))
                self.assertEqual(warnings, [])

    def test_a_prompt_that_names_no_precision_is_left_alone(self):
        _, warnings = self.one(fib(prompt="g = ____", blanks=["9.81"], tolerance=0.05, common_wrong=None))
        self.assertEqual(warnings, [])


class RoundedKeyWarningTests(Base):
    """C328: a prompt that names a rounding, an exact key and no tolerance marks the rounded
    answer the prompt asked for wrong."""

    one = ToleranceSchemaTests.one

    def warned(self, prompt, blanks, **more):
        return self.one(fib(prompt=prompt, blanks=blanks, common_wrong=None, **more))[1]

    def test_an_exact_key_under_a_prompt_that_names_a_rounding_warns(self):
        self.assertEqual(self.warned("Give sqrt(2) to 3 decimal places. ____", ["sqrt(2)"]), [
            'q1: the prompt asks for 3 decimal places, but 1.414 would be marked wrong for "sqrt(2)": '
            'add "1.414" to blanks'])
        self.assertIn('but 0.33 would be marked wrong for "1/3"',
                      self.warned("What is one third, to two decimal places?", ["1/3"])[0])
        self.assertIn('asks for 3 significant figures, but 9.87 would be marked wrong for "pi^2"',
                      self.warned("Give pi^2 to 3 significant figures.", ["pi^2"])[0])
        self.assertIn("but 1400 would be marked wrong",
                      self.warned("Give 1000*sqrt(2) to 2 significant figures.", ["1000*sqrt(2)"])[0])
        # A half is rounded up, as a learner rounds it.
        self.assertIn("but 2.68 would be marked wrong",
                      self.warned("Give 2.675 to 2 decimal places.", ["2.675"])[0])

    def test_a_key_left_unrounded_under_the_nearest_tenth_warns(self):
        self.assertEqual(self.warned("Give sqrt(79) to the nearest tenth. ____", ["sqrt(79)"]), [
            'q1: the prompt asks for the nearest tenth, but 8.9 would be marked wrong for "sqrt(79)": '
            'add "8.9" to blanks'])
        self.assertIn("but 9 would be marked wrong",
                      self.warned("Give sqrt(79) to the nearest whole number. ____", ["sqrt(79)"])[0])
        self.assertEqual(self.warned("Give sqrt(79) to the nearest tenth. ____", ["8.9"]), [])

    def test_the_exact_value_of_the_key_is_what_is_rounded(self):
        # C445: the float of each of these keys has lost the digits the prompt asks for (it is
        # 4.0 for the first), and the advice was to accept that wrong number.
        for prompt, key, advised in (
                ("Give it to 2 decimal places.", "(10^16 + 22/7) - 10^16", "3.14"),
                ("Give it to 2 decimal places.", "(10^16 + 2.125) - 10^16", "2.13"),
                ("Give it to 1 decimal place.", "(10^16 + 2.75) - 10^16", "2.8")):
            with self.subTest(prompt=prompt, key=key):
                self.assertEqual([w for w in self.warned(prompt, [key]) if "would be marked wrong" in w], [
                    'q1: the prompt asks for %s, but %s would be marked wrong for "%s": add "%s" to blanks'
                    % (" ".join(prompt.split()[-3:]).rstrip("."), advised, key, advised)])
        # The right number written out is accepted as it is, so there is nothing to add.
        self.assertEqual(self.warned("Give it to 18 significant figures.", ["123456789012345678"]), [])

    def test_no_warning_when_the_rounded_answer_is_accepted(self):
        for prompt, blanks in (("Give sqrt(2) to 3 decimal places. ____", ["sqrt(2)", "1.414"]),
                               ("Give 1/4 to two decimal places.", ["1/4"]),
                               ("Give 12.5 to 3 significant figures.", ["12.5"]),
                               ("Give sqrt(2). ____", ["sqrt(2)"]),
                               ("Is it the same to 3 decimal places?", ["yes"])):
            self.assertEqual(self.warned(prompt, blanks), [], prompt)
        # With a tolerance the checker already accepts the rounded answer.
        self.assertEqual(self.warned("Give sqrt(2) to 3 decimal places. ____", ["sqrt(2)"], tolerance=0.0003), [])

    def test_a_key_of_thirty_digits_is_checked_and_does_not_stop_the_quiz(self):
        # The mass of the Sun in kg: the rounded answer has more digits than a Decimal context holds.
        prompt = "Give the mass of the Sun in kg to 3 significant figures."
        self.assertEqual(self.warned(prompt, ["1.99*10^30"]), [])
        self.assertEqual(self.warned(prompt, ["1.989*10^30"]), [
            'q1: the prompt asks for 3 significant figures, but 1990000000000000000000000000000 would be '
            'marked wrong for "1.989*10^30": add "1990000000000000000000000000000" to blanks'])
        self.assertEqual(self.warned("Give N to 3 significant figures.", ["1" + "0" * 39]), [])

    def test_a_physics_blank_already_warned_for_its_tolerance_is_not_warned_twice(self):
        physics = lambda concept_id: 3     # noqa: E731
        _, warnings = self.one(fib(prompt="Give g/7 to 3 decimal places.", blanks=["9.81/7"], common_wrong=None),
                               phase_of=physics)
        self.assertEqual(len(warnings), 1)
        self.assertIn('has no "tolerance"', warnings[0])


class LooseFingerprintTests(unittest.TestCase):
    """What stays the same when a question is copied under new wording: the numbers in the
    prompt, the options, the keyed answer and the figure."""

    def prints(self, *questions):
        return quizschema.loose_fingerprints(list(questions))

    def test_a_reworded_question_matches_and_a_new_one_does_not(self):
        first = fib(prompt="A car travels 120 km in 2 hours. What is its average speed in km/h? ____",
                    blanks=["60"])
        reworded = fib(prompt="Find the mean speed, in km/h, of a car covering 120 km in 2 hours. ____",
                       blanks=["60"])
        new_numbers = fib(prompt="A car travels 150 km in 3 hours. What is its average speed in km/h? ____",
                          blanks=["50"])
        a, b, c = self.prints(first, reworded, new_numbers)
        self.assertIsNotNone(a)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        strict = quizschema.question_fingerprints([first, reworded])
        self.assertNotEqual(strict[0], strict[1], "the word-for-word fingerprint tells them apart")

    def test_a_number_is_read_the_same_however_it_is_written(self):
        a, b = self.prints(fib(prompt="A town of 1,000 people grows by 50.5 people. ____", blanks=["1050.5"]),
                           fib(prompt="Add 50.50 people to a town of 1000. ____", blanks=["1050.5"]))
        self.assertEqual(a, b)

    def test_the_same_options_under_new_numbers_are_a_new_question(self):
        a, b, c = self.prints(mc(prompt="What is 2 + 2?"), mc(prompt="Add 2 and 2."), mc(prompt="What is 1 + 3?"))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_a_new_figure_is_a_new_question(self):
        other = dict(LINE, funcs=[{"expr": "3*x - 1", "label": "f"}])
        a, b = self.prints(fib(prompt="Read f(1) and f(2) from the graph. ____", chart=LINE),
                           fib(prompt="Read f(1) and f(2) from the graph. ____", chart=other))
        self.assertNotEqual(a, b)

    def test_too_little_to_tell_a_copy_from_a_new_question(self):
        self.assertEqual(self.prints(
            fib(prompt="What is 7 squared? ____", blanks=["49"]),
            free("Explain why a limit can exist where a function is undefined."),
            mc(prompt="Which law says that force equals mass times acceleration?", options=[
                {"text": "Newton's second law", "isCorrect": True}, {"text": "Newton's first law"},
                {"text": "Hooke's law"}, {"text": "Ohm's law"}]),
            mc(prompt="Is the statement always true?", options=[{"text": "yes", "isCorrect": True},
                                                                 {"text": "no"}])),
            [None, None, None, None])

    def test_options_with_numbers_are_enough_under_a_prompt_with_none(self):
        found = self.prints(mc(prompt="Pick the even prime."))
        self.assertIsNotNone(found[0])


class LoweringMarksTests(unittest.TestCase):
    """Marks that change what an answer counts for: a right answer left out as a repeat, or
    a question counted as an ordinary one rather than one in a new setting."""

    TRANSFER = {"id": "q9", "is_transfer": True}
    ORDINARY = {"id": "q2", "is_transfer": False}

    def refused(self, *args):
        with self.assertRaises(EttaError) as caught:
            grading.lowering_marks(*args)
        self.assertEqual(caught.exception.code, "E_BAD_JUDGMENT")
        return caught.exception.message

    def test_taken_on_a_right_answer(self):
        self.assertEqual(grading.lowering_marks(self.ORDINARY, "correct", {"set_aside": "repeat"}),
                         {"set_aside": "repeat"})
        self.assertEqual(grading.lowering_marks(self.TRANSFER, "correct", {"not_transfer": True}),
                         {"not_transfer": True})
        self.assertEqual(grading.lowering_marks(self.TRANSFER, "correct",
                                                {"set_aside": "repeat", "not_transfer": True}),
                         {"set_aside": "repeat", "not_transfer": True})

    def test_nothing_to_lower_leaves_nothing(self):
        self.assertEqual(grading.lowering_marks(self.ORDINARY, "correct", {"not_transfer": True}), {})
        self.assertEqual(grading.lowering_marks(self.TRANSFER, "correct", {"not_transfer": False}), {})
        self.assertEqual(grading.lowering_marks(self.TRANSFER, "correct", None), {})

    def test_refused_on_a_wrong_or_blank_answer(self):
        # C042: this test also held that "not_transfer" is refused on a wrong or blank
        # answer. It is taken there now (the next test); only "set_aside" is refused.
        message = self.refused(self.ORDINARY, "incorrect", {"set_aside": "repeat"})
        self.assertIn("q2 was not answered right", message)
        self.assertNotIn("counts for nothing", message)
        self.refused(self.TRANSFER, "blank", {"set_aside": "repeat"})

    def test_not_transfer_is_taken_on_a_wrong_or_blank_answer(self):
        # C042: a missed question in a new setting counts for more than an ordinary miss,
        # so a question wrongly flagged as one is corrected whatever the answer was.
        for verdict in ("incorrect", "blank"):
            self.assertEqual(grading.lowering_marks(self.TRANSFER, verdict, {"not_transfer": True}),
                             {"not_transfer": True})
            self.assertEqual(grading.lowering_marks(self.ORDINARY, verdict, {"not_transfer": True}), {})

    def test_a_question_whose_key_was_wrong_is_a_second_reason_to_set_aside(self):
        # C037: the owner's decision. A right answer that matched a wrong key is left out,
        # counting neither way; the reason has a name of its own, because "key_error" already
        # means the key was wrong and the learner was right.
        self.assertEqual(grading.SET_ASIDE["invalid"], "left out: the answer key was wrong")
        self.assertEqual(list(grading.SET_ASIDE), ["repeat", "invalid"])
        self.assertEqual(grading.lowering_marks(self.ORDINARY, "correct", {"set_aside": "invalid"}),
                         {"set_aside": "invalid"})
        self.assertEqual(grading.lowering_marks(self.TRANSFER, "correct", {"set_aside": "invalid"}),
                         {"set_aside": "invalid"})
        # Nobody can answer a faulty question right, so it is left out whatever the answer was.
        for verdict in ("incorrect", "blank"):
            self.assertEqual(grading.lowering_marks(self.ORDINARY, verdict, {"set_aside": "invalid"}),
                             {"set_aside": "invalid"})

    def test_the_two_names_for_a_wrong_key_are_not_mixed_up(self):
        # C037: "key_error" raises an answer and is no reason to set one aside.
        with self.assertRaises(EttaError) as caught:
            grading.lowering_marks(self.ORDINARY, "correct", {"set_aside": "key_error"})
        # C443: this once required the value as Python writes it ('key_error').
        self.assertEqual(caught.exception.message,
                         'q2: "set_aside" takes only "repeat" or "invalid", not "key_error".')
        self.assertIn('"set_aside": "invalid"', caught.exception.fix)

    def test_refused_when_written_wrongly(self):
        self.assertIn('"set_aside" takes only "repeat"',
                      self.refused(self.ORDINARY, "correct", {"set_aside": "too easy"}))
        self.assertIn('"not_transfer" must be true', self.refused(self.TRANSFER, "correct", {"not_transfer": "yes"}))

    def test_a_set_aside_that_is_not_a_word_is_refused_too(self):
        # C405: a list or an object here was looked up before its kind was checked, and the
        # command stopped as an internal error.
        for odd in (["repeat"], {"repeat": True}, 1, True):
            self.assertIn('"set_aside" takes only "repeat"', self.refused(self.ORDINARY, "correct", {"set_aside": odd}))
        # C443: and it is named as the JSON that was sent, not as Python writes it.
        for odd, named in ((["repeat"], '["repeat"]'), ({"repeat": True}, '{"repeat": true}'), (1, "1"),
                           (True, "true")):
            self.assertEqual(self.refused(self.ORDINARY, "correct", {"set_aside": odd}),
                             'q2: "set_aside" takes only "repeat" or "invalid", not %s.' % named)

    def test_a_judgment_carries_the_marks_only_when_they_are_set(self):
        question = dict(fib(), id="q1", is_transfer=True)
        objective = grading.grade_objective(question, "4")
        plain = grading.apply_judgment(question, objective, {})
        self.assertNotIn("set_aside", plain)
        self.assertNotIn("not_transfer", plain)
        marked = grading.apply_judgment(question, objective, {"not_transfer": True})
        self.assertIs(marked["not_transfer"], True)
        wrong = grading.grade_objective(question, "5")
        with self.assertRaises(EttaError):
            grading.apply_judgment(question, wrong, {"set_aside": "repeat"})


class TaggedTestOutTests(Base):
    """A test-out on a subject's capstone may name the concept each question tests."""

    def test_a_tag_is_kept_when_the_test_out_covers_it_and_refused_when_not(self):
        raw = quiz(8, transfer=2)
        raw[0]["concept_id"] = "alg_002"
        questions, _ = quizschema.validate(raw, "testout", tagged={"alg_001", "alg_002"})
        self.assertEqual(questions[0]["concept_id"], "alg_002")
        self.assertNotIn("concept_id", questions[1])
        self.assertNotIn("concept_id", quizschema.redact(questions)[0])
        raw[1]["concept_id"] = "geo_001"
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(raw, "testout", tagged={"alg_001", "alg_002"})
        self.assertIn("q2: concept_id geo_001 is not a concept this test-out covers (a concept of its subject, "
                      "or one a pass would place)", caught.exception.message)


class FigureSchemaTests(Base):
    def test_a_chart_is_validated_and_kept_as_written(self):
        raw = [mc(prompt="What is the slope of the line shown?", chart=LINE), free("b"), free("c")]
        questions, warnings = quizschema.validate(raw, "retry")
        self.assertEqual(questions[0]["chart"], LINE)
        self.assertIsNot(questions[0]["chart"], LINE, "a copy")
        self.assertEqual(warnings, [])

    def test_a_chart_that_cannot_be_drawn_exactly_is_an_error(self):
        broken = {"funcs": [{"expr": "2*x"}, {"expr": "sin(((x"}]}
        message = self.problems([mc(chart=broken), free("b"), free("c")])
        self.assertIn("q1: chart: function 2 dropped", message)
        message = self.problems([mc(chart={"funcs": []}), free("b"), free("c")])
        self.assertIn("q1: chart:", message)
        message = self.problems([mc(chart="not json"), free("b"), free("c")])
        self.assertIn("q1: chart:", message)

    def test_chart_warnings_are_passed_on(self):
        spec = dict(LINE, title="$y = 2x + 1$")
        _, warnings = quizschema.validate([mc(chart=spec), free("b"), free("c")], "retry")
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith("q1: chart: labels are drawn as plain text"))

    def test_a_figure_that_does_not_show_what_it_asks_for_is_an_error(self):
        """C123: nobody looks at the picture before the learner, so the validator draws it."""
        bars = ["%s energy at %s" % (kind, where) for kind in ("Kinetic", "Potential")
                for where in ("release", "the top", "the bottom")]
        for spec, reason in (
                ({"funcs": [{"expr": "x+100"}], "domain": [0, 1], "range": [0, 1]}, "function 1 does not show"),
                ({"funcs": [{"expr": "sqrt(x-20)"}]}, "function 1 does not show"),
                ({"kind": "line", "data": [{"points": [[1, 2]]}]}, "series 1 has a single point"),
                ({"kind": "bar", "categories": bars, "data": [{"points": [[i, i] for i in range(6)]}]},
                 "3 different bar names are all drawn as"),
                ({"kind": "bar", "data": [{"points": [[i, i] for i in range(60)]}]}, "bar names are not drawn")):
            with self.subTest(spec=spec):
                message = self.problems([mc(chart=spec), free("b"), free("c")])
                self.assertIn("q1: chart: ", message)
                self.assertIn(reason, message)

    def test_a_figure_drawn_but_not_as_written_is_a_warning(self):
        """C334, C123, C121: a wave too fast to draw, a cut title, more rows than the table lists."""
        months = ("January February March April May June July August September October November December").split()
        for spec, reason in (
                ({"funcs": [{"expr": "sin(2*pi*440*x)"}], "domain": [0, 1]}, "function 1 changes too fast"),
                (dict(LINE, title="A line " * 40), "a title or label is too long to fit"),
                ({"kind": "bar", "categories": months, "data": [{"points": [[i, i] for i in range(12)]}]},
                 "6 of the bar names are cut short"),
                ({"kind": "scatter", "data": [{"points": [[i, i % 5] for i in range(41)]}]},
                 "lists 40 of this chart's 41 rows")):
            with self.subTest(spec=spec):
                questions, warnings = quizschema.validate([mc(chart=spec), free("b"), free("c")], "retry")
                self.assertEqual(questions[0]["chart"], spec)
                self.assertEqual(len(warnings), 1)
                self.assertTrue(warnings[0].startswith("q1: chart: "))
                self.assertIn(reason, warnings[0])

    def test_redact_shows_the_figure_and_never_the_spec(self):
        questions, _ = quizschema.validate([mc(chart=LINE), free("b"), free("c")], "retry")
        self.assertNotIn("figure", quizschema.redact(questions)[0])
        self.assertNotIn("chart", quizschema.redact(questions)[0])
        questions[0]["figure"] = {"path": "charts/q-1-q1.svg", "table": "| x | f(x) |", "extra": 1}
        self.assertEqual(quizschema.redact(questions)[0]["figure"],
                         {"path": "charts/q-1-q1.svg", "table": "| x | f(x) |"})
        self.assertNotIn("2*x", json.dumps(quizschema.redact(questions)))

    def test_the_hash_tells_two_figures_apart(self):
        a = [mc(prompt="What is the slope of the line shown?", chart=LINE)]
        b = [mc(prompt="What is the slope of the line shown?",
                chart=dict(LINE, funcs=[{"expr": "3*x + 1", "label": "f"}]))]
        self.assertNotEqual(quizschema.content_hash(a), quizschema.content_hash(b))
        self.assertEqual(quizschema.content_hash(a), quizschema.content_hash(copy.deepcopy(a)))


class CheckKindTests(Base):
    def test_a_check_asks_six_questions_with_at_most_one_transfer(self):
        self.assertEqual(constants.QUIZ_KINDS["check"][1:], (6, 6))
        quizschema.validate(quiz(6, transfer=0), "check")
        quizschema.validate(quiz(6, transfer=constants.CHECK_TRANSFER_MAX), "check")
        message = self.problems(quiz(6, transfer=constants.CHECK_TRANSFER_MAX + 1), "check")
        self.assertIn("a check measures what placement assumed, so it asks at most %d transfer"
                      % constants.CHECK_TRANSFER_MAX, message)


class SheetTests(Base):
    PLAN = ["alg_001", "alg_002", "alg_003"]

    def sheet(self, counts):
        raw = []
        for cid, n in counts:
            raw += [dict(mc(prompt="%s %d" % (cid, i)), concept_id=cid) for i in range(n)]
        return raw

    def test_per_concept_ranges_follow_the_constants(self):
        self.assertEqual(quizschema.per_concept_range("mixed"),
                         (constants.MIXED_QUESTIONS_PER_CONCEPT - 1, constants.MIXED_QUESTIONS_PER_CONCEPT + 1))
        self.assertEqual(quizschema.per_concept_range("milestone"),
                         (max(1, constants.MILESTONE_QUESTIONS_PER_CONCEPT - 1),
                          constants.MILESTONE_QUESTIONS_PER_CONCEPT + 1))

    def test_a_sheet_that_follows_the_plan(self):
        raw = self.sheet([(cid, constants.MIXED_QUESTIONS_PER_CONCEPT) for cid in self.PLAN])
        questions, _ = quizschema.validate(raw, "mixed", self.PLAN)
        self.assertEqual([q["concept_id"] for q in questions][:2], ["alg_001", "alg_001"])
        self.assertNotIn("concept_id", quizschema.redact(questions)[0])

    def test_every_question_names_a_planned_concept(self):
        raw = self.sheet([(cid, 3) for cid in self.PLAN])
        del raw[0]["concept_id"]
        raw[1]["concept_id"] = "alg_099"
        message = self.problems(raw, "mixed", self.PLAN)
        self.assertIn("q1: mixed question missing concept_id", message)
        self.assertIn("q2: concept_id alg_099 is not in the plan (alg_001, alg_002, alg_003)", message)
        self.assertIn("alg_001 has 1 question(s); a mixed sheet asks 2 to 4 about each planned concept",
                      message)

    def test_every_planned_concept_gets_its_share(self):
        fewest, most = quizschema.per_concept_range("mixed")
        message = self.problems(self.sheet([("alg_001", most + 1), ("alg_002", fewest),
                                            ("alg_003", fewest - 1)]), "mixed", self.PLAN)
        self.assertIn("alg_001 has %d question(s)" % (most + 1), message)
        self.assertIn("alg_003 has %d question(s)" % (fewest - 1), message)
        self.assertNotIn("alg_002 has", message)
        plan = ["alg_%03d" % i for i in range(1, 11)]
        raw = self.sheet([(cid, constants.MILESTONE_QUESTIONS_PER_CONCEPT) for cid in plan])
        quizschema.validate(raw, "milestone", plan)
        message = self.problems(raw[:-constants.MILESTONE_QUESTIONS_PER_CONCEPT], "milestone", plan)
        self.assertIn("alg_010 has 0 question(s); a milestone sheet asks", message)

    def test_sheets_need_no_transfer_question(self):
        raw = self.sheet([(cid, 3) for cid in self.PLAN])
        self.assertFalse(any(q["is_transfer"] for q in quizschema.validate(raw, "mixed", self.PLAN)[0]))


if __name__ == "__main__":
    unittest.main()
