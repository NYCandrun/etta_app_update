"""ettalib/typed.py: the declared dictionaries of a quiz are what the engine writes.

typed.py is annotations only, so nothing in the engine fails when it is wrong. These tests
are what holds it: to the field lists test_quizflow_record.py pins, and to real values, by
taking quizzes of every kind and holding each file and event to its class. The end-to-end
journeys (test_e2e_journey.py, test_e2e_scenarios.py) hold every quiz file they leave to the
same classes.
"""

import ast
import os
import typing
import unittest

from test_quizflow_record import (
    EVERY_RECORD, LOG_FIELDS, ON_A_SHEET, PAYLOAD_FIELDS, RECORD_FIELDS, RESULT_FIELDS)
from test_quizflow_support import (
    CUR, START, QuizCase, answers_for, choice_quiz, completed_row, day, fib, free, judgments_for, later, mc,
    sheet, standard_quiz)
from test_typed_support import PAYLOADS, always, is_typed_dict, problems, quiz_problems
from _paths import SCRIPTS_DIR
from ettalib import grading, placement, quizflow, quizlog, quizschema, store, typed

# The fields a class declares that the lists of test_quizflow_record.py do not pin for a quiz
# just recorded, each with what writes it. A field typed.py declares must be pinned there or
# listed here, so a field cannot be declared that nothing writes.
ONLY_SOMETIMES = {
    "QuizRecord": {
        "amended": "a correction (quizflow._amend_results); pinned in test_a_correction_and_a_relabel",
        "relabeled": "a relabel (quizflow._relabel); pinned in the same test",
        "subject_credit": "a passed test-out on a subject's capstone (quizflow._credit)",
        "left_for_later": "the same pass, when part of the subject waits for a later one",
        "tagged": "a capstone test-out whose question names another concept (quizflow._keep_tagged_mistakes)",
    },
    "Result": {
        "set_aside": "a right answer the tutor left out of the count (grading.lowering_marks)",
        "not_transfer": "a right answer counted as an ordinary question (grading.lowering_marks)",
    },
}


def fields(kind):
    return set(typing.get_type_hints(kind))


class TheModuleItself(unittest.TestCase):

    def test_it_imports_nothing_but_typing(self):
        with open(os.path.join(SCRIPTS_DIR, "ettalib", "typed.py"), encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), feature_version=(3, 8))
        imported = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
        self.assertEqual([(node.module, node.level) for node in imported if isinstance(node, ast.ImportFrom)],
                         [("typing", 0)])
        self.assertEqual([node for node in imported if isinstance(node, ast.Import)], [])

    def test_every_class_reads_on_this_python(self):
        # On Python 3.8 typing.TypedDict is itself such a class, so only the module's own count.
        classes = [value for value in vars(typed).values()
                   if is_typed_dict(value) and value.__module__ == typed.__name__]
        self.assertGreater(len(classes), 20)
        for kind in classes:
            with self.subTest(kind=kind.__name__):
                self.assertTrue(typing.get_type_hints(kind) or kind.__name__ == "QuizSubmitPayload")
                self.assertEqual(problems({}, kind) if not (always(kind) or ()) else [], [])

    def test_every_class_says_what_it_is(self):
        # A class a reader meets by name has a line of its own; the "Always" halves and the
        # small pieces named only inside another class are explained there.
        for name in ("Question", "PublicQuestion", "PendingQuiz", "Judgment", "Change", "KeyedResult", "Graded",
                     "Result", "Score", "LogEntry", "QuizRecord", "QuizNewPayload", "QuizSubmitPayload",
                     "GradedPayload", "RelabelPayload"):
            with self.subTest(name=name):
                self.assertTrue((getattr(typed, name).__doc__ or "").strip())


class TheCheckTheTestsUse(unittest.TestCase):
    """`problems` is the check every other test here rests on, so it is shown to find each
    kind of fault."""

    GOOD = {"correct": 3, "total": 4, "percent": 75}

    def test_a_value_that_fits(self):
        self.assertEqual(problems(self.GOOD, typed.Score), [])
        self.assertEqual(problems(dict(self.GOOD, partial_credit=[{"question": 2, "score": 0.5, "counted": "wrong"}]),
                                  typed.Score), [])

    def test_a_field_that_is_not_declared(self):
        self.assertEqual(problems(dict(self.GOOD, bonus=1), typed.Score),
                         ["it.bonus is a field Score does not declare"])

    def test_a_value_of_the_wrong_kind(self):
        self.assertEqual(problems(dict(self.GOOD, total="4"), typed.Score), ['it.total is "4", not int'])
        self.assertEqual(problems(dict(self.GOOD, total=True), typed.Score), ["it.total is true, not int"])
        self.assertEqual(problems(dict(self.GOOD, total=4.0), typed.Score), ["it.total is 4.0, not int"])
        self.assertEqual(problems({"question": 1, "score": 1, "counted": "right"}, typed.PartialCredit), [],
                         "a whole number passes where a number is asked for")
        self.assertEqual(problems({"question": 1, "score": False, "counted": "right"}, typed.PartialCredit),
                         ["it.score is false, not float"])

    def test_a_fault_deep_inside(self):
        found = problems(dict(self.GOOD, partial_credit=[{"question": 2, "score": 0.5, "counted": None}]), typed.Score)
        self.assertEqual(found, ["it.partial_credit[0].counted is null, not str"])
        self.assertEqual(problems({"q1": {"basis": "x", "at": "t", "was": {"verdict": "incorrect", "score": None}}},
                                  typing.Dict[str, typed.Amended]),
                         ["it.q1.was.score is null, not float"])

    def test_a_field_that_may_hold_nothing_and_one_that_may_not(self):
        keyed = {"verdict": "uncertain", "score": None, "correct_answer": None, "learner_answer": "x",
                 "misconception": None}
        self.assertEqual(problems(keyed, typed.KeyedResult), [])
        self.assertEqual(problems(dict(keyed, learner_answer=None), typed.KeyedResult),
                         ["it.learner_answer is null, not str"])

    @unittest.skipIf(always(typed.Score) is None, "Python 3.8 does not keep which fields of a class may be missing")
    def test_a_field_that_is_always_there_and_is_missing(self):
        self.assertEqual(problems({"correct": 3, "total": 4}, typed.Score),
                         ["it.percent is missing, and a Score always has it"])

    def test_something_that_is_not_a_table_at_all(self):
        self.assertEqual(problems([], typed.Score), ["it is [], not a Score"])
        self.assertEqual(problems({}, typing.List[str]), ["it is {}, not a list"])


class TheClassesAndThePinnedLists(unittest.TestCase):
    """The lists of test_quizflow_record.py say which fields each shape holds, and are held
    to the engine there. Here the classes are held to the lists."""

    def assertDeclares(self, kind, always_there, sometimes=()):
        """`kind` always has exactly `always_there`, and may have exactly `sometimes` as well."""
        declared = fields(kind)
        self.assertEqual(sorted(declared), sorted(set(always_there) | set(sometimes)), kind.__name__)
        if always(kind) is not None:
            self.assertEqual(sorted(always(kind)), sorted(always_there), kind.__name__)

    def test_the_quiz_record(self):
        pinned = set().union(*RECORD_FIELDS.values())
        self.assertDeclares(typed.QuizRecord, EVERY_RECORD,
                            (pinned - set(EVERY_RECORD)) | set(ONLY_SOMETIMES["QuizRecord"]))
        self.assertEqual(sorted(pinned & set(ONLY_SOMETIMES["QuizRecord"])), [],
                         "now pinned for a quiz just recorded: take it off ONLY_SOMETIMES")

    def test_a_result(self):
        self.assertDeclares(typed.Result, RESULT_FIELDS, ONLY_SOMETIMES["Result"])

    def test_an_entry_of_the_log(self):
        in_all = set.intersection(*(set(held) for held in LOG_FIELDS.values()))
        self.assertDeclares(typed.LogEntry, in_all, set().union(*LOG_FIELDS.values()) - in_all)

    def test_the_payloads(self):
        graded = set(PAYLOAD_FIELDS["quiz_record"])
        self.assertEqual(graded, set(PAYLOAD_FIELDS["testout_failed"]))
        replayed = fields(typed.Replayed)
        self.assertEqual(sorted(replayed), ["replayed_from", "replayed_quiz"])
        self.assertDeclares(typed.QuizNewPayload, PAYLOAD_FIELDS["quiz_new"], set(ON_A_SHEET) | replayed)
        self.assertDeclares(typed.QuizSubmitPayload, PAYLOAD_FIELDS["quiz_submit"], replayed)
        self.assertDeclares(typed.GradedPayload, graded,
                            (set(PAYLOAD_FIELDS["quiz_amend"]) - graded) | set(ON_A_SHEET) | replayed)
        self.assertDeclares(typed.RelabelPayload, PAYLOAD_FIELDS["quiz_relabel"], replayed)

    def test_every_quiz_event_that_is_pinned_has_a_class(self):
        # The placement event carries no quiz id and is the placement module's: its payload is
        # the placement the state holds (PLACEMENT in shape.py).
        self.assertEqual(sorted(PAYLOADS), sorted(set(PAYLOAD_FIELDS) - {"placement"}))

    def test_a_judgment_and_a_change_name_the_keys_quizflow_reads(self):
        self.assertEqual(sorted(fields(typed.Judgment)), sorted(quizflow.JUDGMENT_KEYS))
        self.assertEqual(sorted(fields(typed.Change)),
                         sorted(set(quizflow.CORRECTION_KEYS) | set(quizflow.RELABEL_KEYS)))

    def test_a_graded_result_names_the_fields_the_log_keeps(self):
        self.assertEqual(sorted(fields(typed.Graded)), sorted(quizlog._RESULT_FIELDS))


class WhatTheEngineWrites(QuizCase):
    """Quizzes of every kind, with every file and event held to its class after each step."""

    def assertFits(self):
        self.assertEqual(quiz_problems(self.home), [])

    def mixed_quiz(self):
        """One question of each type, with a tolerance, an expected wrong answer and a figure."""
        return [mc("M 301"),
                dict(fib("F 302"), tolerance=0.01, common_wrong=[{"answer": "999", "misconception": "adds_instead"}]),
                free("W 303"),
                dict(mc("C 304"), chart={"funcs": [{"expr": "2*x"}], "domain": [0, 1]}),
                mc("M 305"), mc("M 306"), mc("M 307", transfer=True), mc("M 308", transfer=True)]

    def test_the_questions_as_they_are_kept_and_as_they_are_shown(self):
        questions, _warnings = quizschema.validate(self.mixed_quiz(), "standard")
        self.assertEqual(problems(questions, typing.List[typed.Question]), [])
        self.assertEqual(problems(quizschema.redact(questions), typing.List[typed.PublicQuestion]), [])
        for question in questions:
            for answer in ("", "b", "zzz"):
                keyed = grading.grade_objective(question, answer)
                if keyed is not None:
                    self.assertEqual(problems(keyed, typed.KeyedResult), [], (question["type"], answer))

    def test_a_quiz_step_by_step(self):
        quiz = self.mixed_quiz()
        self.new(quiz=quiz)
        self.assertFits()
        quizflow.save(self.home, self.state, {"q1": "b"}, START)
        self.assertFits()
        self.submit(answers_for(quiz, wrong=("q5", "q6")))
        self.assertFits()
        reply = self.record(judgments_for(quiz, wrong=("q5", "q6")), felt="hard")
        self.assertFits()
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertEqual(sorted(q["type"] for q in record["questions"][:4]),
                         ["fill_in_blank", "free_response", "multiple_choice", "multiple_choice"])
        self.assertTrue(any("figure" in q for q in record["questions"]), "the figure was drawn and kept")

    def test_a_correction_a_relabel_and_marks_that_lower_a_right_answer(self):
        quiz = standard_quiz("A")
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1", "q2")))
        judgments = judgments_for(quiz, wrong=("q1", "q2"))
        judgments["judgments"]["q3"] = {"set_aside": "repeat"}
        first = self.record(judgments)
        self.assertFits()
        quizflow.amend(self.home, self.state, CUR, first["quiz_id"], {"q1": {"verdict": "correct", "basis": "key_error"}},
                       later(minutes=10))
        self.assertFits()
        quizflow.amend(self.home, self.state, CUR, first["quiz_id"],
                       {"q2": {"basis": "relabel", "error_pattern": "misreads_the_question",
                               "reason": "the working shows a misreading"}}, later(minutes=20))
        self.assertFits()
        record = store.load_quiz_record(self.home, first["quiz_id"])
        self.assertEqual((sorted(record["amended"]), sorted(record["relabeled"])), (["q1"], ["q2"]))
        self.assertTrue(any(result.get("set_aside") for result in record["results"]))

    def test_test_outs_and_a_capstone(self):
        failed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2", "q3", "q4"))
        self.assertIs(failed["passed"], False)
        self.assertFits()
        passed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("U 131", 8, 2), wrong=("q1",),
                          now=later(days=1))
        self.assertIs(passed["passed"], True)
        self.assertFits()
        self.assertIn("credited", store.load_quiz_record(self.home, passed["quiz_id"]))

    def test_a_mixed_sheet(self):
        self.set_rows({cid: completed_row(due=day(0)) for cid in ("alg_001", "alg_002", "alg_003", "alg_019")})
        planned = [item["id"] for item in quizflow.plan(self.home, self.state, CUR, "mixed", START)["concepts"]]
        quiz = sheet("S", planned, 3)
        quizflow.new(self.home, self.state, CUR, None, "mixed", quiz, START)
        self.assertFits()
        self.submit(answers_for(quiz, ("q1",)))
        self.record(judgments_for(quiz, ("q1",)))
        self.assertFits()


class APlacementCheck(QuizCase):
    placed = False

    def test_a_placement_check(self):
        quiz = [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]
        self.new(cid=None, kind="placement", quiz=quiz)
        self.assertEqual(quiz_problems(self.home), [])
        self.submit(answers_for(quiz, wrong=("q3", "q4", "q5", "q6")))
        self.record(None)
        self.assertEqual(quiz_problems(self.home), [])


if __name__ == "__main__":
    unittest.main()
