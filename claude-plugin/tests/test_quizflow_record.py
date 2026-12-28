"""quizflow: recording a quiz - verdicts, mastery, the schedule, XP, the files written,
and the special kinds (review, retry, test-out, placement).

A quiz written fresh after another on the same concept carries a number of its own in
its tag ("B 102"): the support fixture gives every multiple-choice question the same
options and answer, so without it the fresh-questions check would see a reworded copy.
"""

import json
import os
import re
import unittest
from unittest import mock

from test_quizflow_support import (
    CUR, FIRST, FIRST_TITLE, KEY_EXPLANATION, KEY_MISCONCEPTION, KEY_NUMBER, KEY_RUBRIC,
    OPENED_BY_FIRST, SECOND, START, TODAY, QuizCase, answers_for, choice_quiz, completed_row, day, fib,
    free, judgments_for, later, mc, sheet, standard_quiz)
from ettalib import constants as C
from ettalib import brief, gamify, lessons, mastery, placement, quizflow, session, sm2, store

REVIEW_KEYS = {"id", "prompt", "verdict", "your_answer", "correct_answer", "feedback", "pattern"}


def badges_said(reply):
    """How `say` ends when the quiz earned badges (the first quiz always earns one). C440:
    several are "Badges earned"; this helper once expected "Badge earned" for any number."""
    names = [badge["name"] for badge in reply["badges"]]
    if not names:
        return ""
    if len(names) == 1:
        return " Badge earned: %s." % names[0]
    return " Badges earned: %s." % (", ".join(names[:-1]) + " and " + names[-1])


class RecordRefusals(QuizCase):

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.new(quiz=self.quiz)

    def test_not_submitted(self):
        error = self.assertRaisesCode("E_NOT_SUBMITTED", self.record, {})
        self.assertIn("quiz submit", error.fix)

    def test_nothing_pending(self):
        quizflow.discard(self.home, self.state, START)
        self.assertRaisesCode("E_NO_PENDING_QUIZ", self.record, {})

    def test_every_missing_judgment_is_listed(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q6"] = "2x + 1"             # the checker cannot read this
        self.submit(answers)
        error = self.assertRaisesCode("E_MISSING_JUDGMENT", self.record, {"judgments": {}})
        self.assertIn("q6", error.message)
        self.assertIn("q8", error.message)
        self.assertNotIn("q7", error.message)
        error = self.assertRaisesCode("E_MISSING_JUDGMENT", self.record, {"q6": {"verdict": "correct"}})
        self.assertNotIn("q6", error.message)
        self.assertIn("q8", error.message)
        # Still there to be recorded properly.
        self.assertEqual(self.row()["attempts"], 0)
        self.assertEqual(quizflow.status(self.home, self.state, START)["phase"], "awaiting_judgment")
        reply = self.record({"q6": {"verdict": "correct"}, "q8": {"score": 1}})
        self.assertEqual(reply["score"]["correct"], 10)

    def test_an_unusable_score_counts_as_missing(self):
        self.submit(answers_for(self.quiz))
        for bad in ({"q8": {"score": "high"}}, {"q8": {"feedback": "nice"}}, {"q8": 1}):
            self.assertRaisesCode("E_MISSING_JUDGMENT", self.record, bad)

    def test_a_judgment_with_a_key_that_is_not_read_is_refused_by_name(self):
        # C031: "pattern" for "error_pattern" was dropped in silence, and the diagnosis with it.
        self.submit(answers_for(self.quiz, wrong=("q1", "q6")))
        judgments = judgments_for(self.quiz)
        judgments["judgments"]["q1"] = {"pattern": "sign slip", "notes": "x"}
        judgments["judgments"]["q6"] = {"eror_pattern": "sign slip", "note": "x"}
        judgments["judgments"]["q2"] = {"guessed": True}
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        self.assertEqual(error.message,                 # in the order the file gives them
                         'These judgments hold keys that are not read: q1 "pattern" (write '
                         '"error_pattern"), q1 "notes" (write "note"), q6 "eror_pattern", q2 "guessed".')
        self.assertIn("score, verdict, override, basis, feedback, error_pattern, note, set_aside, "
                      "not_transfer", error.fix)
        self.assertIn("Nothing was recorded", error.fix)
        self.assertEqual(self.state["concepts"], {})
        self.assertEqual(self.events("quiz_record"), [])
        judgments["judgments"]["q1"] = {"error_pattern": "sign slip", "note": "x"}
        judgments["judgments"]["q6"] = {"error_pattern": "unit slip", "note": "x"}
        del judgments["judgments"]["q2"]
        reply = self.record(judgments)
        self.assertEqual(reply["score"]["correct"], 8)
        self.assertEqual(sorted(m["pattern"] for m in self.row()["mistakes"]), ["sign slip", "unit slip"])

    def test_a_judgment_that_is_not_an_object_is_refused(self):
        # C031: a bare string was dropped in silence. A free response still asks for its
        # score first (test_an_unusable_score_counts_as_missing); null is no judgment.
        self.submit(answers_for(self.quiz, wrong=("q6",)))
        judgments = judgments_for(self.quiz)
        judgments["judgments"]["q6"] = "sign slip"
        judgments["judgments"]["q7"] = None
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        self.assertEqual(error.message, 'q6: a judgment is a JSON object, not "sign slip".')
        self.assertIn('{"error_pattern": ', error.fix)
        self.assertEqual(self.events("quiz_record"), [])
        del judgments["judgments"]["q6"]
        self.assertEqual(self.record(judgments)["score"]["correct"], 9)

    # --- C421: a judgments file that loses a correction without a word ---------------------
    # The file is a plain map of question judgments, or that map under "judgments" with "felt"
    # beside it. A file in both forms at once was read as the second, and what stood beside
    # "judgments" was dropped: a key correction for q1 was lost, the quiz was recorded 8 of 10
    # where the tutor had judged it 9 of 10, and nothing said so.

    Q1_CREDITED = {"override": "correct", "basis": "key_error", "feedback": "My key was wrong."}

    JUDGMENTS_IN_ONE_FORM = ('Put every question\'s judgment inside "judgments", and remove a key that is not a '
                             'question id; or write the bare {"q1": {...}, "q2": {...}} with no "judgments" key. '
                             "Then call quiz record again. Nothing was recorded.")

    def assertNothingRecorded(self):
        self.assertEqual(self.state["concepts"], {})
        self.assertEqual(self.events("quiz_record"), [])
        self.assertEqual(quizflow.status(self.home, self.state, START)["phase"], "awaiting_judgment")

    def test_what_stands_beside_the_judgments_and_is_no_judgment_is_to_be_removed(self):
        # C444: a tutor wrote the quiz id, or a note, beside "judgments". The refusal said to
        # put it inside "judgments", where it is refused again as a question the quiz does
        # not have.
        self.submit(answers_for(self.quiz, wrong=("q1", "q2")))
        inner = {"q2": {"note": "chose the first"}, "q8": {"score": 1}}
        beside = {"quiz_id": "q-20261221-150000-alg_001", "notes": "judged on the phone"}
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, dict({"judgments": inner}, **beside))
        self.assertEqual(error.message, 'The judgments file holds "judgments" and, beside it, "quiz_id" and '
                                        '"notes": beside "judgments" only "felt" is read, so "quiz_id" and '
                                        '"notes" would be dropped.')
        self.assertEqual(error.fix, self.JUDGMENTS_IN_ONE_FORM)
        self.assertIn("remove a key that is not a question id", error.fix)
        self.assertRaisesCode("E_UNKNOWN_QUESTION", self.record, {"judgments": dict(inner, **beside)})
        self.assertNothingRecorded()
        self.assertEqual(self.record({"judgments": inner})["score"]["correct"], 8)

    def test_a_file_in_both_forms_at_once_is_refused_and_names_what_it_would_drop(self):
        self.submit(answers_for(self.quiz, wrong=("q1", "q2")))
        inner = {"q2": {"note": "chose the first"}, "q8": {"score": 1}}
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, {"judgments": inner, "q1": self.Q1_CREDITED})
        self.assertEqual(error.message, 'The judgments file holds "judgments" and, beside it, "q1": beside '
                                        '"judgments" only "felt" is read, so "q1" would be dropped.')
        # C444: the fix line once said only to put what stands beside "judgments" inside it
        # ("Put every question's judgment inside "judgments", or write the bare ... with no
        # "judgments" key, and call quiz record again."), which is wrong for a key that is no
        # question's judgment.
        self.assertEqual(error.fix, self.JUDGMENTS_IN_ONE_FORM)
        self.assertNothingRecorded()
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record,
                                      {"judgments": inner, "felt": "hard", "Q1": self.Q1_CREDITED, "notes": "x"})
        self.assertIn('beside it, "Q1" and "notes":', error.message)
        self.assertNothingRecorded()
        # "felt" beside "judgments" is the form the instructions show, and it is read.
        reply = self.record({"judgments": dict(inner, q1=self.Q1_CREDITED), "felt": "hard"})
        self.assertEqual(reply["score"]["correct"], 9)
        self.assertEqual(store.load_quiz_record(self.home, reply["quiz_id"])["felt"], "hard")

    def test_each_of_the_two_forms_of_the_file_is_still_read(self):
        inner = {"q1": self.Q1_CREDITED, "q2": {"note": "chose the first"}, "q8": {"score": 1}}
        for form in (inner, {"judgments": inner}, dict(inner, felt="ok"), {"judgments": inner, "felt": "ok"}):
            with self.subTest(form=sorted(form)):
                QuizCase.setUp(self)
                self.new(quiz=self.quiz)
                self.submit(answers_for(self.quiz, wrong=("q1", "q2")))
                self.assertEqual(self.record(form)["score"], {"correct": 9, "total": 10, "percent": 90})

    def test_judgments_that_are_not_an_object_are_refused_not_read_as_none(self):
        # `"judgments": []` (or null, "", 0, false) was read as no judgments at all.
        self.submit(answers_for(self.quiz, wrong=("q1",), blank=("q8",)))      # nothing here needs a judgment
        for value, shown in (([], "[]"), (None, "null"), ("", '""'), (0, "0"), (False, "false"),
                             ([{"q1": self.Q1_CREDITED}], '[{"q1": {"override": "correct", "basis": "key_error", '
                                                          '"feedback": "My key was wrong."}}]')):
            error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, {"judgments": value, "felt": "ok"})
            self.assertEqual(error.message, 'The judgments file holds "judgments": %s, which is not a JSON object '
                                            "keyed by question id." % shown)
            self.assertIn("call quiz record with no file", error.fix)
            self.assertIn("Nothing was recorded", error.fix)
            self.assertNothingRecorded()
        self.assertEqual(self.record({"judgments": {}, "felt": "ok"})["score"]["correct"], 8)

    def test_a_file_an_older_engine_took_in_both_forms_is_replayed_as_it_was_read_then(self):
        # The check is for a file that is new. A replay sends what an engine already accepted.
        self.submit(answers_for(self.quiz, wrong=("q1",)))
        with store.replay_origin("2026-12-20T15:00:00Z"):
            reply = self.record({"judgments": {"q8": {"score": 1}}, "q1": self.Q1_CREDITED})
        self.assertEqual(reply["score"]["correct"], 9)

    def judged(self, qid, judgment, wrong=("q1",), blank=(), uncertain=False):
        """The refusal of one judgment of a quiz whose q1 is wrong by the key (q2 right)."""
        QuizCase.setUp(self)
        self.new(quiz=self.quiz)
        answers = answers_for(self.quiz, wrong=wrong, blank=blank)
        if uncertain:
            answers["answers"]["q6"] = "2x + 1"                 # the checker cannot read this
        self.submit(answers)
        judgments = {} if blank else {"q8": {"score": 1}}
        if uncertain:
            judgments["q6"] = {"verdict": "correct"}
        judgments[qid] = dict(judgments.get(qid) or {}, **judgment) if qid != "q6" else judgment
        return judgments

    def refused(self, qid, judgment, **how):
        judgments = self.judged(qid, judgment, **how)
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        self.assertIn("Nothing was recorded", error.fix)
        self.assertNothingRecorded()
        return error

    def taken(self, qid, judgment, **how):
        return self.record(self.judged(qid, judgment, **how))

    def test_a_basis_with_no_override_is_refused_where_the_key_decided(self):
        # {"basis": "key_error"} on an answer the key marked wrong left it wrong, without a word.
        for judgment in ({"basis": "key_error"}, {"override": None, "basis": "key_error", "feedback": "x"}):
            error = self.refused("q1", judgment)
            self.assertEqual(error.message, 'q1 was marked incorrect by the answer key, and its judgment gives '
                                            'a "basis" with no "override", so it would stay incorrect.')
            self.assertEqual(error.fix, 'To credit it write {"override": "correct", "basis": "key_error" or '
                                        '"equivalent_answer"}; if the answer is wrong, remove "basis". Then '
                                        "call quiz record again. Nothing was recorded.")
        error = self.refused("q2", {"basis": "key_error"})
        self.assertEqual(error.message, 'q2 matched the answer key, and its judgment gives a "basis" with no '
                                        '"override": a basis is read only with an override.')
        self.assertIn('"set_aside": "invalid"', error.fix)
        # What is read stays as it was: an override with its basis, and a right answer left out.
        self.assertEqual(self.taken("q1", {"override": "correct", "basis": "key_error"})["score"]["correct"], 10)
        self.assertEqual(self.taken("q2", {"set_aside": "invalid", "basis": "key_error"})["score"],
                         {"correct": 8, "total": 9, "percent": 89})

    def test_a_verdict_an_override_or_a_basis_in_other_words_is_refused(self):
        # Only the exact text is read, so {"verdict": "Correct"} and {"verdict": true} on an
        # answer the key marked wrong left it wrong, without a word.
        for key, value, shown in (("verdict", "Correct", '"Correct"'), ("verdict", True, "true"),
                                  ("verdict", "right", '"right"'), ("override", "yes", '"yes"')):
            error = self.refused("q2" if key == "override" else "q1", {key: value})
            self.assertEqual(error.message, '%s: "%s" takes only "correct" or "incorrect", not %s.'
                             % ("q2" if key == "override" else "q1", key, shown))
            self.assertIn("in those exact words", error.fix)
        error = self.refused("q6", {"verdict": "correct", "basis": "regrade"}, uncertain=True)
        self.assertEqual(error.message, 'q6: "basis" takes only "key_error" or "equivalent_answer", not "regrade".')

    def test_a_judgment_that_says_correct_and_incorrect_at_once_is_refused(self):
        # A written answer: the score decided and the verdict beside it was ignored. An answer
        # the checker could not read: "verdict" won over "override". Neither said so.
        error = self.refused("q8", {"score": 0.5, "verdict": "correct"})
        self.assertEqual(error.message, 'q8: its judgment says two things: "verdict": "correct", and "score": 0.5, '
                                        "which counts as incorrect (a written answer counts as right from 0.7).")
        self.assertEqual(error.fix, "Decide which is meant and send only what says it; for a written answer the "
                                    '"score" alone decides. Then call quiz record again. Nothing was recorded.')
        error = self.refused("q8", {"score": 0.9, "override": "incorrect"})
        self.assertIn('"override": "incorrect", and "score": 0.9, which counts as correct', error.message)
        error = self.refused("q6", {"verdict": "incorrect", "override": "correct"}, uncertain=True)
        self.assertEqual(error.message, 'q6: its judgment says two things: "verdict": "incorrect", and '
                                        '"override": "correct".')
        error = self.refused("q1", {"override": "correct", "basis": "key_error", "verdict": "incorrect"})
        self.assertIn('"verdict": "incorrect", and "override": "correct"', error.message)
        # The engine's own advice for a written answer under a wrong key stays legal.
        reply = self.taken("q8", {"override": "correct", "basis": "key_error", "score": 0.8})
        self.assertEqual(reply["score"]["partial_credit"], [{"question": 8, "score": 0.8, "counted": "right"}])
        self.assertEqual(self.taken("q6", {"verdict": "correct", "override": "correct"}, uncertain=True)
                         ["score"]["correct"], 9)

    def test_a_score_that_says_otherwise_than_the_key_decided_is_refused(self):
        # Only a written answer is scored: {"score": 1} on a wrong choice left it wrong.
        error = self.refused("q1", {"score": 1})
        self.assertEqual(error.message, 'q1 was marked incorrect by the answer key, and its judgment gives '
                                        '"score": 1, which counts as correct: only a written answer is scored, '
                                        "so it would stay incorrect.")
        self.assertIn('{"override": "correct", "basis": "key_error" or "equivalent_answer"}', error.fix)
        error = self.refused("q2", {"score": 0})
        self.assertEqual(error.message, 'q2 matched the answer key, and its judgment gives "score": 0, which '
                                        "counts as incorrect: only a written answer is scored, so it would stay "
                                        "correct.")
        self.assertIn('"set_aside": "invalid"', error.fix)
        error = self.refused("q8", {"score": 0.9}, blank=("q8",))
        self.assertEqual(error.message, 'q8 was left blank, and its judgment gives "score": 0.9, which counts as '
                                        "correct: there is nothing to credit, so it would stay incorrect.")
        error = self.refused("q1", {"score": "high"})
        self.assertEqual(error.message, 'q1: "score" takes only a number from 0 to 1, not "high".')
        # A score that says what the key said changes nothing and is let through, as before.
        self.assertEqual(self.taken("q1", {"score": 0, "error_pattern": "sign_slip"})["score"]["correct"], 9)
        self.assertEqual(self.taken("q2", {"score": 1})["score"]["correct"], 9)
        self.assertEqual(self.taken("q8", {"score": 0}, blank=("q8",))["score"]["correct"], 8)

    def test_words_that_are_not_text_are_refused_not_dropped(self):
        for key, value, shown in (("feedback", ["a", "b"], '["a", "b"]'), ("error_pattern", 5, "5"),
                                  ("note", {"what": "slip"}, '{"what": "slip"}'), ("feedback", True, "true")):
            error = self.refused("q1", {key: value})
            self.assertEqual(error.message, 'q1: "%s" takes only text, not %s.' % (key, shown))
        # null is nothing said, as a null judgment is.
        reply = self.taken("q1", {"feedback": None, "error_pattern": None, "note": None, "verdict": None,
                                  "override": None, "basis": None, "score": None})
        self.assertEqual(reply["score"]["correct"], 9)

    def test_a_judgment_an_older_engine_took_is_replayed_as_it_was_read_then(self):
        # None of these checks is in grading.apply_judgment, which quizlog.first_judgments runs
        # again on the judgments a record keeps: a stored judgment still gives its first result.
        judgments = self.judged("q1", {"basis": "key_error", "score": 1, "verdict": "Correct", "feedback": 7})
        with store.replay_origin("2026-12-20T15:00:00Z"):
            reply = self.record(judgments)
        self.assertEqual(reply["score"]["correct"], 9)
        from ettalib import quizlog
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertEqual(quizlog.first_judgments(record)["judgments"]["q1"], judgments["q1"])

    def test_a_wrong_answer_left_without_a_diagnosis_is_named_in_the_reply(self):
        # C393: recorded all the same (a refusal would invite an invented label), but said, so
        # that a skipped diagnosis does not pass unseen into later briefs.
        self.submit(answers_for(self.quiz, wrong=("q1", "q2", "q6", "q7"), blank=("q3",)))
        judgments = judgments_for(self.quiz)
        judgments["judgments"].update({"q6": {"error_pattern": "sign slip"}, "q7": {"note": "cause unclear"},
                                       "q8": {"score": 0.2}})
        reply = self.record(judgments)
        # q1 and q2 chose the option that names a misconception, q6 has a pattern, q7 a note, and
        # q3 is blank (nothing to diagnose): only the written answer under the pass is left.
        self.assertEqual(reply["undiagnosed"], {"ids": ["q8"], "next_step": quizflow.UNDIAGNOSED_HINT})
        self.assertIn("basis relabel", quizflow.UNDIAGNOSED_HINT)
        # Nothing said about a wrong answer can also mean that nobody looked at it, and a right
        # answer in another form is listed there too.
        self.assertIn("Solve each again first: one that is right after all is credited with quiz amend, basis "
                      "equivalent_answer or key_error", quizflow.UNDIAGNOSED_HINT)
        self.assertEqual(list(reply)[list(reply).index("review") + 1], "undiagnosed")

    def test_a_reply_with_every_wrong_answer_diagnosed_has_no_such_key(self):
        # C393
        self.submit(answers_for(self.quiz, wrong=("q1", "q6")))
        judgments = judgments_for(self.quiz)
        judgments["judgments"]["q6"] = {"error_pattern": "sign slip", "note": "dropped the minus"}
        self.assertNotIn("undiagnosed", self.record(judgments))

    def test_judgment_for_an_unknown_question(self):
        self.submit(answers_for(self.quiz))
        error = self.assertRaisesCode("E_UNKNOWN_QUESTION", self.record, {"q8": {"score": 1}, "q12": {"score": 1}})
        self.assertIn("q12", error.message)

    def test_bad_felt(self):
        self.submit(answers_for(self.quiz))
        self.assertRaisesCode("E_BAD_FELT", self.record, judgments_for(self.quiz), felt="awful")

    def test_a_felt_that_is_refused_is_named_as_it_was_sent(self):
        # C443: the value was printed as Python writes it ('awful', True, ['hard']); the tutor
        # sent JSON, and the other refusals of this file name a value as JSON.
        self.submit(answers_for(self.quiz))
        for sent, named in (("awful", '"awful"'), (True, "true"), (["hard"], '["hard"]'), (3, "3")):
            judgments = dict(judgments_for(self.quiz), felt=sent)
            error = self.assertRaisesCode("E_BAD_FELT", self.record, judgments)
            self.assertEqual(error.message, 'felt must be "hard" or "ok", not %s.' % named)
        error = self.assertRaisesCode("E_BAD_FELT", self.record, judgments_for(self.quiz), felt="awful")
        self.assertEqual(error.message, 'felt must be "hard" or "ok", not "awful".')

    def test_no_refusal_of_a_quiz_command_names_a_value_as_python_writes_it(self):
        # C443: %r puts a value into a message as Python source ('correct', True, None). A
        # refusal names what was sent as JSON (quizflow._as_sent).
        for module in ("quizflow", "grading"):
            path = os.path.join(os.path.dirname(quizflow.__file__), module + ".py")
            with open(path, encoding="utf-8") as handle:
                self.assertNotIn("%r", handle.read(), module)

    def test_a_bad_override_records_nothing(self):
        self.submit(answers_for(self.quiz, wrong=("q1",)))
        judgments = judgments_for(self.quiz)
        judgments["judgments"]["q1"] = {"override": "correct"}            # no basis
        self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        judgments["judgments"]["q1"] = {"override": "incorrect"}
        judgments["judgments"]["q2"] = {"verdict": "incorrect"}           # q2 matched the key
        self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        self.assertEqual(self.state["concepts"], {})
        self.assertEqual(self.events("quiz_record"), [])

    def test_a_quiz_with_every_question_set_aside_is_refused(self):
        # C386: nothing would be left to score (the percent would divide by zero), so the
        # record is refused and the quiz stays in progress, to be recorded properly.
        self.submit(answers_for(self.quiz))
        judgments = judgments_for(self.quiz)
        for number in range(1, len(self.quiz) + 1):
            judgments["judgments"].setdefault("q%d" % number, {})["set_aside"] = "repeat"
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        self.assertIn("Every question was set aside", error.message)
        self.assertEqual(self.state["concepts"], {})
        self.assertEqual(self.events("quiz_record"), [])
        self.assertIs(quizflow.status(self.home, self.state, START)["pending"], True)
        reply = self.record(judgments_for(self.quiz))
        self.assertEqual(reply["score"], {"correct": 10, "total": 10, "percent": 100})

    def test_a_leftover_pending_copy_cannot_be_recorded_twice(self):
        self.submit(answers_for(self.quiz))
        leftover = self.read("pending/quiz.json")
        self.record(judgments_for(self.quiz))
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write(leftover)                      # as if the deletion never reached this copy
        error = self.assertRaisesCode("E_ALREADY_RECORDED", self.record, judgments_for(self.quiz))
        self.assertIn("quiz discard", error.fix)
        self.assertEqual(self.row()["attempts"], 1)
        self.assertEqual(self.xp(), C.QUIZ_XP + C.MASTERED_XP)
        self.assertEqual(len(self.events("quiz_record")), 1)


class WorkAheadOfTheCourse(QuizCase):

    def test_the_result_names_what_comes_next_in_the_learners_own_subject(self):
        # 1.23: after a quiz in a later subject the reply named the next algebra topic alone.
        lessons.start(self.home, self.state, CUR, "mech_001", START, skip_prerequisites=True)
        reply = self.sit("mech_001")
        self.assertTrue(reply["next_up"]["id"].startswith("alg_"))
        self.assertEqual((reply["go_on"]["subject"], reply["go_on"]["id"]), ("classical_mechanics", "mech_002"))


class PerfectStandardQuiz(QuizCase):

    def setUp(self):
        super().setUp()
        self.reply = self.sit()

    def test_reply(self):
        reply = self.reply
        self.assertEqual(list(reply), ["quiz_id", "kind", "concept", "title", "score", "passed", "review",
                                       "mastery", "schedule", "gate", "retry", "xp", "unlocked",
                                       "projects_unlocked", "badges", "next_up", "minutes_today", "goal_met",
                                       "say", "dirty", "removed"])
        self.assertEqual(reply["quiz_id"], "q-20261221-150000-alg_001")
        self.assertEqual(reply["kind"], "standard")
        self.assertEqual(reply["concept"], {"id": FIRST, "title": FIRST_TITLE})
        self.assertEqual(reply["score"], {"correct": 10, "total": 10, "percent": 100})
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["mastery"], {"before": 0.0, "after": 1.0,
                                            "status_before": "available", "status_after": "completed",
                                            "why": "Mastery was not yet measured; these are your first 10 "
                                                   "answers on it (10 right), so it is now 100%."})
        self.assertEqual(reply["schedule"], {"quality": "good", "interval_days": C.FIRST_GROWTH_DAYS,
                                             "next_review": day(C.FIRST_GROWTH_DAYS)})
        self.assertEqual(reply["gate"], {"cleared": True, "newly": True, "mastery": 1.0})
        self.assertEqual(reply["retry"], {"available": False, "n": C.QUIZ_KINDS["retry"][0], "n_transfer": 0,
                                          "needs_transfer": False, "can_complete": False})
        self.assertEqual(reply["xp"], [{"amount": C.QUIZ_XP, "reason": "quiz:alg_001"},
                                       {"amount": C.MASTERED_XP, "reason": "mastered:alg_001"}])
        self.assertEqual(reply["projects_unlocked"], [])
        self.assertEqual(sorted(badge["id"] for badge in reply["badges"]), sorted(self.state["badges"]))
        self.assertIn("perfect_quiz", self.state["badges"])
        self.assertEqual([item["id"] for item in reply["unlocked"]], OPENED_BY_FIRST)
        self.assertEqual(reply["unlocked"][0], {"id": "alg_002", "title": "Order of Operations"})
        self.assertEqual(reply["next_up"]["id"], "alg_002")
        self.assertEqual(reply["next_up"]["kind"], "new")
        self.assertTrue(reply["say"].startswith(
            "10 of 10 right - a pass, and Real Number System is now complete. Real Number System comes "
            "back for review on Sunday, December 27. Unlocked: Order of Operations, Variables and Expressions and "
            "The Coordinate Plane. Badges earned: First Step, First Mastery and Perfect Score."), reply["say"])
        # C440: this once required "Badge earned: " before the three names.
        self.assertEqual(reply["removed"], ["pending/quiz.json"])

    def test_review_lists_every_question_without_the_key(self):
        review = self.reply["review"]
        self.assertEqual([entry["id"] for entry in review], ["q%d" % n for n in range(1, 11)])
        # A question the key marked right is listed by id and verdict only, to keep the reply short.
        self.assertEqual(review[0], {"id": "q1", "verdict": "correct"})
        self.assertEqual(review[7], {"id": "q8", "prompt": "A explain 8", "verdict": "correct",
                                     "your_answer": "my reasoning for q8"})

    def test_the_concept_row(self):
        row = self.row()
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["streak"], 1)
        self.assertEqual(row["window"], [1] * 8 + [3, 3])
        self.assertEqual(row["mastery"], 1.0)
        self.assertEqual(row["ease"], C.EASE_DEFAULT)
        self.assertEqual(row["interval"], 6)
        self.assertEqual(row["due"], "2026-12-27")
        self.assertEqual(row["last_attempt"], TODAY)
        self.assertEqual(row["last_correct"], TODAY)
        self.assertEqual(row["mistakes"], [])
        self.assertEqual(row["awards"], "qm")
        self.assertEqual(row["last_quiz"], self.reply["quiz_id"])
        self.assertEqual(list(self.state["concepts"]), [FIRST], "no other concept is touched")

    def test_everything_is_saved_in_one_commit(self):
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertEqual(self.saved()["xp"]["total"], C.QUIZ_XP + C.MASTERED_XP)
        streak = self.saved()["streak"]
        self.assertEqual((streak["current"], streak["longest"], streak["last_active"]), (1, 1, TODAY))
        events = [event["type"] for event in self.events()]
        self.assertEqual(events, ["init", "test_setup", "quiz_new", "quiz_submit", "quiz_record"])
        event = self.events("quiz_record")[0]
        self.assertEqual(event["payload"], {
            "quiz_id": self.reply["quiz_id"], "kind": "standard", "concept": FIRST,
            "n_correct": 10, "total": 10, "percent": 100, "quality": "good",
            "questions": [{"id": "q%d" % n, "verdict": "correct"} for n in range(1, 11)]})
        self.assertEqual(set(event["patch"]["concepts"]), {FIRST})
        self.assertNotIn("my reasoning", self.history_text())

    def test_files_written(self):
        self.assertDirtyExists(self.reply)
        self.assertEqual(self.reply["dirty"], [
            "quizzes/2026-12/q-20261221-150000-alg_001.json",
            "quizzes/2026-12/q-20261221-150000-alg_001.md",
            "history/2026-12/2026-12-21.jsonl", "state.json"])
        # The pending quiz is deleted once the result is saved, and listed for a copy of the folder.
        self.assertEqual(self.reply["removed"], ["pending/quiz.json"])
        self.assertFalse(self.exists("pending/quiz.json"))
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})

    def test_the_quiz_record(self):
        record = store.load_quiz_record(self.home, self.reply["quiz_id"])
        self.assertEqual(record["kind"], "standard")
        self.assertEqual(record["concept"], FIRST)
        self.assertEqual(record["date"], TODAY)
        self.assertEqual(record["score"], self.reply["score"])
        self.assertTrue(record["questions"][0]["options"][1]["isCorrect"])     # the key is kept here
        self.assertEqual(record["answers"]["q8"], "my reasoning for q8")
        self.assertEqual([result["verdict"] for result in record["results"]], ["correct"] * 10)
        self.assertEqual(record["before"]["attempts"], 0)
        self.assertEqual(record["before"]["window"], [])
        self.assertEqual(record["after"], self.row())
        self.assertEqual(record["xp"], self.reply["xp"])
        self.assertEqual(record["quality"], "good")
        self.assertEqual(len(record["hash"]), 64)
        self.assertEqual(record["after"]["recent"], [{"date": TODAY, "kind": "standard", "percent": 100,
                                                      "quiz_id": self.reply["quiz_id"], "passed": True}])
        self.assertEqual(record["after"]["quiz_ids"], [self.reply["quiz_id"]])
        self.assertEqual(record["after"]["completed_on"], TODAY)

    def test_review_returns_the_stored_review(self):
        stored = quizflow.review(self.home, self.reply["quiz_id"])
        self.assertEqual(stored, {"quiz_id": self.reply["quiz_id"], "kind": "standard",
                                  "concept": {"id": FIRST, "title": FIRST_TITLE}, "title": FIRST_TITLE,
                                  "date": TODAY,
                                  "score": self.reply["score"], "passed": True,
                                  "review": store.load_quiz_record(self.home, self.reply["quiz_id"])["review"]})
        # The stored review is whole; the record reply shortens what the key marked right.
        self.assertEqual(stored["review"][0], {"id": "q1", "prompt": "A choose 1", "verdict": "correct",
                                               "your_answer": "second choice"})
        self.assertRaisesCode("E_UNKNOWN_QUIZ", quizflow.review, self.home, "q-20200101-000000-alg_001")


class Judgments(QuizCase):

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.new(quiz=self.quiz)

    def record_with(self, answers, extra):
        self.submit(answers)
        judgments = judgments_for(self.quiz)
        judgments["judgments"].update(extra)
        return self.record(judgments)

    def test_override_of_a_wrong_key(self):
        reply = self.record_with(answers_for(self.quiz, wrong=("q1",)),
                                 {"q1": {"override": "correct", "basis": "key_error",
                                         "feedback": "My key was wrong; your answer is right."}})
        self.assertEqual(reply["score"]["correct"], 10)
        self.assertEqual(reply["review"][0], {"id": "q1", "prompt": "A choose 1", "verdict": "correct",
                                              "your_answer": "first choice",
                                              "feedback": "My key was wrong; your answer is right."})
        self.assertEqual(self.row()["window"][0], 1)
        self.assertEqual(self.row()["mistakes"], [])
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertIs(record["results"][0]["overridden"], True)
        self.assertIs(record["results"][1]["overridden"], False)

    def test_equivalent_answer_override_on_a_fill_in(self):
        reply = self.record_with(answers_for(self.quiz, wrong=("q6",)),
                                 {"q6": {"override": "correct", "basis": "equivalent_answer"}})
        self.assertEqual(reply["score"]["correct"], 10)

    def test_uncertain_fill_in_judged_correct(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q6"] = "x = 31337 exactly"
        reply = self.record_with(answers, {"q6": {"verdict": "correct"}})
        self.assertEqual(reply["score"], {"correct": 10, "total": 10, "percent": 100})
        self.assertEqual(reply["review"][5]["verdict"], "correct")
        self.assertNotIn("correct_answer", reply["review"][5])

    def test_uncertain_fill_in_judged_incorrect(self):
        answers = answers_for(self.quiz)
        answers["answers"]["q6"] = "about thirty thousand?"
        reply = self.record_with(answers, {"q6": {"verdict": "incorrect", "error_pattern": "estimates <instead>",
                                                  "note": "gave a rough size, not the value"}})
        self.assertEqual(reply["score"], {"correct": 9, "total": 10, "percent": 90})
        self.assertEqual(reply["review"][5], {
            "id": "q6", "prompt": "A fill 6", "verdict": "incorrect",
            "your_answer": "about thirty thousand?", "correct_answer": KEY_NUMBER,
            "feedback": KEY_EXPLANATION + " for A fill 6", "pattern": "estimates instead"})
        # C301: a kept mistake names the quiz and the question it comes from ("source").
        self.assertEqual(self.row()["mistakes"], [
            {"date": TODAY, "q": "A fill 6", "a": "about thirty thousand?", "correct": KEY_NUMBER,
             "pattern": "estimates instead", "note": "gave a rough size, not the value",
             "transfer": False, "source": {"quiz": reply["quiz_id"], "q": "q6"}}])

    def test_free_response_just_under_the_bar_fails(self):
        reply = self.record_with(answers_for(self.quiz), {"q8": {"score": 0.69, "feedback": "Nearly."}})
        self.assertEqual(reply["score"], {"correct": 9, "total": 10, "percent": 90,
                                          "partial_credit": [{"question": 8, "score": 0.69, "counted": "wrong"}]})
        self.assertEqual(reply["review"][7], {"id": "q8", "prompt": "A explain 8", "verdict": "incorrect",
                                              "your_answer": "my reasoning for q8", "feedback": "Nearly."})
        self.assertEqual(self.row()["window"][7], 0)
        self.assertEqual(self.row()["mistakes"][0]["correct"], "(see rubric)")

    def test_free_response_at_the_bar_passes(self):
        reply = self.record_with(answers_for(self.quiz), {"q8": {"score": C.FREE_RESPONSE_PASS}})
        self.assertEqual(reply["score"], {"correct": 10, "total": 10, "percent": 100,
                                          "partial_credit": [{"question": 8, "score": C.FREE_RESPONSE_PASS,
                                                          "counted": "right"}]})
        self.assertEqual(reply["review"][7]["verdict"], "correct")
        self.assertEqual(self.row()["window"][7], 1)
        self.assertEqual(self.row()["mistakes"], [])

    def test_a_free_response_score_outside_0_to_1_is_refused(self):
        # It used to be held to 1, so a count of rubric points or a percentage was full credit.
        self.submit(answers_for(self.quiz))
        before = self.saved()
        error = self.assertRaisesCode("E_MISSING_JUDGMENT", self.record, {"judgments": {"q8": {"score": 7}}})
        self.assertIn("q8", error.message)
        self.assertIn("outside 0 to 1", error.message)
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.events("quiz_record"), [])
        self.assertEqual(self.record({"judgments": {"q8": {"score": 1}}})["score"]["percent"], 100)

    def test_pattern_falls_back_to_the_options_misconception(self):
        reply = self.record_with(answers_for(self.quiz, wrong=("q1", "q2")),
                                 {"q2": {"error_pattern": "misreads_the_question", "note": "answered  a\ndifferent question"}})
        self.assertEqual(reply["review"][0]["pattern"], KEY_MISCONCEPTION)
        self.assertEqual(reply["review"][1]["pattern"], "misreads_the_question")
        self.assertEqual(self.row()["mistakes"][1]["note"], "answered a different question")
        patterns = [question.get("pattern") for question in self.events("quiz_record")[0]["payload"]["questions"]]
        self.assertEqual(patterns[:3], [KEY_MISCONCEPTION, "misreads_the_question", None])

    def test_felt_hard_from_the_file_or_the_flag(self):
        self.submit(answers_for(self.quiz))
        judgments = judgments_for(self.quiz)
        judgments["felt"] = "hard"
        reply = self.record(judgments)
        self.assertEqual(reply["schedule"]["quality"], "hard")
        self.assertEqual(self.row()["ease"], C.EASE_DEFAULT - C.EASE_DOWN)
        self.assertEqual(store.load_quiz_record(self.home, reply["quiz_id"])["felt"], "hard")

    def test_the_flag_wins_over_the_file(self):
        self.submit(answers_for(self.quiz))
        judgments = judgments_for(self.quiz)
        judgments["felt"] = "hard"
        self.assertEqual(self.record(judgments, felt="ok")["schedule"]["quality"], "good")

    def test_no_judgments_needed_when_everything_is_keyed(self):
        quizflow.discard(self.home, self.state, START)
        quiz = choice_quiz("K", 10, 2)
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        self.assertEqual(self.record(None)["score"]["correct"], 10)


class Mistakes(QuizCase):

    def test_answered_mistakes_come_before_blanks_and_the_list_is_capped(self):
        # q1 and q9 show the same diagnosed misconception: one entry, counted twice, with
        # the transfer miss as its example.
        reply = self.sit(wrong=("q1", "q9"), blank=("q2",))
        mistakes = self.row()["mistakes"]
        self.assertEqual([m["q"] for m in mistakes], ["A apply 9", "A choose 2"])
        self.assertEqual(mistakes[0]["count"], 2)
        self.assertIs(mistakes[0]["transfer"], True, "q9 is a transfer question")
        # C301: each kept mistake names the quiz answer shown as its example ("source") and
        # the other answers it counts ("also").
        self.assertEqual((mistakes[0]["source"], mistakes[0]["also"]),
                         ({"quiz": reply["quiz_id"], "q": "q9"}, [{"quiz": reply["quiz_id"], "q": "q1"}]))
        self.assertEqual(mistakes[1], {"date": TODAY, "q": "A choose 2", "a": "(blank)",
                                       "correct": "second choice", "transfer": False,
                                       "source": {"quiz": reply["quiz_id"], "q": "q2"}})
        self.assertEqual(reply["review"][1]["your_answer"], "(blank)")

        quiz = choice_quiz("B 102", 4, 0)
        tomorrow = later(days=1)
        self.new(kind="retry", quiz=quiz, now=tomorrow)
        self.submit(answers_for(quiz, wrong=("q1", "q2", "q3", "q4")), now=tomorrow)
        self.record({"q%d" % n: {"error_pattern": "habit_%d" % n} for n in range(1, 5)}, now=tomorrow)
        mistakes = self.row()["mistakes"]
        self.assertEqual(len(mistakes), C.MISTAKES_KEPT)
        self.assertEqual([m["q"] for m in mistakes],
                         ["B 102 item 1", "B 102 item 2", "B 102 item 3", "B 102 item 4", "A apply 9"])
        self.assertEqual(mistakes[0]["date"], day(1))
        self.assertEqual([m["source"]["quiz"] for m in mistakes[3:]], [self.row()["last_quiz"], reply["quiz_id"]])

    def test_a_pattern_seen_again_in_a_later_quiz_names_the_answers_of_both(self):
        # C301: one entry per pattern, as before; it names every quiz answer it counts, the
        # one shown as its example first.
        first = self.sit(wrong=("q1",))
        quiz = choice_quiz("B 102", 4, 0)
        tomorrow = later(days=1)
        self.new(kind="retry", quiz=quiz, now=tomorrow)
        self.submit(answers_for(quiz, wrong=("q1", "q2")), now=tomorrow)
        second = self.record(now=tomorrow)
        (kept,) = self.row()["mistakes"]
        self.assertEqual((kept["q"], kept["date"], kept["count"]), ("B 102 item 1", day(1), 3))
        self.assertEqual(store.mistake_sources(kept), [{"quiz": second["quiz_id"], "q": "q1"},
                                                       {"quiz": second["quiz_id"], "q": "q2"},
                                                       {"quiz": first["quiz_id"], "q": "q1"}])
        self.assertEqual(kept["source"], {"quiz": second["quiz_id"], "q": "q1"})
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])

    def test_long_texts_are_clipped(self):
        quiz = standard_quiz()
        quiz[0]["prompt"] = "Long prompt " + "p" * 400
        self.new(quiz=quiz)
        answers = answers_for(quiz, wrong=("q1",))
        answers["answers"]["q8"] = "a" * 500
        self.submit(answers)
        self.record({"q1": {"note": "n" * 300, "error_pattern": "e" * 200}, "q8": {"score": 0.1}})
        first, second = self.row()["mistakes"]
        self.assertEqual(len(first["q"]), 300)
        self.assertTrue(first["q"].endswith("\u2026"))
        self.assertEqual(len(first["note"]), 200)
        self.assertEqual(len(first["pattern"]), C.ERROR_PATTERN_MAX_CHARS)
        self.assertEqual(len(second["a"]), 160)


class WhatTheLearnerSees(QuizCase):
    """The answer key reaches the learner only for wrong objective answers, and only at record."""

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.started = self.new(quiz=self.quiz)
        self.status_before = quizflow.status(self.home, self.state, START)
        self.submitted = self.submit(answers_for(self.quiz, wrong=("q1", "q7", "q8")))
        self.status_after = quizflow.status(self.home, self.state, START)
        judgments = judgments_for(self.quiz, wrong=("q8",))
        judgments["judgments"]["q8"]["feedback"] = "The idea is missing."
        self.reply = self.record(judgments)

    def test_nothing_before_record_carries_the_key(self):
        for shown in (self.started, self.status_before, self.status_after):
            self.assertNoKey(shown)
            for word in ("verdict", "auto_correct", "to_verify", "to_judge", "second choice\", \"key"):
                self.assertNotIn(word, json.dumps(shown))

    def test_the_submit_payload_is_not_repeated_in_the_record_reply(self):
        for key in ("auto_correct", "to_verify", "to_judge", "instructions", "blank"):
            self.assertIn(key, self.submitted)
            self.assertNotIn(key, self.reply)
        text = json.dumps(self.reply)
        for word in (KEY_RUBRIC, "isCorrect", "\"key\"", "\"rubric\"", "\"accepted\"", "\"blanks\""):
            self.assertNotIn(word, text)

    def test_review_entries(self):
        by_id = {entry["id"]: entry for entry in self.reply["review"]}
        for entry in self.reply["review"]:
            self.assertLessEqual(set(entry), REVIEW_KEYS)
        for qid in ("q2", "q3", "q4", "q5", "q6", "q9", "q10"):
            self.assertEqual(by_id[qid], {"id": qid, "verdict": "correct"}, qid)
            self.assertNoKey({k: v for k, v in by_id[qid].items() if k != "your_answer"})
        # Wrong objective answers show what the key holds.
        self.assertEqual(by_id["q1"]["correct_answer"], "second choice")
        self.assertEqual(by_id["q7"]["correct_answer"], KEY_NUMBER)
        self.assertEqual(by_id["q1"]["feedback"], KEY_EXPLANATION + " for A choose 1")
        # A free response has no single right answer to show, even when it was wrong.
        self.assertEqual(by_id["q8"], {"id": "q8", "prompt": "A explain 8", "verdict": "incorrect",
                                       "your_answer": "my reasoning for q8",
                                       "feedback": "The idea is missing."})

    def test_a_wrong_free_response_never_carries_a_correct_answer(self):
        quiz = [free("F %d" % n, transfer=n == 4) for n in range(1, 5)]
        self.new(kind="retry", quiz=quiz, now=later(hours=1))
        self.submit({"q1": "one", "q2": "two", "q3": "", "q4": "four"}, now=later(hours=1))
        reply = self.record({"q1": {"score": 0.2}, "q2": {"score": 0.9}, "q4": {"score": 0.5}}, now=later(hours=1))
        # The percent counts answers counted right (one in four); partial credit is listed, not added in.
        self.assertEqual(reply["score"], {"correct": 1, "total": 4, "percent": 25, "partial_credit": [
            {"question": 1, "score": 0.2, "counted": "wrong"}, {"question": 2, "score": 0.9, "counted": "right"},
            {"question": 4, "score": 0.5, "counted": "wrong"}]})
        self.assertTrue(reply["say"].startswith("1 of 4 right (partial credit on questions 1 and 4),"), reply["say"])
        for entry in reply["review"]:
            self.assertNotIn("correct_answer", entry)
        self.assertEqual(reply["review"][2]["your_answer"], "(blank)")


class OneUpdatePerQuiz(QuizCase):

    def test_exactly_one_schedule_update_and_one_more_attempt(self):
        with mock.patch.object(sm2, "update_etta2", wraps=sm2.update_etta2) as update:
            self.sit(quiz=standard_quiz("A"))
            self.assertEqual(update.call_count, 1)
            self.assertEqual(self.row()["attempts"], 1)
            self.sit(kind="review", quiz=choice_quiz("B 102", 5), now=later(days=6))
            self.assertEqual(update.call_count, 2)
        row = self.row()
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["streak"], 2)
        self.assertEqual(len(row["window"]), 15)
        # 6 days would grow to 15, but a passed review at mastery 1.0 is an expert's: 30 at least.
        expected = max(sm2.grow(6, C.EASE_DEFAULT), C.EXPERT_MIN_INTERVAL_DAYS)
        self.assertEqual(row["interval"], expected)
        self.assertEqual(row["due"], day(6 + expected))
        self.assertEqual(row["last_attempt"], day(6))
        self.assertEqual(len(self.events("quiz_record")), 2)

    def test_nine_of_ten_with_a_transfer_miss_is_exactly_at_the_gate(self):
        reply = self.sit(wrong=("q10",))
        self.assertEqual(reply["score"], {"correct": 9, "total": 10, "percent": 90})
        self.assertEqual(self.row()["mastery"], 0.8)          # 0.75 * 0.9 + 0.25 * 0.5, rounded
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(reply["gate"], {"cleared": True, "newly": True, "mastery": 0.8})

    def test_a_pass_under_the_gate_says_why_and_offers_the_retry(self):
        reply = self.sit(wrong=("q1", "q10"))                 # 8 of 10, one transfer question missed
        self.assertEqual(reply["score"], {"correct": 8, "total": 10, "percent": 80})
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["mastery"], {"before": 0.0, "after": 0.73,
                                            "status_before": "available", "status_after": "in_progress",
                                            "why": "Mastery was not yet measured; these are your first 10 "
                                                   "answers on it (8 right), so it is now 73%."})
        self.assertEqual(reply["schedule"], {"quality": "good", "interval_days": 1, "next_review": day(1)})
        self.assertEqual(reply["xp"], [{"amount": C.QUIZ_XP, "reason": "quiz:alg_001"}])
        self.assertEqual(reply["unlocked"], [])
        # nothing else is planned today, so next_up names the open retry (never null with work to do)
        self.assertEqual((reply["next_up"]["id"], reply["next_up"]["kind"]), ("alg_001", "retry"))
        # Three learners were told "80% passes", then "73%, and 80% completes it", and not why: the reason comes
        # first, and the figures after it.
        why = ("8 of your last 10 answers on it were right, but questions that use the idea in a new setting "
               "count extra (1 of the last 2 right): mastery is 73%, and 80% completes the topic.")
        self.assertEqual(reply["gate"], {"cleared": False, "newly": False, "mastery": 0.73, "why": why})
        # Four right answers, one of them in a new setting, would complete it: 0.81.
        self.assertEqual(reply["retry"], {"available": True, "n": 4, "n_transfer": 1, "needs_transfer": True,
                                          "can_complete": True, "best": 0.8095})
        self.assertEqual(reply["outlook"]["retry"], {"n": 4, "n_transfer": 1, "best": 0.8095, "completes": True})
        self.assertEqual(reply["outlook"]["review"]["completes_with"], "4 of 5")
        self.assertEqual(reply["say"],
                         "8 of 10 right - a pass, but Real Number System is not complete yet. " + why
                         + " One more passed quiz completes it. A short 4-question retry (one of them using the idea in a new setting) is "
                         "available now if you'd like another go: 4 of 4 on it would complete Real Number "
                         "System. Real Number System also comes back for a short review tomorrow."
                         + badges_said(reply))
        self.assertNotIn("nothing to do", reply["say"])
        row = self.row()
        self.assertAlmostEqual(row["mastery"], 0.725)
        self.assertEqual(row["window"], [0] + [1] * 7 + [3, 2])
        self.assertEqual(row["awards"], "q")
        self.assertEqual(row["streak"], 1)
        self.assertNotIn("completed_on", row)
        self.assertEqual(session.status(self.state, CUR, SECOND, START.date())["status"], "locked")

    def test_nine_of_ten_with_both_transfer_questions_right_completes(self):
        reply = self.sit(wrong=("q3",))
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(reply["mastery"]["after"], 0.93)     # 0.925
        self.assertEqual(reply["schedule"]["interval_days"], 6)
        self.assertNotIn("slips", reply["say"])

    def test_a_failed_quiz(self):
        reply = self.sit(wrong=("q1", "q2", "q3", "q4", "q5"))
        self.assertEqual(reply["score"], {"correct": 5, "total": 10, "percent": 50})
        self.assertIs(reply["passed"], False)
        self.assertEqual(reply["schedule"], {"quality": "failed", "interval_days": 1, "next_review": day(1)})
        self.assertEqual(reply["say"], "5 of 10 right, under the 80% passing score for one quiz. The topic "
                                       "completes when its mastery reaches 80%; it is 63% now. A short "
                                       "4-question retry (one of them using the idea in a new setting) is "
                                       "available now as practice, but even a perfect one cannot complete "
                                       "Real Number System today: it would bring mastery to about 73%, so it "
                                       "would still need its next review. Real Number System also comes back "
                                       "for a short review tomorrow." + badges_said(reply))
        self.assertEqual(reply["gate"]["why"], "5 of your last 10 answers on it were right, and all 2 in a "
                                               "new setting: mastery is 63%, and 80% completes the topic.")
        row = self.row()
        self.assertEqual(row["streak"], 0)
        self.assertIsNone(row["last_correct"])
        self.assertEqual(row["last_attempt"], TODAY)
        self.assertEqual(row["ease"], C.EASE_DEFAULT - C.EASE_DOWN)
        self.assertEqual(reply["xp"], [{"amount": C.QUIZ_XP, "reason": "quiz:alg_001"}],
                         "the first quiz earns its XP whatever the score")
        self.assertNotIn("struggle", reply)

    def test_struggle_is_reported_when_flagged(self):
        # The flag rests on the answers, not on a count of quizzes: one bad first quiz
        # with at least STRUGGLE_MIN_ANSWERS answers raises it.
        everything = tuple("q%d" % i for i in range(1, 11))
        self.assertGreaterEqual(len(everything), C.STRUGGLE_MIN_ANSWERS)
        reply = self.sit(quiz=standard_quiz("S"), wrong=everything)
        self.assertEqual(self.row()["attempts"], 1)
        self.assertIs(reply["struggle"]["flag"], True)
        self.assertEqual(reply["struggle"]["detour"], [])      # alg_001 has no prerequisites

    def test_a_quiz_started_yesterday_is_dated_the_day_it_is_recorded(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz), now=later(hours=20))
        reply = self.record(judgments_for(quiz), now=later(hours=20))      # 11:00 the next day
        self.assertEqual(self.row()["last_attempt"], day(1))
        self.assertEqual(reply["schedule"]["next_review"], day(1 + 6))
        self.assertIn("quizzes/2026-12/q-20261221-150000-alg_001.json", reply["dirty"])


class ReviewsOfStartedConcepts(QuizCase):

    def test_a_review_the_plan_serves_is_never_refused_as_locked(self):
        # A concept the learner has been quizzed on is never locked (SPEC-2 2.3), even
        # when its prerequisite's review is overdue, and the plan serves its review.
        self.sit(quiz=standard_quiz("A"))
        self.sit(cid=SECOND, quiz=standard_quiz("B"))
        back = later(days=30)
        today = back.date()
        self.assertNotEqual(session.status(self.state, CUR, SECOND, today)["status"], "locked")
        queue = session.build(self.state, CUR, today)["queue"]
        self.assertIn((SECOND, "review"), [(item["id"], item["kind"]) for item in queue])
        reply = self.sit(cid=SECOND, kind="review", quiz=choice_quiz("C 103", 5), now=back)
        self.assertEqual(reply["score"]["correct"], 5)
        self.assertEqual(self.row(SECOND)["attempts"], 2)
        # A concept never quizzed is still refused while it is locked.
        self.assertRaisesCode("E_LOCKED", self.new, cid="alg_005", quiz=standard_quiz("D"), now=back)


class ExperiencePoints(QuizCase):

    def test_first_quiz_xp_is_given_exactly_once(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q1", "q10"))           # 0.725: not completed
        self.assertEqual(self.xp(), C.QUIZ_XP)
        reply = self.sit(kind="retry", quiz=choice_quiz("B 102", 4, 0), wrong=("q1", "q2", "q3", "q4"))
        self.assertEqual(reply["xp"], [])
        self.assertEqual(self.xp(), C.QUIZ_XP)
        self.assertEqual(self.saved()["xp"]["total"], C.QUIZ_XP)

    def test_mastered_xp_is_given_once(self):
        first = self.sit(quiz=standard_quiz("A"))
        self.assertIn({"amount": C.MASTERED_XP, "reason": "mastered:alg_001"}, first["xp"])
        second = self.sit(quiz=standard_quiz("B 102"), now=later(days=6))
        self.assertEqual(second["xp"], [])
        self.assertEqual(self.xp(), C.QUIZ_XP + C.MASTERED_XP)

    def test_mastered_xp_arrives_when_the_gate_is_first_reached(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q1", "q10"))               # 0.725: not yet
        reply = self.sit(kind="review", quiz=choice_quiz("B 102", 5), now=later(days=1))
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(reply["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_001"},
                                       {"amount": C.MASTERED_XP, "reason": "mastered:alg_001"}])
        self.assertEqual([item["id"] for item in reply["unlocked"]], OPENED_BY_FIRST)
        self.assertIn("is now complete", reply["say"])
        self.assertIn("Unlocked: Order of Operations", reply["say"])

    def test_review_xp_once_per_concept_per_day(self):
        self.sit(quiz=standard_quiz("A"))
        base = self.xp()
        first = self.sit(kind="review", quiz=choice_quiz("B 102", 5), now=later(days=6))
        self.assertEqual(first["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_001"}])
        self.assertEqual(self.row()["review_xp_date"], day(6))
        again = self.sit(kind="review", quiz=choice_quiz("C 103", 5), now=later(days=6, hours=1))
        self.assertEqual(again["xp"], [])
        next_day = self.sit(kind="review", quiz=choice_quiz("D 104", 5), now=later(days=7))
        self.assertEqual(next_day["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_001"}])
        self.assertEqual(self.xp(), base + 2 * C.REVIEW_XP)

    def test_a_standard_or_retry_quiz_earns_no_review_xp(self):
        self.sit(quiz=standard_quiz("A"))
        base = self.xp()
        self.sit(kind="standard", quiz=standard_quiz("B 102"), now=later(days=6))
        self.sit(kind="retry", quiz=choice_quiz("C 103", 4, 0), now=later(days=7))
        self.assertEqual(self.xp(), base)

    def test_level_is_reported_only_when_it_changes(self):
        self.state["xp"]["total"] = C.LEVEL_STEP - C.QUIZ_XP - C.MASTERED_XP
        reply = self.sit(quiz=standard_quiz("A"))
        self.assertEqual(reply["level"], gamify.level(C.LEVEL_STEP))
        self.assertEqual(reply["level"]["level"], 2)
        later_reply = self.sit(kind="review", quiz=choice_quiz("B 102", 5), now=later(days=6))
        self.assertNotIn("level", later_reply)

    def test_finishing_a_module_earns_its_bonus_once(self):
        for cid in ("alg_002", "alg_003", "alg_004", "alg_005"):
            row = store.row(self.state, cid)
            row.update({"attempts": 1, "mastery": 0.9, "window": [1] * 8 + [3, 3], "due": day(30),
                        "last_attempt": day(-1), "last_correct": day(-1), "awards": "qm"})
            store.set_row(self.state, cid, row)
        reply = self.sit(quiz=standard_quiz("A"))
        grant = reply["xp"][2]
        self.assertEqual({key: grant[key] for key in ("amount", "reason", "title")},
                         {"amount": C.MODULE_XP, "reason": "module:alg_m01", "title": "Numbers and Operations"})
        self.assertEqual(self.state["xp"]["modules"], ["alg_m01"])
        self.assertEqual(self.xp(), C.QUIZ_XP + C.MASTERED_XP + C.MODULE_XP)
        again = self.sit(kind="review", quiz=choice_quiz("B 102", 5), now=later(days=6))
        self.assertEqual(again["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_001"}])

    def test_the_streak_follows_quiz_days(self):
        self.sit(quiz=standard_quiz("A"))
        self.sit(kind="review", quiz=choice_quiz("B 102", 5), now=later(days=1))
        streak = self.state["streak"]
        self.assertEqual((streak["current"], streak["longest"], streak["last_active"]), (2, 2, day(1)))


class ReviewAndRetry(QuizCase):

    def setUp(self):
        super().setUp()
        self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))      # 8 of 10, both transfer questions missed

    def test_retry(self):
        self.assertEqual(self.row()["interval"], 1)
        quiz = choice_quiz("R 118", 4, transfers=0)                 # a retry needs no transfer question
        reply = self.sit(kind="retry", quiz=quiz)
        self.assertEqual(reply["kind"], "retry")
        self.assertEqual(reply["score"], {"correct": 4, "total": 4, "percent": 100})
        row = self.row()
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["window"], [1] * 8 + [2, 2] + [1] * 4)
        self.assertEqual(row["last_quiz"], reply["quiz_id"])
        self.assertEqual(row["interval"], 1, "a second quiz on the same day never pushes the review out")
        self.assertEqual(self.events("quiz_record")[-1]["payload"]["kind"], "retry")

    def test_review(self):
        reply = self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        self.assertEqual(reply["kind"], "review")
        self.assertEqual(reply["score"]["total"], 5)
        self.assertEqual(reply["mastery"]["status_before"], "in_progress")
        self.assertEqual(self.row()["attempts"], 2)
        self.assertEqual(len(self.row()["window"]), 15)
        self.assertEqual(self.row()["review_xp_date"], day(1))

    def test_a_review_of_a_placed_concept_is_not_possible_but_a_standard_quiz_is(self):
        row = store.row(self.state, SECOND)
        row.update({"seeded": True, "mastery": C.SEED_MASTERY, "due": day(60), "last_correct": TODAY})
        store.set_row(self.state, SECOND, row)
        self.assertRaisesCode("E_NOT_ATTEMPTED", self.new, cid=SECOND, kind="review", quiz=choice_quiz("P", 5))
        reply = self.sit(cid=SECOND, quiz=standard_quiz("P"), wrong=("q1", "q2", "q3"))
        self.assertEqual(reply["mastery"]["before"], C.SEED_MASTERY)
        self.assertEqual(reply["mastery"]["status_before"], "completed")
        self.assertEqual(reply["mastery"]["status_after"], "in_progress",
                         "real evidence replaces the placement guess")
        self.assertEqual(len(store.row(self.state, SECOND)["window"]), 10)


class TestOut(QuizCase):
    TARGET = "alg_010"

    def all_statuses(self):
        today = START.date()
        return {cid: session.status(self.state, CUR, cid, today)["status"] for cid in CUR.ids()}

    def test_a_pass_seeds_the_prerequisites_and_records_the_quiz(self):
        ancestors = CUR.ancestors(self.TARGET)
        self.assertEqual(len(ancestors), 7)
        before = self.all_statuses()
        reply = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1",))
        after = self.all_statuses()

        self.assertEqual(reply["score"], {"correct": 7, "total": 8, "percent": 88})
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["seeded"], 7)
        self.assertEqual(reply["mastery"]["status_before"], "locked")
        self.assertEqual(reply["mastery"]["status_after"], "completed")
        self.assertEqual(reply["schedule"]["interval_days"], 6)
        for cid in ancestors:
            row = store.row(self.state, cid)
            self.assertEqual((row["seeded"], row["attempts"], row["mastery"]), (True, 0, C.SEED_MASTERY), cid)
            self.assertEqual(row["due"], day(C.SEED_REVIEW_DAYS))
            self.assertEqual(row["last_correct"], TODAY)
            self.assertEqual(after[cid], "completed")
            self.assertNotIn("last_quiz", row)
        row = self.row(self.TARGET)
        self.assertEqual((row["attempts"], row["seeded"]), (1, False))
        self.assertEqual(row["last_quiz"], reply["quiz_id"])
        self.assertEqual(row["awards"], "qm")
        # The reply's list is exactly what a full before/after scan finds.
        opened = [cid for cid in CUR.ids() if before[cid] == "locked" and after[cid] == "available"]
        self.assertEqual(sorted(item["id"] for item in reply["unlocked"]), sorted(opened))
        self.assertIn("alg_011", opened)
        self.assertIn("alg_004", opened)
        self.assertIn("7 earlier concepts are now marked as placed", reply["say"])
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertEqual(store.load_quiz_record(self.home, reply["quiz_id"])["seeded"], ancestors)
        self.assertEqual([event["type"] for event in self.events()][-1], "quiz_record")

    def test_a_pass_leaves_attempted_prerequisites_as_they_are(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q10",))
        earlier = self.row(FIRST)
        reply = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("T", 8, 2))
        self.assertEqual(reply["seeded"], 6)
        self.assertEqual(self.row(FIRST), earlier)
        self.assertIs(self.row(FIRST)["seeded"], False)

    def test_a_test_out_the_learner_asked_for_leaves_the_requests_in_the_same_save(self):
        # C336: the request once left in a second save of its own (a "request_met" event), made
        # by the command line only: when that save failed the command reported a failure for a
        # result that was safely recorded, and a replay of the test-out never cleared it.
        for days, wrong in enumerate((("q1", "q2", "q3"), ())):   # a fail, then a pass the day after
            with self.subTest(wrong=wrong):
                other = {"id": FIRST, "kind": "lesson", "date": TODAY}
                left = [other] if wrong else []     # a pass places it: a student who passed all of precalculus
                #                                     was sent to a lesson in it asked for at setup
                self.state["requests"] = [{"id": self.TARGET, "kind": "testout", "date": TODAY}, other]
                store.commit(self.home, self.state, "request", {"id": self.TARGET, "kind": "testout"}, START)
                before = len(self.events())
                self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("T%d" % (150 + 50 * days), 8, 2),
                         wrong=wrong, now=later(days=days))
                self.assertEqual(self.state["requests"], left)
                self.assertEqual(self.saved().get("requests") or [], left)
                self.assertEqual([event["type"] for event in self.events()][before:],
                                 ["quiz_new", "quiz_submit", "testout_failed" if wrong else "quiz_record"])

    def test_a_fail_changes_nothing_on_the_concept(self):
        reply = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2", "q3"))
        self.assertEqual(reply["score"], {"correct": 5, "total": 8, "percent": 63})
        self.assertIs(reply["passed"], False)
        self.assertNotIn("schedule", reply)
        self.assertNotIn("seeded", reply)
        self.assertEqual(reply["xp"], [])
        self.assertEqual(reply["unlocked"], [])
        self.assertEqual(reply["mastery"], {"before": 0.0, "after": 0.0,
                                            "status_before": "locked", "status_after": "locked"})
        # C090: the result now says when the next test-out opens.
        self.assertEqual(reply["say"], "5 of 8 right - not enough to test out of Solving One-Variable Linear "
                                       "Equations (80% needed). Nothing has changed: it stays where it "
                                       "was in the course. Another test-out on it opens tomorrow, with new "
                                       "questions.")
        # What the test-out showed is kept: the diagnosed
        # mistakes, the day's count and the quiz's id. Nothing about where it stands changes.
        self.assertEqual(set(self.state["concepts"]), {self.TARGET})
        row = self.row(self.TARGET)
        self.assertEqual((row["attempts"], row["mastery"], row["window"], row["due"], row["seeded"]),
                         (0, 0.0, [], None, False))
        self.assertEqual(row["mistakes"][0]["pattern"], KEY_MISCONCEPTION)
        self.assertEqual(row["mistakes"][0]["count"], 3)
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1})
        self.assertEqual(row["last_testout"], reply["quiz_id"])
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertEqual(self.xp(), 0)
        self.assertEqual(self.events("quiz_record"), [])
        failed = self.events("testout_failed")
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["payload"]["n_correct"], 5)
        # The learner still gets the report, and the quiz is closed.
        self.assertDirtyExists(reply)
        self.assertIn("Incorrect", self.read("quizzes/2026-12/%s.md" % reply["quiz_id"]))
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        # Another attempt is allowed, but not the same day (one test-out per concept a day), and not
        # with these questions.
        error = self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.TARGET, kind="testout",
                                      quiz=choice_quiz("U 121", 8, 2))
        self.assertIn("tomorrow", error.fix)
        self.assertRaisesCode("E_STALE_QUIZ", self.new, cid=self.TARGET, kind="testout",
                              quiz=choice_quiz("T", 8, 2), now=later(days=1))
        self.assertEqual(self.row(self.TARGET)["quiz_ids"], [reply["quiz_id"]])
        self.assertEqual(self.new(cid=self.TARGET, kind="testout", quiz=choice_quiz("U 121", 8, 2),
                                  now=later(days=1))["n"], 8)

    def fail_testout(self, tag, now):
        return self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz(tag, 8, 2),
                        wrong=("q1", "q2", "q3"), now=now)

    def test_the_wait_grows_after_each_test_out_that_is_not_passed(self):
        # C090 (the owner's decision): 1 day after the first fail, 3 after the second, 7 from
        # the third. Before, a test-out could be retaken every day without limit.
        self.assertEqual(C.TESTOUT_WAIT_DAYS, (1, 3, 7))
        first = self.fail_testout("T", START)
        self.assertTrue(first["say"].endswith("Another test-out on it opens tomorrow, with new questions."),
                        first["say"])
        second = self.fail_testout("U 121", later(days=1))
        self.assertTrue(second["say"].endswith("Another test-out on it opens on Friday, December 25, with new "
                                               "questions."), second["say"])
        self.assertEqual(self.row(self.TARGET)["testouts"], {"date": day(1), "n": 1})
        # nothing new is stored for this: the fields the row already kept say it
        self.assertEqual(set(self.state["concepts"][self.TARGET]),
                         {"mistakes", "testouts", "last_testout", "quiz_ids"})
        self.assertEqual(self.row(self.TARGET)["quiz_ids"], [second["quiz_id"], first["quiz_id"]])
        for days in (3, 1, 2):
            error = self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.TARGET, kind="testout",
                                          quiz=choice_quiz("V 232", 8, 2), now=later(days=days))
        self.assertEqual(error.message, "Solving One-Variable Linear Equations was last tested out of on "
                                        "2026-12-22 without a pass, and its next test-out opens on Friday, "
                                        "December 25 (the wait grows with each one: 1 day, then 3, then 7).")
        self.assertEqual(error.fix, "Learn it with a lesson, or test out on Friday, December 25 with fresh "
                                    "questions.")
        self.fail_testout("V 232", later(days=4))
        for days in (5, 10):
            self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.TARGET, kind="testout",
                                  quiz=choice_quiz("W 343", 8, 2), now=later(days=days))
        self.fail_testout("W 343", later(days=11))
        self.assertRaisesCode("E_TESTOUT_LIMIT", self.new, cid=self.TARGET, kind="testout",
                              quiz=choice_quiz("X 454", 8, 2), now=later(days=17))
        passed = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("X 454", 8, 2), now=later(days=18))
        self.assertIs(passed["passed"], True)
        self.assertNotIn("opens", passed["say"])

    def short_testout(self, tag="T", now=START, aside=("q1", "q2", "q3")):
        quiz = choice_quiz(tag, 8, 2)
        self.new(cid=self.TARGET, kind="testout", quiz=quiz, now=now)
        self.submit(answers_for(quiz), now=now)
        judgments = judgments_for(quiz)
        judgments["judgments"].update({qid: {"set_aside": "repeat"} for qid in aside})
        return self.record(judgments, now=now)

    def test_a_test_out_left_with_fewer_than_six_answers_is_not_a_pass(self):
        # C089 (the owner's decision): three right answers set aside as repeats left "5 of 5
        # right", a pass that placed everything the test-out vouches for on less evidence
        # than completes one concept. It is not a pass now, and the sitting does not count
        # against the once-a-day limit.
        self.assertEqual(C.QUIZ_KINDS["testout"][1], 6)
        reply = self.short_testout()
        self.assertEqual(reply["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertIs(reply["passed"], False)
        self.assertNotIn("seeded", reply)
        self.assertEqual(reply["say"], "5 of 5 right, but a test-out needs 6 answers that count and this one "
                                       "has 5 with the repeated questions set aside, so it is not a pass. "
                                       "Nothing has changed: Solving One-Variable Linear Equations stays where "
                                       "it was in the course. A fresh test-out on it can be taken right away, "
                                       "with new questions.")
        row = self.row(self.TARGET)
        self.assertEqual((row["attempts"], row["mastery"], row["seeded"]), (0, 0.0, False))
        self.assertEqual(set(self.state["concepts"]), {self.TARGET}, "nothing was placed")
        self.assertIsNone(row.get("testouts"), "not counted against the day")
        self.assertEqual(row["last_testout"], reply["quiz_id"])
        self.assertEqual(self.events("testout_failed")[0]["payload"]["n_correct"], 5)
        # its questions are still not asked again, and a fresh test-out can follow at once
        self.assertRaisesCode("E_STALE_QUIZ", self.new, cid=self.TARGET, kind="testout",
                              quiz=choice_quiz("T", 8, 2), now=later(minutes=20))
        again = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("U 121", 8, 2), now=later(minutes=30))
        self.assertIs(again["passed"], True)

    def test_a_test_out_that_passed_only_on_a_wrongly_keyed_answer_is_not_a_pass(self):
        # C037: ten questions, eight right, one of the eight credited by a wrong key. With it
        # the test-out passed and placed seven concepts; left out, it is 7 of 9, under the
        # passing score, and nothing is placed.
        quiz = choice_quiz("T", 10, 2)
        self.new(cid=self.TARGET, kind="testout", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1", "q2")))
        reply = self.record({"judgments": {"q3": {"set_aside": "invalid"}}})
        self.assertEqual(reply["score"], {"correct": 7, "total": 9, "percent": 78})
        self.assertIs(reply["passed"], False)
        self.assertNotIn("seeded", reply)
        self.assertEqual(set(self.state["concepts"]), {self.TARGET}, "nothing was placed")
        self.assertEqual(self.row(self.TARGET)["attempts"], 0)
        self.assertEqual(self.events("testout_failed")[0]["payload"]["questions"][2],
                         {"id": "q3", "verdict": "correct", "set_aside": "invalid"})

    def test_a_test_out_left_with_fewer_than_six_answers_by_wrong_keys_is_not_a_pass_either(self):
        # C037 with C089: fewer than six counted answers place nothing, whatever the reason
        # the others were left out, and the sentence names the true reason.
        quiz = choice_quiz("T", 8, 2)
        self.new(cid=self.TARGET, kind="testout", quiz=quiz)
        self.submit(answers_for(quiz))
        marks = {"q1": {"set_aside": "invalid"}, "q2": {"set_aside": "invalid"}, "q3": {"set_aside": "invalid"}}
        reply = self.record({"judgments": marks})
        self.assertEqual(reply["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertIs(reply["passed"], False)
        self.assertNotIn("seeded", reply)
        self.assertTrue(reply["say"].startswith(
            "5 of 5 right, but a test-out needs 6 answers that count and this one has 5 with the questions "
            "whose answer key was wrong set aside, so it is not a pass."), reply["say"])
        self.assertEqual(set(self.state["concepts"]), {self.TARGET}, "nothing was placed")

    def test_the_sentence_names_both_reasons_when_both_left_questions_out(self):
        # C037
        quiz = choice_quiz("T", 8, 2)
        self.new(cid=self.TARGET, kind="testout", quiz=quiz)
        self.submit(answers_for(quiz))
        marks = {"q1": {"set_aside": "invalid"}, "q2": {"set_aside": "repeat"}, "q3": {"set_aside": "repeat"}}
        reply = self.record({"judgments": marks})
        self.assertTrue(reply["say"].startswith(
            "5 of 5 right, but a test-out needs 6 answers that count and this one has 5 with the questions "
            "that repeated an earlier one or had a wrong answer key set aside, so it is not a pass."), reply["say"])

    def test_the_sentence_says_question_when_one_was_left_out(self):
        # C037: a six-question test-out with one wrongly keyed question has five answers
        # that count; the sentence spoke of "the questions" whose key was wrong.
        for tag, reason, words in (("T", "invalid", "the question whose answer key was wrong"),
                                   ("U 131", "repeat", "the repeated question")):
            quiz = choice_quiz(tag, 6, 1)
            self.new(cid=self.TARGET, kind="testout", quiz=quiz)
            self.submit(answers_for(quiz))
            reply = self.record({"judgments": {"q1": {"set_aside": reason}}})
            self.assertIs(reply["passed"], False)
            self.assertTrue(reply["say"].startswith(
                "5 of 5 right, but a test-out needs 6 answers that count and this one has 5 with %s set "
                "aside, so it is not a pass." % words), reply["say"])

    def test_six_counted_answers_are_enough_for_a_test_out(self):
        # C089: the least a test-out may ask is the least that may count.
        reply = self.short_testout(aside=("q1", "q2"))
        self.assertEqual((reply["score"]["total"], reply["passed"]), (6, True))
        self.assertEqual(reply["seeded"], 7)

    def test_a_short_test_out_does_not_lengthen_the_wait(self):
        # C089 with C090: after a real fail the next day's short sitting is not a second fail.
        self.fail_testout("T", START)
        self.short_testout("U 121", now=later(days=1))
        self.assertEqual(self.row(self.TARGET)["testouts"], {"date": day(0), "n": 1})
        self.assertEqual(self.new(cid=self.TARGET, kind="testout", quiz=choice_quiz("V 232", 8, 2),
                                  now=later(days=1, minutes=30))["n"], 8)

    def test_one_wrong_answer_never_keeps_a_passed_test_out_from_completing_its_topic(self):
        # 1.22 (the owner's decision): 7 of 8 with the miss in a new setting gave 78%, so what the pass was
        # said to open stayed locked.
        for n in (6, 8, 10):
            with self.subTest(n=n):
                self.setUp()
                reply = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("T", n, 2), wrong=("q%d" % n,))
                self.assertIs(reply["passed"], True)
                self.assertEqual(reply["mastery"]["status_after"], "completed")
                self.assertGreaterEqual(self.row(self.TARGET)["mastery"], C.GATE)
                self.assertIn("alg_011", [item["id"] for item in reply["unlocked"]])
                self.assertIn("is now complete", reply["say"])

    def test_a_standard_quiz_with_one_wrong_is_scored_as_before(self):
        reply = self.sit(quiz=choice_quiz("S", 8, 2), wrong=("q8",))
        self.assertEqual((reply["passed"], reply["mastery"]["status_after"]), (True, "in_progress"))

    def test_a_pass_under_the_gate_still_seeds_and_comes_back_tomorrow(self):
        reply = self.sit(cid=self.TARGET, kind="testout", quiz=choice_quiz("T", 10, 2), wrong=("q1", "q10"))
        self.assertIs(reply["passed"], True)
        # A learner was told that the topic they had just passed "is now open": the list is of what follows.
        self.assertNotIn(self.TARGET, [item["id"] for item in reply["unlocked"]])
        self.assertTrue(reply["unlocked"])
        self.assertEqual(reply["mastery"]["status_after"], "in_progress")
        self.assertEqual(reply["schedule"]["interval_days"], 1)
        self.assertEqual(reply["seeded"], 7)


class Placement(QuizCase):
    placed = False

    def placement_quiz(self):
        return [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]

    def test_placement_routes_to_the_placement_module(self):
        quiz = self.placement_quiz()
        started = self.new(cid=None, kind="placement", quiz=quiz)
        self.assertEqual(started["quiz_id"], "q-20261221-150000-placement")
        self.assertIsNone(started["concept"])
        self.assertEqual(started["n"], 6)
        self.assertNoKey(started)
        self.assertNotIn("concept_id", json.dumps(started))
        self.submit(answers_for(quiz, wrong=("q3", "q4", "q5", "q6")))
        reply = self.record(None)

        self.assertEqual(reply["kind"], "placement")
        self.assertEqual(reply["score"], {"correct": 2, "total": 6, "percent": 33})
        self.assertEqual((reply["correct"], reply["total"], reply["rung"]), (2, 6, 2))
        seeded = [cid for cid, row in self.state["concepts"].items() if row.get("seeded")]
        self.assertEqual(reply["seeded"], len(seeded))
        # Two rungs: both modules and everything beneath the two probes.
        expected = set(CUR.module_concepts("alg_m01") + CUR.module_concepts("alg_m02"))
        for probe in ("alg_010", "alg_011"):
            expected.update(CUR.ancestors(probe) + [probe])
        self.assertEqual(set(seeded), expected)
        self.assertEqual(reply["start"]["kind"], "new")
        self.assertIn("2 of 6", reply["say"])
        self.assertEqual(reply["review"][0]["concept_id"], "alg_010")
        self.assertEqual(reply["review"][2]["correct_answer"], "second choice")

        self.assertIs(self.state["onboarding"]["complete"], True)
        self.assertEqual(self.state["onboarding"]["placement"]["passed"], ["alg_010", "alg_011"])
        self.assertEqual(self.saved()["onboarding"], self.state["onboarding"])
        kinds = [event["type"] for event in self.events()]
        self.assertEqual(kinds, ["init", "quiz_new", "quiz_submit", "placement"])
        # No per-concept quiz bookkeeping: nothing was attempted, no XP, no quiz on any row.
        for row in self.state["concepts"].values():
            self.assertNotIn("attempts", row)
            self.assertNotIn("last_quiz", row)
        self.assertEqual(self.xp(), 0)
        self.assertDirtyExists(reply)
        self.assertIn("quizzes/2026-12/q-20261221-150000-placement.md", reply["dirty"])
        self.assertIn("# Placement check", self.read("quizzes/2026-12/q-20261221-150000-placement.md"))
        self.assertEqual(quizflow.status(self.home, self.state, START), {"pending": False})
        self.assertEqual(reply["removed"], ["pending/quiz.json"])
        self.assertEqual(reply["projects_unlocked"], [{"id": "alg_proj_01", "title": "Order Matters"}])

    def test_a_quiz_may_not_reuse_the_placement_question_on_its_concept(self):
        # C088: the repeat check read only the quizzes filed under the concept, and a
        # placement check is filed under none, so the first check after a low placement
        # could ask the very question placement had just shown the answer to.
        quiz = self.placement_quiz()
        placed = self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q3", "q4", "q5", "q6")))
        self.record(None)
        self.assertEqual(quiz[0]["concept_id"], "alg_010")
        check = choice_quiz("C 77", 6, 1)
        check[2] = mc("Probe alg_010")                      # the placement question, word for word
        error = self.assertRaisesCode("E_STALE_QUIZ", self.new, cid="alg_010", kind="check", quiz=check,
                                      now=later(days=3))
        self.assertEqual(error.message, "q3 repeats a question word for word from the Placement check of "
                                        "2026-12-21.")
        # put back from another device, a sitting recorded before this was refused is still carried
        with store.replay_origin(later(days=3)):
            self.assertEqual(self.new(cid="alg_010", kind="check", quiz=check, now=later(days=3))["n"], 6)
        quizflow.discard(self.home, self.state, later(days=3))
        # the placement question on another concept is not this concept's, and the whole
        # placement sheet is not compared as one quiz
        check[2] = mc("Probe alg_011")
        self.assertEqual(self.new(cid="alg_010", kind="check", quiz=check, now=later(days=3))["n"], 6)
        self.assertEqual(self.row("alg_010").get("quiz_ids"), None, "nothing new is kept on the row")
        self.assertTrue(placed["quiz_id"].endswith("-placement"))

    def test_placement_questions_must_match_the_probes(self):
        quiz = self.placement_quiz()
        replaced = quiz[5]["concept_id"]
        quiz[5]["concept_id"] = "alg_001"
        error = self.assertRaisesCode("E_BAD_QUIZ", self.new, cid=None, kind="placement", quiz=quiz)
        self.assertIn(replaced, error.message)

    def test_a_concept_given_with_placement_is_ignored(self):
        started = self.new(cid=FIRST, kind="placement", quiz=self.placement_quiz())
        self.assertIsNone(started["concept"])

    def test_placement_can_be_recorded_after_a_skip(self):
        quiz = self.placement_quiz()
        self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q2", "q3", "q4", "q5", "q6")))
        placement.skip(self.home, self.state, CUR, START)
        reply = self.record(None)
        self.assertEqual(reply["rung"], 1)
        self.assertIs(self.state["onboarding"]["placement"]["late"], True)
        self.assertIn("alg_010", [cid for cid, row in self.state["concepts"].items() if row.get("seeded")])

    def test_a_placement_check_takes_no_marks(self):
        # C386: a placement check has no earlier quiz to repeat and no new setting to judge,
        # so "set_aside" and "not_transfer" are refused on it. Without the refusal the reply
        # would give two different scores.
        quiz = self.placement_quiz()
        quiz[0]["is_transfer"] = True
        self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q3", "q4", "q5", "q6")))
        # C037: the same for a question whose key was wrong. A placement check's credit is
        # provisional; teaching and quizzing the concept puts it right.
        for marks, named in (({"q2": {"set_aside": "repeat"}}, "q2"),
                             ({"q2": {"set_aside": "invalid"}}, "q2"),
                             ({"q1": {"not_transfer": True}}, "q1"),
                             ({"q1": {"not_transfer": True}, "q2": {"set_aside": "repeat"}}, "q1 and q2")):
            error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, {"judgments": marks})
            self.assertIn("%s: a placement check takes no" % named, error.message)
            self.assertEqual(self.state["concepts"], {})
            self.assertEqual(self.events("placement"), [])
            self.assertIs(quizflow.status(self.home, self.state, START)["pending"], True)
        reply = self.record(None)
        self.assertEqual(reply["score"], {"correct": 2, "total": 6, "percent": 33})
        self.assertEqual((reply["correct"], reply["total"], reply["rung"]), (2, 6, 2))

    def test_placement_cannot_be_recorded_once_a_real_placement_is_in(self):
        quiz = self.placement_quiz()
        self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz))
        self.state["onboarding"] = {"complete": True, "placement": {
            "date": TODAY, "correct": 1, "total": 6, "passed": [], "rung": 0, "seeded": 0, "skipped": False}}
        self.assertRaisesCode("E_ALREADY_PLACED", self.record, None)
        self.assertEqual(self.state["concepts"], {})


class OneScoreScale(QuizCase):
    """The percent and the pass both count the answers counted right; partial credit on written
    answers are listed, never added in."""

    def test_nine_right_and_a_half_marked_written_answer(self):
        quiz = standard_quiz()
        quiz[9] = free("A explain 10", transfer=True)
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        reply = self.record({"q8": {"score": 1}, "q10": {"score": 0.5}})
        self.assertEqual(reply["score"], {"correct": 9, "total": 10, "percent": 90,
                                          "partial_credit": [{"question": 10, "score": 0.5, "counted": "wrong"}]})
        self.assertTrue(reply["say"].startswith("9 of 10 right (partial credit on question 10) - a pass"),
                        reply["say"])
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Score: 9 of 10 right (90%)** - Pass", report)
        self.assertIn("Partial credit: question 10 earned 0.5 of its credit (counted as wrong).", report)

    # C422: the report printed a score to two decimal places, so 0.699, 0.6951 and 16/23 all
    # read "earned 0.7 of its credit (counted as wrong). A written answer counts as right from
    # 0.7." The decision was right (it is made on the whole number); the line contradicted it.
    UNDER_THE_BAR = "just under 0.7"
    SCORES_AND_HOW_THEY_READ = (       # the score sent, how it counts, how the report shows it
        (0.69, "wrong", "0.69"),
        (0.694, "wrong", "0.69"),
        (16 / 23.0, "wrong", UNDER_THE_BAR),
        (0.6951, "wrong", UNDER_THE_BAR),
        (0.699, "wrong", UNDER_THE_BAR),
        (0.7 * 3 / 3, "wrong", UNDER_THE_BAR),      # 0.6999999999999998
        (0.7, "right", "0.7"),
        (0.7049, "right", "0.7"),
        (0.75, "right", "0.75"))

    def test_the_report_never_shows_a_score_under_the_bar_as_the_bar(self):
        quiz = [free("A explain %d" % n, transfer=n > 7) for n in range(1, 10)]
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        sent = {"q%d" % n: {"score": score}
                for n, (score, _counted, _shown) in enumerate(self.SCORES_AND_HOW_THEY_READ, start=1)}
        self.assertLess(sent["q6"]["score"], C.FREE_RESPONSE_PASS, "the sixth row is a score under the bar")
        reply = self.record(sent)
        # The decision is made on the number as it was sent, and the reply keeps that number.
        self.assertEqual(reply["score"], {"correct": 3, "total": 9, "percent": 33, "partial_credit": [
            {"question": n, "score": score, "counted": counted}
            for n, (score, counted, _shown) in enumerate(self.SCORES_AND_HOW_THEY_READ, start=1)]})
        self.assertEqual([entry["verdict"] for entry in reply["review"]], ["incorrect"] * 6 + ["correct"] * 3)
        line = next(part for part in self.read("quizzes/2026-12/%s.md" % reply["quiz_id"]).split("\n\n")
                    if part.startswith("Partial credit"))
        self.assertEqual(line, "Partial credit: " + "; ".join(
            "question %d earned %s of its credit (counted as %s)" % (n, shown, counted)
            for n, (_score, counted, shown) in enumerate(self.SCORES_AND_HOW_THEY_READ, start=1))
            + ". A written answer counts as right from 0.7. Partial credit shows how much of its credit an "
              "answer earned; it does not change the count or the pass.")
        # No score counted as wrong reads as the number the next sentence calls right.
        self.assertNotIn("earned 0.7 of its credit (counted as wrong)", line)

    # C443: the same line at its two ends. Only a score above 0 and under 1 is listed as partial
    # credit, yet 0.999 read "earned 1 of its credit" and 0.004 "earned 0 of its credit": the
    # one as all of it, the other as none, under the words "Partial credit".
    AT_THE_ENDS = (                    # the score sent, how it counts, how the report shows it
        (0.999, "right", "just under 1"),
        (0.9951, "right", "just under 1"),
        (0.994, "right", "0.99"),
        (0.99, "right", "0.99"),
        (0.01, "wrong", "0.01"),
        (0.005, "wrong", "0.01"),
        (0.0049, "wrong", "just over 0"),
        (0.004, "wrong", "just over 0"),
        (1e-9, "wrong", "just over 0"))

    def test_the_report_never_shows_a_part_of_the_credit_as_all_of_it_or_as_none(self):
        quiz = [free("A explain %d" % n, transfer=n > 7) for n in range(1, 10)]
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        reply = self.record({"q%d" % n: {"score": score}
                             for n, (score, _counted, _shown) in enumerate(self.AT_THE_ENDS, start=1)})
        # The number itself is kept as it was sent; only how the report reads it changed.
        self.assertEqual(reply["score"]["partial_credit"],
                         [{"question": n, "score": score, "counted": counted}
                          for n, (score, counted, _shown) in enumerate(self.AT_THE_ENDS, start=1)])
        line = next(part for part in self.read("quizzes/2026-12/%s.md" % reply["quiz_id"]).split("\n\n")
                    if part.startswith("Partial credit"))
        self.assertEqual(line, "Partial credit: " + "; ".join(
            "question %d earned %s of its credit (counted as %s)" % (n, shown, counted)
            for n, (_score, counted, shown) in enumerate(self.AT_THE_ENDS, start=1))
            + ". A written answer counts as right from 0.7. Partial credit shows how much of its credit an "
              "answer earned; it does not change the count or the pass.")
        self.assertNotIn("earned 1 of its credit", line)
        self.assertNotIn("earned 0 of its credit", line)

    def test_full_credit_and_none_are_not_partial_credit_and_draw_no_line(self):
        quiz = standard_quiz()
        quiz[9] = free("A explain 10", transfer=True)
        self.new(quiz=quiz)
        self.submit(answers_for(quiz))
        reply = self.record({"q8": {"score": 1}, "q10": {"score": 0}})
        self.assertNotIn("partial_credit", reply["score"])
        self.assertNotIn("Partial credit", self.read("quizzes/2026-12/%s.md" % reply["quiz_id"]))

    def test_one_score_under_the_bar_decides_the_quiz_and_the_report_says_which_way(self):
        # The audit's table: one written answer and one other miss put eight questions at the
        # passing score, so the written score alone decides, and the report must not blur it.
        for score, counted, shown in self.SCORES_AND_HOW_THEY_READ:
            with self.subTest(score=score):
                QuizCase.setUp(self)        # a fresh learner for each row
                quiz = choice_quiz("A", 8, 2)
                quiz[0] = free("A explain 1")
                self.new(quiz=quiz)
                self.submit(answers_for(quiz, wrong=("q2",)))
                reply = self.record({"q1": {"score": score}})
                right = counted == "right"
                self.assertEqual((reply["score"]["correct"], reply["passed"]), (7, True) if right else (6, False))
                report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
                self.assertIn("**Score: %s" % ("7 of 8 right (88%)** - Pass" if right
                                               else "6 of 8 right (75%)** - Not a pass yet"), report)
                self.assertIn("Partial credit: question 1 earned %s of its credit (counted as %s). A written "
                              "answer counts as right from 0.7." % (shown, counted), report)

    def test_a_test_out_with_a_half_mark_is_judged_on_the_count(self):
        quiz = choice_quiz("T", 8, 2)
        quiz[2] = free("T explain 3")
        self.new(cid="alg_010", kind="testout", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",)))
        reply = self.record({"q3": {"score": 0.5}})
        self.assertEqual(reply["score"]["percent"], 75)
        self.assertIs(reply["passed"], False)
        self.assertTrue(reply["say"].startswith("6 of 8 right (partial credit on question 3) - not enough to "
                                                "test out"), reply["say"])

    def test_six_of_eight_and_a_half_mark_is_stored_as_not_passed(self):
        quiz = choice_quiz("A", 8, 2)
        quiz[2] = free("A explain 3")
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",)))
        reply = self.record({"q3": {"score": 0.5}})
        self.assertEqual(self.row()["recent"], [{"date": TODAY, "kind": "standard", "percent": 75,
                                                 "quiz_id": reply["quiz_id"], "passed": False}])
        self.assertIs(session.quiz_passed(self.row()["recent"][0]), False)

    def test_a_review_with_a_written_answer_counted_right_is_a_pass_for_the_plan(self):
        self.set_rows({FIRST: completed_row(due=day(0))})
        quiz = choice_quiz("V", 5)
        quiz[4] = free("V explain 5", transfer=True)
        self.new(kind="review", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q1",)))
        reply = self.record({"q5": {"score": 0.75}})
        self.assertEqual(self.row()["recent"][0], {"date": TODAY, "kind": "review", "percent": 80,
                                                   "quiz_id": reply["quiz_id"], "passed": True})
        due = self.row()["due"]
        items = [item for item in session.build(self.state, CUR, due)["queue"] if item["id"] == FIRST]
        self.assertEqual([(item["kind"], item.get("refresh")) for item in items], [("review", False)],
                         "a plain review, not a refresh")


class LoweringMarks(QuizCase):
    """A right answer can be set aside (it repeated an earlier question, so the learner had
    seen its answer) or counted as an ordinary question (it did not really use the idea in
    a new setting). A faulty question is set aside, and the label corrected,
    whatever the answer was (C042)."""

    def setUp(self):
        super().setUp()
        self.quiz = standard_quiz()
        self.new(quiz=self.quiz)

    def record_with(self, wrong, extra):
        self.submit(answers_for(self.quiz, wrong=wrong))
        judgments = judgments_for(self.quiz, wrong=wrong)
        judgments["judgments"].update(extra)
        return self.record(judgments)

    def test_a_right_answer_set_aside_is_left_out_of_the_score_and_the_window(self):
        reply = self.record_with(("q1",), {"q3": {"set_aside": "repeat"}})
        self.assertEqual(reply["score"], {"correct": 8, "total": 9, "percent": 89})
        self.assertIs(reply["passed"], True)
        self.assertEqual(self.row()["window"], [0] + [1] * 6 + [3, 3])
        self.assertEqual(self.row()["recent"][0]["percent"], 89)
        entry = [item for item in reply["review"] if item["id"] == "q3"][0]
        self.assertEqual(entry["counted"], "left out: repeated an earlier question")
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("## Question 3 - Correct (left out: repeated an earlier question)", report)
        self.assertEqual(report.count("## Question"), 10, "the report still lists every question")
        payload = self.events("quiz_record")[0]["payload"]
        self.assertEqual(payload["questions"][2], {"id": "q3", "verdict": "correct", "set_aside": "repeat"})

    def test_a_right_answer_under_a_wrong_key_is_left_out_and_counts_neither_way(self):
        # C037: the key credited a wrong answer. The tutor could not take the credit back,
        # and the one mark that worked said "repeated an earlier question", which was
        # untrue. "set_aside": "invalid" leaves the question out for the true reason.
        reply = self.record_with(("q1",), {"q3": {"set_aside": "invalid",
                                                  "feedback": "My key was wrong: the answer is 11, not 12."}})
        self.assertEqual(reply["score"], {"correct": 8, "total": 9, "percent": 89})
        self.assertIs(reply["passed"], True)
        self.assertEqual(self.row()["window"], [0] + [1] * 6 + [3, 3])
        self.assertEqual(self.row()["recent"][0]["percent"], 89)
        entry = [item for item in reply["review"] if item["id"] == "q3"][0]
        self.assertEqual((entry["verdict"], entry["counted"]), ("correct", "left out: the answer key was wrong"))
        self.assertEqual(entry["feedback"], "My key was wrong: the answer is 11, not 12.")
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertEqual(report.count("## Question"), 10, "the report still lists every question")
        section = report.split("## Question 3 - ")[1].split("## Question")[0]
        self.assertTrue(section.startswith("Not counted (left out: the answer key was wrong)\n"), section)
        self.assertNotIn("Correct", section)
        self.assertNotIn("**Explanation:**", section, "the explanation was written with the wrong key")
        self.assertNotIn(KEY_EXPLANATION, section)
        self.assertTrue(section.rstrip().endswith(
            "**Answer key:** this question or its answer key was wrong, so its explanation is left out; the "
            "question counts neither for nor against you.\n\n"
            "**Feedback:** My key was wrong: the answer is 11, not 12."), section)
        self.assertNotIn("repeated an earlier question", report)
        payload = self.events("quiz_record")[0]["payload"]
        self.assertEqual(payload["questions"][2], {"id": "q3", "verdict": "correct", "set_aside": "invalid"})
        self.assertEqual((payload["n_correct"], payload["total"]), (8, 9))

    def test_the_same_answers_without_the_mark_count_the_false_credit(self):
        # C037: the other half of the comparison above.
        reply = self.record_with(("q1",), {})
        self.assertEqual(reply["score"], {"correct": 9, "total": 10, "percent": 90})

    def test_a_faulty_question_that_was_missed_or_left_blank_is_left_out(self):
        """A question nobody could answer cost the learner a mark, and nothing could take it out."""
        answers = answers_for(self.quiz, wrong=("q1",))
        answers["answers"]["q2"] = ""
        self.submit(answers)
        judgments = judgments_for(self.quiz)
        judgments["judgments"].update(dict.fromkeys(("q1", "q2"), {"set_aside": "invalid"}))
        reply = self.record(judgments)
        self.assertEqual(reply["score"], {"correct": 8, "total": 8, "percent": 100})
        self.assertEqual((self.row()["mistakes"], len(self.row()["window"])), ([], 8))
        self.assertEqual([item["counted"] for item in reply["review"] if item["id"] in ("q1", "q2")],
                         ["left out: the answer key was wrong"] * 2)

    def test_a_keyed_correct_answer_is_still_never_marked_wrong(self):
        # C037 (the owner's decision): a neutral removal, not a downgrade.
        self.submit(answers_for(self.quiz))
        for judgment in ({"override": "incorrect", "basis": "key_error"}, {"verdict": "incorrect"},
                         {"override": "incorrect", "set_aside": "invalid"}):
            judgments = judgments_for(self.quiz)
            judgments["judgments"]["q3"] = judgment
            error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
            self.assertIn("a correct answer cannot be overridden to incorrect", error.message)
            self.assertIn('"set_aside": "invalid"', error.fix)
        self.assertEqual(self.state["concepts"], {})

    def test_setting_aside_a_wrong_answer_is_refused(self):
        self.submit(answers_for(self.quiz, wrong=("q1",)))
        judgments = judgments_for(self.quiz)
        judgments["judgments"]["q1"] = {"set_aside": "repeat"}
        error = self.assertRaisesCode("E_BAD_JUDGMENT", self.record, judgments)
        self.assertIn("q1", error.message)
        self.assertEqual(self.state["concepts"], {})

    def test_a_transfer_question_counted_as_ordinary_lowers_mastery(self):
        # With both transfer questions right the transfer term is 1.0; counting q9 as an
        # ordinary question leaves one transfer answer, too few to count apart, so mastery is
        # the plain accuracy: 0.9, not 0.925.
        reply = self.record_with(("q1",), {"q9": {"not_transfer": True}})
        self.assertEqual(self.row()["window"], [0] + [1] * 7 + [1, 3])
        self.assertEqual(self.row()["mastery"], 0.9)
        self.assertEqual(reply["mastery"]["after"], 0.9)
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Note:** Counted as an ordinary question, not one in a new setting.", report)

    def test_a_wrong_answer_counted_as_ordinary_is_an_ordinary_miss(self):
        # C042: this test held that "not_transfer" is refused on a wrong answer, "which
        # already counts for nothing". It does count: a miss in a new setting brings 8 of 10
        # to 73%, not complete, where an ordinary miss leaves 80% and completes the concept.
        # So the label is corrected on a wrong answer too.
        reply = self.record_with(("q3", "q9"), {"q9": {"not_transfer": True, "error_pattern": "sign_slip"}})
        self.assertEqual(reply["score"], {"correct": 8, "total": 10, "percent": 80})
        self.assertEqual(self.row()["window"], [1, 1, 0] + [1] * 5 + [0, 3])
        self.assertEqual((self.row()["mastery"], reply["gate"]["cleared"]), (0.8, True))
        self.assertEqual([item["id"] for item in reply["unlocked"]], OPENED_BY_FIRST)
        mistake = [item for item in self.row()["mistakes"] if item["pattern"] == "sign_slip"][0]
        self.assertIs(mistake["transfer"], False)
        entry = [item for item in reply["review"] if item["id"] == "q9"][0]
        self.assertEqual((entry["verdict"], entry["counted"]), ("incorrect", "counted as an ordinary question"))
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Note:** Counted as an ordinary question, not one in a new setting.",
                      report.split("## Question 9 - Incorrect")[1].split("## Question")[0])

    def test_the_same_answers_with_the_miss_in_a_new_setting_do_not_complete_the_concept(self):
        # C042: the other half of the comparison above.
        reply = self.record_with(("q3", "q9"), {})
        self.assertEqual((self.row()["mastery"], reply["gate"]["cleared"]), (0.725, False))
        self.assertEqual(reply["unlocked"], [])


class WhatMasteryNeeds(QuizCase):
    """The reply says, in whole percents, why mastery moved and what a perfect retry or review
    could still do."""

    def assertNoDecimal(self, text):
        self.assertIsNone(re.search(r"\d\.\d", text), text)

    def test_every_sentence_for_the_learner_gives_whole_percents(self):
        first = self.sit(quiz=standard_quiz("A"), wrong=("q1", "q2", "q10"))
        second = self.sit(kind="review", quiz=choice_quiz("V 122", 5), wrong=("q1",), now=later(days=1))
        for reply in (first, second):
            self.assertNoDecimal(reply["gate"]["why"])
            self.assertNoDecimal(reply["mastery"]["why"])
            self.assertNoDecimal(reply["say"])

    # C429: a first quiz of 6 of 8 whose two questions in a new setting were both right puts
    # mastery at 81%: under the passing score for one quiz, and the topic is complete, for the
    # first time (First Mastery, lessons unlocked). The sentence said it "stays complete": the
    # branch for a quiz that was not passed took a cleared gate for one cleared before.
    # Eight questions, q7 and q8 in a new setting: the wrong answers, the score, the pass, the
    # gate (cleared, newly) and the sentence about the topic.
    FIRST_QUIZZES = (
        ((), 8, True, (True, True),
         "8 of 8 right - a pass, and Real Number System is now complete. Real Number System comes back for "
         "review on Sunday, December 27."),
        (("q1", "q2"), 6, False, (True, True),
         "6 of 8 right, under the 80% passing score for one quiz. Real Number System is now complete: its "
         "mastery is 81%, and 80% completes the topic. Real Number System comes back for review tomorrow."),
        (("q7",), 7, True, (False, False),
         "7 of 8 right - a pass, but Real Number System is not complete yet. 7 of your last 8 answers on it "
         "were right, but questions that use the idea in a new setting count extra (1 of the last 2 right): "
         "mastery is 78%, and 80% completes the topic."),
        (("q7", "q8"), 6, False, (False, False),
         "6 of 8 right, under the 80% passing score for one quiz. The topic completes when its mastery reaches "
         "80%; it is 56% now."),
        (("q1", "q2", "q3"), 5, False, (False, False),
         "5 of 8 right, under the 80% passing score for one quiz. The topic completes when its mastery reaches "
         "80%; it is 72% now."))

    def test_a_quiz_under_the_passing_score_that_completes_the_topic_says_it_is_now_complete(self):
        for wrong, right, passed, (cleared, newly), says in self.FIRST_QUIZZES:
            with self.subTest(wrong=wrong):
                QuizCase.setUp(self)            # a fresh learner for each row
                reply = self.sit(quiz=choice_quiz("A", 8, 2), wrong=wrong)
                self.assertEqual((reply["score"]["correct"], reply["passed"]), (right, passed))
                self.assertEqual((reply["gate"]["cleared"], reply["gate"]["newly"]), (cleared, newly))
                self.assertTrue(reply["say"].startswith(says), reply["say"])
                self.assertEqual("stays complete" in reply["say"], False, reply["say"])
                self.assertEqual("mastered:alg_001" in [grant["reason"] for grant in reply["xp"]], newly)
                self.assertEqual(bool(reply["unlocked"]), newly)

    def test_a_quiz_under_the_passing_score_on_a_topic_that_was_complete_says_it_stays_complete(self):
        self.set_rows({FIRST: completed_row(due=day(0))})
        reply = self.sit(kind="review", quiz=choice_quiz("V", 5), wrong=("q1", "q2"))
        self.assertEqual((reply["score"]["correct"], reply["passed"]), (3, False))
        self.assertEqual(reply["gate"], {"cleared": True, "newly": False, "mastery": 0.9})
        self.assertTrue(reply["say"].startswith(
            "3 of 5 right, under the 80% passing score for one quiz. Real Number System stays complete: its "
            "mastery is 90%. Real Number System comes back for review on Thursday, December 24."), reply["say"])

    def test_after_seven_of_ten_a_five_question_retry_can_still_complete_it(self):
        # 0.65 now. Four right answers cannot reach the gate in any mix (at best 0.7976); five,
        # three of them in a new setting, reach exactly 0.80.
        reply = self.sit(wrong=("q1", "q2", "q10"))
        self.assertEqual(reply["retry"], {"available": True, "n": 5, "n_transfer": 3, "needs_transfer": True,
                                          "can_complete": True, "best": 0.8})
        self.assertIn("A short 5-question retry (three of them using the idea in a new setting) is available "
                      "now if you'd like another go: 5 of 5 on it would complete Real Number System.", reply["say"])
        # The same reply does not give the retry a second length.
        self.assertEqual(reply["next_up"]["why"], "not complete yet; a short retry is open today")

    def test_after_six_of_ten_no_retry_can_complete_it_today(self):
        reply = self.sit(wrong=("q1", "q2", "q3", "q10"))
        self.assertIs(reply["outlook"]["retry"]["completes"], False)
        self.assertAlmostEqual(reply["outlook"]["retry"]["best"], 0.7024)
        self.assertEqual(reply["retry"]["can_complete"], False)
        self.assertIn("A short 4-question retry (one of them using the idea in a new setting) is available now "
                      "as practice, but even a perfect one cannot complete Real Number System today: it would "
                      "bring mastery to about 70%, so it would still need its next review.", reply["say"])

    def test_after_eight_of_ten_with_a_transfer_miss_a_retry_can_complete_it(self):
        reply = self.sit(wrong=("q1", "q10"))
        self.assertIs(reply["outlook"]["retry"]["completes"], True)
        self.assertIs(reply["retry"]["available"], True, "a pass that does not complete still offers the retry")

    def test_why_names_what_dropped_out_of_the_last_twenty(self):
        window = [0, 0, 1, 1] + [1] * 10 + [0] * 4 + [3, 2]
        self.set_rows({FIRST: {"attempts": 2, "window": window, "mastery": mastery.composite(window),
                               "ease": 2.5, "interval": 1, "due": day(0), "last_attempt": day(-1),
                               "last_quiz": "q-20261220-150000-alg_001", "awards": "q"}})
        reply = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1",))
        self.assertEqual(reply["mastery"]["why"],
                         "This quiz added 4 answers (3 right) and 4 older answers left your last 20 (2 right), "
                         "so mastery rose from 61% to 65%.")

    def test_why_names_the_new_settings_when_the_counts_alone_say_the_opposite(self):
        # Every answer right, and mastery falls: the answers in a new setting that left were the right ones.
        cases = (([3, 3, 3, 1, 1] + [1] * 12 + [0, 3, 2], "88% to 84%."), ([1] * 8 + [2], "89% to 82%."))
        for window, says in cases:
            with self.subTest(window=window):
                QuizCase.setUp(self)
                level = mastery.composite(window)
                self.set_rows({FIRST: completed_row(window=window, mastery=level, due=day(0))})
                reply = self.sit(kind="review", quiz=choice_quiz("V", 5))
                self.assertIn("; the quarter of mastery that is about new settings went down, so mastery fell "
                              "from " + says, reply["mastery"]["why"])

    def test_why_before_twenty_answers_names_the_missed_question_in_a_new_setting(self):
        self.sit(quiz=standard_quiz("A"), wrong=("q3",))                        # 0.925, complete
        reply = self.sit(kind="review", quiz=choice_quiz("V 122", 5), wrong=("q5",), now=later(days=1))
        self.assertEqual(reply["mastery"]["why"],
                         "This quiz added 5 answers (4 right). Nothing has dropped out of your last 20 yet; the "
                         "missed question in a new setting counts again in the quarter of mastery that is about "
                         "new settings, so mastery fell from 93% to 82%.")

    def test_a_perfect_review_short_of_transfer_answers_asks_for_them_on_the_retry(self):
        window = [1] * 10 + [2, 2]
        self.set_rows({FIRST: {"attempts": 2, "window": window, "mastery": mastery.composite(window),
                               "ease": 2.5, "interval": 3, "due": day(0), "last_attempt": day(-3),
                               "last_quiz": "q-20261218-150000-alg_001", "awards": "q"}})
        reply = self.sit(kind="review", quiz=choice_quiz("V 122", 5))
        self.assertEqual(reply["score"]["correct"], 5)
        self.assertIs(reply["gate"]["cleared"], False)
        needed = mastery.retry_transfer_needed(self.row()["window"], 4)
        self.assertGreaterEqual(needed, 1)
        self.assertEqual((reply["retry"]["needs_transfer"], reply["retry"]["n_transfer"]), (True, needed))


class OnlyAMissedQuizTakesCompletionAway(QuizCase):
    """A topic that was complete stays complete through every quiz that is passed, whatever the last 20
    answers then give: its mastery stops at 80%. A quiz that is not passed can take it away, and the reply
    says so."""

    FULL = [3, 3, 1, 1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 3, 1, 0, 1, 1, 2]        # 0.825
    # Exactly 0.8, with 4 of 5 right in a new setting: a perfect review pushes two of those four out and
    # brings one, and the last 20 then give 0.7875.
    AT_THE_GATE = [1, 1, 1, 3, 3, 0, 1, 1, 1, 3, 0, 1, 1, 1, 3, 1, 1, 1, 0, 2]

    def held(self, window=None, **changes):
        window = list(window or self.FULL)
        self.set_rows({FIRST: completed_row(**dict(
            dict(window=window, mastery=mastery.composite(window), interval=40, due=day(0), attempts=4,
                 last_attempt=day(-40), last_correct=day(-40), completed_on=day(-90)), **changes))})

    def review(self, wrong=()):
        return self.sit(kind="review", quiz=choice_quiz("V", 5), wrong=wrong)

    def test_every_answer_right_on_a_review(self):
        self.held(self.AT_THE_GATE)
        reply = self.review()
        self.assertLess(mastery.composite(self.row()["window"]), C.GATE)
        self.assertEqual(reply["gate"], {"cleared": True, "newly": False, "mastery": 0.8})
        self.assertEqual((self.row()["mastery"], self.row()["interval"]), (C.GATE, 104))
        self.assertNotIn("relocked", reply)
        self.assertEqual(reply["say"].split(". ")[0],
                         "5 of 5 right - a pass, and Real Number System stays complete")
        self.assertEqual(reply["mastery"]["why"],
                         "This quiz added 5 answers (5 right) and 5 older answers left your last 20 (5 "
                         "right), so mastery stayed at 80%, the least a complete topic keeps after a passed "
                         "quiz.")

    def test_one_slip_on_a_passed_review_whatever_the_question(self):
        for wrong in ("q2", "q5"):          # q5 is in a new setting
            with self.subTest(wrong=wrong):
                QuizCase.setUp(self)
                self.held()
                reply = self.review(wrong=(wrong,))
                self.assertIs(reply["passed"], True)
                self.assertLess(mastery.composite(self.row()["window"]), C.GATE)
                self.assertEqual((self.row()["mastery"], self.row()["interval"]), (C.GATE, 100))
                self.assertIn("4 of 5 right - a pass, and Real Number System stays complete.", reply["say"])
                self.assertNotIn("retry", reply["say"])
                self.assertEqual(session.status(self.state, CUR, SECOND, START.date())["status"], "available")

    def test_a_missed_review_takes_it_away_and_the_next_pass_gives_it_back(self):
        """One bad day, then "a pass, but not complete yet" on every following day and the next topic locked:
        that is what a learner met whose misses were the questions in a new setting."""
        self.held()
        reply = self.review(wrong=("q1", "q2"))
        self.assertEqual((reply["passed"], reply["gate"]["cleared"]), (False, False))
        self.assertEqual(self.row()["mastery"], mastery.composite(self.row()["window"]))
        self.assertEqual(self.row()["interval"], C.INTERVAL_MIN)
        self.assertIn(SECOND, [item["id"] for item in reply["relocked"]])
        self.assertTrue(reply["say"].startswith(
            "3 of 5 right, under the 80% passing score for one quiz. Real Number System is no longer "
            "complete: its mastery is 73%. One passed quiz makes it complete again. A short 4-question retry "
            "(one of them using the idea in a new setting) is available now if you'd like another go: 4 of 4 on it would complete Real Number System."),
            reply["say"])
        # The brief of that retry says the same.
        plan = brief.build(self.state, CUR, FIRST, "retry", START.date())["plan"]
        self.assertEqual((plan["n_questions"], plan["mix"]), (4, {"targeted": 3, "transfer": 1}))
        self.assertEqual(reply["outlook"]["review"]["completes_with"], "4 of 5")
        self.assertEqual(reply["outlook"]["perfect_quizzes_needed"], 1)
        reply = self.sit(kind="review", quiz=choice_quiz("W 977", 5), wrong=("q5",), now=later(days=1))
        self.assertEqual((self.row()["mastery"], self.row()["completed_on"]), (C.GATE, day(-90)))
        self.assertTrue(reply["say"].startswith(
            "4 of 5 right - a pass, and Real Number System is now complete again."), reply["say"])
        self.assertEqual(reply["mastery"]["why"],
                         "This quiz added 5 answers (4 right) and 5 older answers left your last 20 (4 right), so "
                         "mastery rose from 73% to 80%, the least a complete topic keeps after a passed quiz.")
        self.assertEqual(session.status(self.state, CUR, SECOND, later(days=1).date())["status"], "available")

    def test_a_retry_the_same_day_gives_it_back_too(self):
        self.held()
        self.review(wrong=("q1", "q2", "q3"))
        reply = self.sit(kind="retry", quiz=choice_quiz("W 977", 4), now=later(hours=1))
        self.assertIs(reply["gate"]["cleared"], True)
        self.assertEqual(reply["schedule"]["next_review"], day(1))      # and it is still asked again tomorrow

    def test_a_missed_review_after_passed_ones_says_what_had_kept_mastery_up(self):
        self.held([1, 1, 0, 0, 0] + [1] * 12 + [0] * 3, mastery=C.GATE)     # its last 20 give 0.7
        reply = self.review(wrong=("q1", "q2"))
        self.assertEqual(reply["mastery"]["why"],
                         "This quiz added 5 answers (3 right) and 5 older answers left your last 20 (2 "
                         "right); the quizzes passed before this one had kept it at 80%, so mastery fell from "
                         "80% to 75%.")

    def test_a_rise_from_a_mastery_that_was_kept_up_names_the_new_settings(self):
        self.held([2, 1, 1, 1, 1] + [1] * 11 + [2, 0, 3, 3], mastery=C.GATE)        # its last 20 give 0.7625
        self.assertIn("(4 right); the quarter of mastery that is about new settings went up, so mastery rose "
                      "from 80% to 83%.",
                      self.review(wrong=("q1",))["mastery"]["why"])

    def test_a_topic_never_complete_is_complete_at_its_second_pass_in_a_row(self):
        """It could be passed at every sitting and stay "not complete yet", with nothing else open."""
        window = [1] * 14 + [0] * 4 + [3, 2]            # 0.6875
        self.held(window, interval=1, due=day(0), last_attempt=day(-1), completed_on=None, streak=0)
        reply = self.review(wrong=("q2",))
        self.assertIs(reply["passed"], True)
        self.assertEqual(self.row()["mastery"], mastery.composite(self.row()["window"]))
        self.assertIs(reply["gate"]["cleared"], False)
        self.assertIn("is not complete yet", reply["say"])
        self.assertIn(" One more passed quiz completes it. ", reply["say"])
        reply = self.sit(kind="review", quiz=choice_quiz("W 977", 5), wrong=("q5",), now=later(days=1))
        self.assertTrue(reply["say"].startswith("4 of 5 right - a pass, and Real Number System is now complete."),
                        reply["say"])
        self.assertEqual((self.row()["mastery"], self.row()["completed_on"]), (C.GATE, day(1)))

    def test_a_placed_topic_is_not_kept_complete_by_its_first_quiz(self):
        self.set_rows({FIRST: {"seeded": True, "seeded_by": "placement", "mastery": C.SEED_MASTERY}})
        reply = self.sit(wrong=("q1", "q9"))
        self.assertIs(reply["passed"], True)
        self.assertEqual(self.row()["mastery"], 0.725)
        self.assertIn("is not complete yet", reply["say"])

    def test_a_placed_topic_that_misses_its_first_quiz_was_never_complete(self):
        self.set_rows({FIRST: {"seeded": True, "seeded_by": "placement", "mastery": C.SEED_MASTERY}})
        reply = self.sit(wrong=("q1", "q2", "q9"))
        self.assertIn("The topic completes when its mastery reaches 80%; it is 65% now.", reply["say"])

    def test_a_correction_that_makes_the_quiz_a_pass_gives_completion_back(self):
        self.held()
        reply = self.review(wrong=("q1", "q2"))
        amended = quizflow.amend(self.home, self.state, CUR, reply["quiz_id"],
                                 {"q1": {"verdict": "correct", "basis": "key_error"}}, START)
        self.assertEqual((self.row()["mastery"], self.row()["interval"]), (C.GATE, 100))
        self.assertIs(amended["gate"]["cleared"], True)


class Report(QuizCase):

    def test_report_is_written_beside_the_record(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        answers = answers_for(quiz, wrong=("q1", "q7"))
        answers["answers"]["q8"] = "Because $x^2 \\ge 0$ & `always` <b>true</b>"
        self.submit(answers)
        reply = self.record({"q1": {"error_pattern": "sign_error", "note": "dropped the minus"},
                             "q8": {"score": 0.75, "feedback": "Good idea; say why."}})
        path = "quizzes/2026-12/%s.md" % reply["quiz_id"]
        self.assertIn(path, reply["dirty"])
        report = self.read(path)
        self.assertTrue(report.startswith("# Quiz: Real Number System\n\n2026-12-21 \u00b7 standard quiz \u00b7 "
                                          + reply["quiz_id"]))
        # C332: the last sentence was not grammatical ("shows what earned credit but do not change").
        self.assertIn("**Score: 8 of 10 right (80%)** - Pass\n\nPartial credit: question 8 earned 0.75 of its credit "
                      "(counted as right). A written answer counts as right from 0.7. Partial credit shows how "
                      "much of its credit an answer earned; it does not change the count or the pass.", report)
        self.assertIn("## Question 1 - Incorrect\n\nA choose 1\n\n- a) first choice\n- b) second choice", report)
        self.assertIn("**Your answer:** first choice\n\n**Correct answer:** second choice\n\n"
                      "**Explanation:** KEY-EXPLANATION for A choose 1\n\n"
                      "**Pattern to watch:** sign error - dropped the minus", report)
        self.assertIn("## Question 2 - Correct", report)
        self.assertIn("## Question 7 - Incorrect", report)
        self.assertIn("**Correct answer:** " + KEY_NUMBER, report)
        self.assertIn("**Your answer:** Because $x^2 \\ge 0$ & `always` <b>true</b>", report)
        self.assertIn("**Feedback:** Good idea; say why.", report)
        self.assertEqual(report.count("## Question"), 10)
        self.assertEqual(report.count("**Correct answer:**"), 2, "only for wrong objective answers")
        # Each result is a word.
        self.assertEqual(report.count(" - Correct\n") + report.count(" - Incorrect\n"), 10)

    def test_a_failed_quiz_says_so_in_words(self):
        reply = self.sit(wrong=("q1", "q2", "q3", "q4", "q5"))
        report = self.read("quizzes/2026-12/%s.md" % reply["quiz_id"])
        self.assertIn("**Score: 5 of 10 right (50%)** - Not a pass yet", report)


# --- what a quiz record and its events hold ------------------------------------------------

# C151: no table says what a quiz record or a quiz event holds (ettalib/shape.py declares the
# state and an event's own fields, not a payload and not a quiz record). quizflow writes
# them, and replay, quizlog, the brief and the dashboard read them back by name, so a field
# that is added, renamed or dropped on the writing side reads as nothing on the other and no
# test noticed. These lists are that declaration for the tests: the fields each shape holds,
# no more and no fewer. ettalib/typed.py declares the same shapes for a reader, with what each
# field holds, and test_typed.py holds its classes to these lists: change the two together.
CHECK_THE_READERS = ("this is read back by name. Before changing the list here, check the readers: "
                     "replay.py (the list at the end of its description, and what it reads), and quizlog.py for "
                     "the log, the results and the changes; then make the same change in ettalib/typed.py")
EVERY_RECORD = ("answers", "concept", "created_at", "date", "felt", "hash", "kind", "log", "passed", "questions",
                "quiz_id", "recorded_at", "results", "review", "score", "title")
ONE_CONCEPT = EVERY_RECORD + ("after", "badges", "before", "quality", "seeded", "xp")
RECORD_FIELDS = {
    "standard": ONE_CONCEPT,
    "review": ONE_CONCEPT,
    "retry": ONE_CONCEPT,
    "a test-out that passed": ONE_CONCEPT + ("credited",),
    "a test-out that failed": EVERY_RECORD + ("after", "badges", "before", "xp"),
    "mixed": EVERY_RECORD + ("badges", "concepts", "per_concept", "seeded", "xp"),
    "placement": EVERY_RECORD,
}
RESULT_FIELDS = ("correct_answer", "feedback", "id", "learner_answer", "note", "overridden", "pattern", "score",
                 "verdict")
LOG_FIELDS = {"record": ("at", "command", "felt", "judgments", "n", "results"),
              "amend": ("at", "changes", "command", "n"),
              "relabel": ("at", "changes", "command", "n")}
GRADED = ("concept", "kind", "n_correct", "percent", "quality", "questions", "quiz_id", "total")
PAYLOAD_FIELDS = {
    "quiz_new": ("concept", "kind", "n", "quiz_id"),
    "quiz_submit": ("answered", "blank", "quiz_id"),
    "quiz_record": GRADED,
    "testout_failed": GRADED,
    "quiz_amend": GRADED + ("amended", "changes", "log_n"),
    "quiz_relabel": ("changes", "concept", "kind", "log_n", "quiz_id", "relabeled"),
    "placement": ("correct", "date", "passed", "rung", "seeded", "skipped", "total"),
    # C427: the three events of a quiz that is not recorded were on no list, here or in
    # typed.py, so nothing held them while replay.py reads "saved" from a quiz_save by name.
    "quiz_save": ("answered", "quiz_id", "saved"),
    "quiz_discard": ("concept", "kind", "quiz_id"),
    "quiz_expired": ("concept", "kind", "quiz_id"),
}
ON_A_SHEET = ("concepts",)          # what quiz_new and quiz_record hold as well for a mixed sheet
# A quiz in progress whose file cannot be read: `quiz discard` knows nothing of it but that,
# and the quiz_expired of a new quiz or plan that replaces it holds "damaged" as well.
DAMAGED_DISCARD = ("damaged", "quiz_id")
WHEN_DAMAGED = ("damaged",)


class ShapeCase(QuizCase):

    def assertFields(self, held, declared, what):
        self.assertEqual(sorted(held), sorted(declared), "the fields of %s: %s" % (what, CHECK_THE_READERS))

    def assertRecord(self, quiz_id, shape, log=("record",)):
        record = store.load_quiz_record(self.home, quiz_id)
        self.assertFields(record, shape, "the quiz record")
        self.assertTrue(record["results"])
        for row in record["results"]:
            self.assertFields(row, RESULT_FIELDS, "a row of the record's results")
        self.assertEqual([entry["command"] for entry in record["log"]], list(log))
        for entry in record["log"]:
            self.assertFields(entry, LOG_FIELDS[entry["command"]], "an entry of the record's log")
        return record

    def assertEvents(self, quiz_id, types, adds=()):
        """The quiz's events are of these types, in order, each with the fields of its type
        (and with `adds` on the types named there)."""
        events = [event for event in self.events() if event["payload"].get("quiz_id") == quiz_id]
        self.assertEqual([event["type"] for event in events], list(types))
        for event in events:
            more = ON_A_SHEET if event["type"] in adds else ()
            self.assertFields(event["payload"], PAYLOAD_FIELDS[event["type"]] + more,
                              "the payload of a %s event" % event["type"])


class WhatAQuizRecordAndItsEventsHold(ShapeCase):

    def test_a_standard_quiz_a_retry_and_a_review(self):
        first = self.sit(quiz=standard_quiz("A"), wrong=("q9", "q10"))
        retry = self.sit(kind="retry", quiz=choice_quiz("R 118", 4, 0), wrong=("q1", "q2"), now=later(minutes=10))
        review = self.sit(kind="review", quiz=choice_quiz("V 122", 5), now=later(days=1))
        for kind, reply in (("standard", first), ("retry", retry), ("review", review)):
            with self.subTest(kind=kind):
                self.assertEqual(self.assertRecord(reply["quiz_id"], RECORD_FIELDS[kind])["kind"], kind)
                self.assertEvents(reply["quiz_id"], ("quiz_new", "quiz_submit", "quiz_record"))

    def test_a_result_is_made_with_its_fields_in_the_order_they_always_had(self):
        # C428: quizflow._results now makes each result in one step, from what the grading
        # returns and the three fields it adds. The order is as it was: the grading's
        # fields, with its marks when there are any, and then the three. (A file is written
        # with its keys sorted, so this is the order in memory, which whatever prints a
        # result without sorting it shows.)
        quiz = standard_quiz()
        self.new(quiz=quiz)
        self.submit(answers_for(quiz, ("q2",)))
        judgments = judgments_for(quiz, ("q2",))
        judgments["judgments"].update({"q1": {"set_aside": "repeat"}, "q9": {"not_transfer": True},
                                       "q10": {"set_aside": "invalid", "not_transfer": True}})
        with mock.patch.object(store, "save_quiz_record", wraps=store.save_quiz_record) as saved:
            self.record(judgments)
        (_home, record), _named = saved.call_args
        graded = ["verdict", "score", "feedback", "pattern", "note", "overridden"]
        added = ["id", "learner_answer", "correct_answer"]
        self.assertEqual({row["id"]: list(row) for row in record["results"]},
                         dict({"q%d" % n: graded + added for n in range(2, 9)},
                              q1=graded + ["set_aside"] + added, q9=graded + ["not_transfer"] + added,
                              q10=graded + ["set_aside", "not_transfer"] + added))

    def test_a_test_out_that_passed_and_one_that_failed(self):
        failed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("T", 8, 2), wrong=("q1", "q2", "q3", "q4"))
        self.assertIs(failed["passed"], False)
        self.assertRecord(failed["quiz_id"], RECORD_FIELDS["a test-out that failed"])
        self.assertEvents(failed["quiz_id"], ("quiz_new", "quiz_submit", "testout_failed"))
        passed = self.sit(cid="alg_010", kind="testout", quiz=choice_quiz("U 131", 8, 2), wrong=("q1",),
                          now=later(days=1))
        self.assertIs(passed["passed"], True)
        self.assertRecord(passed["quiz_id"], RECORD_FIELDS["a test-out that passed"])
        self.assertEvents(passed["quiz_id"], ("quiz_new", "quiz_submit", "quiz_record"))

    def test_a_mixed_sheet(self):
        self.set_rows({cid: completed_row(due=day(0)) for cid in ("alg_001", "alg_002", "alg_003", "alg_019")})
        planned = [item["id"] for item in quizflow.plan(self.home, self.state, CUR, "mixed", START)["concepts"]]
        quiz = sheet("S", planned, 3)
        started = quizflow.new(self.home, self.state, CUR, None, "mixed", quiz, START)
        self.submit(answers_for(quiz, ("q1",)))
        self.record(judgments_for(quiz, ("q1",)))
        record = self.assertRecord(started["quiz_id"], RECORD_FIELDS["mixed"])
        self.assertEqual(record["concepts"], planned)
        self.assertEvents(started["quiz_id"], ("quiz_new", "quiz_submit", "quiz_record"),
                          adds=("quiz_new", "quiz_record"))

    def test_a_correction_and_a_relabel(self):
        first = self.sit(wrong=("q1", "q2"))
        quizflow.amend(self.home, self.state, CUR, first["quiz_id"], {"q1": {"verdict": "correct", "basis": "key_error"}},
                       later(minutes=10))
        quizflow.amend(self.home, self.state, CUR, first["quiz_id"],
                       {"q2": {"basis": "relabel", "error_pattern": "misreads_the_question",
                               "reason": "the working shows a misreading"}}, later(minutes=20))
        record = self.assertRecord(first["quiz_id"], ONE_CONCEPT + ("amended", "relabeled"),
                                   log=("record", "amend", "relabel"))
        self.assertEqual((sorted(record["amended"]), sorted(record["relabeled"])), (["q1"], ["q2"]))
        self.assertFields(record["amended"]["q1"], ("at", "basis", "was"), "a correction kept on the record")
        self.assertFields(record["relabeled"]["q2"], ("at", "reason", "was"), "a relabel kept on the record")
        self.assertEvents(first["quiz_id"], ("quiz_new", "quiz_submit", "quiz_record", "quiz_amend", "quiz_relabel"))


class WhatAQuizThatIsNotRecordedLeavesInTheHistory(ShapeCase):
    """C427: quiz_save, quiz_discard and quiz_expired, each made by the command that writes it."""

    def spoil(self):
        """Leave a quiz in progress whose file cannot be read (a torn write)."""
        self.new(quiz=standard_quiz("W"))
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write('{"quiz_id": "q-torn')

    def test_answers_saved_partway(self):
        started = self.new(quiz=standard_quiz())
        quizflow.save(self.home, self.state, {"q1": "b", "q2": "b"}, later(minutes=1))
        quizflow.save(self.home, self.state, {"answers": {"q3": "b", "q4": ""}}, later(minutes=2))
        self.assertEvents(started["quiz_id"], ("quiz_new", "quiz_save", "quiz_save"))
        # Which questions, and how many are answered by now: never the learner's words.
        self.assertEqual([event["payload"] for event in self.events("quiz_save")],
                         [{"quiz_id": started["quiz_id"], "saved": ["q1", "q2"], "answered": 2},
                          {"quiz_id": started["quiz_id"], "saved": ["q3"], "answered": 3}])

    def test_a_quiz_that_is_discarded(self):
        started = self.new(quiz=standard_quiz())
        quizflow.discard(self.home, self.state, later(minutes=5))
        self.assertEvents(started["quiz_id"], ("quiz_new", "quiz_discard"))

    def test_a_quiz_left_for_days_that_a_new_quiz_replaces(self):
        first = self.new(quiz=standard_quiz("A"))
        quizflow.save(self.home, self.state, {"q1": "b"}, later(minutes=1))
        second = self.new(quiz=standard_quiz("B 2"), now=later(days=11))
        self.assertEvents(first["quiz_id"], ("quiz_new", "quiz_save", "quiz_expired"))
        self.assertEqual(self.events("quiz_expired")[0]["payload"],
                         {"quiz_id": first["quiz_id"], "kind": "standard", "concept": FIRST})
        self.assertEvents(second["quiz_id"], ("quiz_new",))

    def test_a_quiz_left_for_days_that_a_plan_replaces(self):
        self.set_rows({cid: completed_row(due=day(0)) for cid in ("alg_001", "alg_002", "alg_003", "alg_019")})
        first = self.new(kind="review", quiz=choice_quiz("V 122", 5))
        quizflow.plan(self.home, self.state, CUR, "mixed", later(days=11))
        self.assertEvents(first["quiz_id"], ("quiz_new", "quiz_expired"))

    def test_a_file_that_cannot_be_read_when_it_is_discarded(self):
        self.spoil()
        reply = quizflow.discard(self.home, self.state, later(minutes=5))
        self.assertEqual((reply["discarded"], reply["damaged"]), (None, True))
        dropped = self.events("quiz_discard")
        self.assertEqual([event["payload"] for event in dropped], [{"quiz_id": None, "damaged": True}])
        self.assertFields(dropped[0]["payload"], DAMAGED_DISCARD, "the payload of a quiz_discard of a damaged file")

    def test_a_file_that_cannot_be_read_when_a_new_quiz_replaces_it(self):
        self.spoil()
        reply = self.new(quiz=standard_quiz("N 2"), now=later(minutes=5))
        self.assertIn(quizflow.DAMAGED_WARNING, reply["warnings"])
        expired = self.events("quiz_expired")
        self.assertEqual([event["payload"] for event in expired],
                         [{"quiz_id": None, "kind": None, "concept": None, "damaged": True}])
        self.assertFields(expired[0]["payload"], PAYLOAD_FIELDS["quiz_expired"] + WHEN_DAMAGED,
                          "the payload of a quiz_expired for a damaged file")


class WhatAPlacementCheckAndItsEventsHold(ShapeCase):
    placed = False

    def test_a_placement_check(self):
        quiz = [dict(mc("Probe %s" % probe["id"]), concept_id=probe["id"]) for probe in placement.probes(CUR)]
        started = self.new(cid=None, kind="placement", quiz=quiz)
        self.submit(answers_for(quiz, wrong=("q3", "q4", "q5", "q6")))
        self.record(None)
        self.assertRecord(started["quiz_id"], RECORD_FIELDS["placement"])
        # The event that records a placement check carries no quiz id.
        self.assertEvents(started["quiz_id"], ("quiz_new", "quiz_submit"))
        placed = self.events("placement")
        self.assertEqual(len(placed), 1)
        self.assertFields(placed[0]["payload"], PAYLOAD_FIELDS["placement"], "the payload of a placement event")


if __name__ == "__main__":
    unittest.main()
