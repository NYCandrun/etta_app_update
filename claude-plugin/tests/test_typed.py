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

C433: the replay (ettalib/replay.py) is the other reader of what the quiz commands write.
Its functions declare a quiz event's payload, a quiz record and the quiz in progress with
the same classes, and WhatTheReplayReadsOfAQuiz reads the module's source and fails when a
field is read from one of them that its declaration does not have. What that reading does
not cover is listed in the class's description.
"""

import ast
import copy
import os
import typing
import unittest

from test_quizflow_record import (
    DAMAGED_DISCARD, EVERY_RECORD, LOG_FIELDS, ON_A_SHEET, PAYLOAD_FIELDS, RECORD_FIELDS, RESULT_FIELDS, WHEN_DAMAGED)
from test_quizflow_support import (
    CUR, START, QuizCase, answers_for, choice_quiz, completed_row, day, fib, free, judgments_for, later, mc,
    sheet, standard_quiz)
from test_typed_support import (
    ANNOTATED, DECLARED_ELSEWHERE, PAYLOADS, ArgumentWatch, always, declared_arguments, is_typed_dict, problems,
    quiz_problems)
from _paths import DESIGN_DIR, SCRIPTS_DIR
from ettalib import constants as C
from ettalib import grading, placement, quizflow, quizlog, quizschema, replay, store, typed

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
        "not_transfer": "a transfer question counted as an ordinary one, right or wrong (grading.lowering_marks)",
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

    def test_the_notes_on_the_transfer_mark_do_not_say_it_is_for_a_right_answer_only(self):
        # C434: "not_transfer" corrects the question's label whatever the answer was
        # (grading.lowering_marks; a miss wrongly flagged as a new setting becomes an
        # ordinary miss, tests/test_quizflow_amend.py). The notes said "a right answer".
        with open(os.path.join(SCRIPTS_DIR, "ettalib", "typed.py"), encoding="utf-8") as handle:
            notes = [line.split("#", 1)[1] for line in handle
                     if line.strip().startswith("not_transfer:") and "#" in line]
        self.assertEqual(len(notes), 2)
        for note in notes + [ONLY_SOMETIMES["Result"]["not_transfer"]]:
            self.assertNotIn("right answer", note)
            self.assertIn("right or wrong", note)
        question = {"id": "q9", "is_transfer": True}
        for verdict in ("correct", "incorrect"):
            self.assertEqual(grading.lowering_marks(question, verdict, {"not_transfer": True}),
                             {"not_transfer": True})

    def test_the_architecture_document_does_not_say_the_quiz_has_no_declared_shape(self):
        # C434: section 7 still said "The quiz record and the quiz events have no shared
        # schema", which section 5 of the same document contradicts since typed.py.
        with open(os.path.join(os.path.dirname(DESIGN_DIR), "ARCHITECTURE.md"), encoding="utf-8") as handle:
            text = " ".join(handle.read().split())
        limits = text.split("## 7. Known limits")[1]
        self.assertNotIn("have no shared schema", text)
        self.assertIn("`ettalib/typed.py`", limits)
        self.assertIn("`replay.py`", limits.split("`ettalib/typed.py`")[1][:1200])

    def test_every_class_says_what_it_is(self):
        # A class a reader meets by name has a line of its own; the "Always" halves and the
        # small pieces named only inside another class are explained there.
        for name in ("Question", "PublicQuestion", "PendingQuiz", "Judgment", "Change", "KeyedResult", "LoweringMarks",
                     "Graded",
                     "Result", "Score", "LogEntry", "QuizRecord", "QuizBeingGraded", "QuizNewPayload",
                     "QuizSavePayload", "QuizSubmitPayload", "QuizDroppedPayload",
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

    def test_it_watches_the_six_annotated_modules(self):
        # C433: replay.py is the sixth; of it, the watch reaches the module's own functions only.
        self.assertEqual([module.__name__ for module in ANNOTATED],
                         ["ettalib.quizflow", "ettalib.quizlog", "ettalib.quizschema", "ettalib.grading",
                          "ettalib.store", "ettalib.replay"])
        names = {"%s.%s" % (module.__name__, name) for module, name, _function, _declared in declared_arguments()}
        self.assertGreater(len(names), 100)
        for name in ("quizflow._set_score", "quizflow._by_question", "quizflow._whole", "quizlog.begin",
                     "quizschema.redact", "grading.apply_judgment", "store.save_quiz_record",
                     "store.load_quiz_record", "replay._quiz_payload", "replay._same_questions"):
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

    def test_the_payloads_of_a_quiz_that_is_not_recorded(self):
        # C427: quiz_save, and one class for quiz_discard and quiz_expired, whose payload is
        # the same. Only the quiz's id is always there: the discard of a file that cannot be
        # read holds the id (None) and "damaged" and nothing else.
        replayed = fields(typed.Replayed)
        self.assertDeclares(typed.QuizSavePayload, PAYLOAD_FIELDS["quiz_save"], replayed)
        dropped = set(PAYLOAD_FIELDS["quiz_discard"])
        self.assertEqual(dropped, set(PAYLOAD_FIELDS["quiz_expired"]))
        in_all = dropped & set(DAMAGED_DISCARD)
        self.assertEqual(sorted(in_all), ["quiz_id"])
        self.assertDeclares(typed.QuizDroppedPayload, in_all,
                            ((dropped | set(DAMAGED_DISCARD) | set(WHEN_DAMAGED)) - in_all) | replayed)
        self.assertIs(PAYLOADS["quiz_discard"], typed.QuizDroppedPayload)
        self.assertIs(PAYLOADS["quiz_expired"], typed.QuizDroppedPayload)

    def test_every_quiz_event_that_is_pinned_has_a_class(self):
        # Every event test_quizflow_record.py pins has its class, but those named in
        # DECLARED_ELSEWHERE, each with the reason (the placement event carries no quiz id and
        # is the placement module's).
        self.assertEqual(sorted(DECLARED_ELSEWHERE), ["placement"])
        self.assertTrue(all(reason.strip() for reason in DECLARED_ELSEWHERE.values()))
        self.assertEqual(sorted(PAYLOADS), sorted(set(PAYLOAD_FIELDS) - set(DECLARED_ELSEWHERE)))

    def test_a_judgment_and_a_change_name_the_keys_quizflow_reads(self):
        self.assertEqual(sorted(fields(typed.Judgment)), sorted(quizflow.JUDGMENT_KEYS))
        self.assertEqual(sorted(fields(typed.Change)),
                         sorted(set(quizflow.CORRECTION_KEYS) | set(quizflow.RELABEL_KEYS)))

    def test_a_graded_result_names_the_fields_the_log_keeps(self):
        self.assertEqual(sorted(fields(typed.Graded)), sorted(quizlog._RESULT_FIELDS))

    def test_the_marks_that_lower_a_result_are_the_two_a_judgment_may_give(self):
        # C428: what grading.lowering_marks returns has a class of its own, which a Graded
        # takes in whole. Neither is ever always there.
        self.assertDeclares(typed.LoweringMarks, (), ("set_aside", "not_transfer"))
        # Python 3.8 does not keep which fields of a class may be missing (always gives None
        # there), so on it only the first half is held: a Graded has both fields.
        self.assertLessEqual(fields(typed.LoweringMarks), fields(typed.Graded) - (always(typed.Graded) or set()))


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

    def test_a_quiz_that_is_saved_discarded_left_to_expire_and_damaged(self):
        # C427: the three events of a quiz that is not recorded, made by the commands themselves.
        quiz = self.mixed_quiz()
        self.new(quiz=quiz)
        quizflow.save(self.home, self.state, {"q1": "b"}, later(minutes=1))
        self.assertFits()
        quizflow.discard(self.home, self.state, later(minutes=2))
        self.assertFits()
        self.new(quiz=standard_quiz("B 2"), now=later(minutes=3))
        quizflow.save(self.home, self.state, {"q2": "b"}, later(minutes=4))
        self.new(quiz=standard_quiz("C 3"), now=later(days=11))          # the one left for days expires
        self.assertFits()
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write('{"quiz_id": "q-torn')
        self.new(quiz=standard_quiz("D 4"), now=later(days=11, minutes=1))   # replaces a file it cannot read
        self.assertFits()
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write('{"quiz_id": "q-torn')
        quizflow.discard(self.home, self.state, later(days=11, minutes=2))
        self.assertFits()
        quiz = standard_quiz("E 5")
        self.new(quiz=quiz, now=later(days=11, minutes=3))
        self.submit(answers_for(quiz), later(days=11, minutes=4))
        self.record(judgments_for(quiz), now=later(days=11, minutes=5))
        self.assertFits()
        events = [event for event in store.iter_events(self.home) if event["type"] != "test_setup"]
        self.assertEqual([event["type"] for event in events],
                         ["init", "quiz_new", "quiz_save", "quiz_discard", "quiz_new", "quiz_save", "quiz_expired",
                          "quiz_new", "quiz_expired", "quiz_new", "quiz_discard", "quiz_new", "quiz_submit",
                          "quiz_record"])
        self.assertEqual([event["payload"] for event in events if event["payload"].get("damaged")],
                         [{"quiz_id": None, "kind": None, "concept": None, "damaged": True},
                          {"quiz_id": None, "damaged": True}])
        # Each of the six kinds is held: an id of the wrong kind is found in every one.
        for event in events[1:]:
            with self.subTest(event=event["type"]):
                spoiled = copy.deepcopy(event["payload"])
                spoiled["quiz_id"] = False
                found = problems(spoiled, PAYLOADS[event["type"]])
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith("it.quiz_id is false, "), found)

    def test_a_quiz_event_with_no_declared_payload_is_reported_not_passed_over(self):
        # C427: quiz_problems looked the type up and skipped an event it did not know.
        self.sit()
        self.assertFits()
        store.commit(self.home, self.state, "quiz_made_up", {"quiz_id": "q-1"}, later(minutes=5))
        store.commit(self.home, self.state, "made_up", {"quiz_id": "q-1"}, later(minutes=6))
        store.commit(self.home, self.state, "made_up", {"n": 1}, later(minutes=7))
        found = quiz_problems(self.home)
        self.assertEqual(len(found), 2, found)
        self.assertIn("is a quiz_made_up, a quiz event whose payload ettalib/typed.py does not declare", found[0])
        self.assertIn("is a made_up, a quiz event whose payload", found[1])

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


# --- what the replay reads of a quiz (C433) --------------------------------------------------

REPLAY_FILE = os.path.join(SCRIPTS_DIR, "ettalib", "replay.py")

# The fields replay.py reads from the payload of an event without a declaration (through
# replay._payload), each with the event it is read from. typed.py declares the payload of a
# quiz's event only, so these are still checked by hand, against the list in the module's
# description. A field read this way must be listed here: a field of a quiz's event belongs
# under its declaration instead (replay._quiz_payload).
READ_BY_HAND = {
    "quiz_id": "any event: looked for in events of every type, and an event that is not a quiz's has none",
    "replayed_quiz": "any event: the same, for the events a replay of a quiz wrote",
    "replayed_from": "any event: the original time of a replayed action",
    "concept": "lesson_start, lesson_done, lesson_notes",
    "skipped_prerequisites": "lesson_start",
    "rungs": "lesson_start, lesson_done",
    "worked": "lesson_start, lesson_done",
    "notes": "lesson_done (set aside: whether it says it wrote no page; this record's own: whether it names one)",
    "was": "lesson_notes (and this record's own: the page a correction here replaced)",
    "now": "lesson_notes",
    "text": "note, preference",
    "key": "setting",
    "value": "setting",
    "id": "request",
    "kind": "request (never a quiz's: _requests_to_name, _request_item)",
    "project": "project_record",
    "evaluation": "project_record",
    "score": "project_record",
}


def _field_reads(function):
    """[(the expression a field is read from, the field, the line)] for every read of a
    field by its name in a function's source: x["k"], x.get("k") and "k" in x."""
    found = []
    for node in ast.walk(function):
        if isinstance(node, ast.Subscript):
            index = node.slice.value if isinstance(node.slice, ast.Index) else node.slice      # Index: Python 3.8
            if isinstance(index, ast.Constant) and isinstance(index.value, str):
                found.append((node.value, index.value, node.lineno))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
              and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            found.append((node.func.value, node.args[0].value, node.lineno))
        elif (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn))
              and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str)):
            found.append((node.comparators[0], node.left.value, node.lineno))
    return found


class ReplaySource:
    """replay.py's source, read for the names it declares with a class of typed.py.

    A name is declared when it is an argument or a local with such an annotation, or is
    given what a call returns whose function declares that (a function of replay.py, a
    function of another engine module such as store.load_quiz_record, or typing.cast). A
    name declared more than once in a function has every one of its declarations."""

    def __init__(self, source):
        self.tree = ast.parse(source)
        self.functions = [node for node in ast.walk(self.tree) if isinstance(node, ast.FunctionDef)]
        self.aliases = set()        # the module's own names for a declaration (_QuizPayload and the like)
        for node in self.tree.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and self._names_typed(node.value)):
                self.aliases.add(node.targets[0].id)
        self.returns = {function.name: function.returns for function in self.functions
                        if function.returns is not None and self._names_typed(function.returns)}

    def _names_typed(self, node):
        """Whether an annotation names typed.py: `typed.X`, or one of the module's aliases."""
        return any(isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name) and part.value.id == "typed"
                   or isinstance(part, ast.Name) and part.id in self.aliases for part in ast.walk(node))

    @staticmethod
    def _value(node):
        return eval(compile(ast.Expression(body=node), "<replay.py>", "eval"), vars(replay))

    def of_call(self, node):
        """The declaration of what a call returns, or None when it declares none of typed.py."""
        if not isinstance(node, ast.Call):
            return None
        called = node.func
        if isinstance(called, ast.Name):
            if called.id == "cast" and node.args and self._names_typed(node.args[0]):
                return self._value(node.args[0])
            if called.id in self.returns:
                return self._value(self.returns[called.id])
        elif isinstance(called, ast.Attribute) and isinstance(called.value, ast.Name):
            if called.value.id == "self":
                return self._value(self.returns[called.attr]) if called.attr in self.returns else None
            module = getattr(replay, called.value.id, None)
            function = getattr(module, called.attr, None) if isinstance(module, type(ast)) else None
            if callable(function):
                kind = typing.get_type_hints(function).get("return")
                if kind is not None and typed.__name__ + "." in str(kind):
                    return kind
        return None

    def declared(self, function):
        """{name: [its declarations]} for the names a function declares with typed.py."""
        found = {}
        arguments = function.args
        for argument in arguments.args + arguments.kwonlyargs + getattr(arguments, "posonlyargs", []):
            if argument.annotation is not None and self._names_typed(argument.annotation):
                found.setdefault(argument.arg, []).append(self._value(argument.annotation))
        for node in ast.walk(function):
            if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                    and self._names_typed(node.annotation)):
                found.setdefault(node.target.id, []).append(self._value(node.annotation))
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                kind = self.of_call(node.value)
                if kind is not None:
                    found.setdefault(node.targets[0].id, []).append(kind)
        return found

    def declared_reads(self):
        """[(function, the field, the line, the fields its declaration has, the classes'
        names)] for every field read from a declared name or straight from a declaring call."""
        found = set()
        for function in self.functions:
            declared = self.declared(function)
            for target, field, line in _field_reads(function):
                if isinstance(target, ast.Name) and target.id in declared:
                    kinds = declared[target.id]
                elif self.of_call(target) is not None:
                    kinds = [self.of_call(target)]
                else:
                    continue
                names, classes = _declared_fields(kinds)
                found.add((function.name, field, line, frozenset(names), tuple(classes)))
        return sorted(found, key=lambda read: (read[2], read[1]))

    def hand_reads(self):
        """{field: the functions that read it} for the fields read from an undeclared event
        payload: a name given what replay._payload returns, such a call itself, or an
        argument called `payload` with no declaration."""
        def plain(node):
            return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_payload"
        found = {}
        for function in self.functions:
            names = set(argument.arg for argument in function.args.args
                        if argument.arg == "payload" and argument.annotation is None)
            for node in ast.walk(function):
                if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                    continue
                target, value = node.targets[0], node.value
                if isinstance(target, ast.Name) and plain(value):
                    names.add(target.id)
                if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
                    names.update(one.id for one, given in zip(target.elts, value.elts)
                                 if isinstance(one, ast.Name) and plain(given))
            for target, field, _line in _field_reads(function):
                if isinstance(target, ast.Name) and target.id in names or plain(target):
                    found.setdefault(field, set()).add(function.name)
        return found


def _declared_fields(kinds):
    """(the fields, the classes' names) of what some declarations stand for. The stand-in
    for a quiz in progress that cannot be read (typed.DamagedQuiz) has the fields of
    quizflow.DAMAGED_OLD; "any table" (typed.PartialRecord) and None add nothing."""
    names, classes, todo = set(), set(), list(kinds)
    while todo:
        kind = todo.pop()
        if typing.get_origin(kind) is typing.Union:
            todo += typing.get_args(kind)
        elif is_typed_dict(kind):
            names |= fields(kind)
            classes.add(kind.__name__)
        elif kind == typed.DamagedQuiz:
            names |= set(quizflow.DAMAGED_OLD)
            classes.add("DamagedQuiz")
    return names, sorted(classes)


def undeclared_reads(source):
    """A sentence for every field replay.py's source reads from a declared name that none of
    the name's declared classes has: [] when every such read is of a declared field."""
    return ["%s (line %d) reads \"%s\", a field %s does not declare"
            % (function, line, field, " or ".join(classes) or "no class of typed.py")
            for function, field, line, names, classes in ReplaySource(source).declared_reads() if field not in names]


class WhatTheReplayReadsOfAQuiz(unittest.TestCase):
    """C433: replay.py read the payload of a quiz's event, a quiz record and the quiz in
    progress by field names checked by hand against a list in its description. Its functions
    now declare them with the classes of typed.py, and these tests read the module's source:
    a field read from a declared name must be a field of its declaration.

    WHAT THIS DOES NOT COVER:

    - which event a payload is of. A payload of a quiz's event is declared as "one of the
      quiz's events" (replay._QuizPayload), so a field passes when any of those classes has
      it: "kind" read from a quiz_submit, which has none, is not found;
    - a read from a name with no declaration: the replay's own tables (a step, the plan's
      entry for a quiz, the "source" a quiz is sat again from, which is built from the
      declared record or quiz and then read by its own names), `_words_of`'s record, and
      the folder's quiz in progress or stored plan in `_put_back_plan`;
    - a field whose name is not written out where it is read (a variable, a loop over the
      table), and a table handed on whole to another module (quizlog.event_ref);
    - the events that are not a quiz's (a lesson, a note, a setting, a project, a request):
      typed.py does not declare their payloads. What is read of them is pinned by name in
      READ_BY_HAND and nothing holds it to what the commands write;
    - the kind of value a field holds, and whether a field that may be missing is there:
      tools/typecheck.py (mypy) checks the first where mypy is installed, and no test does;
    - the order of the lines: a name declared anywhere in a function is declared in all of it.
    """

    @classmethod
    def setUpClass(cls):
        with open(REPLAY_FILE, encoding="utf-8") as handle:
            cls.source = handle.read()
        cls.reads = ReplaySource(cls.source)

    def spoiled(self, old, new):
        self.assertEqual(self.source.count(old), 1, old)
        return undeclared_reads(self.source.replace(old, new))

    def test_every_field_the_replay_reads_from_a_declared_quiz_table_is_a_field_of_its_declaration(self):
        self.assertEqual(undeclared_reads(self.source), [])

    def test_the_reads_it_holds_are_the_replay_s_reads_of_a_quiz_event_a_record_and_the_quiz_in_progress(self):
        # The check is only as good as what it finds to check, so what it finds is pinned: the
        # fields of the module's description, each read under a declaration somewhere.
        by_class = {}
        for _function, field, _line, _names, classes in self.reads.declared_reads():
            by_class.setdefault(classes, set()).add(field)
        payload = tuple(sorted(kind.__name__ for kind in set(PAYLOADS.values())))
        self.assertEqual(by_class.pop(payload),
                         {"quiz_id", "kind", "n_correct", "total", "saved", "replayed_quiz"})
        self.assertEqual(by_class.pop(("QuizRecord",)),
                         {"questions", "answers", "kind", "concept", "concepts", "title", "hash", "felt"})
        pending = set()
        for classes in [classes for classes in by_class if "PendingQuiz" in classes]:
            pending |= by_class.pop(classes)
        self.assertEqual(pending, {"quiz_id", "sealed", "answers", "saved_answers", "kind", "concept", "concepts",
                                   "title", "hash", "created_at", "submitted_at", "public", "damaged"})
        self.assertEqual(by_class, {})
        functions = {function for function, _field, _line, _names, _classes in self.reads.declared_reads()}
        for name in ("_step_for", "_quiz_step", "_pending_steps", "_home_recorded", "_unlike_recorded", "_landed",
                     "_pending_source", "_record_source", "_quiz_open", "_repeats", "_drop_started",
                     "_saved_to_put", "_note_replaced", "_open_item", "_pending_result", "_same_questions",
                     "_saved_ids"):
            self.assertIn(name, functions)

    def test_the_replay_declares_a_quiz_s_payload_as_every_quiz_event_the_engine_declares(self):
        self.assertEqual(set(typing.get_args(replay._QuizPayload)), set(PAYLOADS.values()))
        for kind in replay.QUIZ_TYPES + ("quiz_save",):
            self.assertIn(kind, PAYLOADS)

    def test_a_field_no_quiz_event_declares_read_from_a_payload_is_found(self):
        self.assertEqual(self.spoiled('{"correct": payload.get("n_correct"),', '{"correct": payload.get("n_right"),'),
                         ['_landed (line %d) reads "n_right", a field GradedPayload or QuizDroppedPayload or '
                          'QuizNewPayload or QuizSavePayload or QuizSubmitPayload or RelabelPayload does not declare'
                          % self.line_of('{"correct": payload.get("n_correct"),')])
        found = self.spoiled('saved = _quiz_payload(event).get("saved")', 'saved = _quiz_payload(event).get("kept")')
        self.assertEqual(len(found), 1)
        self.assertIn('_saved_ids (line %d) reads "kept"' % self.line_of('saved = _quiz_payload(event).get("saved")'),
                      found[0])

    def test_a_field_the_quiz_in_progress_or_a_quiz_record_does_not_declare_is_found_however_it_is_read(self):
        found = self.spoiled('        quiz_id = pending["quiz_id"]\n        info = quizzes.setdefault',
                             '        quiz_id = pending["quiz"]\n        info = quizzes.setdefault')
        self.assertEqual(len(found), 1)
        self.assertIn('_pending_steps (line', found[0])
        self.assertIn('reads "quiz", a field DamagedQuiz or PendingQuiz does not declare', found[0])
        found = self.spoiled('"hash": record.get("hash"), "felt": record.get("felt")}',
                             '"hash": record.get("hash"), "felt": record.get("feeling")}')
        self.assertEqual(len(found), 1)
        self.assertIn('_record_source (line', found[0])
        self.assertIn('reads "feeling", a field QuizRecord does not declare', found[0])
        # A read straight from the call that loads the record, and one written as `in`.
        found = self.spoiled('store.load_quiz_record(self.home, pending["quiz_id"]).get("answers")',
                             'store.load_quiz_record(self.home, pending["quiz_id"]).get("answered")')
        self.assertEqual(len(found), 1)
        self.assertIn('reads "answered", a field QuizRecord does not declare', found[0])
        found = self.spoiled('        if pending.get("damaged"):', '        if "unreadable" in pending:')
        self.assertEqual(len(found), 1)
        self.assertIn('reads "unreadable"', found[0])

    def test_a_field_read_from_an_undeclared_payload_is_one_of_those_listed_as_read_by_hand(self):
        found = self.reads.hand_reads()
        self.assertEqual(sorted(found), sorted(READ_BY_HAND),
                         "replay.py reads a field of an event's payload through _payload that READ_BY_HAND does "
                         "not list (or no longer reads one it lists). A field of a quiz's event is read from "
                         "what replay._quiz_payload returns; any other is listed there with its event.")
        # The two a quiz's event also has are read by hand only where events of every type are
        # gone through: nowhere else is a quiz's field read from an undeclared payload.
        self.assertEqual(sorted(found["quiz_id"]), ["__init__", "_done_there", "_pending_steps", "_quiz_ends"])
        self.assertEqual(sorted(found["replayed_quiz"]), ["_done_there", "_wrote"])
        self.assertEqual(sorted(found["kind"]), ["_request_item", "_requests_to_name"])
        quiz_only = set()
        for kind in set(PAYLOADS.values()):
            quiz_only |= fields(kind)
        self.assertEqual(sorted(quiz_only & set(READ_BY_HAND)),
                         ["concept", "kind", "quiz_id", "replayed_from", "replayed_quiz"],
                         "the listed fields a quiz's event has as well: each is accounted for here or is "
                         "another event's field of the same name")
        # A lesson's, where a step is planned, and that of this record's own corrections
        # of a page (before the old page a lesson taught again leaves was looked for there,
        # _step_for alone read it).
        self.assertEqual(sorted(found["concept"]), ["_page_replaced_here", "_step_for"])
        spoiled = ReplaySource(self.source.replace('_quiz_payload(event).get("saved")',
                                                   '_payload(event).get("saved")')).hand_reads()
        self.assertEqual(sorted(set(spoiled) - set(READ_BY_HAND)), ["saved"])

    def line_of(self, text):
        return self.source[:self.source.index(text)].count("\n") + 1


if __name__ == "__main__":
    unittest.main()
