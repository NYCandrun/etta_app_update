"""The quiz flow after the outside audit: test-out bookkeeping, and taking a pass back.

Each class holds the tests for one finding, and each test fails on the code as it stood
before the fix:

- A passed test-out on a capstone that is left for later (thermodynamics: it rests on
  quantum mechanics) keeps the sitting on the capstone's row, so the daily limit and the
  fresh-questions check see it.
- A leftover copy of a submitted test-out that is already in the record cannot be recorded
  a second time, whether it failed or passed on a capstone left for later.
- Only the newest test-out on a concept can be amended: an older failed one is closed once
  another has been sat.
- A single concept's test-out places only prerequisites the learner has not started; a
  lesson begun stays in progress, in the quiz flow and in the brief alike.
- A passed test-out that an amendment turns into a fail takes back the concepts it placed,
  says so, and leaves a quiz record that reads as a failed test-out.

A command that is refused leaves every file as it was (`tree` compares the whole folder).
The small curriculum of test_quizflow_support is used wherever it can be; only the capstone
left for later needs the shipped curriculum, which is the one place that has such a capstone.
"""

import copy
import json
import os
import unittest

from test_quizflow_support import (
    CAPSTONE, CUR, FIRST, SECOND, START, TESTOUT_TARGET, TODAY, QuizCase, answers_for, choice_quiz, day,
    judgments_for, later, mc, standard_quiz)
import etta
from ettalib import brief, clock, curriculum, lessons, placement, quizflow, session, store
from ettalib import constants as C
import test_cli as cli_support
import test_sync_replay as replay_support

KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
REPEAT = {"basis": "repeat"}
PREREQUISITES = ["alg_001", "alg_002", "alg_003", "alg_005", "alg_006", "alg_007", "alg_008"]   # of alg_010


def tree(home):
    """Every file under the learner's folder with its bytes: what a refused command must not change."""
    found = {}
    for folder, _dirs, names in os.walk(home):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, home)] = handle.read()
    return found


class AuditCase(QuizCase):
    """QuizCase with the curriculum as an attribute, so a class can use the shipped one."""

    cur = CUR

    def new(self, cid=FIRST, kind="standard", quiz=None, now=START):
        return quizflow.new(self.home, self.state, self.cur, cid, kind,
                            standard_quiz() if quiz is None else quiz, now)

    def submit(self, answers, now=START, blank_rest=False):
        return quizflow.submit(self.home, self.state, self.cur, answers, now, blank_rest=blank_rest)

    def record(self, judgments=None, felt=None, now=START):
        return quizflow.record(self.home, self.state, self.cur, judgments, felt, now)

    def amend(self, quiz_id, changes, now=None):
        return quizflow.amend(self.home, self.state, self.cur, quiz_id, changes, now or later(minutes=30))

    def sit_testout(self, cid, tag, wrong=(), n=10, now=START):
        """A test-out of `n` multiple-choice questions, two of them transfer questions."""
        return self.sit(cid=cid, kind="testout", quiz=choice_quiz(tag, n, 2), wrong=wrong, now=now)

    def put_leftover_back(self, leftover):
        """As if the deletion of the pending quiz never reached this copy of the folder."""
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write(leftover)

    def assertRefusedUnchanged(self, code, call, *args, **kwargs):
        before = tree(self.home)
        state_before = copy.deepcopy(self.saved())
        error = self.assertRaisesCode(code, call, *args, **kwargs)
        self.assertEqual(tree(self.home), before, "a refused command leaves every file as it was")
        self.assertEqual(self.saved(), state_before)
        return error

    def assertHealthy(self):
        """doctor is healthy, and rebuild finds the history and the saved state identical: every
        change the command made is in the history, none only in the snapshot."""
        for command, key in (("doctor", "healthy"), ("rebuild", "identical")):
            code, out = etta.run(["--home", self.home, "--now", replay_support.iso(later(hours=3)), command])
            self.assertEqual(code, 0, out)
            self.assertTrue(out[key], out)

    def placed_ids(self):
        """The ids of the concepts marked as placed."""
        return sorted(cid for cid in self.state.get("concepts") or {} if self.row(cid)["seeded"])


# --- a passed test-out on a capstone left for later keeps the sitting ----------------------

class CapstoneLeftForLater(AuditCase):
    """The shipped curriculum: the thermodynamics capstone rests on quantum mechanics, so a
    pass on its test-out credits neither it nor the topics that wait with it."""

    cur = curriculum.default()

    def setUp(self):
        super().setUp()
        self.capstone = self.cur.capstone("thermodynamics")
        left = placement.subject_left_out(self.cur, self.capstone, {})
        self.assertIn(self.capstone, left["ids"], "this capstone is left for later")

    def test_the_engine_under_test_is_this_working_copy(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertTrue(os.path.abspath(quizflow.__file__).startswith(here + os.sep), quizflow.__file__)

    def test_a_pass_keeps_the_sitting_on_the_capstones_row(self):
        reply = self.sit_testout(self.capstone, "TH")
        self.assertIs(reply["passed"], True)
        self.assertGreater(reply["credited"]["n"], 0)
        row = self.row(self.capstone)
        # Still not credited, not quizzed and not scheduled, as the documents promise ...
        self.assertEqual((row["attempts"], row["seeded"], row["mastery"], row["due"], row["window"]),
                         (0, False, 0.0, None, []))
        self.assertIsNone(row.get("last_quiz"))
        # ... but the test-out itself is kept.
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1})
        self.assertEqual(row["last_testout"], reply["quiz_id"])
        self.assertEqual(row["quiz_ids"], [reply["quiz_id"]])
        record = store.load_quiz_record(self.home, reply["quiz_id"])
        self.assertEqual(record["after"]["last_testout"], reply["quiz_id"])
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertHealthy()

    def test_a_second_test_out_the_same_day_is_refused(self):
        self.sit_testout(self.capstone, "TH")
        error = self.assertRefusedUnchanged("E_TESTOUT_LIMIT", self.new, self.capstone, "testout",
                                            choice_quiz("TH again 77", 10, 2), later(minutes=30))
        self.assertIn("already tested out of today", error.message)

    def test_the_same_questions_are_refused_the_next_day(self):
        self.sit_testout(self.capstone, "TH")
        self.assertRefusedUnchanged("E_STALE_QUIZ", self.new, self.capstone, "testout",
                                    choice_quiz("TH", 10, 2), later(days=1))

    def test_the_brief_tells_the_tutor_about_the_pass(self):
        reply = self.sit_testout(self.capstone, "TH", wrong=("q1",))
        today = clock.today(self.state.get("settings"), later(days=1))
        got = brief.build(self.state, self.cur, self.capstone, "testout", today, home=self.home)
        notes = " ".join(got["plan"]["notes"])
        self.assertIn("Last test-out on", notes)
        self.assertIn("9 of 10", notes)
        self.assertEqual(reply["score"]["correct"], 9)

    def test_a_leftover_copy_of_the_pass_cannot_be_recorded_twice(self):
        quiz = choice_quiz("TH", 10, 2)
        self.new(self.capstone, "testout", quiz)
        self.submit(answers_for(quiz))
        leftover = self.read("pending/quiz.json")
        self.record(judgments_for(quiz))
        self.put_leftover_back(leftover)
        error = self.assertRefusedUnchanged("E_ALREADY_RECORDED", self.record, judgments_for(quiz))
        self.assertIn("quiz discard", error.fix)
        self.assertEqual(len(self.events("quiz_record")), 1)
        self.assertEqual(self.row(self.capstone)["testouts"], {"date": TODAY, "n": 1})
        quizflow.discard(self.home, self.state, later(minutes=5))      # the way out the error names
        self.assertFalse(self.exists("pending/quiz.json"))

    def test_the_pass_can_be_amended_after_an_earlier_failed_test_out(self):
        self.sit_testout(self.capstone, "TH one", wrong=("q1", "q2", "q3"))
        passed = self.sit_testout(self.capstone, "TH two 22", wrong=("q1",), now=later(days=1))
        self.assertIs(passed["passed"], True)
        self.assertEqual(self.row(self.capstone)["last_testout"], passed["quiz_id"])
        reply = self.amend(passed["quiz_id"], {"q1": KEY_ERROR}, now=later(days=1, minutes=30))
        self.assertEqual(reply["score"]["correct"], 10)
        self.assertEqual(self.row(self.capstone)["testouts"], {"date": day(1), "n": 1},
                         "an amendment is not another test-out")

    def test_a_pass_recorded_before_the_sitting_was_kept_can_still_be_amended(self):
        passed = self.sit_testout(self.capstone, "TH", wrong=("q1",))
        row = self.row(self.capstone)
        for field in ("testouts", "last_testout", "quiz_ids"):      # the row as the earlier engine left it
            row.pop(field, None)
        store.set_row(self.state, self.capstone, row)
        store.commit(self.home, self.state, "test_setup", {}, later(minutes=5))
        reply = self.amend(passed["quiz_id"], {"q1": KEY_ERROR})
        self.assertEqual(reply["score"]["correct"], 10)

    def test_a_pass_amended_into_a_fail_takes_the_subject_credit_back(self):
        passed = self.sit_testout(self.capstone, "TH", wrong=("q9", "q10"))
        placed = passed["credited"]["n"]
        self.assertEqual(len(self.placed_ids()), placed)
        reply = self.amend(passed["quiz_id"], {"q3": REPEAT})
        self.assertIs(reply["passed"], False)
        self.assertEqual(reply["taken_back"], {"n": placed, "kept": 0})
        self.assertEqual(self.placed_ids(), [])
        row = self.row(self.capstone)
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1}, "the sitting is counted once")
        self.assertEqual(row["last_testout"], passed["quiz_id"])
        record = store.load_quiz_record(self.home, passed["quiz_id"])
        for key in ("credited", "seeded", "subject_credit", "left_for_later"):
            self.assertNotIn(key, record)


# --- a leftover copy of a failed test-out cannot be recorded twice ---------------------------

class LeftoverTestOut(AuditCase):

    def test_a_failed_test_out_is_not_recorded_a_second_time(self):
        quiz = choice_quiz("T", 10, 2)
        wrong = ("q1", "q2", "q3")
        self.new(TESTOUT_TARGET, "testout", quiz)
        self.submit(answers_for(quiz, wrong))
        leftover = self.read("pending/quiz.json")
        first = self.record(judgments_for(quiz, wrong))
        self.assertIs(first["passed"], False)
        row = self.row(TESTOUT_TARGET)
        self.assertEqual(row["last_testout"], first["quiz_id"])
        self.put_leftover_back(leftover)

        error = self.assertRefusedUnchanged("E_ALREADY_RECORDED", self.record, judgments_for(quiz, wrong))
        self.assertIn(first["quiz_id"], error.message)
        self.assertIn("quiz discard", error.fix)
        self.assertEqual(self.row(TESTOUT_TARGET), row, "the day's count and the mistakes are not doubled")
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1})
        self.assertEqual(len(self.events("testout_failed")), 1)

        gone = quizflow.discard(self.home, self.state, later(minutes=5))
        self.assertEqual(gone["discarded"], first["quiz_id"])
        self.assertFalse(self.exists("pending/quiz.json"))

    def test_a_leftover_copy_of_a_recorded_quiz_is_named_as_one_and_keeps_its_figure(self):
        # C070: the quiz is recorded and its copy in progress was never removed (the process
        # ended just after the save). The status used to ask for a second judging, and the
        # discard it led to deleted the figure the recorded quiz's report shows.
        quiz = standard_quiz("F")
        quiz[0] = dict(mc("What is the slope of the line shown?"),
                       chart={"title": "A line", "funcs": [{"expr": "2*x + 1", "label": "f"}], "domain": [-3, 3]})
        started = self.new(quiz=quiz)
        figure = "charts/%s-q1.svg" % started["quiz_id"]
        self.submit(answers_for(quiz))
        waiting = quizflow.status(self.home, self.state, START)
        self.assertNotIn("already_recorded", waiting)
        self.assertIn("quiz record", waiting["next_step"])
        leftover = self.read("pending/quiz.json")
        recorded = self.record(judgments_for(quiz))
        self.put_leftover_back(leftover)

        status = quizflow.status(self.home, self.state, later(minutes=5))
        self.assertIs(status["already_recorded"], True)
        self.assertEqual(status["quiz_id"], recorded["quiz_id"])
        self.assertIn("quiz discard", status["next_step"])
        self.assertNotIn("quiz record", status["next_step"])
        self.assertNotIn("quiz submit", status["next_step"])
        self.assertEqual(list(status)[-2:], ["already_recorded", "next_step"])

        gone = quizflow.discard(self.home, self.state, later(minutes=6))
        self.assertEqual(gone["removed"], ["pending/quiz.json"])
        self.assertTrue(self.exists(figure), "the recorded quiz's figure is still there")
        report = self.read("quizzes/2026-12/%s.md" % recorded["quiz_id"])
        self.assertIn("../../%s" % figure, report)
        self.assertEqual(quizflow.review(self.home, recorded["quiz_id"])["review"][0]["figure"]["path"], figure)
        self.assertEqual(quizflow.status(self.home, self.state, later(minutes=7)), {"pending": False})

    def test_a_first_recording_is_never_taken_for_a_second(self):
        # A new test-out the next day has an id of its own, so the row's last test-out does not stop it.
        self.sit_testout(TESTOUT_TARGET, "T", wrong=("q1", "q2", "q3"))
        second = self.sit_testout(TESTOUT_TARGET, "T again 44", wrong=("q1", "q2", "q3"), now=later(days=1))
        self.assertEqual(self.row(TESTOUT_TARGET)["last_testout"], second["quiz_id"])
        self.assertEqual(len(self.events("testout_failed")), 2)


# --- only the newest test-out on a concept can be amended -------------------------------------

class AmendAnOlderTestOut(AuditCase):

    def setUp(self):
        super().setUp()
        self.older = self.sit_testout(TESTOUT_TARGET, "T", wrong=("q1", "q2", "q3"))              # 7 of 10
        self.newer = self.sit_testout(TESTOUT_TARGET, "T again 44", wrong=("q1", "q2", "q3", "q4"),
                                  now=later(days=1))                                           # 6 of 10
        self.assertEqual(self.row(TESTOUT_TARGET)["attempts"], 0)

    def test_the_older_failed_test_out_is_closed(self):
        error = self.assertRefusedUnchanged("E_AMEND_TOO_LATE", self.amend, self.older["quiz_id"],
                                            {"q1": KEY_ERROR}, later(days=1, minutes=30))
        self.assertIn("not the most recent quiz", error.message)
        self.assertEqual(self.placed_ids(), [], "nothing was placed from the older sitting")
        self.assertEqual(self.row(TESTOUT_TARGET)["attempts"], 0)

    def test_the_newest_failed_test_out_can_still_be_amended(self):
        reply = self.amend(self.newer["quiz_id"], {"q1": KEY_ERROR, "q2": KEY_ERROR},
                           now=later(days=1, minutes=30))
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["seeded"], len(PREREQUISITES))
        self.assertEqual(self.row(TESTOUT_TARGET)["last_quiz"], self.newer["quiz_id"])


# --- a test-out places only what the learner has not started ---------------------------------

class BegunLessonIsNotPlaced(AuditCase):

    def begin(self, cid, finish=False):
        lessons.start(self.home, self.state, CUR, cid, START)
        if finish:
            lessons.done(self.home, self.state, CUR, cid, later(minutes=10), rungs=1, worked="analogy",
                         notes_text="Notes on the lesson.")

    def status(self, cid):
        today = clock.today(self.state.get("settings"), later(minutes=30))
        return session.status(self.state, CUR, cid, today)["status"]

    def test_a_lesson_begun_stays_in_progress_after_a_later_concepts_test_out(self):
        self.begin(FIRST)
        self.assertEqual(self.status(FIRST), "in_progress")
        reply = self.sit_testout(SECOND, "T", now=later(minutes=20))
        self.assertIs(reply["passed"], True)
        self.assertNotIn("seeded", reply)
        self.assertEqual(reply["credited"], {"n": 0, "by_domain": {}})
        self.assertNotIn("marked as placed", reply["say"])
        row = self.row(FIRST)
        self.assertEqual((row["seeded"], row["mastery"], row["due"], row.get("seeded_by")), (False, 0.0, None, None))
        self.assertEqual(row["lesson_started"], TODAY)
        self.assertEqual(self.status(FIRST), "in_progress")
        self.assertEqual(store.load_quiz_record(self.home, reply["quiz_id"])["seeded"], [])

    def test_a_lesson_finished_but_not_yet_quizzed_is_not_placed_either(self):
        self.begin(FIRST, finish=True)
        self.sit_testout(SECOND, "T", now=later(minutes=20))
        row = self.row(FIRST)
        self.assertIs(row["seeded"], False)
        self.assertEqual(row["lesson_done"], TODAY)

    def test_the_rest_of_the_prerequisites_are_still_placed(self):
        self.begin(FIRST)
        reply = self.sit_testout(TESTOUT_TARGET, "T", now=later(minutes=20))
        self.assertEqual(reply["seeded"], len(PREREQUISITES) - 1)
        self.assertEqual(self.placed_ids(), PREREQUISITES[1:])
        self.assertIn("6 earlier concepts are now marked as placed", reply["say"])

    def test_the_brief_counts_what_the_quiz_flow_places(self):
        today = clock.today(self.state.get("settings"), START)
        note = "A pass (80%% or more) also marks %d unstarted %s as placed, unverified."
        notes = brief.build(self.state, CUR, TESTOUT_TARGET, "testout", today)["plan"]["notes"]
        self.assertIn(note % (7, "prerequisites"), notes)
        notes = brief.build(self.state, CUR, SECOND, "testout", today)["plan"]["notes"]
        self.assertIn(note % (1, "prerequisite"), notes)
        self.begin(FIRST)
        notes = brief.build(self.state, CUR, TESTOUT_TARGET, "testout", today)["plan"]["notes"]
        self.assertIn(note % (6, "prerequisites"), notes)
        notes = brief.build(self.state, CUR, SECOND, "testout", today)["plan"]["notes"]
        self.assertNotIn("unstarted", " ".join(notes), "the one prerequisite is begun, so a pass places nothing")

    def test_one_placed_concept_is_said_in_the_singular(self):
        reply = self.sit_testout(SECOND, "T")
        self.assertEqual(reply["seeded"], 1)
        self.assertIn("1 earlier concept is now marked as placed (not yet verified by a quiz).", reply["say"])
        self.assertNotIn("1 earlier concepts", reply["say"])


# --- a passed test-out amended into a fail takes its placements back -------------------------

class PassAmendedIntoAFail(AuditCase):
    """Ten questions with eight right is a bare pass; one right answer set aside as a repeat
    leaves seven of nine, which is under the passing score."""

    def setUp(self):
        super().setUp()
        self.passed = self.sit_testout(TESTOUT_TARGET, "T", wrong=("q9", "q10"))
        self.assertIs(self.passed["passed"], True)
        self.assertEqual(self.placed_ids(), PREREQUISITES)
        self.quiz_id = self.passed["quiz_id"]

    def lower(self, now=None):
        return self.amend(self.quiz_id, {"q3": REPEAT}, now=now)

    def test_the_placements_are_taken_back(self):
        xp = self.xp()
        badges = copy.deepcopy(self.state["badges"])
        reply = self.lower()
        self.assertEqual(reply["score"], {"correct": 7, "total": 9, "percent": 78})
        self.assertIs(reply["passed"], False)
        self.assertEqual(reply["taken_back"], {"n": 7, "kept": 0})
        self.assertNotIn("credited", reply)
        self.assertNotIn("seeded", reply)
        self.assertEqual(self.placed_ids(), [])
        for cid in PREREQUISITES:
            self.assertEqual(self.row(cid), store.row({}, cid), cid + " is as if never touched")
        self.assertEqual(self.xp(), xp, "XP already given is never taken back")
        self.assertEqual(self.state["badges"], badges)
        self.assertEqual(self.saved()["concepts"], self.state["concepts"])
        self.assertEqual([event["type"] for event in self.events()][-1], "quiz_amend")
        self.assertHealthy()

    def test_the_concept_is_back_where_it_was_and_the_sitting_counts_as_a_failed_test_out(self):
        self.lower()
        row = self.row(TESTOUT_TARGET)
        self.assertEqual((row["attempts"], row["mastery"], row["window"], row["due"]), (0, 0.0, [], None))
        self.assertIsNone(row.get("last_quiz"), "the quiz is no longer a quiz on the concept")
        self.assertEqual(row["last_testout"], self.quiz_id)
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1})
        self.assertEqual(row["quiz_ids"], [self.quiz_id])
        self.assertEqual(row.get("recent") or [], [])
        self.assertEqual([m["q"] for m in row["mistakes"]], ["T item 9"], "what the test-out showed is kept")
        self.assertRefusedUnchanged("E_TESTOUT_LIMIT", self.new, TESTOUT_TARGET, "testout",
                                    choice_quiz("T again 55", 10, 2), later(hours=1))
        self.assertRefusedUnchanged("E_STALE_QUIZ", self.new, TESTOUT_TARGET, "testout",
                                    choice_quiz("T", 10, 2), later(days=1))

    def test_the_reply_says_what_was_taken_back(self):
        reply = self.lower()
        self.assertTrue(reply["say"].startswith(
            "7 of 9 right - not enough to test out of Solving One-Variable Linear Equations (80% needed), so "
            "with the correction it is no longer a pass. Solving One-Variable Linear Equations goes back to "
            "where it was before the test-out, and the 7 concepts it had marked as placed are no longer "
            "placed."), reply["say"])
        self.assertNotIn("Nothing has changed", reply["say"])
        self.assertIn(" Locked again: ", reply["say"])
        self.assertNotIn("until this is solid", reply["say"])
        self.assertEqual(reply["mastery"]["status_before"], "in_progress")
        self.assertEqual(reply["mastery"]["status_after"], "locked")
        self.assertEqual(reply["gate"]["why"], "With the correction the test-out is not a pass, so it is back "
                                               "where it was before the test-out.")
        relocked = [item["id"] for item in reply["relocked"]]
        self.assertIn(TESTOUT_TARGET, relocked)
        self.assertIn(SECOND, relocked)

    def test_the_stored_record_reads_as_a_failed_test_out(self):
        self.lower()
        record = store.load_quiz_record(self.home, self.quiz_id)
        self.assertIs(record["passed"], False)
        self.assertEqual(record["score"], {"correct": 7, "total": 9, "percent": 78})
        for key in ("credited", "seeded", "subject_credit", "left_for_later", "quality"):
            self.assertNotIn(key, record)
        self.assertEqual(record["after"]["attempts"], 0)
        self.assertEqual(record["after"]["last_testout"], self.quiz_id)
        self.assertEqual(record["amended"]["q3"]["basis"], "repeat")
        report = self.read("quizzes/2026-12/%s.md" % self.quiz_id)
        self.assertIn("7 of 9", report)

    def test_a_placed_concept_quizzed_since_keeps_its_own_result(self):
        check = self.sit(cid="alg_008", kind="check", quiz=choice_quiz("Check 66", 6, 1), now=later(minutes=10))
        self.assertIs(check["passed"], True)
        kept = self.row("alg_008")
        reply = self.lower()
        self.assertEqual(reply["taken_back"], {"n": 6, "kept": 1})
        # Its own result stays as it was. The row no longer names the test-out that placed it,
        # which has failed: should the check be taken off the row later, the placement under
        # it is known to be gone.
        self.assertEqual(kept.pop("seeded_by"), self.quiz_id)
        self.assertEqual(self.row("alg_008"), kept)
        self.assertEqual(self.placed_ids(), ["alg_008"])
        self.assertIn("the 6 concepts it had marked as placed are no longer placed. 1 placed concept quizzed "
                      "since keeps its own result.", reply["say"])

    def test_concepts_placed_by_something_else_stay_placed(self):
        # trig_001 was placed by a placement check, not by this test-out.
        row = self.row("trig_001")
        row.update({"seeded": True, "seeded_by": placement.BY_PLACEMENT, "mastery": C.SEED_MASTERY,
                    "last_correct": TODAY, "due": day(C.SEED_REVIEW_DAYS)})
        store.set_row(self.state, "trig_001", row)
        store.commit(self.home, self.state, "test_setup", {}, later(minutes=5))
        self.lower()
        self.assertEqual(self.placed_ids(), ["trig_001"])

    def test_a_later_correction_that_makes_it_a_pass_again_places_them_afresh(self):
        self.lower()
        reply = self.amend(self.quiz_id, {"q9": KEY_ERROR}, now=later(hours=1))
        self.assertEqual(reply["score"], {"correct": 8, "total": 9, "percent": 89})
        self.assertIs(reply["passed"], True)
        self.assertEqual(reply["seeded"], 7)
        self.assertNotIn("taken_back", reply)
        self.assertEqual(self.placed_ids(), PREREQUISITES)
        row = self.row(TESTOUT_TARGET)
        self.assertEqual((row["attempts"], row["last_quiz"]), (1, self.quiz_id))
        self.assertEqual(row["testouts"], {"date": TODAY, "n": 1})
        record = store.load_quiz_record(self.home, self.quiz_id)
        self.assertEqual(record["seeded"], PREREQUISITES, "listed once, not once per grading")
        self.assertEqual(record["credited"], {"n": 7, "by_domain": {"algebra": 7}})
        self.assertHealthy()

    def test_a_pass_that_stays_a_pass_takes_nothing_back(self):
        reply = self.amend(self.quiz_id, {"q9": KEY_ERROR})
        self.assertIs(reply["passed"], True)
        self.assertNotIn("taken_back", reply)
        self.assertEqual(self.placed_ids(), PREREQUISITES)
        self.assertEqual(self.row(TESTOUT_TARGET)["attempts"], 1)

    def test_a_failed_test_out_that_stays_failed_still_says_nothing_has_changed(self):
        failed = self.sit_testout("trig_001", "TR", wrong=("q1", "q2", "q3", "q4"), now=later(minutes=10))
        reply = self.amend(failed["quiz_id"], {"q1": KEY_ERROR})
        self.assertIs(reply["passed"], False)
        self.assertNotIn("taken_back", reply)
        self.assertIn("Nothing has changed", reply["say"])
        self.assertEqual(reply["gate"]["why"], "The test-out was not passed, so nothing about it has changed.")


class PassAmendedIntoAFailBeforePlacement(AuditCase):
    """The test-out that finished onboarding: onboarding stays finished, with nothing placed."""

    placed = False      # QuizCase: onboarding is not finished when the test starts

    def test_onboarding_stays_complete_with_nothing_placed(self):
        passed = self.sit_testout(TESTOUT_TARGET, "T", wrong=("q9", "q10"))
        self.assertEqual(self.state["onboarding"]["placement"]["seeded"], 7)
        self.amend(passed["quiz_id"], {"q3": REPEAT})
        onboarding = self.saved()["onboarding"]
        self.assertIs(onboarding["complete"], True)
        self.assertEqual(onboarding["placement"]["seeded"], 0)
        self.assertEqual(onboarding["placement"]["by_testout"], passed["quiz_id"])
        self.assertIs(onboarding["placement"]["skipped"], True)
        self.assertFalse(placement.placed(self.state), "a placement check can still be taken")
        self.assertEqual(self.placed_ids(), [])
        self.assertHealthy()
        # A later correction that makes it a pass again counts what it places once more.
        self.amend(passed["quiz_id"], {"q9": KEY_ERROR}, now=later(hours=1))
        self.assertEqual(self.saved()["onboarding"]["placement"]["seeded"], 7)
        self.assertEqual(self.placed_ids(), PREREQUISITES)
        self.assertHealthy()

    def test_a_pass_amended_higher_does_not_count_its_placements_twice(self):
        passed = self.sit_testout(TESTOUT_TARGET, "T", wrong=("q9", "q10"))
        self.amend(passed["quiz_id"], {"q9": KEY_ERROR})
        self.assertEqual(self.saved()["onboarding"]["placement"]["seeded"], 7)


class SubjectPassAmendedIntoAFail(AuditCase):
    """The case with the most at stake: a capstone's test-out places a whole subject."""

    def setUp(self):
        super().setUp()
        self.topics = [cid for cid in CUR.domain_concepts("algebra") if cid != CAPSTONE]
        quiz = [mc("Capstone item %d" % n, transfer=n > 8, concept_id=self.topics[n % len(self.topics)])
                for n in range(1, 11)]
        self.passed = self.sit(cid=CAPSTONE, kind="testout", quiz=quiz, wrong=("q9", "q10"))
        self.assertIs(self.passed["passed"], True)
        # Twelve topics, less the two whose questions were answered wrong.
        self.assertEqual(self.passed["credited"], {"n": 10, "by_domain": {"algebra": 10}})

    def test_the_whole_subject_goes_back(self):
        tagged = [CUR.meta(self.topics[n % len(self.topics)])["id"] for n in (9, 10)]
        reply = self.amend(self.passed["quiz_id"], {"q3": REPEAT})
        self.assertIs(reply["passed"], False)
        self.assertEqual(reply["taken_back"], {"n": 10, "kept": 0})
        self.assertIn("goes back to where it was before the test-out, and the 10 concepts it had marked as "
                      "placed are no longer placed.", reply["say"])
        placed = [cid for cid in self.state["concepts"] if self.row(cid)["seeded"]]
        self.assertEqual(placed, [])
        # Only the capstone's own row and the mistakes its tagged questions showed are left.
        self.assertEqual(sorted(self.state["concepts"]), sorted([CAPSTONE] + tagged))
        for cid in tagged:
            row = self.row(cid)
            self.assertEqual((row["seeded"], row["mastery"], len(row["mistakes"])), (False, 0.0, 1))
        row = self.row(CAPSTONE)
        self.assertEqual((row["attempts"], row["mastery"], row.get("last_quiz")), (0, 0.0, None))
        self.assertEqual(row["last_testout"], self.passed["quiz_id"])
        record = store.load_quiz_record(self.home, self.passed["quiz_id"])
        self.assertNotIn("subject_credit", record)
        self.assertNotIn("credited", record)
        today = clock.today(self.state.get("settings"), later(hours=1))
        statuses = session.statuses(self.state, CUR, today)
        self.assertEqual(sum(1 for info in statuses.values() if info["status"] == "completed"), 0)
        self.assertRefusedUnchanged("E_TESTOUT_LIMIT", self.new, CAPSTONE, "testout",
                                    choice_quiz("Capstone again 88", 10, 2), later(hours=1))
        self.assertHealthy()

    def test_a_miss_corrected_to_right_places_its_topic(self):
        missed = [self.topics[n % len(self.topics)] for n in (9, 10)]
        self.assertEqual([self.row(cid)["seeded"] for cid in missed], [False, False])
        titles = tuple(CUR.meta(cid)["title"] for cid in sorted(missed, key=CUR.position))
        self.assertIn("Answered wrong, so not placed: %s and %s. They come up as lessons in the usual order, "
                      "or next if you ask. If a miss was only a slip, a short test-out on that topic settles "
                      "it." % titles, self.passed["say"])
        reply = self.amend(self.passed["quiz_id"], {"q9": KEY_ERROR})
        self.assertEqual([self.row(cid)["seeded"] for cid in missed], [True, False])
        self.assertEqual(reply["credited"], {"n": 1, "by_domain": {"algebra": 1}})
        self.assertIn("Answered wrong, so not placed: %s." % CUR.meta(missed[1])["title"], reply["say"])
        self.assertHealthy()

    def test_one_placement_is_said_in_the_singular(self):
        text = quizflow._say_taken_back("7 of 9 right", "Algebra Capstone", 80, {"n": 1, "kept": 2})
        self.assertIn("and the 1 concept it had marked as placed is no longer placed. 2 placed concepts "
                      "quizzed since keep their own result.", text)
        text = quizflow._say_taken_back("7 of 9 right", "Algebra Capstone", 80, {"n": 0, "kept": 0})
        self.assertTrue(text.endswith("Algebra Capstone goes back to where it was before the test-out."), text)


# --- the same through the command line, on the shipped curriculum ----------------------------

class ThroughTheCommandLine(cli_support.CliCase):

    def test_a_subject_pass_corrected_into_a_fail(self):
        cur = cli_support.CUR
        capstone = cur.capstone("algebra")
        self.init()
        passed = self.sit(capstone, "testout", choice_quiz("T", 10, 2), 0, wrong=("q9", "q10"))
        placed = passed["credited"]["n"]
        self.assertGreater(placed, 50)
        self.assertEqual(self.state()["onboarding"]["placement"]["seeded"], placed)

        reply = self.etta("quiz", "amend", passed["quiz_id"], "--file",
                          self.write("changes.json", {"q3": REPEAT}), now=cli_support.at(20))
        self.assertIs(reply["passed"], False)
        self.assertEqual(reply["taken_back"], {"n": placed, "kept": 0})
        self.assertIn("the %d concepts it had marked as placed are no longer placed" % placed, reply["say"])
        state = self.state()
        self.assertEqual([cid for cid, row in state["concepts"].items() if row.get("seeded")], [])
        self.assertEqual(state["onboarding"]["placement"]["seeded"], 0)
        self.assertIs(state["onboarding"]["complete"], True)
        again = self.fails("E_TESTOUT_LIMIT", "quiz", "new", capstone, "--kind", "testout", "--file",
                           self.write("again.json", choice_quiz("T again 91", 10, 2)), now=cli_support.at(40))
        self.assertIn("tomorrow", again["fix"])
        self.assertIs(self.etta("doctor", now=cli_support.at(50))["healthy"], True)
        self.assertIs(self.etta("rebuild", now=cli_support.at(51))["identical"], True)
        # The plan starts the learner from the top again.
        first = self.etta("session", now=cli_support.at(52))["queue"][0]
        self.assertEqual((first["kind"], first["id"]), ("new", cli_support.FIRST))

    def test_a_leftover_copy_of_a_failed_test_out(self):
        self.placed()
        quiz = choice_quiz("T", 10, 2)
        wrong = ("q1", "q2", "q3")
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "alg_010", "--kind", "testout", "--file", self.write("quiz.json", quiz))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, wrong)),
                  now=cli_support.at(5))
        leftover = self.read("pending/quiz.json")
        judgments = self.write("judgments.json", judgments_for(quiz, wrong))
        first = self.etta("quiz", "record", "--file", judgments, now=cli_support.at(7))
        self.assertIs(first["passed"], False)
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write(leftover)
        before = tree(self.home)
        self.fails("E_ALREADY_RECORDED", "quiz", "record", "--file", judgments, now=cli_support.at(9))
        self.assertEqual(tree(self.home), before, "a refused command leaves every file as it was")
        # C070: the sitting is not told to judge the quiz again, nor to pick it up.
        status = self.etta("status", now=cli_support.at(9))
        self.assertIs(status["pending_quiz"]["already_recorded"], True)
        self.assertIn("quiz discard", status["pending_quiz"]["next_step"])
        self.assertNotEqual((status["resume"] or {}).get("quiz_id"), first["quiz_id"])
        # Nor do the learner's own pages say that the quiz still needs grading.
        self.etta("dashboard", now=cli_support.at(9))
        for page in ("dashboard.html", "PROGRESS.md"):
            self.assertNotIn("still needs grading", self.read(page), page)
        self.etta("quiz", "discard", now=cli_support.at(10))
        self.assertEqual(self.state()["concepts"]["alg_010"]["testouts"], {"date": "2026-12-21", "n": 1})


class AnEarlierCopyOfARecordedQuiz(cli_support.CliCase):
    """A synced folder brought back the file of a quiz in progress after the quiz was recorded. It was offered
    to be finished, and once every question was answered again, `quiz record` refused it."""

    def test_it_is_not_offered_again(self):
        self.placed()
        quiz = standard_quiz("L")
        self.etta("quiz", "new", "--accept-warnings", cli_support.FIRST, "--kind", "standard",
                  "--file", self.write("quiz.json", quiz))
        earlier = self.read("pending/quiz.json")
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz)), now=cli_support.at(5))
        self.etta("quiz", "record", "--file", self.write("judgments.json", judgments_for(quiz)),
                  now=cli_support.at(7))
        with open(os.path.join(self.home, "pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write(earlier)
        pending = self.etta("open", now=cli_support.at(9))["pending_quiz"]
        self.assertIs(pending["already_recorded"], True)
        self.assertIn("quiz discard", pending["next_step"])


# --- replay on another device gives the same result -----------------------------------------

class ReplayOfATakenBackPass(replay_support.ReplayCase):
    """A sitting set aside on one device holds a passed test-out and the amendment that made
    it a fail. Replayed onto the newer record, the placements are taken back there too,
    whether the set-aside quiz record was written by this engine or by the one before the fix
    (which left what the pass credited in the record)."""

    def run_case(self, as_before_the_fix):
        at = replay_support.at
        quiz = choice_quiz("RT", 10, 2)
        quiz_id = self.mine.quiz(at(40), "alg_010", quiz, kind="testout", wrong=("q9", "q10"))
        self.assertIs(self.mine.state()["concepts"]["alg_008"]["seeded"], True, "the pass placed alg_008")
        self.mine.amend(at(45), quiz_id, {"q3": dict(REPEAT)})
        if as_before_the_fix:
            path = self.mine.path("quizzes/2026-12/%s.json" % quiz_id)
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
            record.update({"seeded": ["alg_008"], "credited": {"n": 1, "by_domain": {"algebra": 1}},
                           "quality": "good"})
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz"], reply)
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual([event["type"] for event in self.replayed()],
                         ["quiz_new", "quiz_submit", "quiz_record", "quiz_amend"])
        now_id = reply["carried"][1]["now"]
        state = self.mine.state()
        self.assertNotIn("alg_008", state["concepts"], "the placement went back on this device too")
        row = store.row(state, "alg_010")
        self.assertEqual((row["attempts"], row.get("last_quiz"), row["last_testout"]), (0, None, now_id))
        record = store.load_quiz_record(self.mine.home, now_id)
        self.assertIs(record["passed"], False)
        self.assertEqual(record["score"]["correct"], 7)
        self.assertNotIn("credited", record)
        self.assertHealthy()

    def test_a_record_made_by_this_engine(self):
        self.run_case(as_before_the_fix=False)

    def test_a_record_made_before_the_fix(self):
        self.run_case(as_before_the_fix=True)


if __name__ == "__main__":
    unittest.main()
