"""Tests for quizschema: quiz validation/repair, the learner-safe view, the hash.

QuizSchemaRustTests carries the test cases of the desktop app's
ai/quiz_schema.rs.
"""

import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "etta-tutor", "scripts"))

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


def quiz(n, transfer=1):
    """A valid mixed quiz of n questions, the last `transfer` of them transfer questions."""
    makers = [mc, fib, free]
    questions = [makers[i % 3](prompt="Question %d" % (i + 1)) for i in range(n)]
    for question in questions[n - transfer:]:
        question["is_transfer"] = True
    return questions


class Base(unittest.TestCase):
    def problems(self, raw, kind="retry", expect_concepts=None):
        """The E_BAD_QUIZ message for a quiz that must be rejected."""
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(raw, kind, expect_concepts)
        self.assertEqual(caught.exception.code, "E_BAD_QUIZ")
        self.assertEqual(caught.exception.fix,
                         "Rewrite the quiz file fixing these and call quiz new again")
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
        self.assertFalse(self.one(free(is_transfer="yes"))["is_transfer"])
        # As in the app: is_transfer, when present, is the one that is read.
        self.assertFalse(self.one(free(is_transfer=None, isTransfer=True))["is_transfer"])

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
            self.assertIn("q1: contains an etta-chart block",
                          self.problems([question, free("b"), free("c")]))
        # Mentioning the word, or another fenced block, is fine.
        self.one(free("What does an etta-chart show?\n```python\nprint(1)\n```"))


class WholeQuizRuleTests(Base):
    def test_count_limits_per_kind(self):
        self.assertEqual(sorted(constants.QUIZ_KINDS),
                         ["placement", "retry", "review", "standard", "testout"])
        for kind, (_target, minimum, maximum) in constants.QUIZ_KINDS.items():
            concepts = ["alg_%03d" % i for i in range(1, 30)]

            def build(n):
                questions = quiz(n)
                for question, concept_id in zip(questions, concepts):
                    question["concept_id"] = concept_id
                return questions, concepts[:n]

            for n in (minimum, maximum):
                raw, expect = build(n)
                questions, _ = quizschema.validate(raw, kind, expect if kind == "placement" else None)
                self.assertEqual(len(questions), n, kind)
                self.assertEqual([q["id"] for q in questions], ["q%d" % i for i in range(1, n + 1)])
            for n in (minimum - 1, maximum + 1):
                raw, expect = build(n)
                message = self.problems(raw, kind, expect if kind == "placement" else None)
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
        raw = [mc(prompt="Question %d" % i) for i in range(8)]
        raw[0]["is_transfer"] = True
        self.assertEqual(self.warnings(raw, "standard"),
                         ["every question is multiple_choice; mix at least two question types"])
        # Only the standard quiz is linted for this.
        self.assertEqual(self.warnings(raw[:5], "review"), [])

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

    def test_readable_blanks_do_not_warn(self):
        blanks = ["1/2", "-4", "sqrt(2)/2", "2*pi", "x = 4", "$3.50", "1,000", "2^3"]
        question = fib(blanks=blanks, common_wrong=None)
        self.assertEqual(self.warnings([question, free("b"), free("c")]), [])

    def test_ambiguous_options(self):
        same_text = mc(options=[{"text": "x", "isCorrect": True}, {"text": "X"},
                                {"text": "y"}, {"text": "z"}])
        self.assertEqual(self.warnings([same_text, free("b"), free("c")]),
                         ["q1: two options have the same text"])
        text_is_an_id = mc(options=[{"id": "a", "text": "b", "isCorrect": True},
                                    {"id": "b", "text": "m"}, {"id": "c", "text": "x"},
                                    {"id": "d", "text": "y"}])
        found = self.warnings([text_is_an_id, free("b"), free("c")])
        self.assertEqual(len(found), 1)
        self.assertIn('option text "b" is also another option\'s id', found[0])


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
            self.assertLessEqual(set(item), {"id", "type", "prompt", "options"})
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


if __name__ == "__main__":
    unittest.main()
