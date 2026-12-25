"""The quiz correction log (docs/design/QUIZ-CORRECTIONS.md, section 6) and four faults fixed
with it.

A quiz record now keeps what the tutor sent, in order, under "log": the judgments of
`quiz record`, then the changes of each correction and each relabel. ettalib/quizlog.py is the
only code that writes it and reads it, and a replay on another device sends those same
commands again. What is checked here:

A record without its log (C165)
- the engine once worked the commands out for a record written before the log existed, and
  these tests held it to a folder that engine had written (fixtures/quiz_before_log.json).
  Version 1.15 reads no record of an earlier data format, so those rules, the stored folder
  and the tests that compared against it are gone. Every record now has its log. One whose
  log is missing or is not a log (changed by hand, or damaged) is never given one: a
  correction or a relabel of it is refused before anything is saved, the replay of its
  sitting names the quiz as not carried, and nothing is worked out from what it holds
  (ARecordWithoutItsLog, ARecordChangedByHand);
- no reply shows the log.

What the log holds
- after quiz record, a correction and a relabel; that entries are only ever added; that a
  refused change adds none; and that an entry taken off by hand is not filled in again.

A replay between two devices
- a correction and a relabel are sent again as the tutor sent them, so the second device ends
  with the same record and report, the first label included, and the relabel's own event;
- a relabel of a quiz from before the sitting is added to that quiz;
- an override keeps the basis the tutor gave, and a corrected question its first note.

The four faults
- two corrections of one quiz, two relabels, or two reviews of one project, made on two
  devices in the same second, are two actions, and both are kept;
- a correction added only in part says so in the words for the learner, naming the question;
- an interrupted correction is found by its quiz and its place in the log, so a changed time
  zone or a folder with part of the history does not log it twice, and the command sent again
  with another score is refused, not taken for the saved one;
- a placement stands while at least one passed test-out that granted it still stands: two
  overlapping test-outs corrected to fails, in either order, leave nothing placed, and a
  correction of one of them leaves alone what the other still vouches for.

Three defects an independent review of the log found, each made to happen here
- an interrupted change that was finished is not counted as waiting for its files: the next
  change to the quiz is accepted, and `doctor` is healthy (C165: the review's case was a
  change that an engine without the log finished, which no engine can do to a folder of the
  present data format; the tests now finish the change with this engine);
- a correction carried in part is named once: when the same sitting is replayed again (from
  its sitting file, or after its progress file was lost) nothing is said to be not carried;
- a replayed correction or relabel whose record file could not be written is not counted as
  done: the next call finishes the file, says what was added, and carries the sitting's next
  change to the same quiz; and a change that must wait for another one's file is named in
  words for the learner, without a quiz id or a time.

A sitting graded by an earlier checker (C412, C431)
- an answer the key credited then, with nothing sent for it, that the checker now leaves to
  the tutor: the sitting is carried with the score it had, and the device that sat it stays
  in good order (ASittingAnEarlierCheckerGraded).

Standard library only.
"""

import contextlib
import copy
import json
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

import etta  # noqa: E402
from ettalib import constants as C  # noqa: E402
from ettalib import grading, projects, quizflow, quizlog, replay, store, syncids  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_audit_quiz_b import unwritable  # noqa: E402
from test_quizflow_support import CUR, answers_for, choice_quiz, fib, mc, standard_quiz, with_set  # noqa: E402
from test_sync_replay import PID, RESULT, Device, ReplayCase, at, iso, read_events  # noqa: E402

# Left out when two folders are compared file by file: the safety copies and the sync folder.
LEFT_OUT = ("state.json.bak", "backups/", ".etta-sync/")
# The two fields of a change event that name its log entry and keep its changes.
EVENT_FIELDS = ("log_n", "changes")
CHANGE_TYPES = ("quiz_amend", "quiz_relabel")
# The fields of a first result that the log's first entry keeps.
RESULT_FIELDS = ("verdict", "score", "pattern", "note", "feedback", "overridden", "set_aside", "not_transfer")

STANDARD = "alg_008"       # open (alg_006 and alg_007 are completed), not yet quizzed
STANDARD_WORDS = "quiz on Multi-Step Equations"
WRONG = ("q3", "q7", "q10")
JUDGMENTS = {"judgments": {"q8": {"score": 0.9, "feedback": "Clear reasoning."},
                           "q7": {"error_pattern": "sign_slip", "note": "dropped the minus sign"},
                           "q10": {"error_pattern": "misapplies_in_context", "note": "used the wrong unit"}},
             "felt": "ok"}
AMEND = {"q10": {"verdict": "correct", "basis": "key_error", "feedback": "The key was wrong."}}
RELABEL = {"q7": {"basis": "relabel", "error_pattern": "order_of_operations",
                  "note": "subtracted before multiplying", "reason": "the work shows the order, not the sign"}}
KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
REPEAT = {"basis": "repeat"}


# --- helpers ---------------------------------------------------------------------------------

def folder(home):
    """{path: text} of every file of a learner's folder, without what LEFT_OUT names."""
    out = {}
    for root, _dirs, names in os.walk(home):
        for name in names:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, home).replace(os.sep, "/")
            if not rel.startswith(LEFT_OUT):
                with open(path, encoding="utf-8", newline="") as handle:
                    out[rel] = handle.read()
    return out


def apart_from_the_sources(files):
    """{path: content} of a learner's folder, for comparing a folder written now with the
    stored one, which the earlier engine wrote.

    C301: every kept mistake now names the quiz answers it counts ("source" and "also"),
    on the concept's row and so in the state, in the history's patches and in a quiz
    record's copies of the row. The earlier engine wrote neither field. So the JSON files
    are compared as what they hold, with those two fields taken off every kept mistake, and
    without the state's checksum, which covers them; every other file is compared as text."""
    def plain(value):
        if isinstance(value, dict):
            return {key: ([{name: field for name, field in mistake.items() if name not in ("source", "also")}
                           for mistake in item] if key == "mistakes" else plain(item))
                    for key, item in value.items() if key != "checksum"}
        if isinstance(value, list):
            return [plain(item) for item in value]
        return value

    out = {}
    for rel, text in files.items():
        if rel.endswith(".jsonl"):
            out[rel] = [plain(json.loads(line)) for line in text.splitlines()]
        elif rel.endswith(".json"):
            out[rel] = plain(json.loads(text))
        else:
            out[rel] = text
    return out


def sit(device, when, cid, quiz, wrong, judgments, kind="standard"):
    """A whole quiz on a device (new, submit and record, a minute apart) with the judgments
    as the tutor would send them. Returns the quiz id."""
    new = device.command(when, lambda state: quizflow.new(device.home, state, CUR, cid, kind,
                                                          copy.deepcopy(quiz), when))
    later = when + timedelta(minutes=1)
    device.command(later, lambda state: quizflow.submit(device.home, state, CUR, answers_for(quiz, wrong), later))
    last = when + timedelta(minutes=2)
    device.command(last, lambda state: quizflow.record(device.home, state, CUR, copy.deepcopy(judgments),
                                                       None, last))
    return new["quiz_id"]


def record_of(device, quiz_id):
    return store.load_quiz_record(device.home, quiz_id)


def report_of(device, quiz_id):
    with open(device.path(store.quiz_record_path(quiz_id)[:-len(".json")] + ".md"), encoding="utf-8") as handle:
        return handle.read()


def events_of(device, *types):
    """The device's history events of these types, oldest first."""
    return [event for event in device.events() if event["type"] in types]


def rewrite_record(device, quiz_id, change):
    """Change a stored quiz record by hand: `change` is given the record."""
    record = record_of(device, quiz_id)
    change(record)
    store.save_quiz_record(device.home, record)


def rewrite_events(device, change):
    """Change the stored history by hand: `change` is given each event, and the lines are
    written again in the form the store writes them."""
    for path in store.history_paths(device.home):
        with open(path, encoding="utf-8") as handle:
            events = [json.loads(line) for line in handle if line.strip()]
        for event in events:
            change(event)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            for event in events:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")


def without_event_fields(event):
    """Take the two log fields off a change event's payload. Returns the names taken."""
    return sorted(name for name in EVENT_FIELDS if event["payload"].pop(name, None) is not None)


def without_its_log(device, quiz_id, events_too=False):
    """Take the log off a quiz record by hand, as no command does; with `events_too`, also
    the two fields off the folder's change events."""
    rewrite_record(device, quiz_id, lambda record: record.pop("log"))
    if events_too:
        rewrite_events(device, without_event_fields)


def interrupt(case, device, when, quiz_id, changes):
    """Send a change on `device` whose event is saved while the quiz record cannot be
    written, as OneDevice.interrupted does for its own device."""
    with unwritable(quiz_id + ".json"):
        with case.assertRaises(EttaError) as caught:
            device.amend(when, quiz_id, copy.deepcopy(changes))
    case.assertEqual(caught.exception.code, "E_WRITE_FAILED", caught.exception.message)


@contextlib.contextmanager
def the_first_change_cannot_write_its_record():
    """Inside the block, the first `quiz amend` that runs saves its event and then cannot
    write the quiz's record file (as on a full disk). Every other write works, the writes
    of `quiz record` to the same file included, which is why `unwritable` does not serve."""
    real_write, real_amend = store._write_file, quizflow.amend
    seen = {"inside": 0, "failed": False}

    def write(path, data):
        name = str(path).replace(os.sep, "/")
        if seen["inside"] and not seen["failed"] and "/quizzes/" in name and name.endswith(".json"):
            seen["failed"] = True
            raise OSError("simulated: the file cannot be written")
        return real_write(path, data)

    def amend(*args, **kwargs):
        seen["inside"] += 1
        try:
            return real_amend(*args, **kwargs)
        finally:
            seen["inside"] -= 1

    with mock.patch.object(store, "_write_file", write), mock.patch.object(quizflow, "amend", amend):
        yield


class OneDevice(unittest.TestCase):
    """One learner's folder, with onboarding finished and alg_001 to alg_007 as ReplayCase
    leaves them (completed), driven one command at a time."""

    due = None      # the concepts completed besides alg_001 and alg_002; None for ReplayCase's own

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-corrections-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-21T18:00:00Z"
        self.addCleanup(self._restore_now, previous)
        self.device = self.new_device("mine")

    def new_device(self, name):
        device = Device(os.path.join(self.tmp, name, "Etta"))
        device.init(at(0))
        if self.due is None:
            device.ready(at(1))
        else:
            device.ready(at(1), due=self.due)
        return device

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def refused(self, code, when, quiz_id, changes, device=None):
        """Send a change that the engine must refuse with `code`. Returns the error."""
        with self.assertRaises(EttaError) as caught:
            (device or self.device).amend(when, quiz_id, copy.deepcopy(changes))
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception

    def interrupted(self, when, quiz_id, changes):
        """Send a change whose event is saved while the quiz record cannot be written."""
        with unwritable(quiz_id + ".json"):
            self.refused("E_WRITE_FAILED", when, quiz_id, changes)

    def doctor(self, device=None):
        code, out = etta.run(["--home", (device or self.device).home, "--now", iso(at(600)), "doctor"])
        self.assertEqual(code, 0, out)
        return out

    def assertHealthy(self, device=None):
        """doctor is healthy and rebuild finds the history and the snapshot identical."""
        out = self.doctor(device)
        self.assertTrue(out["healthy"], out.get("home"))
        code, out = etta.run(["--home", (device or self.device).home, "--now", iso(at(600)), "rebuild"])
        self.assertEqual(code, 0, out)
        self.assertTrue(out["identical"], out)


# --- a record without its log ------------------------------------------------------------------

NO_LOG = "does not hold the log of what was sent"


class ARecordWithoutItsLog(OneDevice):
    """C165. Every record this engine writes holds its log. These tests take the log off by
    hand (or put something that is no log in its place) and show that nothing is worked out
    for such a record: it is not corrected, not relabeled, not replayed, and not given a log.
    (They stand where the tests of a folder stored by an engine without the log stood; that
    folder, and the rules that read it, are gone.)"""

    def setUp(self):
        OneDevice.setUp(self)
        self.quiz_id = sit(self.device, at(40), STANDARD, standard_quiz("NOLOG"), WRONG, JUDGMENTS)

    def assertRefusedWhole(self, changes, when=at(50)):
        """The change is refused, and no file of the folder differs afterward."""
        before = folder(self.device.home)
        error = self.refused("E_AMEND_TOO_LATE", when, self.quiz_id, changes)
        self.assertIn(NO_LOG, error.message)
        self.assertIn(self.quiz_id, error.message)
        self.assertIn("Explain the correction to the learner instead", error.fix)
        self.assertIn("Nothing was changed.", error.fix)
        self.assertEqual(folder(self.device.home), before)

    def test_every_record_written_now_has_its_log(self):
        record = record_of(self.device, self.quiz_id)
        self.assertTrue(quizlog.has_log(record))
        self.assertEqual([entry["command"] for entry in quizlog.entries(record)], ["record"])
        self.assertEqual(quizlog.entries(record), record["log"])
        self.assertIsNot(quizlog.entries(record), record["log"], "copies, for reading")

    def test_a_correction_of_it_is_refused_and_nothing_is_written(self):
        without_its_log(self.device, self.quiz_id)
        self.assertRefusedWhole(AMEND)
        self.assertEqual(events_of(self.device, *CHANGE_TYPES), [])
        self.assertNotIn("log", record_of(self.device, self.quiz_id), "and it is not given a log")
        self.assertHealthy()

    def test_a_relabel_of_it_is_refused_as_well(self):
        without_its_log(self.device, self.quiz_id)
        self.assertRefusedWhole(RELABEL)
        self.assertEqual(record_of(self.device, self.quiz_id)["results"][6]["pattern"], "sign_slip")
        self.assertHealthy()

    def test_what_is_no_log_counts_as_none(self):
        # A log is a list of entries that starts with the recording.
        first = record_of(self.device, self.quiz_id)["log"]
        for stands_in in ([], "gone", {"n": 1}, [first[0], "an entry that is no object"],
                          [{"n": 1, "command": "amend", "at": iso(at(50)), "changes": AMEND}]):
            rewrite_record(self.device, self.quiz_id, lambda record: record.update(log=stands_in))
            record = record_of(self.device, self.quiz_id)
            self.assertFalse(quizlog.has_log(record), stands_in)
            self.assertEqual(quizlog.entries(record), [])
            self.assertIsNone(quizlog.first_judgments(record))
            self.assertIsNone(quizlog.override_basis(record, "q8"))
            self.assertRefusedWhole(AMEND)

    def test_its_commands_are_not_worked_out_from_what_it_holds(self):
        # The record holds a correction and a relabel in its views; without the log they
        # say what was decided, and not what was sent.
        self.device.amend(at(50), self.quiz_id, copy.deepcopy(AMEND))
        self.device.amend(at(55), self.quiz_id, copy.deepcopy(RELABEL))
        without_its_log(self.device, self.quiz_id)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual((sorted(record["amended"]), sorted(record["relabeled"])), (["q10"], ["q7"]))
        self.assertEqual(quizlog.entries(record), [], "no entry is made from the views")
        self.assertIsNone(quizlog.first_judgments(record), "and no judgment from the results")
        self.assertEqual(quizlog.held_changes(record, AMEND), {},
                         "a change is held when an entry of the log holds it")
        self.assertIsNone(quizlog.owed(self.device.home, record),
                          "with no log to compare an event with, the file is not counted as behind")
        self.assertEqual(quizflow.records_behind(self.device.home), [])
        self.assertRefusedWhole({"q3": dict(KEY_ERROR)}, when=at(60))

    def test_it_can_still_be_read_back(self):
        # Reading is not refused: the review of the quiz needs nothing of the log.
        with_log = quizflow.review(self.device.home, self.quiz_id)
        without_its_log(self.device, self.quiz_id)
        self.assertEqual(quizflow.review(self.device.home, self.quiz_id), with_log)

    def test_the_stored_folder_of_an_engine_without_the_log_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(_paths.FIXTURES_DIR, "quiz_before_log.json")))
        for name in ("patterns_in", "_earlier_format_entries", "_amend_changes", "_relabel_changes",
                     "_first_result", "_judgment_repeating", "_judgment_for", "_first_marks",
                     "_labels_as_changes", "_owed_by_questions", "_owed_by_entry"):
            self.assertFalse(hasattr(quizlog, name), name)
        self.assertFalse(hasattr(quizflow, "_catch_up_relabels"))


# --- a wrong key, credited at first grading by either route -------------------------------------

class AWrongKeyCreditedAtFirstGrading(OneDevice):
    """C420: a key said 1 + 2 = 2. Crediting "3", which the key marked wrong, takes an
    override with basis key_error, and the report left the key's explanation out. Crediting
    "three", which the checker could not read, takes the tutor's verdict with the same
    basis, and the report printed "1 + 2 = 2" under "Correct", beside the tutor's feedback
    that says 3: nothing marked that result as an override, and the basis was read for an
    override alone."""

    EXPLANATION = "WRONG-KEY-EXPLANATION: 1 + 2 = 2."
    FEEDBACK = "1 plus 2 equals 3. The key was wrong."
    KEY_LINE = ("**Answer key:** the key for this question was wrong or unclear, so its explanation is left "
                "out; your answer was counted as right.")

    def sat(self, answer, judgment, then=None):
        """A quiz whose q6 asks 1 + 2 with the key "2", answered `answer` and judged with
        `judgment`; `then` is a correction sent afterward. Returns (its id, q6's part of the
        report)."""
        self.device = self.new_device("fresh-%d" % len(os.listdir(self.tmp)))
        quiz = standard_quiz("KEY")
        quiz[5] = dict(quiz[5], prompt="What is 1 + 2?", blanks=["2"], explanation=self.EXPLANATION)
        device, when = self.device, at(40)
        new = device.command(when, lambda state: quizflow.new(device.home, state, CUR, STANDARD, "standard",
                                                              copy.deepcopy(quiz), when))
        answers = answers_for(quiz)
        answers["answers"]["q6"] = answer
        device.command(at(41), lambda state: quizflow.submit(device.home, state, CUR, answers, at(41)))
        judgments = {"q8": {"score": 1.0}}
        if judgment is not None:
            judgments["q6"] = judgment
        device.command(at(42), lambda state: quizflow.record(device.home, state, CUR, judgments, None, at(42)))
        if then:
            device.amend(at(50), new["quiz_id"], then)
        report = report_of(device, new["quiz_id"])
        return new["quiz_id"], report.split("## Question 6 - ")[1].split("## Question")[0]

    def assertExplanationLeftOut(self, section):
        self.assertTrue(section.startswith("Correct"), section)
        self.assertNotIn(self.EXPLANATION, section)
        self.assertNotIn("**Explanation:**", section)
        self.assertIn(self.KEY_LINE + "\n\n**Feedback:** " + self.FEEDBACK, section)

    def test_the_explanation_is_left_out_by_an_override_and_by_a_verdict_alike(self):
        for answer, words in (("3", "override"),          # the key marked it wrong: an override
                              ("three", "verdict"),       # the checker could not read it: a verdict
                              ("three", "override")):     # ... which may be written as an override too
            with self.subTest(answer=answer, words=words):
                quiz_id, section = self.sat(answer, {words: "correct", "basis": "key_error",
                                                     "feedback": self.FEEDBACK})
                self.assertExplanationLeftOut(section)
                record = record_of(self.device, quiz_id)
                self.assertEqual(quizlog.override_basis(record, "q6"), "key_error")
                self.assertEqual(record["results"][5]["overridden"], answer == "3",
                                 "what an override is has not changed")
                self.assertEqual(record["score"]["correct"], 10)
                self.assertHealthy()

    def test_an_answer_in_another_form_keeps_the_explanation_by_either_route(self):
        for answer, words in (("3", "override"), ("three", "verdict"), ("three", "override")):
            with self.subTest(answer=answer, words=words):
                quiz_id, section = self.sat(answer, {words: "correct", "basis": "equivalent_answer"})
                self.assertTrue(section.startswith("Correct"), section)
                self.assertIn("**Explanation:** " + self.EXPLANATION, section)
                self.assertNotIn("**Answer key:**", section)
                self.assertEqual(quizlog.override_basis(record_of(self.device, quiz_id), "q6"),
                                 "equivalent_answer")

    def test_a_verdict_with_no_basis_keeps_the_explanation(self):
        # The tutor said the answer is right and did not say the key is wrong.
        quiz_id, section = self.sat("three", {"verdict": "correct"})
        self.assertIn("**Explanation:** " + self.EXPLANATION, section)
        self.assertIsNone(quizlog.override_basis(record_of(self.device, quiz_id), "q6"))

    def test_an_answer_judged_wrong_keeps_the_explanation_and_the_key(self):
        for answer, judgment in (("three", {"verdict": "incorrect", "basis": "key_error"}),
                                 ("3", None)):
            with self.subTest(answer=answer):
                quiz_id, section = self.sat(answer, judgment)
                self.assertTrue(section.startswith("Incorrect"), section)
                self.assertIn("**Correct answer:** 2", section)
                self.assertIn("**Explanation:** " + self.EXPLANATION, section)
                self.assertIsNone(quizlog.override_basis(record_of(self.device, quiz_id), "q6"))

    def test_it_stays_left_out_when_the_report_is_written_again(self):
        # A later correction to another question writes the whole report again, from the record.
        quiz_id, section = self.sat("three", {"verdict": "correct", "basis": "key_error",
                                              "feedback": self.FEEDBACK}, then={"q8": REPEAT})
        self.assertExplanationLeftOut(section)
        self.assertIn("## Question 8 - Correct (left out", report_of(self.device, quiz_id))

    def test_a_record_without_its_log_cannot_tell_and_keeps_the_explanation(self):
        quiz_id, section = self.sat("three", {"verdict": "correct", "basis": "key_error",
                                              "feedback": self.FEEDBACK})
        self.assertExplanationLeftOut(section)
        without_its_log(self.device, quiz_id)
        record = record_of(self.device, quiz_id)
        self.assertIsNone(quizlog.override_basis(record, "q6"))
        self.assertIn("**Explanation:** " + self.EXPLANATION, quizflow._report(record))


# --- what the log holds ------------------------------------------------------------------------

class WhatTheLogHolds(OneDevice):

    def sat(self, judgments=None, wrong=WRONG):
        return sit(self.device, at(40), STANDARD, standard_quiz("LOG"), wrong, judgments or JUDGMENTS)

    def test_quiz_record_keeps_the_judgments_as_sent_with_the_first_results(self):
        # The tutor may write a question id as "Q8" or "7": the log is keyed as the record is.
        sent = {"judgments": {"Q8": JUDGMENTS["judgments"]["q8"], "7": JUDGMENTS["judgments"]["q7"],
                              "q10": JUDGMENTS["judgments"]["q10"]}, "felt": "hard"}
        record = record_of(self.device, self.sat(sent))
        self.assertEqual(len(record["log"]), 1)
        entry = record["log"][0]
        self.assertEqual(sorted(entry), ["at", "command", "felt", "judgments", "n", "results"])
        self.assertEqual((entry["n"], entry["command"], entry["at"], entry["felt"]),
                         (1, "record", record["recorded_at"], "hard"))
        self.assertEqual(entry["judgments"], JUDGMENTS["judgments"])
        self.assertEqual(sorted(entry["results"]), sorted(question["id"] for question in record["questions"]))
        for result in record["results"]:
            self.assertEqual(entry["results"][result["id"]],
                             dict((name, result[name]) for name in RESULT_FIELDS if name in result))
        self.assertEqual(entry["results"]["q7"], {"verdict": "incorrect", "score": 0.0, "pattern": "sign_slip",
                                                  "note": "dropped the minus sign", "feedback": None,
                                                  "overridden": False})

    def test_a_mark_that_lowers_a_right_answer_is_in_its_first_result(self):
        judgments = {"judgments": {"q8": {"score": 1.0}, "q1": {"set_aside": "repeat"}, "q9": {"not_transfer": True}}}
        results = record_of(self.device, self.sat(judgments, wrong=()))["log"][0]["results"]
        self.assertEqual(results["q1"]["set_aside"], "repeat")
        self.assertIs(results["q9"]["not_transfer"], True)
        self.assertNotIn("set_aside", results["q2"])
        self.assertNotIn("not_transfer", results["q10"])

    def test_a_correction_then_a_relabel_each_add_an_entry_that_its_event_names(self):
        quiz_id = self.sat()
        first = copy.deepcopy(record_of(self.device, quiz_id)["log"])
        self.device.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        record = record_of(self.device, quiz_id)
        self.assertEqual(record["log"], first + [{"n": 2, "command": "amend", "at": iso(at(50)), "changes": AMEND}])
        self.assertEqual(record["amended"]["q10"]["at"], iso(at(50)), "the entry carries the time the views carry")
        payload = events_of(self.device, "quiz_amend")[-1]["payload"]
        self.assertEqual((payload["log_n"], payload["changes"]), (2, AMEND))
        self.assertEqual(sorted(payload["amended"]), ["q10"], "the rest of the payload is as it was")

        self.device.amend(at(55), quiz_id, {"Q7": copy.deepcopy(RELABEL["q7"])})
        record = record_of(self.device, quiz_id)
        self.assertEqual(record["log"][:2], first + [{"n": 2, "command": "amend", "at": iso(at(50)),
                                                      "changes": AMEND}], "an entry is never edited")
        self.assertEqual(record["log"][2], {"n": 3, "command": "relabel", "at": iso(at(55)), "changes": RELABEL})
        payload = events_of(self.device, "quiz_relabel")[-1]["payload"]
        self.assertEqual((payload["log_n"], payload["changes"]), (3, RELABEL))
        self.assertEqual(quizlog.entries(record), record["log"])
        self.assertIsNone(quizlog.owed(self.device.home, record))
        self.assertHealthy()

    def test_a_replay_keeps_of_a_change_only_what_was_sent(self):
        # C165: the reference a replay keeps of a change also held the command and the time
        # the event was saved at. Both served the rules that found an earlier engine's
        # change in the record by its time; nothing reads them now, so they are not kept.
        quiz_id = self.sat()
        self.device.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        self.device.amend(at(55), quiz_id, copy.deepcopy(RELABEL))
        for kind, sent in (("quiz_amend", AMEND), ("quiz_relabel", RELABEL)):
            payload = events_of(self.device, kind)[-1]["payload"]
            ref = quizlog.event_ref(payload)
            self.assertEqual(ref, {"changes": sent}, kind)
            self.assertEqual(quizlog.changes_of(ref), sent, kind)
            ref["changes"]["q10"] = "changed"
            self.assertNotEqual(payload["changes"].get("q10"), "changed", "a copy, not the event's own")
            bare = {name: value for name, value in payload.items() if name not in EVENT_FIELDS}
            self.assertEqual(quizlog.event_ref(bare), {}, kind)
        self.assertEqual(quizlog.changes_of({}), {})
        self.assertEqual(quizlog.changes_of(None), {})

    def test_a_refused_change_adds_no_entry(self):
        quiz_id = self.sat()
        before = folder(self.device.home)
        self.refused("E_BAD_AMEND", at(50), quiz_id, {"q10": {"verdict": "correct", "basis": "because"}})
        self.refused("E_BAD_AMEND", at(51), quiz_id, {"q1": copy.deepcopy(RELABEL["q7"])})
        self.assertEqual(folder(self.device.home), before)

    def test_no_reply_shows_the_log(self):
        quiz = standard_quiz("LOG")
        device = self.device
        device.command(at(40), lambda state: quizflow.new(device.home, state, CUR, STANDARD, "standard",
                                                          copy.deepcopy(quiz), at(40)))
        device.command(at(41), lambda state: quizflow.submit(device.home, state, CUR, answers_for(quiz, WRONG), at(41)))
        replies = [device.command(at(42), lambda state: quizflow.record(device.home, state, CUR,
                                                                        copy.deepcopy(JUDGMENTS), None, at(42)))]
        quiz_id = replies[0]["quiz_id"]
        replies.append(device.amend(at(50), quiz_id, copy.deepcopy(AMEND)))
        replies.append(device.amend(at(55), quiz_id, copy.deepcopy(RELABEL)))
        replies.append(quizflow.review(device.home, quiz_id))
        for reply in replies:
            text = json.dumps(reply)
            for name in ('"log"', '"log_n"', '"changes"', '"judgments"'):
                self.assertNotIn(name, text)


class ARecordChangedByHand(OneDevice):
    """C165. An engine without the log once changed such records: it saved the whole record,
    so the log was kept and missed that change, and the entry was filled in from the views.
    No such engine opens a folder of the present data format. What is left is a record
    changed by hand, made here from what this engine writes, and nothing is filled in for it."""

    def setUp(self):
        OneDevice.setUp(self)
        self.quiz_id = sit(self.device, at(40), STANDARD, standard_quiz("MIX"), WRONG, JUDGMENTS)

    def test_an_entry_taken_off_the_log_is_not_filled_in_from_the_views(self):
        self.device.amend(at(50), self.quiz_id, copy.deepcopy(AMEND))
        rewrite_record(self.device, self.quiz_id, lambda record: record["log"].pop())
        record = record_of(self.device, self.quiz_id)
        self.assertEqual(sorted(record["amended"]), ["q10"])
        self.assertEqual(quizlog.entries(record), record["log"])
        self.assertEqual([(entry["n"], entry["command"]) for entry in quizlog.entries(record)], [(1, "record")])
        # The event names entry 2, and the log stops at 1: by the one rule there is, the file
        # is behind its history, whatever the views hold, and `doctor` says so.
        waiting = quizlog.owed(self.device.home, record)
        self.assertEqual((waiting["key"], waiting["ids"], waiting["changes"]), ("amended", ["q10"], AMEND))
        self.assertEqual(self.doctor()["home"]["quiz_files_behind"]["count"], 1)
        # Any other change waits for it, as for every change whose file is behind.
        before = folder(self.device.home)
        self.refused("E_BAD_AMEND", at(55), self.quiz_id, RELABEL)
        self.assertEqual(folder(self.device.home), before)

    def test_a_record_whose_log_is_gone_is_not_given_one_and_takes_no_change(self):
        self.device.amend(at(50), self.quiz_id, copy.deepcopy(AMEND))
        without_its_log(self.device, self.quiz_id)
        record = record_of(self.device, self.quiz_id)
        self.assertIsNone(quizlog.owed(self.device.home, record))
        before = folder(self.device.home)
        error = self.refused("E_AMEND_TOO_LATE", at(55), self.quiz_id, RELABEL)
        self.assertIn(NO_LOG, error.message)
        self.assertEqual(folder(self.device.home), before)
        self.assertNotIn("log", record_of(self.device, self.quiz_id), "and it is not given one")
        self.assertEqual(events_of(self.device, "quiz_relabel"), [])
        self.assertHealthy()


# --- a replay sends what was sent ---------------------------------------------------------------

class AReplaySendsWhatWasSent(ReplayCase):
    """This device sits a quiz and changes it; the other device does nothing, or little, in the
    meantime; this device's sitting is set aside and replayed onto the other's record."""

    def sat(self, judgments=None, wrong=WRONG, tag="RP"):
        return sit(self.mine, at(40), STANDARD, standard_quiz(tag), wrong, judgments or JUDGMENTS)

    def shared(self, judgments=None, wrong=WRONG):
        """A quiz both devices hold: recorded before they parted. Returns its id."""
        quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("SH"), wrong, judgments or JUDGMENTS)
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        return quiz_id

    def carried(self):
        """Replay this device's sitting, which must all be carried. Returns the reply."""
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertPlain(reply)
        return reply

    def test_a_correction_and_a_relabel_reach_the_second_device_as_they_were_made(self):
        quiz_id = self.sat()
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        self.mine.amend(at(55), quiz_id, copy.deepcopy(RELABEL))
        record, report = record_of(self.mine, quiz_id), report_of(self.mine, quiz_id)
        self.assertIn("first labeled sign slip", report)
        reply = self.carried()
        self.assertEqual([item["part"] for item in reply["carried"]],
                         ["the %s (7 of 10)" % STANDARD_WORDS, "the correction to the " + STANDARD_WORDS,
                          "the new label for a mistake on the " + STANDARD_WORDS])
        self.assertEqual(reply["carried"][2]["text"],
                         "The new label for a mistake on the %s from December 21 was added." % STANDARD_WORDS)
        # The other device did nothing meanwhile, so the replay must give the very same record.
        self.assertEqual(record_of(self.mine, quiz_id), record)
        self.assertEqual(report_of(self.mine, quiz_id), report)
        replayed = self.replayed()
        self.assertEqual([event["type"] for event in replayed],
                         ["quiz_new", "quiz_submit", "quiz_record", "quiz_amend", "quiz_relabel"])
        first = dict((entry["id"], entry.get("pattern")) for entry in replayed[2]["payload"]["questions"])
        self.assertEqual((first["q7"], first["q10"]), ("sign_slip", "misapplies_in_context"),
                         "the replayed first grading is the first grading, not the corrected one")
        self.assertEqual((replayed[3]["payload"]["log_n"], replayed[3]["payload"]["changes"]), (2, AMEND))
        self.assertEqual((replayed[4]["payload"]["log_n"], replayed[4]["payload"]["changes"]), (3, RELABEL))
        self.assertEqual(replayed[4]["payload"]["relabeled"],
                         [{"id": "q7", "was": "sign_slip", "now": "order_of_operations",
                           "reason": "the work shows the order, not the sign"}])
        with self.assertRaises(EttaError) as caught:
            self.mine.amend(at(200), quiz_id, {"q7": {"basis": "relabel", "error_pattern": "a_third_label",
                                                      "reason": "once is enough"}})
        self.assertEqual(caught.exception.code, "E_ALREADY_AMENDED")
        self.assertHealthy()

    def ordinary_miss_replayed(self, judgments, change):
        """q10, a miss on a question flagged as one in a new setting, is counted as an ordinary
        miss (by the judgments or by a correction), and the sitting is replayed."""
        quiz_id = self.sat(judgments)
        if change:
            self.mine.amend(at(50), quiz_id, copy.deepcopy(change))
        record, window = record_of(self.mine, quiz_id), store.row(store.load(self.mine.home), STANDARD)["window"]
        self.assertEqual(window[-2:], [3, 0], "q9 right in a new setting, q10 an ordinary miss")
        result = [item for item in record["results"] if item["id"] == "q10"][0]
        self.assertEqual((result["verdict"], result["not_transfer"]), ("incorrect", True))
        self.carried()
        self.assertEqual(record_of(self.mine, quiz_id), record)
        self.assertEqual(store.row(store.load(self.mine.home), STANDARD)["window"], window)
        self.assertHealthy()

    def test_a_miss_counted_as_an_ordinary_question_at_first_grading_is_replayed_as_one(self):
        # C042: "not_transfer" is taken on a wrong answer.
        marked = copy.deepcopy(JUDGMENTS)
        marked["judgments"]["q10"]["not_transfer"] = True
        self.ordinary_miss_replayed(marked, None)

    def test_a_miss_counted_as_an_ordinary_question_by_a_correction_is_replayed_as_one(self):
        # C042
        self.ordinary_miss_replayed(JUDGMENTS, {"q10": {"basis": "not_transfer"}})

    def left_out_replayed(self, judgments, change):
        """q1, a right answer the key should not have credited, is left out (by the judgments
        or by a correction), and the sitting is replayed. Returns the quiz id."""
        quiz_id = self.sat(judgments)
        if change:
            self.mine.amend(at(50), quiz_id, copy.deepcopy(change))
        record, report = record_of(self.mine, quiz_id), report_of(self.mine, quiz_id)
        self.assertEqual(record["score"], {"correct": 6, "total": 9, "percent": 67,
                                           "partial_credit": [{"question": 8, "score": 0.9, "counted": "right"}]})
        self.assertEqual(record["results"][0]["set_aside"], "invalid")
        self.assertIn("## Question 1 - Not counted (left out: the answer key was wrong)", report)
        self.carried()
        self.assertEqual(record_of(self.mine, quiz_id), record)
        self.assertEqual(report_of(self.mine, quiz_id), report)
        self.assertHealthy()
        return quiz_id

    def test_a_question_left_out_for_a_wrong_key_at_first_grading_is_replayed_as_left_out(self):
        # C037: the new reason travels with the first grading, as "repeat" does.
        marked = copy.deepcopy(JUDGMENTS)
        marked["judgments"]["q1"] = {"set_aside": "invalid", "feedback": "The answer is 11."}
        self.left_out_replayed(marked, None)
        first = self.replayed()[2]["payload"]
        self.assertEqual((first["total"], first["questions"][0]["set_aside"]), (9, "invalid"))

    def test_a_question_left_out_for_a_wrong_key_by_a_correction_is_replayed_as_left_out(self):
        # C037: the first grading is replayed with the question counted, and the
        # correction, sent again, leaves it out.
        change = {"q1": {"basis": "invalid", "feedback": "The answer is 11."}}
        self.left_out_replayed(JUDGMENTS, change)
        replayed = self.replayed()
        self.assertEqual([event["type"] for event in replayed], ["quiz_new", "quiz_submit", "quiz_record", "quiz_amend"])
        self.assertEqual(replayed[2]["payload"]["total"], 10)
        self.assertNotIn("set_aside", replayed[2]["payload"]["questions"][0])
        self.assertEqual((replayed[3]["payload"]["total"], replayed[3]["payload"]["changes"]), (9, change))

    # C165: test_the_same_holds_for_a_record_without_a_log stood here. It took the log off a
    # record and showed that the replay read the first marks from the reason
    # (quizlog._first_marks). That rule is removed with every other rule for a record without
    # its log; ARecordWithoutItsLog shows such a record is not replayed at all.

    def test_a_replay_run_again_finds_the_correction_and_the_relabel_already_there(self):
        quiz_id = self.sat()
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        self.mine.amend(at(55), quiz_id, copy.deepcopy(RELABEL))
        aside = self.set_aside()
        self.replay(aside)
        events = len(read_events(self.mine.home))
        os.remove(os.path.join(aside, replay.REPLAY_FILE))      # its progress is lost: planned afresh
        reply = self.replay(aside)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(len(read_events(self.mine.home)), events)

    def test_a_relabel_of_a_quiz_from_before_the_sitting_is_added_to_that_quiz(self):
        quiz_id = self.shared()
        self.mine.amend(at(45), quiz_id, copy.deepcopy(RELABEL))
        self.other.note(at(50), "Meanwhile, on the other device")
        reply = self.carried()
        self.assertEqual([item["part"] for item in reply["carried"]],
                         ["the new label for a mistake on the " + STANDARD_WORDS])
        self.assertIn("Added to your record: the new label for a mistake on the %s." % STANDARD_WORDS, reply["say"])
        record = record_of(self.mine, quiz_id)
        self.assertEqual(record["relabeled"]["q7"]["was"], {"pattern": "sign_slip", "note": "dropped the minus sign"})
        self.assertEqual([entry["command"] for entry in record["log"]], ["record", "relabel"])
        self.assertEqual([(event["type"], event["payload"]["replayed_from"]) for event in self.replayed()],
                         [("quiz_relabel", iso(at(45)))])
        self.assertEqual(self.mine.state()["concepts"][STANDARD]["mistakes"][0]["pattern"], "order_of_operations")
        self.assertHealthy()

    def test_a_relabel_both_devices_made_alike_is_already_there(self):
        quiz_id = self.shared()
        self.mine.amend(at(45), quiz_id, copy.deepcopy(RELABEL))
        self.other.amend(at(50), quiz_id, {"q7": dict(RELABEL["q7"], reason="the same label, in other words")})
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(reply["already"], 1)

    def test_a_mistake_the_other_device_relabeled_another_way_keeps_that_label_and_is_named(self):
        quiz_id = self.shared()
        self.mine.amend(at(45), quiz_id, copy.deepcopy(RELABEL))
        self.other.amend(at(50), quiz_id, {"q7": dict(RELABEL["q7"], error_pattern="misreads_the_question")})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["carried"], [])
        item = reply["not_carried"][0]
        self.assertEqual(item["code"], "E_ALREADY_AMENDED")
        self.assertEqual(item["text"], "The new label for a mistake on the %s from December 21 could not be added: "
                                       "your other device had already relabeled q7 of it in another way, and a "
                                       "mistake can be relabeled once." % STANDARD_WORDS)
        self.assertPlain(reply)
        self.assertEqual(record_of(self.mine, quiz_id)["results"][6]["pattern"], "misreads_the_question")

    def test_an_override_keeps_the_basis_the_tutor_gave(self):
        # q6 is a fill-in whose key does not hold the learner's answer; the tutor judged the
        # answer equivalent. An earlier engine's replay could only call that a wrong key.
        judgments = {"judgments": {"q8": {"score": 1.0}, "q6": {"override": "correct", "basis": "equivalent_answer"}}}
        quiz_id = self.sat(judgments, wrong=("q6",))
        record = record_of(self.mine, quiz_id)
        self.assertIs(record["results"][5]["overridden"], True)
        self.carried()
        self.assertEqual(record_of(self.mine, quiz_id), record)
        self.assertEqual(record_of(self.mine, quiz_id)["log"][0]["judgments"]["q6"],
                         {"override": "correct", "basis": "equivalent_answer"})

    def test_without_the_log_the_quiz_is_not_replayed_under_a_basis_nobody_gave(self):
        # C165: the override was once replayed as a wrong key, the only basis that could be
        # worked out. The basis is in the log alone, so without it the quiz is named.
        judgments = {"judgments": {"q8": {"score": 1.0}, "q6": {"override": "correct", "basis": "equivalent_answer"}}}
        quiz_id = self.sat(judgments, wrong=("q6",))
        without_its_log(self.mine, quiz_id)
        reply = self.replay(self.set_aside())
        self.assertPlain(reply)
        # Its record and report are kept as files; the quiz itself is not sat again.
        self.assertEqual((self.kinds(reply["carried"]), self.kinds(reply["not_carried"])), (["files"], ["quiz"]))
        self.assertIn("its grading could not be repeated exactly", reply["not_carried"][0]["text"])
        self.assertEqual([event["type"] for event in self.replayed()], [], "nothing of it was recorded here")
        self.assertNotIn("log", record_of(self.mine, quiz_id), "and the kept record is not given a log")

    def test_a_corrected_question_keeps_its_first_note_and_feedback(self):
        judgments = copy.deepcopy(JUDGMENTS)
        judgments["judgments"]["q10"]["feedback"] = "Check the unit before you answer."
        quiz_id = self.sat(judgments)
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        record = record_of(self.mine, quiz_id)
        self.carried()
        replayed = record_of(self.mine, quiz_id)
        self.assertEqual(replayed, record)
        self.assertEqual(replayed["log"][0]["results"]["q10"],
                         {"verdict": "incorrect", "score": 0.0, "pattern": "misapplies_in_context",
                          "note": "used the wrong unit", "feedback": "Check the unit before you answer.",
                          "overridden": False})
        self.assertEqual(replayed["results"][9]["feedback"], "The key was wrong.")

    def test_a_sitting_whose_log_is_gone_is_named_and_not_replayed(self):
        # C165: once replayed by the rules that worked the three commands out of the record.
        quiz_id = self.sat()
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        self.mine.amend(at(55), quiz_id, copy.deepcopy(RELABEL))
        without_its_log(self.mine, quiz_id, events_too=True)
        reply = self.replay(self.set_aside())
        self.assertPlain(reply)
        self.assertEqual(self.kinds(reply["carried"]), ["files"], reply["say"])
        self.assertEqual(self.kinds(reply["not_carried"]), ["quiz"], "named once, its two changes with it")
        self.assertIn("its grading could not be repeated exactly", reply["not_carried"][0]["text"])
        self.assertEqual([event["type"] for event in self.replayed()], [])
        self.assertHealthy()

    def test_a_correction_whose_event_lost_its_changes_is_named_and_not_worked_out(self):
        # C165: the event's own copy of what was sent is the only thing a replay sends. With
        # the copy gone the correction was once put together from the record; now the quiz
        # is carried as first graded and the correction is named as not carried.
        quiz_id = self.sat()
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        rewrite_events(self.mine, without_event_fields)
        reply = self.replay(self.set_aside())
        self.assertPlain(reply)
        self.assertEqual((self.kinds(reply["carried"]), self.kinds(reply["not_carried"])), (["quiz"], ["quiz"]))
        self.assertIn("the corrected answers were not found in its saved copy", reply["not_carried"][0]["text"])
        replayed = record_of(self.mine, quiz_id)
        self.assertNotIn("q10", replayed.get("amended") or {})
        self.assertEqual(replayed["score"]["correct"], 7)
        self.assertEqual([entry["command"] for entry in replayed["log"]], ["record"])
        self.assertHealthy()


# --- two changes in one second ------------------------------------------------------------------

class TwoChangesInOneSecond(ReplayCase):
    """Both devices hold one quiz. Each changes it, or reviews one project, at the same second,
    before either has seen the other's work. The second one replayed must not be taken for the
    first because their times agree."""

    WRONG = ("q1", "q2", "q7")

    def setUp(self):
        ReplayCase.setUp(self)
        judgments = {"judgments": {"q8": {"score": 0.2}, "q7": {"error_pattern": "sign_slip"}}}
        self.quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("SEC"), self.WRONG + ("q8",), judgments)
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        # The other device goes on by one note, so the two histories part before the changes
        # below and each change is a set-aside event to be matched, not shared history.
        self.other.note(at(40), "Meanwhile, on the other device")

    def both(self, theirs, mine, seconds_apart=0):
        """The other device makes the change `theirs` and this device `mine`; then this
        device's sitting is replayed onto the other's record. Returns the reply."""
        self.other.amend(at(45), self.quiz_id, copy.deepcopy(theirs))
        self.mine.amend(at(45) + timedelta(seconds=seconds_apart), self.quiz_id, copy.deepcopy(mine))
        return self.replay(self.set_aside())

    def test_corrections_of_two_questions_are_both_kept(self):
        reply = self.both({"q1": KEY_ERROR}, {"q2": KEY_ERROR})
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual([item["part"] for item in reply["carried"]], ["the correction to the " + STANDARD_WORDS])
        record = record_of(self.mine, self.quiz_id)
        self.assertEqual(sorted(record["amended"]), ["q1", "q2"])
        self.assertEqual(record["score"]["correct"], 8)
        self.assertEqual([entry["n"] for entry in record["log"]], [1, 2, 3])
        self.assertHealthy()

    def test_the_same_holds_a_second_apart(self):
        reply = self.both({"q1": KEY_ERROR}, {"q2": KEY_ERROR}, seconds_apart=1)
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual(sorted(record_of(self.mine, self.quiz_id)["amended"]), ["q1", "q2"])

    def test_one_question_corrected_two_ways_is_named_not_dropped(self):
        reply = self.both({"q9": {"basis": "not_transfer"}}, {"q9": REPEAT})
        self.assertEqual(reply["carried"], [])
        self.assertEqual(reply["not_carried"][0]["code"], "E_ALREADY_AMENDED")
        self.assertIn("your other device had already corrected q9 of it in another way", reply["say"])
        self.assertEqual(record_of(self.mine, self.quiz_id)["amended"]["q9"]["basis"], "not_transfer")

    def test_one_answer_regraded_to_two_scores_is_named_not_dropped(self):
        reply = self.both({"q8": {"basis": "regrade", "score": 0.8}}, {"q8": {"basis": "regrade", "score": 1.0}})
        self.assertEqual(reply["carried"], [])
        self.assertIn("your other device had already corrected q8 of it in another way", reply["say"])
        self.assertEqual(record_of(self.mine, self.quiz_id)["results"][7]["score"], 0.8)

    def test_the_very_same_correction_is_one_action(self):
        reply = self.both({"q1": KEY_ERROR}, {"q1": KEY_ERROR})
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(reply["already"], 1)
        self.assertEqual(self.replayed(), [])
        self.assertEqual(len(record_of(self.mine, self.quiz_id)["log"]), 2)

    def test_relabels_of_two_mistakes_are_both_kept(self):
        label = {"basis": "relabel", "error_pattern": "order_of_operations", "reason": "the work shows it"}
        reply = self.both({"q1": label}, {"q7": label})
        self.assertEqual(reply["not_carried"], [], reply["say"])
        record = record_of(self.mine, self.quiz_id)
        self.assertEqual(sorted(record["relabeled"]), ["q1", "q7"])
        self.assertEqual(len([event for event in read_events(self.mine.home) if event["type"] == "quiz_relabel"]), 2)

    def review(self, device, score):
        """A review of the project recorded on `device` at one fixed second."""
        device.write("projects/%s/model.txt" % PID, "My model of a line.\n", at(49))
        result = dict(copy.deepcopy(RESULT), score=score)
        return device.command(at(50), lambda state: projects.record(device.home, state, CUR, PID, result, at(50)))

    def scores(self):
        return [entry["score"] for entry in self.mine.state()["projects"][PID]["submissions"]]

    def test_two_reviews_of_one_project_are_both_kept(self):
        self.review(self.other, 20)
        self.review(self.mine, 95)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual(self.kinds(reply["carried"]), ["project"])
        self.assertEqual(self.scores(), [95, 20], "newest first")
        self.assertIn("(95 out of 100)", reply["say"])

    def test_the_very_same_review_is_one_action(self):
        # C007: this had each device record a review with the same score in the same second,
        # and pinned that the two are one action because type, time, project and score agree.
        # Events are matched by their origin now. The very same review is this device's own
        # event, held by the record too (its save landed, and the common point given falls
        # before it): that one is dropped, as before.
        self.review(self.mine, 82)
        shutil.rmtree(self.other.home)
        self.other = self.mine.copy_to(self.other.home)
        self.other.note(at(55), "Later, on the other device")
        reply = self.replay(self.set_aside(point=self.point))
        self.assertEqual(self.kinds(reply["carried"] + reply["not_carried"]), [], reply["say"])
        self.assertEqual(reply["already"], reply["events"])
        self.assertEqual(self.scores(), [82])

    def test_two_reviews_with_one_score_in_one_second_are_both_kept(self):
        # C007: two devices that each review the project are two actions, whatever they agree in.
        self.review(self.other, 82)
        self.review(self.mine, 82)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual(self.kinds(reply["carried"]), ["project"])
        self.assertEqual(reply["already"], 0)
        self.assertEqual(self.scores(), [82, 82])


# --- a correction added in part -------------------------------------------------------------------

class ACorrectionAddedInPart(ReplayCase):

    def setUp(self):
        ReplayCase.setUp(self)
        self.quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("PART"), ("q1", "q2"),
                           {"judgments": {"q8": {"score": 1.0}}})
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)

    def test_the_words_for_the_learner_name_the_question_that_was_left(self):
        self.mine.amend(at(45), self.quiz_id, {"q9": REPEAT, "q2": KEY_ERROR})
        self.other.amend(at(50), self.quiz_id, {"q9": {"basis": "not_transfer"}})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [])
        part = ("the correction to the %s (except q9, which your other device had already corrected in another "
                "way; that correction is kept)" % STANDARD_WORDS)
        self.assertEqual([item["part"] for item in reply["carried"]], [part])
        self.assertEqual(reply["say"], "Added to your record: %s." % part)
        self.assertIn("Your other device had already corrected q9 of it in another way; that correction is kept.",
                      reply["carried"][0]["text"])
        self.assertPlain(reply)
        record = record_of(self.mine, self.quiz_id)
        self.assertEqual(record["amended"]["q9"]["basis"], "not_transfer")
        self.assertEqual(sorted(record["amended"]), ["q2", "q9"])

    def test_a_correction_added_whole_says_nothing_of_the_kind(self):
        self.mine.amend(at(45), self.quiz_id, {"q9": REPEAT, "q2": KEY_ERROR})
        self.other.amend(at(50), self.quiz_id, {"q1": KEY_ERROR})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["say"], "Added to your record: the correction to the %s." % STANDARD_WORDS)
        self.assertEqual(sorted(record_of(self.mine, self.quiz_id)["amended"]), ["q1", "q2", "q9"])

    def test_a_relabel_added_in_part_names_the_mistake_that_was_left(self):
        label = {"basis": "relabel", "error_pattern": "order_of_operations", "reason": "the work shows it"}
        self.mine.amend(at(45), self.quiz_id, {"q1": label, "q2": label})
        self.other.amend(at(50), self.quiz_id, {"q1": dict(label, error_pattern="misreads_the_question")})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["say"], "Added to your record: the new label for a mistake on the %s (except q1, "
                                       "which your other device had already relabeled in another way; that label "
                                       "is kept)." % STANDARD_WORDS)
        results = record_of(self.mine, self.quiz_id)["results"]
        self.assertEqual((results[0]["pattern"], results[1]["pattern"]),
                         ("misreads_the_question", "order_of_operations"))


# --- an interrupted change is found by its place in the log ----------------------------------------

class ARelabelOfAMistakeSinceMarkedRight(ReplayCase):
    """C010. The other device corrected q1 to right; this device, before seeing that, relabeled
    the mistakes on q1 and q2 in one command. q1 has no mistake left to label, and that must
    not take q2's label with it, nor go unsaid."""

    GONE = "q1, which has since been marked right, so its label was not needed"

    def setUp(self):
        ReplayCase.setUp(self)
        self.quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("GONE"), ("q1", "q2"),
                           {"judgments": {"q8": {"score": 1.0}}})
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        self.label = {"basis": "relabel", "error_pattern": "order_of_operations", "reason": "the work shows it"}

    def relabels(self):
        return [event for event in read_events(self.mine.home) if event["type"] == "quiz_relabel"]

    def test_the_other_mistake_is_relabeled_and_the_one_marked_right_is_named(self):
        self.mine.amend(at(45), self.quiz_id, {"q1": dict(self.label), "q2": dict(self.label)})
        self.other.amend(at(50), self.quiz_id, {"q1": dict(KEY_ERROR)})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        part = "the new label for a mistake on the %s (except %s)" % (STANDARD_WORDS, self.GONE)
        self.assertEqual([item["part"] for item in reply["carried"]], [part])
        self.assertEqual(reply["say"], "Added to your record: %s." % part)
        self.assertIn("Q1 has since been marked right, so its label was not needed.", reply["carried"][0]["text"])
        self.assertPlain(reply)
        record = record_of(self.mine, self.quiz_id)
        self.assertEqual(sorted(record["relabeled"]), ["q2"])
        self.assertEqual(record["results"][1]["pattern"], "order_of_operations")
        self.assertEqual(record["results"][0]["verdict"], "correct", "the correction stands")
        self.assertEqual([entry["id"] for entry in self.relabels()[-1]["payload"]["relabeled"]], ["q2"])
        self.assertHealthy()

    def test_a_relabel_of_that_mistake_alone_is_named_as_not_needed(self):
        self.mine.amend(at(45), self.quiz_id, {"q1": dict(self.label)})
        self.other.amend(at(50), self.quiz_id, {"q1": dict(KEY_ERROR)})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["carried"], [])
        item = reply["not_carried"][0]
        self.assertEqual(item["code"], "E_BAD_AMEND")
        self.assertEqual(item["text"], "The new label for a mistake on the %s from December 21 could not be added: "
                                       "q1 has since been marked right, so its label was not needed." % STANDARD_WORDS)
        self.assertEqual(self.relabels(), [])
        self.assertPlain(reply)

    def test_planned_afresh_the_mistake_marked_right_is_not_named_a_second_time(self):
        self.mine.amend(at(45), self.quiz_id, {"q1": dict(self.label), "q2": dict(self.label)})
        self.other.amend(at(50), self.quiz_id, {"q1": dict(KEY_ERROR)})
        aside = self.set_aside()
        self.assertIn("(except %s)" % self.GONE, self.replay(aside)["say"])
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        reply = self.replay(aside)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(len(self.relabels()), 1, "nothing was saved a second time")

    def test_a_call_that_ended_after_the_relabel_landed_words_it_alike(self):
        self.mine.amend(at(45), self.quiz_id, {"q1": dict(self.label), "q2": dict(self.label)})
        self.other.amend(at(50), self.quiz_id, {"q1": dict(KEY_ERROR)})
        aside = self.set_aside()
        finish = replay._Replay._finish

        def ends_here(this, step, outcome, item):
            if step.get("action") == "quiz_relabel":
                raise RuntimeError("the session ended here")
            return finish(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", ends_here):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        reply = self.replay(aside)
        part = "the new label for a mistake on the %s (except %s)" % (STANDARD_WORDS, self.GONE)
        self.assertEqual([item["part"] for item in reply["carried"]], [part])
        self.assertEqual(len(self.relabels()), 1)
        self.assertHealthy()

    def test_one_mistake_marked_right_and_one_relabeled_another_way_are_both_named(self):
        self.mine.amend(at(45), self.quiz_id, {"q1": dict(self.label), "q2": dict(self.label)})
        self.other.amend(at(50), self.quiz_id, {"q1": dict(KEY_ERROR)})
        self.other.amend(at(51), self.quiz_id, {"q2": dict(self.label, error_pattern="misreads_the_question")})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["carried"], [])
        text = reply["not_carried"][0]["text"]
        self.assertIn("your other device had already relabeled q2 of it in another way", text)
        self.assertIn("q1 has since been marked right, so its label was not needed", text)

    def test_the_command_itself_still_refuses_the_whole_batch(self):
        # Only the replay sends a relabel in part: `quiz amend` stays all or nothing.
        self.other.amend(at(50), self.quiz_id, {"q1": dict(KEY_ERROR)})
        with self.assertRaises(EttaError) as caught:
            self.other.amend(at(55), self.quiz_id, {"q1": dict(self.label), "q2": dict(self.label)})
        self.assertEqual(caught.exception.code, "E_BAD_AMEND")
        self.assertIn("q1 was answered right, so there is no mistake to relabel", caught.exception.message)
        self.assertNotIn("relabeled", record_of(self.other, self.quiz_id))


class AnInterruptedChange(OneDevice):
    """`quiz amend` saves the change, then writes the quiz's files. When that write fails, the
    same command sent again finishes it. The saved change is found by its quiz and by the log
    entry its event names, and the command sent again must decide what the saved one decided."""

    def sat(self, when=None, judgments=None, wrong=WRONG):
        return sit(self.device, when or at(40), STANDARD, standard_quiz("INT"), wrong, judgments or JUDGMENTS)

    def amendments(self):
        return events_of(self.device, "quiz_amend")

    def test_the_event_names_a_log_entry_the_file_does_not_have_yet(self):
        quiz_id = self.sat()
        self.interrupted(at(50), quiz_id, AMEND)
        record = record_of(self.device, quiz_id)
        self.assertEqual(len(record["log"]), 1)
        self.assertEqual(self.amendments()[-1]["payload"]["log_n"], 2)
        waiting = quizlog.owed(self.device.home, record)
        self.assertEqual((waiting["key"], waiting["ids"], waiting["changes"]), ("amended", ["q10"], AMEND))
        behind = self.doctor()["home"]["quiz_files_behind"]
        self.assertEqual(behind["quizzes"], [{"quiz_id": quiz_id, "questions": ["q10"], "change": "correction",
                                              "saved_at": iso(at(50))}])
        reply = self.device.amend(at(70), quiz_id, copy.deepcopy(AMEND))
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        record = record_of(self.device, quiz_id)
        self.assertEqual(record["log"][1], {"n": 2, "command": "amend", "at": iso(at(50)), "changes": AMEND})
        self.assertEqual(len(self.amendments()), 1)
        self.assertHealthy()

    def test_a_time_zone_changed_since_the_quiz_does_not_log_the_correction_twice(self):
        # The quiz is recorded ten minutes after midnight, the learner's time. Then their clock
        # moves five hours back, so the correction is filed under the day before the quiz.
        quiz_id = self.sat(when=at(14 * 60 + 10))
        self.device.set(at(14 * 60 + 15), "utc_offset_minutes", -600)
        self.interrupted(at(14 * 60 + 20), quiz_id, AMEND)
        self.assertLess(self.amendments()[-1]["date"], record_of(self.device, quiz_id)["date"])
        reply = self.device.amend(at(14 * 60 + 30), quiz_id, copy.deepcopy(AMEND))
        self.assertEqual(reply["saved_earlier"], iso(at(14 * 60 + 20)))
        self.assertEqual(len(self.amendments()), 1)
        self.assertEqual(sorted(record_of(self.device, quiz_id)["amended"]), ["q10"])
        self.assertHealthy()

    def test_a_record_without_a_log_is_refused_before_anything_is_saved(self):
        # C165: such a record was once corrected, and an interrupted correction of it
        # finished, by comparing the questions its event named. It is refused now, and the
        # refusal comes before the save: no event is left for a file that is never written.
        quiz_id = self.sat(when=at(14 * 60 + 10))
        without_its_log(self.device, quiz_id)
        with unwritable(quiz_id + ".json"):
            error = self.refused("E_AMEND_TOO_LATE", at(14 * 60 + 20), quiz_id, AMEND)
        self.assertIn(NO_LOG, error.message)
        self.assertEqual(self.amendments(), [])
        self.assertNotIn("log", record_of(self.device, quiz_id))
        self.assertNotIn("quiz_files_behind", self.doctor()["home"])

    def test_sent_again_with_another_score_it_is_another_correction_and_is_refused(self):
        judgments = {"judgments": {"q8": {"score": 0.2}}}
        quiz_id = self.sat(judgments=judgments, wrong=("q8",))
        self.interrupted(at(50), quiz_id, {"q8": {"basis": "regrade", "score": 0.75}})
        state = folder(self.device.home)["state.json"]
        for change in ({"basis": "regrade", "score": 1.0}, {"basis": "regrade", "verdict": "correct"},
                       {"basis": "key_error", "score": 0.75}):
            error = self.refused("E_BAD_AMEND", at(60), quiz_id, {"q8": change})
            self.assertIn("(q8, basis regrade, score 0.75; the result became 10 of 10, 100%)", error.message)
            self.assertIn("exactly as it was sent then", error.fix)
        self.assertEqual(len(self.amendments()), 1)
        self.assertEqual(record_of(self.device, quiz_id)["results"][7]["score"], 0.2, "the file is still behind")
        self.assertEqual(folder(self.device.home)["state.json"], state)
        reply = self.device.amend(at(70), quiz_id, {"q8": {"basis": "regrade", "score": 0.75}})
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        self.assertEqual(record_of(self.device, quiz_id)["results"][7]["score"], 0.75)
        self.assertEqual(len(self.amendments()), 1)
        self.assertHealthy()

    def test_the_refusal_names_the_saved_score_in_full_so_that_it_can_be_sent_again(self):
        # C048: the refusal rounded the saved score to two decimals (0.875 read "0.88"), and
        # the number it named was then refused as another correction.
        judgments = {"judgments": {"q8": {"score": 0.2}}}
        quiz_id = self.sat(judgments=judgments, wrong=("q8",))
        self.interrupted(at(50), quiz_id, {"q8": {"basis": "regrade", "score": 0.875}})
        error = self.refused("E_BAD_AMEND", at(60), quiz_id, {"q8": {"basis": "regrade", "score": 0.88}})
        self.assertIn("(q8, basis regrade, score 0.875; the result became 10 of 10, 100%)", error.message)
        self.assertEqual(len(self.amendments()), 1)
        reply = self.device.amend(at(70), quiz_id, {"q8": {"basis": "regrade", "score": 0.875}})
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        self.assertEqual(record_of(self.device, quiz_id)["results"][7]["score"], 0.875)
        self.assertEqual(len(self.amendments()), 1)
        self.assertHealthy()

    def test_every_saved_score_is_named_as_a_number_that_reads_back_the_same(self):
        # C048: whatever the score, the text of the refusal gives that very number again.
        for score in (0.875, 0.625, 0.125, 0.333, 2 / 3, 0.7, 0.75, 0.8, 1, 1.0, 0.70001):
            named = quizflow._score_sent({"basis": "regrade", "score": score})
            self.assertTrue(named.startswith(", score "), named)
            self.assertEqual(float(named[len(", score "):]), float(score), named)
        self.assertEqual(quizflow._score_sent({"basis": "regrade", "score": 0.75}), ", score 0.75")
        self.assertEqual(quizflow._score_sent({"basis": "regrade", "score": 1}), ", score 1")
        self.assertEqual(quizflow._score_sent({"basis": "key_error", "verdict": "correct"}), "")

    def test_sent_again_in_other_words_the_files_get_the_words_that_were_saved(self):
        quiz_id = self.sat()
        self.interrupted(at(50), quiz_id, AMEND)
        again = {"q10": dict(AMEND["q10"], feedback="Said another way this time.")}
        reply = self.device.amend(at(70), quiz_id, again)
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        record = record_of(self.device, quiz_id)
        self.assertEqual(record["results"][9]["feedback"], "The key was wrong.")
        self.assertEqual(record["log"][1]["changes"], self.amendments()[-1]["payload"]["changes"])

    def test_an_interrupted_question_left_out_for_a_wrong_key_is_finished_with_its_words(self):
        # C037: the new basis is one that only adds a mark (quizlog._decides), so the same
        # command finishes it whatever words go with it, another basis is another change,
        # and the files get the feedback that was saved.
        quiz_id = self.sat()
        change = {"q1": {"basis": "invalid", "feedback": "The answer is 11."}}
        self.interrupted(at(50), quiz_id, change)
        self.assertEqual(quizlog.owed(self.device.home, record_of(self.device, quiz_id))["changes"], change)
        self.refused("E_BAD_AMEND", at(60), quiz_id, {"q1": {"basis": "repeat"}})
        reply = self.device.amend(at(70), quiz_id, {"q1": {"basis": "invalid", "feedback": "Other words."}})
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        record = record_of(self.device, quiz_id)
        self.assertEqual((record["results"][0]["set_aside"], record["results"][0]["feedback"]),
                         ("invalid", "The answer is 11."))
        self.assertEqual(record["score"]["total"], 9)
        self.assertEqual(len(self.amendments()), 1)
        self.assertIn("**Feedback:** The answer is 11.", report_of(self.device, quiz_id))
        self.assertHealthy()

    def test_an_interrupted_relabel_sent_again_with_another_label_is_refused(self):
        quiz_id = self.sat()
        self.interrupted(at(50), quiz_id, RELABEL)
        self.assertEqual(len(record_of(self.device, quiz_id)["log"]), 1)
        error = self.refused("E_BAD_AMEND", at(60), quiz_id,
                             {"q7": dict(RELABEL["q7"], error_pattern="misreads_the_question")})
        self.assertIn("q7, relabeled as order_of_operations", error.message)
        reply = self.device.amend(at(70), quiz_id, copy.deepcopy(RELABEL))
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        record = record_of(self.device, quiz_id)
        self.assertEqual(record["log"][1], {"n": 2, "command": "relabel", "at": iso(at(50)), "changes": RELABEL})
        self.assertEqual(len(events_of(self.device, "quiz_relabel")), 1)
        self.assertHealthy()


class AnInterruptedChangeWithPartOfTheHistory(OneDevice):
    """A folder whose history does not reach back to the correction's starting point cannot
    rebuild the state as it stood before it (store.state_before gives None). The state as it
    stands already holds the correction, so the files are written and nothing is saved again."""

    due = ()

    def test_a_pass_corrected_to_a_fail_is_finished_and_not_logged_twice(self):
        quiz_id = self.device.quiz(at(40), "alg_010", choice_quiz("PH", 10, 2), kind="testout", wrong=("q9", "q10"))
        self.assertTrue(record_of(self.device, quiz_id)["passed"])
        self.interrupted(at(50), quiz_id, {"q3": REPEAT})
        state = folder(self.device.home)["state.json"]
        self.assertEqual([cid for cid, row in self.device.state()["concepts"].items() if row.get("seeded")], [],
                         "the saved correction had taken the placements back")
        with mock.patch.object(store, "state_before", lambda home, seq: None):
            reply = self.device.amend(at(70), quiz_id, {"q3": REPEAT})
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        self.assertEqual(len(events_of(self.device, "quiz_amend")), 1)
        self.assertEqual(folder(self.device.home)["state.json"], state)
        record = record_of(self.device, quiz_id)
        self.assertIs(record["passed"], False)
        self.assertEqual(record["score"], {"correct": 7, "total": 9, "percent": 78})
        for key in ("credited", "seeded"):
            self.assertNotIn(key, record)
        self.assertEqual(record["after"], store.row(self.device.state(), "alg_010"))
        self.assertEqual([entry["command"] for entry in record["log"]], ["record", "amend"])
        self.assertHealthy()


# --- a placement stands while a passed test-out that granted it stands -----------------------------

class PlacementsOfOverlappingTestOuts(OneDevice):
    """A fresh learner (alg_001 and alg_002 completed) passes test-outs, eight right of ten.
    Setting q3 aside as a repeat leaves seven of nine, under the passing score, so that
    correction turns a pass into a fail."""

    due = ()
    BELOW_ALG_010 = ["alg_003", "alg_005", "alg_006", "alg_007", "alg_008"]    # its unstarted prerequisites

    def pass_testout(self, minutes, cid, tag, device=None):
        return (device or self.device).quiz(at(minutes), cid, with_set(choice_quiz(tag, 10, 2), minutes),
                                            kind="testout", wrong=("q9", "q10"))

    def lower(self, minutes, quiz_id, device=None):
        return (device or self.device).amend(at(minutes), quiz_id, {"q3": REPEAT})

    def placed(self, device=None):
        """{concept id: the test-out its placement rests on} for every placed concept."""
        concepts = (device or self.device).state()["concepts"]
        return dict((cid, row.get("seeded_by")) for cid, row in concepts.items() if row.get("seeded"))

    def row(self, cid, device=None):
        return store.row((device or self.device).state(), cid)

    def two_passes(self, device=None):
        """A test-out on alg_010, then one on alg_011, which rests on alg_010 and so vouches
        for the same prerequisites. Returns their quiz ids."""
        first = self.pass_testout(40, "alg_010", "A", device)
        self.assertEqual(self.placed(device), dict.fromkeys(self.BELOW_ALG_010, first))
        second = self.pass_testout(50, "alg_011", "B", device)
        return first, second

    def test_a_later_pass_is_noted_on_what_an_earlier_pass_placed(self):
        first, second = self.two_passes()
        for cid in self.BELOW_ALG_010:
            row = self.row(cid)
            self.assertEqual((row["seeded_by"], row["seeded_also"]), (first, [second]), cid)
        self.assertNotIn("seeded_also", self.row("alg_010"), "its own concept was quizzed, not placed")
        self.assertHealthy()

    def test_correcting_the_first_pass_leaves_what_the_second_still_vouches_for(self):
        first, second = self.two_passes()
        reply = self.lower(60, first)
        self.assertIs(reply["passed"], False)
        self.assertEqual(reply["taken_back"], {"n": 0, "kept": 0, "backed": 5})
        self.assertIn("5 concepts stay placed, because another test-out that was passed also covers them.",
                      reply["say"])
        self.assertEqual(self.placed(), dict.fromkeys(self.BELOW_ALG_010, second))
        for cid in self.BELOW_ALG_010:
            self.assertNotIn("seeded_also", self.row(cid))
            self.assertEqual(self.row(cid)["mastery"], C.SEED_MASTERY)
        self.assertEqual(self.row("alg_010")["attempts"], 0, "the corrected test-out's own concept goes back")
        self.assertHealthy()

    def test_both_orders_of_correcting_the_two_passes_leave_nothing_placed(self):
        ends = {}
        for name, order in (("first then second", (0, 1)), ("second then first", (1, 0))):
            device = self.new_device(name)
            quizzes = self.two_passes(device)
            taken = [self.lower(60 + step, quizzes[which], device)["taken_back"] for step, which in enumerate(order)]
            self.assertEqual(self.placed(device), {}, name)
            for cid in self.BELOW_ALG_010:
                self.assertEqual(self.row(cid, device), store.row({}, cid),
                                 "%s: %s is as if never touched" % (name, cid))
            self.assertHealthy(device)
            ends[name] = (taken, dict((cid, self.row(cid, device))
                                      for cid in self.BELOW_ALG_010 + ["alg_010", "alg_011"]))
        self.assertEqual(ends["first then second"][0], [{"n": 0, "kept": 0, "backed": 5}, {"n": 5, "kept": 0}])
        self.assertEqual(ends["second then first"][0], [{"n": 0, "kept": 0}, {"n": 5, "kept": 0}])
        rows_one, rows_two = ends["first then second"][1], ends["second then first"][1]
        for cid in self.BELOW_ALG_010 + ["alg_010", "alg_011"]:
            for name in ("seeded", "seeded_by", "seeded_also", "attempts", "mastery", "due", "last_correct"):
                self.assertEqual(rows_one[cid].get(name), rows_two[cid].get(name), "%s of %s" % (name, cid))

    def test_one_pass_alone_still_gives_back_everything_it_placed(self):
        first = self.pass_testout(40, "alg_010", "A")
        reply = self.lower(60, first)
        self.assertEqual(reply["taken_back"], {"n": 5, "kept": 0})
        self.assertNotIn("stay placed", reply["say"])
        self.assertEqual(self.placed(), {})

    def subject_then_one_concept(self, device):
        """A passed test-out on the Algebra capstone, which places the rest of the subject,
        then a passed test-out on alg_003, one of the concepts it placed."""
        capstone = self.pass_testout(40, "alg_030", "C", device)
        self.assertEqual(self.placed(device).get("alg_003"), capstone)
        single = self.pass_testout(50, "alg_003", "T", device)
        self.assertEqual(self.row("alg_003", device)["attempts"], 1)
        return capstone, single

    def test_no_concept_stays_placed_by_a_test_out_that_failed_whichever_is_corrected_first(self):
        ends = {}
        for name, order in (("subject first", (0, 1)), ("concept first", (1, 0))):
            device = self.new_device(name)
            quizzes = self.subject_then_one_concept(device)
            for step, which in enumerate(order):
                self.lower(60 + step, quizzes[which], device)
            row = self.row("alg_003", device)
            self.assertIs(row["seeded"], False, name)
            self.assertEqual((row["attempts"], row["mastery"], row["due"], row.get("seeded_by")),
                             (0, 0.0, None, None), name)
            self.assertEqual(self.placed(device), {}, name)
            self.assertHealthy(device)
            ends[name] = row
        for name in ("seeded", "mastery", "attempts", "due", "last_correct", "window"):
            self.assertEqual(ends["subject first"][name], ends["concept first"][name], name)

    def test_between_the_two_corrections_the_quizzed_concept_keeps_its_own_result(self):
        capstone, single = self.subject_then_one_concept(self.device)
        before = self.row("alg_003")
        reply = self.lower(60, capstone)
        self.assertEqual(reply["taken_back"]["kept"], 1)
        row = self.row("alg_003")
        self.assertEqual((row["attempts"], row["mastery"], row["window"]),
                         (before["attempts"], before["mastery"], before["window"]))
        self.assertNotIn("seeded_by", row, "no test-out stands behind it any more")

    def test_a_quiz_corrected_on_such_a_concept_ends_as_if_it_had_never_been_placed(self):
        # A standard quiz on a placed concept, then the test-out that placed it fails, then
        # the quiz is corrected: the grading starts again from a row that is not placed.
        ends = {}
        for name in ("placed first", "never placed"):
            device = self.new_device(name)
            first = self.pass_testout(40, "alg_010", "A", device) if name == "placed first" else None
            quiz_id = device.quiz(at(50), "alg_003", standard_quiz("STD"), wrong=("q1", "q2"))
            if first:
                self.assertEqual(self.lower(60, first, device)["taken_back"], {"n": 4, "kept": 1})
                self.assertIs(self.row("alg_003", device)["seeded"], True)
            device.amend(at(61), quiz_id, {"q1": KEY_ERROR})
            self.assertHealthy(device)
            ends[name] = self.row("alg_003", device)
        self.assertIs(ends["placed first"]["seeded"], False)
        for name in ("seeded", "seeded_by", "seeded_also", "attempts", "mastery", "window", "due", "last_correct"):
            self.assertEqual(ends["placed first"].get(name), ends["never placed"].get(name), name)

    def test_a_test_out_on_such_a_concept_corrected_twice_gets_no_numbers_of_the_placement_back(self):
        # C049: a passed test-out on a placed concept, then the test-out that placed it
        # fails, then the first is corrected twice. Its first correction (still a pass) finds
        # the placement gone and takes it off the row. Failed before the fix: the record's
        # copy of the row from before the test-out still held the placement, so the second
        # correction, which turns the pass into a fail, put the placement's mastery, review
        # date and last-correct date back on a concept that is not placed and never quizzed.
        placing = self.pass_testout(40, "alg_010", "A")
        single = self.pass_testout(50, "alg_003", "T")
        self.assertEqual(record_of(self.device, single)["before"]["seeded_by"], placing)
        self.assertEqual(self.lower(60, placing)["taken_back"]["kept"], 1)
        self.assertIs(self.device.amend(at(61), single, {"q9": KEY_ERROR})["passed"], True)
        row = self.row("alg_003")
        self.assertEqual((row["seeded"], row["attempts"]), (False, 1))
        before = record_of(self.device, single)["before"]
        self.assertEqual(before, dict(store.row({}, "alg_003"), mistakes=before["mistakes"]),
                         "the record's copy from before the test-out is a row that is not placed")
        # Five right answers set aside leave five that count: too few for a pass.
        reply = self.device.amend(at(62), single, {"q%d" % n: REPEAT for n in range(1, 6)})
        self.assertIs(reply["passed"], False)
        row = self.row("alg_003")
        self.assertEqual((row["seeded"], row["attempts"], row["mastery"], row["due"], row["last_correct"]),
                         (False, 0, 0.0, None, None))
        self.assertEqual(self.placed(), {})
        self.assertHealthy()

    def test_corrected_in_the_other_order_the_placement_stands_until_its_test_out_fails(self):
        capstone, single = self.subject_then_one_concept(self.device)
        self.lower(60, single)
        row = self.row("alg_003")
        self.assertEqual((row["seeded"], row["seeded_by"], row["attempts"], row["mastery"]),
                         (True, capstone, 0, C.SEED_MASTERY), "the subject's pass still stands")
        self.lower(61, capstone)
        self.assertEqual(self.placed(), {})

    def test_a_concept_another_pass_vouches_for_stays_placed_when_its_own_quiz_is_taken_off(self):
        # Three passes: the subject, then alg_010 (which vouches for alg_003 too), then alg_003.
        capstone = self.pass_testout(40, "alg_030", "C")
        middle = self.pass_testout(50, "alg_010", "M")
        single = self.pass_testout(55, "alg_003", "T")
        self.assertEqual((self.row("alg_003")["seeded_by"], self.row("alg_003")["seeded_also"]), (capstone, [middle]))
        reply = self.lower(60, capstone)
        self.assertEqual(reply["taken_back"], {"n": 4, "kept": 2, "backed": 4})
        self.assertEqual(self.row("alg_003")["seeded_by"], middle)
        self.lower(61, single)
        row = self.row("alg_003")
        self.assertEqual((row["seeded"], row["seeded_by"], row["attempts"], row["mastery"]),
                         (True, middle, 0, C.SEED_MASTERY), "the pass on alg_010 still stands behind it")
        reply = self.lower(62, middle)
        self.assertEqual(reply["taken_back"], {"n": 5, "kept": 0})
        self.assertEqual(self.placed(), {})
        self.assertHealthy()

    # C049: a failed test-out corrected to a pass and then to a fail again, with the
    # placement of its concept changed by another test-out in between.

    def fail_testout(self, minutes, cid, tag):
        """Seven right of ten: not a pass. Crediting q8 makes it one (eight of ten)."""
        quiz_id = self.device.quiz(at(minutes), cid, with_set(choice_quiz(tag, 10, 2), minutes),
                                   kind="testout", wrong=("q8", "q9", "q10"))
        self.assertIs(record_of(self.device, quiz_id)["passed"], False)
        return quiz_id

    def to_a_pass_and_back(self, minutes, quiz_id):
        """Correct a failed test-out to a pass, then, in a second correction, to a fail."""
        self.assertIs(self.device.amend(at(minutes), quiz_id, {"q8": KEY_ERROR})["passed"], True)
        self.assertEqual(self.row("alg_003")["attempts"], 1)
        self.assertIs(self.lower(minutes + 1, quiz_id)["passed"], False)

    def test_a_test_out_corrected_twice_leaves_no_numbers_of_a_placement_taken_back_since(self):
        # Failed before the fix: alg_003 ended not placed and never quizzed, with the mastery,
        # the review date and the last-correct date of the placement that had been taken back.
        placing = self.pass_testout(40, "alg_010", "A")
        self.assertEqual(self.row("alg_003")["mastery"], C.SEED_MASTERY)
        failed = self.fail_testout(50, "alg_003", "T")
        self.assertEqual(self.lower(60, placing)["taken_back"], {"n": 5, "kept": 0})
        self.to_a_pass_and_back(70, failed)
        row = self.row("alg_003")
        self.assertEqual((row["seeded"], row["attempts"], row["mastery"], row["due"], row["last_correct"]),
                         (False, 0, 0.0, None, None))
        self.assertEqual(self.placed(), {})
        self.assertHealthy()

    def test_a_test_out_corrected_twice_keeps_the_numbers_of_a_placement_given_since(self):
        # Failed before the fix: alg_003 ended placed, with mastery 0 and no review date.
        failed = self.fail_testout(40, "alg_003", "T")
        placing = self.pass_testout(50, "alg_010", "A")
        placed = self.row("alg_003")
        self.assertEqual((placed["seeded_by"], placed["mastery"]), (placing, C.SEED_MASTERY))
        self.to_a_pass_and_back(70, failed)
        row = self.row("alg_003")
        self.assertEqual((row["seeded"], row["seeded_by"], row["attempts"]), (True, placing, 0))
        self.assertEqual((row["mastery"], row["due"], row["last_correct"]),
                         (placed["mastery"], placed["due"], placed["last_correct"]))
        self.assertHealthy()


# --- an interrupted change that was finished, and the next one ----------------------------------------

def interrupted_and_finished(case, device, when, quiz_id, changes):
    """A change whose event was saved while the record file could not be written, finished a
    minute later by the same command: the event names log entry 2, and the log has it."""
    interrupt(case, device, when, quiz_id, changes)
    case.assertEqual(len(record_of(device, quiz_id)["log"]), 1)
    device.amend(when + timedelta(minutes=1), quiz_id, copy.deepcopy(changes))
    record = record_of(device, quiz_id)
    case.assertEqual(len(record["log"]), 2)
    event = events_of(device, *CHANGE_TYPES)[-1]
    case.assertEqual((event["payload"]["log_n"], event["payload"]["changes"]), (2, changes))


class AnInterruptedChangeThatWasFinished(OneDevice):
    """This engine saves a change and cannot write the quiz's record file; the same command,
    sent again, finishes it. The file is then not behind, and the quiz takes its next change.

    C165: these tests were written for a change that an engine without the log finished
    (the views held it and the log never got the entry), which the view was then taken as
    the sign of. No such engine opens this folder now, so that second rule is gone: a file
    shows a change when its log reaches the entry the event names, and only then."""

    def setUp(self):
        OneDevice.setUp(self)
        self.quiz_id = sit(self.device, at(40), STANDARD, standard_quiz("FIN"), WRONG, JUDGMENTS)

    def test_a_correction_that_was_finished_is_not_waiting_and_the_next_change_is_accepted(self):
        interrupted_and_finished(self, self.device, at(50), self.quiz_id, AMEND)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual(sorted(record["amended"]), ["q10"])
        self.assertIsNone(quizlog.owed(self.device.home, record))
        self.assertEqual(quizflow.records_behind(self.device.home), [])
        self.assertNotIn("quiz_files_behind", self.doctor()["home"])
        self.assertHealthy()
        # The next change takes the next place in the log, and both events are in order.
        reply = self.device.amend(at(60), self.quiz_id, {"q3": dict(KEY_ERROR)})
        self.assertEqual(reply["amended"], ["q3"])
        record = record_of(self.device, self.quiz_id)
        self.assertEqual(sorted(record["amended"]), ["q10", "q3"])
        self.assertEqual(record["score"]["correct"], 9)
        self.assertEqual([entry["command"] for entry in quizlog.entries(record)], ["record", "amend", "amend"])
        self.assertEqual([event["payload"]["log_n"] for event in events_of(self.device, "quiz_amend")], [2, 3])
        self.assertIsNone(quizlog.owed(self.device.home, record))
        # The finished correction sent once more is refused as what it is: already made.
        self.refused("E_ALREADY_AMENDED", at(65), self.quiz_id, AMEND)
        self.assertHealthy()

    def test_a_relabel_that_was_finished_is_not_waiting_either(self):
        interrupted_and_finished(self, self.device, at(50), self.quiz_id, RELABEL)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual(sorted(record["relabeled"]), ["q7"])
        self.assertIsNone(quizlog.owed(self.device.home, record))
        self.assertHealthy()
        self.device.amend(at(60), self.quiz_id, copy.deepcopy(AMEND))
        self.refused("E_ALREADY_AMENDED", at(65), self.quiz_id, RELABEL)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual([entry["command"] for entry in quizlog.entries(record)], ["record", "relabel", "amend"])
        self.assertHealthy()

    def test_a_change_interrupted_after_that_waits_for_its_own_file(self):
        # The first event names entry 2, which the log has; the second names entry 3, which
        # it does not have yet, and is the one that waits.
        interrupted_and_finished(self, self.device, at(50), self.quiz_id, AMEND)
        later = {"q3": dict(KEY_ERROR)}
        self.interrupted(at(60), self.quiz_id, later)
        waiting = quizlog.owed(self.device.home, record_of(self.device, self.quiz_id))
        self.assertEqual((waiting["key"], waiting["ids"], waiting["changes"]), ("amended", ["q3"], later))
        self.assertEqual(waiting["event"]["payload"]["log_n"], 3)
        self.refused("E_BAD_AMEND", at(62), self.quiz_id, RELABEL)
        reply = self.device.amend(at(65), self.quiz_id, copy.deepcopy(later))
        self.assertEqual(reply["saved_earlier"], iso(at(60)))
        self.assertEqual(len(events_of(self.device, "quiz_amend")), 2)
        self.assertHealthy()

    def test_a_change_nobody_finished_still_waits(self):
        # The control: the same event, and a log that does not reach its entry.
        self.interrupted(at(50), self.quiz_id, AMEND)
        waiting = quizlog.owed(self.device.home, record_of(self.device, self.quiz_id))
        self.assertEqual(waiting["ids"], ["q10"])
        self.assertFalse(self.doctor()["healthy"])


class ASittingWithAnInterruptedChangeThatWasFinished(ReplayCase):

    def test_it_is_replayed_whole(self):
        quiz_id = sit(self.mine, at(40), STANDARD, standard_quiz("FIN"), WRONG, JUDGMENTS)
        interrupted_and_finished(self, self.mine, at(50), quiz_id, AMEND)
        self.mine.amend(at(60), quiz_id, {"q3": dict(KEY_ERROR)})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz", "quiz"])
        record = record_of(self.mine, quiz_id)
        self.assertEqual(sorted(record["amended"]), ["q10", "q3"])
        self.assertEqual(record["score"]["correct"], 9)
        self.assertEqual([entry["n"] for entry in record["log"]], [1, 2, 3])
        self.assertHealthy()


# --- a correction carried in part is named once ------------------------------------------------------

class ACorrectionAddedInPartAndReplayedAgain(ReplayCase):
    """The other device corrected q9 one way; this device corrected q9 another way and q2 as
    well. The first replay adds q2 and names q9. When the same sitting comes back, everything
    it holds is in the record, and the learner must not be told that the correction could
    not be added."""

    def shared_quiz(self, log=True):
        """Give both devices one quiz; without `log`, with its log taken off the record."""
        self.quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("AGAIN"), ("q1", "q2"),
                           {"judgments": {"q8": {"score": 1.0}}})
        if not log:
            without_its_log(self.other, self.quiz_id)
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)

    def both_correct(self, theirs=None, mine=None):
        self.other.amend(at(40), self.quiz_id, theirs or {"q9": {"basis": "not_transfer"}})
        self.mine.amend(at(42), self.quiz_id, mine or {"q9": dict(REPEAT), "q2": dict(KEY_ERROR)})

    def amendments(self):
        return [event for event in read_events(self.mine.home) if event["type"] == "quiz_amend"]

    def assertNothingSaidTwice(self, reply):
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(reply["say"], "Nothing from that sitting needed adding: your record already had all of it.")
        self.assertEqual(len(self.amendments()), 2, "nothing was saved a second time")
        self.assertEqual(sorted(record_of(self.mine, self.quiz_id)["amended"]), ["q2", "q9"])

    def test_brought_back_from_its_sitting_file_it_is_already_there(self):
        self.shared_quiz()
        self.both_correct()
        aside = self.set_aside()
        first = self.replay(aside)
        self.assertIn("(except q9, which your other device had already corrected in another way", first["say"])
        sitting = replay.write_sitting_file(aside, os.path.join(self.tmp, "exports"))
        again = syncids.sync_path(self.mine.home, syncids.ASIDE_DIR, "2026-12-22T090000Z")
        replay.read_sitting_file(sitting["path"], again, home=self.mine.home)
        reply = self.replay(again, now=at(300))
        self.assertNothingSaidTwice(reply)
        self.assertEqual(reply["already"], 1)
        self.assertHealthy()

    def test_planned_afresh_after_its_progress_was_lost_it_is_already_there(self):
        self.shared_quiz()
        self.both_correct()
        aside = self.set_aside()
        self.replay(aside)
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        self.assertNothingSaidTwice(self.replay(aside))

    def test_a_shared_quiz_without_its_log_takes_a_correction_on_neither_device(self):
        # C165: a quiz an engine without the log had recorded was once corrected on both
        # devices and the correction carried in part. Now neither device corrects it, so
        # there is no correction to carry, in part or whole.
        self.shared_quiz(log=False)
        for device, when, changes in ((self.other, at(40), {"q9": {"basis": "not_transfer"}}),
                                      (self.mine, at(42), {"q9": dict(REPEAT), "q2": dict(KEY_ERROR)})):
            with self.assertRaises(EttaError) as caught:
                device.amend(when, self.quiz_id, changes)
            self.assertEqual(caught.exception.code, "E_AMEND_TOO_LATE", caught.exception.message)
        self.assertEqual(self.amendments(), [])
        self.mine.note(at(45), "a note, so that the sitting holds something")
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertNotIn("log", record_of(self.mine, self.quiz_id))

    def assertNamedAsDamaged(self, changes, what):
        """This device changes the shared quiz; the newer record's copy of it has lost its log.
        The replay names the change as not added, and says why in words that are true."""
        self.shared_quiz()
        without_its_log(self.other, self.quiz_id)
        self.mine.amend(at(42), self.quiz_id, copy.deepcopy(changes))
        before = record_of(self.other, self.quiz_id)
        reply = self.replay(self.set_aside())
        self.assertPlain(reply)
        self.assertEqual((reply["carried"], len(reply["not_carried"])), ([], 1), reply["say"])
        item = reply["not_carried"][0]
        self.assertTrue(item["text"].startswith(what), item["text"])
        self.assertNotIn("quizzed again", reply["say"])
        self.assertIn("was changed or damaged", item["text"])
        self.assertEqual(item["code"], "E_AMEND_TOO_LATE")
        self.assertIn(NO_LOG, item["detail"], "the engine's own message stays for the tutor")
        self.assertEqual(record_of(self.mine, self.quiz_id), before, "the record's copy is left as it was")
        self.assertEqual(events_of(self.mine, *CHANGE_TYPES), [])

    def test_a_correction_for_a_quiz_whose_copy_on_the_record_lost_its_log_is_named_for_what_it_is(self):
        # C165: `quiz amend` refuses a record without its log under the code it gives a quiz
        # that was quizzed again since. A replay words that code for the learner as "that
        # topic has been quizzed again since", which is not what happened here: only the
        # newer record's copy of the quiz was changed by hand. So the replay says that.
        self.assertNamedAsDamaged({"q2": dict(KEY_ERROR)}, "The correction to the quiz")

    def test_a_relabel_for_such_a_quiz_is_named_for_what_it_is_too(self):
        relabel = {"q1": {"basis": "relabel", "error_pattern": "sign_slip", "reason": "the work shows it"}}
        self.assertNamedAsDamaged(relabel, "The new label for a mistake on the quiz")

    def test_a_relabel_added_in_part_is_named_once_as_well(self):
        self.shared_quiz()
        label = {"basis": "relabel", "error_pattern": "order_of_operations", "reason": "the work shows it"}
        self.other.amend(at(40), self.quiz_id, {"q1": dict(label, error_pattern="misreads_the_question")})
        self.mine.amend(at(42), self.quiz_id, {"q1": dict(label), "q2": dict(label)})
        aside = self.set_aside()
        first = self.replay(aside)
        self.assertIn("(except q1, which your other device had already relabeled in another way", first["say"])
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        reply = self.replay(aside)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual(len([event for event in read_events(self.mine.home) if event["type"] == "quiz_relabel"]), 2)

    def test_a_correction_that_was_not_added_at_all_is_still_named_each_time(self):
        # Nothing of it was carried, so there is no replayed event to know it by, and it is
        # true each time that it could not be added.
        self.shared_quiz()
        self.both_correct(mine={"q9": dict(REPEAT)})
        aside = self.set_aside()
        for _turn in range(2):
            reply = self.replay(aside)
            self.assertEqual(reply["carried"], [])
            self.assertIn("could not be added: your other device had already corrected q9 of it in another way",
                          reply["say"])
            os.remove(os.path.join(aside, replay.REPLAY_FILE))

    def test_a_question_both_devices_corrected_alike_does_not_hide_the_one_they_did_not(self):
        # The other device itself corrected q2 the same way and q9 another way. No replay
        # carried anything, so the first and only account must still name q9.
        self.shared_quiz()
        self.both_correct(theirs={"q9": {"basis": "not_transfer"}, "q2": dict(KEY_ERROR)})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["carried"], [])
        self.assertEqual(reply["not_carried"][0]["code"], "E_ALREADY_AMENDED")
        self.assertIn("your other device had already corrected q9 of it in another way", reply["say"])


# --- a replayed change whose record file could not be written ------------------------------------------

class AReplayedChangeWhoseFileCouldNotBeWritten(ReplayCase):
    """`quiz amend` saves its event and then writes the quiz's record file. When that write
    fails in the middle of a replay, the replay stops with the folder's own error. The next
    call must finish the file, not count the step as done because its event is there."""

    def shared(self):
        """A quiz both devices hold: recorded before they parted. Returns its id."""
        quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("FILE"), WRONG, JUDGMENTS)
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)
        return quiz_id

    def stopped(self, aside):
        """Replay until the first change cannot write its record file. Returns the error."""
        with the_first_change_cannot_write_its_record():
            with self.assertRaises(EttaError) as caught:
                self.replay(aside)
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        return caught.exception

    def changes(self):
        return [event for event in read_events(self.mine.home) if event["type"] in CHANGE_TYPES]

    def test_the_next_call_finishes_the_file_and_says_what_was_added(self):
        for change, view, words in ((AMEND, "amended", "the correction to the "),
                                    (RELABEL, "relabeled", "the new label for a mistake on the ")):
            with self.subTest(view=view):
                ReplayCase.setUp(self)
                quiz_id = self.shared()
                self.mine.amend(at(45), quiz_id, copy.deepcopy(change))
                self.other.note(at(50), "Meanwhile, on the other device")
                aside = self.set_aside()
                self.stopped(aside)
                record = record_of(self.mine, quiz_id)
                self.assertEqual(len(self.changes()), 1, "the event is saved")
                self.assertFalse(record.get(view), "and the file is behind")
                self.assertIsNotNone(quizlog.owed(self.mine.home, record))
                reply = self.replay(aside)
                self.assertTrue(reply["done"])
                self.assertEqual(reply["not_carried"], [])
                self.assertEqual([item["part"] for item in reply["carried"]], [words + STANDARD_WORDS])
                self.assertEqual(reply["say"], "Added to your record: %s%s." % (words, STANDARD_WORDS))
                record = record_of(self.mine, quiz_id)
                self.assertEqual(sorted(record[view]), sorted(change))
                self.assertEqual([entry["n"] for entry in record["log"]], [1, 2])
                self.assertEqual(len(self.changes()), 1, "nothing was saved a second time")
                self.assertIn(store.quiz_record_path(quiz_id), reply["dirty"], "the file is named for the save")
                self.assertHealthy()

    def test_the_sittings_next_change_to_the_same_quiz_is_carried(self):
        quiz_id = sit(self.mine, at(40), STANDARD, standard_quiz("FILE"), WRONG, JUDGMENTS)
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        self.mine.amend(at(55), quiz_id, copy.deepcopy(RELABEL))
        record = record_of(self.mine, quiz_id)
        aside = self.set_aside()
        self.stopped(aside)
        reply = self.replay(aside)
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual([item["part"] for item in reply["carried"]],
                         ["the %s (7 of 10)" % STANDARD_WORDS, "the correction to the " + STANDARD_WORDS,
                          "the new label for a mistake on the " + STANDARD_WORDS])
        self.assertPlain(reply)
        self.assertEqual(record_of(self.mine, quiz_id), record, "as on the device that made the changes")
        self.assertEqual([event["type"] for event in self.changes()], ["quiz_amend", "quiz_relabel"])
        self.assertHealthy()

    def test_planned_afresh_the_change_is_not_dropped_as_already_there(self):
        quiz_id = self.shared()
        self.mine.amend(at(45), quiz_id, copy.deepcopy(AMEND))
        self.other.note(at(50), "Meanwhile, on the other device")
        aside = self.set_aside()
        self.stopped(aside)
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        reply = self.replay(aside)
        self.assertEqual([item["part"] for item in reply["carried"]], ["the correction to the " + STANDARD_WORDS])
        self.assertEqual(sorted(record_of(self.mine, quiz_id)["amended"]), ["q10"])
        self.assertEqual(len(self.changes()), 1)
        self.assertHealthy()

    def test_a_change_that_landed_whole_before_its_progress_was_kept_is_still_named(self):
        # The call ends after quiz amend returned and before the step was marked done. The
        # other device had corrected q9 another way, so the account names that as well.
        quiz_id = self.shared()
        self.other.amend(at(40), quiz_id, {"q9": {"basis": "not_transfer"}})
        self.mine.amend(at(45), quiz_id, {"q9": dict(REPEAT), "q10": dict(KEY_ERROR)})
        aside = self.set_aside()
        finish = replay._Replay._finish

        def ends_here(this, step, outcome, item):
            if step.get("action") == "quiz_amend":
                raise RuntimeError("the session ended here")
            return finish(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", ends_here):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        reply = self.replay(aside)
        part = ("the correction to the %s (except q9, which your other device had already corrected in another "
                "way; that correction is kept)" % STANDARD_WORDS)
        self.assertEqual([item["part"] for item in reply["carried"]], [part])
        self.assertEqual(reply["say"], "Added to your record: %s." % part)
        self.assertEqual(len(self.changes()), 2, "the other device's correction and the one replayed, once")
        self.assertHealthy()

    def test_a_change_that_must_wait_for_another_ones_file_is_named_in_the_learners_words(self):
        # The other device's own correction was saved without its file, and nobody finished
        # it. This device's relabel of the same quiz cannot be added until somebody does.
        quiz_id = self.shared()
        self.mine.amend(at(45), quiz_id, copy.deepcopy(RELABEL))
        interrupt(self, self.other, at(50), quiz_id, AMEND)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["carried"], [])
        item = reply["not_carried"][0]
        self.assertEqual(item["text"], "The new label for a mistake on the %s from December 21 could not be added: "
                                       "an earlier change to that quiz was not fully saved on this record, and has "
                                       "to be finished first." % STANDARD_WORDS)
        self.assertEqual(item["code"], "E_BAD_AMEND")
        self.assertEqual(reply["say"], item["text"])
        self.assertPlain(reply)
        for word in (quiz_id, "q-2026", "T15:", "Z)", "basis"):
            self.assertNotIn(word, reply["say"])
        # What the tutor needs in order to finish the earlier change is kept beside it.
        self.assertIn("A correction to %s was saved at %s (q10, basis key_error" % (quiz_id, iso(at(50))),
                      item["detail"])
        # Once it is finished, the relabel can be sent by hand.
        self.mine.amend(at(200), quiz_id, copy.deepcopy(AMEND))
        self.mine.amend(at(201), quiz_id, copy.deepcopy(RELABEL))
        self.assertHealthy()


# --- a sitting graded by an earlier checker ------------------------------------------------------

@contextlib.contextmanager
def the_checker_said(said):
    """The checker as an earlier engine had it, for the commands inside: `said` is {answer:
    the key's verdict then} ("correct", "incorrect" or "uncertain") for answers it read
    otherwise than the checker does now. Every other answer is checked as it is now."""
    now = grading.grade_objective

    def then(question, answer):
        result = now(question, answer)
        if result is not None and answer in said:
            result = dict(result, verdict=said[answer], score={"correct": 1.0, "incorrect": 0.0}.get(said[answer]))
        return result
    with mock.patch.object(grading, "grade_objective", then):
        yield


REVIEWED = "alg_002"        # completed, and due for review on the first day
REVIEW_WORDS = "review of Order of Operations"
TYPED_BACK = ("Compute 3*4+2^3", "20", "(3*4+2^3)")             # C412: 1.15.0 credited it by the key
NOT_ZERO = ("Calculate 7 minus 7", "0", "1 + 10^(-20) - 1")     # C431: and this
LONG_DECIMAL = ("Give the exact value of 1 divided by 3", "1/3", "0.33333333333")   # and 1.19.0 this
THE_KEYS_OWN = ("Compute 5 + (-3) - 5", "-3", "(-3)")           # C412: 1.15.0 sent it to the tutor
FIVE_OF_FIVE = {"correct": 5, "total": 5, "percent": 100}


class ASittingAnEarlierCheckerGraded(ReplayCase):
    """C412, C431: the checker was made stricter after 1.15.0 (a question typed back inside
    parentheses, a sum that is not 0, are now left to the tutor). A sitting graded before
    that holds an answer the key credited, so the tutor was never asked and sent nothing.
    Replayed onto the other device's record, the answer could not be credited again and no
    verdict was there to send: the whole sitting was named as not carried ("its grading
    could not be repeated exactly") and the learner was told to take it again."""

    def sat(self, case, said, judgments=None, others="b"):
        """This device sits a five-question review whose third answer the checker of the day
        read as `said`. Returns (quiz id, the lists `quiz submit` gave the tutor)."""
        prompt, key, answer = case
        quiz = [mc("EC one"), mc("EC two"), dict(fib(prompt), blanks=[key]), mc("EC four"),
                mc("EC five", transfer=True)]
        answers = {"answers": dict({"q%d" % n: others for n in (1, 2, 4, 5)}, q3=answer)}
        home = self.mine.home
        with the_checker_said({answer: said}):
            new = self.mine.command(at(40), lambda state: quizflow.new(home, state, CUR, REVIEWED, "review",
                                                                       copy.deepcopy(quiz), at(40)))
            lists = self.mine.command(at(41), lambda state: quizflow.submit(home, state, CUR, answers, at(41)))
            self.mine.command(at(42), lambda state: quizflow.record(home, state, CUR, copy.deepcopy(judgments),
                                                                    None, at(42)))
        return new["quiz_id"], lists

    def row(self):
        return store.row(store.load(self.mine.home), REVIEWED)

    def assertCarriedAsItWas(self, case):
        """The key credited the answer then and the checker now leaves it to the tutor: the
        sitting is replayed with the result, the record, the report and the row it had."""
        quiz_id, lists = self.sat(case, "correct")
        self.assertEqual((lists["auto_correct"], lists["to_verify"], lists["to_judge"]),
                         (["q1", "q2", "q3", "q4", "q5"], [], []), "the tutor was asked nothing")
        record, report, row = record_of(self.mine, quiz_id), report_of(self.mine, quiz_id), self.row()
        self.assertEqual((record["score"], record["passed"], record["log"][0]["judgments"]), (FIVE_OF_FIVE, True, {}))
        self.assertEqual(grading.grade_objective(record["questions"][2], case[2])["verdict"], "uncertain",
                         "the checker as it is now leaves it to the tutor")
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertPlain(reply)
        self.assertEqual([item["text"] for item in reply["carried"]],
                         ["The %s from December 21 was added (5 of 5)." % REVIEW_WORDS])
        self.assertEqual(reply["say"], "Added to your record: the %s (5 of 5)." % REVIEW_WORDS)
        # The other device did nothing meanwhile, so the replay must give the very same record.
        self.assertEqual(record_of(self.mine, quiz_id), record)
        self.assertEqual(report_of(self.mine, quiz_id), report)
        self.assertEqual(self.row(), row)
        self.assertEqual(record_of(self.mine, quiz_id)["log"][0]["judgments"], {}, "no judgment was made up")
        self.assertHealthy()
        return quiz_id

    def test_the_question_typed_back_in_parentheses_which_the_key_credited_then_is_carried(self):
        self.assertCarriedAsItWas(TYPED_BACK)

    def test_a_sum_that_is_not_zero_which_the_key_credited_then_is_carried(self):
        self.assertCarriedAsItWas(NOT_ZERO)

    def test_a_long_decimal_which_the_key_credited_then_is_carried(self):
        self.assertCarriedAsItWas(LONG_DECIMAL)

    def test_a_sitting_replayed_once_is_replayed_again_from_the_record_the_replay_wrote(self):
        # The replayed record says what the first one said: the key credited the answer and
        # nothing was sent. Set aside again on another day's conflict, it carries again.
        quiz_id = self.assertCarriedAsItWas(TYPED_BACK)
        self.assertEqual(quizlog.first_judgments(record_of(self.mine, quiz_id)),
                         {"judgments": {}, "key_credited": ["q3"]})

    def test_a_correction_made_since_is_carried_with_it(self):
        # The correction is of the very answer the key credited then: the tutor saw later
        # that the question repeated an earlier one, and set it aside.
        quiz_id, _lists = self.sat(TYPED_BACK, "correct")
        self.mine.amend(at(50), quiz_id, {"q3": dict(REPEAT)})
        record = record_of(self.mine, quiz_id)
        self.assertEqual(record["score"], {"correct": 4, "total": 4, "percent": 100})
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual([item["part"] for item in reply["carried"]],
                         ["the %s (5 of 5)" % REVIEW_WORDS, "the correction to the " + REVIEW_WORDS])
        self.assertEqual(record_of(self.mine, quiz_id), record)
        self.assertHealthy()

    def test_the_device_that_sat_it_is_not_behind_and_can_still_correct_it(self):
        # Nothing but a replay grades a recorded quiz again: on the device that holds the
        # sitting, `doctor`, `rebuild`, `quiz review` and a correction read the stored result.
        quiz_id, _lists = self.sat(TYPED_BACK, "correct", others="a")
        self.assertEqual(record_of(self.mine, quiz_id)["score"], {"correct": 1, "total": 5, "percent": 20})
        self.assertEqual(quizflow.records_behind(self.mine.home), [])
        self.assertHealthy()
        self.mine.amend(at(50), quiz_id, {"q1": dict(KEY_ERROR)})
        record = record_of(self.mine, quiz_id)
        self.assertEqual(record["score"], {"correct": 2, "total": 5, "percent": 40})
        self.assertEqual([(result["verdict"], result["overridden"]) for result in record["results"]][2],
                         ("correct", False))
        code, out = etta.run(["--home", self.mine.home, "--now", iso(at(60)), "quiz", "review", quiz_id])
        self.assertEqual((code, out["score"]), (0, record["score"]), out)
        self.assertEqual(quizflow.records_behind(self.mine.home), [])
        self.assertHealthy()

    def test_what_the_tutor_credited_then_and_the_key_credits_now_is_carried_as_it_was_sent(self):
        # The other way round: 1.15.0 took "(-3)" for the question typed back and asked the
        # tutor, who credited it. The checker now credits it by the key.
        sent = {"judgments": {"q3": {"verdict": "correct"}}}
        quiz_id, lists = self.sat(THE_KEYS_OWN, "uncertain", sent)
        self.assertEqual([item["id"] for item in lists["to_verify"] + lists["to_judge"]], ["q3"])
        record, report, row = record_of(self.mine, quiz_id), report_of(self.mine, quiz_id), self.row()
        self.assertEqual((record["score"], record["log"][0]["judgments"]), (FIVE_OF_FIVE, sent["judgments"]))
        self.assertEqual(grading.grade_objective(record["questions"][2], "(-3)")["verdict"], "correct")
        self.assertEqual(quizlog.first_judgments(record), sent, "nothing is named as credited then")
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual([item["text"] for item in reply["carried"]],
                         ["The %s from December 21 was added (5 of 5)." % REVIEW_WORDS])
        self.assertEqual((record_of(self.mine, quiz_id), report_of(self.mine, quiz_id), self.row()),
                         (record, report, row))
        self.assertHealthy()

    def test_an_answer_the_key_marked_wrong_then_is_not_credited_and_the_sitting_is_named(self):
        # Only the key's own credit is repeated. An answer the key marked wrong then, with
        # nothing sent, that the checker now leaves to the tutor still has no verdict.
        quiz_id, _lists = self.sat(TYPED_BACK, "incorrect")
        self.assertEqual(record_of(self.mine, quiz_id)["score"], {"correct": 4, "total": 5, "percent": 80})
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["not_carried"]), ["quiz"])
        self.assertEqual(reply["not_carried"][0]["text"],
                         "The %s from December 21 could not be added: its grading could not be repeated "
                         "exactly. You can take it again." % REVIEW_WORDS)
        self.assertKeptOnly(reply, quiz_id)

    def test_the_tutor_cannot_have_an_answer_credited_that_way(self):
        # What a replay sends beside the judgments is read in a replay alone. From the
        # tutor it is refused like anything else beside "judgments", and the answer the
        # checker leaves to the tutor still needs the tutor's verdict.
        home = self.mine.home
        quiz = [mc("EC one"), mc("EC two"), dict(fib(TYPED_BACK[0]), blanks=[TYPED_BACK[1]]), mc("EC four"),
                mc("EC five", transfer=True)]
        answers = {"answers": {"q1": "b", "q2": "b", "q3": TYPED_BACK[2], "q4": "b", "q5": "b"}}
        self.mine.command(at(40), lambda state: quizflow.new(home, state, CUR, REVIEWED, "review", quiz, at(40)))
        lists = self.mine.command(at(41), lambda state: quizflow.submit(home, state, CUR, answers, at(41)))
        self.assertEqual([item["id"] for item in lists["to_verify"] + lists["to_judge"]], ["q3"])
        for sent, code in (({"judgments": {}, "key_credited": ["q3"]}, "E_BAD_JUDGMENT"),
                           ({"key_credited": ["q3"]}, "E_UNKNOWN_QUESTION"),
                           ({"judgments": {}}, "E_MISSING_JUDGMENT")):
            with self.assertRaises(EttaError) as caught:
                self.mine.command(at(42), lambda state: quizflow.record(home, state, CUR, copy.deepcopy(sent),
                                                                        None, at(42)))
            self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertEqual(events_of(self.mine, "quiz_record"), [])


if __name__ == "__main__":
    unittest.main()
