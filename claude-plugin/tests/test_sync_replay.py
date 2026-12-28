"""Replay of a set-aside sitting onto the newer record (replay.py), tested on folders without a store.

Two copies of one learner's folder stand for two devices that share a history up to a point. The other
device studies and saves first. This device's sitting is set aside, its folder takes the newer record's
files, and replay.run puts the sitting on top. Files a command writes are given the command's time.
"""

import contextlib
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants as C  # noqa: E402
from ettalib import (clock, lessons, projects, quizflow, quizlog, replay, replayaside, requestlist,  # noqa: E402
                     session, store, syncids)
from ettalib.errors import EttaError  # noqa: E402

from test_typed_support import ArgumentWatch  # noqa: E402
from test_quizflow_support import (CUR, answers_for, choice_quiz, completed_row,  # noqa: E402
                                   judgments_for, sheet, standard_quiz, with_set)

START = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)    # 10:00 on a Monday, learner's time
SETTINGS = {"utc_offset_minutes": -300}
LEARNER = {"name": "Ada", "target": "astrophysics"}
PID = "alg_proj_01"                               # needs alg_001 and alg_002
RESULT = {"score": 82, "summary": "A clear model.", "strengths": ["Every step is justified"],
          "improvements": ["Label the axes"], "next_steps": ["Try a steeper line"], "corrections": [],
          "patterns": [{"concept_id": "alg_002", "pattern": "sign_error", "note": "one slip"}],
          "files": ["model.txt"]}
# Completed concepts due for review on the first day. The plan offers four of them as a mixed review
# (alg_004, alg_006, alg_007, alg_019) and the other five as plain reviews.
DUE = ("alg_001", "alg_002", "alg_003", "alg_004", "alg_005", "alg_006", "alg_007", "alg_019", "trig_001")
PLAIN = ("alg_001", "alg_002", "alg_003", "alg_005", "trig_001")
NANOSECONDS = 10 ** 9


def at(minutes):
    return START + timedelta(minutes=minutes)


def iso(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def ns(when):
    return int(when.timestamp()) * NANOSECONDS


def review_quiz(tag, transfers=1):
    return choice_quiz(tag, 5, transfers=transfers)


def read_events(home):
    events = []
    for path in store.history_paths(home):
        events.extend(store.events_in(path))
    return sorted(events, key=lambda event: event["seq"])


def history_lines(home):
    lines = []
    for path in store.history_paths(home):
        with open(path, "rb") as handle:
            for raw in handle:
                raw = raw.rstrip(b"\r\n")
                if raw.strip():
                    lines.append((json.loads(raw.decode("utf-8"))["seq"], raw))
    return [raw for _seq, raw in sorted(lines, key=lambda line: line[0])]


class Device(object):
    """One copy of the learner's folder. Each command loads the record afresh, as a separate run of
    etta.py would, and the files it writes are given its time."""

    def __init__(self, home):
        self.home = home

    def path(self, rel):
        return os.path.join(self.home, *rel.split("/"))

    def stamp(self, paths, when):
        for rel in paths:
            if os.path.isfile(self.path(rel)):
                os.utime(self.path(rel), ns=(ns(when), ns(when)))

    def command(self, when, call):
        out = call(store.load(self.home))
        self.stamp(out.get("dirty") or [], when)
        return out

    def init(self, when):
        state = store.init_home(self.home, dict(SETTINGS), dict(LEARNER), when)
        self.stamp(state["_dirty"], when)

    def ready(self, when, due=DUE):
        """Onboarding finished; alg_001, alg_002 and every concept in `due` completed, the ones in
        `due` due for review on the first day."""
        def call(state):
            state["onboarding"] = {"complete": True, "placement": None}
            for cid in set(("alg_001", "alg_002")) | set(due):
                row = store.row(state, cid)
                row.update(completed_row(last_attempt="2026-12-14", last_correct="2026-12-14", interval=7,
                                         due="2026-12-21" if cid in due else "2026-12-28"))
                store.set_row(state, cid, row)
            return store.commit(self.home, state, "test_setup", {}, when)
        return self.command(when, call)

    def quiz(self, when, cid, quiz, kind="standard", wrong=(), felt=None, record=True, answer=True):
        """A whole quiz, a minute between steps; without `record` it is left in progress (answered
        unless `answer` is false). Returns the quiz id."""
        out = self.command(when, lambda state: quizflow.new(self.home, state, CUR, cid, kind, copy.deepcopy(quiz), when))
        if answer:
            later = when + timedelta(minutes=1)
            self.command(later, lambda state: quizflow.submit(self.home, state, CUR, answers_for(quiz, wrong), later))
        if record:
            last = when + timedelta(minutes=2)
            self.command(last, lambda state: quizflow.record(self.home, state, CUR, judgments_for(quiz, wrong),
                                                             felt, last))
        return out["quiz_id"]

    def sheet(self, when, tag, kind="mixed", wrong=()):
        """A mixed or milestone review. Returns (quiz id, concepts)."""
        planned = self.command(when, lambda state: quizflow.plan(self.home, state, CUR, kind, when))
        concepts = [entry["id"] for entry in planned["concepts"]]
        quiz = sheet(tag, concepts, 3)
        return self.quiz(when, None, quiz, kind=kind, wrong=wrong), concepts

    def lesson(self, when, cid, notes, rungs=1, worked="analogy"):
        self.command(when, lambda state: lessons.start(self.home, state, CUR, cid, when))
        done = when + timedelta(minutes=5)
        return self.command(done, lambda state: lessons.done(self.home, state, CUR, cid, done, rungs=rungs,
                                                             worked=worked, notes_text=notes))

    def correct(self, when, cid, notes):
        """`lesson notes`: a finished lesson's page replaced with a corrected one."""
        return self.command(when, lambda state: lessons.rewrite_notes(self.home, state, CUR, cid, when, notes))

    def note(self, when, text):
        return self.command(when, lambda state: lessons.add_note(self.home, state, text, when))

    def set(self, when, key, value):
        """The real `set` command, run in this process. A list goes in a file."""
        words = [str(value)]
        if isinstance(value, list):
            words = ["--file", os.path.join(os.path.dirname(self.home), "set-%s.json" % key)]
            with open(words[1], "w", encoding="utf-8") as handle:
                json.dump(value, handle)
        code, out = etta.run(["--home", self.home, "--now", iso(when), "set", key] + words)
        assert code == 0, out
        self.stamp(out.get("dirty") or [], when)
        return out

    def project(self, when, work="My model of a line.\n"):
        self.write("projects/%s/model.txt" % PID, work, when - timedelta(minutes=1))
        return self.command(when, lambda state: projects.record(self.home, state, CUR, PID,
                                                                copy.deepcopy(RESULT), when))

    def amend(self, when, quiz_id, changes):
        return self.command(when, lambda state: quizflow.amend(self.home, state, CUR, quiz_id, changes, when))

    def event(self, when, kind, payload):
        """An event of a kind the replay names and does not replay (placement, import ...)."""
        return self.command(when, lambda state: store.commit(self.home, state, kind, payload, when))

    def write(self, rel, text, when):
        store.write_text(self.home, rel, text)
        self.stamp([rel], when)

    def copy_to(self, home):
        shutil.copytree(self.home, home, copy_function=shutil.copy2)
        return Device(home)

    def events(self):
        return read_events(self.home)

    def last_seq(self):
        return self.events()[-1]["seq"]

    def state(self):
        return store.load(self.home)


@contextlib.contextmanager
def on_device(device, name):
    """Run the commands inside as a device linked to the shared record under the id `name`.

    Two unlinked copies of one folder write the same event origin when they save the same sequence
    number in the same second; the device id keeps the origins apart."""
    path = syncids.sync_path(device.home, syncids.LINK_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"app": "Etta", "kind": "sync-link", "device": name}, handle)
    try:
        yield device
    finally:
        os.remove(path)


def take_newer(mine, newer):
    """What the sync load does once a sitting is set aside: the folder's carried files are replaced
    by the newer record's, and its .etta-sync/ stays."""
    for name in os.listdir(mine.home):
        if name == syncids.SYNC_DIR:
            continue
        path = os.path.join(mine.home, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    for name in os.listdir(newer.home):
        if name == syncids.SYNC_DIR:
            continue
        source, target = os.path.join(newer.home, name), os.path.join(mine.home, name)
        if os.path.isdir(source):
            shutil.copytree(source, target, copy_function=shutil.copy2)
        else:
            shutil.copy2(source, target)


class ReplayCase(unittest.TestCase):
    """Two devices sharing a history up to `self.point`. `self.other` saves first, so its folder is the
    newer record; `self.mine` is the device whose sitting is set aside and replayed."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-sync-replay-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-21T18:00:00Z"
        self.addCleanup(self._restore_now, previous)
        self.other = Device(os.path.join(self.tmp, "other", "Etta"))
        self.other.init(at(0))
        self.other.ready(at(1))
        self.other.note(at(30), "Likes worked examples")
        self.point = self.other.last_seq()
        self.mine = self.other.copy_to(os.path.join(self.tmp, "mine", "Etta"))

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def set_aside(self, name="2026-12-21T200000Z", point=None):
        """Set this device's sitting aside, then take the newer record. Returns the set-aside folder."""
        aside = syncids.sync_path(self.mine.home, syncids.ASIDE_DIR, name)
        if point is None:
            point = replay.common_point(self.mine.home, self.other.home)
        replay.set_aside(self.mine.home, point, aside, store_home=self.other.home)
        take_newer(self.mine, self.other)
        self.newest_seq = self.other.last_seq()
        return aside

    def brought_back(self, aside, name="2026-12-22T090000Z"):
        """The sitting written to a file and read back into a new set-aside folder, as when it is
        brought in a second time."""
        sitting = replay.write_sitting_file(aside, os.path.join(self.tmp, "exports"))
        again = syncids.sync_path(self.mine.home, syncids.ASIDE_DIR, name)
        replay.read_sitting_file(sitting["path"], again, home=self.mine.home)
        return again

    def replay(self, aside, now=None, **options):
        return replay.run(self.mine.home, aside, now or at(150), cur=CUR, **options)

    def replayed(self, home=None):
        return [event for event in read_events(home or self.mine.home)
                if "replayed_from" in (event.get("payload") or {})]

    def assertHealthy(self, home=None):
        """doctor is healthy, and rebuild finds the history and the snapshot identical."""
        home = home or self.mine.home
        code, out = etta.run(["--home", home, "--now", iso(at(600)), "doctor"])
        self.assertEqual(code, 0, out)
        self.assertTrue(out["healthy"], out.get("home"))
        code, out = etta.run(["--home", home, "--now", iso(at(600)), "rebuild"])
        self.assertEqual(code, 0, out)
        self.assertTrue(out["identical"], out)

    def assertNewerKept(self, newer_lines):
        self.assertEqual(history_lines(self.mine.home)[:len(newer_lines)], newer_lines)

    def assertPlain(self, reply):
        texts = [reply["say"]] + [item["text"] for item in reply["carried"] + reply["not_carried"]]
        for text in texts:
            self.assertNotIn("E_", text)
            for word in ("quiz_record", "lesson_done", "replayed_from", "None", "{"):
                self.assertNotIn(word, text)

    def kinds(self, items):
        return [item["kind"] for item in items]

    def assertKeptOnly(self, reply, quiz_id):
        """Nothing was carried but the record and report of a quiz that could not be added."""
        self.assertEqual(self.kinds(reply["carried"]), ["files"])
        folder = "quizzes/%s-%s/" % (quiz_id[2:6], quiz_id[6:8])
        self.assertEqual(sorted(reply["carried"][0]["paths"]), [folder + quiz_id + ".json", folder + quiz_id + ".md"])
        self.assertEqual([event for event in read_events(self.mine.home) if event["seq"] > self.newest_seq], [])


# --- two devices on one day ------------------------------------------------------------------------

class TwoDevicesOneDayTest(ReplayCase):
    def setUp(self):
        ReplayCase.setUp(self)
        other, mine = self.other, self.mine
        other.sheet(at(40), "OM")
        other.lesson(at(55), "alg_020", "Slopes of lines.")
        other.note(at(70), "Asks for diagrams")
        other.set(at(75), "daily_goal_minutes", 45)
        self.newer_lines = history_lines(other.home)
        self.newer_state = other.state()

        self.review = mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        self.mixed, self.mixed_concepts = mine.sheet(at(42), "MM")
        self.lesson = mine.lesson(at(50), "alg_008", "Two equations, one point where they meet.")
        self.standard = mine.quiz(at(60), "alg_008", standard_quiz("MS"), felt="hard")
        mine.note(at(66), "Prefers short sessions")
        mine.set(at(80), "daily_goal_minutes", 30)
        mine.set(at(81), "days_per_week", 4)
        self.project = mine.project(at(85))
        mine.write("charts/slope-field.svg", "<svg>slope</svg>\n", at(88))
        self.pending = mine.quiz(at(90), "alg_003", review_quiz("MP"), kind="review", record=False)
        self.mine_events = [event for event in mine.events() if event["seq"] > self.point]
        self.aside = self.set_aside()
        self.reply = self.replay(self.aside, now=at(120))

    def test_everything_but_the_mixed_review_is_carried_and_the_mixed_review_is_named(self):
        reply = self.reply
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]),
                         ["quiz", "lesson", "quiz", "note", "setting", "setting", "project", "quiz in progress",
                          "files"])
        self.assertEqual(len(reply["not_carried"]), 1)
        mixed = reply["not_carried"][0]
        self.assertEqual((mixed["kind"], mixed["quiz_id"]), ("quiz", self.mixed))
        self.assertEqual(mixed["code"], "E_NOT_ENOUGH_DUE")
        self.assertIn("mixed review of %d topics" % len(self.mixed_concepts), mixed["text"])
        self.assertIn("You can take it again", mixed["text"])
        self.assertEqual(reply["already"], 0)
        self.assertEqual(reply["events"], len(self.mine_events))
        self.assertTrue(reply["point_in_folder"])
        self.assertIsNone(reply["moved"], "the same day: nothing moved to another date")
        self.assertPlain(reply)
        say = reply["say"]
        self.assertTrue(say.startswith("Added to your record: the review of Real Number System (5 of 5), "
                                       "the lesson on "), say)
        self.assertIn('the note "Prefers short sessions"', say)
        self.assertIn("your daily study goal set to 30 minutes (it was changed on both devices", say)
        self.assertIn("the review of your project", say)
        self.assertIn("(82 out of 100)", say)
        self.assertIn("you were in the middle of (open again, with your answers in)", say)
        self.assertIn(mixed["text"], say)

    def test_the_newer_record_is_kept_and_every_replayed_event_follows_it_in_order(self):
        self.assertNewerKept(self.newer_lines)
        events = read_events(self.mine.home)
        newer_last = json.loads(self.newer_lines[-1].decode("utf-8"))
        replayed = [event for event in events if event["seq"] > newer_last["seq"]]
        self.assertTrue(replayed)
        previous = store.clock.parse_iso(newer_last["at"])
        for event in replayed:
            origin = event["payload"].get("replayed_from")
            self.assertTrue(origin, event)
            when = store.clock.parse_iso(event["at"])
            self.assertGreaterEqual(when, store.clock.parse_iso(origin), "never before its own time")
            self.assertGreaterEqual(when - previous, timedelta(seconds=C.REPLAY_GAP_SECONDS),
                                    "at least a minute after the event before it")
            previous = when
        # Stamped at the later of the original time and a minute after the newest event.
        first = replayed[0]
        self.assertEqual(first["at"], iso(at(76)))
        self.assertEqual(first["payload"]["replayed_from"], iso(at(35)))
        # The quiz in progress began after everything else, so it keeps its own time.
        pending_new = [event for event in replayed if event["type"] == "quiz_new"][-1]
        self.assertEqual(pending_new["at"], iso(at(90)))
        self.assertEqual(pending_new["payload"]["replayed_from"], iso(at(90)))
        self.assertEqual([event["payload"]["replayed_from"] for event in replayed],
                         sorted(event["payload"]["replayed_from"] for event in replayed),
                         "replayed in their original order")

    def test_the_replayed_record_holds_both_devices_work(self):
        state = store.load(self.mine.home)
        notes = [note["text"] for note in state["learner"]["notes"]]
        for text in ("Prefers short sessions", "Asks for diagrams", "Likes worked examples"):
            self.assertIn(text, notes)
        self.assertEqual(state["settings"]["daily_goal_minutes"], 30, "this device's change was the later one")
        self.assertEqual(state["settings"]["days_per_week"], 4)
        self.assertTrue(store.row(state, "alg_008")["lesson_done"])
        self.assertEqual(store.row(state, "alg_008")["attempts"], 1)
        self.assertTrue(store.row(state, "alg_020")["lesson_done"], "the other device's lesson stays")
        self.assertEqual(state["projects"][PID]["attempts"], 1)
        self.assertEqual(state["projects"][PID]["status"], "passed")
        self.assertEqual(store.row(state, "alg_001")["attempts"], 3, "the review of alg_001 counted")
        for cid in self.mixed_concepts:
            self.assertEqual(store.row(state, cid)["attempts"], 3, "only the other device's mixed review counted")
        mine = store.load_quiz_record(self.mine.home, store.row(state, "alg_008")["last_quiz"])
        self.assertEqual(mine["felt"], "hard", "how the quiz felt is carried")
        self.assertEqual(mine["score"], {"correct": 10, "total": 10, "percent": 100})

    def test_the_quiz_in_progress_is_open_again_with_its_answers(self):
        pending = store.read_pending(self.mine.home)
        self.assertEqual(self.reply["pending_quiz"]["quiz_id"], pending["quiz_id"])
        self.assertTrue(self.reply["pending_quiz"]["answered"])
        self.assertEqual(self.reply["pending_quiz"]["was"], self.pending)
        self.assertEqual(pending["concept"], "alg_003")
        quiz = review_quiz("MP")
        self.assertEqual(pending["answers"], answers_for(quiz)["answers"])
        status = quizflow.status(self.mine.home, store.load(self.mine.home), at(121))
        self.assertEqual(status["phase"], "awaiting_judgment")
        out = quizflow.record(self.mine.home, store.load(self.mine.home), CUR, judgments_for(quiz), None, at(122))
        self.assertEqual(out["score"]["correct"], 5, "the tutor can mark it as usual")

    def test_files_the_newer_record_lacks_are_copied_and_quiz_files_are_not_doubled(self):
        chart = self.mine.path("charts/slope-field.svg")
        self.assertTrue(os.path.isfile(chart))
        self.assertEqual(os.stat(chart).st_mtime_ns, ns(at(88)), "copied with its own modification time")
        self.assertTrue(os.path.isfile(self.mine.path("projects/%s/model.txt" % PID)))
        files = self.reply["carried"][-1]
        self.assertIn("charts/slope-field.svg", files["paths"])
        self.assertIn("projects/%s/model.txt" % PID, files["paths"])
        month = "quizzes/2026-12/"
        for quiz_id in (self.review, self.standard, self.pending):
            self.assertFalse(os.path.exists(self.mine.path(month + quiz_id + ".json")),
                             "a carried quiz is in the record under its new id only")
            self.assertFalse(os.path.exists(self.mine.path(month + quiz_id + ".md")))
        self.assertTrue(os.path.isfile(self.mine.path(month + self.mixed + ".md")),
                        "the mixed review that was not carried keeps its report")
        evaluation = self.project["evaluation_path"]
        self.assertTrue(os.path.isfile(self.mine.path(evaluation)), "the replayed review writes its own files")
        feedback = [name for name in os.listdir(self.mine.path("projects/" + PID)) if name.startswith("feedback-")]
        self.assertEqual(len(feedback), 1, "no second copy of the feedback")

    def test_xp_is_worked_out_by_the_engine_and_the_lesson_earns_its_xp_once(self):
        lesson_done = [event for event in self.replayed() if event["type"] == "lesson_done"]
        self.assertEqual(len(lesson_done), 1)
        self.assertEqual(lesson_done[0]["payload"]["xp"], C.LESSON_XP)
        state = store.load(self.mine.home)
        self.assertGreater(state["xp"]["total"], self.newer_state["xp"]["total"])
        self.assertIn("l", store.row(state, "alg_008")["awards"])

    def test_the_replay_leaves_the_set_aside_copy_whole_and_keeps_its_progress_beside_it(self):
        replayaside.read_aside(self.aside)        # still checks out
        with open(os.path.join(self.aside, replay.REPLAY_FILE), encoding="utf-8") as handle:
            progress = json.load(handle)
        self.assertTrue(progress["done"])
        self.assertEqual(progress["kind"], replay.REPLAY_KIND)
        self.assertEqual(self.reply["replay_file"], os.path.join(self.aside, replay.REPLAY_FILE))
        self.assertTrue(all(step["status"] == "done" for step in progress["steps"]))

    def test_a_second_run_changes_nothing_and_reports_the_same(self):
        lines = history_lines(self.mine.home)
        again = self.replay(self.aside, now=at(200))
        self.assertEqual(history_lines(self.mine.home), lines)
        self.assertEqual(again["carried"], self.reply["carried"])
        self.assertEqual(again["say"], self.reply["say"])

    def test_dirty_lists_the_files_written(self):
        for path in self.reply["dirty"]:
            self.assertTrue(os.path.isfile(self.mine.path(path)), path)
        self.assertIn("state.json", self.reply["dirty"])
        self.assertIn("charts/slope-field.svg", self.reply["dirty"])

    def test_doctor_is_healthy_and_rebuild_identical(self):
        self.assertHealthy()


# --- the prototype's two-device scenario -------------------------------------------------------------

class PrototypeScenarioTest(ReplayCase):
    def test_six_quizzes_and_the_lesson_are_carried_and_the_mixed_review_is_named(self):
        other, mine = self.other, self.mine
        other.sheet(at(35), "OM")
        for number, cid in enumerate(PLAIN):
            other.quiz(at(50 + 5 * number), cid, review_quiz("OR%d" % number), kind="review")
        other.lesson(at(80), "alg_020", "Slopes.")
        other.quiz(at(90), "alg_020", standard_quiz("OS"))
        before = other.state()
        newer_lines = history_lines(other.home)

        mixed, _concepts = mine.sheet(at(32), "MM")
        scores = {}
        for number, cid in enumerate(PLAIN):
            wrong = ("q1", "q2", "q3") if cid == "trig_001" else ()
            mine.quiz(at(45 + 5 * number), cid, with_set(review_quiz("MR%d" % number), 50), kind="review",
                      wrong=wrong)
            scores[cid] = 2 if wrong else 5
        mine.quiz(at(72), "trig_001", choice_quiz("MRT", 4, transfers=0), kind="retry")
        mine.lesson(at(78), "alg_008", "Where two lines meet.")
        aside = self.set_aside()
        reply = self.replay(aside, now=at(130))

        self.assertTrue(reply["done"])
        quizzes = [item for item in reply["carried"] if item["kind"] == "quiz"]
        self.assertEqual(len(quizzes), 6, [item["text"] for item in quizzes])
        self.assertEqual([item["kind"] for item in reply["carried"]].count("lesson"), 1)
        self.assertEqual([(item["kind"], item["quiz_id"], item["code"]) for item in reply["not_carried"]],
                         [("quiz", mixed, "E_NOT_ENOUGH_DUE")])
        for item, cid in zip(quizzes, PLAIN):
            self.assertIn("(%d of 5)" % scores[cid], item["text"], "the same score as on the device")
        self.assertIn("(4 of 4)", quizzes[-1]["text"])
        self.assertNewerKept(newer_lines)

        state = store.load(self.mine.home)
        for cid in PLAIN:
            self.assertEqual(store.row(state, cid)["attempts"], store.row(before, cid)["attempts"] + 1 + (cid == "trig_001"),
                             "both devices' reviews count, in order")
        self.assertTrue(store.row(state, "alg_008")["lesson_done"])
        records = [event for event in self.replayed() if event["type"] == "quiz_record"]
        self.assertEqual(len(records), 6)
        for event in records[:5]:
            record = store.load_quiz_record(self.mine.home, event["payload"]["quiz_id"])
            self.assertEqual(record["xp"], [], "the other device already earned that day's review XP")
        self.assertEqual(state["xp"]["total"], before["xp"]["total"] + C.LESSON_XP,
                         "only the lesson on a new concept adds XP")
        self.assertPlain(reply)
        self.assertHealthy()


# --- what the newer record already holds ---------------------------------------------------------------

class AlreadyThereTest(ReplayCase):

    def test_a_sitting_that_did_land_is_not_replayed_onto_itself(self):
        mine = self.mine
        mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        mine.lesson(at(40), "alg_008", "Notes.")
        mine.note(at(50), "Prefers short sessions")
        mine.set(at(52), "days_per_week", 4)
        mine.project(at(55))
        # The save landed: the other device loaded it, then studied on top of it.
        shutil.rmtree(self.other.home)
        self.other = mine.copy_to(self.other.home)
        self.other.note(at(70), "Asks for diagrams")
        lines = history_lines(self.other.home)
        # A common point from before the landed save.
        aside = self.set_aside(point=self.point)
        reply = self.replay(aside)
        self.assertTrue(reply["done"])
        self.assertEqual(reply["carried"], [])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(reply["already"], reply["events"])
        self.assertEqual(history_lines(self.mine.home), lines, "nothing was written")
        self.assertEqual(reply["say"], "Nothing from that sitting needed adding: your record already had all of it.")
        self.assertHealthy()

    def test_a_sitting_replayed_once_is_not_replayed_again(self):
        mine = self.mine
        mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        mine.lesson(at(40), "alg_008", "Notes.")
        mine.note(at(50), "Prefers short sessions")
        mine.set(at(52), "days_per_week", 4)
        mine.project(at(55))
        mine.quiz(at(60), "alg_003", review_quiz("MP"), kind="review", record=False)
        self.other.note(at(45), "Asks for diagrams")
        aside = self.set_aside()
        first = self.replay(aside, now=at(100))
        self.assertEqual(len(first["carried"]), 7)
        sitting = replay.write_sitting_file(aside, os.path.join(self.tmp, "exports"))
        again = syncids.sync_path(mine.home, syncids.ASIDE_DIR, "2026-12-22T090000Z")
        brought = replay.read_sitting_file(sitting["path"], again, home=mine.home)
        self.assertTrue(brought["point_in_folder"])
        lines = history_lines(mine.home)
        second = self.replay(again, now=at(200))
        self.assertTrue(second["done"])
        self.assertEqual(second["carried"], [])
        self.assertEqual(second["not_carried"], [])
        self.assertEqual(history_lines(mine.home), lines, "every event was found by its origin")
        self.assertHealthy()

    def test_notes_are_matched_by_text_and_settings_by_name_and_value(self):
        self.other.note(at(40), "Same words")
        self.other.set(at(41), "days_per_week", 4)
        self.mine.note(at(50), "Same words")
        self.mine.set(at(51), "days_per_week", 4)
        self.mine.note(at(52), "Only here")
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["already"], 2)
        self.assertEqual([item["text"] for item in reply["carried"]], ['The note "Only here" was added.'])
        notes = [note["text"] for note in store.load(self.mine.home)["learner"]["notes"]]
        self.assertEqual(notes.count("Same words"), 1)
        self.assertEqual([event["type"] for event in self.replayed()], ["note"])

    # The record keeps only the newest preferences, so one it held can be pushed out. The replay looks
    # for a text in the profile as it stands when the step's turn comes.

    WANTED = "Use high contrast diagrams."

    def prefer(self, device, when, text):
        return device.command(when, lambda state: lessons.add_note(device.home, state, text, when, preference=True))

    def preferences(self):
        return [item["text"] for item in store.load(self.mine.home)["learner"].get("preferences") or []]

    def in_the_next_brief(self):
        code, out = etta.run(["--home", self.mine.home, "--now", iso(at(300)), "brief", "alg_001", "--for", "lesson"])
        self.assertEqual(code, 0, out)
        return out["profile"]["preferences"]

    def pushed_out_on_the_other_device(self, first=41):
        """The other device is told the preference, then enough others to push it out."""
        self.prefer(self.other, at(40), self.WANTED)
        for number in range(C.PREFERENCES_KEPT):
            self.prefer(self.other, at(first + number), "Use example %d" % number)
        self.assertNotIn(self.WANTED, [item["text"] for item in self.other.state()["learner"]["preferences"]])

    def test_a_preference_said_again_after_the_other_device_let_it_go_is_kept(self):
        self.pushed_out_on_the_other_device()
        self.prefer(self.mine, at(60), self.WANTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["already"], 0)
        gone = 'The oldest of your requests, "Use example 0", was let go to make room; say so if you still want it.'
        self.assertEqual([item["text"] for item in reply["carried"]],
                         ['What you asked for ("%s") was kept. %s' % (self.WANTED, gone)])
        self.assertEqual(self.preferences()[0], self.WANTED, "the newest thing the learner asked for")
        self.assertEqual(len(self.preferences()), C.PREFERENCES_KEPT)
        self.assertEqual(self.in_the_next_brief()[0], self.WANTED)
        self.assertEqual([event["type"] for event in self.replayed()], ["preference"])
        self.assertHealthy()

    def test_a_preference_the_other_device_heard_later_and_then_let_go_is_not_brought_back(self):
        # The sitting's request is the older one.
        self.prefer(self.mine, at(35), self.WANTED)
        self.pushed_out_on_the_other_device()
        before = [item["text"] for item in self.other.state()["learner"]["preferences"]]
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["not_carried"], reply["already"]), ([], [], 1))
        self.assertEqual(self.preferences(), before)
        self.assertNotIn(self.WANTED, self.in_the_next_brief())
        self.assertEqual(self.replayed(), [])

    def test_a_preference_the_other_device_still_holds_is_not_said_twice_in_either_order(self):
        for mine_at in (35, 60):
            with self.subTest(mine_at=mine_at):
                shutil.rmtree(self.tmp, True)
                ReplayCase.setUp(self)
                self.prefer(self.mine, at(mine_at), self.WANTED)
                self.prefer(self.other, at(40), self.WANTED)
                for number in range(C.PREFERENCES_KEPT - 1):
                    self.prefer(self.other, at(41 + number), "Use example %d" % number)
                before = [item["text"] for item in self.other.state()["learner"]["preferences"]]
                self.assertEqual(before[-1], self.WANTED)
                reply = self.replay(self.set_aside())
                self.assertEqual((reply["carried"], reply["already"]), ([], 1))
                self.assertEqual(self.preferences(), before)
                self.assertIn(self.WANTED, self.in_the_next_brief())
                self.assertEqual(self.replayed(), [])

    def test_a_preference_the_sitting_s_own_earlier_requests_pushed_out_is_kept_when_said_again(self):
        # The record holds the preference when the replay is planned. Two requests of the sitting itself
        # push it out before this step's turn comes.
        self.prefer(self.other, at(40), self.WANTED)
        for number in range(C.PREFERENCES_KEPT - 2):
            self.prefer(self.other, at(41 + number), "Use example %d" % number)
        self.prefer(self.mine, at(50), "Short sessions")
        self.prefer(self.mine, at(51), "No timed quizzes")
        self.prefer(self.mine, at(60), self.WANTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(len(reply["carried"]), 3)
        self.assertEqual(self.preferences()[:3], [self.WANTED, "No timed quizzes", "Short sessions"])
        self.assertEqual(self.in_the_next_brief()[0], self.WANTED)

    def test_a_note_said_again_after_the_other_device_let_it_go_is_kept_and_an_older_one_is_not(self):
        for mine_at, kept in ((60, True), (35, False)):
            with self.subTest(mine_at=mine_at):
                shutil.rmtree(self.tmp, True)
                ReplayCase.setUp(self)
                self.mine.note(at(mine_at), "Mixes up signs")
                self.other.note(at(40), "Mixes up signs")
                for number in range(C.NOTES_KEPT):
                    self.other.note(at(41 + number), "Note %d" % number)
                reply = self.replay(self.set_aside())
                notes = [note["text"] for note in store.load(self.mine.home)["learner"]["notes"]]
                self.assertEqual("Mixes up signs" in notes, kept)
                self.assertEqual(len(reply["carried"]), 1 if kept else 0)
                self.assertEqual(reply["already"], 0 if kept else 1)

    def test_a_sitting_brought_back_again_after_its_preference_was_let_go_does_not_bring_it_back(self):
        # The request was replayed once already, and is found by its origin.
        self.prefer(self.mine, at(60), self.WANTED)
        self.other.note(at(45), "Asks for diagrams")
        aside = self.set_aside()
        self.assertEqual(len(self.replay(aside, now=at(100))["carried"]), 1)
        for number in range(C.PREFERENCES_KEPT):
            self.prefer(self.mine, at(110 + number), "Use example %d" % number)
        self.assertNotIn(self.WANTED, self.preferences())
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        again = self.replay(aside, now=at(200))
        self.assertEqual((again["carried"], again["already"]), ([], 1))
        self.assertNotIn(self.WANTED, self.preferences())

    # A request judged "already there" writes no event, so when the sitting is brought back it is judged
    # again. It is left out when the entry it would push out was said after it.
    def test_a_sitting_brought_back_after_newer_requests_pushed_its_preference_out_ends_as_the_first_time(self):
        self.prefer(self.other, at(40), self.WANTED)
        self.prefer(self.mine, at(60), self.WANTED)
        aside = self.set_aside()
        first = self.replay(aside, now=at(100))
        self.assertEqual((first["carried"], first["already"]), ([], 1))
        for number in range(C.PREFERENCES_KEPT):
            self.prefer(self.mine, at(110 + number), "Newer request %d" % number)
        before, lines = self.preferences(), history_lines(self.mine.home)
        self.assertNotIn(self.WANTED, before)
        second = self.replay(self.brought_back(aside), now=at(200))
        self.assertEqual((second["carried"], second["not_carried"], second["already"]), ([], [], 1))
        self.assertEqual(second["say"], first["say"])
        self.assertEqual(self.preferences(), before, "no request made after it is pushed out")
        self.assertEqual(history_lines(self.mine.home), lines, "nothing was written")
        self.assertHealthy()

    def test_a_note_brought_back_after_newer_notes_pushed_it_out_ends_as_the_first_time(self):
        self.other.note(at(40), "Mixes up signs")
        self.mine.note(at(60), "Mixes up signs")
        aside = self.set_aside()
        self.assertEqual(self.replay(aside, now=at(100))["already"], 1)
        for number in range(C.NOTES_KEPT):
            self.mine.note(at(110 + number), "Note %d" % number)
        lines = history_lines(self.mine.home)
        second = self.replay(self.brought_back(aside), now=at(200))
        self.assertEqual((second["carried"], second["already"]), ([], 1))
        self.assertEqual(history_lines(self.mine.home), lines)

    def test_a_preference_said_again_is_left_where_every_request_the_record_keeps_was_made_after_it(self):
        # By the times they were said, it is not among the five newest.
        self.prefer(self.other, at(40), self.WANTED)
        self.prefer(self.mine, at(60), self.WANTED)
        for number in range(C.PREFERENCES_KEPT):
            self.prefer(self.other, at(70 + number), "Use example %d" % number)
        before = [item["text"] for item in self.other.state()["learner"]["preferences"]]
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["already"]), ([], 1))
        self.assertEqual(self.preferences(), before)

    def test_a_preference_said_again_is_added_where_the_request_it_pushes_out_was_made_before_it(self):
        # Two of the five that pushed it out were heard before the sitting said it again, so it is
        # among the five newest.
        self.prefer(self.other, at(40), self.WANTED)
        for minute in (41, 42, 70, 71, 72):
            self.prefer(self.other, at(minute), "Said at %d" % minute)
        self.prefer(self.mine, at(60), self.WANTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(len(reply["carried"]), 1)
        self.assertEqual(self.preferences(), [self.WANTED, "Said at 72", "Said at 71", "Said at 70", "Said at 42"])

    def test_a_wish_pushed_out_by_one_from_the_other_device_is_named(self):
        needed = "Blind: describe every graph in words"
        self.prefer(self.other, at(20), needed)
        for number in range(C.PREFERENCES_KEPT - 1):
            self.prefer(self.other, at(21 + number), "Use example %d" % number)
        self.prefer(self.mine, at(40), "Short sessions")
        reply = self.replay(self.set_aside())
        self.assertNotIn(needed, self.preferences())
        self.assertIn('The oldest of your requests, "%s", was let go to make room; say so if you still want it.'
                      % needed, reply["carried"][0]["text"])
        self.assertIn(needed, reply["say"])

    def test_an_event_is_known_by_its_origin_wherever_it_was_copied_or_replayed(self):
        self.mine.lesson(at(40), "alg_008", "Notes.")
        own = [event for event in self.mine.events() if event["seq"] > self.point]
        self.assertEqual([event["type"] for event in own], ["lesson_start", "lesson_done"])
        self.other.note(at(70), "Asks for diagrams")
        aside = self.set_aside()
        self.replay(aside)
        replayed = self.replayed()
        self.assertEqual([(event["type"], event["origin"]) for event in replayed],
                         [(event["type"], event["origin"]) for event in own],
                         "a replayed event keeps the origin of the event it repeats")
        self.assertNotEqual([event["at"] for event in replayed], [event["at"] for event in own])
        # Brought back, the same sitting is found by those origins, under its new times.
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        again = self.replay(aside, now=at(300))
        self.assertEqual((again["already"], again["carried"]), (2, []))
        self.assertEqual(len(self.replayed()), 2)

    def test_a_topic_begun_without_its_prerequisites_is_begun_so_here_too(self):
        mine, wanted = self.mine, "alg_010"
        self.assertEqual(session.status(mine.state(), CUR, wanted, at(40).date())["status"], "locked")
        mine.command(at(40), lambda state: lessons.start(mine.home, state, CUR, wanted, at(40), skip_prerequisites=True))
        mine.command(at(45), lambda state: lessons.done(mine.home, state, CUR, wanted, at(45)))
        mine.quiz(at(50), wanted, standard_quiz())
        self.other.note(at(70), "Asks for diagrams")
        reply = self.replay(self.set_aside())
        self.assertEqual((self.kinds(reply["carried"]), reply["not_carried"]), (["lesson", "quiz"], []))
        self.assertTrue(self.replayed()[0]["payload"]["skipped_prerequisites"])
        self.assertEqual(session.status(mine.state(), CUR, wanted, at(150).date())["status"], "completed")
        self.assertHealthy()

    def test_the_same_kind_of_action_in_the_same_second_on_another_device_is_an_action_of_its_own(self):
        # These are two actions: the second adds its notes, but no XP a second time.
        with on_device(self.other, "dother0001"):
            self.other.lesson(at(40), "alg_008", "Notes from the other device.")
        with on_device(self.mine, "dmine00001"):
            self.mine.lesson(at(40), "alg_008", "Notes from this device.")
        pairs = list(zip([event for event in self.other.events() if event["seq"] > self.point],
                         [event for event in self.mine.events() if event["seq"] > self.point]))
        self.assertEqual(len(pairs), 2)
        for theirs, mine in pairs:
            self.assertEqual([theirs[key] for key in ("seq", "at", "type")], [mine[key] for key in ("seq", "at", "type")])
            self.assertEqual(theirs["payload"], mine["payload"])
            self.assertNotEqual(theirs["origin"], mine["origin"])
        xp = self.other.state()["xp"]["total"]
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["already"], 0)
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        self.assertEqual([event["type"] for event in self.replayed()], ["lesson_start", "lesson_done"])
        self.assertEqual(self.mine.state()["xp"]["total"], xp, "the lesson's XP is given once")
        notes = [name for name in os.listdir(self.mine.path("lessons/algebra")) if name.startswith("alg_008-")]
        with open(self.mine.path("lessons/algebra/" + notes[0]), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("Notes from the other device.", text)
        self.assertIn("Notes from this device.", text)
        self.assertHealthy()

    def test_another_device_s_quiz_of_the_same_kind_topic_and_second_is_not_taken_for_one_replayed_before(self):
        third = self.other.copy_to(os.path.join(self.tmp, "third", "Etta"))
        with on_device(self.mine, "dmine00001"):
            first_id = self.mine.quiz(at(40), "alg_001", review_quiz("MR"), kind="review")
        with on_device(third, "dthird0001"):
            third_id = third.quiz(at(40), "alg_001", review_quiz("TR"), kind="review", wrong=("q1", "q2"))
        self.assertEqual(first_id, third_id, "one id for two quizzes: it is made of the second and the topic")
        self.other.note(at(45), "Asks for diagrams")
        first = self.replay(self.set_aside(), now=at(100))
        self.assertEqual(self.kinds(first["carried"]), ["quiz"])
        self.assertNotEqual(first["carried"][0]["now"], first_id, "replayed under a new quiz id")
        # The record now holds the first quiz replayed. The third device's sitting comes next.
        self.other, self.mine = self.mine, third
        reply = self.replay(self.set_aside(name="2026-12-21T210000Z"), now=at(200))
        self.assertEqual(reply["already"], 0, "none of its events is in the record")
        # Both quizzes hold the same options, so the engine refuses the second as a repeat.
        self.assertEqual([(item["kind"], item.get("code")) for item in reply["not_carried"]],
                         [("quiz", "E_STALE_QUIZ")])
        self.assertIn("could not be added", reply["say"])
        self.assertPlain(reply)


# --- XP never twice ------------------------------------------------------------------------------------

class NeverTwiceTest(ReplayCase):

    def test_a_lesson_both_devices_taught_earns_its_xp_once_and_keeps_both_notes(self):
        self.other.lesson(at(40), "alg_008", "The other device's notes.")
        self.mine.lesson(at(45), "alg_008", "This device's notes.")
        xp = self.other.state()["xp"]["total"]
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        lesson_done = [event for event in self.replayed() if event["type"] == "lesson_done"]
        self.assertEqual(lesson_done[0]["payload"]["xp"], 0)
        self.assertEqual(store.load(self.mine.home)["xp"]["total"], xp)
        meta = CUR.meta("alg_008")
        notes = self.mine.path("lessons/%s/alg_008-%s.md" % (meta["domain"], store.slug(meta["title"])))
        with open(notes, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text.count("# " + meta["title"]), 1, "one header")
        self.assertLess(text.index("The other device's notes."), text.index("This device's notes."))
        self.assertHealthy()

    # Where one page contains the other, the longer one is kept.

    FIRST = "A square is nonnegative."
    REST = "Check the sign in front of the square."

    def page_after(self, saved, incoming, **replay_options):
        """The body of the lesson page after this device's lesson, taught with `incoming`, is replayed onto
        the other device's page, `saved`."""
        self.other.lesson(at(40), "alg_008", saved)
        self.mine.lesson(at(45), "alg_008", incoming)
        reply = self.replay(self.set_aside(), **replay_options)
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        return self.page()

    def page(self):
        meta = CUR.meta("alg_008")
        path = self.mine.path("lessons/%s/alg_008-%s.md" % (meta["domain"], store.slug(meta["title"])))
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text.count("# " + meta["title"]), 1, "one header")
        return text.split("\n---\n\n", 1)[1].strip()

    def test_an_incoming_lesson_page_that_is_part_of_the_saved_one_does_not_replace_it(self):
        whole = self.FIRST + "\n\n" + self.REST
        self.assertEqual(self.page_after(whole, self.FIRST), whole)
        self.assertHealthy()

    def test_a_saved_lesson_page_that_is_part_of_the_incoming_one_is_kept_once_inside_it(self):
        whole = self.FIRST + "\n\n" + self.REST
        self.assertEqual(self.page_after(self.FIRST, whole), whole)
        self.assertHealthy()

    def test_the_same_lesson_page_on_both_devices_is_kept_once(self):
        self.assertEqual(self.page_after(self.FIRST, self.FIRST), self.FIRST)

    def test_two_lesson_pages_with_nothing_in_common_are_both_kept_the_saved_one_first(self):
        self.assertEqual(self.page_after(self.FIRST, self.REST), self.FIRST + "\n\n" + self.REST)

    def test_a_lesson_whose_page_was_written_before_the_call_stopped_keeps_both_pages_when_resumed(self):
        # lesson done writes the page before its event. A call stopped between the two leaves the page
        # and no event, so the step is run again and meets the page it wrote itself.
        self.other.lesson(at(40), "alg_008", self.FIRST)
        self.mine.lesson(at(45), "alg_008", self.REST)
        aside = self.set_aside()
        real = store.commit
        stopped = []

        def commit(home, state, kind, *args, **kwargs):
            if kind == "lesson_done" and not stopped:
                stopped.append(1)
                raise EttaError("E_WRITE_FAILED", "The disk is full.", "Free some space.")
            return real(home, state, kind, *args, **kwargs)

        with mock.patch.object(store, "commit", commit):
            with self.assertRaises(EttaError):
                self.replay(aside)
        self.assertEqual(self.page(), self.FIRST + "\n\n" + self.REST, "the first pass put the page together")
        self.assertEqual([event["type"] for event in self.replayed()], ["lesson_start"])
        reply = self.replay(aside)
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        self.assertEqual(self.page(), self.FIRST + "\n\n" + self.REST)
        self.assertEqual([event["type"] for event in self.replayed()], ["lesson_start", "lesson_done"])
        self.assertHealthy()

    def test_a_project_review_is_kept_when_a_concept_slipped_on_the_other_device(self):
        self.other.quiz(at(40), "alg_002", review_quiz("OR"), kind="review", wrong=("q1", "q2", "q3", "q4", "q5"))
        self.assertEqual(projects.listing(self.other.state(), CUR, at(40).date())[0]["status"], "locked")
        self.mine.project(at(45))
        reply = self.replay(self.set_aside())
        self.assertEqual((self.kinds(reply["carried"])[0], reply["not_carried"]), ("project", []))
        self.assertEqual(store.load(self.mine.home)["projects"][PID]["status"], "passed")
        self.assertHealthy()

    def test_a_project_passed_on_both_devices_earns_its_xp_once(self):
        self.other.project(at(40))
        self.mine.project(at(45), work="A different model.\n")
        xp = self.other.state()["xp"]["total"]
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["project"])
        state = store.load(self.mine.home)
        self.assertEqual(state["xp"]["total"], xp)
        self.assertEqual(state["projects"][PID]["attempts"], 2)
        self.assertEqual(len(state["projects"][PID]["submissions"]), 2)
        names = sorted(os.listdir(self.mine.path("projects/" + PID)))
        self.assertEqual(len([name for name in names if name.startswith("feedback-")]), 2,
                         "a second review on the same day gets its own feedback file")
        self.assertEqual([item["paths"] for item in reply["not_carried"] if item["kind"] == "files"],
                         [["projects/%s/model.txt" % PID]], "this device's different work is named")
        self.assertHealthy()


# --- corrected lesson pages, and settings changed on both devices ---------------------------------------

class CorrectedPageTest(ReplayCase):
    """`lesson notes` saves a corrected page as one lesson_notes event, which names the page's bytes
    before ("was") and after ("now")."""

    CID = "alg_008"
    TITLE = CUR.meta(CID)["title"]
    PAGE = "lessons/%s/%s-%s.md" % (CUR.meta(CID)["domain"], CID, store.slug(TITLE))
    ORIGINAL = "The square root of 9 is either 3 or -3."
    CORRECTED = "The square root of 9 is 3. Both 3 and -3 solve x squared equals 9."
    THEIRS = "A square root is never negative."
    MARK = "*Corrected 2026-12-21.*\n\n"
    ADDED = "the corrected notes for the lesson on %s" % TITLE
    BOTH = " (your record had another version of the page, so it now holds both, the record's own first)"

    def taught_on_both(self, notes):
        """The lesson was finished, with this page, before the two devices parted."""
        self.other.lesson(at(31), self.CID, notes)
        self.point = self.other.last_seq()
        shutil.rmtree(self.mine.home)
        self.mine = self.other.copy_to(self.mine.home)

    def digest(self, device=None):
        try:
            with open((device or self.mine).path(self.PAGE), "rb") as handle:
                return hashlib.sha256(handle.read()).hexdigest()
        except OSError:
            return None

    def body(self, device=None):
        """The page's text under its header."""
        with open((device or self.mine).path(self.PAGE), encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text.count("# " + self.TITLE), 1, "one header")
        return text.split("\n---\n\n", 1)[1].strip()

    def corrections(self):
        return [event for event in self.replayed() if event["type"] == "lesson_notes"]

    def as_1_15_wrote_it(self, device, page=True):
        """Rewrite the device's last event, a lesson finished, as 1.15.0 wrote it: naming no page,
        whether the lesson saved one (`page`) or not."""
        path = store.history_paths(device.home)[-1]
        with open(path, "rb") as handle:
            lines = handle.read().split(b"\n")
        event = json.loads(lines[-2].decode("utf-8"))
        self.assertEqual((event["type"], event["payload"].pop("notes")),
                         ("lesson_done", self.PAGE if page else ""))
        lines[-2] = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with open(path, "wb") as handle:
            handle.write(b"\n".join(lines))

    # --- a lesson taught again in the sitting, after the other device corrected its page ---
    # A lesson_done written by 1.15.0 does not say whether the lesson wrote a page. The page tells: when its
    # bytes are the ones the newer record's correction replaced ("was"), the sitting wrote nothing there.

    def test_a_lesson_taught_again_without_notes_does_not_put_back_the_page_the_other_device_corrected(self):
        self.taught_on_both(self.WRONG)
        self.other.correct(at(40), self.CID, self.RIGHT)
        self.mine.lesson(at(45), self.CID, None)
        self.as_1_15_wrote_it(self.mine, page=False)
        aside = self.set_aside()
        corrected = self.digest()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        self.assertEqual(self.digest(), corrected, "the corrected page is as the other device left it")
        self.assertEqual(self.body(), self.MARK + self.RIGHT)
        self.assertEqual([(event["type"], event["payload"].get("notes")) for event in self.replayed()],
                         [("lesson_start", None), ("lesson_done", "")])
        self.assertIn("the lesson on " + self.TITLE, reply["say"])
        self.assertPlain(reply)
        self.assertHealthy(self.mine.home)

    def test_the_old_page_is_not_put_back_either_when_the_other_device_corrected_it_twice(self):
        self.taught_on_both(self.WRONG)
        self.other.correct(at(40), self.CID, self.RIGHT + "\n\n" + self.WRONG)
        self.other.correct(at(42), self.CID, self.RIGHT)
        self.mine.lesson(at(45), self.CID, None)
        self.as_1_15_wrote_it(self.mine, page=False)
        aside = self.set_aside()
        corrected = self.digest()
        self.replay(aside)
        self.assertEqual(self.digest(), corrected)

    def test_a_lesson_taught_again_with_new_notes_is_still_kept_beside_the_corrected_page(self):
        # The page set aside is not the one the correction replaced, so the sitting wrote it.
        self.taught_on_both(self.WRONG)
        self.other.correct(at(40), self.CID, self.RIGHT)
        self.mine.lesson(at(45), self.CID, self.EXTRA)
        self.replay(self.set_aside())
        self.assertEqual(self.body(), self.MARK + self.RIGHT + "\n\n" + self.EXTRA)

    def test_a_page_saved_by_a_lesson_whose_event_does_not_name_it_is_still_brought(self):
        # An event that names no page is no sign that none was written.
        self.taught_on_both(self.WRONG)
        self.other.correct(at(40), self.CID, self.RIGHT)
        self.mine.lesson(at(45), self.CID, self.EXTRA)
        self.as_1_15_wrote_it(self.mine)
        self.replay(self.set_aside())
        self.assertEqual(self.body(), self.MARK + self.RIGHT + "\n\n" + self.EXTRA)
        self.assertHealthy(self.mine.home)

    def test_a_lesson_whose_event_says_nothing_of_a_page_brings_the_page_as_before_where_no_correction_names_it(self):
        # Nothing says which bytes the record's page replaced, or whether the sitting wrote a page, so
        # both pages are kept.
        self.taught_on_both(self.WRONG)
        self.other.lesson(at(40), self.CID, self.RIGHT)
        self.mine.lesson(at(50), self.CID, None)
        self.as_1_15_wrote_it(self.mine, page=False)
        self.replay(self.set_aside())
        self.assertEqual(self.body(), self.RIGHT + "\n\n" + self.WRONG)

    # From 1.16 a lesson finished without notes says so in its event ("notes" is ""), and the replay
    # then brings no page.

    def untouched_after_a_lesson_without_notes(self, expected):
        """Replay a sitting that taught the lesson again without notes: the lesson is added, and the
        record's page (`expected`) stays as it was."""
        self.mine.lesson(at(50), self.CID, None)
        self.assertEqual(self.mine.events()[-1]["payload"]["notes"], "", "the event says it wrote no page")
        aside = self.set_aside()
        page = self.digest()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        self.assertEqual(reply["say"], "Added to your record: the lesson on %s." % self.TITLE)
        self.assertEqual(self.digest(), page, "the record's page is untouched")
        self.assertEqual(self.body(), expected)
        self.assertEqual([(event["type"], event["payload"].get("notes")) for event in self.replayed()],
                         [("lesson_start", None), ("lesson_done", "")])
        self.assertPlain(reply)
        self.assertHealthy(self.mine.home)

    def test_a_lesson_taught_again_without_notes_leaves_the_page_the_other_device_wrote_by_teaching_it_again(self):
        self.taught_on_both(self.WRONG)
        self.other.lesson(at(40), self.CID, self.RIGHT)
        self.untouched_after_a_lesson_without_notes(self.RIGHT)

    def test_a_lesson_taught_again_without_notes_leaves_the_page_the_other_device_corrected_under_1_15(self):
        # 1.15.0 wrote the corrected page and no event, so nothing names the page it replaced.
        self.taught_on_both(self.WRONG)
        other = self.other
        meta, taught = CUR.meta(self.CID), other.state()["concepts"][self.CID]["lesson_done"]
        lessons._write_notes(other.home, CUR, meta, self.CID, taught, self.RIGHT, corrected=taught)
        other.note(at(40), "Asks for diagrams")
        self.assertEqual([event["type"] for event in other.events() if event["type"] == "lesson_notes"], [])
        self.untouched_after_a_lesson_without_notes(self.MARK + self.RIGHT)

    def test_the_page_comes_with_the_lesson_that_wrote_it_when_a_later_one_in_the_sitting_wrote_none(self):
        # The later lesson says it wrote no page, so the page comes with the one before it.
        self.taught_on_both(self.WRONG)
        self.other.note(at(35), "Asks for diagrams")
        self.mine.lesson(at(40), self.CID, self.EXTRA)
        self.mine.lesson(at(50), self.CID, None)
        reply = self.replay(self.set_aside())
        self.assertEqual(self.body(), self.WRONG + "\n\n" + self.EXTRA)
        self.assertEqual([event["payload"].get("notes") for event in self.replayed()
                          if event["type"] == "lesson_done"], [self.PAGE, ""])
        self.assertPlain(reply)
        self.assertHealthy(self.mine.home)

    def test_the_page_comes_with_a_lesson_1_15_wrote_when_a_later_one_in_the_sitting_wrote_none(self):
        self.taught_on_both(self.WRONG)
        self.other.note(at(35), "Asks for diagrams")
        self.mine.lesson(at(40), self.CID, self.EXTRA)
        self.as_1_15_wrote_it(self.mine)
        self.mine.lesson(at(50), self.CID, None)
        self.replay(self.set_aside())
        self.assertEqual(self.body(), self.WRONG + "\n\n" + self.EXTRA)

    def credit(self, home):
        """Everything of the record a corrected page must leave alone."""
        state = store.load(home)
        return {key: value for key, value in state.items()
                if not key.startswith("_") and key not in ("seq", "updated_at", "activity")}

    def test_a_corrected_page_replaces_the_page_it_corrected_and_gives_no_credit(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.note(at(40), "Asks for diagrams")
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        sent = self.mine.events()[-1]
        was, before = self.digest(self.other), self.credit(self.other.home)
        self.assertEqual(sent["payload"]["was"], was, "the two devices held the same page")
        reply = self.replay(self.set_aside())
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]), ["lesson notes"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(reply["say"], "Added to your record: %s." % self.ADDED)
        self.assertEqual(reply["carried"][0]["text"],
                         "The corrected notes for the lesson on %s from December 21 were added." % self.TITLE)
        self.assertEqual(reply["carried"][0]["concept"], self.CID)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        written = self.replayed()
        self.assertEqual([event["type"] for event in written], ["lesson_notes"])
        payload = dict(written[0]["payload"])
        payload.pop("replayed_from")
        self.assertEqual(payload, {"concept": self.CID, "notes": self.PAGE, "was": was, "now": self.digest()})
        self.assertEqual(written[0]["origin"], sent["origin"], "the replayed event is the sitting's own action")
        self.assertEqual(self.credit(self.mine.home), before, "no lesson, XP, streak or schedule")
        self.assertPlain(reply)
        self.assertHealthy()

    def test_a_page_given_to_a_lesson_that_had_none_is_written_where_the_newer_record_has_none(self):
        self.taught_on_both(None)
        self.other.note(at(40), "Asks for diagrams")
        self.assertIsNone(self.digest(self.other))
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["say"], "Added to your record: %s." % self.ADDED)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        payload = self.corrections()[0]["payload"]
        self.assertEqual((payload["was"], payload["now"]), (None, self.digest()))
        self.assertEqual(self.mine.state()["concepts"][self.CID]["notes"], self.PAGE, "the record names its page")
        self.assertHealthy()

    def test_a_correction_that_takes_a_sentence_out_of_the_page_replaces_the_page_it_corrected(self):
        # The page the correction replaced is known by its bytes ("was"), so the sentence taken out is
        # not kept.
        self.taught_on_both(self.CORRECTED + "\n\n" + self.ORIGINAL)
        self.other.note(at(40), "Asks for diagrams")
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["say"], "Added to your record: %s." % self.ADDED)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        self.assertHealthy()

    def test_a_correction_stopped_before_its_page_was_written_still_takes_the_sentence_out_when_run_again(self):
        self.taught_on_both(self.CORRECTED + "\n\n" + self.ORIGINAL)
        self.other.note(at(40), "Asks for diagrams")
        was = self.digest(self.other)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        aside = self.set_aside()
        real, stopped = lessons._write_notes, []

        def write(*args, **kwargs):
            if not stopped:
                stopped.append(1)
                raise EttaError("E_WRITE_FAILED", "The disk is full.", "Free some space.")
            return real(*args, **kwargs)

        with mock.patch.object(lessons, "_write_notes", write):
            with self.assertRaises(EttaError):
                self.replay(aside)
        self.assertEqual((stopped, self.digest()), ([1], was), "the page was not touched")
        reply = self.replay(aside)
        self.assertEqual(reply["say"], "Added to your record: %s." % self.ADDED)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        self.assertEqual(self.corrections()[0]["payload"]["was"], was)

    def nothing_was_added(self, reply, lines):
        self.assertTrue(reply["done"])
        self.assertEqual((reply["carried"], reply["not_carried"], reply["already"]), ([], [], 1))
        self.assertEqual(reply["say"], "Nothing from that sitting needed adding: your record already had all of it.")
        self.assertEqual(history_lines(self.mine.home), lines, "nothing was written")

    def test_a_correction_the_newer_record_already_holds_is_not_added_again_or_said(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.CORRECTED)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        page = self.digest(self.other)
        self.assertEqual(self.mine.events()[-1]["payload"]["now"], page, "byte for byte the corrected page")
        lines = history_lines(self.other.home)
        self.nothing_was_added(self.replay(self.set_aside()), lines)
        self.assertEqual(self.digest(), page)
        self.assertHealthy()

    def test_the_same_correction_made_on_another_day_is_already_there_though_the_pages_differ_in_their_date(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.CORRECTED)
        self.mine.correct(at(45 + 24 * 60), self.CID, self.CORRECTED)
        page = self.digest(self.other)
        self.assertNotEqual(self.mine.events()[-1]["payload"]["now"], page, "the day of the correction differs")
        lines = history_lines(self.other.home)
        self.nothing_was_added(self.replay(self.set_aside(), now=at(48 * 60)), lines)
        self.assertEqual(self.digest(), page)

    # When each device changed the page, both versions are kept and the learner is told, even where one text
    # holds the other whole: the sentence only the longer one has may have been taken out on purpose.
    WRONG = "The square root of 9 is either 3 or -3."
    RIGHT = "Square roots: the symbol means the non-negative root."
    EXTRA = "Practice: find the square root of 49."

    def both_versions_were_kept(self, reply, theirs, mine):
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]), ["lesson notes"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(reply["already"], 0)
        self.assertEqual(self.body(), self.MARK + theirs + "\n\n" + mine)
        self.assertEqual(reply["say"], "Added to your record: %s%s." % (self.ADDED, self.BOTH))
        self.assertEqual(reply["carried"][0]["text"],
                         "Your record had another version of the notes for the lesson on %s. The page now holds "
                         "both versions, the record's own first." % self.TITLE)
        self.assertEqual(len(self.corrections()), 1)
        self.assertPlain(reply)
        self.assertHealthy()

    def test_a_sentence_taken_out_here_while_the_other_device_added_a_line_is_not_kept_without_a_word(self):
        both = self.RIGHT + "\n\n" + self.WRONG
        self.taught_on_both(both)
        self.other.correct(at(40), self.CID, both + "\n\n" + self.EXTRA)
        self.mine.correct(at(45), self.CID, self.RIGHT)
        self.both_versions_were_kept(self.replay(self.set_aside()), both + "\n\n" + self.EXTRA, self.RIGHT)

    def test_a_sentence_the_other_device_took_out_is_not_put_back_without_a_word(self):
        both = self.RIGHT + "\n\n" + self.WRONG
        self.taught_on_both(both)
        self.other.correct(at(40), self.CID, self.RIGHT)
        self.mine.correct(at(45), self.CID, both + "\n\n" + self.EXTRA)
        self.both_versions_were_kept(self.replay(self.set_aside()), self.RIGHT, both + "\n\n" + self.EXTRA)

    def test_a_sentence_taken_out_here_is_not_kept_without_a_word_though_the_sitting_holds_other_work(self):
        both = self.RIGHT + "\n\n" + self.WRONG
        self.taught_on_both(both)
        self.other.correct(at(40), self.CID, both + "\n\n" + self.EXTRA)
        self.mine.correct(at(45), self.CID, self.RIGHT)
        self.mine.note(at(46), "Prefers short sessions")
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["lesson notes", "note"])
        self.assertEqual(reply["already"], 0)
        self.assertIn(self.ADDED + self.BOTH, reply["say"])
        self.assertEqual(self.body(), self.MARK + both + "\n\n" + self.EXTRA + "\n\n" + self.RIGHT)

    def test_a_correction_whose_text_the_newer_record_s_page_holds_whole_is_kept_beside_it_and_said(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.CORRECTED + "\n\n" + self.THEIRS)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        self.both_versions_were_kept(self.replay(self.set_aside()), self.CORRECTED + "\n\n" + self.THEIRS,
                                     self.CORRECTED)

    def test_a_correction_that_holds_the_whole_of_the_newer_record_s_page_is_kept_beside_it_and_said(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.THEIRS)
        self.mine.correct(at(45), self.CID, self.THEIRS + "\n\n" + self.CORRECTED)
        self.both_versions_were_kept(self.replay(self.set_aside()), self.THEIRS,
                                     self.THEIRS + "\n\n" + self.CORRECTED)

    def test_a_sitting_s_pieces_end_as_one_go_when_one_version_of_the_page_holds_the_other(self):
        both = self.RIGHT + "\n\n" + self.WRONG
        self.taught_on_both(both)
        self.other.correct(at(40), self.CID, both + "\n\n" + self.EXTRA)
        self.mine.correct(at(45), self.CID, self.RIGHT)
        aside = self.set_aside()
        whole = self.whole()
        self.stopped_before_the_event_was_saved(aside)
        self.ends_as_in_one_go(aside, whole)
        self.assertEqual(self.body(), self.MARK + both + "\n\n" + self.EXTRA + "\n\n" + self.RIGHT)

    def test_a_correction_replayed_once_is_not_replayed_again(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.note(at(40), "Asks for diagrams")
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        aside = self.set_aside()
        self.assertEqual(self.kinds(self.replay(aside, now=at(100))["carried"]), ["lesson notes"])
        sitting = replay.write_sitting_file(aside, os.path.join(self.tmp, "exports"))
        again = syncids.sync_path(self.mine.home, syncids.ASIDE_DIR, "2026-12-22T090000Z")
        replay.read_sitting_file(sitting["path"], again, home=self.mine.home)
        lines, page = history_lines(self.mine.home), self.digest()
        second = self.replay(again, now=at(200))
        self.assertTrue(second["done"])
        self.assertEqual((second["carried"], second["not_carried"]), ([], []))
        self.assertEqual(history_lines(self.mine.home), lines, "the event was found by its origin")
        self.assertEqual(self.digest(), page)
        self.assertHealthy()

    def test_a_page_both_devices_corrected_keeps_both_texts_the_record_s_own_first_and_says_so(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.THEIRS)
        was = self.digest(self.other)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["lesson notes"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(self.body(), self.MARK + self.THEIRS + "\n\n" + self.CORRECTED)
        self.assertEqual(reply["say"], "Added to your record: %s%s." % (self.ADDED, self.BOTH))
        self.assertEqual(reply["carried"][0]["text"],
                         "Your record had another version of the notes for the lesson on %s. The page now holds "
                         "both versions, the record's own first." % self.TITLE)
        payload = self.corrections()[0]["payload"]
        self.assertEqual((payload["was"], payload["now"]), (was, self.digest()))
        self.assertEqual(len(self.corrections()), 1)
        self.assertPlain(reply)
        self.assertHealthy()


    def test_a_correction_for_a_lesson_the_newer_record_does_not_hold_as_finished_is_named_not_added(self):
        # No command leaves a sitting like this one, so the event is written by hand.
        other = "alg_010"
        title = CUR.meta(other)["title"]
        place = "lessons/%s/%s-%s.md" % (CUR.meta(other)["domain"], other, store.slug(title))
        self.other.note(at(40), "Asks for diagrams")
        self.mine.write(place, "# %s\n\n---\n\n%s\n" % (title, self.CORRECTED), at(45))
        self.mine.event(at(45), "lesson_notes", {"concept": other, "notes": place, "was": None, "now": "0" * 64})
        newest = self.other.last_seq()
        reply = self.replay(self.set_aside())
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["not_carried"]), ["lesson notes"])
        self.assertEqual(reply["not_carried"][0]["text"],
                         "The corrected notes for the lesson on %s from December 21 could not be added: that "
                         "lesson is not finished in this record." % title)
        self.assertEqual(reply["not_carried"][0]["code"], "E_USAGE")
        self.assertEqual([event["type"] for event in read_events(self.mine.home) if event["seq"] > newest], [],
                         "no event was saved")
        # The page is copied with the sitting's other files.
        self.assertEqual(self.kinds(reply["carried"]), ["files"])
        self.assertEqual(reply["carried"][0]["paths"], [place])
        with open(self.mine.path(place), encoding="utf-8") as handle:
            self.assertIn(self.CORRECTED, handle.read())
        self.assertPlain(reply)
        self.assertHealthy()

    def test_a_corrected_page_of_a_lesson_that_could_not_be_added_is_passed_over_without_a_second_word(self):
        self.other.note(at(40), "Asks for diagrams")
        self.mine.event(at(45), "lesson_done", {"concept": "zzz_001", "rungs": 0, "worked": None, "xp": 10})
        self.mine.event(at(46), "lesson_notes", {"concept": "zzz_001", "notes": "lessons/zzz/zzz_001-z.md",
                                                 "was": "1" * 64, "now": "0" * 64})
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["not_carried"]), ["lesson"])
        self.assertIn("does not know that topic", reply["say"])
        self.assertEqual(reply["carried"], [])

    def test_a_correction_for_a_topic_this_version_does_not_know_is_named(self):
        self.other.note(at(40), "Asks for diagrams")
        self.mine.event(at(46), "lesson_notes", {"concept": "zzz_001", "notes": "lessons/zzz/zzz_001-z.md",
                                                 "was": "1" * 64, "now": "0" * 64})
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["not_carried"]), ["lesson notes"])
        self.assertEqual(reply["not_carried"][0]["text"],
                         "The corrected notes for the lesson on zzz_001 from December 21 could not be added: "
                         "this version of Etta does not know that topic.")

    # The page set aside is the last one written, the corrected one, and the replayed lesson saves it as its
    # own. The correction's own step then leaves the text as it is and saves its event.

    def test_a_lesson_taught_and_then_corrected_in_one_sitting_ends_with_the_corrected_page_once(self):
        self.other.note(at(40), "Asks for diagrams")
        self.mine.lesson(at(45), self.CID, self.ORIGINAL)
        self.mine.correct(at(55), self.CID, self.CORRECTED)
        reply = self.replay(self.set_aside())
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(reply["say"], "Added to your record: the lesson on %s." % self.TITLE)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        self.assertEqual([event["type"] for event in self.replayed()], ["lesson_start", "lesson_done", "lesson_notes"])
        self.assertEqual(reply["already"], 0)
        self.assertEqual(self.mine.state()["concepts"][self.CID]["notes"], self.PAGE)
        self.assertHealthy()

    def test_a_lesson_both_devices_taught_and_this_one_corrected_keeps_the_other_page_first_and_the_corrected_one_once(self):
        self.other.lesson(at(40), self.CID, self.THEIRS)
        self.mine.lesson(at(45), self.CID, self.ORIGINAL)
        self.mine.correct(at(55), self.CID, self.CORRECTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["lesson"])
        self.assertEqual(self.body(), self.MARK + self.THEIRS + "\n\n" + self.CORRECTED)
        self.assertEqual(len(self.corrections()), 1)
        self.assertHealthy()

    def test_a_sitting_brought_back_after_its_lesson_s_page_was_corrected_again_leaves_the_newer_page(self):
        newest = "Step 1: subtract 3 from both sides. Step 2: divide by 2. The answer is positive here."
        self.other.note(at(40), "Asks for diagrams")
        self.mine.lesson(at(45), self.CID, self.ORIGINAL)
        self.mine.correct(at(55), self.CID, self.CORRECTED)
        aside = self.set_aside()
        first = self.replay(aside, now=at(100))
        self.assertEqual((self.kinds(first["carried"]), first["already"]), (["lesson"], 0))
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        self.mine.correct(at(130), self.CID, newest)         # corrected once more, on the record
        lines = history_lines(self.mine.home)
        second = self.replay(self.brought_back(aside), now=at(200))
        self.assertEqual((second["carried"], second["not_carried"]), ([], []))
        self.assertEqual(second["say"], "Nothing from that sitting needed adding: your record already had all of it.")
        self.assertEqual(self.body(), self.MARK + newest, "the superseded page is not put under the newer one")
        self.assertEqual(history_lines(self.mine.home), lines, "nothing was written")
        self.assertHealthy()

    def test_a_sitting_brought_back_whose_lesson_went_in_beside_the_other_device_s_page_adds_nothing(self):
        self.other.lesson(at(40), self.CID, self.THEIRS)
        self.mine.lesson(at(45), self.CID, self.ORIGINAL)
        self.mine.correct(at(55), self.CID, self.CORRECTED)
        aside = self.set_aside()
        self.replay(aside, now=at(100))
        page, lines = self.digest(), history_lines(self.mine.home)
        second = self.replay(self.brought_back(aside), now=at(200))
        self.assertEqual((second["carried"], second["not_carried"]), ([], []))
        self.assertEqual((self.digest(), history_lines(self.mine.home)), (page, lines))

    def test_a_page_corrected_twice_in_one_sitting_is_added_once_as_it_was_left(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.note(at(40), "Asks for diagrams")
        self.mine.correct(at(45), self.CID, "The square root of 9 is 3.")
        self.mine.correct(at(50), self.CID, self.CORRECTED)
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["say"], "Added to your record: %s." % self.ADDED)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED)
        self.assertEqual(len(self.corrections()), 2, "C455: each correction leaves its event")
        self.assertEqual(reply["already"], 0)
        self.assertHealthy()

    # One sitting may come more than once, longer each time: a chat's sitting file is brought over, the
    # chat goes on, and its next file holds the first one's events and the new ones.

    def sent(self, name, now):
        """Replay this device's sitting, as it stands, on the other device's record."""
        home, folder = self.other.home, os.path.join(self.tmp, "sent-" + name)
        replay.set_aside(self.mine.home, self.point_of_parting, folder, store_home=home)
        path = replay.write_sitting_file(folder, os.path.join(self.tmp, "files-" + name))["path"]
        aside = syncids.sync_path(home, syncids.ASIDE_DIR, name)
        replay.read_sitting_file(path, aside, home=home)
        return replay.run(home, aside, now, cur=CUR)

    def parted(self, notes=None):
        """The devices part here, with the lesson finished on both when `notes` are given."""
        if notes:
            self.taught_on_both(notes)
        self.point_of_parting = replay.common_point(self.mine.home, self.other.home)
        self.other.note(at(39), "Asks for diagrams")

    def test_a_correction_made_after_the_lesson_was_brought_over_is_added(self):
        self.parted()
        self.mine.lesson(at(45), self.CID, self.ORIGINAL)
        self.assertEqual(self.kinds(self.sent("2026-12-21T200000Z", at(100))["carried"]), ["lesson"])
        self.mine.correct(at(110), self.CID, self.CORRECTED)
        reply = self.sent("2026-12-21T210000Z", at(150))
        self.assertEqual(reply["say"], "Added to your record: %s." % self.ADDED)
        self.assertEqual(self.digest(self.other), self.digest(), "the page of the device that corrected it")
        self.assertHealthy(self.other.home)

    def test_each_longer_sitting_ends_with_the_page_of_its_device(self):
        self.parted()
        steps = [lambda when: self.mine.lesson(when, self.CID, self.ORIGINAL),
                 lambda when: self.mine.correct(when, self.CID, self.RIGHT),
                 lambda when: self.mine.correct(when, self.CID, self.CORRECTED),
                 lambda when: self.mine.lesson(when, self.CID, None),
                 lambda when: self.mine.correct(when, self.CID, self.EXTRA)]
        for cuts in ((1, 2, 3, 4, 5), (2, 3, 5), (2, 5), (3, 5), (1, 5), (5,)):
            with self.subTest(cuts=cuts):
                for device in (self.mine, self.other):
                    shutil.rmtree(device.home)
                self.setUp()
                self.parted()
                for number, step in enumerate(steps, 1):
                    step(at(40 + 10 * number))
                    if number in cuts:
                        self.sent("2026-12-21T20000%dZ" % number, at(44 + 10 * number))
                        self.assertEqual(self.digest(self.other), self.digest())
                self.assertHealthy(self.other.home)

    def test_a_shorter_copy_of_the_sitting_that_comes_late_changes_nothing(self):
        self.parted(self.ORIGINAL)
        self.mine.correct(at(45), self.CID, self.RIGHT)
        folder = os.path.join(self.tmp, "short")
        replay.set_aside(self.mine.home, self.point_of_parting, folder, store_home=self.other.home)
        path = replay.write_sitting_file(folder, os.path.join(self.tmp, "short-file"))["path"]
        for later in (lambda: self.mine.correct(at(50), self.CID, self.CORRECTED),
                      lambda: self.mine.lesson(at(60), self.CID, self.EXTRA)):
            later()
        self.sent("2026-12-21T200000Z", at(100))
        self.assertEqual(self.body(self.other), self.EXTRA, "the lesson taught again, and nothing under it")
        page, lines = self.digest(self.other), history_lines(self.other.home)
        aside = syncids.sync_path(self.other.home, syncids.ASIDE_DIR, "2026-12-21T210000Z")
        replay.read_sitting_file(path, aside, home=self.other.home)
        reply = replay.run(self.other.home, aside, at(150), cur=CUR)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []))
        self.assertEqual((self.digest(self.other), history_lines(self.other.home)), (page, lines))

    def test_a_page_corrected_here_between_two_copies_of_the_sitting_is_kept_beside_the_later_one(self):
        self.parted()
        self.mine.lesson(at(45), self.CID, self.ORIGINAL)
        self.sent("2026-12-21T200000Z", at(100))
        self.other.correct(at(105), self.CID, self.THEIRS)
        self.mine.correct(at(110), self.CID, self.CORRECTED)
        reply = self.sent("2026-12-21T210000Z", at(150))
        self.assertEqual(reply["say"], "Added to your record: %s%s." % (self.ADDED, self.BOTH))
        self.assertEqual(self.body(self.other), self.MARK + self.THEIRS + "\n\n" + self.CORRECTED)
        self.assertHealthy(self.other.home)

    def test_a_page_corrected_twice_here_and_once_on_the_other_device_holds_each_version_once(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.THEIRS)
        self.mine.correct(at(45), self.CID, "The square root of 9 is 3.")
        self.mine.correct(at(50), self.CID, self.CORRECTED)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.body(), self.MARK + self.THEIRS + "\n\n" + self.CORRECTED)
        self.assertEqual(reply["say"], "Added to your record: %s%s." % (self.ADDED, self.BOTH))
        self.assertEqual(len(self.corrections()), 2, "each correction is found by its own event")
        self.assertHealthy()

    def test_a_correction_that_took_text_out_is_not_lost_behind_the_lesson_it_followed(self):
        # The record's page holds the corrected text whole, so the lesson leaves that page as it is.
        both = self.RIGHT + "\n\n" + self.WRONG
        longer = both + "\n\n" + self.EXTRA
        for theirs, words, page in ((None, self.ADDED, self.RIGHT),
                                    (longer, self.ADDED + self.BOTH, longer + "\n\n" + self.RIGHT)):
            with self.subTest(theirs=theirs):
                for device in (self.mine, self.other):
                    shutil.rmtree(device.home)
                self.setUp()
                self.taught_on_both(both)
                self.other.note(at(39), "Asks for diagrams")
                if theirs:
                    self.other.lesson(at(40), self.CID, theirs)
                self.mine.lesson(at(45), self.CID, both)
                self.mine.correct(at(55), self.CID, self.RIGHT)
                aside = self.set_aside()
                self.assertIs(self.replay(aside, limit=2)["done"], False, "the lesson, in a call of its own")
                self.assertIn(words + ".", self.replay(aside)["say"])
                self.assertEqual(self.body(), self.MARK + page)
                self.assertHealthy()

    def test_a_correction_whose_save_failed_is_added_as_in_one_go_when_run_again(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.THEIRS)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        aside = self.set_aside()
        whole, page = self.whole(), self.digest()
        with mock.patch.object(store, "_append_line", side_effect=OSError("simulated: the disk is full")):
            with self.assertRaises(EttaError) as caught:
                self.replay(aside)
        self.assertEqual((caught.exception.code, self.digest()), ("E_WRITE_FAILED", page), "the page was put back")
        self.ends_as_in_one_go(aside, whole)

    # `lesson notes` writes the page first and saves its event after.

    def stopped_before_the_event_was_saved(self, aside):
        """Replay until the corrected page is written, and stop there, as when the session ends."""
        real = store.commit
        stopped = []

        def commit(home, state, kind, *args, **kwargs):
            if kind == "lesson_notes" and not stopped:
                stopped.append(1)
                raise RuntimeError("the session ended here")
            return real(home, state, kind, *args, **kwargs)

        with mock.patch.object(store, "commit", commit):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        self.assertEqual(stopped, [1])
        self.assertEqual(self.corrections(), [])

    def whole(self):
        """The same replay in one go, in a copy of this device's folder: (reply, page body,
        the replayed event's payload)."""
        twin = Device(os.path.join(self.tmp, "twin", "Etta"))
        shutil.copytree(self.mine.home, twin.home, copy_function=shutil.copy2)
        aside = syncids.sync_path(twin.home, syncids.ASIDE_DIR, "2026-12-21T200000Z")
        reply = replay.run(twin.home, aside, at(150), cur=CUR)
        payload = [event for event in self.replayed(twin.home) if event["type"] == "lesson_notes"][0]["payload"]
        return reply, self.body(twin), payload

    def ends_as_in_one_go(self, aside, whole):
        reply, body, payload = whole
        again = self.replay(aside)
        self.assertTrue(again["done"])
        self.assertEqual((again["carried"], again["not_carried"], again["say"]),
                         (reply["carried"], reply["not_carried"], reply["say"]))
        self.assertEqual(self.body(), body)
        self.assertEqual([event["payload"] for event in self.corrections()], [payload],
                         "one event, which names the page the correction replaced and not its own first pass")
        self.assertHealthy()

    def test_a_correction_whose_page_was_written_before_the_call_stopped_ends_the_same_when_run_again(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.note(at(40), "Asks for diagrams")
        was = self.digest(self.other)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        aside = self.set_aside()
        whole = self.whole()
        self.stopped_before_the_event_was_saved(aside)
        self.assertEqual(self.body(), self.MARK + self.CORRECTED, "the first pass wrote the page")
        self.ends_as_in_one_go(aside, whole)
        self.assertEqual(self.corrections()[0]["payload"]["was"], was)

    def test_two_versions_put_on_one_page_before_the_call_stopped_are_there_once_each_when_run_again(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.THEIRS)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        aside = self.set_aside()
        whole = self.whole()
        self.stopped_before_the_event_was_saved(aside)
        self.ends_as_in_one_go(aside, whole)
        self.assertEqual(self.body(), self.MARK + self.THEIRS + "\n\n" + self.CORRECTED)
        self.assertIn(self.BOTH, self.replay(aside)["say"])

    def test_a_correction_saved_before_its_progress_was_kept_is_not_added_twice_and_is_said_as_in_one_go(self):
        self.taught_on_both(self.ORIGINAL)
        self.other.correct(at(40), self.CID, self.THEIRS)
        self.mine.correct(at(45), self.CID, self.CORRECTED)
        aside = self.set_aside()
        whole = self.whole()
        real, stopped, landed = replay._Replay._finish, [], []

        def finish(this, step, outcome, item):
            if step.get("action") == "lesson_notes" and not stopped:
                stopped.append(1)
                raise RuntimeError("the session ended here")
            return real(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", finish):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        self.assertEqual(len(self.corrections()), 1, "the event landed before the session ended")
        found = replay._Replay._landed

        def spy(this, step):
            landed.append((step.get("action"), found(this, step)))
            return landed[-1][1]

        with mock.patch.object(replay._Replay, "_landed", spy):
            self.ends_as_in_one_go(aside, whole)
        self.assertEqual(landed, [("lesson_notes", True)], "the step was found in the record, not run again")


class SettingsOnBothTest(ReplayCase):

    def test_the_later_change_on_the_other_device_stands_and_both_are_named(self):
        self.mine.set(at(40), "daily_goal_minutes", 30)
        self.other.set(at(50), "daily_goal_minutes", 45)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["carried"], [])
        self.assertEqual(len(reply["not_carried"]), 1)
        text = reply["not_carried"][0]["text"]
        self.assertIn("changed on both devices", text)
        self.assertIn("45 minutes", text)
        self.assertIn("30 minutes", text)
        self.assertEqual(store.load(self.mine.home)["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(self.replayed(), [])

    def test_a_setting_changed_here_only_is_carried_with_its_words(self):
        self.mine.set(at(40), "quiz_style", "one")
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual([item["text"] for item in reply["carried"]],
                         ["Your quiz style was set to one question at a time."])
        self.assertEqual(store.load(self.mine.home)["settings"]["quiz_style"], "one")
        self.assertHealthy()


class InterestsOnBothTest(ReplayCase):
    """The interests are the one setting whose value is a list."""

    def test_interests_changed_here_only_are_carried_with_their_words(self):
        self.mine.set(at(40), "interests", ["chess", "night walks"])
        reply = self.replay(self.set_aside())
        self.assertEqual([item["text"] for item in reply["carried"]],
                         ["Your list of interests was set to chess, night walks."])
        self.assertEqual(store.load(self.mine.home)["learner"]["interests"], ["chess", "night walks"])
        self.assertEqual([event["payload"]["value"] for event in self.replayed()], [["chess", "night walks"]])
        self.assertHealthy()

    def test_the_later_list_on_the_other_device_stands_and_both_are_named(self):
        self.mine.set(at(40), "interests", ["chess"])
        self.other.set(at(50), "interests", ["sailing", "baking"])
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["carried"], [])
        (item,) = reply["not_carried"]
        self.assertIn("Your list of interests was changed on both devices", item["text"])
        self.assertIn("to sailing, baking on your other device", item["text"])
        self.assertIn("change to chess was not applied", item["text"])
        self.assertEqual(store.load(self.mine.home)["learner"]["interests"], ["sailing", "baking"])

    def test_the_same_list_on_both_devices_is_not_added_twice_and_an_emptied_one_is_said_plainly(self):
        self.mine.set(at(40), "interests", ["chess"])
        self.other.set(at(50), "interests", ["chess"])
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []))
        self.assertEqual(self.replayed(), [])
        self.assertEqual(replay._value_words("interests", []), "nothing (cleared)")

    def test_a_value_of_the_wrong_kind_is_not_applied(self):
        for key, value in (("interests", "chess"), ("interests", ["chess", 7]), ("goal", ["calculus"])):
            self.assertFalse(replay._setting_value(key, value), (key, value))
        self.assertTrue(replay._setting_value("interests", []))
        self.assertTrue(replay._setting_value("goal", None))


# --- quizzes the engine refuses, amends, and what is named ----------------------------------------------

class QuizCasesTest(ReplayCase):

    def test_an_amended_quiz_is_recorded_as_it_was_then_amended_again(self):
        quiz = standard_quiz("MA")
        quiz_id = self.mine.quiz(at(40), "alg_008", quiz, wrong=("q1",))
        self.mine.amend(at(45), quiz_id, {"q1": {"verdict": "correct", "basis": "key_error"}})
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz"])
        self.assertIn("(9 of 10)", reply["carried"][0]["text"], "recorded as it was first marked")
        self.assertIn("correction", reply["carried"][1]["text"])
        types = [event["type"] for event in self.replayed()]
        self.assertEqual(types, ["quiz_new", "quiz_submit", "quiz_record", "quiz_amend"])
        record = store.load_quiz_record(self.mine.home, reply["carried"][1]["now"])
        self.assertEqual(record["score"]["correct"], 10)
        self.assertEqual(record["amended"]["q1"]["basis"], "key_error")
        self.assertHealthy()

    def test_a_test_out_over_its_daily_limit_is_named(self):
        self.other.quiz(at(40), "alg_010", standard_quiz("OT"), kind="testout",
                        wrong=("q1", "q2", "q3", "q4", "q5", "q6"))
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout")
        aside = self.set_aside()
        reply = self.replay(aside)
        item = reply["not_carried"][0]
        self.assertEqual(item["code"], "E_TESTOUT_LIMIT")
        self.assertKeptOnly(reply, item["quiz_id"])
        self.assertIn("already tested out of on your other device, and its next test-out was not open yet",
                      item["text"])
        self.assertIn("tested out of today", item["detail"], "the engine's own words are kept for the tutor")
        self.assertNotIn(item["detail"], item["text"])
        self.assertIsNone(store.read_pending(self.mine.home), "nothing left open")
        self.assertHealthy()

    def test_a_replayed_test_out_takes_the_request_for_it_off_the_newer_record(self):
        other = self.other
        entry = {"id": "alg_010", "kind": "testout", "date": "2026-12-21"}

        def ask(state):
            state["requests"] = [entry]
            return store.commit(other.home, state, "request", dict(entry), at(40))
        other.command(at(40), ask)
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout")
        aside = self.set_aside()
        self.assertEqual(store.load(self.mine.home)["requests"], [entry], "the newer record asks for it")
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(store.load(self.mine.home)["requests"], [])
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new", "quiz_submit", "quiz_record"])
        self.assertHealthy()

    def test_a_quiz_in_progress_that_repeats_a_question_is_named(self):
        asked = review_quiz("OR")
        self.other.quiz(at(40), "alg_003", asked, kind="review")
        mine = review_quiz("MP")
        mine[0] = copy.deepcopy(asked[0])
        self.mine.quiz(at(45), "alg_003", mine, kind="review", record=False)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["carried"], [])
        item = reply["not_carried"][0]
        self.assertEqual(item["code"], "E_STALE_QUIZ")
        self.assertIn("you were in the middle of could not be opened again", item["text"])
        self.assertIn("repeats a question your other device already asked", item["text"])
        self.assertIsNone(reply["pending_quiz"])
        self.assertHealthy()

    def test_a_quiz_in_progress_left_unanswered_past_its_time_is_named_as_expired(self):
        self.mine.quiz(at(40), "alg_003", review_quiz("MP"), kind="review", record=False, answer=False)
        aside = self.set_aside()
        reply = self.replay(aside, now=at(40 + 60 * C.PENDING_QUIZ_TTL_HOURS + 1))
        self.assertEqual(reply["carried"], [])
        self.assertIn("had expired", reply["not_carried"][0]["text"])
        self.assertIsNone(store.read_pending(self.mine.home))

    def test_an_unanswered_quiz_in_progress_is_opened_again_waiting_for_answers(self):
        self.mine.quiz(at(40), "alg_003", review_quiz("MP"), kind="review", record=False, answer=False)
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz in progress"])
        self.assertIn("waiting for your answers", reply["carried"][0]["text"])
        self.assertFalse(reply["pending_quiz"]["answered"])
        self.assertEqual(quizflow.status(self.mine.home, store.load(self.mine.home), at(151))["phase"],
                         "awaiting_answers")

    def test_a_quiz_the_newer_record_holds_in_progress_blocks_none_of_its_own_answers(self):
        # This device started a quiz and saved (with a note); the other device loaded that save.
        quiz = review_quiz("MP")
        self.mine.quiz(at(40), "alg_003", quiz, kind="review", record=False, answer=False)
        self.mine.note(at(41), "Saved with the quiz open")
        shutil.rmtree(self.other.home)
        self.other = self.mine.copy_to(self.other.home)
        self.other.note(at(60), "Studied a little on the other device")
        point = self.mine.last_seq()
        later = at(45)
        self.mine.command(later, lambda state: quizflow.submit(self.mine.home, state, CUR, answers_for(quiz), later))
        last = at(46)
        self.mine.command(last, lambda state: quizflow.record(self.mine.home, state, CUR, judgments_for(quiz),
                                                              None, last))
        aside = self.set_aside(point=point)
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        types = [event["type"] for event in self.replayed()]
        self.assertEqual(types, ["quiz_submit", "quiz_record"], "the quiz the record held was used, not a new one")
        self.assertIsNone(store.read_pending(self.mine.home))
        self.assertHealthy()

    def test_a_mixed_review_whose_reviews_are_now_different_is_named_and_leaves_no_plan(self):
        self.other.quiz(at(36), "alg_004", review_quiz("O4"), kind="review")
        self.other.quiz(at(40), "alg_006", review_quiz("O6"), kind="review")
        mixed, _concepts = self.mine.sheet(at(35), "MM")
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(reply["not_carried"][0]["quiz_id"], mixed)
        self.assertKeptOnly(reply, mixed)
        self.assertIn("reviews due on this record are now different", reply["not_carried"][0]["text"])
        self.assertIsNone(store.read_pending(self.mine.home), "the plan made to try it was taken back")
        self.assertHealthy()

    def test_placement_a_skip_an_import_a_rebuild_and_an_unknown_change_are_named(self):
        mine = self.mine
        mine.event(at(40), "placement", {"n_seeded": 3})
        mine.event(at(41), "placement_skip", {})
        mine.event(at(42), "import", {"from": "an export"})
        mine.event(at(43), "rebuild", {"sections": [], "concepts": 0})
        mine.event(at(44), "from_a_newer_etta", {})
        mine.event(at(45), "quiz_discard", {"quiz_id": None, "damaged": True})
        aside = self.set_aside()
        lines = history_lines(mine.home)
        reply = self.replay(aside)
        self.assertEqual(reply["carried"], [])
        self.assertEqual(self.kinds(reply["not_carried"]), ["placement", "placement", "import", "rebuild", "other"])
        texts = [item["text"] for item in reply["not_carried"]]
        self.assertIn("placement check from December 21 was not added", texts[0])
        self.assertIn("Skipping placement on December 21", texts[1])
        self.assertIn("update Etta on this device", texts[4])
        self.assertEqual(history_lines(mine.home), lines, "none of them is replayed")

    def test_a_project_record_without_its_evaluation_is_named_and_its_feedback_kept(self):
        out = self.mine.project(at(40))
        os.remove(self.mine.path(out["evaluation_path"]))      # as a record from before evaluation files
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["not_carried"]), ["project"])
        self.assertIn("can be reviewed again", reply["not_carried"][0]["text"])
        self.assertTrue(os.path.isfile(self.mine.path(out["feedback_path"])), "the feedback file is copied")
        self.assertNotIn(PID, store.load(self.mine.home).get("projects") or {})

    def test_a_chart_drawn_differently_on_each_device_keeps_the_newer_one_and_is_named(self):
        self.other.write("charts/slope-field.svg", "<svg>theirs</svg>\n", at(40))
        self.mine.write("charts/slope-field.svg", "<svg>mine</svg>\n", at(45))
        aside = self.set_aside()
        reply = self.replay(aside)
        with open(self.mine.path("charts/slope-field.svg"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "<svg>theirs</svg>\n")
        self.assertEqual(reply["not_carried"][0]["paths"], ["charts/slope-field.svg"])
        self.assertIn("its own version of charts/slope-field.svg", reply["not_carried"][0]["text"])


# --- a computer's sitting replayed days later ---------------------------------------------------------

class DaysLaterTest(ReplayCase):

    def test_work_from_an_earlier_day_goes_under_today_and_the_reply_says_so(self):
        self.mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        self.mine.note(at(40), "Prefers short sessions")
        tomorrow = at(24 * 60)
        self.other.note(tomorrow, "Studied on the phone")
        aside = self.set_aside()
        today = START + timedelta(days=3, hours=1)              # December 24, 11:00 for the learner
        reply = self.replay(aside, now=today)
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "note"])
        self.assertEqual(reply["moved"]["from"], ["2026-12-21"])
        self.assertEqual(reply["moved"]["to"], "2026-12-24")
        self.assertIn("The work from December 21 is recorded under December 24", reply["say"])
        self.assertIn("so December 21 does not count as a study day.", reply["say"])
        self.assertIn("The day streak this device had was not carried over: your streak restarts, and stands at "
                      "1 day.", reply["say"])
        self.assertEqual(store.load(self.mine.home)["streak"]["current"], 1)
        self.assertEqual(reply["moved"]["text"], reply["say"][reply["say"].index("The work from"):])
        replayed = self.replayed()
        self.assertEqual(replayed[0]["at"], iso(today))
        self.assertTrue(all(event["date"] == "2026-12-24" for event in replayed))
        record = store.load_quiz_record(self.mine.home, reply["carried"][0]["now"])
        self.assertEqual(record["date"], "2026-12-24")
        self.assertTrue(reply["carried"][0]["now"].startswith("q-20261224-"))
        self.assertHealthy()

    def test_a_streak_the_record_kept_up_is_said_to_count_its_own_days_alone(self):
        # The work joins the record's own run of days, so the reply gives the record's streak and not
        # the one this device showed.
        self.mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        self.mine.quiz(at(45), "alg_002", review_quiz("MS"), kind="review")
        for day, cid, tag in ((1, "alg_003", "OA"), (2, "alg_005", "OB")):
            self.other.quiz(at(day * 24 * 60), cid, review_quiz(tag), kind="review")
        self.assertEqual(self.other.state()["streak"]["current"], 2)
        reply = self.replay(self.set_aside(), now=START + timedelta(days=3, hours=1))
        self.assertEqual(reply["moved"]["from"], ["2026-12-21"])
        self.assertEqual(store.load(self.mine.home)["streak"]["current"], 3)
        self.assertIn("The day streak this device had was not carried over: your streak is counted from the days "
                      "in this record alone, and stands at 3 days.", reply["say"])
        self.assertNotIn("restarts", reply["say"])
        self.assertPlain(reply)

    def test_a_streak_that_ran_out_before_the_work_was_added_is_not_given_as_standing(self):
        # A note is not study, so the record's streak ended with its last study day, the 23rd.
        self.mine.note(at(35), "A note from the 21st")
        for day, cid, tag in ((1, "alg_003", "OA"), (2, "alg_005", "OB")):
            self.other.quiz(at(day * 24 * 60), cid, review_quiz(tag), kind="review")
        reply = self.replay(self.set_aside(), now=START + timedelta(days=9, hours=1))
        self.assertEqual(reply["moved"]["to"], "2026-12-30")
        self.assertEqual(store.load(self.mine.home)["streak"]["current"], 2, "as stored on the 23rd")
        self.assertIn("The day streak this device had was not carried over: your streak starts again the next "
                      "time you study.", reply["say"])
        self.assertNotIn("stands at", reply["say"])
        self.assertPlain(reply)

    def test_the_gap_after_the_newest_event_is_the_engine_constant(self):
        self.mine.note(at(35), "One")
        self.mine.note(at(36), "Two")
        self.other.note(at(50), "Three")
        aside = self.set_aside()
        with mock.patch.object(C, "REPLAY_GAP_SECONDS", 300):
            self.replay(aside)
        self.assertEqual([event["at"] for event in self.replayed()], [iso(at(55)), iso(at(60))])

    # The replay dates nothing after today: where the minute it leaves between events would cross midnight,
    # the event is stamped without it, so events may share a second.

    LATE = START + timedelta(days=1, hours=13, minutes=58)      # December 22, 23:58 for the learner
    TODAY = "2026-12-22"

    def added_two_minutes_before_midnight(self):
        """This device's sitting of December 21 (twelve events), added to the record at 23:58 on
        December 22."""
        mine = self.mine
        mine.quiz(at(35), "trig_001", with_set(review_quiz("MR"), 50), kind="review", wrong=("q1", "q2", "q3"))
        mine.quiz(at(40), "trig_001", choice_quiz("MRT", 4, transfers=0), kind="retry")
        mine.lesson(at(45), "alg_008", "Notes.")
        mine.note(at(52), "Prefers short sessions")
        mine.quiz(at(55), "alg_001", review_quiz("MS"), kind="review")
        self.other.note(at(24 * 60), "Studied on the phone")
        return self.replay(self.set_aside(), now=self.LATE)

    def quiz_at(self, when, cid, tag):
        """A whole review on this device, its three commands in one second."""
        mine, quiz = self.mine, review_quiz(tag)
        mine.command(when, lambda state: quizflow.new(mine.home, state, CUR, cid, "review", copy.deepcopy(quiz), when))
        mine.command(when, lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), when))
        return mine.command(when, lambda state: quizflow.record(mine.home, state, CUR, judgments_for(quiz), None, when))

    def status(self, when):
        code, out = etta.run(["--home", self.mine.home, "--now", iso(when), "status"])
        self.assertEqual(code, 0, out)
        return out

    def test_a_sitting_added_just_before_midnight_is_dated_today_and_nothing_is_dated_tomorrow(self):
        reply = self.added_two_minutes_before_midnight()
        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "quiz", "lesson", "note", "quiz"])
        self.assertEqual(reply["not_carried"], [])
        replayed = self.replayed()
        self.assertEqual(len(replayed), 12)
        self.assertEqual(set(event["date"] for event in replayed), set((self.TODAY,)))
        times = [clock.parse_iso(event["at"]) for event in replayed]
        self.assertEqual(set(clock.today(SETTINGS, when).isoformat() for when in times), set((self.TODAY,)))
        self.assertEqual(times, sorted(times), "the order of the sitting is kept")
        self.assertEqual(times[:2], [self.LATE, self.LATE + timedelta(minutes=1)], "a minute apart while the day lasts")
        self.assertEqual(set(times[2:]), set((self.LATE + timedelta(minutes=1),)), "then without the minute")
        self.assertEqual(reply["moved"]["from"], ["2026-12-21"])
        self.assertEqual(reply["moved"]["to"], self.TODAY)
        self.assertIn("The work from December 21 is recorded under December 22, the day it was added here, so "
                      "December 21 does not count as a study day.", reply["say"])
        self.assertNotIn("December 23", reply["say"])
        state = store.load(self.mine.home)
        self.assertEqual((state["streak"]["current"], state["streak"]["last_active"]), (1, self.TODAY))
        self.assertEqual(sorted(state["xp"]["by_day"]), [self.TODAY])
        self.assertEqual(state["xp"]["by_day"][self.TODAY], state["xp"]["total"])
        self.assertNotIn("2026-12-23", state["activity"]["seconds"])
        self.assertEqual(store.row(state, "alg_008")["lesson_done"], self.TODAY)
        row = store.row(state, "alg_001")
        self.assertEqual((row["last_attempt"], row["last_correct"]), (self.TODAY, self.TODAY))
        self.assertEqual(row["due"], (clock.parse_date(self.TODAY) + timedelta(days=row["interval"])).isoformat(),
                         "the next review is counted from today")
        self.assertHealthy()

    def test_what_quizlog_gives_for_a_recorded_quiz_goes_to_quiz_record_as_it_is(self):
        # first_judgments may also give "key_credited", the answers the checker no longer credits, and
        # `quiz record` needs them. So the replay must hand on all of what quizlog gave.
        self.mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        self.other.note(at(40), "Studied on the phone")
        given, sent = [], []
        first_judgments, record = quizlog.first_judgments, quizflow.record

        def gave(quiz_record):
            given.append(first_judgments(quiz_record))
            return given[-1]

        def recorded(home, state, cur, judgments, *rest, **named):
            sent.append(judgments)
            return record(home, state, cur, judgments, *rest, **named)

        with mock.patch.object(quizlog, "first_judgments", gave), mock.patch.object(quizflow, "record", recorded):
            reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(len(sent), 1)
        self.assertIsInstance(sent[0], dict)
        self.assertIn("judgments", sent[0])
        self.assertTrue(any(sent[0] is found for found in given), "the very table quizlog gave, not a part of it")

    def test_two_quizzes_on_one_topic_replayed_in_one_second_are_two_quizzes(self):
        # Events that share a second keep their order by sequence number.
        reply = self.added_two_minutes_before_midnight()
        first, retry = [item for item in reply["carried"] if item.get("concept") is None
                        and item["kind"] == "quiz"][:2]
        self.assertEqual((first["now"], retry["now"]), ("q-20261222-235800-trig_001", "q-20261222-235900-trig_001"))
        records = [store.load_quiz_record(self.mine.home, item["now"]) for item in (first, retry)]
        self.assertEqual([record["kind"] for record in records], ["review", "retry"])
        self.assertEqual([record["date"] for record in records], [self.TODAY, self.TODAY])
        self.assertEqual([(record["score"]["correct"], record["score"]["total"]) for record in records],
                         [(2, 5), (4, 4)])
        starts = [event for event in self.replayed() if event["type"] == "quiz_new"]
        self.assertEqual(len(set(event["payload"]["quiz_id"] for event in starts)), 3)
        last = [event for event in starts if event["payload"]["concept"] == "alg_001"][0]
        self.assertEqual(last["at"], iso(self.LATE + timedelta(minutes=1)), "started in a second other events share")

    def test_two_quizzes_on_one_topic_started_in_the_very_same_second_get_two_ids(self):
        # Added in the day's last minute, every event of the sitting shares one second.
        mine = self.mine
        mine.quiz(at(35), "trig_001", with_set(review_quiz("MR"), 50), kind="review", wrong=("q1", "q2", "q3"))
        mine.quiz(at(40), "trig_001", choice_quiz("MRT", 4, transfers=0), kind="retry")
        self.other.note(at(24 * 60), "Studied on the phone")
        last_minute = self.LATE + timedelta(seconds=90)             # 23:59:30
        reply = self.replay(self.set_aside(), now=last_minute)
        self.assertEqual(set(event["at"] for event in self.replayed()), set((iso(last_minute),)))
        self.assertEqual([item["now"] for item in reply["carried"]],
                         ["q-20261222-235930-trig_001", "q-20261222-235930-trig_001-2"])
        self.assertEqual([store.load_quiz_record(mine.home, item["now"])["kind"] for item in reply["carried"]],
                         ["review", "retry"])
        self.assertHealthy()

    def test_status_lists_a_review_and_its_retry_added_in_one_second_in_the_order_they_were_taken(self):
        # The two ids differ only in the retry's "-2", and by file name the retry would come first.
        mine = self.mine
        before = store.row(store.load(mine.home), "trig_001")["mastery"]
        mine.quiz(at(35), "trig_001", with_set(review_quiz("MR"), 50), kind="review", wrong=("q1", "q2", "q3"))
        mine.quiz(at(40), "trig_001", choice_quiz("MRT", 4, transfers=0), kind="retry")
        self.other.note(at(24 * 60), "Studied on the phone")
        last_minute = self.LATE + timedelta(seconds=90)             # 23:59:30
        reply = self.replay(self.set_aside(), now=last_minute)
        ids = [item["now"] for item in reply["carried"]]
        self.assertEqual(ids, ["q-20261222-235930-trig_001", "q-20261222-235930-trig_001-2"])
        self.assertEqual(store.quiz_ids_on(mine.home, clock.parse_date(self.TODAY)), ids)
        done = self.status(last_minute + timedelta(seconds=5))["done_today"]
        self.assertEqual([(quiz["kind"], quiz["score"]) for quiz in done["quizzes"]],
                         [("review", "2 of 5 right"), ("retry", "4 of 4 right")])
        now = store.row(store.load(mine.home), "trig_001")["mastery"]
        self.assertEqual((before, done["concepts"][0]["mastery_start"]), (1.0, 100))
        self.assertEqual(done["concepts"][0]["mastery_now"], round(now * 100))
        self.assertLess(done["concepts"][0]["mastery_now"], 100, "it fell over the two quizzes")

    def test_status_lists_quizzes_on_two_topics_added_in_one_second_in_the_order_they_were_taken(self):
        # By id "alg_002" would come first; the day's recording events tell the order.
        mine = self.mine
        mine.quiz(at(35), "trig_001", review_quiz("MR"), kind="review")
        mine.quiz(at(40), "alg_002", review_quiz("RA"), kind="review")
        self.other.note(at(24 * 60), "Studied on the phone")
        last_minute = self.LATE + timedelta(seconds=90)
        reply = self.replay(self.set_aside(), now=last_minute)
        ids = [item["now"] for item in reply["carried"]]
        self.assertEqual(ids, ["q-20261222-235930-trig_001", "q-20261222-235930-alg_002"])
        self.assertEqual(store.quiz_ids_on(mine.home, clock.parse_date(self.TODAY)), ids)
        done = self.status(last_minute + timedelta(seconds=5))["done_today"]
        self.assertEqual([quiz["title"] for quiz in done["quizzes"]],
                         [store.load_quiz_record(mine.home, quiz_id)["title"] for quiz_id in ids])

    def test_a_real_action_after_a_sitting_added_just_before_midnight_finds_one_study_day(self):
        self.added_two_minutes_before_midnight()
        soon = self.LATE + timedelta(seconds=20)
        today = self.status(soon)["done_today"]
        self.assertEqual(len(today["quizzes"]), 3)
        self.assertEqual(len(today["lessons"]), 1)
        self.assertEqual(today["xp"], store.load(self.mine.home)["xp"]["total"])
        # The learner goes on at once: a review, still on December 22.
        self.quiz_at(soon, "alg_002", "RA")
        state = store.load(self.mine.home)
        self.assertEqual((state["streak"]["current"], state["streak"]["last_active"]), (1, self.TODAY))
        self.assertEqual(sorted(state["xp"]["by_day"]), [self.TODAY])
        self.assertEqual(len(self.status(soon + timedelta(seconds=10))["done_today"]["quizzes"]), 4)
        # The next morning is the second study day.
        morning = START + timedelta(days=2)
        self.assertIsNone(self.status(morning).get("done_today"))
        self.quiz_at(morning, "alg_003", "RB")
        state = store.load(self.mine.home)
        self.assertEqual((state["streak"]["current"], state["streak"]["last_active"]), (2, "2026-12-23"))
        self.assertEqual(sorted(state["xp"]["by_day"]), [self.TODAY, "2026-12-23"])
        self.assertEqual(len(self.status(morning + timedelta(minutes=1))["done_today"]["quizzes"]), 1)
        self.assertHealthy()

    def test_a_record_whose_newest_event_is_dated_after_today_keeps_its_order_and_its_date(self):
        # The other device's clock ran three days ahead. Every event takes the record's newest time: an
        # earlier one would make the history run backward, a later one would go further into the future.
        self.mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        self.mine.note(at(40), "Prefers short sessions")
        ahead = at(3 * 24 * 60 + 13 * 60 + 59)                      # December 24, 23:59 for the learner
        self.other.note(ahead, "Written with the clock ahead")
        reply = self.replay(self.set_aside(), now=at(150))
        self.assertEqual(self.kinds(reply["carried"]), ["quiz", "note"])
        replayed = self.replayed()
        self.assertEqual(set(event["at"] for event in replayed), set((iso(ahead),)))
        self.assertEqual(set(event["date"] for event in replayed), set(("2026-12-24",)))
        self.assertEqual((reply["moved"]["from"], reply["moved"]["to"]), (["2026-12-21"], "2026-12-24"))
        self.assertIn("The work from December 21 is recorded under December 24, the date of the newest work this "
                      "record already held, so December 21 does not count as a study day.", reply["say"])
        self.assertNotIn("the day it was added here", reply["say"])
        self.assertHealthy()

    def test_an_event_whose_own_time_is_after_today_keeps_that_time(self):
        # This device's clock ran ahead. A replayed event is never stamped before its own time.
        tomorrow = at(24 * 60 + 5)
        self.mine.note(tomorrow, "Written with the clock ahead")
        self.other.note(at(40), "Asks for diagrams")
        reply = self.replay(self.set_aside(), now=at(150))
        self.assertEqual([event["at"] for event in self.replayed()], [iso(tomorrow)])
        self.assertIsNone(reply["moved"])

    # Work that follows, in the sitting, an event this device itself dated after today is recorded under
    # that event's date: no event is stamped before the newest one.

    SITTING_S_OWN = ("The work from December 21 is recorded under December 26, the date this device gave to "
                     "earlier work in that sitting, so December 21 does not count as a study day.")

    def test_work_recorded_under_a_date_the_sitting_itself_brought_is_not_said_to_follow_the_record(self):
        ahead = at(40) + timedelta(days=5)
        self.mine.note(ahead, "Written while the clock ran ahead")
        self.mine.note(at(50), "Written after the clock was put right")
        self.other.note(at(45), "Studied on the phone")
        reply = self.replay(self.set_aside(), now=START + timedelta(days=1, hours=1))
        self.assertEqual([(event["at"], event["date"]) for event in self.replayed()],
                         [(iso(ahead), "2026-12-26")] * 2)
        self.assertEqual((reply["moved"]["from"], reply["moved"]["to"]), (["2026-12-21"], "2026-12-26"))
        self.assertIn(self.SITTING_S_OWN, reply["say"])
        self.assertNotIn("this record already held", reply["say"])
        self.assertNotIn("the day it was added here", reply["say"])
        self.assertPlain(reply)
        self.assertHealthy()

    def test_the_sitting_s_own_date_is_named_when_it_is_later_than_the_record_s_date_after_today(self):
        # Both clocks ran ahead, and the work goes under the later date.
        self.mine.note(at(40) + timedelta(days=5), "Written while the clock ran ahead")
        self.mine.note(at(50), "Written after the clock was put right")
        self.other.note(at(45) + timedelta(days=3), "Written with the other clock ahead")
        reply = self.replay(self.set_aside(), now=START + timedelta(days=1, hours=1))
        self.assertIn(self.SITTING_S_OWN, reply["say"])

    def test_the_record_s_date_is_named_when_it_is_later_than_the_one_the_sitting_brought(self):
        self.mine.note(at(40) + timedelta(days=2), "Written while the clock ran ahead")
        self.mine.note(at(50), "Written after the clock was put right")
        self.other.note(at(45) + timedelta(days=3), "Written with the other clock ahead")
        reply = self.replay(self.set_aside(), now=START + timedelta(days=1, hours=1))
        self.assertEqual((reply["moved"]["from"], reply["moved"]["to"]), (["2026-12-21", "2026-12-23"], "2026-12-24"))
        self.assertIn("The work from December 21 and December 23 is recorded under December 24, the date of the "
                      "newest work this record already held, so", reply["say"])

    def test_a_step_without_a_time_of_its_own_is_not_dated_tomorrow_either(self):
        # The times of the quiz in progress cannot be read, so it is stamped from the record alone.
        newest = self.LATE + timedelta(seconds=90)                  # 23:59:30
        state = {"settings": dict(SETTINGS), "updated_at": iso(newest)}
        runner = replay._Replay(self.mine.home, os.path.join(self.tmp, "aside"), {}, CUR, self.LATE)
        self.assertEqual(runner._stamp({"at": None}, state), newest)
        state["updated_at"] = iso(self.LATE - timedelta(hours=1))
        self.assertEqual(runner._stamp({"at": None}, state), self.LATE)

    def devices_whose_day_is(self, offset, first):
        """`self.other` and `self.mine` again, for a learner whose local time is `offset` minutes
        from UTC, sharing a history begun at `first`."""
        root = tempfile.mkdtemp(prefix="at-", dir=self.tmp)
        with mock.patch.dict(SETTINGS, {"utc_offset_minutes": offset}):
            self.other = Device(os.path.join(root, "other", "Etta"))
            self.other.init(first)
        self.other.note(first + timedelta(minutes=1), "Likes worked examples")
        self.mine = self.other.copy_to(os.path.join(root, "mine", "Etta"))

    def test_the_sentence_names_the_days_the_record_holds_whatever_the_time_zone(self):
        cases = ((2026, 6, 13, ["2026-06-13"], "2026-06-14", "June 13", "June 14"),
                 (2026, 12, 31, ["2026-12-31"], "2027-01-01", "December 31, 2026", "January 1"))
        for offset in (-720, -300, 0, 660, 720, 780, 840):
            for year, month, day, days_from, day_to, was, now in cases:
                with self.subTest(offset=offset, day=days_from[0]):
                    zone = timezone(timedelta(minutes=offset))
                    studied = datetime(year, month, day, 8, 0, tzinfo=zone).astimezone(timezone.utc)
                    self.devices_whose_day_is(offset, studied - timedelta(hours=1))
                    self.mine.note(studied, "Prefers short sessions")
                    self.other.note(studied + timedelta(hours=25), "Asks for diagrams")
                    added = studied + timedelta(hours=30)           # 14:00 the next day, for the learner
                    reply = self.replay(self.set_aside(), now=added)
                    self.assertEqual((reply["moved"]["from"], reply["moved"]["to"]), (days_from, day_to))
                    self.assertEqual([event["date"] for event in self.replayed()], [day_to])
                    self.assertEqual([event["at"] for event in self.replayed()], [iso(added)])
                    self.assertTrue(reply["moved"]["text"].startswith(
                        "The work from %s is recorded under %s, the day it was added here, so %s does not count "
                        "as a study day. " % (was, now, was)), reply["moved"]["text"])


# --- interrupted and resumed --------------------------------------------------------------------------

class ASettingChangedOnBothDevicesResumed(ReplayCase):
    def setUp(self):
        ReplayCase.setUp(self)
        self.other.set(at(40), "days_per_week", 3)
        self.mine.set(at(56), "days_per_week", 4)
        self.aside = self.set_aside()
        self.twin = Device(os.path.join(self.tmp, "twin", "Etta"))
        shutil.copytree(self.mine.home, self.twin.home, copy_function=shutil.copy2)
        twin_aside = syncids.sync_path(self.twin.home, syncids.ASIDE_DIR, os.path.basename(self.aside))
        self.whole = replay.run(self.twin.home, twin_aside, at(150), cur=CUR)

    def test_the_later_change_is_said_to_be_kept_over_the_other_device_s_either_way(self):
        self.assertIn("changed on both devices", self.whole["say"])
        self.assertIn("this device's later change", self.whole["carried"][0]["text"])
        real = replay._Replay._finish
        stopped = []

        def finish(this, step, outcome, item):
            if step.get("action") == "setting" and not stopped:
                stopped.append(1)
                raise RuntimeError("the session ended here")
            return real(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", finish):
            with self.assertRaises(RuntimeError):
                self.replay(self.aside)
        self.assertEqual(store.load(self.mine.home)["settings"]["days_per_week"], 4, "the setting landed")
        reply = self.replay(self.aside)
        self.assertEqual(reply["carried"], self.whole["carried"])
        self.assertEqual(reply["say"], self.whole["say"])
        self.assertEqual(history_lines(self.mine.home), history_lines(self.twin.home))
        self.assertHealthy()


class ResumeTest(ReplayCase):
    """A sitting with every kind of step, replayed in pieces or interrupted, ends exactly as a
    replay in one go does."""

    def setUp(self):
        ReplayCase.setUp(self)
        mine = self.mine
        mine.quiz(at(35), "alg_001", review_quiz("MR"), kind="review")
        mine.lesson(at(40), "alg_008", "Notes.")
        mine.quiz(at(50), "alg_008", standard_quiz("MS"))
        mine.note(at(55), "Prefers short sessions")
        mine.set(at(56), "days_per_week", 4)
        mine.project(at(58))
        mine.quiz(at(62), "alg_003", review_quiz("MP"), kind="review", record=False)
        self.other.note(at(70), "Asks for diagrams")
        self.aside = self.set_aside()
        self.twin = Device(os.path.join(self.tmp, "twin", "Etta"))
        shutil.copytree(self.mine.home, self.twin.home, copy_function=shutil.copy2)
        twin_aside = syncids.sync_path(self.twin.home, syncids.ASIDE_DIR, os.path.basename(self.aside))
        self.whole = replay.run(self.twin.home, twin_aside, at(150), cur=CUR)

    def assertSameAsWhole(self, reply):
        self.assertTrue(reply["done"])
        self.assertEqual(reply["carried"], self.whole["carried"])
        self.assertEqual(reply["not_carried"], self.whole["not_carried"])
        self.assertEqual(reply["say"], self.whole["say"])
        self.assertEqual(history_lines(self.mine.home), history_lines(self.twin.home))
        self.assertEqual(store.load(self.mine.home)["xp"], store.load(self.twin.home)["xp"])
        self.assertHealthy()

    def test_a_replay_in_pieces_ends_as_one_in_one_go(self):
        replies = []
        while not replies or not replies[-1]["done"]:
            replies.append(self.replay(self.aside, limit=2))
            self.assertLess(len(replies), 40)
        self.assertGreater(len(replies), 3)
        self.assertFalse(replies[0]["done"])
        self.assertIn("The rest is still being added.", replies[0]["say"])
        self.assertSameAsWhole(replies[-1])

    def test_what_the_replay_reads_as_a_quiz_s_event_and_as_the_quiz_in_progress_fits_its_declaration(self):
        # Nothing checks these declared types while the engine runs. The watch does not reach the methods
        # of _Replay; tests/test_typed.py covers the fields they read.
        with ArgumentWatch() as watch:
            replies = []
            while not replies or not replies[-1]["done"]:
                replies.append(self.replay(self.aside, limit=2))
                self.assertLess(len(replies), 40)
        self.assertSameAsWhole(replies[-1])
        self.assertEqual(watch.found, [])
        for name in ("replay._quiz_payload", "replay._same_questions"):
            self.assertIn(name, watch.functions)

    def test_an_event_that_landed_before_its_progress_was_kept_is_not_replayed_twice(self):
        real = replay._Replay._finish
        state = {"stopped": False}

        def finish(this, step, outcome, item):
            if step.get("action") == "quiz_record" and not state["stopped"]:
                state["stopped"] = True
                raise RuntimeError("the session ended here")
            return real(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", finish):
            with self.assertRaises(RuntimeError):
                self.replay(self.aside)
        records = [event for event in self.replayed() if event["type"] == "quiz_record"]
        self.assertEqual(len(records), 1, "the quiz landed before the session ended")
        self.assertSameAsWhole(self.replay(self.aside))

    LANDING = ("quiz_start", "quiz_submit", "quiz_record", "lesson_start", "lesson_done", "note", "setting",
               "project_record")

    def stop_after_landing(self, action):
        """Replay until the first step of this action has written its event, and stop before its
        progress is kept. Returns the step."""
        real = replay._Replay._finish
        stopped = []

        def finish(this, step, outcome, item):
            if step.get("action") == action and not stopped:
                stopped.append(dict(step))
                raise RuntimeError("the session ended here")
            return real(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", finish):
            with self.assertRaises(RuntimeError):
                self.replay(self.aside)
        self.assertEqual(len(stopped), 1)
        return stopped[0]

    def landed_then_carried_on(self, action):
        landed = []
        real = replay._Replay._landed

        def spy(this, step):
            found = real(this, step)
            landed.append((step.get("action"), found))
            return found

        self.stop_after_landing(action)
        before = len(self.replayed())
        with mock.patch.object(replay._Replay, "_landed", spy):
            reply = self.replay(self.aside)
        self.assertIn((action, True), landed, "the step was found in the record, not replayed again")
        self.assertSameAsWhole(reply)
        self.assertGreaterEqual(len(self.replayed()), before)

    def test_a_quiz_opened_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("quiz_start")

    def test_answers_put_in_before_their_progress_was_kept_are_said_as_in_one_go(self):
        self.landed_then_carried_on("quiz_submit")

    def test_a_quiz_recorded_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("quiz_record")

    def test_a_lesson_started_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("lesson_start")

    def test_a_lesson_done_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("lesson_done")

    def test_a_note_added_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("note")

    def test_a_setting_applied_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("setting")

    def test_a_project_review_added_before_its_progress_was_kept_is_said_as_in_one_go(self):
        self.landed_then_carried_on("project_record")

    def test_every_kind_of_step_the_sitting_holds_has_a_test_of_its_landing(self):
        actions = []
        real = replay._Replay._finish

        def finish(this, step, outcome, item):
            actions.append(step.get("action"))
            return real(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", finish):
            self.replay(self.aside)
        # A "files" step writes no event. The three actions not in this sitting are tested in
        # test_review_corrections and CorrectedPageTest.
        self.assertEqual(sorted(set(actions) - set(self.LANDING)), ["files"])
        self.assertEqual(sorted(set(self.LANDING) - set(actions)), [])
        self.assertEqual(sorted(set(replay._LANDS_AS) - set(self.LANDING)),
                         ["lesson_notes", "quiz_amend", "quiz_relabel"])

    def test_a_quiz_the_replay_started_and_could_not_record_is_taken_back(self):
        real = quizflow.record
        calls = []

        def record(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise EttaError("E_BAD_JUDGMENTS", "These judgments do not fit the quiz.", "Judge it again.")
            return real(*args, **kwargs)

        held = store.read_pending(self.mine.home)
        self.assertIsNone(held, "the newer record has no quiz in progress of its own")
        with mock.patch.object(quizflow, "record", record):
            reply = self.replay(self.aside)
        self.assertTrue(reply["done"])
        written = self.replayed()
        kinds = [event["type"] for event in read_events(self.mine.home)][self.newest_seq:]
        first = kinds.index("quiz_new")
        self.assertEqual(kinds[first:first + 3], ["quiz_new", "quiz_submit", "quiz_discard"],
                         "the quiz the replay started is closed by a discard, as `quiz discard` would")
        discard = [event for event in read_events(self.mine.home) if event["type"] == "quiz_discard"][-1]
        started = [event for event in written if event["type"] == "quiz_new"][0]
        self.assertEqual(discard["payload"]["quiz_id"], started["payload"]["quiz_id"])
        self.assertEqual((discard["payload"]["kind"], discard["payload"]["concept"]), ("review", "alg_001"))
        named = [item for item in reply["not_carried"] if item["kind"] == "quiz"]
        self.assertEqual(len(named), 1)
        self.assertNotIn("E_BAD_JUDGMENTS", reply["say"])
        # The rest of the sitting is carried, and the quiz left open is its last one.
        self.assertEqual(len(reply["carried"]), len(self.whole["carried"]) - 1)
        mine = store.read_pending(self.mine.home)
        self.assertEqual(mine["concept"], "alg_003")
        self.assertHealthy()
        again = self.replay(self.aside)
        self.assertEqual((again["carried"], again["not_carried"]), (reply["carried"], reply["not_carried"]))
        self.assertEqual(len(self.replayed()), len(written))

    def test_an_event_that_did_not_land_is_replayed_on_the_next_call(self):
        real = quizflow.record
        calls = []

        def record(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise EttaError("E_WRITE_FAILED", "The disk is full.", "Free some space.")
            return real(*args, **kwargs)

        with mock.patch.object(quizflow, "record", record):
            with self.assertRaises(EttaError) as caught:
                self.replay(self.aside)
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertIsNotNone(store.read_pending(self.mine.home), "its quiz is still open, answers in")
        self.assertSameAsWhole(self.replay(self.aside))
        self.assertNotIn("quiz_discard", [event["type"] for event in self.replayed()])

    def test_a_lost_progress_file_is_planned_afresh_without_repeating_anything(self):
        self.replay(self.aside, limit=4)
        os.remove(os.path.join(self.aside, replay.REPLAY_FILE))
        reply = self.replay(self.aside)
        self.assertTrue(reply["done"])
        self.assertEqual(history_lines(self.mine.home), history_lines(self.twin.home))
        self.assertGreater(reply["already"], 0, "what was replayed before is found in the record")
        self.assertHealthy()

    def test_a_damaged_progress_file_is_planned_afresh(self):
        self.replay(self.aside, limit=3)
        with open(os.path.join(self.aside, replay.REPLAY_FILE), "w", encoding="utf-8") as handle:
            handle.write('{"app": "Etta", "kind": "sitting-replay"')
        reply = self.replay(self.aside)
        self.assertTrue(reply["done"])
        self.assertEqual(history_lines(self.mine.home), history_lines(self.twin.home))


# --- refusals and the interface --------------------------------------------------------------------------

class RefusalTest(ReplayCase):

    def test_another_learners_sitting_is_refused_and_nothing_changes(self):
        stranger = Device(os.path.join(self.tmp, "stranger", "Etta"))
        stranger.init(at(5))                    # another moment, so another learner
        stranger.ready(at(6))
        point = stranger.last_seq()
        twin = stranger.copy_to(os.path.join(self.tmp, "stranger-twin", "Etta"))
        stranger.note(at(40), "Someone else")
        aside = os.path.join(self.tmp, "aside", "t1")
        replay.set_aside(stranger.home, point, aside, store_home=twin.home)
        lines = history_lines(self.mine.home)
        with self.assertRaises(EttaError) as caught:
            self.replay(aside)
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        self.assertTrue(caught.exception.fix)
        self.assertEqual(history_lines(self.mine.home), lines)
        self.assertFalse(os.path.exists(os.path.join(aside, replay.REPLAY_FILE)))

    def test_a_damaged_set_aside_copy_is_refused(self):
        self.mine.note(at(40), "Prefers short sessions")
        aside = self.set_aside()
        with open(os.path.join(aside, replayaside.EVENTS_FILE), "ab") as handle:
            handle.write(b"tampered\n")
        with self.assertRaises(EttaError) as caught:
            self.replay(aside)
        self.assertEqual(caught.exception.code, "E_BAD_FILE")

    def test_a_limit_must_be_a_whole_number(self):
        aside = self.set_aside()
        for limit in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                self.replay(aside, limit=limit)

    def test_the_interface_of_section_12_is_whole_here(self):
        self.assertIs(replay.common_point, replayaside.common_point)
        self.assertIs(replay.set_aside, replayaside.set_aside)
        self.assertIs(replay.write_sitting_file, replayaside.write_sitting_file)
        self.assertIs(replay.read_sitting_file, replayaside.read_sitting_file)
        self.assertTrue(callable(replay.run))
        self.assertEqual(replay.REPLAY_FILE, syncids.REPLAY_FILE)


# --- saved answers, preferences and requests --------------------------------------------------------

class PartwayAnswersAndPreferencesTest(ReplayCase):
    def ask(self, device, when, cid="alg_008", kind="lesson"):
        """`next <concept>` as etta.py records it: the request on the list, and its event."""
        entry = {"id": cid, "kind": kind, "date": "2026-12-21"}

        def add(state):
            state["requests"] = list(state.get("requests") or []) + [entry]
            return store.commit(device.home, state, "request", dict(entry), when)
        device.command(when, add)
        return entry

    def test_saved_answers_and_a_preference_are_carried_and_a_request_is_named(self):
        mine = self.mine
        quiz = review_quiz("MP")
        mine.quiz(at(40), "alg_003", quiz, kind="review", record=False, answer=False)
        given = {"q1": "b", "q2": "a"}
        mine.command(at(42), lambda state: quizflow.save(mine.home, state, {"answers": given}, at(42)))
        mine.command(at(44), lambda state: lessons.add_note(mine.home, state, "No more than three questions at a time",
                                                            at(44), preference=True))
        self.ask(mine, at(46))
        self.other.note(at(60), "Studied a little on the other device")
        aside = self.set_aside()
        reply = self.replay(aside)

        self.assertTrue(reply["done"])
        self.assertEqual(self.kinds(reply["not_carried"]), ["request"])
        asked = reply["not_carried"][0]
        self.assertEqual(asked["text"], "You had asked for the lesson on Multi-Step Equations next. That request "
                                        "was not carried over: ask again if you still want it.")
        self.assertEqual((asked["concept"], asked["request"]), ("alg_008", "lesson"))
        self.assertIn(asked["text"], reply["say"])
        self.assertEqual(store.load(mine.home).get("requests") or [], [], "a request is named, not replayed")
        self.assertEqual(sorted(self.kinds(reply["carried"])), ["note", "quiz in progress"])
        self.assertPlain(reply)
        for item in reply["carried"] + reply["not_carried"]:
            self.assertNotIn("does not know", item["text"])
        pending = store.read_pending(mine.home)
        self.assertEqual(pending.get("saved_answers"), given)
        self.assertIsNone(pending.get("answers"))
        state = store.load(mine.home)
        self.assertEqual([item["text"] for item in state["learner"]["preferences"]],
                         ["No more than three questions at a time"])
        self.assertEqual([item["text"] for item in state["learner"]["notes"]][0],
                         "Studied a little on the other device", "a preference is not filed among the notes")
        self.assertHealthy()
        again = self.replay(aside, now=at(200))
        self.assertEqual(again["carried"], reply["carried"])

    def test_a_test_out_asked_for_is_named_in_its_own_words(self):
        self.ask(self.mine, at(46), kind="testout")
        self.other.note(at(60), "Studied a little on the other device")
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["not_carried"]), ["request"])
        self.assertEqual(reply["not_carried"][0]["text"],
                         "You had asked to test out of Multi-Step Equations next. That request was not carried "
                         "over: ask again if you still want it.")
        self.assertEqual(reply["say"], reply["not_carried"][0]["text"])

    def test_a_request_the_sitting_itself_met_is_not_named(self):
        self.ask(self.mine, at(46))
        self.mine.lesson(at(48), "alg_008", "Two equations, one point where they meet.")
        self.other.note(at(60), "Studied a little on the other device")
        reply = self.replay(self.set_aside())
        self.assertEqual(reply["not_carried"], [])
        self.assertNotIn("asked", reply["say"])

    def test_a_request_the_sitting_itself_cleared_is_not_named(self):
        mine = self.mine
        self.ask(mine, at(46))

        def clear(state):
            state["requests"] = []
            return store.commit(mine.home, state, "requests_cleared", {"n": 1}, at(47))
        mine.command(at(47), clear)
        self.other.note(at(60), "Studied a little on the other device")
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])

    def test_a_request_asked_again_after_a_clearing_is_named(self):
        mine = self.mine
        self.ask(mine, at(45))

        def clear(state):
            state["requests"] = []
            return store.commit(mine.home, state, "requests_cleared", {"n": 1}, at(46))
        mine.command(at(46), clear)
        self.ask(mine, at(47), cid="alg_009")
        self.other.note(at(60), "Studied a little on the other device")
        reply = self.replay(self.set_aside())
        self.assertEqual([item["concept"] for item in reply["not_carried"]], ["alg_009"])

    def test_a_request_the_newer_record_holds_too_is_not_named(self):
        self.ask(self.mine, at(46))
        self.ask(self.other, at(60))
        reply = self.replay(self.set_aside())
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []), reply["say"])
        self.assertEqual([item["id"] for item in store.load(self.mine.home)["requests"]], ["alg_008"])

    def test_a_quiz_left_open_here_and_finished_on_the_other_device_is_not_reported_as_a_repeat(self):
        # Both devices hold the open quiz; the other one takes it to its end and saves first.
        mine = self.mine
        quiz = review_quiz("MP")
        mine.quiz(at(40), "alg_003", quiz, kind="review", record=False, answer=False)
        shutil.rmtree(self.other.home)
        self.other = mine.copy_to(self.other.home)
        other = self.other
        point = mine.last_seq()
        other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz), at(50)))
        other.command(at(51), lambda state: quizflow.record(other.home, state, CUR, judgments_for(quiz), None, at(51)))
        mine.note(at(55), "Wrote this before seeing the other device's work")
        aside = self.set_aside(point=point)
        reply = self.replay(aside)

        self.assertTrue(reply["done"])
        self.assertEqual(reply["not_carried"], [], "the finished quiz is not named as a repeated question")
        self.assertEqual(self.kinds(reply["carried"]), ["note"])
        self.assertIsNone(reply["pending_quiz"])
        self.assertIsNone(store.read_pending(mine.home))
        self.assertEqual(store.row(store.load(mine.home), "alg_003")["attempts"],
                         store.row(other.state(), "alg_003")["attempts"], "the quiz counts once")
        self.assertHealthy()


class RequestsAQuizMetTest(ReplayCase):
    """A request leaves the list in the save of the quiz that meets it, so only a request still on the
    list at the sitting's end is named."""

    def setUp(self):
        ReplayCase.setUp(self)
        self.other.note(at(100), "Studied a little on the other device")

    def ask(self, when, cid, kind="lesson"):
        mine = self.mine

        def add(state):
            today = clock.today(state["settings"], when)
            return requestlist.add(mine.home, state, CUR, cid, kind, today, when)
        out = mine.command(when, add)
        self.assertTrue(out["added"], out)

    def sitting(self):
        """The types of this device's own events since the common point."""
        return [event["type"] for event in self.mine.events() if event["seq"] > self.point]

    def requests_named(self, reply):
        return [(item["concept"], item["request"]) for item in reply["not_carried"] if item["kind"] == "request"]

    def test_a_requested_test_out_the_sitting_took_is_not_named(self):
        self.ask(at(40), "alg_010", "testout")
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout")
        self.assertEqual(self.mine.state()["requests"], [], "the test-out's own save took the request off")
        self.assertEqual(self.sitting(), ["request", "quiz_new", "quiz_submit", "quiz_record"],
                         "one command is one event: no save of the list after the quiz's own")
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(reply["not_carried"], [])
        self.assertNotIn("asked", reply["say"])
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new", "quiz_submit", "quiz_record"])
        self.assertEqual(store.load(self.mine.home).get("requests") or [], [])
        self.assertPlain(reply)
        self.assertHealthy()

    def test_a_requested_test_out_that_was_not_passed_is_not_named_either(self):
        # A test-out's request is met once the test-out is taken, pass or fail.
        self.ask(at(40), "alg_010", "testout")
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout",
                       wrong=("q1", "q2", "q3", "q4", "q5", "q6"))
        self.assertEqual(self.mine.state()["requests"], [])
        reply = self.replay(self.set_aside())
        self.assertEqual(self.requests_named(reply), [])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertNotIn("asked", reply["say"])
        self.assertHealthy()

    def test_a_lesson_request_met_by_the_topics_first_quiz_is_not_named(self):
        # Testing out of the topic meets the request for its lesson.
        self.ask(at(40), "alg_010")
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout")
        self.assertEqual(self.mine.state()["requests"], [])
        self.assertEqual(self.sitting(), ["request", "quiz_new", "quiz_submit", "quiz_record"])
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(reply["not_carried"], [])
        self.assertNotIn("asked", reply["say"])
        self.assertHealthy()

    def test_a_request_still_standing_beside_one_a_quiz_met_is_named(self):
        self.ask(at(38), "alg_011")
        self.ask(at(40), "alg_010", "testout")
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout")
        self.assertEqual([(item["id"], item["kind"]) for item in self.mine.state()["requests"]],
                         [("alg_011", "lesson")])
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(self.requests_named(reply), [("alg_011", "lesson")])
        self.assertEqual(reply["not_carried"][0]["text"],
                         "You had asked for the lesson on Literal Equations next. That request was not "
                         "carried over: ask again if you still want it.")
        self.assertIn(reply["not_carried"][0]["text"], reply["say"])
        self.assertEqual(store.load(self.mine.home).get("requests") or [], [], "a request is named, not replayed")
        self.assertHealthy()

    def test_a_request_asked_again_after_the_quiz_that_met_the_first_is_named(self):
        self.ask(at(40), "alg_010", "testout")
        self.mine.quiz(at(45), "alg_010", standard_quiz("MT"), kind="testout",
                       wrong=("q1", "q2", "q3", "q4", "q5", "q6"))
        self.ask(at(50), "alg_010")
        reply = self.replay(self.set_aside())
        self.assertEqual(self.requests_named(reply), [("alg_010", "lesson")])


class AnOffsetReplayedOntoATimeZoneTest(ReplayCase):
    """`set` refuses a fixed offset while a stored time zone decides the local day, and so must the
    replay."""

    def setUp(self):
        ReplayCase.setUp(self)
        try:
            clock.ZoneInfo("America/New_York")
        except Exception:
            self.skipTest("this Python cannot look up time zones")

    def test_the_offset_is_named_as_not_added_and_is_not_stored(self):
        self.mine.set(at(40), "utc_offset_minutes", -360)
        self.other.set(at(50), "tz", "America/New_York")
        before = dict(self.other.state()["settings"])
        self.assertEqual((before["tz"], before["utc_offset_minutes"]), ("America/New_York", -300))
        reply = self.replay(self.set_aside())
        self.assertTrue(reply["done"])
        self.assertEqual(reply["carried"], [])
        (item,) = reply["not_carried"]
        self.assertEqual((item["kind"], item["code"]), ("setting", "E_BAD_SETTING"))
        self.assertTrue(item["text"].startswith("The change to your time zone offset could not be added: "), item["text"])
        self.assertIn("the time zone 'America/New_York' is set and decides the local day", item["text"])
        self.assertIn(item["text"], reply["say"])
        self.assertEqual(store.load(self.mine.home)["settings"], before, "the zone and its offset stand")
        self.assertEqual(self.replayed(), [], "nothing was saved for it")
        self.assertPlain(reply)
        self.assertHealthy()

    def test_the_offset_is_refused_whichever_device_changed_its_setting_later(self):
        # The zone and the offset are two settings, so "the later change stands" does not decide
        # between them.
        self.other.set(at(40), "tz", "America/New_York")
        self.mine.set(at(50), "utc_offset_minutes", -360)
        reply = self.replay(self.set_aside())
        self.assertEqual([(item["kind"], item["code"]) for item in reply["not_carried"]],
                         [("setting", "E_BAD_SETTING")])
        settings = store.load(self.mine.home)["settings"]
        self.assertEqual((settings["tz"], settings["utc_offset_minutes"]), ("America/New_York", -300))
        self.assertEqual(self.replayed(), [])

    def test_a_second_run_says_the_same_and_stores_nothing(self):
        self.mine.set(at(40), "utc_offset_minutes", -360)
        self.other.set(at(50), "tz", "America/New_York")
        aside = self.set_aside()
        first = self.replay(aside)
        again = self.replay(aside, now=at(200))
        self.assertEqual(again["not_carried"], first["not_carried"])
        self.assertEqual(store.load(self.mine.home)["settings"]["utc_offset_minutes"], -300)
        self.assertEqual(self.replayed(), [])

    def test_an_offset_replayed_onto_a_record_with_no_time_zone_is_carried(self):
        self.mine.set(at(40), "utc_offset_minutes", -360)
        self.other.note(at(50), "Studied a little on the other device")
        reply = self.replay(self.set_aside())
        self.assertEqual(self.kinds(reply["carried"]), ["setting"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(store.load(self.mine.home)["settings"]["utc_offset_minutes"], -360)


# --- a quiz both records hold open -----------------------------------------------------------------

class OpenQuizOnBothTest(ReplayCase):
    """Both devices hold the same quiz in progress at the common point. What the other device then did
    with it stands. What this device's own sitting did is put on top, never its whole copy of the quiz."""

    def share(self, quiz, wrong=None, saved=None):
        """This device starts `quiz`, submits it (wrong in `wrong`) or saves `saved`, and the
        other device loads that save. Returns the common point."""
        mine = self.mine
        mine.quiz(at(40), "alg_003", quiz, kind="review", record=False, answer=False)
        if wrong is not None:
            mine.command(at(41), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz, wrong),
                                                               at(41)))
        if saved is not None:
            mine.command(at(41), lambda state: quizflow.save(mine.home, state, {"answers": saved}, at(41)))
        shutil.rmtree(self.other.home)
        self.other = mine.copy_to(self.other.home)
        return mine.last_seq()

    def save(self, device, when, answers):
        return device.command(when, lambda state: quizflow.save(device.home, state, {"answers": answers}, when))

    def assertQuizLeftAlone(self, reply):
        self.assertEqual(self.kinds(reply["carried"]), ["setting"])
        self.assertEqual(reply["not_carried"], [])
        self.assertNotIn("in the middle of", reply["say"])
        self.assertIsNone(reply["pending_quiz"])
        self.assertEqual([event["type"] for event in self.replayed()], ["setting"])

    def test_answers_submitted_again_on_the_other_device_are_not_put_back_by_a_sitting_that_only_set_something(self):
        quiz = review_quiz("MP")
        point = self.share(quiz, wrong=("q1",))
        other, mine = self.other, self.mine
        other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz), at(50)))
        newer = store.read_pending(other.home)
        mine.set(at(55), "days_per_week", 4)
        reply = self.replay(self.set_aside(point=point))
        self.assertQuizLeftAlone(reply)
        self.assertEqual(store.read_pending(mine.home), newer, "the later answers stand")
        out = mine.command(at(200), lambda state: quizflow.record(mine.home, state, CUR, judgments_for(quiz), None,
                                                                 at(200)))
        self.assertEqual(out["score"]["correct"], 5)
        self.assertHealthy()

    def test_an_answer_saved_again_on_the_other_device_is_not_put_back(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        self.save(self.other, at(50), {"q1": "b"})
        self.mine.set(at(55), "days_per_week", 4)
        reply = self.replay(self.set_aside(point=point))
        self.assertQuizLeftAlone(reply)
        self.assertEqual(store.read_pending(self.mine.home)["saved_answers"], {"q1": "b"})
        self.assertHealthy()

    def test_a_quiz_the_other_device_dropped_is_not_opened_again(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        other = self.other
        other.command(at(50), lambda state: quizflow.discard(other.home, state, at(50)))
        self.mine.set(at(55), "days_per_week", 4)
        reply = self.replay(self.set_aside(point=point))
        self.assertQuizLeftAlone(reply)
        self.assertIsNone(store.read_pending(self.mine.home))
        self.assertHealthy()

    def test_a_quiz_neither_device_touched_is_left_as_it_is_without_a_word(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        self.other.note(at(50), "Studied a little on the other device")
        newer = store.read_pending(self.other.home)
        self.mine.set(at(55), "days_per_week", 4)
        reply = self.replay(self.set_aside(point=point))
        self.assertQuizLeftAlone(reply)
        self.assertEqual(store.read_pending(self.mine.home), newer)

    def test_only_the_answers_this_sitting_saved_are_put_in(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        self.save(self.other, at(50), {"q1": "b"})
        self.save(self.mine, at(55), {"q2": "c"})
        aside = self.set_aside(point=point)
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["quiz in progress"])
        self.assertIn("waiting for your answers", reply["carried"][0]["text"])
        pending = store.read_pending(self.mine.home)
        self.assertEqual(pending["saved_answers"], {"q1": "b", "q2": "c"},
                         "the other device's later answer to q1 stands beside this sitting's q2")
        self.assertEqual(reply["pending_quiz"]["quiz_id"], pending["quiz_id"])
        replayed = self.replayed()
        self.assertEqual([event["type"] for event in replayed], ["quiz_save"])
        self.assertEqual(replayed[0]["payload"]["saved"], ["q2"])
        self.assertHealthy()
        # Planned again without its progress file, the replay finds the answer and does not save it twice.
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        self.replay(aside, now=at(200))
        self.assertEqual(len(self.replayed()), 1)
        self.assertEqual(store.read_pending(self.mine.home)["saved_answers"], {"q1": "b", "q2": "c"})

    def test_a_quiz_the_other_device_answered_is_not_said_to_wait_for_answers(self):
        quiz = review_quiz("MP")
        point = self.share(quiz, saved={"q1": "a"})
        other = self.other
        other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz), at(50)))
        newer = store.read_pending(other.home)
        self.save(self.mine, at(55), {"q2": "c"})
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(store.read_pending(self.mine.home), newer, "the answers put in on the other device stand")
        self.assertEqual(self.kinds(reply["carried"]), ["quiz in progress"])
        self.assertTrue(reply["pending_quiz"]["answered"])
        text = reply["carried"][0]["text"]
        self.assertNotIn("waiting for your answers", reply["say"])
        self.assertNotIn("waiting for your answers", text)
        self.assertIn("with the answers from your other device in, ready to be graded", text)
        self.assertIn("The answer this device saved partway was not added", text)
        self.assertIn("with the answers from your other device in", reply["say"])
        self.assertIn("not added", reply["say"])
        self.assertEqual(self.replayed(), [])
        self.assertHealthy()

    def test_a_quiz_this_sitting_saved_to_is_opened_again_whole_when_the_other_device_dropped_it(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        other = self.other
        other.command(at(50), lambda state: quizflow.discard(other.home, state, at(50)))
        self.save(self.mine, at(55), {"q2": "c"})
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(self.kinds(reply["carried"]), ["quiz in progress"])
        pending = store.read_pending(self.mine.home)
        self.assertEqual(pending["saved_answers"], {"q1": "a", "q2": "c"}, "a new quiz: every saved answer is put back")
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new", "quiz_save"])
        self.assertHealthy()

    def test_answers_this_sitting_submitted_are_put_in(self):
        quiz = review_quiz("MP")
        point = self.share(quiz, saved={"q1": "a"})
        mine = self.mine
        self.other.note(at(50), "Studied a little on the other device")
        mine.command(at(55), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), at(55)))
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(self.kinds(reply["carried"]), ["quiz in progress"])
        self.assertTrue(reply["pending_quiz"]["answered"])
        self.assertEqual(store.read_pending(mine.home)["answers"], answers_for(quiz)["answers"])
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_submit"])

    # When both devices acted on one open quiz after the common point, what this sitting did is put on
    # top, whichever of the two is later, and the reply says what it replaced.

    def test_an_answer_both_devices_saved_is_this_sittings_and_the_reply_says_what_it_replaced(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        self.save(self.mine, at(45), {"q1": "c", "q2": "d"})
        self.save(self.other, at(50), {"q1": "b"})         # the later of the two answers to q1
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(store.read_pending(self.mine.home)["saved_answers"], {"q1": "c", "q2": "d"},
                         "this sitting's answer stands, though the other device's is later")
        self.assertEqual(self.kinds(reply["carried"]), ["quiz in progress"])
        self.assertEqual(reply["carried"][0]["text"],
                         "The review of Variables and Expressions you were in the middle of is open again, waiting "
                         "for your answers. Your record had a different answer saved to q1; the one this device "
                         "had saved replaced it.")
        self.assertIn("the answer this device had saved to q1 replaced the one your record had", reply["say"])
        self.assertPlain(reply)
        self.assertHealthy()

    def test_answers_both_devices_put_in_are_this_sittings_and_the_reply_says_what_they_replaced(self):
        quiz = review_quiz("MP")
        point = self.share(quiz, saved={"q1": "a"})
        mine, other = self.mine, self.other
        mine.command(at(45), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), at(45)))
        other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz, ("q1",)),
                                                            at(50)))
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(store.read_pending(mine.home)["answers"], answers_for(quiz)["answers"],
                         "this sitting's answers stand, though the other device's were put in later")
        self.assertEqual(reply["carried"][0]["text"],
                         "The review of Variables and Expressions you were in the middle of is open again, with "
                         "your answers in, ready to be graded. Your record had other answers put in for it; the "
                         "ones from this device replaced them.")
        self.assertIn("which replaced the other answers your record had for it", reply["say"])
        self.assertPlain(reply)
        self.assertHealthy()

    def test_a_quiz_recorded_here_over_answers_put_in_on_the_other_device_says_whose_were_graded(self):
        quiz = review_quiz("MP")
        point = self.share(quiz, saved={"q1": "a"})
        mine, other = self.mine, self.other
        mine.command(at(45), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), at(45)))
        mine.command(at(46), lambda state: quizflow.record(mine.home, state, CUR, judgments_for(quiz), None, at(46)))
        other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz, ("q1",)),
                                                            at(50)))
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertEqual(reply["carried"][0]["text"],
                         "The review of Variables and Expressions from December 21 was added (5 of 5). Your record "
                         "had other answers put in for it; it was graded with the ones from this device.")
        self.assertIn("graded with this device's answers", reply["say"])
        self.assertIsNone(store.read_pending(mine.home))
        self.assertPlain(reply)
        self.assertHealthy()

    def test_a_sitting_brought_back_again_puts_its_saved_answer_back_and_says_so(self):
        mine = self.mine
        mine.quiz(at(40), "alg_003", review_quiz("MP"), kind="review", record=False, answer=False)
        self.save(mine, at(41), {"q1": "a"})
        self.other.note(at(50), "Studied a little on the other device")
        aside = self.set_aside()
        first = self.replay(aside, now=at(100))
        self.assertNotIn("replaced", first["say"])
        self.assertEqual(store.read_pending(mine.home)["saved_answers"], {"q1": "a"})
        # The learner changes that answer, and the same sitting is brought in again.
        self.save(mine, at(160), {"q1": "b"})
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        second = self.replay(aside, now=at(200))
        self.assertEqual(store.read_pending(mine.home)["saved_answers"], {"q1": "a"},
                         "the sitting's answer is put back over the later one")
        self.assertIn("Your record had a different answer saved to q1; the one this device had saved replaced it.",
                      second["carried"][0]["text"])
        self.assertHealthy()

    # Where only this device touched the quiz, the answers it changed were its own, so nothing is said.

    def test_an_answer_only_this_device_changed_is_not_said_to_replace_anything(self):
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        self.save(self.mine, at(45), {"q1": "c"})
        self.other.note(at(50), "Studied a little on the other device")
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(store.read_pending(self.mine.home)["saved_answers"], {"q1": "c"})
        self.assertEqual(reply["carried"][0]["text"],
                         "The review of Variables and Expressions you were in the middle of is open again, waiting "
                         "for your answers.")
        self.assertNotIn("replaced", reply["say"])

    def test_answers_only_this_device_put_in_again_are_not_said_to_replace_anything(self):
        quiz = review_quiz("MP")
        for recorded in (False, True):
            with self.subTest(recorded=recorded):
                shutil.rmtree(self.tmp, True)
                ReplayCase.setUp(self)
                point = self.share(quiz, wrong=("q1",))
                mine = self.mine
                mine.command(at(45), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), at(45)))
                if recorded:
                    mine.command(at(46), lambda state: quizflow.record(mine.home, state, CUR, judgments_for(quiz),
                                                                       None, at(46)))
                self.other.note(at(50), "Studied a little on the other device")
                reply = self.replay(self.set_aside(point=point))
                self.assertEqual(self.kinds(reply["carried"]), ["quiz" if recorded else "quiz in progress"])
                self.assertNotIn("replaced", reply["say"])
                self.assertNotIn("replaced", reply["carried"][0]["text"])
                self.assertNotIn("Your record had", reply["carried"][0]["text"])

    def test_answers_put_in_here_over_an_answer_the_other_device_saved_say_what_they_replaced(self):
        quiz = review_quiz("MP")
        for recorded in (False, True):
            with self.subTest(recorded=recorded):
                shutil.rmtree(self.tmp, True)
                ReplayCase.setUp(self)
                point = self.share(quiz, saved={"q1": "a"})
                mine = self.mine
                mine.command(at(45), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), at(45)))
                if recorded:
                    mine.command(at(46), lambda state: quizflow.record(mine.home, state, CUR, judgments_for(quiz),
                                                                       None, at(46)))
                self.save(self.other, at(50), {"q1": "c", "q2": answers_for(quiz)["answers"]["q2"]})
                reply = self.replay(self.set_aside(point=point))
                text = reply["carried"][0]["text"]
                if recorded:
                    self.assertEqual(text, "The review of Variables and Expressions from December 21 was added "
                                           "(5 of 5). Your record had a different answer saved to q1; it was graded "
                                           "with the ones from this device.")
                    self.assertIn("graded with this device's answers, which replaced the different answer your "
                                  "record had saved to q1", reply["say"])
                else:
                    self.assertEqual(text, "The review of Variables and Expressions you were in the middle of is "
                                           "open again, with your answers in, ready to be graded. Your record had a "
                                           "different answer saved to q1; the ones from this device replaced it.")
                    self.assertIn("which replaced the different answer your record had saved to q1", reply["say"])
                    self.assertEqual(store.read_pending(mine.home)["answers"], answers_for(quiz)["answers"])
                self.assertPlain(reply)
                self.assertHealthy()

    # The other device finished the quiz, and its result stands. The reply says so when this sitting had
    # answers the quiz was not graded with.

    def finished_there(self, mine_does):
        """Both hold the quiz open; the other device puts its answers in (q1 wrong) and records
        it, and this device does `mine_does`. Returns the reply and the other device's quiz record."""
        quiz = review_quiz("MP")
        point = self.share(quiz, saved={"q1": "a"})
        other, quiz_id = self.other, store.read_pending(self.mine.home)["quiz_id"]
        mine_does(quiz)
        other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz, ("q1",)),
                                                            at(50)))
        other.command(at(51), lambda state: quizflow.record(other.home, state, CUR, judgments_for(quiz, ("q1",)),
                                                            None, at(51)))
        theirs = store.load_quiz_record(other.home, quiz_id)
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(store.load_quiz_record(self.mine.home, quiz_id), theirs, "the other device's result stands")
        self.assertIsNone(store.read_pending(self.mine.home))
        self.assertEqual(self.replayed(), [])
        self.assertPlain(reply)
        self.assertHealthy()
        return reply

    NOT_ADDED = ("The answers this device had for the review of Variables and Expressions you were in the middle "
                 "of were not added: your other device had already finished that quiz, and it stands as it was "
                 "graded there.")

    def test_answers_put_in_here_for_a_quiz_the_other_device_finished_are_named_as_not_added(self):
        mine = self.mine
        reply = self.finished_there(lambda quiz: mine.command(
            at(45), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz), at(45))))
        self.assertEqual(reply["carried"], [])
        self.assertEqual([(item["kind"], item["text"]) for item in reply["not_carried"]], [("quiz", self.NOT_ADDED)])
        self.assertEqual(reply["say"], self.NOT_ADDED)
        self.assertEqual(reply["already"], 0, "answers that were dropped are not counted as already there")

    def test_an_answer_saved_here_to_a_quiz_the_other_device_finished_is_named_as_not_added(self):
        reply = self.finished_there(lambda quiz: self.save(self.mine, at(45), {"q2": "zz"}))
        self.assertEqual([item["text"] for item in reply["not_carried"]], [self.NOT_ADDED])
        self.assertNotIn("already had all of it", reply["say"])

    def test_the_very_answers_the_other_device_graded_need_no_word(self):
        mine = self.mine
        reply = self.finished_there(lambda quiz: mine.command(
            at(45), lambda state: quizflow.submit(mine.home, state, CUR, answers_for(quiz, ("q1",)), at(45))))
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []))
        self.assertEqual(reply["say"], "Nothing from that sitting needed adding: your record already had all of it.")

    def test_a_sitting_that_did_nothing_to_a_quiz_the_other_device_finished_needs_no_word(self):
        reply = self.finished_there(lambda quiz: None)
        self.assertEqual((reply["carried"], reply["not_carried"]), ([], []))
        self.assertEqual(reply["say"], "Nothing from that sitting needed adding: your record already had all of it.")

    # The step that opens the quiz again when none of the sitting's events does repeats no event, so what it
    # writes has an origin of its own. The quiz is known again by the quiz it names as repeated.

    def dropped_there(self):
        """Both hold the quiz open; the other device drops it and this device saves an answer."""
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        other = self.other
        other.command(at(50), lambda state: quizflow.discard(other.home, state, at(50)))
        self.save(self.mine, at(45), {"q2": "d"})
        return self.set_aside(point=point)

    def test_the_quiz_opened_again_by_a_step_cut_short_is_not_started_a_second_time(self):
        aside = self.dropped_there()
        real, calls = quizflow.save, []

        def save(*args, **options):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("the session ended here")
            return real(*args, **options)

        with mock.patch.object(quizflow, "save", save):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        started = self.replayed()
        self.assertEqual([event["type"] for event in started], ["quiz_new"], "stopped before the answers were put back")
        self.assertEqual(started[0]["payload"]["replayed_quiz"], "q-20261221-104000-alg_003")
        self.assertNotIn(started[0]["origin"], [event["origin"] for event in replay.aside_events(aside)])
        reply = self.replay(aside)
        self.assertTrue(reply["done"])
        self.assertEqual(reply["not_carried"], [])
        pending = store.read_pending(self.mine.home)
        self.assertEqual(pending["quiz_id"], started[0]["payload"]["quiz_id"])
        self.assertEqual(pending["saved_answers"], {"q1": "a", "q2": "d"})
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new", "quiz_save"])
        self.assertHealthy()

    def test_the_quiz_opened_again_is_known_again_when_the_sitting_is_brought_back(self):
        aside = self.dropped_there()
        first = self.replay(aside, now=at(100))
        now_id = first["pending_quiz"]["quiz_id"]
        lines = history_lines(self.mine.home)
        os.remove(os.path.join(aside, replay.REPLAY_FILE))
        second = self.replay(aside, now=at(200))
        self.assertEqual(second["not_carried"], [], "its own quiz is not taken for another device's")
        self.assertEqual(second["pending_quiz"]["quiz_id"], now_id)
        self.assertEqual(history_lines(self.mine.home), lines, "nothing was started or saved again")
        self.assertHealthy()

    def test_events_the_newer_record_holds_too_do_not_make_the_quiz_this_sittings_own(self):
        # The common point falls before the quiz, so the quiz's start and first save are set aside
        # although the newer record holds them too.
        self.share(review_quiz("MP"), saved={"q1": "a"})
        self.save(self.other, at(50), {"q1": "b"})
        self.mine.set(at(55), "days_per_week", 4)
        reply = self.replay(self.set_aside(point=self.point))
        self.assertQuizLeftAlone(reply)
        self.assertEqual(reply["already"], 2, "the start of the quiz and its first save")
        self.assertEqual(store.read_pending(self.mine.home)["saved_answers"], {"q1": "b"})

    def test_a_quiz_the_newer_record_knows_nothing_of_is_opened_again_whole(self):
        # The point given lies after the start of a quiz the other record never held.
        mine = self.mine
        mine.quiz(at(40), "alg_003", review_quiz("MP"), kind="review", record=False, answer=False)
        self.save(mine, at(41), {"q1": "a"})
        point = mine.last_seq()
        self.other.note(at(50), "Studied a little on the other device")
        mine.set(at(55), "days_per_week", 4)
        reply = self.replay(self.set_aside(point=point))
        self.assertFalse(reply["point_in_folder"])
        self.assertEqual(self.kinds(reply["carried"]), ["setting", "quiz in progress"])
        self.assertEqual(store.read_pending(mine.home)["saved_answers"], {"q1": "a"})
        self.assertHealthy()

    def test_with_history_lines_that_cannot_be_read_the_quiz_is_opened_again_as_before(self):
        # A damaged line after the common point may have been this sitting's own save or submit.
        point = self.share(review_quiz("MP"), saved={"q1": "a"})
        other = self.other
        other.command(at(50), lambda state: quizflow.discard(other.home, state, at(50)))
        self.mine.set(at(55), "days_per_week", 4)
        with open(store.history_paths(self.mine.home)[-1], "ab") as handle:
            handle.write(b'{"seq": 99, "type": "quiz_sa\n')
        aside = self.set_aside(point=point)
        self.assertEqual(replay.read_aside(aside)["unreadable_lines"], 1)
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["setting", "quiz in progress"])
        self.assertEqual(store.read_pending(self.mine.home)["saved_answers"], {"q1": "a"})


# --- a quiz dropped in the sitting set aside, and the one taken in its place -------------------------

class DroppedQuizTest(ReplayCase):
    """This device's sitting drops a quiz both devices held open, and records another in its place. The
    replay drops it on the newer record too, unless the other device did something with it meanwhile."""

    def setUp(self):
        ReplayCase.setUp(self)
        mine = self.mine
        self.dropped = mine.quiz(at(40), "alg_003", review_quiz("MP"), kind="review", record=False, answer=False)
        mine.command(at(41), lambda state: quizflow.save(mine.home, state, {"answers": {"q1": "b"}}, at(41)))
        shutil.rmtree(self.other.home)
        self.other = mine.copy_to(self.other.home)
        self.shared = mine.last_seq()

    def drop_and_replace(self):
        """This device drops the quiz both hold and records a new one, 5 of 5. Returns its id."""
        mine = self.mine
        mine.command(at(50), lambda state: quizflow.discard(mine.home, state, at(50)))
        quiz_id = mine.quiz(at(52), "alg_003", with_set(review_quiz("NEW"), 2), kind="review")
        self.xp = mine.state()["xp"]["total"]
        self.assertGreater(self.xp, 0)
        return quiz_id

    def records(self):
        return [event for event in read_events(self.mine.home) if event["type"] == "quiz_record"]

    def assertCarriedOnce(self, reply):
        self.assertTrue(reply["done"])
        self.assertEqual(reply["not_carried"], [])
        self.assertEqual(self.kinds(reply["carried"]), ["quiz"])
        self.assertIn("(5 of 5)", reply["carried"][0]["text"])
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.mine.state()["xp"]["total"], self.xp)
        self.assertEqual(store.row(self.mine.state(), "alg_003")["last_attempt"], "2026-12-21")
        self.assertIsNone(store.read_pending(self.mine.home))

    def test_the_dropped_quiz_is_dropped_on_the_record_and_the_new_one_is_carried(self):
        self.other.note(at(49), "Studied a little on the other device")
        self.drop_and_replace()
        reply = self.replay(self.set_aside(point=self.shared))
        self.assertCarriedOnce(reply)
        self.assertIsNone(reply["moved"])
        self.assertPlain(reply)
        replayed = self.replayed()
        self.assertEqual([event["type"] for event in replayed],
                         ["quiz_discard", "quiz_new", "quiz_submit", "quiz_record"])
        self.assertEqual(replayed[0]["payload"]["quiz_id"], self.dropped)
        self.assertEqual(replayed[0]["payload"]["replayed_from"], iso(at(50)))
        self.assertHealthy()

    def test_the_same_sitting_brought_back_again_adds_nothing(self):
        self.drop_and_replace()
        aside = self.set_aside(point=self.shared)
        self.assertCarriedOnce(self.replay(aside))
        events = len(read_events(self.mine.home))
        for now in (at(180), at(60 * 24 + 180)):
            os.remove(os.path.join(aside, replay.REPLAY_FILE))      # planned afresh, as a second import is
            again = self.replay(aside, now=now)
            self.assertEqual((again["carried"], again["not_carried"]), ([], []))
            self.assertEqual(len(read_events(self.mine.home)), events)
            self.assertEqual(len(self.records()), 1)
            self.assertEqual(self.mine.state()["xp"]["total"], self.xp)
        self.assertHealthy()

    def test_a_replay_stopped_right_after_the_drop_carries_on(self):
        self.drop_and_replace()
        aside = self.set_aside(point=self.shared)
        real = quizflow.discard

        def stop(*args, **kwargs):
            real(*args, **kwargs)
            raise RuntimeError("stopped")
        with mock.patch.object(quizflow, "discard", stop):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        self.assertIsNone(store.read_pending(self.mine.home))
        self.assertCarriedOnce(self.replay(aside))
        self.assertEqual([event["type"] for event in self.replayed()],
                         ["quiz_discard", "quiz_new", "quiz_submit", "quiz_record"])
        self.assertHealthy()

    def test_a_quiz_the_other_device_saved_an_answer_to_is_not_dropped(self):
        other = self.other
        other.command(at(49), lambda state: quizflow.save(other.home, state, {"answers": {"q3": "a"}}, at(49)))
        quiz_id = self.drop_and_replace()
        reply = self.replay(self.set_aside(point=self.shared))
        item = reply["not_carried"][0]
        self.assertEqual((item["quiz_id"], item["code"]), (quiz_id, "E_QUIZ_PENDING"))
        self.assertKeptOnly(reply, quiz_id)
        pending = store.read_pending(self.mine.home)
        self.assertEqual(pending["quiz_id"], self.dropped)
        self.assertEqual(pending["saved_answers"], {"q1": "b", "q3": "a"})
        self.assertHealthy()

    def test_a_quiz_the_other_device_dropped_as_well_is_not_dropped_twice(self):
        other = self.other
        other.command(at(49), lambda state: quizflow.discard(other.home, state, at(49)))
        self.drop_and_replace()
        reply = self.replay(self.set_aside(point=self.shared))
        self.assertCarriedOnce(reply)
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new", "quiz_submit", "quiz_record"])
        self.assertHealthy()


# --- one identity for every event and every quiz --------------------------------------------------------

def sum_quiz(order=(1, 2, 3, 4, 5)):
    """Five fill-in questions in this order, the last one the transfer question. Every order has the
    same prompts, so the same fingerprint."""
    return [{"type": "fill_in_blank", "prompt": "Sum item %d: what is %d + %d?" % (n, n, 100 * n),
             "blanks": [str(n + 100 * n)], "explanation": "Add them.", "difficulty": 2,
             "is_transfer": place == len(order)}
            for place, n in enumerate(order, start=1)]


def right_answers(quiz):
    return {"answers": {"q%d" % place: question["blanks"][0] for place, question in enumerate(quiz, start=1)}}


class QuizIdentityTest(ReplayCase):
    """Two quizzes are one only when an event, or the quiz itself, ties them together. The same
    questions are not enough."""

    def written_on_both(self, order, mine_at=42):
        """The other device starts sum_quiz() and saves one answer; this device starts the same
        prompts in `order`, answers every one correctly and records the quiz, 5 of 5. Returns
        (this device's quiz id, the other device's open quiz, the replay's reply)."""
        other, mine = self.other, self.mine
        theirs, ours = sum_quiz(), sum_quiz(order)
        with on_device(other, "dother0001"):
            other.command(at(40), lambda state: quizflow.new(other.home, state, CUR, "alg_003", "review",
                                                             copy.deepcopy(theirs), at(40)))
        other.command(at(41), lambda state: quizflow.save(other.home, state, {"answers": {"q1": "101"}}, at(41)))
        with on_device(mine, "dmine00001"):
            started = mine.command(at(mine_at), lambda state: quizflow.new(
                mine.home, state, CUR, "alg_003", "review", copy.deepcopy(ours), at(mine_at)))
        mine.command(at(43), lambda state: quizflow.submit(mine.home, state, CUR, right_answers(ours), at(43)))
        out = mine.command(at(44), lambda state: quizflow.record(mine.home, state, CUR, {"judgments": {}}, None,
                                                                 at(44)))
        self.assertEqual((out["score"]["correct"], out["score"]["total"]), (5, 5))
        self.assertEqual(store.read_pending(other.home)["hash"], store.load_quiz_record(mine.home, out["quiz_id"])["hash"],
                         "one fingerprint for both orders")
        open_there = store.read_pending(other.home)
        return started["quiz_id"], open_there, self.replay(self.set_aside())

    def assertNotGradedAgainstTheOtherSheet(self, quiz_id, open_there, reply):
        self.assertEqual(store.read_pending(self.mine.home), open_there, "the other device's quiz is untouched")
        self.assertEqual([(item["kind"], item["quiz_id"], item["code"]) for item in reply["not_carried"]],
                         [("quiz", quiz_id, "E_QUIZ_PENDING")])
        self.assertIn("could not be added: a quiz from your other device is still open on this record",
                      reply["say"])
        self.assertKeptOnly(reply, quiz_id)
        self.assertEqual(store.row(store.load(self.mine.home), "alg_003"),
                         store.row(store.load(self.other.home), "alg_003"), "no grade reached the record")
        self.assertPlain(reply)
        self.assertHealthy()

    def test_the_same_prompts_in_another_order_are_not_graded_against_the_other_device_s_sheet(self):
        for order in ((5, 4, 3, 2, 1), (2, 1, 3, 4, 5)):
            with self.subTest(order=order):
                self.tearDown_and_setUp()
                self.assertNotGradedAgainstTheOtherSheet(*self.written_on_both(order))

    def test_the_same_questions_written_on_each_device_are_two_quizzes(self):
        # No event ties this quiz to the one the record holds open.
        self.assertNotGradedAgainstTheOtherSheet(*self.written_on_both((1, 2, 3, 4, 5)))

    def test_one_quiz_id_for_two_quizzes_does_not_make_them_one(self):
        # An id is made of the second and the topic, so these two quizzes get the same one.
        quiz_id, open_there, reply = self.written_on_both((2, 1, 3, 4, 5), mine_at=40)
        self.assertEqual(quiz_id, open_there["quiz_id"])
        self.assertEqual(store.read_pending(self.mine.home), open_there)
        self.assertEqual([(item["kind"], item["code"]) for item in reply["not_carried"]], [("quiz", "E_QUIZ_PENDING")])
        self.assertEqual([event for event in read_events(self.mine.home) if event["seq"] > self.newest_seq], [])

    def test_a_quiz_id_given_twice_names_the_quiz_it_was_given_to_last(self):
        # Replayed events may share a second, so a quiz the replay took back and the next quiz on that topic
        # can get one id. The quiz in progress under it is the one started last.
        mine, when = self.mine, at(40)
        with store.replay_origin(iso(at(10)), quiz_id="q-20261221-090000-alg_003"):
            first = mine.command(when, lambda state: quizflow.new(mine.home, state, CUR, "alg_003", "review",
                                                                  sum_quiz(), when))
            mine.command(when, lambda state: quizflow.discard(mine.home, state, when))
        with store.replay_origin(iso(at(11)), quiz_id="q-20261221-091500-alg_003"):
            second = mine.command(when, lambda state: quizflow.new(mine.home, state, CUR, "alg_003", "review",
                                                                   sum_quiz((2, 1, 3, 4, 5)), when))
        self.assertEqual(first["quiz_id"], second["quiz_id"])
        run = replay._Replay(mine.home, os.path.join(self.tmp, "none"), {}, CUR, at(100))
        self.assertEqual(run._repeats(second["quiz_id"]), "q-20261221-091500-alg_003")

    def tearDown_and_setUp(self):
        """A fresh pair of devices for the next case of one test."""
        shutil.rmtree(self.tmp, True)
        ReplayCase.setUp(self)

    def test_another_open_quiz_with_the_same_questions_and_answers_is_not_the_one_set_aside(self):
        mine = self.mine
        mine.command(at(40), lambda state: quizflow.new(mine.home, state, CUR, "alg_003", "review", sum_quiz(), at(40)))
        here = store.read_pending(mine.home)
        run = replay._Replay(mine.home, os.path.join(self.tmp, "none"), {"settings": {}}, CUR, at(100))
        aside = {"quiz_id": "q-20261221-090000-alg_001", "kind": "standard", "concept": "alg_001",
                 "hash": here["hash"], "answers": None, "saved_answers": {}}
        self.assertFalse(run._home_holds_pending(aside, "q-20261221-090000-alg_001"))
        self.assertFalse(run._home_holds_pending(aside, None))
        self.assertTrue(run._home_holds_pending(aside, here["quiz_id"]), "the quiz the plan knows it by")
        self.assertFalse(run._home_holds_pending(dict(aside, saved_answers={"q1": "101"}), here["quiz_id"]))


class OneQuizFinishedOnBothTest(ReplayCase):
    """Two chats hold the same open quiz, and each submits and records it, with different answers, in
    the same seconds."""

    def test_the_second_attempt_is_named_and_its_correction_does_not_reach_the_other_answer(self):
        quiz = review_quiz("MP")
        mine = self.mine
        quiz_id = mine.quiz(at(40), "alg_003", quiz, kind="review", record=False, answer=False)
        shutil.rmtree(self.other.home)
        other = self.other = mine.copy_to(self.other.home)
        point = mine.last_seq()
        ours = answers_for(quiz, wrong=("q1",))
        ours["answers"]["q1"] = "c"                          # the other chat answers "a"
        fix = {"q1": {"verdict": "correct", "basis": "key_error", "feedback": "The key was wrong; c is right."}}
        with on_device(other, "dchata0001"):
            other.command(at(50), lambda state: quizflow.submit(other.home, state, CUR, answers_for(quiz, ("q1",)),
                                                                at(50)))
            other.command(at(51), lambda state: quizflow.record(other.home, state, CUR, judgments_for(quiz), None,
                                                                at(51)))
        with on_device(mine, "dchatb0001"):
            mine.command(at(50), lambda state: quizflow.submit(mine.home, state, CUR, ours, at(50)))
            mine.command(at(51), lambda state: quizflow.record(mine.home, state, CUR, judgments_for(quiz), None,
                                                               at(51)))
        mine.amend(at(55), quiz_id, fix)
        theirs = store.load_quiz_record(other.home, quiz_id)
        row = store.row(other.state(), "alg_003")
        reply = self.replay(self.set_aside(point=point))
        self.assertEqual(reply["already"], 0, "the other chat's attempt is not this one")
        self.assertEqual([(item["kind"], item["quiz_id"], item["code"]) for item in reply["not_carried"]],
                         [("quiz", quiz_id, "E_STALE_QUIZ")])
        self.assertIn("could not be added", reply["say"])
        self.assertNotIn("correction", reply["say"])
        record = store.load_quiz_record(mine.home, quiz_id)
        self.assertEqual(record, theirs, "the attempt the record holds is as the other chat left it")
        self.assertEqual(record["answers"]["q1"], "a")
        self.assertFalse(record.get("amended"))
        self.assertEqual(store.row(store.load(mine.home), "alg_003"), row)
        self.assertEqual([event for event in read_events(mine.home) if event["seq"] > self.newest_seq], [])
        self.assertPlain(reply)
        self.assertHealthy()


class LandedByOriginTest(ReplayCase):
    """A step left running by a call that was cut short is looked for in the record by its own origin,
    and a quiz opened again has landed only with its saved answers in."""

    def test_a_step_cut_short_is_not_taken_for_another_event_of_its_type_and_second(self):
        mine = self.mine
        mine.note(at(40), "One")
        mine.note(at(40), "Two")                             # the same second
        self.other.note(at(70), "Asks for diagrams")
        aside = self.set_aside()
        real = replay._Replay._finish
        stopped = []

        def finish(this, step, outcome, item):
            if step.get("action") == "note" and not stopped:
                stopped.append(step["text"])
                raise RuntimeError("the session ended here")
            return real(this, step, outcome, item)

        with mock.patch.object(replay._Replay, "_finish", finish):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        self.assertEqual(stopped, ["One"])
        # By hand: the progress says the second note was the step running when the first note's event
        # was written.
        path = os.path.join(aside, replay.REPLAY_FILE)
        with open(path, encoding="utf-8") as handle:
            progress = json.load(handle)
        one, two = [step for step in progress["steps"] if step.get("action") == "note"]
        two.update(status="running", seq_before=one["seq_before"], stamp=one["stamp"])
        one.update(status="done", outcome=replay.CARRIED)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(progress, handle)
        self.replay(aside)
        notes = [note["text"] for note in store.load(mine.home)["learner"]["notes"]]
        self.assertEqual((notes.count("One"), notes.count("Two")), (1, 1),
                         "the first note's event was not taken for the second note's")

    def test_a_quiz_opened_again_has_not_landed_until_its_saved_answers_are_in(self):
        mine = self.mine
        mine.quiz(at(40), "alg_003", review_quiz("MP"), kind="review", record=False, answer=False)
        given = {"q1": "b", "q2": "a"}
        mine.command(at(42), lambda state: quizflow.save(mine.home, state, {"answers": given}, at(42)))
        self.other.note(at(60), "Studied a little on the other device")
        aside = self.set_aside()
        real = quizflow.save
        calls = []

        def save(*args, **options):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("the session ended here")
            return real(*args, **options)

        with mock.patch.object(quizflow, "save", save):
            with self.assertRaises(RuntimeError):
                self.replay(aside)
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new"], "stopped between the two")
        reply = self.replay(aside)
        self.assertTrue(reply["done"])
        pending = store.read_pending(mine.home)
        self.assertEqual(pending["saved_answers"], given)
        self.assertEqual([event["type"] for event in self.replayed()], ["quiz_new", "quiz_save"],
                         "the quiz was not started a second time")
        self.assertEqual(reply["pending_quiz"]["quiz_id"], pending["quiz_id"])
        self.assertIn("open again, waiting for your answers", reply["say"])
        self.assertHealthy()


if __name__ == "__main__":
    unittest.main()
