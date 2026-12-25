"""The quiz flow after the outside audit, second part: mistakes after a relabel, long
answers, repeated questions, and an amendment whose files could not be written.

Each class holds the tests for one finding, and each says which of its tests fail on the
code as it stood before the fix:

- A relabel followed by an amendment of the same quiz counts every mistake once, and so
  does an amendment after the same pattern was noted again by something else.
- An answer over the limit is refused, never cut, and nothing is written.
- A quiz in which two questions are word for word the same is refused; a test-out on a
  subject's capstone whose questions name no concept, or sit in very few modules, draws a
  warning.
- A second `quiz submit` is for the tutor's own transcription mistakes (the instructions
  say so; the engine's behavior is unchanged).
- An amendment or relabel that was saved while the quiz's files could not be written is
  finished by the same command sent again: the files are written, nothing is graded or
  logged twice, and the folder ends exactly as a folder where nothing failed. `doctor`
  lists a quiz whose record file is behind the history.

A command that is refused leaves every file as it was (`tree` compares the whole folder).
"""

import contextlib
import copy
import json
import os
import unittest
from unittest import mock

from test_quizflow_support import (
    CAPSTONE, CUR, FIRST, SECOND, START, TESTOUT_TARGET, TODAY, answers_for, apart_from_same_place,
    choice_quiz, completed_row, day, judgments_for, later, mc, same_place, sheet, standard_quiz)
from test_audit_quiz import AuditCase, tree
import etta
from ettalib import clock, curriculum, quizflow, store
from ettalib import constants as C
from ettalib.errors import EttaError
import _paths
import test_cli as cli_support
import test_sync_replay as replay_support

KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
REPEAT = {"basis": "repeat"}
RELABEL = {"basis": "relabel", "error_pattern": "corrected_error", "note": "a different slip",
           "reason": "the working shows another mistake"}
SPREAD = ("alg_001", "alg_006", "alg_019")      # one concept in each module of the small Algebra


def labeled(quiz, wrong):
    """Judgments for `quiz` that give each wrong answer its own error pattern:
    `wrong` is {question id: pattern}."""
    out = judgments_for(quiz, tuple(wrong))
    for qid, pattern in wrong.items():
        out["judgments"].setdefault(qid, {}).update(error_pattern=pattern, note="seen in the working")
    return out


def seen(mistakes):
    """[(pattern, times seen)] for a row's kept mistakes, in order."""
    return [(mistake["pattern"], mistake.get("count", 1)) for mistake in mistakes]


def tagged(quiz, concepts=SPREAD):
    """`quiz` with every question naming the concept it tests, in turn from `concepts`."""
    return [dict(question, concept_id=concepts[index % len(concepts)])
            for index, question in enumerate(quiz)]


@contextlib.contextmanager
def unwritable(*endings):
    """Inside the block, a file whose path ends in one of `endings` cannot be written (as when
    another program holds it, or the disk is full at that moment)."""
    real = store._write_file

    def fail(path, data):
        if path.endswith(endings):
            raise OSError("simulated: the file cannot be written")
        return real(path, data)

    with mock.patch.object(store, "_write_file", fail):
        yield


class Case(AuditCase):

    def sit_labeled(self, wrong, cid=FIRST, kind="standard", quiz=None, now=START):
        """A whole quiz in which each wrong answer gets its own label: `wrong` is {id: pattern}."""
        quiz = standard_quiz() if quiz is None else quiz
        self.new(cid, kind, quiz, now)
        self.submit(answers_for(quiz, tuple(wrong)), now)
        return self.record(labeled(quiz, wrong), now=now)

    def reload(self):
        """Each command of the tutor's is a separate run that reads the folder afresh."""
        self.state = store.load(self.home)

    def record_of(self, quiz_id):
        return store.load_quiz_record(self.home, quiz_id)

    def report_of(self, quiz_id):
        return self.read("quizzes/2026-12/%s.md" % quiz_id)


# --- Q6: a relabel, then an amendment ------------------------------------------------------

class RelabelThenAmend(Case):
    """A standard quiz, 8 of 10, with q9 and q10 wrong under two different labels."""

    def setUp(self):
        super().setUp()
        self.quiz_id = self.sit_labeled({"q9": "first_error", "q10": "second_error"})["quiz_id"]
        self.assertEqual(seen(self.row()["mistakes"]), [("first_error", 1), ("second_error", 1)])

    def test_the_relabeled_mistake_is_counted_once_after_another_question_is_amended(self):
        # Failed before the fix: corrected_error came out seen twice.
        self.amend(self.quiz_id, {"q9": RELABEL})
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1), ("second_error", 1)])
        reply = self.amend(self.quiz_id, {"q10": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(reply["score"]["correct"], 9)
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1)])
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertHealthy()

    def test_the_relabeled_mistake_goes_when_its_own_question_is_amended(self):
        # Failed before the fix: corrected_error stayed although q9 was now right.
        self.amend(self.quiz_id, {"q9": RELABEL})
        self.amend(self.quiz_id, {"q9": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(seen(self.row()["mistakes"]), [("second_error", 1)])

    def test_the_other_order_gives_the_same_mistakes(self):
        self.amend(self.quiz_id, {"q10": KEY_ERROR})
        self.amend(self.quiz_id, {"q9": RELABEL}, now=later(minutes=40))
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1)])

    def test_a_relabel_moves_the_answer_on_the_row_and_leaves_the_records_copies_alone(self):
        # C301: this was test_the_quiz_record_keeps_the_mistakes_as_the_row_holds_them, which
        # pinned a relabel editing the record's "after" copy, so that a later correction could
        # subtract it from the row. Each kept mistake now names its quiz and question, and a
        # correction takes those off the row itself (the two tests above).
        copies = {key: self.record_of(self.quiz_id)[key]["mistakes"] for key in ("before", "after")}
        self.amend(self.quiz_id, {"q9": RELABEL})
        record = self.record_of(self.quiz_id)
        self.assertEqual({key: record[key]["mistakes"] for key in ("before", "after")}, copies)
        self.assertEqual(sorted(record["relabeled"]["q9"]), ["at", "reason", "was"])
        self.assertEqual([(mistake["pattern"], mistake["source"]) for mistake in self.row()["mistakes"]],
                         [("corrected_error", {"quiz": self.quiz_id, "q": "q9"}),
                          ("second_error", {"quiz": self.quiz_id, "q": "q10"})])

    def test_a_pattern_noted_again_since_the_quiz_is_not_counted_twice(self):
        # Failed before the fix: first_error came out seen three times (two is right).
        row = self.row()
        noted = {"date": TODAY, "q": "Project: Order Matters", "a": "(project work)",
                 "correct": "(see feedback)", "pattern": "first_error"}
        row["mistakes"] = store.merge_mistakes([noted], row["mistakes"])     # as a project review does
        store.set_row(self.state, FIRST, row)
        store.commit(self.home, self.state, "project_record", {"project": "alg_proj_01"}, later(minutes=20))
        self.assertEqual(seen(self.row()["mistakes"]), [("first_error", 2), ("second_error", 1)])
        self.amend(self.quiz_id, {"q10": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(seen(self.row()["mistakes"]), [("first_error", 2)])

    def test_a_mistake_noted_since_under_another_pattern_is_kept(self):
        row = self.row()
        noted = {"date": TODAY, "q": "Project: Order Matters", "a": "(project work)",
                 "correct": "(see feedback)", "pattern": "project_error"}
        row["mistakes"] = store.merge_mistakes([noted], row["mistakes"])
        store.set_row(self.state, FIRST, row)
        store.commit(self.home, self.state, "project_record", {"project": "alg_proj_01"}, later(minutes=20))
        self.amend(self.quiz_id, {"q9": KEY_ERROR, "q10": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(seen(self.row()["mistakes"]), [("project_error", 1)])


class MistakesFromBeforeTheQuiz(Case):
    """What a row held before the quiz that is amended."""

    def test_a_sighting_that_a_relabel_of_an_earlier_quiz_moved_away_does_not_come_back(self):
        # Failed before the fix: first_error came out seen twice after the amendment.
        first = self.sit_labeled({"q9": "first_error"})
        review = self.sit_labeled({"q1": "first_error", "q2": "second_error"}, kind="review",
                                  quiz=choice_quiz("V 122", 5), now=later(days=1))
        self.assertEqual(dict(seen(self.row()["mistakes"])), {"first_error": 2, "second_error": 1})
        self.amend(first["quiz_id"], {"q9": RELABEL}, now=later(days=1, hours=1))
        self.assertEqual(dict(seen(self.row()["mistakes"])),
                         {"corrected_error": 1, "first_error": 1, "second_error": 1})
        self.amend(review["quiz_id"], {"q2": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertEqual(dict(seen(self.row()["mistakes"])), {"corrected_error": 1, "first_error": 1})
        self.assertHealthy()

    def relabeled_then_a_later_quiz(self):
        """A quiz with one mistake, a later quiz with two under other labels, then the first
        quiz's mistake relabeled. Returns the later quiz's id."""
        first = self.sit_labeled({"q9": "first_error"})
        review = self.sit_labeled({"q1": "second_error", "q2": "third_error"}, kind="review",
                                  quiz=choice_quiz("V 122", 5), now=later(days=1))
        self.amend(first["quiz_id"], {"q9": RELABEL}, now=later(days=1, hours=1))
        self.assertEqual(seen(self.row()["mistakes"]),
                         [("second_error", 1), ("third_error", 1), ("corrected_error", 1)])
        self.first_id = first["quiz_id"]
        return review["quiz_id"]

    def test_a_withdrawn_label_does_not_come_back_after_two_separate_corrections(self):
        # C045. Failed before the fix: the second correction put first_error back, the label
        # the relabel had withdrawn, and dropped corrected_error.
        review = self.relabeled_then_a_later_quiz()
        self.amend(review, {"q1": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertEqual(seen(self.row()["mistakes"]), [("third_error", 1), ("corrected_error", 1)])
        self.assertEqual(seen(self.record_of(review)["before"]["mistakes"]), [("corrected_error", 1)],
                         "the record's copy from before the quiz is the row without the quiz, as it stands")
        self.amend(review, {"q2": KEY_ERROR}, now=later(days=1, hours=3))
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1)])
        self.assertEqual(self.record_of(self.first_id)["results"][8]["pattern"], "corrected_error",
                         "the row and the first quiz's own record agree")
        self.assertHealthy()

    def test_both_corrections_in_one_command_give_the_same_mistakes(self):
        review = self.relabeled_then_a_later_quiz()
        self.amend(review, {"q1": KEY_ERROR, "q2": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1)])

    def test_a_mistake_a_project_review_noted_stays_after_two_separate_corrections(self):
        # C045. Failed before the fix: the second correction left the row with no mistake.
        quiz_id = self.sit_labeled({"q9": "first_error", "q10": "second_error"})["quiz_id"]
        row = self.row()
        noted = {"date": TODAY, "q": "Project: Order Matters", "a": "(project work)",
                 "correct": "(see feedback)", "pattern": "project_error"}
        row["mistakes"] = store.merge_mistakes([noted], row["mistakes"])     # as a project review does
        store.set_row(self.state, FIRST, row)
        store.commit(self.home, self.state, "project_record", {"project": "alg_proj_01"}, later(minutes=20))
        self.amend(quiz_id, {"q9": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(seen(self.row()["mistakes"]), [("second_error", 1), ("project_error", 1)])
        self.amend(quiz_id, {"q10": KEY_ERROR}, now=later(minutes=50))
        self.assertEqual(self.row()["mistakes"], [noted])
        self.assertHealthy()

    def test_an_earlier_answer_under_the_same_label_is_shown_again_where_it_stood(self):
        # C301: the later quiz's answer became the label's example and moved the entry to the
        # front. The entry names both answers, so the correction takes off the later quiz's
        # alone, and the row is exactly what it was before that quiz.
        first = self.sit_labeled({"q9": "first_error", "q10": "second_error"})["quiz_id"]
        before = self.row()["mistakes"]
        self.assertEqual(seen(before), [("first_error", 1), ("second_error", 1)])
        review = self.sit_labeled({"q1": "second_error"}, kind="review", quiz=choice_quiz("V 122", 5),
                                  now=later(days=1))["quiz_id"]
        shared = self.row()["mistakes"][0]
        self.assertEqual((shared["pattern"], shared["count"], shared["q"], shared["source"], shared["also"]),
                         ("second_error", 2, "V 122 item 1", {"quiz": review, "q": "q1"},
                          [{"quiz": first, "q": "q10"}]))
        self.amend(review, {"q1": KEY_ERROR}, now=later(days=1, hours=1))
        self.assertEqual(self.row()["mistakes"], before)
        self.assertHealthy()

    def test_an_example_that_changed_since_the_quiz_is_the_one_shown_after_a_correction(self):
        # C301: the later quiz's copy of the row from before it shows q9 as the label's
        # example. q9 is relabeled since, and the row shows q10. Failed before the fix: the
        # correction of the later quiz put the entry back from its copy, found that q9 was no
        # longer counted, and left the label with no example, though the row showed one.
        first = self.sit_labeled({"q9": "first_error", "q10": "first_error"})["quiz_id"]
        review = self.sit_labeled({"q1": "second_error"}, kind="review", quiz=choice_quiz("V 122", 5),
                                  now=later(days=1))["quiz_id"]
        self.amend(first, {"q9": RELABEL}, now=later(days=1, hours=1))
        self.assertEqual(seen(self.row()["mistakes"]),
                         [("second_error", 1), ("corrected_error", 1), ("first_error", 1)])
        shown = self.row()["mistakes"][2]
        self.assertEqual((shown["q"], shown["source"]), ("A apply 10", {"quiz": first, "q": "q10"}))
        self.amend(review, {"q1": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1), ("first_error", 1)])
        self.assertEqual(self.row()["mistakes"][1], shown)
        self.assertHealthy()

    def test_mistakes_the_quiz_pushed_off_the_full_list_come_back(self):
        kept = [{"date": day(-3), "q": "An earlier question %d" % n, "a": "5", "correct": "7",
                 "pattern": "earlier_error_%d" % n} for n in range(1, C.MISTAKES_KEPT + 1)]
        self.set_rows({FIRST: {"mistakes": kept}})
        reply = self.sit_labeled({"q9": "first_error", "q10": "second_error"})
        self.assertEqual(seen(self.row()["mistakes"])[:2], [("first_error", 1), ("second_error", 1)])
        self.assertEqual(len(self.row()["mistakes"]), C.MISTAKES_KEPT)
        self.amend(reply["quiz_id"], {"q9": KEY_ERROR, "q10": KEY_ERROR})
        self.assertEqual(self.row()["mistakes"], kept)


class RelabelThenAmendOnACapstoneTestOut(Case):
    """A failed test-out on the Algebra capstone: q1 and q2 name alg_001 and are wrong under two
    labels, q3 (no concept named) is wrong under the first of them, and q4 is wrong too."""

    def setUp(self):
        super().setUp()
        quiz = choice_quiz("CT", 10, 2)
        quiz[0] = dict(quiz[0], concept_id=FIRST)
        quiz[1] = dict(quiz[1], concept_id=FIRST)
        reply = self.sit_labeled({"q1": "first_error", "q2": "second_error", "q3": "first_error",
                                  "q4": "fourth_error"}, cid=CAPSTONE, kind="testout", quiz=quiz)
        self.assertIs(reply["passed"], False)
        self.quiz_id = reply["quiz_id"]
        self.assertEqual(seen(self.row(FIRST)["mistakes"]), [("first_error", 1), ("second_error", 1)])

    def test_the_named_concepts_mistake_is_counted_once(self):
        # Failed before the fix: corrected_error came out seen twice on alg_001.
        self.amend(self.quiz_id, {"q1": RELABEL})
        # C301: the record's copy of the named concept's mistakes is no longer moved with the
        # relabel (two lines here pinned that). The row names the answer, under its new label.
        self.assertEqual([(mistake["pattern"], mistake["source"]) for mistake in self.row(FIRST)["mistakes"]],
                         [("corrected_error", {"quiz": self.quiz_id, "q": "q1"}),
                          ("second_error", {"quiz": self.quiz_id, "q": "q2"})])
        self.amend(self.quiz_id, {"q2": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(seen(self.row(FIRST)["mistakes"]), [("corrected_error", 1)])
        self.assertHealthy()

    def test_the_capstones_own_copy_is_left_alone(self):
        before = self.record_of(self.quiz_id)["after"]["mistakes"]
        self.amend(self.quiz_id, {"q1": RELABEL})
        self.assertEqual(self.record_of(self.quiz_id)["after"]["mistakes"], before)


class AMistakeThatACorrectionOfAnotherQuizTookOff(Case):
    """A failed test-out on the Algebra capstone whose q1 names alg_001 and is wrong, so that
    alg_001 keeps the mistake; then a quiz on alg_001 itself with two wrong answers; then
    the test-out's q1 is credited, which takes its mistake off alg_001."""

    def setUp(self):
        super().setUp()
        quiz = choice_quiz("CT", 10, 2)
        quiz[0] = dict(quiz[0], concept_id=FIRST)
        testout = self.sit_labeled({"q1": "first_error", "q2": "capstone_error", "q3": "capstone_error",
                                    "q4": "capstone_error"}, cid=CAPSTONE, kind="testout", quiz=quiz)
        self.assertIs(testout["passed"], False)
        self.quiz_id = self.sit_labeled({"q9": "second_error", "q10": "third_error"}, now=later(days=1))["quiz_id"]
        self.assertEqual(seen(self.row(FIRST)["mistakes"]),
                         [("second_error", 1), ("third_error", 1), ("first_error", 1)])
        reply = self.amend(testout["quiz_id"], {"q1": KEY_ERROR}, now=later(days=1, hours=1))
        self.assertIs(reply["passed"], False)
        self.assertEqual(seen(self.row(FIRST)["mistakes"]), [("second_error", 1), ("third_error", 1)])

    def test_it_does_not_come_back_after_two_separate_corrections_of_the_later_quiz(self):
        # C045, C301: the later quiz's copy of the row from before it still held first_error.
        # Without that copy being brought up to the row at the first correction, the second
        # one took first_error for a mistake the quiz had pushed off the list, and put it back.
        self.amend(self.quiz_id, {"q9": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertEqual(seen(self.row(FIRST)["mistakes"]), [("third_error", 1)])
        self.amend(self.quiz_id, {"q10": KEY_ERROR}, now=later(days=1, hours=3))
        self.assertEqual(self.row(FIRST)["mistakes"], [])
        self.assertHealthy()

    def test_nor_after_one_correction_of_both_questions(self):
        self.amend(self.quiz_id, {"q9": KEY_ERROR, "q10": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertEqual(self.row(FIRST)["mistakes"], [])


class ACorrectionOfATestOutThatPutNoMistakeOnTheConcept(Case):
    """A quiz on alg_001 with two wrong answers under one label; then a failed test-out on
    the Algebra capstone whose q1 names alg_001 and is right, so that the test-out keeps a
    copy of alg_001's mistakes and adds none; then the quiz's q9, the label's example, is
    credited, and the row shows q10."""

    def setUp(self):
        super().setUp()
        self.quiz_id = self.sit_labeled({"q9": "first_error", "q10": "first_error"})["quiz_id"]
        quiz = choice_quiz("CT", 10, 2)
        quiz[0] = dict(quiz[0], concept_id=FIRST)
        testout = self.sit_labeled({"q2": "capstone_error", "q3": "capstone_error", "q4": "capstone_error",
                                    "q5": "capstone_error"}, cid=CAPSTONE, kind="testout", quiz=quiz,
                                   now=later(days=1))
        self.assertIs(testout["passed"], False)
        self.testout_id = testout["quiz_id"]
        self.amend(self.quiz_id, {"q9": KEY_ERROR}, now=later(days=1, hours=1))
        (self.kept,) = self.row(FIRST)["mistakes"]
        self.assertEqual((self.kept["pattern"], self.kept["q"], self.kept["source"]),
                         ("first_error", "A apply 10", {"quiz": self.quiz_id, "q": "q10"}))

    def test_it_leaves_the_concepts_mistakes_as_they_are(self):
        # C301. Failed before the fix: the test-out's copy still showed q9 as the example,
        # and its correction left the label with no example at all.
        reply = self.amend(self.testout_id, {"q2": KEY_ERROR}, now=later(days=1, hours=2))
        self.assertIs(reply["passed"], False)
        self.assertEqual(self.row(FIRST)["mistakes"], [self.kept])
        self.assertHealthy()

    def test_nor_does_a_second_correction_of_it(self):
        self.amend(self.testout_id, {"q2": KEY_ERROR}, now=later(days=1, hours=2))
        self.amend(self.testout_id, {"q3": KEY_ERROR}, now=later(days=1, hours=3))
        self.assertEqual(self.row(FIRST)["mistakes"], [self.kept])


class RelabelThenAmendOnASheet(Case):
    """A mixed sheet over three concepts, with two wrong answers on the first of them."""

    def setUp(self):
        super().setUp()
        self.concepts = [FIRST, SECOND, "alg_003"]
        self.set_rows({cid: completed_row(due=day(0)) for cid in self.concepts})
        planned = quizflow.plan(self.home, self.state, CUR, "mixed", START)
        self.assertEqual([entry["id"] for entry in planned["concepts"]], self.concepts)
        quiz = sheet("MX", self.concepts, 3)
        self.new(None, "mixed", quiz)
        self.submit(answers_for(quiz, ("q1", "q2")))
        self.quiz_id = self.record(labeled(quiz, {"q1": "first_error", "q2": "second_error"}))["quiz_id"]

    def test_the_relabeled_mistake_is_counted_once(self):
        # Failed before the fix: corrected_error came out seen twice.
        self.amend(self.quiz_id, {"q1": RELABEL})
        self.amend(self.quiz_id, {"q2": KEY_ERROR}, now=later(minutes=40))
        self.assertEqual(seen(self.row(FIRST)["mistakes"]), [("corrected_error", 1)])


# --- Q7: an answer over the limit ----------------------------------------------------------

class LongAnswer(Case):
    """Both tests of a refusal failed before the fix: the answer was cut to the limit, without a
    word, and the cut text was judged and kept."""

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.new(quiz=self.quiz)
        self.long = "Step by step. " * 300 + "So the final answer is 10."      # the conclusion comes last
        self.assertGreater(len(self.long), C.ANSWER_MAX_CHARS)

    def test_submit_refuses_it_and_writes_nothing(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q8"] = self.long
        error = self.assertRefusedUnchanged("E_BAD_ANSWERS", self.submit, answers)
        for part in ("q8", str(len(self.long)), str(C.ANSWER_MAX_CHARS)):
            self.assertIn(part, error.message)
        self.assertIn("Nothing was saved", error.fix)
        self.assertIsNone(store.read_pending(self.home)["answers"], "the quiz still waits for its answers")

    def test_save_refuses_it_and_writes_nothing(self):
        error = self.assertRefusedUnchanged("E_BAD_ANSWERS", quizflow.save, self.home, self.state,
                                            {"answers": {"q8": self.long, "q1": "b"}}, START)
        self.assertIn("q8", error.message)
        self.assertNotIn("saved_answers", store.read_pending(self.home))

    def test_an_answer_of_exactly_the_limit_is_kept_whole(self):
        whole = "x" * (C.ANSWER_MAX_CHARS - 4) + " = 5"
        answers = answers_for(self.quiz)
        answers["answers"]["q8"] = "  " + whole + "\n"
        reply = self.submit(answers)
        self.assertEqual(reply["to_judge"][0]["learner_answer"], whole)
        recorded = self.record(judgments_for(self.quiz))
        self.assertEqual(self.record_of(recorded["quiz_id"])["answers"]["q8"], whole)


# --- Q8: the same question twice, and a capstone's test-out in few modules ---------------------

class RepeatedQuestion(Case):

    def test_a_quiz_with_one_question_twice_is_refused(self):
        # Failed before the fix: the quiz was accepted.
        quiz = standard_quiz()
        quiz[6] = copy.deepcopy(quiz[5])                    # q7 is q6 again
        error = self.assertRefusedUnchanged("E_BAD_QUIZ", self.new, FIRST, "standard", quiz)
        self.assertIn("q7 repeats q6 word for word", error.message)
        self.assertIsNone(store.read_pending(self.home))

    def test_spacing_and_the_order_of_the_options_do_not_hide_a_repeat(self):
        # Letter case is no longer ignored here: prompts that differ in the case of a symbol
        # (f and F) are two questions (tests/test_audit_review.py).
        quiz = choice_quiz("RQ", 8, 1)
        again = copy.deepcopy(quiz[2])
        again["prompt"] = "  " + again["prompt"].replace(" ", "   ")
        again["options"].reverse()
        quiz[4] = again
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, FIRST, "testout", quiz)
        self.assertIn("q5 repeats q3 word for word", error.message)

    def test_one_question_ten_times_cannot_place_a_subject(self):
        # Failed before the fix: accepted, and ten right answers placed the whole subject.
        quiz = [mc("The only question", transfer=True, concept_id=FIRST) for _ in range(10)]
        error = self.assertRefusedUnchanged("E_BAD_QUIZ", self.new, CAPSTONE, "testout", quiz)
        self.assertIn("The quiz has 9 problem(s)", error.message)
        self.assertIn("q10 repeats q1 word for word", error.message)

    def test_a_prompt_used_again_with_other_options_is_another_question(self):
        quiz = choice_quiz("RQ", 8, 1)
        other = copy.deepcopy(quiz[2])
        other["options"][2]["text"] = "a choice of its own"
        quiz[4] = other
        self.assertEqual(self.new(FIRST, "testout", quiz)["n"], 8)

    def test_a_quiz_recorded_before_the_check_is_still_carried_by_a_replay(self):
        quiz = standard_quiz()
        quiz[6] = copy.deepcopy(quiz[5])
        with store.replay_origin(START):
            reply = self.new(FIRST, "standard", quiz, later(minutes=5))
        self.assertEqual(reply["n"], 10)
        self.assertEqual(reply["warnings"], ["q7 repeats q6 word for word: every question of a quiz must be "
                                             "a different question"])


class CapstoneTestOutCoverage(Case):
    """Warnings only: none of these quizzes is refused. Before the fix none drew a warning."""

    def start(self, quiz, cid=CAPSTONE):
        # C398: every question built here has its right option at "b", which draws a warning
        # of its own; it must be there, and these tests are about the others.
        return apart_from_same_place(self.new(cid, "testout", quiz)["warnings"], len(quiz))

    def test_questions_that_name_no_concept_are_warned_about(self):
        quiz = tagged(choice_quiz("CV", 10, 2))
        for index in (3, 7):
            del quiz[index]["concept_id"]
        warnings = self.start(quiz)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('q4 and q8 name no "concept_id"', warnings[0])

    def test_a_test_out_with_no_concept_named_at_all_gets_that_one_warning(self):
        warnings = self.start(choice_quiz("CV", 10, 2))
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('name no "concept_id"', warnings[0])

    def test_questions_in_one_module_of_three_are_warned_about(self):
        warnings = self.start(tagged(choice_quiz("CV", 10, 2), ("alg_001", "alg_002", "alg_003")))
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("sit in 1 of the subject's 3 modules", warnings[0])
        self.assertIn("spread the questions across more of its modules", warnings[0])

    def test_a_fair_spread_draws_no_warning(self):
        self.assertEqual(self.start(tagged(choice_quiz("CV", 10, 2))), [])
        quizflow.discard(self.home, self.state, START)
        self.assertEqual(self.start(tagged(choice_quiz("CW", 10, 2), ("alg_001", "alg_006"))), [],
                         "two modules of three is not very few")

    def test_a_test_out_on_one_concept_is_not_measured_this_way(self):
        self.assertEqual(self.start(choice_quiz("CV", 8, 2), TESTOUT_TARGET), [])


class CapstoneTestOutCoverageOnTheShippedCurriculum(Case):
    """Algebra as shipped has more modules than a test-out has questions: half of what ten
    questions can reach is five modules."""

    cur = curriculum.default()

    def quiz_over(self, n_modules, tag):
        capstone = self.cur.capstone("algebra")
        modules = []
        for cid in self.cur.domain_concepts("algebra"):
            module = self.cur.meta(cid)["module"]
            if cid != capstone and module not in [seen_module for seen_module, _ in modules]:
                modules.append((module, cid))
        self.assertGreater(len(modules), 10)
        return capstone, tagged(choice_quiz(tag, 10, 2), [cid for _, cid in modules[:n_modules]])

    def test_four_modules_are_very_few_and_five_are_not(self):
        capstone, quiz = self.quiz_over(4, "SC 41")
        warnings = apart_from_same_place(self.new(capstone, "testout", quiz)["warnings"], 10)   # C398
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("sit in 4 of the subject's", warnings[0])
        quizflow.discard(self.home, self.state, START)
        capstone, quiz = self.quiz_over(5, "SC 52")
        self.assertEqual(self.new(capstone, "testout", quiz)["warnings"], [same_place(10)])


# --- Q9: what a second submit is for ---------------------------------------------------------

class SecondSubmit(Case):

    def test_the_instructions_say_what_a_second_submit_is_for(self):
        # Failed before the change: the instructions did not say it.
        path = os.path.join(os.path.dirname(_paths.SCRIPTS_DIR), "references", "quizzes.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("A second `quiz submit` replaces the answers, and it is only for your own transcription "
                      "mistakes", text)
        self.assertIn("never for an answer the learner changes after anything has been said", text)

    def test_the_engine_still_takes_a_second_submit(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",)))
        self.submit(answers_for(quiz))
        self.assertEqual(self.record(judgments_for(quiz))["score"]["correct"], 10)


# --- S8, S8a, S8c, S8d: the files of an amendment could not be written ----------------------------

class TwoFolders(Case):
    """The same steps in two folders: the test's own, where a file cannot be written and the
    command is sent again, and a control folder where nothing fails. The clock is passed in,
    so the two end with the same quiz ids and can be compared file by file."""

    AMEND_AT = later(minutes=10)
    AGAIN_AT = later(minutes=25)

    def sitting(self):
        """The quiz that is amended. Returns its record reply."""
        raise NotImplementedError

    def setUp(self):
        super().setUp()
        self.quiz_id = self.sitting()["quiz_id"]
        mine = (self.home, self.state)
        self.home = os.path.join(self.tmp, "Control", "Etta")
        store.init_home(self.home, self.settings, {"target": "astrophysics"}, START)
        self.state = store.load(self.home)
        self.state["onboarding"] = {"complete": True, "placement": None}
        store.commit(self.home, self.state, "test_setup", {}, START)
        self.assertEqual(self.sitting()["quiz_id"], self.quiz_id)
        self.control_home = self.home
        self.home, self.state = mine
        self.assertEqual(tree(self.home), tree(self.control_home))

    def in_control(self, changes, now=None):
        """The amendment in the control folder, where nothing fails (a run of its own, which
        reads the folder afresh). Returns its reply."""
        return quizflow.amend(self.control_home, store.load(self.control_home), self.cur, self.quiz_id,
                              changes, now or self.AMEND_AT)

    def fails(self, changes, *endings):
        """The amendment in this folder (a run of its own), with the files ending in `endings`
        unwritable."""
        self.reload()
        with unwritable(*endings):
            error = self.assertRaisesCode("E_WRITE_FAILED", self.amend, self.quiz_id, changes, self.AMEND_AT)
        self.reload()
        return error

    def again(self, changes):
        """The same command sent again, later, as the error asks."""
        self.reload()
        reply = self.amend(self.quiz_id, changes, self.AGAIN_AT)
        self.reload()
        return reply

    def assertSameAsControl(self, reply=None, expected=None):
        """Every file in the folder is byte for byte the control folder's, and the reply to the
        repeated command is the reply the amendment earned."""
        self.assertEqual(tree(self.home), tree(self.control_home))
        if reply is not None:
            passing = ("dirty", "saved_earlier", "minutes_today", "goal_met")
            self.assertEqual({key: value for key, value in reply.items() if key not in passing},
                             {key: value for key, value in expected.items() if key not in passing})
            self.assertEqual(reply["saved_earlier"], clock.iso(self.AMEND_AT))
            self.assertEqual(sorted(reply["dirty"]), ["quizzes/2026-12/%s.json" % self.quiz_id,
                                                      "quizzes/2026-12/%s.md" % self.quiz_id])

    def doctor(self):
        code, out = etta.run(["--home", self.home, "--now", replay_support.iso(later(hours=3)), "doctor"])
        self.assertEqual(code, 0, out)
        return out


class FailedTestOutAmendedIntoAPass(TwoFolders):
    """A test-out on alg_010 with seven unstarted prerequisites: 6 of 8, q7 and q8 wrong under
    one label. Amending q7 makes it a pass that places the prerequisites."""

    CHANGE = {"q7": KEY_ERROR}

    def sitting(self):
        return self.sit_labeled({"q7": "sign_slip", "q8": "sign_slip"}, cid=TESTOUT_TARGET, kind="testout",
                                quiz=choice_quiz("FT", 8, 2))

    def test_the_record_file_fails_and_the_repeat_finishes_the_file_step(self):
        # Failed before the fix: the repeat graded and logged the amendment a second time.
        expected = self.in_control(self.CHANGE)
        self.assertIs(expected["passed"], True)
        self.assertEqual(expected["seeded"], 7)
        self.fails(self.CHANGE, self.quiz_id + ".json")
        # The change is saved; the quiz's record file still shows the earlier result.
        self.assertEqual(self.row(TESTOUT_TARGET)["attempts"], 1)
        self.assertEqual(self.record_of(self.quiz_id)["score"]["correct"], 6)
        self.assertEqual(len(self.events("quiz_amend")), 1)
        reply = self.again(self.CHANGE)
        self.assertEqual(len(self.events("quiz_amend")), 1, "nothing is logged a second time")
        self.assertSameAsControl(reply, expected)
        record = self.record_of(self.quiz_id)
        self.assertEqual((record["score"]["correct"], record["passed"], len(record["seeded"])), (7, True, 7))
        self.assertEqual(record["credited"], {"n": 7, "by_domain": {"algebra": 7}})
        self.assertTrue(record["xp"] and record["badges"], "what the amendment earned is in the record")
        self.assertEqual(record["amended"]["q7"]["at"], clock.iso(self.AMEND_AT), "when it was saved")
        self.assertIn("7 of 8", self.report_of(self.quiz_id))
        self.assertHealthy()

    def test_the_shared_mistake_is_not_counted_twice(self):
        # Failed before the fix: sign_slip ended seen twice (q8 alone still shows it).
        self.fails(self.CHANGE, self.quiz_id + ".json")
        self.again(self.CHANGE)
        self.assertEqual(seen(self.row(TESTOUT_TARGET)["mistakes"]), [("sign_slip", 1)])

    def test_the_report_fails_and_the_repeat_writes_both_files(self):
        # Failed before the fix: the record was written first, so the repeat was refused
        # (E_ALREADY_AMENDED) and the report stayed at 6 of 8 for good.
        expected = self.in_control(self.CHANGE)
        self.fails(self.CHANGE, self.quiz_id + ".md")
        self.assertEqual(self.record_of(self.quiz_id)["score"]["correct"], 6, "the record waits for the report")
        self.assertIn("6 of 8", self.report_of(self.quiz_id))
        reply = self.again(self.CHANGE)
        self.assertSameAsControl(reply, expected)
        self.assertIn("7 of 8", self.report_of(self.quiz_id))
        self.assertEqual(len(self.events("quiz_amend")), 1)

    def test_the_state_file_fails_after_the_history_line(self):
        # Failed before the fix: the next load took the amendment from the history, and the
        # repeat then graded and logged it again.
        expected = self.in_control(self.CHANGE)
        self.fails(self.CHANGE, os.sep + "state.json")
        self.assertEqual(self.state.get("_recovered_from"), "history-tail")
        self.assertEqual(self.row(TESTOUT_TARGET)["attempts"], 1)
        reply = self.again(self.CHANGE)
        self.assertEqual(len(self.events("quiz_amend")), 1)
        for name in (".json", ".md"):
            rel = os.path.join("quizzes", "2026-12", self.quiz_id + name)
            self.assertEqual(tree(self.home)[rel], tree(self.control_home)[rel])
        self.assertEqual(reply["seeded"], expected["seeded"])
        self.assertEqual(reply["say"], expected["say"])
        self.assertEqual(self.state["concepts"], store.load(self.control_home)["concepts"])

    def test_another_change_is_refused_until_the_saved_one_is_finished(self):
        self.fails(self.CHANGE, self.quiz_id + ".json")
        for other in ({"q8": KEY_ERROR}, {"q7": KEY_ERROR, "q8": KEY_ERROR}, {"q8": RELABEL}):
            error = self.assertRefusedUnchanged("E_BAD_AMEND", self.amend, self.quiz_id, other, self.AGAIN_AT)
            self.assertIn("was saved at %s (q7, basis key_error; the result became 7 of 8, 88%%)"
                          % clock.iso(self.AMEND_AT), error.message)
            self.assertIn("Send that same correction again first", error.fix)
        # The same question with another result is not the saved change either.
        self.assertRefusedUnchanged("E_BAD_AMEND", self.amend, self.quiz_id, {"q7": {"basis": "repeat"}},
                                    self.AGAIN_AT)
        self.again(self.CHANGE)
        self.amend(self.quiz_id, {"q8": KEY_ERROR}, later(minutes=40))
        self.assertEqual(self.record_of(self.quiz_id)["score"]["correct"], 8)
        self.assertEqual(len(self.events("quiz_amend")), 2)

    def test_review_shows_no_score_until_the_repeat(self):
        # C453. Failed before the fix: it showed 6 of 8, with the correction already saved.
        self.assertEqual(quizflow.review(self.home, self.quiz_id)["score"]["correct"], 6)
        self.fails(self.CHANGE, self.quiz_id + ".json")
        error = self.assertRaisesCode("E_BAD_AMEND", quizflow.review, self.home, self.quiz_id)
        self.assertIn("Send that same correction again first", error.fix)
        self.again(self.CHANGE)
        self.assertEqual(quizflow.review(self.home, self.quiz_id)["score"]["correct"], 7)

    def test_doctor_lists_the_quiz_until_the_repeat(self):
        # Failed before the fix: doctor said healthy with the record file behind.
        self.assertTrue(self.doctor()["healthy"])
        self.fails(self.CHANGE, self.quiz_id + ".json")
        out = self.doctor()
        self.assertIs(out["healthy"], False)
        behind = out["home"]["quiz_files_behind"]
        self.assertEqual(behind["count"], 1)
        self.assertEqual(behind["quizzes"], [{"quiz_id": self.quiz_id, "questions": ["q7"],
                                              "change": "correction", "saved_at": clock.iso(self.AMEND_AT)}])
        self.assertIn("Send the same quiz amend again", behind["note"])
        self.again(self.CHANGE)
        out = self.doctor()
        self.assertTrue(out["healthy"], out)
        self.assertNotIn("quiz_files_behind", out["home"])

    def test_doctor_raises_no_alarm_for_a_quiz_whose_record_is_not_in_the_folder(self):
        # A working copy holds only the quiz records it needs.
        self.reload()
        self.amend(self.quiz_id, self.CHANGE, self.AMEND_AT)
        for name in (".json", ".md"):
            os.remove(os.path.join(self.home, "quizzes", "2026-12", self.quiz_id + name))
        out = self.doctor()
        self.assertTrue(out["healthy"], out)
        self.assertNotIn("quiz_files_behind", out["home"])

    def test_a_working_copy_with_part_of_the_history_writes_the_files_and_saves_nothing_twice(self):
        # The history does not reach back to the amendment's starting point, so the state as
        # it stood before it cannot be rebuilt. The state as it stands already holds the
        # amendment: the files are worked out from a copy of it, and nothing is saved again.
        self.fails(self.CHANGE, self.quiz_id + ".json")
        state_then, row_then = self.saved(), self.row(TESTOUT_TARGET)
        with mock.patch.object(store, "state_before", lambda home, seq: None):
            reply = self.again(self.CHANGE)
        self.assertEqual(reply["saved_earlier"], clock.iso(self.AMEND_AT))
        self.assertEqual(len(self.events("quiz_amend")), 1)
        self.assertEqual(self.saved(), state_then)
        record = self.record_of(self.quiz_id)
        self.assertEqual(record["score"]["correct"], 7)
        self.assertEqual(sorted(record["amended"]), ["q7"])
        self.assertEqual(record["after"], row_then, "the record's copy of the row is the row as it was saved")
        self.assertEqual(seen(self.row(TESTOUT_TARGET)["mistakes"]), [("sign_slip", 1)])
        self.assertTrue(self.doctor()["healthy"])


class FailedSubjectTestOutAmendedIntoAPass(TwoFolders):
    """A test-out on the Algebra capstone, 7 of 10, every question naming its concept. Amending
    q1 makes it a pass that places the whole subject."""

    CHANGE = {"q1": KEY_ERROR}

    def sitting(self):
        return self.sit_labeled({"q1": "sign_slip", "q2": "sign_slip", "q4": "sign_slip"}, cid=CAPSTONE,
                                kind="testout", quiz=tagged(choice_quiz("SU", 10, 2)))

    def test_the_repeat_writes_the_record_of_the_subject_pass(self):
        # Failed before the fix: a second event, and a record without what the pass credited.
        expected = self.in_control(self.CHANGE)
        self.assertIs(expected["passed"], True)
        # Twelve topics, less the two whose questions are still wrong (q2 and q4).
        self.assertEqual(expected["credited"]["n"], 10)
        self.fails(self.CHANGE, self.quiz_id + ".json")
        reply = self.again(self.CHANGE)
        self.assertEqual(len(self.events("quiz_amend")), 1)
        self.assertSameAsControl(reply, expected)
        record = self.record_of(self.quiz_id)
        self.assertEqual(record["subject_credit"], "algebra")
        self.assertEqual(record["credited"], expected["credited"])
        # alg_001 was named by q1 (now right) and q4 (still wrong): one sighting is kept there.
        self.assertEqual(seen(record["tagged"][FIRST]["after"]), [("sign_slip", 1)])
        self.assertEqual(seen(self.row(FIRST)["mistakes"]), [("sign_slip", 1)])
        self.assertHealthy()

    def test_a_later_amendment_starts_from_the_finished_record(self):
        self.in_control(self.CHANGE)
        self.in_control({"q4": KEY_ERROR}, later(minutes=40))
        self.fails(self.CHANGE, self.quiz_id + ".json")
        self.again(self.CHANGE)
        self.amend(self.quiz_id, {"q4": KEY_ERROR}, later(minutes=40))
        self.assertEqual(tree(self.home), tree(self.control_home))
        self.reload()
        self.assertEqual(self.row(FIRST)["mistakes"], [])


class PassAmendedIntoAFail(TwoFolders):
    """A passed test-out on alg_010, 8 of 10, that a repeated question brings under the pass."""

    CHANGE = {"q3": REPEAT}

    def sitting(self):
        return self.sit_labeled({"q9": "sign_slip", "q10": "sign_slip"}, cid=TESTOUT_TARGET, kind="testout",
                                quiz=choice_quiz("PF", 10, 2))

    def test_the_repeat_writes_the_record_of_the_pass_taken_back(self):
        # Failed before the fix: the repeat was refused as too late (the pass was already taken
        # back in the state), so the record file said "passed" for good.
        expected = self.in_control(self.CHANGE)
        self.assertEqual(expected["taken_back"], {"n": 7, "kept": 0})
        self.fails(self.CHANGE, self.quiz_id + ".json")
        self.assertIs(self.record_of(self.quiz_id)["passed"], True)
        reply = self.again(self.CHANGE)
        self.assertSameAsControl(reply, expected)
        record = self.record_of(self.quiz_id)
        self.assertIs(record["passed"], False)
        self.assertNotIn("credited", record)
        self.assertEqual(len(self.events("quiz_amend")), 1)
        self.assertHealthy()


class StandardQuizAmended(TwoFolders):
    """A standard quiz, 7 of 10 (a fail), with three wrong answers under one label."""

    CHANGE = {"q9": KEY_ERROR}

    def sitting(self):
        return self.sit_labeled({"q1": "sign_slip", "q9": "sign_slip", "q10": "sign_slip"})

    def test_the_repeat_finishes_the_file_step(self):
        expected = self.in_control(self.CHANGE)
        self.fails(self.CHANGE, self.quiz_id + ".json")
        reply = self.again(self.CHANGE)
        self.assertSameAsControl(reply, expected)
        self.assertEqual(seen(self.row()["mistakes"]), [("sign_slip", 2)])
        self.assertEqual(len(self.events("quiz_amend")), 1)

    def test_a_relabel_whose_files_failed_is_finished_without_moving_a_second_sighting(self):
        # Failed before the fix: the repeat moved a second sighting and logged a second event.
        change = {"q9": RELABEL}
        expected = self.in_control(change)
        self.fails(change, self.quiz_id + ".json")
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1), ("sign_slip", 2)])
        self.assertEqual(self.doctor()["home"]["quiz_files_behind"]["quizzes"][0]["change"], "relabel")
        error = self.assertRefusedUnchanged("E_BAD_AMEND", self.amend, self.quiz_id, {"q1": RELABEL},
                                            self.AGAIN_AT)
        self.assertIn("(q9, relabeled as corrected_error)", error.message)
        self.assertRefusedUnchanged("E_BAD_AMEND", self.amend, self.quiz_id, {"q9": KEY_ERROR}, self.AGAIN_AT)
        reply = self.again(change)
        self.assertEqual(len(self.events("quiz_relabel")), 1)
        self.assertEqual(tree(self.home), tree(self.control_home))
        self.assertEqual(reply["relabeled"], expected["relabeled"])
        self.assertEqual(reply["review"], expected["review"])
        self.assertEqual(reply["saved_earlier"], clock.iso(self.AMEND_AT))
        self.assertEqual(seen(self.row()["mistakes"]), [("corrected_error", 1), ("sign_slip", 2)])
        self.assertTrue(self.doctor()["healthy"])

    def test_a_relabel_whose_report_failed_is_finished_too(self):
        change = {"q9": RELABEL}
        self.in_control(change)
        self.fails(change, self.quiz_id + ".md")
        self.assertNotIn("relabeled", self.record_of(self.quiz_id))
        self.again(change)
        self.assertEqual(tree(self.home), tree(self.control_home))


class MixedSheetAmended(TwoFolders):
    """A mixed sheet over three concepts, with one wrong answer on each of the first two."""

    CHANGE = {"q1": KEY_ERROR}

    def sitting(self):
        concepts = [FIRST, SECOND, "alg_003"]
        self.set_rows({cid: completed_row(due=day(0)) for cid in concepts})
        quizflow.plan(self.home, self.state, CUR, "mixed", START)
        quiz = sheet("MS", concepts, 3)
        self.new(None, "mixed", quiz)
        self.submit(answers_for(quiz, ("q1", "q4")))
        return self.record(labeled(quiz, {"q1": "sign_slip", "q4": "sign_slip"}))

    def test_the_repeat_finishes_the_file_step(self):
        expected = self.in_control(self.CHANGE)
        self.fails(self.CHANGE, self.quiz_id + ".json")
        reply = self.again(self.CHANGE)
        self.assertSameAsControl(reply, expected)
        self.assertEqual(len(self.events("quiz_amend")), 1)


class RecordingAQuizWhenAFileFails(Case):
    """`quiz record` writes its files before it saves, so a failed write leaves nothing behind
    that the repeat does not put right; the report now goes first there too."""

    def test_a_failed_record_file_is_recorded_again_in_full(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        quiz_id = store.read_pending(self.home)["quiz_id"]
        with unwritable(quiz_id + ".json"):
            self.assertRaisesCode("E_WRITE_FAILED", self.record, judgments_for(quiz))
        self.assertEqual(self.events("quiz_record"), [])
        self.reload()
        reply = self.record(judgments_for(quiz))
        self.assertEqual(reply["quiz_id"], quiz_id)
        self.assertEqual(self.record_of(quiz_id)["score"]["correct"], 10)
        self.assertIn("10 of 10", self.report_of(quiz_id))
        self.assertHealthy()


class CorrectingAQuizWhoseRecordingWasNotSaved(Case):
    """C044: `quiz record` writes the quiz's files and then saves. When that save fails, the
    record file is in the folder while the quiz still waits to be recorded. Neither a
    correction nor a relabel is taken on such a file: before the fix a correction could
    turn a failed test-out into a pass that the history never recorded."""

    def not_saved(self, cid, kind, quiz, wrong):
        """Sit `quiz` up to a `quiz record` whose save fails after its files are written.
        Returns (the quiz's id, the judgments to send again)."""
        self.new(cid, kind, quiz)
        self.submit(answers_for(quiz, wrong))
        quiz_id = store.read_pending(self.home)["quiz_id"]
        judgments = judgments_for(quiz, wrong)
        with mock.patch.object(store, "_append_line", side_effect=OSError("simulated: the disk is full")):
            self.assertRaisesCode("E_WRITE_FAILED", self.record, judgments)
        self.reload()
        self.assertTrue(self.exists("quizzes/2026-12/%s.json" % quiz_id), "the stray record file")
        self.assertEqual(quizflow.status(self.home, self.state, START)["phase"], "awaiting_judgment")
        return quiz_id, judgments

    def assertNotTaken(self, quiz_id, changes):
        before = tree(self.home)
        error = self.assertRaisesCode("E_BAD_AMEND", self.amend, quiz_id, changes)
        self.assertIn("was not saved", error.message)
        self.assertIn("quiz record", error.fix)
        # C453. Failed before the fix: `quiz review` showed the score that was never saved.
        error = self.assertRaisesCode("E_BAD_AMEND", quizflow.review, self.home, quiz_id)
        self.assertIn("quiz record", error.fix)
        self.assertEqual(tree(self.home), before)
        self.reload()

    def test_a_failed_test_out_is_recorded_before_it_can_be_corrected(self):
        quiz = choice_quiz("T", 8, 2)
        quiz_id, judgments = self.not_saved(TESTOUT_TARGET, "testout", quiz, ("q1", "q2"))
        self.assertNotTaken(quiz_id, {"q1": KEY_ERROR})
        self.assertNotTaken(quiz_id, {"q2": RELABEL})
        self.assertEqual(self.row(TESTOUT_TARGET)["attempts"], 0)
        reply = self.record(judgments)
        self.assertIs(reply["passed"], False)
        self.reload()
        reply = self.amend(quiz_id, {"q1": KEY_ERROR}, now=later(minutes=5))
        self.assertIs(reply["passed"], True)
        self.assertEqual([event["type"] for event in self.events()][-2:], ["testout_failed", "quiz_amend"])
        self.assertHealthy()

    def test_a_standard_quiz_is_recorded_before_a_mistake_on_it_can_be_relabeled(self):
        quiz = standard_quiz()
        quiz_id, judgments = self.not_saved(FIRST, "standard", quiz, ("q9", "q10"))
        self.assertNotTaken(quiz_id, {"q9": RELABEL})
        self.assertNotTaken(quiz_id, {"q9": KEY_ERROR})
        self.assertEqual(self.record(judgments)["score"]["correct"], 8)
        self.reload()
        self.assertEqual(self.amend(quiz_id, {"q9": RELABEL}, now=later(minutes=5))["relabeled"], ["q9"])
        self.assertEqual(len(self.events("quiz_relabel")), 1)
        self.assertEqual(quizflow.records_behind(self.home), [])
        self.assertHealthy()

    def test_a_copy_left_over_from_a_recorded_quiz_does_not_stand_in_the_way(self):
        # The quiz reached the record and only its copy in progress could not be removed:
        # that quiz is recorded, and is corrected as any other.
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, ("q9",)))
        pending = store.read_pending(self.home)
        quiz_id = self.record(judgments_for(quiz, ("q9",)))["quiz_id"]
        store.write_pending(self.home, pending)
        self.reload()
        self.assertEqual(self.amend(quiz_id, {"q9": KEY_ERROR}, now=later(minutes=5))["score"]["correct"], 10)
        # Nor once a later quiz is the concept's last one (C453).
        store.set_row(self.state, FIRST, dict(self.row(), last_quiz="q-20261221-170000-alg_001",
                                              quiz_ids=["q-20261221-170000-alg_001", quiz_id]))
        store.commit(self.home, self.state, "test_setup", {}, later(minutes=6))
        self.assertEqual(quizflow.review(self.home, quiz_id)["score"]["correct"], 10)


class ReplayAfterARepeatedAmendment(replay_support.ReplayCase):
    """A sitting set aside holds a quiz, its amendment whose record file could not be written,
    and the repeat. Replayed onto the newer record, the quiz and the one correction are
    carried and nothing is reported as not carried."""

    def test_the_correction_is_carried_once(self):
        # Failed before the fix: the repeat logged a second quiz_amend event, which the replay
        # then reported as a correction that "could not be added".
        at = replay_support.at
        change = {"q1": dict(KEY_ERROR)}
        quiz_id = self.mine.quiz(at(40), "alg_008", standard_quiz("MA"), wrong=("q1",))
        with unwritable(quiz_id + ".json"):
            with self.assertRaises(EttaError) as caught:
                self.mine.amend(at(45), quiz_id, change)
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        reply = self.mine.amend(at(46), quiz_id, change)
        self.assertEqual(reply["saved_earlier"], replay_support.iso(at(45)))
        self.assertEqual([event["type"] for event in self.mine.events()].count("quiz_amend"), 1)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz"], reply)
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual([event["type"] for event in self.replayed()],
                         ["quiz_new", "quiz_submit", "quiz_record", "quiz_amend"])
        self.assertHealthy()


# --- through the command line ----------------------------------------------------------------

class ThroughTheCommandLine(cli_support.CliCase):
    """The shipped curriculum, each command its own run of etta.py, and a real failure of the
    file system: a folder sits where the engine writes the quiz's report. (Each write goes
    through a temporary file with a new name every time, so no folder can be put in that
    file's way; the report is written before the record, so the record is not written either.)"""

    def test_an_amendment_whose_files_cannot_be_written(self):
        self.placed()
        cid = cli_support.FIRST
        quiz = choice_quiz("CL", 8, 2)
        quiz_file = self.write("quiz.json", quiz)
        # C325: the warning this quiz draws is accepted.
        quiz_id = self.etta("quiz", "new", "--accept-warnings", cid, "--kind", "testout", "--file", quiz_file)["quiz_id"]
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q7", "q8"))),
                  now=cli_support.at(5))
        self.etta("quiz", "record", "--file", self.write("judgments.json", labeled(quiz, {
            "q7": "sign_slip", "q8": "sign_slip"})), now=cli_support.at(7))
        record_path = os.path.join(self.home, "quizzes", "2026-12", quiz_id + ".json")
        change = self.write("change.json", {"q7": KEY_ERROR})
        report_path = record_path[:-len(".json")] + ".md"
        with open(record_path, "rb") as handle:
            record_before = handle.read()
        os.remove(report_path)
        os.makedirs(report_path)
        self.fails("E_WRITE_FAILED", "quiz", "amend", quiz_id, "--file", change, now=cli_support.at(10))
        os.rmdir(report_path)
        with open(record_path, "rb") as handle:
            self.assertEqual(handle.read(), record_before, "the record file is still the earlier one")
        self.assertEqual([name for name in os.listdir(os.path.dirname(record_path)) if name.endswith(".tmp")], [])
        doctor = self.etta("doctor", now=cli_support.at(11))
        self.assertIs(doctor["healthy"], False)
        self.assertEqual(doctor["home"]["quiz_files_behind"]["quizzes"][0]["quiz_id"], quiz_id)
        other = self.write("other.json", {"q8": KEY_ERROR})
        before = tree(self.home)
        refused = self.fails("E_BAD_AMEND", "quiz", "amend", quiz_id, "--file", other, now=cli_support.at(12))
        self.assertIn("(q7, basis key_error; the result became 7 of 8, 88%)", refused["message"])
        self.assertEqual(tree(self.home), before)
        reply = self.etta("quiz", "amend", quiz_id, "--file", change, now=cli_support.at(20))
        self.assertEqual((reply["score"]["correct"], reply["passed"]), (7, True))
        self.assertEqual(reply["saved_earlier"], cli_support.at(10))
        self.assertIn("xp", reply)
        with open(record_path, encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual((record["score"]["correct"], record["amended"]["q7"]["at"]), (7, cli_support.at(10)))
        events = [json.loads(line)["type"] for line in
                  self.read("history/2026-12/2026-12-21.jsonl").splitlines()]
        self.assertEqual(events.count("quiz_amend"), 1)
        self.assertEqual(seen(self.state()["concepts"][cid]["mistakes"]), [("sign_slip", 1)])
        self.assertTrue(self.etta("doctor", now=cli_support.at(30))["healthy"])
        self.assertTrue(self.etta("rebuild", now=cli_support.at(31))["identical"])

    def test_an_answer_over_the_limit(self):
        self.placed()
        quiz = standard_quiz()
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  cli_support.FIRST, "--kind", "standard", "--file", self.write("quiz.json", quiz))
        answers = answers_for(quiz)
        answers["answers"]["q8"] = "y" * (C.ANSWER_MAX_CHARS + 20)
        before = tree(self.home)
        refused = self.fails("E_BAD_ANSWERS", "quiz", "submit", "--file", self.write("answers.json", answers),
                             now=cli_support.at(5))
        self.assertIn("q8 is %d characters long" % (C.ANSWER_MAX_CHARS + 20), refused["message"])
        self.assertEqual(tree(self.home), before)

    def test_a_quiz_with_one_question_twice(self):
        self.placed()
        quiz = standard_quiz()
        quiz[2] = copy.deepcopy(quiz[1])
        before = tree(self.home)
        refused = self.fails("E_BAD_QUIZ", "quiz", "new", cli_support.FIRST, "--kind", "standard",
                             "--file", self.write("quiz.json", quiz))
        self.assertIn("q3 repeats q2 word for word", refused["message"])
        self.assertEqual(tree(self.home), before)


if __name__ == "__main__":
    unittest.main()
