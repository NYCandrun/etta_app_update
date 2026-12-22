"""The quiz correction log (docs/design/QUIZ-CORRECTIONS.md, section 6) and four faults fixed
with it.

A quiz record now keeps what the tutor sent, in order, under "log": the judgments of
`quiz record`, then the changes of each correction and each relabel. ettalib/quizlog.py is the
only code that writes it and reads it, and a replay on another device sends those same
commands again. What is checked here:

The promises of the design note
- a record an earlier engine wrote (stored in fixtures/quiz_before_log.json, made by the engine
  as it stood before the log) is never given a log, and a correction, a relabel, an interrupted
  correction and the replay of its sitting leave every file as that engine left it (but for one
  paragraph of the report, which no longer explains a key that was wrong: AStoredRecord);
- a record written now is the earlier record with "log" added, and its two change events are
  the earlier events with "log_n" and "changes" added: an engine that does not know those
  fields reads everything it read before;
- no reply gains a field.

What the log holds
- after quiz record, a correction and a relabel; that entries are only ever added; that a
  refused change adds none; and how a record another engine changed is read (the log misses
  a change, or is gone).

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
- an interrupted change that an engine without the log finished is not counted as waiting for
  its files for good: the next change to the quiz is accepted, and `doctor` is healthy;
- a correction carried in part is named once: when the same sitting is replayed again (from
  its sitting file, or after its progress file was lost) nothing is said to be not carried;
- a replayed correction or relabel whose record file could not be written is not counted as
  done: the next call finishes the file, says what was added, and carries the sitting's next
  change to the same quiz; and a change that must wait for another one's file is named in
  words for the learner, without a quiz id or a time.

Standard library only.
"""

import contextlib
import copy
import json
import os
import re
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
from ettalib import projects, quizflow, quizlog, replay, store, syncids  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_audit_quiz_b import unwritable  # noqa: E402
from test_quizflow_support import CUR, answers_for, choice_quiz, standard_quiz, with_set  # noqa: E402
from test_sync_replay import PID, RESULT, Device, ReplayCase, at, iso, read_events, take_newer  # noqa: E402

FIXTURE = os.path.join(_paths.FIXTURES_DIR, "quiz_before_log.json")
# Left out when two folders are compared file by file: the safety copies and the sync folder.
LEFT_OUT = ("state.json.bak", "backups/", ".etta-sync/")
# The two fields a change event gains when its quiz record has a log.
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

def stored():
    """The fixture: a learner's folder as the earlier engine wrote it, stage by stage."""
    with open(FIXTURE, encoding="utf-8") as handle:
        fixture = json.load(handle)
    # C314: the folder was saved under curriculum version 4. When the course's version goes
    # up, the engine writes a "the course changed" line before the first saved change, and
    # every file would differ from the stored one for a reason these tests are not about. So
    # the stored folder is read as one last saved with the present course: the number is
    # set in every file that carries it, and the state's checksum is worked out again.
    # C375: the folder was also saved in data format 1, which the engine no longer opens at
    # all. What these tests are about is a quiz record without a log, not the format's
    # number, so the stored folder is read as one of the present data format in the same way.
    # C376: and its events did not name the engine that wrote them, as every event now does.
    # Each stored event is given the field, where the present engine puts it, with the
    # present engine's own version, so that a folder written now can be compared with it.
    # C007: nor did its state name the folder or its events carry an origin. Both are given
    # as the present engine would have written them: the folder from the time the record was
    # started, and each event's origin from the folder, the event's seq and its time. An event
    # the stored replay wrote takes the origin of the event it repeats, and names the quiz it
    # repeats, as a replay now does.
    for files in fixture["stages"].values():
        for rel in files:
            files[rel] = as_saved_now(rel, files[rel])
    return fixture


def as_saved_now(rel, text):
    """A stored file with the curriculum version and the data format it was saved under
    replaced by the present ones."""
    text = re.sub(r'("curriculum":\s*\{\s*"id":\s*"%s",\s*"version":\s*)4\b' % C.CURRICULUM_ID,
                  lambda found: found.group(1) + str(C.CURRICULUM_VERSION), text)
    text = re.sub(r'("schema_version":\s*)1\b', lambda found: found.group(1) + str(C.SCHEMA_VERSION), text)
    if rel == "state.json":
        state = json.loads(text)
        assert text == json.dumps(state, sort_keys=True, indent=1, ensure_ascii=False) + "\n", "not as the engine writes it"
        state["folder"] = STORED_FOLDER
        state["checksum"] = store.checksum(state)
        text = json.dumps(state, sort_keys=True, indent=1, ensure_ascii=False) + "\n"
    if rel.startswith("history/"):
        text, lines = re.subn(r'(?m)^(\{"seq":\d+,"at":"[^"]*","date":"[^"]*",)("type":)',
                              lambda found: '%s"engine":%s,%s' % (found.group(1), json.dumps(C.SKILL_VERSION),
                                                                 found.group(2)), text)
        assert lines == text.count("\n"), "a stored event that does not start as an event does"
        text = "".join(with_origin(line) + "\n" for line in text.splitlines())
    return text


# The stored folder's record was started at 15:00:00 UTC on December 21, 2026 (its created_at).
STORED_FOLDER = "f20261221T150000Z"


def with_origin(line):
    """A stored history line with the origin the present engine would have given its event,
    after "engine", and with the folder's name in the first event's whole state. An event the
    stored replay wrote (it carries "replayed_from") repeats the stored event of the same
    sequence number, so it takes that event's origin, and names the quiz it repeats."""
    event = json.loads(line)
    assert json.dumps(event, ensure_ascii=False, separators=(",", ":")) == line, "not as the engine writes it"
    payload = event["payload"]
    first = payload.get("replayed_from") or event["at"]
    origin = "%s-%d-%s" % (STORED_FOLDER, event["seq"], first.replace("-", "").replace(":", ""))
    if "replayed_from" in payload:
        payload["replayed_quiz"] = payload["quiz_id"]
    if event.get("full"):
        event["patch"]["folder"] = STORED_FOLDER
    out = {}
    for key, value in event.items():
        out[key] = value
        if key == "engine":
            out["origin"] = origin
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def put(home, files):
    """Write {path: text} as a learner's folder."""
    for rel, text in files.items():
        path = os.path.join(home, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)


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
    """Take the two new fields off a change event's payload. Returns the names taken."""
    return sorted(name for name in EVENT_FIELDS if event["payload"].pop(name, None) is not None)


def as_the_earlier_engine_wrote(device, quiz_id):
    """Take everything the log added off a quiz: "log" off its record, and the two fields off
    its change events (AStoredRecord shows that this gives the earlier engine's own files)."""
    rewrite_record(device, quiz_id, lambda record: record.pop("log"))
    rewrite_events(device, without_event_fields)


def replay_onto(mine, other, now=None):
    """Set the sitting of `mine` aside, give its folder the record of `other`, and replay."""
    aside = syncids.sync_path(mine.home, syncids.ASIDE_DIR, "2026-12-21T200000Z")
    replay.set_aside(mine.home, replay.common_point(mine.home, other.home), aside, store_home=other.home)
    take_newer(mine, other)
    return replay.run(mine.home, aside, now or at(150), cur=CUR)


def plain(reply):
    """A reply as the command line prints it: through JSON and back."""
    return json.loads(json.dumps(reply))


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


# --- a record from before the log --------------------------------------------------------------

class AStoredRecord(OneDevice):
    """fixtures/quiz_before_log.json holds a folder as the earlier engine wrote it: before a
    quiz on alg_008, after quiz record (q3, q7 and q10 wrong), after a correction of q10, after
    a relabel of q7, and the correction's sitting replayed onto the record it started from. The
    same commands run here with the engine as it is now. One paragraph of the report is
    written differently now (see STALE_EXPLANATION)."""

    # C036: q10 was credited because its key was wrong. The earlier engine's report still
    # printed the explanation written with that key; the report now says the key was wrong
    # instead. That one paragraph is the only place where a file written now differs from the
    # stored one, so the stored reports are compared with it exchanged, and with nothing else
    # changed.
    STALE_EXPLANATION = "**Explanation:** KEY-EXPLANATION for OLD apply 10\n\n**Feedback:** The key was wrong."
    KEY_WAS_WRONG = quizflow.KEY_WAS_WRONG_LINE + "\n\n**Feedback:** The key was wrong."

    def setUp(self):
        OneDevice.setUp(self)
        self.stored = stored()
        self.stages = self.stored["stages"]
        self.quiz_id = self.stored["quiz_id"]
        self.record_path = store.quiz_record_path(self.quiz_id)
        self.history_path = "history/2026-12/2026-12-21.jsonl"
        report_path = self.record_path[:-len(".json")] + ".md"
        self.assertNotIn(self.STALE_EXPLANATION, self.stages["recorded"][report_path],
                         "before the correction q10 was wrong, and its explanation stands")
        for stage in ("amended", "relabeled", "replayed"):
            report = self.stages[stage][report_path]
            self.assertEqual(report.count(self.STALE_EXPLANATION), 1, stage)
            self.stages[stage][report_path] = report.replace(self.STALE_EXPLANATION, self.KEY_WAS_WRONG)
        # C301: the earlier engine's relabel also moved the mistake in the record's own copy of
        # the row ("after") and marked its entry "in_record", so that a later correction
        # could subtract that copy from the row. A relabel now leaves the copy as the last
        # grading wrote it and sets no mark, and the stored record is read that way.
        relabeled = json.loads(self.stages["relabeled"][self.record_path])
        self.assertIs(relabeled["relabeled"]["q7"].pop("in_record"), True)
        self.assertEqual(relabeled["after"]["mistakes"][0]["pattern"], "order_of_operations")
        relabeled["after"]["mistakes"] = json.loads(self.stages["amended"][self.record_path])["after"]["mistakes"]
        self.stages["relabeled"][self.record_path] = json.dumps(relabeled)

    def at_stage(self, name, stage):
        """A device whose folder is the stored one at `stage`."""
        home = os.path.join(self.tmp, name, "Etta")
        put(home, self.stages[stage])
        return Device(home)

    def assertEarlierPlusTheLog(self, now, then, commands):
        """`now` (a folder written by this engine) is `then` (the earlier engine's) with a log
        of `commands` in the quiz record and the two new fields in each change event, and with
        nothing else different in any file (C301: but for what each kept mistake now says of
        where it comes from, apart_from_the_sources)."""
        self.assertEqual(sorted(now), sorted(then))
        now, then = apart_from_the_sources(now), apart_from_the_sources(then)
        record = now[self.record_path]
        self.assertEqual([entry["command"] for entry in record.pop("log")], commands)
        self.assertEqual(record, then[self.record_path])
        events = now[self.history_path]
        for event in events:
            added = without_event_fields(event)
            self.assertEqual(added, ["changes", "log_n"] if event["type"] in CHANGE_TYPES else [], event["type"])
        self.assertEqual(events, then[self.history_path])
        for path in now:
            if path not in (self.record_path, self.history_path):
                self.assertEqual(now[path], then[path], path)

    def test_the_fixture_is_a_record_without_a_log(self):
        for stage in ("recorded", "amended", "relabeled", "replayed"):
            self.assertNotIn("log", json.loads(self.stages[stage][self.record_path]), stage)
            self.assertNotIn("log_n", self.stages[stage][self.history_path], stage)

    def test_a_correction_and_a_relabel_leave_every_file_as_the_earlier_engine_left_it(self):
        mine = self.at_stage("stored", "recorded")
        reply = mine.amend(at(50), self.quiz_id, copy.deepcopy(self.stored["amend"]))
        self.assertEqual(plain(reply), self.stored["replies"]["amend"])
        # C301: compared apart from the sources the mistakes kept by this correction name.
        self.assertEqual(apart_from_the_sources(folder(mine.home)), apart_from_the_sources(self.stages["amended"]))
        reply = mine.amend(at(55), self.quiz_id, copy.deepcopy(self.stored["relabel"]))
        self.assertEqual(plain(reply), self.stored["replies"]["relabel"])
        self.assertEqual(apart_from_the_sources(folder(mine.home)), apart_from_the_sources(self.stages["relabeled"]))
        self.assertNotIn("log", record_of(mine, self.quiz_id), "a record without a log is never given one")
        self.assertHealthy(mine)

    def test_an_interrupted_correction_of_it_is_finished_as_before(self):
        mine = self.at_stage("stored", "recorded")
        with unwritable(self.quiz_id + ".json"):
            self.refused("E_WRITE_FAILED", at(50), self.quiz_id, self.stored["amend"], device=mine)
        self.assertEqual(self.doctor(mine)["home"]["quiz_files_behind"]["count"], 1)
        self.refused("E_BAD_AMEND", at(60), self.quiz_id, {"q3": KEY_ERROR}, device=mine)
        reply = mine.amend(at(70), self.quiz_id, copy.deepcopy(self.stored["amend"]))
        self.assertEqual(reply["saved_earlier"], iso(at(50)))
        # C301: compared apart from the sources the mistakes kept by this correction name.
        self.assertEqual(apart_from_the_sources(folder(mine.home)), apart_from_the_sources(self.stages["amended"]))

    def test_a_record_written_now_is_the_earlier_record_with_the_log_added(self):
        mine = self.at_stage("fresh", "before")
        quiz_id = sit(mine, at(40), self.stored["concept"], standard_quiz("OLD"), tuple(self.stored["wrong"]),
                      self.stored["judgments"])
        self.assertEqual(quiz_id, self.quiz_id)
        self.assertEarlierPlusTheLog(folder(mine.home), self.stages["recorded"], ["record"])
        self.assertEqual(plain(mine.amend(at(50), quiz_id, copy.deepcopy(self.stored["amend"]))),
                         self.stored["replies"]["amend"], "no reply gains a field")
        self.assertEarlierPlusTheLog(folder(mine.home), self.stages["amended"], ["record", "amend"])
        self.assertEqual(plain(mine.amend(at(55), quiz_id, copy.deepcopy(self.stored["relabel"]))),
                         self.stored["replies"]["relabel"])
        self.assertEarlierPlusTheLog(folder(mine.home), self.stages["relabeled"], ["record", "amend", "relabel"])

    def test_the_replay_of_its_sitting_gives_what_the_earlier_engine_gave(self):
        other, mine = self.at_stage("other", "before"), self.at_stage("stored", "amended")
        reply = replay_onto(mine, other)
        self.assertEqual({key: plain(reply)[key] for key in self.stored["replies"]["replay"]},
                         self.stored["replies"]["replay"])
        # The replayed quiz is recorded by this engine, so its record has a log; all else is
        # what the earlier engine's replay wrote.
        self.assertEarlierPlusTheLog(folder(mine.home), self.stages["replayed"], ["record", "amend"])
        self.assertHealthy(mine)

    def test_its_commands_are_read_back_by_the_earlier_rules(self):
        record = json.loads(self.stages["relabeled"][self.record_path])
        entries = quizlog.entries(record)
        self.assertEqual([(entry["n"], entry["command"], entry["at"]) for entry in entries],
                         [(1, "record", iso(at(42))), (None, "amend", iso(at(50))), (None, "relabel", iso(at(55)))])
        self.assertNotIn("judgments", entries[0], "what was sent then was never stored, and is not made up")
        self.assertEqual(entries[1]["changes"], {"q10": {"basis": "key_error", "verdict": "correct",
                                                         "feedback": "The key was wrong."}})
        self.assertEqual(entries[2]["changes"], self.stored["relabel"])
        recorded = [json.loads(line) for line in self.stages["relabeled"][self.history_path].splitlines()
                    if json.loads(line)["type"] == "quiz_record"][0]
        first = quizlog.first_judgments(record, quizlog.patterns_in(recorded["payload"]))["judgments"]
        self.assertEqual(first["q7"], {"error_pattern": "sign_slip", "note": "dropped the minus sign"},
                         "a relabeled mistake is graded first under its first label and note")
        self.assertEqual(first["q10"], {"error_pattern": "misapplies_in_context", "feedback": "The key was wrong."},
                         "a corrected question's first note and feedback were never stored")
        self.assertEqual(first["q8"], {"score": 0.9, "feedback": "Clear reasoning."})

    def test_its_relabel_is_replayed_as_a_step_of_its_own(self):
        other, mine = self.at_stage("other", "before"), self.at_stage("stored", "relabeled")
        reply = replay_onto(mine, other)
        self.assertEqual(reply["not_carried"], [], reply["say"])
        self.assertEqual([item["part"] for item in reply["carried"]],
                         ["the %s (7 of 10)" % STANDARD_WORDS, "the correction to the " + STANDARD_WORDS,
                          "the new label for a mistake on the " + STANDARD_WORDS])
        # C301: the replayed record's kept mistakes name their sources; the stored one's do not.
        record = apart_from_the_sources({self.record_path: json.dumps(record_of(mine, self.quiz_id))})[self.record_path]
        then = json.loads(self.stages["relabeled"][self.record_path])
        self.assertEqual([entry["command"] for entry in record.pop("log")], ["record", "amend", "relabel"])
        self.assertEqual(record, then, "the replayed record is the first device's, the relabel included")
        self.assertEqual(report_of(mine, self.quiz_id),
                         self.stages["relabeled"][self.record_path[:-len(".json")] + ".md"])
        replayed = [event for event in mine.events() if "replayed_from" in event["payload"]]
        self.assertEqual([event["type"] for event in replayed],
                         ["quiz_new", "quiz_submit", "quiz_record", "quiz_amend", "quiz_relabel"])
        first = dict((entry["id"], entry.get("pattern")) for entry in replayed[2]["payload"]["questions"])
        self.assertEqual(first["q7"], "sign_slip", "the first grading is replayed under the first label")
        self.refused("E_ALREADY_AMENDED", at(200), self.quiz_id,
                     {"q7": {"basis": "relabel", "error_pattern": "a_third_label", "reason": "once is enough"}},
                     device=mine)
        self.assertHealthy(mine)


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


class ARecordAnotherEngineChanged(OneDevice):
    """An engine that does not know the log still reads and writes the record. Its `quiz amend`
    loads the record, changes it and saves the whole of it, so the log is kept but misses that
    change, and its event names no entry. Made here by hand from what this engine writes."""

    def setUp(self):
        OneDevice.setUp(self)
        self.quiz_id = sit(self.device, at(40), STANDARD, standard_quiz("MIX"), WRONG, JUDGMENTS)

    def test_a_change_the_log_misses_is_read_by_the_earlier_rules(self):
        self.device.amend(at(50), self.quiz_id, copy.deepcopy(AMEND))
        rewrite_record(self.device, self.quiz_id, lambda record: record["log"].pop())
        rewrite_events(self.device, without_event_fields)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual(len(record["log"]), 1)
        entries = quizlog.entries(record)
        self.assertEqual([(entry["n"], entry["command"]) for entry in entries], [(1, "record"), (None, "amend")])
        self.assertEqual(entries[1]["changes"], {"q10": {"basis": "key_error", "verdict": "correct",
                                                         "feedback": "The key was wrong."}})
        self.assertIsNone(quizlog.owed(self.device.home, record), "the file is not behind its history")
        self.assertHealthy()
        # The next change this engine makes takes the next place in the log itself.
        self.device.amend(at(55), self.quiz_id, copy.deepcopy(RELABEL))
        record = record_of(self.device, self.quiz_id)
        self.assertEqual([(entry["n"], entry["command"]) for entry in record["log"]], [(1, "record"), (2, "relabel")])
        self.assertEqual(events_of(self.device, "quiz_relabel")[-1]["payload"]["log_n"], 2)
        self.assertEqual([entry["command"] for entry in quizlog.entries(record)], ["record", "amend", "relabel"],
                         "in the order they were made")
        self.assertIsNone(quizlog.owed(self.device.home, record))
        self.refused("E_ALREADY_AMENDED", at(60), self.quiz_id, AMEND)

    def test_a_record_whose_log_is_gone_is_treated_as_one_that_never_had_it(self):
        self.device.amend(at(50), self.quiz_id, copy.deepcopy(AMEND))
        rewrite_record(self.device, self.quiz_id, lambda record: record.pop("log"))
        record = record_of(self.device, self.quiz_id)
        self.assertIsNone(quizlog.owed(self.device.home, record),
                          "an event that names an entry is compared by its questions when there is no log")
        self.device.amend(at(55), self.quiz_id, copy.deepcopy(RELABEL))
        record = record_of(self.device, self.quiz_id)
        self.assertNotIn("log", record, "and it is not given one")
        self.assertEqual(without_event_fields(events_of(self.device, "quiz_relabel")[-1]), [])
        self.assertEqual([entry["command"] for entry in quizlog.entries(record)], ["record", "amend", "relabel"])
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

    def left_out_replayed(self, judgments, change, log=True):
        """q1, a right answer the key should not have credited, is left out (by the judgments
        or by a correction), and the sitting is replayed. Returns the quiz id."""
        quiz_id = self.sat(judgments)
        if change:
            self.mine.amend(at(50), quiz_id, copy.deepcopy(change))
        if not log:
            as_the_earlier_engine_wrote(self.mine, quiz_id)
        record, report = record_of(self.mine, quiz_id), report_of(self.mine, quiz_id)
        self.assertEqual(record["score"], {"correct": 6, "total": 9, "percent": 67,
                                           "partial_credit": [{"question": 8, "score": 0.9, "counted": "right"}]})
        self.assertEqual(record["results"][0]["set_aside"], "invalid")
        self.assertIn("## Question 1 - Not counted (left out: the answer key was wrong)", report)
        self.carried()
        replayed = record_of(self.mine, quiz_id)
        if not log:
            replayed.pop("log")
        self.assertEqual(replayed, record)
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

    def test_the_same_holds_for_a_record_without_a_log(self):
        # C037: which basis added the mark is read from the reason (quizlog._first_marks),
        # so the replay does not put the mark into the first grading.
        self.left_out_replayed(JUDGMENTS, {"q1": {"basis": "invalid"}}, log=False)
        replayed = self.replayed()
        self.assertEqual(replayed[2]["payload"]["total"], 10)
        self.assertEqual(replayed[3]["payload"]["amended"]["q1"]["basis"], "invalid")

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

    def test_without_the_log_the_same_override_is_replayed_as_a_wrong_key(self):
        judgments = {"judgments": {"q8": {"score": 1.0}, "q6": {"override": "correct", "basis": "equivalent_answer"}}}
        quiz_id = self.sat(judgments, wrong=("q6",))
        as_the_earlier_engine_wrote(self.mine, quiz_id)
        self.carried()
        replayed = record_of(self.mine, quiz_id)
        self.assertEqual(replayed["log"][0]["judgments"]["q6"], {"override": "correct", "basis": "key_error"})
        self.assertEqual(replayed["score"]["correct"], 10, "the result is the same either way")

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

    def test_a_sitting_whose_log_is_gone_is_replayed_by_the_earlier_rules(self):
        quiz_id = self.sat()
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        self.mine.amend(at(55), quiz_id, copy.deepcopy(RELABEL))
        as_the_earlier_engine_wrote(self.mine, quiz_id)
        record = record_of(self.mine, quiz_id)
        reply = self.carried()
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz", "quiz"])
        replayed = record_of(self.mine, quiz_id)
        self.assertEqual([entry["command"] for entry in replayed.pop("log")], ["record", "amend", "relabel"])
        self.assertEqual(replayed, record)
        self.assertHealthy()

    def test_a_correction_the_log_misses_is_still_replayed(self):
        quiz_id = self.sat()
        self.mine.amend(at(50), quiz_id, copy.deepcopy(AMEND))
        rewrite_record(self.mine, quiz_id, lambda record: record["log"].pop())
        rewrite_events(self.mine, without_event_fields)
        reply = self.carried()
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz"])
        replayed = record_of(self.mine, quiz_id)
        self.assertEqual(replayed["amended"]["q10"]["basis"], "key_error")
        self.assertEqual(replayed["score"]["correct"], 8)
        self.assertEqual(replayed["log"][1]["changes"], {"q10": {"basis": "key_error", "verdict": "correct",
                                                                 "feedback": "The key was wrong."}})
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

    def test_the_same_holds_for_a_record_without_a_log(self):
        quiz_id = self.sat(when=at(14 * 60 + 10))
        as_the_earlier_engine_wrote(self.device, quiz_id)
        self.device.set(at(14 * 60 + 15), "utc_offset_minutes", -600)
        self.interrupted(at(14 * 60 + 20), quiz_id, AMEND)
        reply = self.device.amend(at(14 * 60 + 30), quiz_id, copy.deepcopy(AMEND))
        self.assertEqual(reply["saved_earlier"], iso(at(14 * 60 + 20)))
        self.assertEqual(len(self.amendments()), 1)
        self.assertNotIn("log", record_of(self.device, quiz_id))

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


# --- an interrupted change that an engine without the log finished ---------------------------------

def finished_by_an_engine_without_the_log(case, device, when, quiz_id, changes):
    """An interrupted change as an engine that does not know the log leaves it once it has
    finished it: the event names log entry 2, the record's views hold the change, and the
    log, saved whole as it was loaded, still has one entry. Made by letting this engine
    finish the change and taking the entry it added off the log again."""
    interrupt(case, device, when, quiz_id, changes)
    device.amend(when + timedelta(minutes=1), quiz_id, copy.deepcopy(changes))
    rewrite_record(device, quiz_id, lambda record: record["log"].pop())
    record = record_of(device, quiz_id)
    case.assertEqual(len(record["log"]), 1)
    event = events_of(device, *CHANGE_TYPES)[-1]
    case.assertEqual((event["payload"]["log_n"], event["payload"]["changes"]), (2, changes))


class AnInterruptedChangeAnotherEngineFinished(OneDevice):
    """This engine saves a change and cannot write the quiz's record file; an engine without
    the log is sent the same command and finishes it. This engine must not go on counting
    the file as behind: the same command sent again would be refused (the question is
    already changed), so nothing could ever get the quiz out of that state."""

    def setUp(self):
        OneDevice.setUp(self)
        self.quiz_id = sit(self.device, at(40), STANDARD, standard_quiz("FIN"), WRONG, JUDGMENTS)

    def test_a_correction_it_finished_is_not_waiting_and_the_next_change_is_accepted(self):
        finished_by_an_engine_without_the_log(self, self.device, at(50), self.quiz_id, AMEND)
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
        self.assertEqual([event["payload"]["log_n"] for event in events_of(self.device, "quiz_amend")], [2, 2])
        self.assertIsNone(quizlog.owed(self.device.home, record))
        # The finished correction sent once more is refused as what it is: already made.
        self.refused("E_ALREADY_AMENDED", at(65), self.quiz_id, AMEND)
        self.assertHealthy()

    def test_a_relabel_it_finished_is_not_waiting_either(self):
        finished_by_an_engine_without_the_log(self, self.device, at(50), self.quiz_id, RELABEL)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual(sorted(record["relabeled"]), ["q7"])
        self.assertIsNone(quizlog.owed(self.device.home, record))
        self.assertHealthy()
        self.device.amend(at(60), self.quiz_id, copy.deepcopy(AMEND))
        self.refused("E_ALREADY_AMENDED", at(65), self.quiz_id, RELABEL)
        record = record_of(self.device, self.quiz_id)
        self.assertEqual([entry["command"] for entry in quizlog.entries(record)], ["record", "relabel", "amend"])
        self.assertHealthy()

    def test_a_change_interrupted_after_that_still_waits_for_its_own_file(self):
        # Two events now name entry 2 of a log that has one entry. The first is shown by the
        # record's view; the second is the one that waits.
        finished_by_an_engine_without_the_log(self, self.device, at(50), self.quiz_id, AMEND)
        later = {"q3": dict(KEY_ERROR)}
        self.interrupted(at(60), self.quiz_id, later)
        waiting = quizlog.owed(self.device.home, record_of(self.device, self.quiz_id))
        self.assertEqual((waiting["key"], waiting["ids"], waiting["changes"]), ("amended", ["q3"], later))
        self.assertEqual(waiting["event"]["payload"]["log_n"], 2)
        self.refused("E_BAD_AMEND", at(62), self.quiz_id, RELABEL)
        reply = self.device.amend(at(65), self.quiz_id, copy.deepcopy(later))
        self.assertEqual(reply["saved_earlier"], iso(at(60)))
        self.assertEqual(len(events_of(self.device, "quiz_amend")), 2)
        self.assertHealthy()

    def test_a_change_nobody_finished_still_waits(self):
        # The control: the same event and the same log, but the view does not hold the question.
        self.interrupted(at(50), self.quiz_id, AMEND)
        waiting = quizlog.owed(self.device.home, record_of(self.device, self.quiz_id))
        self.assertEqual(waiting["ids"], ["q10"])
        self.assertFalse(self.doctor()["healthy"])


class ASittingAnotherEngineHadAHandIn(ReplayCase):

    def test_it_is_replayed_whole(self):
        quiz_id = sit(self.mine, at(40), STANDARD, standard_quiz("FIN"), WRONG, JUDGMENTS)
        finished_by_an_engine_without_the_log(self, self.mine, at(50), quiz_id, AMEND)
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

    def shared_quiz(self, earlier_engine=False):
        """Give both devices one quiz; with `earlier_engine`, as an engine without the log
        recorded it."""
        self.quiz_id = sit(self.other, at(31), STANDARD, standard_quiz("AGAIN"), ("q1", "q2"),
                           {"judgments": {"q8": {"score": 1.0}}})
        if earlier_engine:
            as_the_earlier_engine_wrote(self.other, self.quiz_id)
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

    def test_the_same_holds_for_a_quiz_an_engine_without_the_log_recorded(self):
        self.shared_quiz(earlier_engine=True)
        self.both_correct()
        self.assertNotIn("changes", self.amendments()[-1]["payload"])
        aside = self.set_aside()
        first = self.replay(aside)
        self.assertIn("(except q9, which your other device had already corrected in another way", first["say"])
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        self.assertNothingSaidTwice(self.replay(aside))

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


if __name__ == "__main__":
    unittest.main()
