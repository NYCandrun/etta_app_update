"""The common point, setting a sitting aside, and sitting files (docs/design/SYNC.md, sections
7.1, 7.4 and 8.2), tested on folders directly, without a store.

Two copies of one learner's folder stand for two devices: they share a history up to a point,
then each studies on its own through the engine's own functions (a lesson with notes, quizzes,
a note, a project record, a quiz still in progress). Every file a command writes is given the
command's time, so the files' modification times agree with the history, whatever the real
clock says.

- common_point finds the newest event line both histories hold, from the head's chain first
  and from the two histories otherwise, and never reads base.json;
- set_aside copies out every event after that point, the quiz in progress, the learner's files
  changed since then and the old state.json, checks the copy, and leaves the folder untouched;
- a sitting file carries the set-aside work, with the record id, created_at and the common
  point, and comes back whole; another learner's file, a newer format and every kind of damage
  are refused with nothing written.
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import lessons, partkeys, projects, quizflow, replayaside, store, syncids  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_quizflow_support import CUR, answers_for, completed_row, judgments_for, standard_quiz  # noqa: E402

START = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)
SETTINGS = {"utc_offset_minutes": -300}          # the learner's local time is five hours behind
LEARNER = {"name": "Ada", "target": "astrophysics"}
PID = "alg_proj_01"                               # needs alg_001 and alg_002
RESULT = {"score": 82, "summary": "A clear model.", "strengths": ["Every step is justified"],
          "improvements": ["Label the axes"], "next_steps": ["Try a steeper line"], "corrections": [],
          "patterns": [{"concept_id": "alg_002", "pattern": "sign_error", "note": "one slip"}],
          "files": ["model.txt"]}
NANOSECONDS = 10 ** 9


def at(minutes):
    """START plus this many minutes."""
    return START + timedelta(minutes=minutes)


def ns(when):
    return int(when.timestamp()) * NANOSECONDS


def every_file(folder, skip=()):
    """{relative path: (bytes, modification time in nanoseconds)} of every file under `folder`,
    leaving out the top-level folders named in `skip`."""
    found = {}
    for root, dirs, names in os.walk(folder):
        if root == folder:
            dirs[:] = [name for name in dirs if name not in skip]
        for name in names:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder).replace(os.sep, "/")] = (handle.read(), os.stat(path).st_mtime_ns)
    return found


def history_lines(home):
    """[(seq, line bytes without the line ending)] of a folder's history, in sequence order."""
    lines = []
    for path in store.history_paths(home):
        with open(path, "rb") as handle:
            for raw in handle:
                raw = raw.rstrip(b"\r\n")
                if raw.strip():
                    lines.append((json.loads(raw.decode("utf-8"))["seq"], raw))
    return sorted(lines, key=lambda line: line[0])


def line_at(home, seq):
    found = [raw for number, raw in history_lines(home) if number == seq]
    assert len(found) == 1, found
    return found[0]


class Device(object):
    """One copy of the learner's folder, driven through the engine's functions one command at
    a time. Each command loads the record afresh, as a separate run of etta.py would, and the
    files it writes are given its time."""

    def __init__(self, home):
        self.home = home

    def path(self, rel):
        return os.path.join(self.home, *rel.split("/"))

    def stamp(self, paths, when):
        for rel in paths:
            os.utime(self.path(rel), ns=(ns(when), ns(when)))

    def command(self, when, call):
        out = call(store.load(self.home))
        self.stamp(out.get("dirty") or [], when)
        return out

    def init(self, when):
        state = store.init_home(self.home, SETTINGS, LEARNER, when)
        self.stamp(state["_dirty"], when)

    def ready(self, when):
        """Onboarding finished and the first two algebra concepts completed (opens the project)."""
        def call(state):
            state["onboarding"] = {"complete": True, "placement": None}
            for cid in ("alg_001", "alg_002"):
                row = store.row(state, cid)
                row.update(completed_row(last_attempt=when.date().isoformat(),
                                         last_correct=when.date().isoformat()))
                store.set_row(state, cid, row)
            return store.commit(self.home, state, "test_setup", {}, when)
        return self.command(when, call)

    def quiz(self, when, cid, tag, record=True):
        """A whole quiz (new, submit, record) a minute apart; or, without `record`, one left in progress."""
        quiz = standard_quiz(tag)
        out = self.command(when, lambda state: quizflow.new(self.home, state, CUR, cid, "standard", quiz, when))
        later = when + timedelta(minutes=1)
        self.command(later, lambda state: quizflow.submit(self.home, state, CUR, answers_for(quiz), later))
        if record:
            last = when + timedelta(minutes=2)
            self.command(last, lambda state: quizflow.record(self.home, state, CUR, judgments_for(quiz), None, last))
        return out["quiz_id"]

    def lesson(self, when, cid, notes):
        return self.command(when, lambda state: lessons.done(self.home, state, CUR, cid, when, rungs=1,
                                                             worked="analogy", notes_text=notes))

    def note(self, when, text):
        return self.command(when, lambda state: lessons.add_note(self.home, state, text, when))

    def project(self, when, work="My model of a line.\n"):
        """The learner puts their work in the project folder, then the tutor records the review."""
        self.write("projects/%s/model.txt" % PID, work, when - timedelta(minutes=1))
        return self.command(when, lambda state: projects.record(self.home, state, CUR, PID,
                                                                copy.deepcopy(RESULT), when))

    def write(self, rel, text, when):
        store.write_text(self.home, rel, text)
        self.stamp([rel], when)

    def copy_to(self, home):
        shutil.copytree(self.home, home, copy_function=shutil.copy2)
        return Device(home)

    def last_seq(self):
        return history_lines(self.home)[-1][0]

    def created_at(self):
        return store.load(self.home)["created_at"]


class AsideCase(unittest.TestCase):
    """A computer and a phone that share a history up to `self.point`, then each studied:

    shared:   init; set-up; a quiz on alg_001; a note an hour after the start (the point)
    computer: a lesson on alg_003 with notes; a quiz on alg_003; a chart; a project record on
              alg_proj_01; a quiz on alg_019 sealed and answered but not recorded
    phone:    a quiz on alg_019; a note
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-sync-aside-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-21T18:00:00Z"
        self.addCleanup(self._restore_now, previous)
        self.computer = Device(os.path.join(self.tmp, "computer", "Etta"))
        self.computer.init(at(0))
        self.computer.ready(at(1))
        self.shared_quiz = self.computer.quiz(at(2), "alg_001", "S")
        self.computer.note(at(60), "Likes worked examples")
        self.point = self.computer.last_seq()
        self.phone = self.computer.copy_to(os.path.join(self.tmp, "phone", "Etta"))

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def study_on_both(self):
        """Each device's own work after the shared point."""
        computer, phone = self.computer, self.phone
        self.lesson_out = computer.lesson(at(70), "alg_003", "Think of the number line as a road.")
        self.computer_quiz = computer.quiz(at(75), "alg_003", "C")
        computer.write("charts/slope-field.svg", "<svg>slope</svg>\n", at(81))
        self.project_out = computer.project(at(85))
        self.pending_quiz = computer.quiz(at(90), "alg_019", "P", record=False)
        self.phone_quiz = phone.quiz(at(72), "alg_019", "Q")
        phone.note(at(80), "Prefers short sessions")

    def aside_path(self, device=None, name="2026-12-21T200000Z"):
        device = device or self.computer
        return syncids.sync_path(device.home, syncids.ASIDE_DIR, name)

    def assert_code(self, code, call, *args, **kwargs):
        with self.assertRaises(EttaError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertTrue(caught.exception.message and caught.exception.fix, "every error says what to do next")
        return caught.exception

    def head_for(self, device, chain=()):
        """A head as the shared record would hold it for `device`'s folder, with this chain."""
        seq = device.last_seq()
        return {"etta": 1, "seq": seq, "tip": syncids.tip_hash(line_at(device.home, seq)),
                "chain": list(chain)}

    def chain_entry(self, device, seq, gen=1):
        return {"gen": gen, "plan": "p%d" % gen, "seq": seq, "tip": syncids.tip_hash(line_at(device.home, seq))}


# --- the common point -------------------------------------------------------------------------------

class CommonPointTest(AsideCase):
    def test_the_same_history_meets_at_its_newest_line(self):
        found = replayaside.find_common_point(self.computer.home, self.phone.home)
        self.assertEqual(found["seq"], self.point)
        self.assertEqual(found["by"], "history")
        point_line = line_at(self.computer.home, self.point)
        self.assertEqual(found["tip"], syncids.tip_hash(point_line))
        self.assertEqual(found["at"], json.loads(point_line.decode("utf-8"))["at"])
        self.assertEqual(replayaside.common_point(self.computer.home, self.phone.home), self.point)

    def test_a_folder_behind_or_ahead_meets_at_the_shorter_history(self):
        self.computer.note(at(70), "Asks for diagrams")
        self.computer.note(at(71), "Works late")
        self.assertEqual(replayaside.common_point(self.computer.home, self.phone.home), self.point,
                         "the folder is ahead: the point is the other record's newest line")
        self.assertEqual(replayaside.common_point(self.phone.home, self.computer.home), self.point,
                         "the folder is behind: the point is its own newest line")

    def test_two_devices_that_both_studied_meet_at_the_last_line_they_share(self):
        self.study_on_both()
        self.assertGreater(self.computer.last_seq(), self.point)
        self.assertGreater(self.phone.last_seq(), self.point)
        self.assertEqual(replayaside.common_point(self.computer.home, self.phone.home), self.point)
        self.assertEqual(replayaside.common_point(self.phone.home, self.computer.home), self.point)

    def test_another_learner_shares_no_line(self):
        other = Device(os.path.join(self.tmp, "other", "Etta"))
        other.init(at(5))           # another learner: started at another moment
        other.ready(at(6))
        self.assertIsNone(replayaside.common_point(self.computer.home, other.home))
        self.assertIsNone(replayaside.common_point(self.computer.home, other.home,
                                                   self.head_for(other, [self.chain_entry(other, 0)])))

    def test_a_history_written_out_again_shares_nothing(self):
        """The same events in different bytes (a history written out again by another program,
        say) cannot be lined up safely, so there is no common point."""
        for path in store.history_paths(self.phone.home):
            with open(path, "rb") as handle:
                events = [json.loads(raw) for raw in handle if raw.strip()]
            with open(path, "wb") as handle:
                handle.write(b"".join(json.dumps(event, sort_keys=True).encode("utf-8") + b"\n" for event in events))
        self.assertIsNone(replayaside.common_point(self.computer.home, self.phone.home))

    def test_the_heads_chain_is_checked_first(self):
        self.study_on_both()
        older = self.point - 2
        head = self.head_for(self.phone, [self.chain_entry(self.phone, self.phone.last_seq(), 3),
                                          self.chain_entry(self.phone, self.point, 2),
                                          self.chain_entry(self.phone, older, 1)])
        found = replayaside.find_common_point(self.computer.home, None, head)
        self.assertEqual((found["seq"], found["by"]), (self.point, "chain"))
        found = replayaside.find_common_point(self.computer.home, self.phone.home, head)
        self.assertEqual((found["seq"], found["by"]), (self.point, "chain"))

    def test_chain_entries_may_be_lists_and_numbers_may_come_back_as_doubles(self):
        self.study_on_both()
        tip = syncids.tip_hash(line_at(self.phone.home, self.point))
        head = {"seq": float(self.phone.last_seq()), "tip": "0" * 64,
                "chain": [[3, "p3", float(self.point), tip.upper()], ["not", "an", "entry"], {"seq": True, "tip": tip},
                          {"seq": -1, "tip": tip}, {"seq": 2, "tip": "not a hash"}, "nonsense"]}
        self.assertEqual(replayaside.common_point(self.computer.home, None, head), self.point)

    def test_a_chain_entry_the_other_record_no_longer_holds_is_passed_over(self):
        """The head names a line the other record's history holds differently: that history was
        replaced, so the point must come from what it holds now."""
        self.study_on_both()
        lie = {"gen": 9, "plan": "p9", "seq": self.point + 1,
               "tip": syncids.tip_hash(line_at(self.computer.home, self.point + 1))}
        head = self.head_for(self.phone, [lie, self.chain_entry(self.phone, self.point - 1, 1)])
        found = replayaside.find_common_point(self.computer.home, self.phone.home, head)
        self.assertEqual((found["seq"], found["by"]), (self.point, "chain"),
                         "the false entry is passed over; the older one matches, and the point moves "
                         "forward through the lines both still hold")
        self.assertEqual(replayaside.common_point(self.computer.home, None, head), self.point + 1,
                         "with the head alone there is nothing to check the entry against")

    def test_the_point_moves_past_an_old_chain_entry_through_shared_lines(self):
        self.study_on_both()
        head = self.head_for(self.phone, [self.chain_entry(self.phone, 1, 1)])
        found = replayaside.find_common_point(self.computer.home, self.phone.home, head)
        self.assertEqual((found["seq"], found["by"]), (self.point, "chain"))
        self.assertEqual(replayaside.common_point(self.computer.home, None, head), 1)

    def test_without_a_match_in_the_chain_the_histories_are_compared(self):
        self.study_on_both()
        head = self.head_for(self.phone)          # only the phone's own newest line
        self.assertIsNone(replayaside.common_point(self.computer.home, None, head))
        found = replayaside.find_common_point(self.computer.home, self.phone.home, head)
        self.assertEqual((found["seq"], found["by"]), (self.point, "history"))

    def test_base_json_is_never_read(self):
        """A save wrongly taken as done: base.json claims the computer's newest line is in the
        shared record. The common point ignores it and falls before that work."""
        self.study_on_both()
        base_path = syncids.sync_path(self.computer.home, syncids.BASE_FILE)
        os.makedirs(os.path.dirname(base_path))
        newest = self.computer.last_seq()
        with open(base_path, "w", encoding="utf-8") as handle:
            json.dump({"seq": newest, "tip": syncids.tip_hash(line_at(self.computer.home, newest)),
                       "chain": [{"seq": newest, "tip": syncids.tip_hash(line_at(self.computer.home, newest))}]},
                      handle)
        opened = []
        real_open = open

        def watching(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=watching):
            point = replayaside.common_point(self.computer.home, self.phone.home,
                                             self.head_for(self.phone, [self.chain_entry(self.phone, self.point)]))
        self.assertEqual(point, self.point)
        self.assertTrue(opened, "the histories were read")
        self.assertFalse([path for path in opened if syncids.SYNC_DIR in path], opened)

    def test_two_lines_at_one_number_count_only_when_the_other_record_holds_both(self):
        """Two commands that once saved at the same moment left two lines with one number. The
        folder's extra line is its own work, so that number is not shared."""
        newest_file = store.history_paths(self.computer.home)[-1]
        extra = json.loads(line_at(self.computer.home, self.point).decode("utf-8"))
        extra["payload"] = {"text": "a second command at the same moment"}
        with open(newest_file, "ab") as handle:
            handle.write(json.dumps(extra).encode("utf-8") + b"\n")
        self.assertEqual(replayaside.common_point(self.computer.home, self.phone.home), self.point - 1)
        head = self.head_for(self.phone, [self.chain_entry(self.phone, self.point)])
        self.assertEqual(replayaside.common_point(self.computer.home, None, head), None,
                         "the chain names one line, and the folder holds two at that number")
        self.assertEqual(replayaside.common_point(self.phone.home, self.computer.home), self.point,
                         "the other way round, the phone's one line is held by the computer")

    def test_line_endings_and_damaged_lines_do_not_move_the_point(self):
        self.study_on_both()
        for path in store.history_paths(self.phone.home):
            with open(path, "rb") as handle:
                data = handle.read()
            with open(path, "wb") as handle:
                handle.write(data.replace(b"\n", b"\r\n") + b"\n\n{\"seq\": 99, \"at\": \"cut off")
        self.assertEqual(replayaside.common_point(self.computer.home, self.phone.home), self.point)
        self.assertEqual(replayaside.common_point(self.phone.home, self.computer.home), self.point)

    def test_mistakes_in_the_calling_code_are_value_errors(self):
        with self.assertRaises(ValueError):
            replayaside.common_point(self.computer.home, None)
        with self.assertRaises(ValueError):
            replayaside.common_point(self.computer.home, self.phone.home, head=["not", "a", "head"])


# --- setting a sitting aside ---------------------------------------------------------------------------

class SetAsideTest(AsideCase):
    def setUp(self):
        super().setUp()
        self.study_on_both()

    def set_aside(self, **kwargs):
        return replayaside.set_aside(self.computer.home, self.point, self.aside_path(), **kwargs)

    def test_everything_after_the_point_is_set_aside(self):
        out = self.set_aside(store_home=self.phone.home)
        aside = self.aside_path()
        mine = [raw for seq, raw in history_lines(self.computer.home) if seq > self.point]
        with open(os.path.join(aside, replayaside.EVENTS_FILE), "rb") as handle:
            self.assertEqual(handle.read(), b"".join(raw + b"\n" for raw in mine), "every line exactly as held")
        self.assertEqual(out["events"], len(mine))
        self.assertEqual((out["first_seq"], out["last_seq"]), (self.point + 1, self.computer.last_seq()))
        self.assertEqual(out["types"], {"lesson_done": 1, "quiz_new": 2, "quiz_submit": 2, "quiz_record": 1,
                                        "project_record": 1})
        self.assertEqual(out["quiz_ids"], [self.computer_quiz, self.pending_quiz])
        self.assertEqual(out["pending"], {"quiz_id": self.pending_quiz, "kind": "standard", "concept": "alg_019",
                                          "answered": True, "damaged": False})
        for rel, copied in ((store.PENDING_FILE, replayaside.PENDING_COPY), (store.STATE_FILE, replayaside.STATE_COPY)):
            with open(self.computer.path(rel), "rb") as mine_file, open(os.path.join(aside, copied), "rb") as kept:
                self.assertEqual(kept.read(), mine_file.read(), rel)
        self.assertTrue(out["state_kept"])

        month = "quizzes/2026-12/"
        expected = sorted([month + self.computer_quiz + ".json", month + self.computer_quiz + ".md",
                           self.lesson_out["notes_path"], "charts/slope-field.svg",
                           self.project_out["feedback_path"], self.project_out["evaluation_path"],
                           "projects/%s/model.txt" % PID])
        self.assertEqual(out["files"], expected)
        self.assertNotIn(month + self.shared_quiz + ".json", out["files"], "unchanged since the point")
        manifest = replayaside.read_aside(aside)
        for entry in manifest["files"]:
            self.assertEqual(entry["why"], replayaside.WHY_CHANGED)
            source = self.computer.path(entry["path"])
            copied = os.path.join(replayaside.aside_files_dir(aside), *entry["path"].split("/"))
            with open(source, "rb") as one, open(copied, "rb") as two:
                self.assertEqual(two.read(), one.read(), entry["path"])
            self.assertEqual(os.stat(copied).st_mtime_ns, os.stat(source).st_mtime_ns, entry["path"])
            self.assertEqual(entry["mtime_ns"], str(os.stat(source).st_mtime_ns))

        created_at = self.computer.created_at()
        self.assertEqual((out["record"], out["created_at"]), (syncids.record_id(created_at), created_at))
        point_line = line_at(self.computer.home, self.point)
        self.assertEqual(out["common_point"], {"seq": self.point, "tip": syncids.tip_hash(point_line),
                                               "at": json.loads(point_line.decode("utf-8"))["at"]})
        self.assertEqual((out["source"], out["left_out"], out["unreadable_lines"]), ("folder", [], 0))
        self.assertEqual(out["bytes"], sum(os.path.getsize(os.path.join(root, name))
                                           for root, _dirs, names in os.walk(aside) for name in names
                                           if name != replayaside.MANIFEST_FILE))
        self.assertEqual(sorted(every_file(aside)),
                         sorted([replayaside.MANIFEST_FILE, replayaside.EVENTS_FILE, replayaside.PENDING_COPY,
                                 replayaside.STATE_COPY] + ["files/" + rel for rel in expected]),
                         "the copy holds exactly what aside.json lists, and nothing of the work in progress")

    def test_the_set_aside_events_read_back_as_the_history_holds_them(self):
        self.set_aside()
        events = replayaside.aside_events(self.aside_path())
        self.assertEqual(events, [json.loads(raw.decode("utf-8")) for seq, raw in history_lines(self.computer.home)
                                  if seq > self.point])

    def test_a_replay_can_read_the_project_evaluation_from_the_set_aside_copy(self):
        self.set_aside()
        event = [event for event in replayaside.aside_events(self.aside_path()) if event["type"] == "project_record"][0]
        kept = projects.read_evaluation(replayaside.aside_files_dir(self.aside_path()), PID,
                                        event["payload"]["evaluation"])
        self.assertEqual(kept["score"], RESULT["score"])
        self.assertEqual(kept["files"], ["model.txt"])

    def test_engine_files_and_views_are_never_among_the_learners_files(self):
        self.computer.write("PROGRESS.md", "# Progress\n", at(95))
        self.computer.write("dashboard.html", "<html></html>\n", at(95))
        self.computer.write("notes/my-own-notes.txt", "kept by the learner\n", at(95))
        out = self.set_aside()
        self.assertIn("notes/my-own-notes.txt", out["files"], "any other file of the learner's is theirs")
        for rel in out["files"]:
            key = partkeys.part_key(rel)
            self.assertNotIn(key, (partkeys.CORE, partkeys.ARCHIVE, partkeys.VIEWS), rel)
            self.assertFalse(key.startswith("log-"), rel)
        names = set(every_file(replayaside.aside_files_dir(self.aside_path())))
        self.assertEqual(names, set(out["files"]))

    def test_the_folder_is_only_read(self):
        before = every_file(self.computer.home, skip=(syncids.SYNC_DIR,))
        self.set_aside(store_home=self.phone.home)
        self.assertEqual(every_file(self.computer.home, skip=(syncids.SYNC_DIR,)), before)
        self.assertEqual(os.listdir(syncids.sync_path(self.computer.home)), [syncids.ASIDE_DIR],
                         "only the set-aside copy was added, inside .etta-sync/")
        self.assertEqual(os.listdir(syncids.sync_path(self.computer.home, syncids.ASIDE_DIR)),
                         [os.path.basename(self.aside_path())], "and no partial folder is left")

    def test_files_named_by_events_are_set_aside_whatever_their_times(self):
        """A file copied in with its old date kept, or a clock set wrong: the files the set-aside
        events wrote are still set aside, because the replay needs them."""
        named = [self.lesson_out["notes_path"], "quizzes/2026-12/%s.json" % self.computer_quiz,
                 "quizzes/2026-12/%s.md" % self.computer_quiz, self.project_out["feedback_path"],
                 self.project_out["evaluation_path"], "projects/%s/model.txt" % PID]
        self.computer.stamp(named, at(-600))
        out = self.set_aside()
        whys = {entry["path"]: entry["why"] for entry in replayaside.read_aside(self.aside_path())["files"]}
        for rel in named:
            self.assertEqual(whys.get(rel), replayaside.WHY_NAMED, rel)
        self.assertEqual(whys["charts/slope-field.svg"], replayaside.WHY_CHANGED)
        self.assertEqual(len(out["files"]), len(named) + 1)

    def test_a_corrected_lesson_page_is_set_aside_for_its_event_whatever_its_time(self):
        # C411: only a lesson_done event named its lesson's page. A page corrected after the
        # common point (a lesson_notes event) was set aside for its date alone, so one with an
        # old date was left out, and the replay had no corrected text to add.
        computer = self.computer
        point = computer.last_seq()                    # the lesson is finished on both sides
        page = self.lesson_out["notes_path"]
        computer.command(at(95), lambda state: lessons.rewrite_notes(computer.home, state, CUR, "alg_003", at(95),
                                                                     "The corrected page."))
        computer.stamp([page], at(-600))
        replayaside.set_aside(computer.home, point, self.aside_path())
        whys = {entry["path"]: entry["why"] for entry in replayaside.read_aside(self.aside_path())["files"]}
        self.assertEqual(whys.get(page), replayaside.WHY_NAMED)

    def test_quiz_figures_are_named_by_their_quiz(self):
        figure = "charts/%s-q3.svg" % self.computer_quiz
        self.computer.write(figure, "<svg>figure</svg>\n", at(-600))
        self.computer.write("charts/%s-q3.svg" % self.shared_quiz, "<svg>old figure</svg>\n", at(-600))
        out = self.set_aside()
        self.assertIn(figure, out["files"])
        self.assertNotIn("charts/%s-q3.svg" % self.shared_quiz, out["files"])

    def test_a_little_clock_difference_between_devices_is_allowed_for(self):
        """The event at the common point may have been written by a device whose clock ran ahead."""
        point_time = datetime.fromisoformat(json.loads(line_at(self.computer.home, self.point))["at"]
                                            .replace("Z", "+00:00"))
        allowance = timedelta(seconds=replayaside.CLOCK_ALLOWANCE_SECONDS)
        self.assertGreaterEqual(allowance, timedelta(minutes=5), "a few minutes of difference are allowed for")
        self.assertLessEqual(allowance, timedelta(hours=1), "but not so much that a whole sitting comes along")
        self.computer.write("charts/five-minutes-before.svg", "<svg/>\n", point_time - timedelta(minutes=5))
        self.computer.write("charts/just-inside.svg", "<svg/>\n", point_time - allowance + timedelta(seconds=1))
        self.computer.write("charts/just-outside.svg", "<svg/>\n", point_time - allowance - timedelta(seconds=1))
        self.computer.write("charts/a-day-before.svg", "<svg/>\n", point_time - timedelta(days=1))
        out = self.set_aside()
        self.assertIn("charts/five-minutes-before.svg", out["files"])
        self.assertIn("charts/just-inside.svg", out["files"])
        self.assertNotIn("charts/just-outside.svg", out["files"])
        self.assertNotIn("charts/a-day-before.svg", out["files"])

    def test_a_file_the_other_record_lacks_is_set_aside_whatever_its_time(self):
        self.computer.write("projects/%s/photo.txt" % PID, "a photo of the working\n", at(-600))
        self.computer.write("charts/old-in-both.svg", "<svg/>\n", at(-600))
        os.makedirs(os.path.dirname(self.phone.path("charts/old-in-both.svg")), exist_ok=True)
        shutil.copy2(self.computer.path("charts/old-in-both.svg"), self.phone.path("charts/old-in-both.svg"))
        without = replayaside.set_aside(self.computer.home, self.point, self.aside_path(name="first"))
        self.assertNotIn("projects/%s/photo.txt" % PID, without["files"])
        out = self.set_aside(store_home=self.phone.home)
        self.assertIn("projects/%s/photo.txt" % PID, out["files"])
        self.assertNotIn("charts/old-in-both.svg", out["files"])
        whys = {entry["path"]: entry["why"] for entry in replayaside.read_aside(self.aside_path())["files"]}
        self.assertEqual(whys["projects/%s/photo.txt" % PID], replayaside.WHY_NEW)

    def test_a_file_too_large_to_carry_is_named_not_copied(self):
        big = "projects/%s/scan.txt" % PID
        self.computer.write(big, "x" * (C.PROJECT_FILE_MAX_BYTES + 1), at(94))
        self.computer.write("projects/%s/old-scan.txt" % PID, "y" * (C.PROJECT_FILE_MAX_BYTES + 1), at(-600))
        out = self.set_aside()
        self.assertNotIn(big, out["files"])
        self.assertEqual(out["left_out"], [{"path": big, "size": C.PROJECT_FILE_MAX_BYTES + 1,
                                            "reason": partkeys.REASON_PROJECT_FILE_TOO_LARGE}])

    def test_nothing_after_the_point(self):
        """A folder behind the other record has no work of its own: nothing but the old state."""
        self.phone.note(at(120), "Likes a recap at the end")     # well after the phone's quiz files
        newest = self.phone.last_seq()
        out = replayaside.set_aside(self.phone.home, newest, self.aside_path(self.phone))
        self.assertEqual((out["events"], out["first_seq"], out["last_seq"], out["types"]), (0, None, None, {}))
        self.assertEqual((out["files"], out["pending"], out["quiz_ids"]), ([], None, []))
        self.assertTrue(out["state_kept"])
        self.assertEqual(replayaside.aside_events(self.aside_path(self.phone)), [])

    def test_a_damaged_quiz_in_progress_and_state_are_still_set_aside(self):
        with open(self.computer.path(store.PENDING_FILE), "ab") as handle:
            handle.write(b"{ torn")
        with open(self.computer.path(store.STATE_FILE), "ab") as handle:
            handle.write(b" ")
        with open(self.computer.path(store.STATE_FILE), "rb") as handle:
            text = handle.read()
        with open(self.computer.path(store.STATE_FILE), "wb") as handle:
            handle.write(text.replace(b'"name": "Ada"', b'"name": "Eve"'))
        out = self.set_aside()
        self.assertEqual(out["pending"], {"quiz_id": None, "kind": None, "concept": None, "answered": False,
                                          "damaged": True})
        manifest = replayaside.read_aside(self.aside_path())
        self.assertEqual(manifest["state"]["checksum_ok"], False)
        self.assertEqual(out["created_at"], self.phone.created_at(), "the learner is still told apart")

    def test_damaged_lines_after_the_point_are_counted(self):
        newest = store.history_paths(self.computer.home)[-1]
        newest_seq = self.computer.last_seq()
        with open(newest, "ab") as handle:
            handle.write(b"{\"seq\": 77, \"type\": \"note\", \"payl")
        out = self.set_aside()
        self.assertEqual(out["unreadable_lines"], 1)
        self.assertEqual(out["last_seq"], newest_seq, "the damaged line is not an event")

    def test_where_a_set_aside_copy_may_go(self):
        home = self.computer.home
        for bad in (home, os.path.dirname(home), os.path.join(home, "lessons", "aside"),
                    os.path.join(home, "exports", "aside")):
            with self.assertRaises(ValueError, msg=bad):
                replayaside.set_aside(home, self.point, bad)
        full = os.path.join(self.tmp, "full")
        os.makedirs(full)
        with open(os.path.join(full, "something.txt"), "w") as handle:
            handle.write("x")
        a_file = os.path.join(self.tmp, "a-file")
        with open(a_file, "w") as handle:
            handle.write("x")
        for bad in (full, a_file, "", None):
            with self.assertRaises(ValueError, msg=bad):
                replayaside.set_aside(home, self.point, bad)
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        self.assertEqual(replayaside.set_aside(home, self.point, empty)["aside"], empty)
        with self.assertRaises(ValueError):
            replayaside.set_aside(home, self.point, empty)    # a second sitting never goes over the first

    def test_bad_sequence_numbers_are_value_errors(self):
        for bad in (True, -1, "3", 3.0, None, 9999):
            with self.assertRaises(ValueError, msg=repr(bad)):
                replayaside.set_aside(self.computer.home, bad, self.aside_path())
        self.assertFalse(os.path.exists(self.aside_path()))

    def test_an_interrupted_set_aside_leaves_nothing_in_place_and_can_be_repeated(self):
        real = store.write_raw
        calls = []

        def failing(home, rel, data, mtime_ns):
            calls.append(rel)
            if len(calls) == 4:
                raise EttaError("E_WRITE_FAILED", "Could not save: the disk is full", "Free some space.")
            return real(home, rel, data, mtime_ns)

        with mock.patch.object(store, "write_raw", side_effect=failing):
            self.assert_code("E_WRITE_FAILED", self.set_aside)
        self.assertFalse(os.path.exists(self.aside_path()))
        partial = self.aside_path() + ".partial"
        self.assertTrue(os.path.isdir(partial), "the interrupted copy is left marked as Etta's")
        out = self.set_aside()
        self.assertFalse(os.path.exists(partial), "and is cleared by the next try")
        self.assertEqual(out["events"], len(replayaside.aside_events(self.aside_path())))

    def test_a_copy_that_cannot_be_moved_into_place_is_cleared_by_the_next_try(self):
        real = os.rename
        with mock.patch.object(os, "rename", side_effect=OSError("the folder is locked")):
            error = self.assert_code("E_WRITE_FAILED", self.set_aside)
        self.assertIn("moved into place", error.message)
        self.assertFalse(os.path.exists(self.aside_path()))
        self.assertTrue(os.path.isdir(self.aside_path() + ".partial"))
        self.assertIs(os.rename, real)
        self.set_aside()
        self.assertFalse(os.path.exists(self.aside_path() + ".partial"))
        self.assertEqual(replayaside.read_aside(self.aside_path())["common_point"]["seq"], self.point)

    def test_the_learner_is_known_even_when_both_snapshots_are_damaged(self):
        for name in (store.STATE_FILE, store.BAK_FILE):
            with open(self.computer.path(name), "rb") as handle:
                data = handle.read()
            self.assertIn(b'"name": "Ada"', data, name)
            with open(self.computer.path(name), "wb") as handle:
                handle.write(data.replace(b'"name": "Ada"', b'"name": "Eve"'))
        out = self.set_aside()
        self.assertEqual(out["created_at"], self.phone.created_at(), "recovered as the engine would load it")
        self.assertEqual(replayaside.read_aside(self.aside_path())["state"]["checksum_ok"], False)

    def test_a_copy_that_does_not_read_back_as_written_is_refused(self):
        real = store.write_raw

        def spoiling(home, rel, data, mtime_ns):
            if rel.endswith(".svg"):
                data = data.replace(b"slope", b"SLOPE")
            return real(home, rel, data, mtime_ns)

        with mock.patch.object(store, "write_raw", side_effect=spoiling):
            error = self.assert_code("E_WRITE_FAILED", self.set_aside)
        self.assertIn("charts/slope-field.svg", error.message)
        self.assertIn("Nothing was set aside", error.fix)
        self.assertFalse(os.path.exists(self.aside_path()))

    def test_a_partial_folder_not_left_by_etta_is_never_removed(self):
        partial = self.aside_path() + ".partial"
        os.makedirs(partial)
        with open(os.path.join(partial, "keep-me.txt"), "w") as handle:
            handle.write("not Etta's")
        with self.assertRaises(ValueError):
            self.set_aside()
        self.assertTrue(os.path.isfile(os.path.join(partial, "keep-me.txt")))

    def test_read_aside_refuses_a_damaged_copy(self):
        self.set_aside()
        aside = self.aside_path()
        chart = os.path.join(replayaside.aside_files_dir(aside), "charts", "slope-field.svg")
        with open(chart, "ab") as handle:
            handle.write(b"x")
        error = self.assert_code("E_BAD_FILE", replayaside.read_aside, aside)
        self.assertIn("charts/slope-field.svg", error.message)
        self.assertEqual(replayaside.read_aside(aside, check=False)["record"],
                         syncids.record_id(self.computer.created_at()), "without the check it still reads")
        os.remove(chart)
        self.assert_code("E_BAD_FILE", replayaside.read_aside, aside)

    def test_read_aside_refuses_a_manifest_it_cannot_trust(self):
        self.set_aside()
        aside = self.aside_path()
        path = os.path.join(aside, replayaside.MANIFEST_FILE)
        with open(path, encoding="utf-8") as handle:
            good = json.load(handle)
        spoiled = []
        for change in ({"format": 2}, {"kind": "something else"}, {"app": "Other"}, {"files": "all"},
                       {"files": [{"path": "../state.json"}]}, {"files": [{"path": "history/2026-12/2026-12-21.jsonl"}]},
                       {"events": dict(good["events"], count=good["events"]["count"] + 1)},
                       {"pending": dict(good["pending"], file="../../etta.json")}):
            spoiled.append(dict(good, **change))
        for manifest in spoiled:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(manifest, handle)
            self.assert_code("E_BAD_FILE", replayaside.read_aside, aside)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        self.assert_code("E_BAD_FILE", replayaside.read_aside, aside)
        os.remove(path)
        self.assert_code("E_BAD_FILE", replayaside.read_aside, aside)


# --- sitting files -----------------------------------------------------------------------------------------

class SittingFileTest(AsideCase):
    def setUp(self):
        super().setUp()
        self.study_on_both()
        replayaside.set_aside(self.computer.home, self.point, self.aside_path(), store_home=self.phone.home)
        self.exports = self.computer.path("exports")
        # 02:00 UTC on December 22 is still December 21 for this learner.
        self.written = replayaside.write_sitting_file(self.aside_path(), self.exports,
                                                      now=datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc))
        self.zip_path = self.written["path"]

    def members(self, path=None):
        with zipfile.ZipFile(path or self.zip_path) as archive:
            return [(info.filename, archive.read(info)) for info in archive.infolist()]

    def rewrite(self, change_manifest=None, change_members=None):
        """A copy of the sitting file with its manifest or members changed."""
        members = self.members()
        manifest = json.loads(members[0][1].decode("utf-8"))
        if change_manifest:
            change_manifest(manifest)
        members[0] = (members[0][0], json.dumps(manifest).encode("utf-8"))
        if change_members:
            members = change_members(members)
        path = os.path.join(self.tmp, "spoiled-%d.zip" % len(os.listdir(self.tmp)))
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members:
                archive.writestr(name, data)
        return path

    def assert_refused_untouched(self, code, path, **kwargs):
        target = kwargs.pop("aside", self.aside_path(self.phone, "adopted"))
        error = self.assert_code(code, replayaside.read_sitting_file, path, target, **kwargs)
        self.assertFalse(os.path.exists(target), "nothing written")
        self.assertFalse(os.path.exists(target + ".partial"), "not even a partial copy")
        self.assertIn("Nothing was changed", error.fix)
        return error

    def test_the_file_is_named_by_the_learners_date_and_holds_what_the_design_names(self):
        self.assertEqual(self.written["name"], "etta-sitting-2026-12-21.zip")
        self.assertEqual(os.path.dirname(self.zip_path), self.exports)
        names = [name for name, _data in self.members()]
        self.assertEqual(names[0], replayaside.SITTING_MANIFEST)
        self.assertNotIn(replayaside.STATE_COPY, names, "the old state stays behind")
        manifest = json.loads(self.members()[0][1].decode("utf-8"))
        created_at = self.computer.created_at()
        self.assertEqual((manifest["app"], manifest["kind"], manifest["format"]), ("Etta", "sitting", 1))
        self.assertEqual((manifest["record"], manifest["created_at"]), (syncids.record_id(created_at), created_at))
        self.assertEqual(manifest["common_point"]["seq"], self.point)
        self.assertEqual(manifest["written_at"], "2026-12-22T02:00:00Z")
        self.assertEqual(sorted(names[1:]), sorted([replayaside.EVENTS_FILE, replayaside.PENDING_COPY]
                                                   + ["files/" + entry["path"] for entry in manifest["files"]]))
        self.assertEqual((self.written["events"], self.written["pending"], self.written["common_point"]),
                         (manifest["events"]["count"], self.pending_quiz, self.point))
        self.assertLess(self.written["bytes"], 100000, "small enough to download and attach anywhere")
        self.assertEqual(self.written["bytes"], os.path.getsize(self.zip_path))

    def test_an_earlier_sitting_file_is_never_replaced(self):
        again = replayaside.write_sitting_file(self.aside_path(), self.exports,
                                               now=datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc))
        self.assertEqual(again["name"], "etta-sitting-2026-12-21-2.zip")
        self.assertTrue(os.path.isfile(self.zip_path))
        named = os.path.join(self.tmp, "chosen", "my-sitting.zip")
        self.assertEqual(replayaside.write_sitting_file(self.aside_path(), named)["path"], named)

    def test_a_sitting_file_comes_back_whole(self):
        adopted = self.aside_path(self.phone, "adopted")
        out = replayaside.read_sitting_file(self.zip_path, adopted)
        original = replayaside.read_aside(self.aside_path())
        back = replayaside.read_aside(adopted)
        self.assertEqual(out["source"], "sitting file")
        self.assertEqual(back["sitting_file"], "etta-sitting-2026-12-21.zip")
        self.assertIsNone(back["state"])
        self.assertFalse(out["state_kept"])
        for key in ("record", "created_at", "common_point", "events", "pending", "files", "left_out",
                    "set_aside_at", "settings"):
            self.assertEqual(back[key], original[key], key)
        first = every_file(self.aside_path())
        second = every_file(adopted)
        for rel, (data, mtime_ns) in first.items():
            if rel in (replayaside.MANIFEST_FILE, replayaside.STATE_COPY):
                continue
            self.assertEqual(second[rel][0], data, rel)
            if rel.startswith(replayaside.FILES_DIR + "/") or rel == replayaside.PENDING_COPY:
                self.assertEqual(second[rel][1], mtime_ns, "the file's own time, from the manifest: " + rel)
        self.assertEqual(set(second) - set(first), set())
        self.assertEqual(replayaside.aside_events(adopted), replayaside.aside_events(self.aside_path()))
        self.assertIs(out["point_in_folder"], True, "the phone still holds the common point's line")
        self.assertEqual(out["quiz_ids"], [self.computer_quiz, self.pending_quiz])

    def test_the_learner_may_be_named_by_created_at_or_by_folder(self):
        elsewhere = os.path.join(self.tmp, "elsewhere", "adopted")
        out = replayaside.read_sitting_file(self.zip_path, elsewhere, created_at=self.computer.created_at())
        self.assertIsNone(out["point_in_folder"])
        out = replayaside.read_sitting_file(self.zip_path, os.path.join(self.tmp, "elsewhere", "again"),
                                            home=self.phone.home)
        self.assertIs(out["point_in_folder"], True)
        with self.assertRaises(ValueError):
            replayaside.read_sitting_file(self.zip_path, os.path.join(self.tmp, "elsewhere", "third"))

    def went_another_way(self):
        """A copy of the phone's folder that holds a different event at the common point: the
        same learner, whose record was replaced after the sitting was set aside, say."""
        early = self.phone.copy_to(os.path.join(self.tmp, "early", "Etta"))
        point_line = line_at(self.phone.home, self.point)
        changed = json.loads(point_line.decode("utf-8"))
        changed["payload"] = {"text": "a different note"}
        for path in store.history_paths(early.home):
            with open(path, "rb") as handle:
                data = handle.read()
            with open(path, "wb") as handle:
                handle.write(data.replace(point_line, json.dumps(changed).encode("utf-8")))
        return early

    def started_in_the_same_second(self, name="Grace"):
        """Another learner, whose record was started in the very second Ada's was: the same
        created_at, and so the same record id (C019)."""
        other = Device(os.path.join(self.tmp, name, "Etta"))
        state = store.init_home(other.home, SETTINGS, {"name": name}, at(0))
        other.stamp(state["_dirty"], at(0))
        other.ready(at(1))
        other.quiz(at(2), "alg_001", "G")
        other.note(at(60), "Likes word problems")
        other.note(at(95), "Asked about the unit circle")
        self.assertEqual(other.created_at(), self.computer.created_at())
        return other

    def test_the_point_is_reported_missing_from_a_folder_whose_history_went_another_way(self):
        """The same learner, but this copy holds a different event at the common point (its
        record was replaced after the sitting was set aside, say)."""
        early = self.went_another_way()
        # C019: until 1.16 the file was unpacked here without a word, although nothing but the
        # second the record was started in said it was this learner's. It now stops first, and
        # is taken, and the point reported missing as before, once the learner has confirmed.
        self.assert_refused_untouched("E_SYNC_WRONG_RECORD", self.zip_path, aside=self.aside_path(early, "adopted"))
        out = replayaside.read_sitting_file(self.zip_path, self.aside_path(early, "adopted"), same_learner=True)
        self.assertIs(out["point_in_folder"], False)

    def test_the_same_learner_on_another_device_is_asked_nothing(self):
        # C019: the phone went on from the common point with work of its own. Its history still
        # holds the line the file says both copies shared, and that line is the evidence.
        self.assertGreater(self.phone.last_seq(), self.point)
        out = replayaside.read_sitting_file(self.zip_path, self.aside_path(self.phone, "adopted"))
        self.assertIs(out["point_in_folder"], True)
        self.assertEqual(out["events"], self.written["events"])

    def test_a_learner_whose_record_was_started_in_the_same_second_is_stopped_with_nothing_written(self):
        # C019: the record id is made from the second the record was started in, so the file
        # passes both checks of whose it is. This folder's history does not hold the line the
        # file says both copies shared, and that is what stops it.
        other = self.started_in_the_same_second()
        before = every_file(other.home)
        error = self.assert_refused_untouched("E_SYNC_WRONG_RECORD", self.zip_path,
                                              aside=self.aside_path(other, "adopted"))
        self.assertEqual(every_file(other.home), before, "nothing written in that learner's folder")
        self.assertFalse(os.path.exists(syncids.sync_path(other.home)))
        self.assertIn("may belong to a different learner", error.message)
        self.assertIn("does not hold", error.message)
        self.assertIn("--same-learner", error.fix)
        self.assertIn("ask the learner the question under `say`, and wait for their own answer", error.fix)
        self.assertIn("Load the record again first", error.fix)
        self.assertIn("Is this file from your own Etta sessions?", error.say)
        self.assertIn("December 21, 2026", error.say, "the day the file was made, in the learner's own time")

    def test_once_the_learner_has_said_the_file_is_theirs_it_is_taken(self):
        # C019: a folder whose history went another way is still the same learner's, and only
        # the learner can say so.
        for device in (self.went_another_way(), self.started_in_the_same_second()):
            aside = self.aside_path(device, "adopted")
            out = replayaside.read_sitting_file(self.zip_path, aside, same_learner=True)
            self.assertIs(out["point_in_folder"], False)
            self.assertEqual(out["events"], self.written["events"])
            self.assertEqual(replayaside.aside_events(aside), replayaside.aside_events(self.aside_path()))

    def test_a_record_started_a_second_later_is_another_learners_whatever_anyone_says(self):
        other = Device(os.path.join(self.tmp, "later", "Etta"))
        other.init(START + timedelta(seconds=1))
        for said in (False, True):
            error = self.assert_refused_untouched("E_SYNC_WRONG_RECORD", self.zip_path,
                                                  aside=self.aside_path(other, "adopted"), same_learner=said)
            self.assertIn("belongs to a different learner", error.message)
            self.assertNotIn("--same-learner", error.fix)
            self.assertEqual(error.say, "", "nothing to ask: the two records were started at different times")
        self.assertFalse(os.path.exists(syncids.sync_path(other.home)))

    def test_another_learners_sitting_file_is_refused(self):
        other = Device(os.path.join(self.tmp, "other", "Etta"))
        other.init(at(5))
        error = self.assert_refused_untouched("E_SYNC_WRONG_RECORD", self.zip_path,
                                              aside=self.aside_path(other, "adopted"))
        self.assertIn("different learner", error.message)
        self.assertFalse(os.path.exists(syncids.sync_path(other.home)), "nothing written in that folder")
        self.assert_refused_untouched("E_SYNC_WRONG_RECORD", self.zip_path,
                                      aside=os.path.join(self.tmp, "x", "adopted"), created_at=other.created_at())

    def test_a_newer_format_is_refused(self):
        newer = self.rewrite(lambda manifest: manifest.update(format=2, new_field="something new"))
        error = self.assert_refused_untouched("E_SYNC_NEWER_FORMAT", newer)
        self.assertIn("Update the Etta skill", error.fix)

    def test_damaged_or_foreign_files_are_refused_with_nothing_written(self):
        not_zip = os.path.join(self.tmp, "not-a-zip.zip")
        with open(not_zip, "w") as handle:
            handle.write("hello")
        with open(self.zip_path, "rb") as handle:
            data = handle.read()
        cut = os.path.join(self.tmp, "cut-short.zip")
        with open(cut, "wb") as handle:
            handle.write(data[:len(data) // 2])

        def swap(name, new_data):
            return lambda members: [(member, new_data if member == name else old) for member, old in members]

        chart = "files/charts/slope-field.svg"

        def listed(rel):
            """A files entry that is right in every way but its path, holding the one byte b"x"."""
            return {"path": rel, "why": replayaside.WHY_CHANGED, "size": 1, "sha256": replayaside._sha256(b"x"),
                    "mtime_ns": "1"}

        cases = {
            "no file": os.path.join(self.tmp, "missing.zip"),
            "not a zip": not_zip,
            "cut short": cut,
            "a member changed": self.rewrite(change_members=swap(chart, b"<svg>changed</svg>\n")),
            "an extra member": self.rewrite(change_members=lambda m: m + [("files/charts/extra.svg", b"<svg/>")]),
            "a missing member": self.rewrite(change_members=lambda m: [x for x in m if x[0] != chart]),
            "no manifest": self.rewrite(change_members=lambda m: m[1:]),
            "another kind": self.rewrite(lambda manifest: manifest.update(kind="skill-export")),
            "no format": self.rewrite(lambda manifest: manifest.pop("format")),
            "a record id of another learner": self.rewrite(lambda manifest: manifest.update(record="aaaaaaaaaa")),
            "no common point": self.rewrite(lambda manifest: manifest.update(common_point=None)),
            "a path out of the folder": self.rewrite(
                lambda manifest: manifest["files"].append(listed("../escape.txt")),
                lambda m: m + [("files/../escape.txt", b"x")]),
            "a path into the engine's files": self.rewrite(
                lambda manifest: manifest["files"].append(listed("history/2026-12/2026-12-21.jsonl")),
                lambda m: m + [("files/history/2026-12/2026-12-21.jsonl", b"x")]),
            "a path into the quiz in progress": self.rewrite(
                lambda manifest: manifest["files"].append(listed("pending/quiz.json")),
                lambda m: m + [("files/pending/quiz.json", b"x")]),
            "a path into the views": self.rewrite(
                lambda manifest: manifest["files"].append(listed("dashboard.html")),
                lambda m: m + [("files/dashboard.html", b"x")]),
            "the old state": self.rewrite(change_members=lambda m: m + [("state.json", b"{}")]),
            "a time that is not a number": self.rewrite(
                lambda manifest: manifest["files"][0].update(mtime_ns="yesterday")),
        }
        events = [member for member in self.members() if member[0] == replayaside.EVENTS_FILE][0][1]
        early_line = line_at(self.computer.home, self.point) + b"\n"
        early = self.rewrite(
            lambda manifest: manifest["events"].update(size=len(early_line + events),
                                                       sha256=replayaside._sha256(early_line + events),
                                                       count=manifest["events"]["count"] + 1),
            swap(replayaside.EVENTS_FILE, early_line + events))
        cases["an event at the common point"] = early
        cases["a wrong count of events"] = self.rewrite(
            lambda manifest: manifest["events"].update(count=manifest["events"]["count"] - 1))
        duplicate = os.path.join(self.tmp, "twice.zip")
        with zipfile.ZipFile(duplicate, "w") as archive:
            for name, data_bytes in self.members():
                archive.writestr(name, data_bytes)
            with self.assertWarns(UserWarning):
                archive.writestr(chart, b"<svg>second</svg>")
        cases["a member named twice"] = duplicate
        for what, path in cases.items():
            with self.subTest(what):
                self.assert_refused_untouched("E_BAD_FILE", path)

    def test_members_larger_than_an_import_may_hold_are_refused(self):
        def never(*args, **kwargs):
            raise AssertionError("a member larger than the limit is never unpacked")

        with mock.patch.object(C, "IMPORT_FILE_MAX_BYTES", 100), \
                mock.patch.object(zipfile.ZipFile, "open", side_effect=never):
            error = self.assert_refused_untouched("E_BAD_FILE", self.zip_path)
        self.assertIn("larger than an import may hold", error.message)
        with mock.patch.object(C, "IMPORT_FILE_MAX_BYTES", 100):
            self.assert_refused_untouched("E_BAD_FILE", self.zip_path)
        with mock.patch.object(C, "IMPORT_TOTAL_MAX_BYTES", 1000):
            self.assert_refused_untouched("E_BAD_FILE", self.zip_path)

    def test_a_damaged_set_aside_copy_is_not_written_out(self):
        with open(os.path.join(self.aside_path(), replayaside.EVENTS_FILE), "ab") as handle:
            handle.write(b"{\"seq\": 1}\n")
        self.assert_code("E_BAD_FILE", replayaside.write_sitting_file, self.aside_path(),
                         os.path.join(self.tmp, "out"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "out")))

    def test_sitting_file_names(self):
        self.assertEqual(replayaside.sitting_file_name("2026-12-21"), "etta-sitting-2026-12-21.zip")
        self.assertEqual(replayaside.sitting_file_name(START.date()), "etta-sitting-2026-12-21.zip")
        for bad in ("2026-12-21T10:00:00Z", "yesterday", None):
            with self.assertRaises(ValueError):
                replayaside.sitting_file_name(bad)

    def test_a_sitting_file_written_twice_is_the_same_file(self):
        when = datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)
        first = replayaside.write_sitting_file(self.aside_path(), os.path.join(self.tmp, "one.zip"), now=when)
        second = replayaside.write_sitting_file(self.aside_path(), os.path.join(self.tmp, "two.zip"), now=when)
        with open(first["path"], "rb") as one, open(second["path"], "rb") as two:
            self.assertEqual(one.read(), two.read())


if __name__ == "__main__":
    unittest.main()
