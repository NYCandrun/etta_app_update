"""ettalib/typed.py: the declared dictionaries of a quiz are what the engine writes.

typed.py is annotations only, so nothing in the engine fails when it is wrong. These tests
are what holds it: to the field lists test_quizflow_record.py pins, and to real values, by
taking quizzes of every kind and holding each file and event to its class. The end-to-end
journeys (test_e2e_journey.py, test_e2e_scenarios.py) hold every quiz file they leave to the
same classes.

C426: a declaration is also a promise to the function that carries it, and the files could
not show that one broken: `quiz record` handed a record still without its score, its review
and its log to helpers that declared a finished QuizRecord, and every file it wrote fitted.
So the quizzes below are taken under a watch (test_typed_support.ArgumentWatch) that holds
each declared argument to its declaration as the call is made, and what a function returns
to the declaration of that; so are the learners of test_e2e_scenarios.py. What the watch
does not check is listed in its description. The two limits that matter most: a function
no watched command reaches is not checked at all, and on Python 3.8 a missing field is
not found (there the watch finds only an undeclared field or a value of the wrong kind).
The check itself (`problems`) reads a tuple since C426, so the (question, result) pairs
the grading passes around are held too.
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
from test_typed_support import (
    ANNOTATED, PAYLOADS, ArgumentWatch, always, declared_arguments, is_typed_dict, problems, quiz_problems)
from _paths import SCRIPTS_DIR
from ettalib import constants as C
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
                     "Result", "Score", "LogEntry", "QuizRecord", "QuizBeingGraded", "QuizNewPayload",
                     "QuizSubmitPayload",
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

    def test_a_pair(self):
        # C426: the (question, result) pairs the grading passes around are declared as tuples.
        pair = typing.Tuple[typed.PartialCredit, int]
        credit = {"question": 1, "score": 0.5, "counted": "wrong"}
        self.assertEqual(problems((credit, 2), pair), [])
        self.assertEqual(problems((dict(credit, counted=None), "2"), pair),
                         ["it[0].counted is null, not str", 'it[1] is "2", not int'])
        self.assertEqual(problems([credit, 2], pair), ['it is [{"counted": "wrong", "question": 1, "score": 0.5}, 2], '
                                                       "not a tuple of 2"])
        self.assertEqual(problems((credit,), pair), ['it is [{"counted": "wrong", "question": 1, "score": 0.5}], '
                                                     "not a tuple of 2"])


class TheWatchOnArguments(unittest.TestCase):
    """C426: ArgumentWatch is what holds a declared argument to its declaration while the
    engine runs, so it is shown to see a call, to find each kind of fault, and to stop."""

    def test_it_watches_the_five_annotated_modules(self):
        self.assertEqual([module.__name__ for module in ANNOTATED],
                         ["ettalib.quizflow", "ettalib.quizlog", "ettalib.quizschema", "ettalib.grading",
                          "ettalib.store"])
        names = {"%s.%s" % (module.__name__, name) for module, name, _function, _declared in declared_arguments()}
        self.assertGreater(len(names), 100)
        for name in ("quizflow._set_score", "quizflow._by_question", "quizflow._whole", "quizlog.begin",
                     "quizschema.redact", "grading.apply_judgment", "store.save_quiz_record",
                     "store.load_quiz_record"):
            self.assertIn("ettalib." + name, names)

    def test_an_argument_that_fits_and_one_of_the_wrong_kind(self):
        with ArgumentWatch() as watch:
            quizflow._touched({"kind": "standard", "concept": "alg_001", "quiz_id": "q-1", "title": "T",
                               "date": "2026-12-21", "created_at": "t", "recorded_at": "t", "hash": "h",
                               "felt": None, "questions": [], "answers": {}, "results": []})
        self.assertEqual((watch.found, watch.checked, sorted(watch.functions)), ([], 1, ["quizflow._touched"]))
        with ArgumentWatch() as watch:
            quizflow._touched({"kind": 5, "concept": None, "quiz_id": "q-1", "title": "T", "bonus": 1,
                               "date": "2026-12-21", "created_at": "t", "recorded_at": "t", "hash": "h",
                               "felt": None, "questions": [], "answers": {}, "results": []})
            quizflow._touched({"kind": 5, "concept": None, "quiz_id": "q-1", "title": "T", "bonus": 1,
                               "date": "2026-12-21", "created_at": "t", "recorded_at": "t", "hash": "h",
                               "felt": None, "questions": [], "answers": {}, "results": []})
        self.assertEqual(watch.checked, 2)
        self.assertEqual(len(watch.found), 1, "a fault is said once however often it is seen")
        self.assertIn("quizflow._touched(quiz) is ", watch.found[0])
        self.assertIn("which fits none of", watch.found[0])

    @unittest.skipIf(always(typed.Score) is None, "Python 3.8 does not keep which fields of a class may be missing")
    def test_an_argument_that_lacks_a_field_its_declaration_always_has(self):
        with ArgumentWatch() as watch:
            quizflow._score_sent({"score": 0.5})
            quizflow._touched({"kind": "standard", "concept": "alg_001"})
        self.assertEqual(watch.checked, 2)
        self.assertEqual(len(watch.found), 1)
        self.assertIn("quizflow._touched(quiz) is ", watch.found[0])

    def test_what_a_function_returns_is_held_to_its_declaration_too(self):
        whole = {"kind": "standard", "concept": "alg_001", "quiz_id": "q-1", "title": "T", "date": "2026-12-21",
                 "created_at": "t", "recorded_at": "t", "hash": "h", "felt": None, "questions": [], "answers": {},
                 "results": [], "score": {"correct": 0, "total": 0, "percent": 0}, "passed": False, "review": [],
                 "log": []}
        with ArgumentWatch() as watch:
            quizflow._whole(whole)
        self.assertEqual((watch.found, watch.checked), ([], 2))
        with ArgumentWatch() as watch:
            quizflow._whole(dict(whole, passed="no"))
        self.assertEqual(len(watch.found), 2, watch.found)
        self.assertIn("quizflow._whole(quiz) is ", watch.found[0])
        self.assertEqual(watch.found[1], 'what quizflow._whole returns.passed is "no", not bool')

    @unittest.skipIf(always(typed.Score) is None, "Python 3.8 does not keep which fields of a class may be missing")
    def test_a_record_called_whole_before_it_is(self):
        # The statement quizflow._whole makes is not checked by the engine. It is here.
        being_graded = {"kind": "standard", "concept": "alg_001", "quiz_id": "q-1", "title": "T",
                        "date": "2026-12-21", "created_at": "t", "recorded_at": "t", "hash": "h", "felt": None,
                        "questions": [], "answers": {}, "results": [],
                        "score": {"correct": 0, "total": 0, "percent": 0}, "passed": False, "log": []}
        with ArgumentWatch() as watch:
            quizflow._whole(being_graded)
        self.assertEqual(watch.found, ["what quizflow._whole returns.review is missing, and a QuizRecord always has it"])

    def test_it_stops_and_leaves_every_function_as_it_found_it(self):
        before = {(module.__name__, name): function for module, name, function, _declared in declared_arguments()}
        watch = ArgumentWatch()
        watch.start()
        self.assertIsNot(quizflow._touched, before[("ettalib.quizflow", "_touched")])
        self.assertEqual(quizflow._touched.__name__, "_touched")
        watch.stop()
        after = {(module.__name__, name): function for module, name, function, _declared in declared_arguments()}
        self.assertEqual(sorted(after), sorted(before))
        for key, function in before.items():
            self.assertIs(after[key], function, key)
        quizflow._touched({"kind": 5})
        self.assertEqual((watch.found, watch.checked), ([], 0))

    def test_a_function_that_raises_still_raises(self):
        with ArgumentWatch() as watch:
            with self.assertRaises(KeyError):
                quizflow._touched({"concept": "alg_001"})
        self.assertEqual(watch.checked, 1)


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

    def test_the_quiz_being_graded_is_the_record_before_it_has_what_comes_last(self):
        # C426: one class for the record while `quiz record` builds it. It names the fields of
        # the whole record and no other, and differs only in which of them are always there.
        self.assertEqual(sorted(fields(typed.QuizBeingGraded)), sorted(fields(typed.QuizRecord)))
        self.assertEqual({name: kind for name, kind in typing.get_type_hints(typed.QuizBeingGraded).items()},
                         typing.get_type_hints(typed.QuizRecord))
        if always(typed.QuizRecord) is not None:
            self.assertEqual(sorted(always(typed.QuizRecord) - always(typed.QuizBeingGraded)),
                             ["log", "passed", "review", "score"])
            self.assertEqual(sorted(always(typed.QuizBeingGraded) - always(typed.QuizRecord)), [])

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


class WatchedQuizCase(QuizCase):
    """C426: a QuizCase whose every call into the annotated modules is watched: at the end
    of the test no argument may have failed its declaration (ArgumentWatch)."""

    def setUp(self):
        super().setUp()
        self.watch = ArgumentWatch()
        self.watch.start()
        self.addCleanup(self.assertArgumentsFitted)

    def assertArgumentsFitted(self):
        self.watch.stop()
        self.assertGreater(self.watch.checked, 50, "the watch saw the quiz")
        self.assertEqual(self.watch.found, [],
                         "an argument does not fit the class of ettalib/typed.py its function declares")


class WhatTheEngineWrites(WatchedQuizCase):
    """Quizzes of every kind, with every file and event held to its class after each step,
    and every declared argument held to its declaration on the way."""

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

    def test_a_check_a_retry_and_a_review(self):
        # C426: the kinds the tests above do not sit, so that the watch sees every kind graded.
        self.set_rows({"alg_002": {"seeded": True, "seeded_by": "placement", "mastery": C.SEED_MASTERY,
                                   "due": day(60), "last_correct": day(-10)}})
        check = self.sit(cid="alg_002", kind="check", quiz=choice_quiz("C 141", 6, 1), wrong=("q1",))
        self.assertFits()
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"), now=later(minutes=5))
        retry = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"), now=later(minutes=10))
        review = self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        self.assertFits()
        self.assertEqual([store.load_quiz_record(self.home, reply["quiz_id"])["kind"]
                          for reply in (check, retry, review)], ["check", "retry", "review"])

    def test_a_milestone(self):
        done = {"alg_001": -20, "alg_002": -9, "alg_003": -8, "alg_004": -7, "alg_005": -6, "alg_006": -5,
                "alg_007": -4, "alg_008": -3, "alg_019": -2, "alg_020": -1, "trig_001": -25, "trig_002": -24}
        self.set_rows({cid: completed_row(last_attempt=day(offset), last_correct=day(offset), due=day(30),
                                          interval=30, recent=[{"date": day(offset), "kind": "standard",
                                                                "percent": 100}])
                       for cid, offset in done.items()})
        planned = [item["id"] for item in quizflow.plan(self.home, self.state, CUR, "milestone", START)["concepts"]]
        quiz = sheet("S", planned, C.MILESTONE_QUESTIONS_PER_CONCEPT)
        quizflow.new(self.home, self.state, CUR, None, "milestone", quiz, START)
        self.assertFits()
        self.submit(answers_for(quiz, ("q1",)))
        reply = self.record(judgments_for(quiz, ("q1",)))
        self.assertFits()
        self.assertEqual(store.load_quiz_record(self.home, reply["quiz_id"])["kind"], "milestone")

    def test_a_mixed_sheet(self):
        self.set_rows({cid: completed_row(due=day(0)) for cid in ("alg_001", "alg_002", "alg_003", "alg_019")})
        planned = [item["id"] for item in quizflow.plan(self.home, self.state, CUR, "mixed", START)["concepts"]]
        quiz = sheet("S", planned, 3)
        quizflow.new(self.home, self.state, CUR, None, "mixed", quiz, START)
        self.assertFits()
        self.submit(answers_for(quiz, ("q1",)))
        self.record(judgments_for(quiz, ("q1",)))
        self.assertFits()


class APlacementCheck(WatchedQuizCase):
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
