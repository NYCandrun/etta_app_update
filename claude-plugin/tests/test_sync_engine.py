"""The engine changes the shared learner record needs (design: docs/design/SYNC.md, sections 3.1,
4, 7.1, 8.1 and 12), tested on their own, without a store:

- store.write_raw and store.remove_raw copy a file in, or delete it, exactly: engine-owned
  files included, every path kept inside the home, each file's modification time kept to
  the nanosecond;
- the sync state folder .etta-sync/ belongs to the engine: write_text and remove_file refuse it;
- a record saved by a newer skill keeps its higher curriculum version when an older skill
  loads and saves it, and the newer skill then finds nothing to record;
- inside store.replay_origin(original_time), every event commit writes carries
  "replayed_from" with that time;
- project record keeps the evaluation beside the feedback, in a file a replay can record again.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants, lessons, projects, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_surfaces_support import NOW, SmallHomeCase, day, needs_gamify  # noqa: E402

ETTA = os.path.join(_paths.SCRIPTS_DIR, "etta.py")
SETTINGS = {"utc_offset_minutes": -300, "daily_goal_minutes": 45}
LEARNER = {"name": "Ada", "goal": "physics", "target": "astrophysics"}
START = "2026-12-20T15:00:00Z"
# A modification time with every nanosecond digit in use: 2026-12-20, 15:00:00.123456789 UTC.
EXACT_NS = 1797786000123456789
CURRENT = {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}
NEWER = {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION + 1}
ESCAPING = ["/etc/passwd", "../outside.txt", "lessons/../../outside.txt", "./../outside.txt",
            "..\\outside.txt", "C:\\Users\\someone\\x.txt", "c:/x.txt", "\\\\server\\share\\x", "", ".", "./"]


def at(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def read_events(home):
    events = []
    for folder, _dirs, names in sorted(os.walk(os.path.join(home, "history"))):
        for name in sorted(names):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                events.extend(json.loads(line) for line in handle if line.strip())
    return sorted(events, key=lambda event: event["seq"])


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def every_file(folder):
    """{relative path: (bytes, modification time in nanoseconds)} of every file under `folder`."""
    found = {}
    for root, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder).replace(os.sep, "/")] = (handle.read(),
                                                                            os.stat(path).st_mtime_ns)
    return found


class FolderCase(unittest.TestCase):
    """An Etta home in a temporary folder, with the clock pinned to START."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-sync-engine-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        self.outside = os.path.join(self.tmp, "outside")
        os.makedirs(self.outside)
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = START
        self.addCleanup(self._restore_now, previous)

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def init(self):
        return store.init_home(self.home, SETTINGS, LEARNER)

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def commit_row(self, when, cid="alg_001", **fields):
        """One load, change and commit, as a separate command would do it."""
        state = store.load(self.home)
        row = store.row(state, cid)
        row.update(fields)
        store.set_row(state, cid, row)
        return store.commit(self.home, state, "test", {"cid": cid}, now=at(when))

    def assert_refused(self, call, code="E_BAD_PATH"):
        with self.assertRaises(EttaError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)
        self.assertTrue(caught.exception.message and caught.exception.fix)
        return caught.exception


# --- the raw writer ---------------------------------------------------------------------------

class WriteRawTest(FolderCase):
    def test_the_exact_bytes_and_modification_time_are_written(self):
        data = b"line one\r\nline two\n\x00\xff\xfe not text at all"
        rel = store.write_raw(self.home, "quizzes/2026-12/q-20261220-150000-alg_001.json", data, EXACT_NS)
        self.assertEqual(rel, "quizzes/2026-12/q-20261220-150000-alg_001.json")
        path = self.path("quizzes", "2026-12", "q-20261220-150000-alg_001.json")
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), data)
        self.assertEqual(os.stat(path).st_mtime_ns, EXACT_NS)

    def test_the_time_may_be_given_as_decimal_text(self):
        store.write_raw(self.home, "charts/a.svg", b"<svg/>", str(EXACT_NS))
        self.assertEqual(os.stat(self.path("charts", "a.svg")).st_mtime_ns, EXACT_NS)
        store.write_raw(self.home, "charts/b.svg", b"<svg/>", " %d " % (EXACT_NS - 5))
        self.assertEqual(os.stat(self.path("charts", "b.svg")).st_mtime_ns, EXACT_NS - 5)

    def test_no_time_leaves_the_time_of_writing(self):
        store.write_raw(self.home, "charts/a.svg", b"<svg/>", None)
        self.assertNotEqual(os.stat(self.path("charts", "a.svg")).st_mtime_ns, EXACT_NS)

    def test_an_empty_file_is_written(self):
        store.write_raw(self.home, "notes/empty.md", b"", EXACT_NS)
        self.assertEqual(os.path.getsize(self.path("notes", "empty.md")), 0)

    def test_engine_owned_files_may_be_written(self):
        for rel in ("etta.json", "state.json", "state.json.bak", "history/2026-12/2026-12-20.jsonl",
                    "backups/state-2026-12-20.json", "pending/quiz.json", "archive/history.jsonl",
                    ".etta-sync/link.json", ".etta-sync/incoming/state.json"):
            self.assertEqual(store.write_raw(self.home, rel, rel.encode("utf-8"), EXACT_NS), rel)
            path = self.path(*rel.split("/"))
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), rel.encode("utf-8"))
            self.assertEqual(os.stat(path).st_mtime_ns, EXACT_NS, rel)

    def test_the_path_is_cleaned(self):
        self.assertEqual(store.write_raw(self.home, "lessons\\algebra\\notes.md", b"x", EXACT_NS),
                         "lessons/algebra/notes.md")
        self.assertEqual(store.write_raw(self.home, "./lessons//algebra/./more.md", b"y", EXACT_NS),
                         "lessons/algebra/more.md")
        self.assertTrue(os.path.isfile(self.path("lessons", "algebra", "more.md")))

    def test_paths_that_leave_the_home_are_refused_and_nothing_is_written(self):
        os.makedirs(self.home)
        for rel in ESCAPING:
            error = self.assert_refused(lambda: store.write_raw(self.home, rel, b"x", EXACT_NS))
            self.assertIn("Nothing was changed", error.fix)
        self.assertEqual(os.listdir(self.outside), [])
        self.assertEqual(os.listdir(self.home), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "outside.txt")))

    @unittest.skipUnless(hasattr(os, "symlink"), "this system has no symbolic links")
    def test_a_symbolic_link_out_of_the_home_is_refused(self):
        os.makedirs(self.home)
        try:
            os.symlink(self.outside, self.path("elsewhere"))
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links cannot be made here")
        self.assert_refused(lambda: store.write_raw(self.home, "elsewhere/x.txt", b"x", EXACT_NS))
        self.assertEqual(os.listdir(self.outside), [])

    def test_an_existing_file_is_replaced_and_no_temporary_file_is_left(self):
        store.write_raw(self.home, "state.json", b"old", EXACT_NS - 10 ** 9)
        store.write_raw(self.home, "state.json", b"new", EXACT_NS)
        with open(self.path("state.json"), "rb") as handle:
            self.assertEqual(handle.read(), b"new")
        self.assertEqual(os.stat(self.path("state.json")).st_mtime_ns, EXACT_NS)
        self.assertEqual(os.listdir(self.home), ["state.json"])

    def test_a_folder_that_refuses_renames_still_gets_the_bytes_and_the_time(self):
        store.write_raw(self.home, "state.json", b"old", EXACT_NS - 10 ** 9)
        with mock.patch("ettalib.store.os.replace", side_effect=OSError("rename refused here")):
            store.write_raw(self.home, "state.json", b"new", EXACT_NS)
        with open(self.path("state.json"), "rb") as handle:
            self.assertEqual(handle.read(), b"new")
        self.assertEqual(os.stat(self.path("state.json")).st_mtime_ns, EXACT_NS)
        self.assertEqual(os.listdir(self.home), ["state.json"])

    def test_a_failed_write_says_so_and_leaves_no_temporary_file(self):
        os.makedirs(self.path("charts", "a.svg"))          # a folder where the file should go
        error = self.assert_refused(lambda: store.write_raw(self.home, "charts/a.svg", b"x", EXACT_NS),
                                    code="E_WRITE_FAILED")
        self.assertIn("Could not save", error.message)
        self.assertEqual(os.listdir(self.path("charts")), ["a.svg"])

    def test_wrong_kinds_of_argument_are_a_programming_error(self):
        with self.assertRaises(TypeError):
            store.write_raw(self.home, "a.txt", "text, not bytes", EXACT_NS)
        for bad_time in (1.5, True, "soon", "12.5", [EXACT_NS]):
            with self.assertRaises(TypeError, msg=repr(bad_time)):
                store.write_raw(self.home, "a.txt", b"x", bad_time)
        self.assertFalse(os.path.exists(self.path("a.txt")))

    def test_a_whole_record_copied_with_the_raw_writer_is_identical_and_loads(self):
        """What applying a load does: every file copied in, bytes and times exact."""
        self.init()
        for minute in range(1, 6):
            self.commit_row("2026-12-20T15:%02d:00Z" % minute, attempts=minute, mastery=0.1 * minute)
        store.write_text(self.home, "lessons/algebra/alg_001.md", "Notes \u2013 with a dash.\n")
        original = every_file(self.home)
        copy_home = os.path.join(self.tmp, "Copy")
        for rel, (data, mtime_ns) in sorted(original.items()):
            store.write_raw(copy_home, rel, data, mtime_ns)
        self.assertEqual(every_file(copy_home), original)
        loaded, expected = store.load(copy_home), store.load(self.home)
        self.assertEqual(loaded, expected)
        self.assertNotIn("_recovered_from", loaded)


class RemoveRawTest(FolderCase):
    def test_engine_owned_files_may_be_removed(self):
        for rel in ("state.json.bak", "pending/quiz.json", ".etta-sync/out/plan.json", "lessons/a.md"):
            store.write_raw(self.home, rel, b"x", EXACT_NS)
            self.assertEqual(store.remove_raw(self.home, rel), [rel])
            self.assertFalse(os.path.exists(self.path(*rel.split("/"))), rel)
        self.assertTrue(os.path.isdir(self.path("pending")), "folders are left in place")

    def test_a_missing_file_is_nothing_removed(self):
        os.makedirs(self.home)
        self.assertEqual(store.remove_raw(self.home, "pending/quiz.json"), [])
        store.write_raw(self.home, "state.json", b"{}", EXACT_NS)
        self.assertEqual(store.remove_raw(self.home, "state.json/inside"), [], "a file where a folder would be")
        self.assertTrue(os.path.isfile(self.path("state.json")))

    def test_the_path_is_cleaned(self):
        store.write_raw(self.home, "charts/a.svg", b"x", EXACT_NS)
        self.assertEqual(store.remove_raw(self.home, "charts\\.\\a.svg"), ["charts/a.svg"])

    def test_paths_that_leave_the_home_are_refused_and_nothing_is_removed(self):
        os.makedirs(self.home)
        bystander = os.path.join(self.tmp, "outside.txt")
        with open(bystander, "w") as handle:
            handle.write("not Etta's")
        for rel in ESCAPING:
            self.assert_refused(lambda: store.remove_raw(self.home, rel))
        self.assertTrue(os.path.isfile(bystander))

    @unittest.skipUnless(hasattr(os, "symlink"), "this system has no symbolic links")
    def test_a_symbolic_link_out_of_the_home_is_refused(self):
        os.makedirs(self.home)
        target = os.path.join(self.outside, "x.txt")
        with open(target, "w") as handle:
            handle.write("not Etta's")
        try:
            os.symlink(self.outside, self.path("elsewhere"))
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links cannot be made here")
        self.assert_refused(lambda: store.remove_raw(self.home, "elsewhere/x.txt"))
        self.assertTrue(os.path.isfile(target))

    def test_a_folder_is_refused_and_kept(self):
        store.write_raw(self.home, "history/2026-12/2026-12-20.jsonl", b"{}\n", EXACT_NS)
        error = self.assert_refused(lambda: store.remove_raw(self.home, "history/2026-12"))
        self.assertIn("folder", error.message)
        self.assertTrue(os.path.isfile(self.path("history", "2026-12", "2026-12-20.jsonl")))


# --- the sync state folder belongs to the engine --------------------------------------------

class SyncFolderTest(FolderCase):
    def test_write_text_refuses_the_sync_folder(self):
        self.init()
        for rel in (".etta-sync/link.json", ".etta-sync", "./.etta-sync/base.json", ".ETTA-SYNC/x.md",
                    ".etta-sync\\step.json", ".etta-sync/out/head.json"):
            self.assert_refused(lambda: store.write_text(self.home, rel, "{}"))
        self.assertFalse(os.path.exists(self.path(".etta-sync")))

    def test_remove_file_refuses_the_sync_folder(self):
        store.write_raw(self.home, ".etta-sync/link.json", b"{}", EXACT_NS)
        self.assert_refused(lambda: store.remove_file(self.home, ".etta-sync/link.json"))
        self.assertTrue(os.path.isfile(self.path(".etta-sync", "link.json")))

    def test_the_other_engine_owned_paths_are_still_refused(self):
        self.init()
        for rel in ("state.json", "etta.json", "history/x.jsonl", "pending/quiz.json", "archive/a.jsonl",
                    "backups/state-2026-12-20.json", "state.json.bak"):
            self.assert_refused(lambda: store.write_text(self.home, rel, "{}"))

    def test_learner_files_are_still_written(self):
        self.init()
        self.assertEqual(store.write_text(self.home, "lessons/algebra/alg_001.md", "Notes"),
                         "lessons/algebra/alg_001.md")


# --- an older skill never lowers the curriculum version -----------------------------------

class CurriculumVersionTest(FolderCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.commit_row("2026-12-20T15:01:00Z", "alg_001", attempts=2, mastery=0.9)
        self.commit_row("2026-12-20T15:02:00Z", "zzz_999", attempts=1, mastery=0.4)   # an id no curriculum has

    def saved_as(self, curriculum):
        """Rewrite the snapshot and the marker as a skill with `curriculum` would have left them."""
        marker = read_json(self.path("etta.json"))
        marker["curriculum"] = dict(curriculum)
        with open(self.path("etta.json"), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        snapshot = read_json(self.path("state.json"))
        snapshot["curriculum"] = dict(curriculum)
        snapshot["checksum"] = store.checksum(snapshot)
        with open(self.path("state.json"), "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle)

    def test_an_older_skill_loads_and_saves_without_lowering_the_version(self):
        self.saved_as(NEWER)
        state = store.load(self.home)
        self.assertNotIn("_curriculum_changed", state)
        self.assertEqual(state["curriculum"], NEWER)
        self.assertIsNone(store.record_curriculum_upgrade(self.home, state), "open records nothing")
        row = store.row(state, "alg_002")
        row["attempts"] = 1
        store.set_row(state, "alg_002", row)
        result = store.commit(self.home, state, "quiz_record", {"quiz_id": "q"}, now=at("2026-12-20T15:05:00Z"))
        self.assertNotIn("etta.json", result["dirty"])
        events = read_events(self.home)
        self.assertNotIn("curriculum_upgrade", [event["type"] for event in events])
        self.assertNotIn("curriculum", events[-1]["patch"])

        again = store.load(self.home)
        self.assertEqual(again["curriculum"], NEWER)
        self.assertEqual(read_json(self.path("state.json"))["curriculum"], NEWER)
        self.assertEqual(read_json(self.path("etta.json"))["curriculum"], NEWER)
        self.assertEqual(sorted(again["concepts"]), ["alg_001", "alg_002", "zzz_999"], "no row dropped")

    def test_the_newer_skill_then_finds_nothing_to_record(self):
        newer_skill = mock.patch.object(constants, "CURRICULUM_VERSION", NEWER["version"])
        with newer_skill:                                     # the newer device upgrades the record
            state = store.load(self.home)
            self.assertEqual(state["_curriculum_changed"]["to"], NEWER)
            store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:05:00Z"))
        self.commit_row("2026-12-20T15:06:00Z", "alg_003", attempts=1)   # the older device studies
        self.assertEqual(store.load(self.home)["curriculum"], NEWER)
        with newer_skill:                                     # and the newer device comes back
            state = store.load(self.home)
            self.assertNotIn("_curriculum_changed", state)
            self.assertIsNone(store.record_curriculum_upgrade(self.home, state))
        types = [event["type"] for event in read_events(self.home)]
        self.assertEqual(types.count("curriculum_upgrade"), 1)
        rebuilt = store.rebuild(self.home)
        self.assertEqual(rebuilt["curriculum"], NEWER)
        self.assertEqual(sorted(rebuilt["concepts"]), ["alg_001", "alg_003", "zzz_999"])

    def test_a_lower_version_is_still_upgraded(self):
        older = dict(CURRENT, version=CURRENT["version"] - 1)
        self.saved_as(older)
        state = store.load(self.home)
        self.assertEqual(state["_curriculum_changed"], {"from": older, "to": CURRENT})
        store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:05:00Z"))
        self.assertEqual(store.load(self.home)["curriculum"], CURRENT)
        self.assertEqual(read_json(self.path("etta.json"))["curriculum"], CURRENT)

    def test_another_curriculum_is_still_recorded_whatever_its_version(self):
        other = {"id": "astrolabe-421", "version": CURRENT["version"] + 5}
        self.saved_as(other)
        self.assertEqual(store.load(self.home)["_curriculum_changed"], {"from": other, "to": CURRENT})

    def test_a_version_that_is_not_a_whole_number_is_replaced(self):
        for version in (str(NEWER["version"]), True, None, NEWER["version"] + 0.5):
            self.saved_as(dict(CURRENT, version=version))
            self.assertIn("_curriculum_changed", store.load(self.home), repr(version))

    def test_the_command_line_never_lowers_the_version(self):
        """open, then a recorded change, through etta.py as the tutor runs it."""
        self.saved_as(NEWER)
        env = {key: value for key, value in os.environ.items()
               if key not in ("ETTA_NOW", constants.DEFAULT_HOME_ENV)}
        env["HOME"] = self.tmp
        note = os.path.join(self.tmp, "note.json")
        with open(note, "w", encoding="utf-8") as handle:
            json.dump({"text": "Likes worked examples."}, handle)
        replies = []
        for args in (["open"], ["note", "--file", note], ["open"]):
            done = subprocess.run([sys.executable, "-B", ETTA, "--home", self.home, "--now", "2026-12-20T16:00:00Z"]
                                  + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=self.tmp, env=env,
                                  timeout=120)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            replies.append(json.loads(done.stdout.decode("utf-8")))
        for reply in replies:
            self.assertNotIn("curriculum_upgrade", reply)
            self.assertNotIn("etta.json", reply.get("dirty", []))
        self.assertEqual(read_json(self.path("state.json"))["curriculum"], NEWER)
        self.assertEqual(read_json(self.path("etta.json"))["curriculum"], NEWER)
        self.assertIn("zzz_999", read_json(self.path("state.json"))["concepts"])
        self.assertNotIn("curriculum_upgrade", [event["type"] for event in read_events(self.home)])


# --- replayed events carry their original time ----------------------------------------------

class ReplayOriginTest(FolderCase):
    ORIGINAL = "2026-12-19T18:30:00Z"

    def setUp(self):
        super().setUp()
        self.init()

    def commit(self, minute, payload):
        state = store.load(self.home)
        state["xp"]["total"] = minute
        return store.commit(self.home, state, "test", payload, now=at("2026-12-20T15:%02d:00Z" % minute))

    def test_every_event_written_inside_carries_replayed_from(self):
        payload = {"quiz_id": "q-20261219-183000-alg_001"}
        with store.replay_origin(self.ORIGINAL) as stamp:
            self.assertEqual(stamp, self.ORIGINAL)
            self.assertEqual(store.replaying(), self.ORIGINAL)
            self.commit(1, payload)
            self.commit(2, {})
            self.commit(3, None)
        self.commit(4, {"after": True})
        events = read_events(self.home)
        self.assertEqual([event["payload"].get("replayed_from") for event in events],
                         [None, self.ORIGINAL, self.ORIGINAL, self.ORIGINAL, None])
        self.assertEqual(events[1]["payload"], dict(payload, replayed_from=self.ORIGINAL))
        self.assertEqual(payload, {"quiz_id": "q-20261219-183000-alg_001"}, "the caller's payload is unchanged")
        self.assertIsNone(store.replaying())
        self.assertEqual(events[1]["at"], "2026-12-20T15:01:00Z", "the event keeps its own new time")

    def test_an_event_written_inside_takes_the_origin_it_is_given_and_names_the_original_quiz(self):
        # C007: a replayed event keeps the id of the event it repeats, wherever it is copied.
        own = read_events(self.home)[0]["origin"]
        with store.replay_origin(self.ORIGINAL, origin="dphone0001-7-20261219T183000Z",
                                 quiz_id="q-20261219-183000-alg_001"):
            self.commit(1, {"quiz_id": "q-20261220-150100-alg_001"})
            self.commit(2, {})
        with store.replay_origin(self.ORIGINAL):
            self.commit(3, {})
        self.commit(4, {})
        events = read_events(self.home)
        folder = own.split("-")[0]
        self.assertEqual([event["origin"] for event in events[1:]],
                         ["dphone0001-7-20261219T183000Z", "dphone0001-7-20261219T183000Z",
                          "%s-3-20261220T150300Z" % folder, "%s-4-20261220T150400Z" % folder],
                         "the origin given, then a new one where none is given or nothing is replayed")
        self.assertEqual(events[1]["payload"], {"quiz_id": "q-20261220-150100-alg_001",
                                                "replayed_from": self.ORIGINAL,
                                                "replayed_quiz": "q-20261219-183000-alg_001"})
        self.assertEqual([event["payload"].get("replayed_quiz") for event in events[2:]],
                         ["q-20261219-183000-alg_001", None, None])

    def test_a_time_is_written_as_event_times_are(self):
        with store.replay_origin(datetime(2026, 12, 19, 13, 30, tzinfo=timezone.utc)) as stamp:
            self.assertEqual(stamp, "2026-12-19T13:30:00Z")
        with store.replay_origin(datetime(2026, 12, 19, 13, 30)) as stamp:    # no zone: taken as UTC
            self.assertEqual(stamp, "2026-12-19T13:30:00Z")
        with store.replay_origin("  2026-12-19T13:30:00Z ") as stamp:
            self.assertEqual(stamp, "2026-12-19T13:30:00Z")

    def test_blocks_nest_and_an_error_leaves_no_origin_behind(self):
        with store.replay_origin("2026-12-18T10:00:00Z"):
            with store.replay_origin(self.ORIGINAL):
                self.commit(1, {})
            self.commit(2, {})
        with self.assertRaises(RuntimeError):
            with store.replay_origin(self.ORIGINAL):
                raise RuntimeError("the replayed command failed")
        self.assertIsNone(store.replaying())
        self.commit(3, {})
        self.assertEqual([event["payload"].get("replayed_from") for event in read_events(self.home)[1:]],
                         [self.ORIGINAL, "2026-12-18T10:00:00Z", None])

    def test_a_missing_or_unreadable_time_is_refused(self):
        for bad in (None, "", "yesterday", 1797786000, "2026-13-45T99:00:00Z"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                with store.replay_origin(bad):
                    self.fail("the block must not run")
        self.assertIsNone(store.replaying())

    def test_a_curriculum_upgrade_logged_first_is_not_marked(self):
        snapshot = read_json(self.path("state.json"))
        snapshot["curriculum"] = {"id": "astrolabe-421", "version": 3}
        snapshot["checksum"] = store.checksum(snapshot)
        with open(self.path("state.json"), "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle)
        with store.replay_origin(self.ORIGINAL):
            self.commit(1, {"text": "replayed"})
        upgrade, replayed = read_events(self.home)[-2:]
        self.assertEqual((upgrade["type"], replayed["type"]), ("curriculum_upgrade", "test"))
        self.assertNotIn("replayed_from", upgrade["payload"])
        self.assertEqual(replayed["payload"]["replayed_from"], self.ORIGINAL)

    def test_the_engine_commands_pass_it_through(self):
        state = store.load(self.home)
        with store.replay_origin(self.ORIGINAL):
            lessons.add_note(self.home, state, "Likes worked examples.", at("2026-12-20T15:10:00Z"))
        event = read_events(self.home)[-1]
        self.assertEqual(event["type"], "note")
        self.assertEqual(event["payload"], {"text": "Likes worked examples.", "replayed_from": self.ORIGINAL})
        self.assertEqual(store.load(self.home)["learner"]["notes"][0]["text"], "Likes worked examples.")

    def test_a_marked_history_rebuilds_the_same_state(self):
        with store.replay_origin(self.ORIGINAL):
            self.commit(1, {})
            self.commit(2, {})
        loaded = store.load(self.home)
        rebuilt = store.rebuild(self.home)
        for key in ("xp", "concepts", "seq", "settings", "learner"):
            self.assertEqual(rebuilt[key], loaded[key], key)


# --- the project evaluation file --------------------------------------------------------------

PID = "alg_proj_01"
RESULT = {"score": 55, "summary": "A clear model with one slip.\n\n  Check the last step.",
          "strengths": ["Every step is justified"], "improvements": ["State the domain   of the model"],
          "next_steps": ["Redo step 2"], "corrections": [{"where": None, "wrong": "x < 4", "right": "x > 4"}],
          "patterns": [{"concept_id": "alg_005", "pattern": "sign_error", "note": "flipped the inequality"}],
          "files": ["/Users/someone/Desktop/model.pdf", "C:\\work\\notes.docx"]}


@needs_gamify
class EvaluationFileTest(SmallHomeCase):
    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        for cid in ("alg_004", "alg_005"):
            self.complete(cid)
        self.save()

    def record(self, result=None, state=None, home=None):
        return projects.record(home or self.home, state or self.state, self.cur, PID,
                               copy.deepcopy(result or RESULT), NOW)

    def test_the_evaluation_is_written_beside_the_feedback(self):
        out = self.record()
        self.assertEqual(out["evaluation_path"], "projects/%s/evaluation-%s.json" % (PID, day(0)))
        self.assertEqual(out["dirty"][:2], [out["feedback_path"], out["evaluation_path"]])
        body = json.loads(self.read(*out["evaluation_path"].split("/")))
        self.assertEqual({key: body[key] for key in ("app", "kind", "format", "project", "date", "attempt", "feedback")},
                         {"app": "Etta", "kind": "project-evaluation", "format": 1, "project": PID,
                          "date": day(0), "attempt": 1, "feedback": "feedback-%s.md" % day(0)})
        result = body["result"]
        self.assertEqual(result["score"], 55)
        self.assertEqual(result["summary"], "A clear model with one slip.\nCheck the last step.")
        self.assertEqual(result["improvements"], ["State the domain of the model"])
        self.assertEqual(result["files"], ["model.pdf", "notes.docx"], "file names only, never where they were")
        self.assertEqual(result["corrections"], [{"where": "", "wrong": "x < 4", "right": "x > 4"}])
        self.assertEqual(result["patterns"], [{"concept_id": "alg_005", "pattern": "sign_error",
                                               "note": "flipped the inequality"}])
        self.assertNotIn("Users", self.read(*out["evaluation_path"].split("/")))

    def test_the_event_names_the_evaluation_file(self):
        out = self.record()
        event = self.events()[-1]
        self.assertEqual(event["type"], "project_record")
        self.assertEqual(event["payload"]["evaluation"], os.path.basename(out["evaluation_path"]))

    def test_a_second_review_the_same_day_gets_its_own_evaluation_file(self):
        first = self.record()
        second = self.record(dict(RESULT, score=82))
        self.assertEqual(second["evaluation_path"], "projects/%s/evaluation-%s-2.json" % (PID, day(0)))
        self.assertEqual(second["feedback_path"], "projects/%s/feedback-%s-2.md" % (PID, day(0)))
        self.assertEqual(json.loads(self.read(*first["evaluation_path"].split("/")))["result"]["score"], 55)
        self.assertEqual(json.loads(self.read(*second["evaluation_path"].split("/")))["result"]["score"], 82)

    def test_a_refused_result_writes_no_evaluation_file(self):
        with self.assertRaises(EttaError):
            self.record(dict(RESULT, score=500))
        self.assertFalse(os.path.exists(self.path("projects", PID)))

    def test_recording_the_kept_result_again_gives_the_same_record(self):
        """What a replay does: the same result recorded on another copy of the record."""
        other_home = os.path.join(self.tmp, "Other")
        shutil.copytree(self.home, other_home)
        other_state = store.load(other_home)
        out = self.record()
        kept = projects.read_evaluation(self.home, PID, os.path.basename(out["evaluation_path"]))
        again = self.record(kept, state=other_state, home=other_home)
        for rel in (out["feedback_path"], out["evaluation_path"]):
            with open(os.path.join(other_home, *rel.split("/")), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), self.read(*rel.split("/")), rel)
        self.assertEqual((again["score"], again["passed"], again["patterns_recorded"]),
                         (out["score"], out["passed"], out["patterns_recorded"]))
        self.assertEqual(other_state["projects"], self.state["projects"])
        self.assertEqual(other_state["concepts"], self.state["concepts"])

    def test_read_evaluation_finds_it_in_a_copy_of_the_projects_folder(self):
        out = self.record()
        aside = os.path.join(self.tmp, "aside")
        shutil.copytree(self.path("projects"), os.path.join(aside, "projects"))
        name = os.path.basename(out["evaluation_path"])
        self.assertEqual(projects.read_evaluation(aside, PID, name)["score"], 55)

    def test_read_evaluation_gives_none_for_anything_it_cannot_use(self):
        out = self.record()
        name = os.path.basename(out["evaluation_path"])
        good = json.loads(self.read(*out["evaluation_path"].split("/")))
        folder = self.path("projects", PID)

        def write(file_name, content):
            with open(os.path.join(folder, file_name), "w", encoding="utf-8") as handle:
                handle.write(content if isinstance(content, str) else json.dumps(content))
            return file_name

        cases = {
            "missing": "evaluation-2026-01-01.json",
            "damaged": write("damaged.json", '{"app": "Etta", "kind"'),
            "a list": write("list.json", [good]),
            "another app": write("other-app.json", dict(good, app="Other")),
            "another kind": write("other-kind.json", dict(good, kind="quiz-record")),
            "a newer format": write("newer.json", dict(good, format=2)),
            "no format": write("no-format.json", {k: v for k, v in good.items() if k != "format"}),
            "another project": write("other-project.json", dict(good, project="trig_proj_01")),
            "no result": write("no-result.json", dict(good, result="82")),
        }
        for what, file_name in cases.items():
            self.assertIsNone(projects.read_evaluation(self.home, PID, file_name), what)
        for bad_name in (None, "", "../%s/%s" % (PID, name), "x/" + name, ".hidden.json", "..",
                         "feedback-%s.md" % day(0)):
            self.assertIsNone(projects.read_evaluation(self.home, PID, bad_name), repr(bad_name))
        for bad_pid in (None, "", "..", "../projects/" + PID, ".etta-sync"):
            self.assertIsNone(projects.read_evaluation(self.home, bad_pid, name), repr(bad_pid))
        self.assertEqual(projects.read_evaluation(self.home, PID, name), good["result"])

    def test_a_replayed_project_record_carries_its_original_time(self):
        with store.replay_origin("2026-12-19T18:30:00Z"):
            self.record()
        event = self.events()[-1]
        self.assertEqual((event["type"], event["payload"]["replayed_from"]),
                         ("project_record", "2026-12-19T18:30:00Z"))


if __name__ == "__main__":
    unittest.main()
