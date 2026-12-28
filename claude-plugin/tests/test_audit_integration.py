"""Answers submitted under an older answer checker, and replays compared on the whole concept row."""

import copy
import json
import os
import shutil
import sys
import unittest
from datetime import timedelta

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import quizflow, store  # noqa: E402

from test_audit_grading import AUDIT_ANSWERS, AUDIT_SHEET, RIGHT_ANSWERS, SheetCase, choice, fill, written  # noqa: E402
from test_audit_sync import ReplayedResultCase  # noqa: E402
from test_cli import at as cli_at  # noqa: E402
from test_quizflow_support import CUR, answers_for, judgments_for, standard_quiz  # noqa: E402
from test_sync_replay import at  # noqa: E402


# --- answers submitted before the checker was corrected ------------------------------------------

class SubmittedBeforeTheCheckerWasCorrected(SheetCase):
    """A quiz in progress keeps the verdicts its answers got when they were submitted. These tests rewrite them
    to an older checker's, which credited every answer of the audit's sheet."""

    def seal_as_credited(self, *ids):
        """Rewrite the quiz in progress's sealed verdicts for these questions to "correct"."""
        path = os.path.join(self.home, "pending", "quiz.json")
        with open(path, encoding="utf-8") as handle:
            pending = json.load(handle)
        sealed = store.unseal(pending["objective"])
        for qid in ids:
            sealed[qid] = dict(sealed[qid], verdict="correct", score=1.0)
        pending["objective"] = store.seal(sealed)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(pending, handle)

    def lists_again(self):
        return self.etta("quiz", "submit", now=cli_at(3))

    def test_credit_the_old_checker_gave_is_not_recorded(self):
        new = self.open_quiz(AUDIT_SHEET)
        self.submit(AUDIT_ANSWERS)
        self.seal_as_credited("q1", "q2", "q3", "q4", "q5", "q6")

        lists = self.lists_again()
        self.assertEqual((lists["auto_correct"], lists["blank"]), (["q6"], ["q3"]))
        self.assertEqual(self.ids(lists["to_verify"]), ["q1", "q2"])
        self.assertEqual(self.ids(lists["to_judge"]), ["q4", "q5"])

        # q3 is blank, so it is wrong under any checker and needs no judgment.
        refused = self.refused("E_MISSING_JUDGMENT", "quiz", "record", now=cli_at(4))
        for qid in ("q1 was credited when the answers were submitted", "q2 was credited",
                    "q4 could not be checked automatically", "q5 could not be checked automatically"):
            self.assertIn(qid, refused["message"])
        self.assertNotIn("q3", refused["message"])
        self.assertNotIn("q6", refused["message"])

        # These two verdicts do not count as a look at q1 and q2.
        unread = {"q4": {"verdict": "incorrect"}, "q5": {"verdict": "incorrect"}}
        refused = self.refused_file("E_MISSING_JUDGMENT", "record", "judgments.json", {"judgments": unread})
        self.assertIn("q1 was credited", refused["message"])
        self.assertNotIn("q4", refused["message"])

        result = self.record(dict(unread, q1={"error_pattern": "unit_prefix_case"},
                                  q2={"error_pattern": "mixed_number_read_as_digits"}))
        self.assertEqual(result["quiz_id"], new["quiz_id"])
        self.assertEqual(result["score"], {"correct": 1, "total": 6, "percent": 17})
        self.assertIs(result["passed"], False)
        self.assertEqual((result["mastery"]["before"], result["mastery"]["after"]), (0.0, 0.0))
        self.assertEqual((result["xp"], result["unlocked"]), ([], []))
        stored = {entry["id"]: (entry["verdict"], entry["score"]) for entry in self.stored(result["quiz_id"])["results"]}
        self.assertEqual(stored, {"q1": ("incorrect", 0.0), "q2": ("incorrect", 0.0), "q3": ("incorrect", 0.0),
                                  "q4": ("incorrect", 0.0), "q5": ("incorrect", 0.0), "q6": ("correct", 1.0)})

    def test_an_answer_that_was_right_all_along_is_credited_by_the_tutor(self):
        # The old checker matched an option in any letter case. "No Solution" is right, so the tutor is asked and
        # it is never just marked wrong.
        sheet = [choice("How many solutions has 0x = 5?", ["one", "no solution", "two", "every number"],
                        "no solution")] + AUDIT_SHEET[1:]
        self.open_quiz(sheet)
        self.submit(dict(RIGHT_ANSWERS, q1="No Solution"))
        self.seal_as_credited("q1")
        self.assertEqual(self.ids(self.lists_again()["to_verify"]), ["q1"])
        refused = self.refused("E_MISSING_JUDGMENT", "quiz", "record", now=cli_at(4))
        self.assertIn("q1 was credited when the answers were submitted", refused["message"])
        self.assertIn("override it with a basis if the answer is right", refused["message"])
        result = self.record({"q1": {"override": "correct", "basis": "equivalent_answer"}})
        self.assertEqual(result["score"], {"correct": 6, "total": 6, "percent": 100})
        self.assertIs(result["passed"], True)

    def test_answers_this_engine_took_in_are_recorded_as_before(self):
        # An answer the key marks wrong needs no judgment to be recorded.
        self.open_quiz(AUDIT_SHEET)
        submitted = self.submit(dict(RIGHT_ANSWERS, q2="6"))
        self.assertEqual(self.ids(submitted["to_verify"]), ["q2"])
        self.assertEqual(self.lists_again()["auto_correct"], submitted["auto_correct"])
        result = self.record()
        self.assertEqual(result["score"], {"correct": 5, "total": 6, "percent": 83})

    def test_an_answer_the_corrected_checker_now_credits_is_credited(self):
        # The old checker marked "1 1/2" for 1.5 wrong.
        sheet = [fill("What is 3 divided by 2?", "1.5")] + AUDIT_SHEET[1:]
        self.open_quiz(sheet)
        self.submit(dict(RIGHT_ANSWERS, q1="1 1/2"))
        path = os.path.join(self.home, "pending", "quiz.json")
        with open(path, encoding="utf-8") as handle:
            pending = json.load(handle)
        sealed = store.unseal(pending["objective"])
        sealed["q1"] = dict(sealed["q1"], verdict="incorrect", score=0.0)
        pending["objective"] = store.seal(sealed)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(pending, handle)
        self.assertEqual(self.lists_again()["auto_correct"], ["q1", "q2", "q3", "q4", "q5", "q6"])
        self.assertEqual(self.record()["score"], {"correct": 6, "total": 6, "percent": 100})


# --- a replayed quiz gives what the device recorded -------------------------------------------------------

class ReplayedWithEveryFix(ReplayedResultCase):
    """Compares each concept's whole row, apart from the fields that name a quiz (a replayed quiz has a
    new id), and the onboarding."""

    NAMES_A_QUIZ = ("last_quiz", "last_testout", "quiz_ids", "seeded_by")

    @classmethod
    def credit(cls, state, cid):
        row = store.row(state, cid)
        kept = dict((name, value) for name, value in row.items() if name not in cls.NAMES_A_QUIZ)
        kept["names a last quiz"] = bool(row.get("last_quiz"))
        kept["names a last test-out"] = bool(row.get("last_testout"))
        kept["quizzes kept"] = len(row.get("quiz_ids") or [])
        kept["placed by a quiz"] = bool(row.get("seeded_by"))
        return kept

    def outcome(self, quiz_id):
        out = super().outcome(quiz_id)
        onboarding = copy.deepcopy(store.load(self.mine.home).get("onboarding"))
        if isinstance((onboarding or {}).get("placement"), dict):
            onboarding["placement"].pop("by_testout", None)
        out["onboarding"] = onboarding
        return out

    def whole_quiz(self, when, cid, kind, quiz, answers, judgments):
        """new, submit and record on this device, a minute apart. Returns (quiz id, submit's reply)."""
        home = self.mine.home
        new = self.mine.command(when, lambda state: quizflow.new(home, state, CUR, cid, kind,
                                                                 copy.deepcopy(quiz), when))
        later = when + timedelta(minutes=1)
        submitted = self.mine.command(later, lambda state: quizflow.submit(home, state, CUR, answers, later))
        last = when + timedelta(minutes=2)
        self.mine.command(last, lambda state: quizflow.record(home, state, CUR, judgments, None, last))
        return new["quiz_id"], submitted

    def test_a_pass_that_a_correction_made_a_fail_is_taken_back_in_the_replay_too(self):
        # Eight of ten passes and places the prerequisites; then one right answer turns out to repeat an earlier
        # question, which leaves seven of nine.
        quiz_id = self.sit(at(40), "alg_010", "testout", wrong=("q2", "q3"))
        self.assertTrue(self.outcome(quiz_id)["passed"])
        placed = [cid for cid in CUR.ids() if store.row(store.load(self.mine.home), cid).get("seeded_by") == quiz_id]
        self.assertTrue(placed, "the pass placed its prerequisites")
        amended = self.mine.amend(at(45), quiz_id, {"q1": {"basis": "repeat"}})
        self.assertEqual((amended["passed"], amended["taken_back"]["n"]), (False, len(placed)))
        before, reply = self.assertSameOutcome(quiz_id)
        self.assertEqual((before["passed"], before["score"]["correct"], before["score"]["total"]), (False, 7, 9))
        state = store.load(self.mine.home)
        self.assertEqual([cid for cid in CUR.ids() if store.row(state, cid)["seeded"]], [],
                         "nothing is left placed after the replay either")
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz"])

    def test_a_subject_test_out_taken_back_is_taken_back_in_the_replay_too(self):
        quiz_id = self.sit(at(40), "alg_030", "testout", wrong=("q2", "q3"))
        self.assertTrue(self.outcome(quiz_id)["passed"])
        self.mine.amend(at(45), quiz_id, {"q1": {"basis": "repeat"}})
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertFalse(before["passed"])

    def test_a_failed_test_out_corrected_into_a_pass_passes_in_the_replay(self):
        quiz_id = self.sit(at(40), "alg_010", "testout", wrong=("q2", "q3", "q4"))
        self.assertFalse(self.outcome(quiz_id)["passed"])
        self.mine.amend(at(45), quiz_id, {"q2": {"basis": "key_error", "verdict": "correct"}})
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertTrue(before["passed"])

    def test_answers_the_corrected_checker_reads_differently_replay_to_the_same_result(self):
        megawatts = choice("Which is equal to 5 million watts?", ["5 MW", "5 mW", "500 W", "5 kW"], "5 MW")
        megawatts["options"][1]["misconception"] = "unit_prefix_case"
        quiz = [
            megawatts,
            choice("How many solutions has 0x = 5?", ["one", "no solution", "two", "every number"], "no solution"),
            fill("What is 3 divided by 2?", "1.5"),
            fill("Which relation holds between 2/4 and 0.5? Enter <, = or >.", "="),
            fill("What is 3 minus 3?", "0"),
            fill("How many grams are in a kilogram?", "1000", is_transfer=True),
            fill("Which of <, <=, =, >=, > means strictly less than?", "<"),
            dict(written("Explain why zero is even."), is_transfer=True),
        ]
        answers = {"answers": {"q1": "5 mW", "q2": "No Solution", "q3": "1 1/2", "q4": "", "q5": "1/(1/0)",
                               "q6": "1 000", "q7": "<=", "q8": "It is two times zero."}}
        judgments = {"judgments": {
            "q1": {"error_pattern": "unit_prefix_case"},
            "q2": {"override": "correct", "basis": "equivalent_answer", "feedback": "The same words."},
            "q5": {"verdict": "incorrect", "error_pattern": "divides_by_zero"},
            "q6": {"verdict": "correct"},
            "q7": {"verdict": "incorrect", "error_pattern": "mixes_up_relation_signs"},
            "q8": {"score": 0.7}}}
        quiz_id, submitted = self.whole_quiz(at(40), "alg_008", "standard", quiz, answers, judgments)
        self.assertEqual((submitted["auto_correct"], submitted["blank"]), (["q3"], ["q4"]))
        self.assertEqual([item["id"] for item in submitted["to_verify"]], ["q1", "q2"])
        self.assertEqual([item["id"] for item in submitted["to_judge"]], ["q5", "q6", "q7", "q8"])
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertEqual((before["score"]["correct"], before["score"]["total"]), (4, 8))
        self.assertEqual([entry[1] for entry in before["results"]],
                         ["incorrect", "correct", "correct", "incorrect", "incorrect", "correct", "incorrect",
                          "correct"])

    def test_a_check_keeps_its_day_through_a_replay(self):
        # Both devices start with alg_003 placed and never quizzed; this one then checks it.
        def place(state):
            row = store.row(state, "alg_003")
            row.update(seeded=True, mastery=0.85, attempts=0, window=[], due="2026-12-21")
            row.pop("last_quiz", None)
            store.set_row(state, "alg_003", row)
            return store.commit(self.other.home, state, "test_setup", {}, at(31))
        self.other.command(at(31), place)
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.point = self.other.last_seq()

        quiz = standard_quiz("CK")[:6]
        quiz_id, _submitted = self.whole_quiz(at(40), "alg_003", "check", quiz, answers_for(quiz),
                                              judgments_for(quiz))
        self.assertEqual(store.row(store.load(self.mine.home), "alg_003").get("checked_on"), "2026-12-21")
        self.assertSameOutcome(quiz_id)
        self.assertEqual(store.row(store.load(self.mine.home), "alg_003").get("checked_on"), "2026-12-21",
                         "the replayed check keeps the day, so no second check is planned that day")


if __name__ == "__main__":
    unittest.main()
