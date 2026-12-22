"""Tests for the faults an outside audit found in the replay of a set-aside sitting and in the
moves around it (docs/design/SYNC.md, sections 7.1, 7.3 and 7.4). Each test here fails on the
engine as it was before the fix it covers.

What is checked:
- a quiz graded with a mark that lowers a right answer ("set_aside": "repeat" or
  "not_transfer": true) replays to the same score, the same credit and the same marks, so a
  test-out that failed on the device does not pass in the replay;
- two corrections to one quiz, made one after the other, are both replayed, so a test-out that
  passed on the device does not fail in the replay;
- a setting the other device held for a while and then changed is not taken as already there;
- the common point never sits after a number at which the two histories differ;
- `sync unlink` never drops a set-aside sitting it could not write as a sitting file;
- a closing save planned again after a refusal, or after another device saved first, still
  marks the sitting closed.
"""

import copy
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import lessons, quizflow, replay, replayaside, store  # noqa: E402
from ettalib import sync, synccmds, syncids, syncjoin, syncpack, syncsave, syncstate  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402
import sync_driver as D  # noqa: E402
from sync_fake_store import FakeStore  # noqa: E402

from test_quizflow_support import CUR, answers_for, judgments_for, standard_quiz  # noqa: E402
from test_sync_replay import ReplayCase, at, history_lines, read_events  # noqa: E402

TESTOUT = "alg_010"        # not yet quizzed; alg_008 before it is not completed either
STANDARD = "alg_008"       # open (alg_006 and alg_007 are completed), not yet quizzed


# --- a replayed quiz gives the result the device gave ----------------------------------------------

class ReplayedResultCase(ReplayCase):
    """The other device does nothing after the two devices part, so the record this device's
    sitting is replayed onto is the one it started from: the replay must then give exactly what
    the device itself recorded."""

    def sit(self, when, cid, kind, wrong=(), marks=None):
        """A whole quiz on this device (new, submit, record), the judgments carrying `marks`
        ({question id: {"set_aside": "repeat"} or {"not_transfer": True}}). Returns the quiz id."""
        quiz = standard_quiz("AU")
        out = self.mine.command(when, lambda state: quizflow.new(self.mine.home, state, CUR, cid, kind,
                                                                 copy.deepcopy(quiz), when))
        later = when + timedelta(minutes=1)
        self.mine.command(later, lambda state: quizflow.submit(self.mine.home, state, CUR,
                                                               answers_for(quiz, wrong), later))
        judgments = judgments_for(quiz, wrong)
        for qid, mark in (marks or {}).items():
            judgments["judgments"].setdefault(qid, {}).update(mark)
        last = when + timedelta(minutes=2)
        self.mine.command(last, lambda state: quizflow.record(self.mine.home, state, CUR, judgments, None, last))
        return out["quiz_id"]

    def outcome(self, quiz_id):
        """What this device's folder holds of a quiz and of everything it touched: the score,
        whether it passed, every question's result with its marks, the amendments, the event that
        recorded it, every concept's row and the XP."""
        home = self.mine.home
        record = store.load_quiz_record(home, quiz_id)
        state = store.load(home)
        recorded = [event for event in read_events(home)
                    if event["type"] in ("quiz_record", "testout_failed", "quiz_amend")
                    and event["payload"].get("quiz_id") == quiz_id]
        return {
            "score": record["score"], "passed": record.get("passed"),
            "results": [(result["id"], result["verdict"], result["score"], result.get("set_aside"),
                         bool(result.get("not_transfer"))) for result in record["results"]],
            "amended": dict((qid, change["basis"]) for qid, change in (record.get("amended") or {}).items()),
            "events": [(event["type"], event["payload"]["n_correct"], event["payload"]["total"],
                        [(entry["id"], entry.get("set_aside"), entry.get("not_transfer"))
                         for entry in event["payload"]["questions"]]) for event in recorded],
            "rows": dict((cid, self.credit(state, cid)) for cid in CUR.ids()),
            "xp": (state.get("xp") or {}).get("total"),
        }

    @staticmethod
    def credit(state, cid):
        row = store.row(state, cid)
        return dict((name, row.get(name)) for name in ("attempts", "mastery", "window", "streak", "interval",
                                                       "due", "awards", "placed", "last_correct"))

    def replayed_outcome(self, quiz_id):
        """Set this device's sitting aside, replay it onto the unchanged record, and return
        (the reply, the outcome of the quiz as replayed)."""
        aside = self.set_aside()
        reply = self.replay(aside)
        now_ids = [item["now"] for item in reply["carried"] if item.get("quiz_id") == quiz_id and item.get("now")]
        self.assertTrue(now_ids, reply["say"])
        return reply, self.outcome(now_ids[-1])

    def assertSameOutcome(self, quiz_id):
        before = self.outcome(quiz_id)
        reply, after = self.replayed_outcome(quiz_id)
        self.assertEqual(reply["not_carried"], [], reply["say"])
        for name in sorted(before):
            self.assertEqual(after[name], before[name], "%s differs after the replay" % name)
        self.assertPlain(reply)
        self.assertHealthy()
        return before, reply


class MarksAtFirstGradingTest(ReplayedResultCase):

    def test_a_test_out_that_failed_with_a_repeated_question_left_out_does_not_pass_in_the_replay(self):
        # Eight right of ten, one of them a repeat of an earlier question: seven of nine counts.
        quiz_id = self.sit(at(40), TESTOUT, "testout", wrong=("q2", "q3"), marks={"q1": {"set_aside": "repeat"}})
        device = self.outcome(quiz_id)
        self.assertFalse(device["passed"])
        self.assertEqual((device["score"]["correct"], device["score"]["total"]), (7, 9))
        before, reply = self.assertSameOutcome(quiz_id)
        self.assertIn("(7 of 9)", reply["say"])
        self.assertEqual(before["events"][0][0], "testout_failed")
        self.assertEqual(store.row(store.load(self.mine.home), TESTOUT).get("attempts"), 0, "nothing credited")

    def test_a_test_out_too_short_to_count_does_not_pass_in_the_replay(self):
        # C089: ten right, five of them repeats set aside: five counted answers are too few
        # for a pass, on this device and when the sitting is put back on the shared record.
        marks = {"q%d" % n: {"set_aside": "repeat"} for n in range(1, 6)}
        quiz_id = self.sit(at(40), TESTOUT, "testout", marks=marks)
        device = self.outcome(quiz_id)
        self.assertFalse(device["passed"])
        self.assertEqual((device["score"]["correct"], device["score"]["total"]), (5, 5))
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertEqual(before["events"][0][0], "testout_failed")
        row = store.row(store.load(self.mine.home), TESTOUT)
        self.assertEqual((row.get("attempts"), row.get("testouts")), (0, None), "nothing credited or counted")

    def test_a_question_left_out_at_first_grading_is_left_out_of_a_replayed_quiz(self):
        quiz_id = self.sit(at(40), STANDARD, "standard", wrong=("q2",), marks={"q1": {"set_aside": "repeat"}})
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertEqual(before["score"]["total"], 9)
        self.assertIn(("q1", "correct", 1.0, "repeat", False), before["results"])

    def test_an_answer_not_counted_as_a_new_setting_at_first_grading_stays_so_in_the_replay(self):
        quiz_id = self.sit(at(40), STANDARD, "standard", marks={"q9": {"not_transfer": True}})
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertIn(("q9", "correct", 1.0, None, True), before["results"])
        unmarked = store.row(store.load(self.other.home), STANDARD)
        self.assertEqual(unmarked.get("attempts"), 0, "the other device never took this quiz")

    def test_marks_from_the_first_grading_and_from_a_later_amendment_are_each_put_back_once(self):
        # q9 is left out at first grading and marked as no new setting later; q10 the other way
        # round; q2 is raised by a correction. Every mark comes back from where it was first made.
        quiz_id = self.sit(at(40), STANDARD, "standard", wrong=("q2",),
                           marks={"q9": {"set_aside": "repeat"}, "q10": {"not_transfer": True}})
        self.mine.amend(at(45), quiz_id, {"q9": {"basis": "not_transfer"}, "q10": {"basis": "repeat"},
                                           "q2": {"verdict": "correct", "basis": "key_error"}})
        before, reply = self.assertSameOutcome(quiz_id)
        self.assertEqual(before["amended"], {"q9": "not_transfer", "q10": "repeat", "q2": "key_error"})
        first = [event for event in self.replayed() if event["type"] == "quiz_record"][0]
        marks = dict((entry["id"], (entry.get("set_aside"), entry.get("not_transfer")))
                     for entry in first["payload"]["questions"])
        self.assertEqual(marks["q9"], ("repeat", None), "as first graded, before the amendment")
        self.assertEqual(marks["q10"], (None, True))
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz"])

    def test_a_record_whose_marks_cannot_be_given_again_is_named_and_not_replayed_without_them(self):
        # A record changed by hand: its log of what the tutor sent is gone, and the wrong
        # answer carries a mark only a right answer can have. (C165: the judgments of a
        # record without a log are no longer worked out, so it is not carried either way.)
        quiz_id = self.sit(at(40), STANDARD, "standard", wrong=("q2",), marks={"q1": {"set_aside": "repeat"}})
        record = store.load_quiz_record(self.mine.home, quiz_id)
        del record["log"]
        [result for result in record["results"] if result["id"] == "q2"][0]["set_aside"] = "repeat"
        self.assertNotCarriedAsChanged(quiz_id, record)

    def test_a_logged_first_result_that_cannot_be_given_again_is_named_the_same_way(self):
        # The same hand change made where a record with a log keeps its first results.
        quiz_id = self.sit(at(40), STANDARD, "standard", wrong=("q2",), marks={"q1": {"set_aside": "repeat"}})
        record = store.load_quiz_record(self.mine.home, quiz_id)
        record["log"][0]["results"]["q2"]["set_aside"] = "repeat"
        self.assertNotCarriedAsChanged(quiz_id, record)

    def assertNotCarriedAsChanged(self, quiz_id, record):
        """Save the hand-changed `record` on this device, set the sitting aside and replay it:
        the quiz is named as one whose grading could not be repeated, and is not added."""
        self.mine.stamp(store.save_quiz_record(self.mine.home, record), at(43))
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["not_carried"]), ["quiz"])
        self.assertIn("its grading could not be repeated exactly", reply["not_carried"][0]["text"])
        self.assertKeptOnly(reply, quiz_id)


class TwoCorrectionsTest(ReplayedResultCase):

    def test_a_test_out_passed_by_two_separate_corrections_passes_in_the_replay(self):
        # Six right; the key was wrong on q1 and on q2, found one after the other: eight of ten.
        quiz_id = self.sit(at(40), TESTOUT, "testout", wrong=("q1", "q2", "q3", "q4"))
        self.assertFalse(self.outcome(quiz_id)["passed"])
        self.mine.amend(at(45), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        self.mine.amend(at(46), quiz_id, {"q2": {"verdict": "correct", "basis": "key_error"}})
        device = self.outcome(quiz_id)
        self.assertTrue(device["passed"])
        self.assertEqual((device["score"]["correct"], device["score"]["total"]), (8, 10))
        before, reply = self.assertSameOutcome(quiz_id)
        self.assertEqual(before["amended"], {"q1": "key_error", "q2": "key_error"})
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz", "quiz"])
        self.assertEqual([event["type"] for event in self.replayed()],
                         ["quiz_new", "quiz_submit", "testout_failed", "quiz_amend", "quiz_amend"])
        self.assertGreater(store.row(store.load(self.mine.home), TESTOUT).get("attempts"), 0, "credited")

    def test_two_separate_corrections_to_a_quiz_are_both_replayed(self):
        quiz_id = self.sit(at(40), STANDARD, "standard", wrong=("q1", "q2"))
        self.mine.amend(at(45), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        self.mine.amend(at(46), quiz_id, {"q2": {"verdict": "correct", "basis": "equivalent_answer"}})
        before, _reply = self.assertSameOutcome(quiz_id)
        self.assertEqual(before["score"]["correct"], 10)

    def test_a_second_correction_made_after_the_devices_parted_is_added_to_the_first(self):
        # The quiz and its first correction are in both records; only the second correction is
        # in the sitting set aside, and its event still lists both questions.
        quiz = standard_quiz("SH")
        quiz_id = self.other.quiz(at(31), STANDARD, quiz, wrong=("q1", "q2"))
        self.other.amend(at(35), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.mine.amend(at(45), quiz_id, {"q2": {"verdict": "correct", "basis": "key_error"}})
        self.other.note(at(50), "Meanwhile, on the other device")
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        record = store.load_quiz_record(self.mine.home, quiz_id)
        self.assertEqual(sorted(record["amended"]), ["q1", "q2"])
        self.assertEqual(record["score"]["correct"], 10)
        self.assertHealthy()

    def test_a_correction_both_devices_made_is_already_there(self):
        quiz = standard_quiz("SH")
        quiz_id = self.other.quiz(at(31), STANDARD, quiz, wrong=("q1",))
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.mine.amend(at(45), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        self.other.amend(at(50), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(reply["already"], 1)
        self.assertEqual(self.replayed(), [])

    def test_a_question_the_other_device_corrected_another_way_is_named(self):
        quiz = standard_quiz("SH")
        quiz_id = self.other.quiz(at(31), STANDARD, quiz, wrong=("q1",))
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.mine.amend(at(45), quiz_id, {"q9": {"basis": "repeat"}})
        self.other.amend(at(50), quiz_id, {"q9": {"basis": "not_transfer"}})
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["carried"], [])
        self.assertEqual(self.kinds(reply["not_carried"]), ["quiz"])
        item = reply["not_carried"][0]
        self.assertEqual(item["code"], "E_ALREADY_AMENDED")
        self.assertIn("your other device had already corrected q9 of it in another way", item["text"])
        self.assertPlain(reply)
        self.assertEqual(store.load_quiz_record(self.mine.home, quiz_id)["amended"]["q9"]["basis"], "not_transfer")


# --- a setting the newer record held and has since changed -----------------------------------------

class SettingMovedOnTest(ReplayCase):

    def test_a_value_the_other_device_held_and_then_changed_is_not_taken_as_already_there(self):
        self.other.set(at(40), "daily_goal_minutes", 30)
        self.other.set(at(41), "daily_goal_minutes", 45)
        self.mine.set(at(50), "daily_goal_minutes", 30)        # the latest change of all
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["already"], 0)
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 30)
        self.assertEqual(len(reply["carried"]), 1)
        self.assertIn("changed on both devices", reply["carried"][0]["text"])
        self.assertIn("45 minutes", reply["carried"][0]["text"])
        self.assertHealthy()

    def test_an_earlier_change_to_a_value_the_other_device_moved_past_is_named_and_not_applied(self):
        self.mine.set(at(35), "daily_goal_minutes", 30)
        self.other.set(at(40), "daily_goal_minutes", 30)
        self.other.set(at(41), "daily_goal_minutes", 45)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["carried"], [])
        self.assertEqual(len(reply["not_carried"]), 1)
        self.assertIn("changed on both devices", reply["not_carried"][0]["text"])
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 45)

    def test_a_value_the_other_device_came_back_to_is_already_there(self):
        self.other.set(at(40), "daily_goal_minutes", 45)
        self.other.set(at(41), "daily_goal_minutes", 30)
        self.mine.set(at(50), "daily_goal_minutes", 30)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["already"], 1)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []))
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 30)

    def test_a_replay_planned_afresh_does_not_take_an_earlier_value_for_a_later_change(self):
        # This device set 30, then 45, then 30 again. The replay is stopped after two of the
        # three and its progress file is lost: the third is still to be replayed.
        self.mine.set(at(40), "daily_goal_minutes", 30)
        self.mine.set(at(41), "daily_goal_minutes", 45)
        self.mine.set(at(42), "daily_goal_minutes", 30)
        aside = self.set_aside()
        self.replay(aside, limit=2)
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 45)
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        reply = self.replay(aside)
        self.assertTrue(reply["done"])
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 30)
        self.assertEqual([event["payload"]["value"] for event in self.replayed()], [30, 45, 30])


# --- the common point ------------------------------------------------------------------------------

class CommonPointTest(ReplayCase):

    def test_an_identical_line_after_different_histories_is_not_the_common_point(self):
        # After parting, each device changes a setting its own way, then both write the same
        # note in the same second: that line is the same on both, byte for byte.
        self.mine.set(at(40), "daily_goal_minutes", 30)
        self.other.set(at(41), "daily_goal_minutes", 45)
        self.mine.note(at(50), "Same words, same second")
        self.other.note(at(50), "Same words, same second")
        self.assertEqual(history_lines(self.mine.home)[-1], history_lines(self.other.home)[-1])
        self.assertNotEqual(history_lines(self.mine.home)[-2], history_lines(self.other.home)[-2])
        found = replay.find_common_point(self.mine.home, self.other.home)
        self.assertEqual(found["seq"], self.point, "the last number before the histories differ")
        self.assertEqual(found["by"], "history")
        self.assertEqual(replay.common_point(self.other.home, self.mine.home), self.point)
        compared = syncjoin.compare(self.mine.home, self.other.home)
        self.assertNotEqual(compared["case"], "same-history")
        # Set aside from there, this device's setting is replayed and compared by time.
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 45)
        self.assertIn("changed on both devices", reply["not_carried"][0]["text"])
        self.assertEqual(reply["already"], 1, "the note both devices wrote")

    def test_histories_that_differ_from_their_first_line_have_no_common_point(self):
        lines = history_lines(self.mine.home)
        first = store.history_paths(self.mine.home)[0]
        with open(first, "rb") as handle:
            data = handle.read()
        with open(first, "wb") as handle:
            handle.write(data.replace(lines[0], lines[0].replace(b'"Ada"', b'"Bea"'), 1))
        self.assertNotEqual(history_lines(self.mine.home)[0], lines[0])
        self.assertIsNone(replay.common_point(self.mine.home, self.other.home))

    def test_a_chain_entry_of_the_head_after_a_difference_is_not_the_common_point(self):
        self.mine.set(at(40), "daily_goal_minutes", 30)
        self.other.set(at(41), "daily_goal_minutes", 45)
        self.mine.note(at(50), "Same words, same second")
        self.other.note(at(50), "Same words, same second")
        seq = self.other.last_seq()
        head = {"seq": seq, "tip": syncids.tip_hash(history_lines(self.other.home)[-1]), "chain": []}
        self.assertEqual(replay.find_common_point(self.mine.home, None, head=head)["seq"], seq,
                         "with the head alone there is nothing earlier to compare")
        self.assertEqual(replay.common_point(self.mine.home, self.other.home, head=head), self.point)


# --- sync unlink keeps a set-aside sitting it cannot write as a sitting file -------------------------

def snapshot(folder):
    """{path: SHA-256} of every file under a folder, and every folder's own path (None)."""
    out = {}
    for base, folders, names in os.walk(folder):
        for name in folders:
            out[os.path.relpath(os.path.join(base, name), folder)] = None
        for name in names:
            with open(os.path.join(base, name), "rb") as handle:
                out[os.path.relpath(os.path.join(base, name), folder)] = hashlib.sha256(handle.read()).hexdigest()
    return out


class UnlinkKeepsSetAsideWorkTest(unittest.TestCase):
    """A linked folder that took the newer record, with this device's own sitting (one note)
    still set aside in .etta-sync/aside/, waiting to be replayed."""

    NOTE = b"Keep this note"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-audit-sync-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        device = os.path.join(self.tmp, "device", "Etta")
        self.home = os.path.join(self.tmp, "linked", "Etta")
        state = store.init_home(device, {}, {"name": "Ada"}, self.at(0))
        shutil.copytree(device, self.home)
        syncstate.write_link(self.home, syncstate.make_link(
            "example", {"created_at": state["created_at"], "name": "Ada"}, "computer", now=self.at(0)))
        lessons.add_note(device, state, self.NOTE.decode("ascii"), self.at(1))
        self.aside = syncstate.new_aside_dir(self.home, now=self.at(2))
        replayaside.set_aside(device, 0, self.aside, self.home, now=self.at(2))
        self.kept = "exports/etta-sitting-kept-%s" % os.path.basename(self.aside)

    @staticmethod
    def at(minutes):
        return at(minutes)

    def damage(self):
        """Damage the set-aside copy of the old state.json, so the sitting can be neither replayed
        nor written as a sitting file; its events are untouched."""
        with open(os.path.join(self.aside, replayaside.STATE_COPY), "wb") as handle:
            handle.write(b"{")

    def holds_the_note(self, rel):
        with open(os.path.join(self.home, *rel.split("/")), "rb") as handle:
            return self.NOTE in handle.read()

    def test_a_sitting_that_cannot_be_written_as_a_sitting_file_is_moved_to_exports_whole(self):
        self.damage()
        before = snapshot(self.aside)
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=self.at(4))
        self.assertTrue(out["unlinked"])
        self.assertFalse(os.path.exists(os.path.join(self.home, syncids.SYNC_DIR)))
        self.assertEqual(out["kept_aside"], [self.kept])
        self.assertEqual(out["files"], [])
        self.assertEqual(snapshot(os.path.join(self.home, *self.kept.split("/"))), before, "moved as it was")
        self.assertTrue(self.holds_the_note(self.kept + "/" + replayaside.EVENTS_FILE))
        # The learner is told what was kept and where, and nothing promises it can be added back.
        self.assertIn("work this device had set aside", out["say"])
        self.assertIn(self.kept, out["say"])
        self.assertIn("not lost", out["say"])
        # The save's refusal is passed on, without saying the sitting is where it was.
        error = out["save_error"]
        self.assertEqual(error["code"], "E_BAD_FILE")
        self.assertNotIn("left as it is", error["fix"])
        self.assertIn(self.kept, error["fix"])

    def test_the_advice_follows_the_sitting_whatever_the_refusal_s_words_are(self):
        # C370: which sitting a refusal is about was found by searching its sentence for the
        # folder's path, so rewording the sentence would have sent the learner to the old place.
        self.damage()
        with self.assertRaises(EttaError) as caught:
            replayaside.read_aside(self.aside)
        self.assertEqual(os.path.abspath(caught.exception.aside), os.path.abspath(self.aside))
        real = replayaside._bad_aside

        def reworded(aside_dir, what):
            error = real(aside_dir, what)
            error.message = "A sitting set aside on this device cannot be used: %s." % what
            return error

        with mock.patch.object(replayaside, "_bad_aside", reworded):
            out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=self.at(4))
        error = out["save_error"]
        self.assertNotIn(self.aside, error["message"])
        self.assertNotIn("left as it is", error["fix"])
        self.assertIn(self.kept, error["fix"])

    def test_an_unlink_that_can_neither_write_nor_move_the_sitting_is_refused_with_nothing_removed(self):
        self.damage()
        with open(os.path.join(self.home, "exports"), "w") as handle:
            handle.write("in the way")                    # exports/ cannot be made: a file has its name
        before = snapshot(self.home)
        for attempt in (1, 2):
            with self.assertRaises(EttaError) as caught:
                synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=self.at(3 + attempt))
            self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
            self.assertIn("was not unlinked", caught.exception.message)
            self.assertIn("run sync unlink again", caught.exception.fix)
            self.assertEqual(snapshot(self.home), before, "a refused unlink leaves every file as it was")
        # Once exports/ can be made, the same command unlinks and keeps the work.
        os.remove(os.path.join(self.home, "exports"))
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=self.at(9))
        self.assertTrue(out["unlinked"])
        self.assertEqual(out["kept_aside"], [self.kept])
        self.assertTrue(self.holds_the_note(self.kept + "/" + replayaside.EVENTS_FILE))

    def test_a_whole_sitting_whose_file_cannot_be_written_stops_the_unlink_too(self):
        with open(os.path.join(self.home, "exports"), "w") as handle:
            handle.write("in the way")
        before = snapshot(self.home)
        with self.assertRaises(EttaError) as caught:
            synccmds._unlink_now(self.home, synccmds.KEEP_FOLDER, self.at(4))
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertEqual(snapshot(self.home), before)
        self.assertIsNotNone(syncstate.read_link(self.home), "still linked")

    def test_when_one_sitting_is_written_and_the_next_cannot_be_kept_the_file_written_is_taken_back(self):
        second = syncstate.new_aside_dir(self.home, now=self.at(3))
        shutil.copytree(self.aside, second)
        with open(os.path.join(second, replayaside.STATE_COPY), "wb") as handle:
            handle.write(b"{")
        before = snapshot(self.home)
        real = os.replace

        def refuse_folders(source, target):
            if os.path.isdir(source):
                raise OSError(13, "Permission denied")
            return real(source, target)

        with mock.patch.object(os, "replace", refuse_folders):
            with self.assertRaises(EttaError) as caught:
                synccmds._unlink_now(self.home, synccmds.KEEP_FOLDER, self.at(4))
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertEqual(snapshot(self.home), before, "the sitting file written for the first is gone again")

    def test_a_sitting_written_as_a_sitting_file_is_named_in_what_is_said(self):
        out = synccmds._unlink_now(self.home, synccmds.KEEP_FOLDER, self.at(4))
        self.assertEqual(out["kept_aside"], [])
        self.assertEqual(len(out["files"]), 1)
        self.assertTrue(out["files"][0].startswith("exports/etta-sitting-"))
        self.assertIn("The work this device had set aside is in %s" % out["files"][0], out["say"])
        self.assertFalse(os.path.exists(os.path.join(self.home, syncids.SYNC_DIR)))

    def test_a_kept_folder_never_replaces_an_earlier_one_of_the_same_name(self):
        self.damage()
        os.makedirs(os.path.join(self.home, *self.kept.split("/")))
        out = synccmds._unlink_now(self.home, synccmds.KEEP_SHARED, self.at(4))
        self.assertEqual(out["kept_aside"], [self.kept + "-2"])
        self.assertTrue(self.holds_the_note(self.kept + "-2/" + replayaside.EVENTS_FILE))
        self.assertNotIn("holds everything up to now", out["say"], "the shared record lacks the work kept")


# --- a closing save planned again still closes the sitting --------------------------------------------

class ClosingSavePlannedAgainTest(unittest.TestCase):
    """Ada's computer folder, linked to a record in the page and saved once. The learner writes a
    note and ends the sitting (`sync next --closing`); eight minutes later a chat starts on
    another device."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-audit-closing-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FakeStore()
        self.addCleanup(self.fake.close)
        self.start = self.fake.now()
        self.home = D.new_learner(os.path.join(self.tmp, "Etta"), "Ada", self.start)
        D.link_new(self.home, self.fake.slug, "computer", self.start)
        self.link = syncstate.read_link(self.home)
        self.computer = D.Tutor(self.fake, self.fake.default, home=self.home, now=self.at(1))
        self.assertEqual(self.computer.next()["step"], "ready")

    def at(self, minutes):
        return self.start + timedelta(minutes=minutes)

    def close_sitting(self, note="From the computer."):
        if note:
            D.note(self.home, note, self.at(11))
        self.computer.now = self.at(12)
        self.assertEqual(self.computer.closing()["step"], "ready")

    def my_entry(self):
        found = self.fake.document(syncids.head_path(self.link["rec"]))
        head = syncpack.read_head(found["data"], rec=self.link["rec"])
        return [entry for entry in head["open"] if entry["device"] == self.link["device"]][0]

    def assertClosedAndNotAsked(self):
        self.assertEqual(self.my_entry()["closed"], 1, "the head says this device's sitting is closed")
        other = D.Tutor(self.fake, self.fake.surface("tablet"), kind="chat", now=self.at(20), choose="Ada")
        self.assertEqual(other.start(slug=self.fake.slug, root=os.path.join(self.tmp, "tablet"))["step"], "ready")
        self.assertNotIn(sync.PRESENCE_QUESTION, other.said)

    def test_a_closing_save_with_nothing_refused_closes_the_sitting(self):
        self.close_sitting()
        self.assertClosedAndNotAsked()

    def test_a_closing_save_refused_for_too_many_documents_and_planned_again_still_closes(self):
        self.fake.default.refuse("too_many_documents", on="write", times=1)
        self.close_sitting()
        self.assertClosedAndNotAsked()

    def test_a_closing_save_refused_for_its_size_and_planned_again_still_closes(self):
        self.fake.default.refuse("too_large", on="write", times=1)
        self.close_sitting()
        self.assertClosedAndNotAsked()

    def test_a_closing_save_refused_without_a_known_reason_and_planned_again_still_closes(self):
        self.fake.default.refuse("unknown", on="write", times=1)
        self.close_sitting()
        self.assertClosedAndNotAsked()

    def test_a_closing_save_with_nothing_to_save_that_is_refused_once_still_closes(self):
        self.fake.default.refuse("unknown", on="write", times=1)
        self.close_sitting(note=None)
        self.assertClosedAndNotAsked()

    def test_a_closing_save_made_after_another_device_saved_first_still_closes(self):
        phone = D.Tutor(self.fake, self.fake.surface("phone"), kind="chat", now=self.at(5), choose="Ada")
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "phone"))
        D.note(phone.home, "From the phone.", self.at(9))
        phone.now = self.at(9)
        phone.save_recorded()
        phone.now = self.at(10)
        self.assertEqual(phone.closing()["step"], "ready")
        self.close_sitting()
        self.assertClosedAndNotAsked()
        notes = [event["payload"].get("text") for event in D.events(self.home) if event["type"] == "note"]
        self.assertEqual(sorted(notes), ["From the computer.", "From the phone."])

    def test_another_device_saving_first_closes_this_sitting_even_with_nothing_of_its_own_to_save(self):
        phone = D.Tutor(self.fake, self.fake.surface("phone"), kind="chat", now=self.at(5), choose="Ada")
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "phone"))
        D.note(phone.home, "From the phone.", self.at(9))
        phone.now = self.at(9)
        phone.save_recorded()
        phone.now = self.at(10)
        self.assertEqual(phone.closing()["step"], "ready")
        self.close_sitting(note=None)
        self.assertClosedAndNotAsked()

    def test_a_save_that_is_not_a_closing_one_stays_open_when_planned_again(self):
        self.fake.default.refuse("too_many_documents", on="write", times=1)
        D.note(self.home, "Still studying.", self.at(11))
        self.computer.now = self.at(12)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertEqual(self.my_entry()["closed"], 0)

    def test_planning_again_keeps_what_the_refused_save_was_planned_with(self):
        # syncsave on its own: a save refused for its size is planned again as it was planned.
        D.note(self.home, "A note.", self.at(11))
        first = syncsave.plan(self.home, now=self.at(12), closed=True, force=True)
        self.assertEqual(first["action"], syncsave.WRITE)
        again = syncsave.refused(self.home, "too_many_documents: at most 1 document a call", now=self.at(12),
                                 closed=True, force=True)
        self.assertEqual(again["action"], syncsave.WRITE)
        head = syncsave._own_head(self.home, syncstate.read_plan(self.home))
        mine = [entry for entry in head["open"] if entry["device"] == self.link["device"]][0]
        self.assertEqual(mine["closed"], 1)


if __name__ == "__main__":
    unittest.main()
