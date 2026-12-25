"""Fixes from the outside audit of the learner's folder (its findings S3, S4, S5 and D1).

S3  Two commands that overlap could both write the same seq, and one acknowledged change was
    lost. A save now holds a lock file; a command that would be refused writes nothing first,
    the quiz in progress included; and no two writes share a temporary file.
S4  A record rebuilt from a history with a hole in it said nothing about the hole in `status`.
S5  `init` and `load` disagreed about which folders hold a record: `init` could start a blank
    record beside a surviving backup, and a record whole in its history could not be opened.
D1  A quiz opened before midnight and recorded after it was missing from the day's summary.

Each test fails on the code as it stood before the fix, unless its docstring says it guards
the fix itself (the lock must never lock a learner out, and must never be carried).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timezone
from unittest import mock

import _paths
from test_cli import CliCase, ETTA, FIRST
from test_quizflow_support import QuizCase, START as QUIZ_START, answers_for, judgments_for, standard_quiz

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import partkeys, quizflow, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

START = "2026-12-20T15:00:00Z"
SETTINGS = {"utc_offset_minutes": 0, "daily_goal_minutes": 30}
LEARNER = {"name": "Ada", "goal": "physics", "target": "astrophysics"}


def at(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def tree(home):
    """Every file under a folder with its bytes: {relative path: content}."""
    out = {}
    for folder, _dirs, names in os.walk(home):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                out[os.path.relpath(path, home).replace(os.sep, "/")] = handle.read()
    return out


def temporary_files(home):
    return sorted(path for path in tree(home) if path.endswith(".tmp"))


def write_lock(home, age_seconds=0.0):
    """A lock file as another command's save would leave it, `age_seconds` old (negative: dated ahead)."""
    path = os.path.join(home, store.LOCK_FILE)
    with open(path, "wb") as handle:
        handle.write(b"4242 another-command\n")
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def keep_only(home, *kept):
    """Delete everything in the folder except the named files and folders."""
    for name in os.listdir(home):
        if name in kept:
            continue
        path = os.path.join(home, name)
        if os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


class HomeCase(unittest.TestCase):
    """A learner's folder with one saved change, driven through the store in this process."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-audit-store-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = START
        self.addCleanup(self._restore_now, previous)
        store.init_home(self.home, SETTINGS, LEARNER)
        state = store.load(self.home)
        state["onboarding"] = {"complete": True, "placement": None}
        store.commit(self.home, state, "test_setup", {}, now=at("2026-12-20T15:01:00Z"))

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def change(self, name, when="2026-12-20T15:05:00Z"):
        """One load-change-commit cycle, as one command would do it."""
        state = store.load(self.home)
        state["learner"]["name"] = name
        return store.commit(self.home, state, "test", {}, now=at(when))

    def assert_code(self, code, call, *args, **kwargs):
        with self.assertRaises(EttaError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertTrue(caught.exception.fix, "every error says what to do next")
        return caught.exception


# --- S3: one save at a time ----------------------------------------------------------------

class OneSaveAtATime(HomeCase):

    def test_a_second_command_cannot_save_between_the_check_and_the_write(self):
        # The audit's interleaving: the second writer runs after the first has checked that
        # nobody else saved and before the first has appended its history line.
        first, second = store.load(self.home), store.load(self.home)
        first["learner"]["name"] = "Writer A"
        second["learner"]["goal"] = "Writer B"
        append = store._append_line
        seen = {}

        def interleaved(*args):
            seen["before"] = tree(self.home)
            with mock.patch.object(store, "_append_line", append):
                try:
                    store.commit(self.home, second, "test", {}, now=at("2026-12-20T15:05:00Z"))
                    seen["second"] = "saved"
                except EttaError as exc:
                    seen["second"], seen["fix"] = exc.code, exc.fix
            seen["after"] = tree(self.home)
            append(*args)

        with mock.patch.object(store, "_append_line", interleaved), \
                mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.2):
            saved = store.commit(self.home, first, "test", {}, now=at("2026-12-20T15:05:00Z"))
        self.assertEqual(seen["second"], "E_BUSY")
        self.assertIn("one Etta command at a time", seen["fix"])
        self.assertEqual(seen["before"], seen["after"], "the refused command changed no file")
        self.assertEqual(saved["seq"], 2)
        self.assertEqual(store.repeated_seqs(self.home), [])
        learner = store.load(self.home)["learner"]
        self.assertEqual((learner["name"], learner["goal"]), ("Writer A", "physics"))
        self.assertFalse(os.path.exists(self.path(store.LOCK_FILE)), "the lock goes when the save ends")

    def test_the_lock_is_held_for_the_whole_save_and_gone_after_it(self):
        held = []
        real_write = store._write_file

        def watched(path, data):
            held.append(os.path.exists(self.path(store.LOCK_FILE)))
            real_write(path, data)

        with mock.patch.object(store, "_write_file", side_effect=watched):
            self.change("Bea")
        self.assertTrue(held and all(held), "state.json is written with the lock held")
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_the_lock_is_gone_after_a_save_that_fails_or_is_refused(self):
        """Guards the fix: a lock left behind would make the next commands wait and be refused."""
        state = store.load(self.home)
        with mock.patch.object(store, "_write_file", side_effect=OSError("disk went away")):
            self.assert_code("E_WRITE_FAILED", store.commit, self.home, state, "test", {},
                             now=at("2026-12-20T15:05:00Z"))
        self.assertNotIn(store.LOCK_FILE, tree(self.home))
        stale = store.load(self.home)
        self.change("Bea")
        self.assert_code("E_BUSY", store.commit, self.home, stale, "test", {}, now=at("2026-12-20T15:06:00Z"))
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_a_lock_left_by_a_command_that_died_never_locks_the_learner_out(self):
        """Guards the fix: an abandoned lock, older than a minute or dated ahead, is cleared."""
        for age in (store.LOCK_ABANDONED_SECONDS + 30, -3600):
            write_lock(self.home, age)
            with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0):      # no waiting for a dead command
                saved = self.change("Saved past a lock aged %d" % age)
            self.assertEqual(store.load(self.home)["seq"], saved["seq"])
            self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_another_commands_fresh_lock_is_waited_for_then_refused_and_left_alone(self):
        lock = write_lock(self.home)
        before = tree(self.home)
        state = store.load(self.home)
        state["learner"]["name"] = "Bea"
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.2):
            error = self.assert_code("E_BUSY", store.commit, self.home, state, "test", {},
                                     now=at("2026-12-20T15:05:00Z"))
        self.assertIn("saving", error.message)
        self.assertIn("nothing was saved", error.message)
        self.assertIn("wait a minute", error.fix, "it says how a lock nobody holds goes away")
        self.assertEqual(tree(self.home), before, "nothing written, and the other command's lock is not removed")
        os.remove(lock)
        self.assertEqual(self.change("Bea")["seq"], 2)

    def test_a_save_that_outlived_its_lock_does_not_remove_the_next_commands_lock(self):
        """Guards the fix: only the lock this save made is removed when it ends."""
        real_append = store._append_line

        def replaced(*args):
            os.remove(self.path(store.LOCK_FILE))       # taken for abandoned by another command ...
            write_lock(self.home)                       # ... which now holds its own
            real_append(*args)

        with mock.patch.object(store, "_append_line", side_effect=replaced):
            self.change("Bea")
        with open(self.path(store.LOCK_FILE), "rb") as handle:
            self.assertEqual(handle.read(), b"4242 another-command\n")

    def test_a_folder_that_refuses_the_lock_file_is_saved_to_without_one(self):
        """Guards the fix: where exclusive create is refused, saving works as it did before."""
        real_open = os.open

        def refuse_lock(path, flags, *args, **kwargs):
            if os.path.basename(path) == store.LOCK_FILE:
                raise PermissionError("this folder allows no such file")
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(store.os, "open", side_effect=refuse_lock):
            saved = self.change("Bea")
        self.assertEqual(store.load(self.home)["learner"]["name"], "Bea")
        self.assertEqual(saved["seq"], 2)

    def windows_text_mode(self):
        """os.open, os.write and os.close as Windows has them: a file opened without O_BINARY turns
        every "\\n" written to it into "\\r\\n"."""
        binary, text = 0x8000, set()
        real_open, real_write, real_close = os.open, os.write, os.close

        def opened(path, flags, *args, **kwargs):
            handle = real_open(path, flags & ~binary, *args, **kwargs)
            if not flags & binary:
                text.add(handle)
            return handle

        def written(handle, data):
            real_write(handle, data.replace(b"\n", b"\r\n") if handle in text else data)
            return len(data)

        def closed(handle):
            text.discard(handle)
            real_close(handle)

        return mock.patch.multiple(store.os, create=True, O_BINARY=binary, open=opened, write=written, close=closed)

    @unittest.skipIf(os.name == "nt", "there every test that saves meets it")
    def test_the_lock_is_known_as_its_own_where_text_files_get_windows_line_ends(self):
        with self.windows_text_mode(), mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            with store.writer(self.home):
                self.change("Bea")          # a save inside a command that holds the lock
            self.assertNotIn(store.LOCK_FILE, tree(self.home))
            saved = self.change("Cam")
        self.assertEqual(saved["seq"], 3)
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def refusing(self, lock, goes_after=None):
        """A stand-in for os.open that answers "permission denied" to every try at the lock
        file, as Windows does while a lock just removed is still going away, and writes down
        whether the lock was there at each try. With `goes_after`, the other command's lock
        is gone at that try and the lock can be made."""
        real_open, tries = os.open, []

        def stand_in(path, flags, *args, **kwargs):
            if os.path.basename(path) != store.LOCK_FILE:
                return real_open(path, flags, *args, **kwargs)
            tries.append(os.path.lexists(lock))
            if goes_after is not None and len(tries) > goes_after:
                if os.path.lexists(lock):
                    os.remove(lock)
                return real_open(path, flags, *args, **kwargs)
            raise PermissionError(13, "Permission denied")

        return stand_in, tries

    def test_permission_refused_while_the_lock_is_there_is_waited_out_and_then_saved(self):
        """C146: "permission denied" with the lock file still there is another command's lock,
        not a folder that allows no lock. The save waits, and once the lock is gone it saves
        under a lock of its own."""
        lock = write_lock(self.home)
        stand_in, tries = self.refusing(lock, goes_after=3)
        held, real_write = [], store._write_file

        def watched(path, data):
            with open(lock, "rb") as handle:
                held.append(handle.read())
            real_write(path, data)

        with mock.patch.object(store.os, "open", side_effect=stand_in), \
                mock.patch.object(store, "_write_file", side_effect=watched):
            saved = self.change("Bea")
        self.assertEqual(tries, [True, True, True, True], "it looked again while the lock was there")
        self.assertEqual(saved["seq"], 2)
        self.assertEqual(store.load(self.home)["learner"]["name"], "Bea")
        self.assertTrue(held, "the state was written")
        for text in held:
            self.assertRegex(text.decode("ascii"), r"^%d [0-9a-f]{16}\n$" % os.getpid(),
                             "the save held a lock of its own, not none and not the other command's")
        self.assertNotIn(store.LOCK_FILE, tree(self.home))
        self.assertEqual(store.repeated_seqs(self.home), [])

    def test_permission_refused_for_as_long_as_the_lock_stays_is_busy_and_writes_nothing(self):
        """C146: the save does not go ahead without a lock while another command's lock is
        there. It waits the two seconds every held lock is given and is refused."""
        lock = write_lock(self.home)
        before = tree(self.home)
        stand_in, tries = self.refusing(lock)
        state = store.load(self.home)
        state["learner"]["name"] = "Bea"
        self.assertEqual(store.LOCK_WAIT_SECONDS, 2.0)
        started = time.monotonic()
        with mock.patch.object(store.os, "open", side_effect=stand_in):
            error = self.assert_code("E_BUSY", store.commit, self.home, state, "test", {},
                                     now=at("2026-12-20T15:05:00Z"))
        waited = time.monotonic() - started
        self.assertGreaterEqual(waited, store.LOCK_WAIT_SECONDS)
        self.assertLess(waited, store.LOCK_WAIT_SECONDS + 10, "it gives up; it does not wait for good")
        self.assertGreater(len(tries), 5, "it went on trying for the whole wait")
        self.assertTrue(all(tries), "the lock was there at every try")
        self.assertIn("nothing was saved", error.message)
        self.assertEqual(tree(self.home), before, "nothing written, and the other command's lock is not removed")
        with open(lock, "rb") as handle:
            self.assertEqual(handle.read(), b"4242 another-command\n")
        os.remove(lock)
        self.assertEqual(self.change("Bea")["seq"], 2)

    def test_permission_refused_behind_an_abandoned_lock_does_not_lock_the_learner_out(self):
        """C146: a lock a dead command left is cleared as before; if the folder then refuses
        the lock file with nothing there, it is a folder that allows none, and the save goes
        ahead without one."""
        lock = write_lock(self.home, store.LOCK_ABANDONED_SECONDS + 30)
        stand_in, tries = self.refusing(lock)
        with mock.patch.object(store.os, "open", side_effect=stand_in), \
                mock.patch.object(store, "LOCK_WAIT_SECONDS", 0):
            saved = self.change("Bea")
        self.assertEqual(tries, [True, False])
        self.assertEqual(saved["seq"], 2)
        self.assertEqual(store.load(self.home)["learner"]["name"], "Bea")
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_an_abandoned_lock_that_cannot_be_removed_does_not_stop_saving(self):
        """Guards the fix: saving without a lock beats never saving."""
        lock = write_lock(self.home, store.LOCK_ABANDONED_SECONDS + 30)
        real_remove = store._remove

        def keep_lock(path):
            if path != lock:
                real_remove(path)

        with mock.patch.object(store, "_remove", side_effect=keep_lock):
            self.change("Bea")
        self.assertEqual(store.load(self.home)["learner"]["name"], "Bea")

    def test_the_lock_and_temporary_files_are_never_carried_or_exported(self):
        """Guards the fix: the export and the shared record both choose files with partkeys."""
        temporary = store._temporary_path(self.path("pending", "quiz.json"))
        self.assertTrue(temporary.startswith(self.path("pending", "quiz.json.")) and temporary.endswith(".tmp"))
        for rel in (store.LOCK_FILE, "state.json" + temporary[len(self.path("pending", "quiz.json")):],
                    os.path.relpath(temporary, self.home).replace(os.sep, "/")):
            self.assertIsNone(partkeys.part_key(rel), rel)
        write_lock(self.home)
        os.makedirs(self.path("pending"))
        with open(temporary, "wb") as handle:
            handle.write(b"half a write")
        walk = partkeys.carried_files(self.home)
        carried = [item["path"] for items in walk["parts"].values() for item in items]
        carried += [item["path"] for item in walk["left_out"]]
        self.assertIn("state.json", carried)
        self.assertFalse([path for path in carried if path.endswith(".tmp") or store.LOCK_FILE in path])

    def test_no_two_writes_share_a_temporary_file(self):
        target = self.path("pending", "quiz.json")
        with mock.patch.object(store.os, "replace", wraps=os.replace) as replace:
            store.write_pending(self.home, {"quiz_id": None, "n": 1})
            store.write_pending(self.home, {"quiz_id": None, "n": 2})
        sources = [call.args[0] for call in replace.call_args_list if call.args[1] == target]
        self.assertEqual(len(sources), 2)
        self.assertNotEqual(sources[0], sources[1])
        for source in sources:
            self.assertEqual(os.path.dirname(source), os.path.dirname(target))
            self.assertTrue(source.endswith(".tmp"))
        self.assertEqual(temporary_files(self.home), [])

    def test_a_write_that_fails_takes_its_temporary_file_with_it(self):
        store.write_pending(self.home, {"quiz_id": None, "n": 1})
        before = tree(self.home)
        with mock.patch.object(store, "_flush", side_effect=OSError("disk full")):
            self.assert_code("E_WRITE_FAILED", store.write_pending, self.home, {"quiz_id": None, "n": 2})
        self.assertEqual(tree(self.home), before, "the earlier file stands and nothing is left beside it")

    def test_a_curriculum_upgrade_is_not_logged_by_a_command_that_is_behind(self):
        stale = store.load(self.home)
        stale["_curriculum_changed"] = {"from": {"id": "etta-core", "version": 1}, "to": stale["curriculum"]}
        self.change("Bea")
        before = tree(self.home)
        self.assert_code("E_BUSY", store.commit, self.home, stale, "test", {}, now=at("2026-12-20T15:06:00Z"))
        self.assertEqual(tree(self.home), before)
        self.assertEqual(store.repeated_seqs(self.home), [])


class OneLockForAWholeCommand(HomeCase):
    """C067: a command that writes holds the folder's lock from before it reads the record to
    its last write (store.writer), and its own saves and early checks go through that lock."""

    def lock_time(self):
        return os.path.getmtime(self.path(store.LOCK_FILE))

    def test_the_lock_is_held_from_before_the_load_to_after_the_last_save(self):
        with store.writer(self.home):
            self.assertIn(store.LOCK_FILE, tree(self.home), "held before the record is read")
            first = self.change("Bea", "2026-12-20T15:05:00Z")
            self.assertIn(store.LOCK_FILE, tree(self.home), "a save inside the command leaves the lock held")
            second = self.change("Cy", "2026-12-20T15:05:10Z")
            self.assertIn(store.LOCK_FILE, tree(self.home))
        self.assertEqual([first["seq"], second["seq"]], [2, 3])
        self.assertNotIn(store.LOCK_FILE, tree(self.home), "the lock goes when the command ends")
        self.assertEqual(store.load(self.home)["learner"]["name"], "Cy")

    def test_a_commands_own_saves_and_early_checks_do_not_wait_for_its_lock(self):
        started = time.monotonic()
        with store.writer(self.home):
            state = store.load(self.home)
            store.refuse_if_stale(self.home, state)
            state["learner"]["name"] = "Bea"
            store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:05:00Z"))
            store.refuse_if_stale(self.home, state)
            with store.writer(self.home):               # a function that takes the lock, called by one that holds it
                self.change("Cy", "2026-12-20T15:05:10Z")
            self.assertIn(store.LOCK_FILE, tree(self.home), "the inner block did not release the outer one's lock")
        self.assertLess(time.monotonic() - started, store.LOCK_WAIT_SECONDS / 2)

    def test_a_command_that_finds_the_lock_held_is_refused_before_it_reads_or_writes(self):
        lock = write_lock(self.home)
        before = tree(self.home)
        reached = []
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.2):
            with self.assertRaises(EttaError) as caught:
                with store.writer(self.home):
                    reached.append("the command's own work")
        self.assertEqual(caught.exception.code, "E_BUSY")
        self.assertIn("nothing was saved", caught.exception.message)
        self.assertEqual(reached, [])
        self.assertEqual(tree(self.home), before, "nothing written, and the other command's lock is not removed")
        os.remove(lock)

    def test_the_lock_is_gone_after_a_command_that_fails(self):
        """Guards the fix: a lock left behind would make the next commands wait and be refused."""
        with self.assertRaises(RuntimeError):
            with store.writer(self.home):
                raise RuntimeError("a bug in the command")
        self.assertNotIn(store.LOCK_FILE, tree(self.home))
        self.assertEqual(self.change("Bea")["seq"], 2)

    def test_each_save_brings_the_locks_time_up_to_date(self):
        """A long replay saves many times: its lock must not come to look abandoned meanwhile."""
        with store.writer(self.home):
            old = time.time() - (store.LOCK_ABANDONED_SECONDS - 10)
            os.utime(self.path(store.LOCK_FILE), (old, old))
            self.change("Bea")
            self.assertLess(abs(time.time() - self.lock_time()), 5)

    def test_a_save_made_outside_a_command_is_still_one_save_at_a_time(self):
        """Guards the fix: only the command that holds the lock goes through it. Another
        command's lock, though this process holds one elsewhere, is waited for and refused."""
        other = os.path.join(self.tmp, "Other")
        store.init_home(other, SETTINGS, LEARNER)
        with store.writer(other):
            write_lock(self.home)
            state = store.load(self.home)
            with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
                self.assert_code("E_BUSY", store.commit, self.home, state, "test", {},
                                 now=at("2026-12-20T15:05:00Z"))
                self.assert_code("E_BUSY", store.refuse_if_stale, self.home, state)

    def test_a_command_whose_lock_was_taken_for_abandoned_saves_as_any_save_does(self):
        """Guards the fix: a command that ran for over a minute without a save may find its lock
        replaced by another command's. Its next save then waits and is refused like any other,
        and the other command's lock is left alone when it ends."""
        with store.writer(self.home):
            state = store.load(self.home)
            os.remove(self.path(store.LOCK_FILE))
            lock = write_lock(self.home)
            with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
                self.assert_code("E_BUSY", store.commit, self.home, state, "test", {},
                                 now=at("2026-12-20T15:05:00Z"))
            os.remove(lock)
            # With no lock in the folder, the save takes one of its own, for that save.
            state = store.load(self.home)
            state["learner"]["name"] = "Bea"
            store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:06:00Z"))
            self.assertNotIn(store.LOCK_FILE, tree(self.home))
            other = write_lock(self.home)
        with open(other, "rb") as handle:
            self.assertEqual(handle.read(), b"4242 another-command\n", "only the command's own lock is removed")

    def test_a_folder_that_refuses_the_lock_file_is_written_to_without_one(self):
        """Guards the fix: where exclusive create is refused, a command runs as it did before."""
        real_open = os.open

        def refuse_lock(path, flags, *args, **kwargs):
            if os.path.basename(path) == store.LOCK_FILE:
                raise PermissionError("this folder allows no such file")
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(store.os, "open", side_effect=refuse_lock):
            with store.writer(self.home):
                saved = self.change("Bea")
        self.assertEqual((saved["seq"], store.load(self.home)["learner"]["name"]), (2, "Bea"))

    def test_no_folder_is_made_and_no_lock_taken_where_there_is_no_folder(self):
        missing = os.path.join(self.tmp, "Nowhere")
        with store.writer(missing):
            self.assertFalse(os.path.exists(missing))
        with store.writer(None):
            pass
        self.assertFalse(os.path.exists(missing))


class OneSaveAtATimeOnTheCommandLine(CliCase):

    def test_a_command_that_finds_the_lock_held_is_refused_and_changes_nothing(self):
        self.init()
        lock = write_lock(self.home)
        before = tree(self.home)
        refused = self.fails("E_BUSY", "set", "days_per_week", "4")
        self.assertIn("status", refused["fix"])
        self.assertEqual(tree(self.home), before)
        os.remove(lock)
        self.etta("set", "days_per_week", "4")
        self.assertEqual(self.state()["settings"]["days_per_week"], 4)

    def test_a_lock_left_by_a_command_that_died_is_cleared_by_the_next_command(self):
        """Guards the fix: the learner is never locked out."""
        self.init()
        write_lock(self.home, store.LOCK_ABANDONED_SECONDS + 30)
        self.etta("set", "days_per_week", "4")
        self.assertEqual(self.state()["settings"]["days_per_week"], 4)
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_commands_started_at_the_same_moment_never_lose_an_acknowledged_change(self):
        """Real processes. Before the fix about one pair in a hundred wrote one seq twice, or
        failed with E_WRITE_FAILED, so this guards the fix more than it proves the fault."""
        self.init()
        for trial in range(10):
            wanted = {"new_concepts_per_session": 1 + trial % 3, "days_per_week": 1 + trial % 7}
            running = [(key, subprocess.Popen(
                [sys.executable, "-B", ETTA, "--home", self.home, "--now", "2026-12-21T15:%02d:00Z" % trial,
                 "set", key, str(value)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=self.scratch, env=self.env)) for key, value in sorted(wanted.items())]
            replies = {key: json.loads(process.communicate(timeout=120)[0].decode("utf-8"))
                       for key, process in running}
            settings = self.state()["settings"]
            for key, reply in replies.items():
                self.assertIn(reply.get("code"), (None, "E_BUSY"), reply)
                if reply["ok"]:
                    self.assertEqual(settings[key], wanted[key], "an acknowledged change is in the record")
            self.assertTrue(any(reply["ok"] for reply in replies.values()), replies)
        self.assertEqual(store.repeated_seqs(self.home), [])
        self.assertIs(self.etta("doctor")["healthy"], True)
        leftovers = [path for path in tree(self.home) if path.endswith(".tmp") or path == store.LOCK_FILE]
        self.assertEqual(leftovers, [])


# Every command, as the parser names it, with whether it holds the folder's lock for its whole
# length (C067). A new command has to be listed here: one that writes in the learner's folder
# goes in etta.WRITERS too.
WRITES, READS = "holds the lock for the whole command", "takes no lock"
# `open` and `init` write, but not under a lock held for the command: `open` finds its folder
# and saves at most a curriculum upgrade under the lock of that save; `init` makes its folder.
OWN_WAY = "writes, in its own way"
LOCKING = {
    "open": OWN_WAY, "init": OWN_WAY,
    "status": READS, "session": READS, "brief": READS, "concept": READS, "outline": READS, "search": READS,
    "lesson start": WRITES, "lesson done": WRITES, "lesson notes": WRITES, "note": WRITES, "next": WRITES,
    "mistakes": READS,
    "placement probes": READS, "placement skip": WRITES,
    "quiz plan": WRITES,                # it keeps the plan in pending/quiz.json
    "quiz new": WRITES, "quiz status": READS, "quiz save": WRITES, "quiz submit": WRITES, "quiz record": WRITES,
    "quiz discard": WRITES, "quiz review": READS, "quiz amend": WRITES,
    "chart": WRITES, "progress": READS, "badges": READS, "dashboard": WRITES, "forecast": READS,
    "project list": READS, "project brief": WRITES, "project record": WRITES,
    "set": WRITES, "export": WRITES, "import": WRITES, "rebuild": WRITES,
    "doctor": READS, "selfcheck": READS, "curriculum validate": READS,
    # C067, end review: `sync status` was listed as reading, but it writes link.json (which files
    # kept on this device only it has reported), so it holds the lock like the other sync commands.
    "sync next": WRITES, "sync status": WRITES, "sync page": WRITES, "sync link": WRITES, "sync unlink": WRITES,
    "sync sitting-file": WRITES, "sync adopt": WRITES, "sync verify": WRITES,
}


def commands_of(parser, words=()):
    """Every command the parser takes, as ("quiz new", its handler)."""
    import argparse
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found = []
            for name, sub in action.choices.items():
                found.extend(commands_of(sub, words + (name,)))
            return found
    return [(" ".join(words), parser.get_default("handler"))]


class AWritingCommandHoldsTheLock(CliCase):
    """C067: `run` takes the folder's lock before a command that writes reads the record, and
    holds it to the command's end. These commands run in this process, so that the test can
    look at the folder while one is running."""

    def setUp(self):
        super().setUp()
        previous = os.environ.get("ETTA_NOW")
        self.addCleanup(HomeCase._restore_now, previous)

    def run_here(self, *args, now="2026-12-21T15:30:00Z", home=None):
        code, out = etta.run(["--home", home or self.home, "--now", now] + [str(arg) for arg in args])
        return code, out

    def lock_at_each_load(self, *args, **kwargs):
        """Run a command here. Returns (exit code, reply, [whether the lock was held at each load])."""
        held, real_load = [], store.load

        def load(home, *more, **named):
            held.append(os.path.exists(os.path.join(home, store.LOCK_FILE)))
            return real_load(home, *more, **named)
        with mock.patch.object(store, "load", side_effect=load):
            code, out = self.run_here(*args, **kwargs)
        return code, out, held

    def test_every_command_is_listed_as_writing_or_reading(self):
        commands = commands_of(etta.build_parser())
        self.assertGreater(len(commands), 40)
        for name, handler in commands:
            with self.subTest(command=name):
                self.assertIn(name, LOCKING, "`%s` is a new command: list it in LOCKING here, and in etta.WRITERS "
                                             "if it writes in the learner's folder" % name)
                self.assertEqual(handler in etta.WRITERS, LOCKING[name] == WRITES, name)
        self.assertEqual(sorted(set(LOCKING) - set(name for name, _ in commands)), [], "commands that are gone")
        self.assertEqual(len(set(etta.WRITERS)), len(etta.WRITERS))

    def test_the_record_is_read_with_the_lock_held_and_the_lock_goes_with_the_command(self):
        self.placed()
        for args in (("set", "days_per_week", "4"), ("lesson", "start", FIRST),
                     ("note", "--file", self.write("note.json", {"text": "Likes diagrams."})),
                     ("dashboard",), ("export",), ("rebuild",)):
            with self.subTest(command=args[0]):
                code, out, held = self.lock_at_each_load(*args)
                self.assertEqual(code, 0, out)
                self.assertTrue(held and all(held), "the record was read before the lock was taken")
                self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_a_command_that_is_refused_for_its_own_reasons_leaves_no_lock(self):
        self.placed()
        code, out, held = self.lock_at_each_load("lesson", "done", "no_such_concept")
        self.assertEqual((code, out["ok"]), (2, False), out)
        self.assertNotIn(store.LOCK_FILE, tree(self.home))
        code, out = self.run_here("quiz", "record")
        self.assertEqual(out.get("code"), "E_NO_PENDING_QUIZ", out)
        self.assertNotIn(store.LOCK_FILE, tree(self.home))

    def test_commands_that_only_read_take_no_lock_and_run_while_another_command_holds_it(self):
        self.placed()
        lock = write_lock(self.home)
        before = tree(self.home)
        started = time.monotonic()
        for args in (("status",), ("session",), ("brief", FIRST, "--for", "lesson"), ("progress",), ("badges",),
                     ("forecast",), ("mistakes",), ("quiz", "status"), ("project", "list"),
                     ("outline", "algebra"), ("doctor",), ("open",)):
            with self.subTest(command=args[0]):
                code, out, held = self.lock_at_each_load(*args)
                self.assertEqual(code, 0, out)
                with open(lock, "rb") as handle:
                    self.assertEqual(handle.read(), b"4242 another-command\n")
        self.assertLess(time.monotonic() - started, store.LOCK_WAIT_SECONDS, "no reading command waited for the lock")
        self.assertEqual(tree(self.home), before)

    def test_a_writing_command_that_finds_the_lock_held_has_not_read_the_record(self):
        self.placed()
        write_lock(self.home)
        before = tree(self.home)
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1):
            for args in (("set", "days_per_week", "4"), ("lesson", "start", FIRST), ("quiz", "plan", "--kind", "mixed"),
                         ("dashboard",), ("export",), ("rebuild",), ("next", FIRST)):
                with self.subTest(command=args[0]):
                    code, out, held = self.lock_at_each_load(*args)
                    self.assertEqual((code, out.get("code")), (2, "E_BUSY"), out)
                    self.assertIn("nothing was saved", out["message"])
                    self.assertEqual(held, [], "refused before the record was read")
        self.assertEqual(tree(self.home), before)

    def test_no_lock_is_made_in_a_folder_that_holds_no_record(self):
        """Guards the fix: a command sent to the wrong folder leaves that folder as it was."""
        made, real_take = [], store._take_lock

        def take(home):
            made.append(home)
            return real_take(home)
        missing = os.path.join(self.tmp, "Nowhere")
        with mock.patch.object(store, "_take_lock", side_effect=take):
            code, out = self.run_here("set", "days_per_week", "4", home=missing)
        self.assertEqual((code, out.get("code")), (2, "E_NO_HOME"), out)
        self.assertEqual(made, [])
        self.assertFalse(os.path.exists(missing))

    def test_a_sync_command_makes_no_lock_in_a_folder_that_is_not_linked(self):
        """Guards the fix: a folder that is not linked is never touched by the sync commands."""
        self.placed()
        made, real_take = [], store._take_lock

        def take(home):
            made.append(home)
            return real_take(home)
        with mock.patch.object(store, "_take_lock", side_effect=take):
            for args in (("sync", "next"), ("sync", "sitting-file"), ("sync", "verify"), ("sync", "unlink"),
                         ("sync", "link", "--slug", "S", "--record", "abcdefghij"),):
                self.run_here(*args, home=self.root)        # the folder that holds the Etta folder
            self.assertEqual(made, [])
            for args in (("sync", "next"), ("sync", "sitting-file"), ("sync", "verify"), ("sync", "unlink")):
                code, out = self.run_here(*args)
                self.assertIn(out.get("code"), (None, "E_SYNC_NOT_LINKED"), out)
            self.assertEqual(made, [])

    def test_the_commands_own_lock_does_not_make_an_empty_folder_look_used(self):
        """Guards the fix: a folder that holds only .etta-sync/ may take a whole copy of the shared
        record. The lock the command itself holds there is not a file of the learner's."""
        for args in (("sync", "next", "--start", "--slug", "abc"),
                     ("sync", "link", "--slug", "abc", "--record", "abcdefghij")):
            with self.subTest(command=" ".join(args[:2])):
                folder = os.path.join(self.tmp, "Copy-%s" % args[1])
                os.makedirs(os.path.join(folder, store.SYNC_DIR))
                held, real_listdir = [], os.listdir

                def listdir(path="."):
                    names = real_listdir(path)
                    if path == folder:
                        held.append(store.LOCK_FILE in names)
                    return names
                with mock.patch.object(os, "listdir", side_effect=listdir):
                    code, out = self.run_here(*args, home=folder)
                self.assertEqual((code, out.get("step")), (0, "read"), out)
                self.assertTrue(held and all(held), "the command held the folder's lock while it looked")
                self.assertNotIn(store.LOCK_FILE, tree(folder))


class AStaleQuizCommandTouchesNothing(QuizCase):
    """A quiz command whose save is refused (E_BUSY) has not written the quiz in progress."""

    def another_command_saves(self):
        state = store.load(self.home)
        state["learner"]["name"] = "Changed meanwhile"
        store.commit(self.home, state, "test", {}, QUIZ_START)

    def test_quiz_save(self):
        self.new()
        quizflow.save(self.home, self.state, {"q1": "a"}, QUIZ_START)
        stale = store.load(self.home)
        self.another_command_saves()
        before = tree(self.home)
        error = self.assertRaisesCode("E_BUSY", quizflow.save, self.home, stale, {"q1": "b"}, QUIZ_START)
        self.assertIn("nothing was saved", error.message)
        self.assertEqual(tree(self.home), before)
        self.assertEqual(store.read_pending(self.home)["saved_answers"], {"q1": "a"})
        # What the error says to do works: with the record read again, the save goes through.
        quizflow.save(self.home, store.load(self.home), {"q1": "b"}, QUIZ_START)
        self.assertEqual(store.read_pending(self.home)["saved_answers"], {"q1": "b"})

    def test_quiz_submit(self):
        quiz = standard_quiz()
        self.new(quiz=quiz)
        stale = store.load(self.home)
        self.another_command_saves()
        before = tree(self.home)
        self.assertRaisesCode("E_BUSY", quizflow.submit, self.home, stale, self.cur(), answers_for(quiz), QUIZ_START)
        self.assertEqual(tree(self.home), before)
        self.assertIsNone(store.read_pending(self.home)["answers"])
        out = quizflow.submit(self.home, store.load(self.home), self.cur(), answers_for(quiz), QUIZ_START)
        self.assertTrue(out["dirty"])

    def test_quiz_new_leaves_no_quiz_behind_and_can_be_repeated(self):
        stale = store.load(self.home)
        self.another_command_saves()
        before = tree(self.home)
        self.assertRaisesCode("E_BUSY", quizflow.new, self.home, stale, self.cur(), "alg_001", "standard",
                              standard_quiz(), QUIZ_START)
        self.assertEqual(tree(self.home), before)
        self.assertFalse(self.exists("pending/quiz.json"))
        self.state = store.load(self.home)
        self.assertEqual(self.new()["n"], 10)           # repeating it, as the error says, works

    @staticmethod
    def cur():
        from test_quizflow_support import CUR
        return CUR


# --- S4: status reports a hole in a history the record was rebuilt from ----------------------

class StatusReportsAHoleInTheHistory(CliCase):

    def day_file(self):
        found = [os.path.join(folder, name) for folder, _dirs, names in os.walk(os.path.join(self.home, "history"))
                 for name in names if name.endswith(".jsonl")]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_a_record_rebuilt_across_a_hole_says_how_much_is_missing(self):
        self.init()
        self.etta("placement", "skip")
        self.etta("set", "days_per_week", "3")
        self.assertNotIn("log_missing", self.etta("status"), "a whole record carries no such note")
        keep_only(self.home, "etta.json", "history")
        with open(self.day_file(), "rb") as handle:
            lines = handle.read().splitlines(True)
        self.assertEqual([json.loads(line)["seq"] for line in lines], [0, 1, 2])
        with open(self.day_file(), "wb") as handle:
            handle.write(lines[0] + lines[2])            # the placement event is gone

        status = self.etta("status")
        self.assertEqual((status["recovered_from"], status["log_missing"]), ("history", 1))
        self.assertNotIn("log_gap", status)
        self.assertIs(status["first_run"], True, "the record shows less than the learner did")
        self.assertEqual(os.listdir(self.home).count("state.json"), 0, "status saved nothing")

        # Before anything is saved, a fuller copy of the history still mends the record.
        with open(self.day_file(), "wb") as handle:
            handle.write(b"".join(lines))
        mended = self.etta("status")
        self.assertNotIn("log_missing", mended)
        self.assertIs(mended["first_run"], False)

    def test_the_tutor_is_told_what_log_missing_means(self):
        skill = os.path.join(_paths.SKILL_DIR, "SKILL.md")
        storage = os.path.join(_paths.SKILL_DIR, "references", "storage.md")
        with open(skill, encoding="utf-8") as handle:
            self.assertIn("`log_missing`", handle.read())
        with open(storage, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("`log_missing`", text)
        self.assertIn("before anything is saved", text)


# --- S5: one rule for a record without its marker ---------------------------------------------

class OneRuleForARecordWithoutItsMarker(HomeCase):
    """Whatever load() can open, init refuses, and what init refuses with "open it" does open."""

    def setUp(self):
        super().setUp()
        self.change("Bea")           # seq 2: state.json.bak now holds the finished onboarding

    def assert_opens(self, source):
        self.assertTrue(store.is_home(self.home))
        self.assertEqual([found["home"] for found in store.discover([self.tmp])], [self.home])
        before = tree(self.home)
        error = self.assert_code("E_ALREADY_INITIALIZED", store.init_home, self.home, SETTINGS, LEARNER)
        self.assertIn("open --home", error.fix)
        self.assertEqual(tree(self.home), before, "the refused init changed nothing")
        code, out = etta.run(["--home", self.home, "--now", "2026-12-20T16:00:00Z", "open"])
        self.assertEqual((code, out.get("recovered_from"), out.get("marker_restored")), (0, source, True), out)
        self.assertIs(out["first_run"], False, "the learner's finished onboarding is still there")
        self.assertTrue(os.path.isfile(self.path("etta.json")))
        return out

    def test_a_folder_with_only_the_previous_snapshot(self):
        keep_only(self.home, "state.json.bak")
        self.assert_opens("state.json.bak")

    def test_a_folder_with_only_a_daily_backup_and_the_history(self):
        keep_only(self.home, "backups", "history")
        self.assert_opens(sorted("backups/" + name for name in os.listdir(self.path("backups")))[-1])
        self.assertEqual(store.load(self.home)["learner"]["name"], "Bea", "the history after the backup is replayed")

    def test_a_folder_with_only_a_daily_backup(self):
        keep_only(self.home, "backups")
        self.assertTrue(store.is_home(self.home))
        error = self.assert_code("E_ALREADY_INITIALIZED", store.init_home, self.home, SETTINGS, LEARNER)
        self.assertIn("open --home", error.fix)
        self.assertTrue(store.load(self.home)["_recovered_from"].startswith("backups/"))

    def test_a_folder_with_only_its_history(self):
        keep_only(self.home, "history")
        out = self.assert_opens("history")
        self.assertNotIn("log_missing", out)
        self.assertEqual(store.load(self.home)["learner"]["name"], "Bea")

    def test_an_init_cut_short_before_its_marker_can_be_opened(self):
        fresh = os.path.join(self.tmp, "New", "Etta")
        real_write = store._write_file

        def refuse_state(path, data):
            if path.endswith("state.json"):
                raise OSError("disk went away")
            real_write(path, data)

        with mock.patch.object(store, "_write_file", side_effect=refuse_state):
            self.assert_code("E_WRITE_FAILED", store.init_home, fresh, SETTINGS, LEARNER)
        self.assertFalse(os.path.exists(os.path.join(fresh, "etta.json")))
        self.assertFalse(os.path.exists(os.path.join(fresh, "state.json")))
        error = self.assert_code("E_ALREADY_INITIALIZED", store.init_home, fresh, SETTINGS, LEARNER)
        self.assertIn("open --home", error.fix)
        code, out = etta.run(["--home", fresh, "--now", "2026-12-20T16:00:00Z", "status"])
        self.assertEqual((code, out.get("marker_restored"), out.get("first_run")), (0, True, True), out)
        self.assertEqual(out["learner"]["name"], "Ada")

    def test_a_history_only_folder_is_opened_from_its_history_alone(self):
        # The same folder as the interrupted init, without the daily backup: only the log.
        keep_only(self.home, "history")
        state = store.load(self.home)
        self.assertEqual((state["_recovered_from"], state["_marker_restored"], state["seq"]), ("history", True, 2))

    def test_a_log_with_no_beginning_is_still_not_a_home_and_init_says_so_honestly(self):
        keep_only(self.home, "history")
        day_file = [os.path.join(folder, name) for folder, _dirs, names in os.walk(self.path("history"))
                    for name in names][0]
        with open(day_file, "rb") as handle:
            lines = handle.read().splitlines(True)
        with open(day_file, "wb") as handle:
            handle.write(b"".join(lines[1:]))           # a working copy's log: no first event
        before = tree(self.home)
        self.assertFalse(store.is_home(self.home))
        self.assert_code("E_NO_HOME", store.load, self.home)
        error = self.assert_code("E_ALREADY_INITIALIZED", store.init_home, self.home, SETTINGS, LEARNER)
        self.assertNotIn("open --home", error.fix, "it must not point to a command that cannot open the folder")
        self.assertIn("another, empty folder", error.fix)
        self.assertIn("backup or an export", error.fix)
        self.assertEqual(tree(self.home), before, "nothing was written by either refusal")

    def test_a_damaged_snapshot_alone_is_not_written_over_and_not_called_a_record(self):
        keep_only(self.home, "state.json")
        with open(self.path("state.json"), "wb") as handle:
            handle.write(b"{ torn")
        before = tree(self.home)
        self.assertFalse(store.is_home(self.home))
        error = self.assert_code("E_ALREADY_INITIALIZED", store.init_home, self.home, SETTINGS, LEARNER)
        self.assertNotIn("open --home", error.fix)
        self.assertEqual(tree(self.home), before)

    def test_another_programs_history_folder_is_not_taken_for_a_record(self):
        """Guards the fix: reading the history to recognize a record must not claim other folders."""
        other = os.path.join(self.tmp, "Shell")
        os.makedirs(os.path.join(other, "history", "2026-12"))
        with open(os.path.join(other, "history", "2026-12", "2026-12-20.jsonl"), "w", encoding="utf-8") as handle:
            handle.write('{"seq": 0, "command": "ls"}\n{"seq": 1, "full": true, "patch": {"cwd": "/"}}\n')
        before = tree(other)
        self.assertFalse(store.is_home(other))
        self.assertEqual([found["home"] for found in store.discover([self.tmp])], [self.home])
        self.assert_code("E_NO_HOME", store.load, other)
        self.assertEqual(tree(other), before, "no marker is written into a folder that is not Etta's")

    def test_an_empty_folder_is_still_free_for_a_new_record(self):
        """Guards the fix: the wider rule refuses nothing it should not."""
        empty = os.path.join(self.tmp, "Empty")
        os.makedirs(empty)
        self.assertFalse(store.is_home(empty))
        self.assertEqual(store.init_home(empty, SETTINGS, LEARNER)["seq"], 0)


# --- D1: "today" means recorded today ----------------------------------------------------------

class RecordedTodayOnTheCommandLine(CliCase):

    def test_a_quiz_opened_before_midnight_and_recorded_after_it_is_in_the_days_summary(self):
        self.placed()
        quiz = standard_quiz("Late")
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", FIRST, "--kind", "standard", "--file", self.write("quiz.json", quiz),
                  now="2026-12-21T23:55:00Z")
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q3",))),
                  now="2026-12-22T00:01:00Z")
        recorded = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments_for(quiz, ("q3",))),
                             now="2026-12-22T00:02:00Z")
        self.assertTrue(recorded["quiz_id"].startswith("q-20261221-2355"), "the id keeps the day it was opened")
        done = self.etta("status", now="2026-12-22T00:10:00Z")["done_today"]
        self.assertEqual([(quiz["kind"], quiz["score"]) for quiz in done["quizzes"]], [("standard", "9 of 10 right")])
        self.assertEqual(len(done["concepts"]), 1)
        self.assertEqual(done["concepts"][0]["mastery_start"], 0)
        self.assertGreater(done["concepts"][0]["mastery_now"], 0)
        self.assertTrue(done["xp"])
        # The same questions are still refused on the new day.
        self.fails("E_STALE_QUIZ", "quiz", "new", FIRST, "--kind", "standard",
                   "--file", self.write("quiz.json", quiz), now="2026-12-22T00:20:00Z")


class RecordedToday(HomeCase):

    def record(self, quiz_id, recorded_on=None):
        record = {"quiz_id": quiz_id, "kind": "standard", "concept": "alg_001"}
        if recorded_on:
            record["date"] = recorded_on
        store.save_quiz_record(self.home, record)
        return quiz_id

    def test_a_quiz_counts_on_the_day_it_was_recorded_not_the_day_in_its_id(self):
        late = self.record("q-20261221-235500-alg_001", "2026-12-22")
        same_day = self.record("q-20261222-090000-alg_002", "2026-12-22")
        earlier = self.record("q-20261221-100000-alg_003", "2026-12-21")
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 22)), [late, same_day])
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 21)), [earlier])
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 23)), [])

    def test_across_the_end_of_a_month_and_of_a_year(self):
        month_end = self.record("q-20261130-235900-alg_001", "2026-12-01")
        year_end = self.record("q-20261231-235900-alg_001", "2027-01-01")
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 1)), [month_end])
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 11, 30)), [])
        self.assertEqual(store.quiz_ids_on(self.home, date(2027, 1, 1)), [year_end])

    def test_answers_judged_days_later_count_on_the_day_they_were_recorded(self):
        inside = self.record("q-20261218-200000-alg_001", "2026-12-21")
        self.record("q-20261217-200000-alg_002", "2026-12-21")       # opened further back than is read
        self.assertEqual(store.QUIZ_LOOKBACK_DAYS, 3)
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 21)), [inside])

    def test_a_record_with_no_date_counts_on_the_day_in_its_id(self):
        """Guards the fix: a record the day cannot be read from is counted as it was before."""
        undated = self.record("q-20261221-100000-alg_001")
        unreadable = "q-20261221-110000-alg_002"
        with open(self.path("quizzes", "2026-12", unreadable + ".json"), "w", encoding="utf-8") as handle:
            handle.write("{ torn")
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 21)), [undated, unreadable])
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 22)), [])


# --- an error that comes later than the save says the work was saved (C404) --------------------

class AnsweredQuiz(unittest.TestCase):
    """A quiz whose answers are in, driven through etta.run in this process so that a fault can
    be placed anywhere in a command."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-audit-saved-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        self.addCleanup(HomeCase._restore_now, previous)
        self.quiz = standard_quiz()
        self.run_ok("init", minute=0)
        self.run_ok("placement", "skip", minute=1)
        # C325: the warning this quiz draws is accepted.
        self.quiz_id = self.run_ok("quiz", "new", "--accept-warnings",
                                   FIRST, "--kind", "standard", "--file", self.put(self.quiz),
                                   minute=2)["quiz_id"]
        self.run_ok("quiz", "submit", "--file", self.put(answers_for(self.quiz)), minute=8)
        self.judgments = self.put(judgments_for(self.quiz))

    def put(self, value):
        path = os.path.join(self.tmp, "input-%d.json" % len(os.listdir(self.tmp)))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(value, handle)
        return path

    def command(self, *args, minute=10):
        return etta.run(["--home", self.home, "--now", "2026-12-21T15:%02d:00Z" % minute] + list(args))

    def run_ok(self, *args, minute=10):
        code, out = self.command(*args, minute=minute)
        self.assertEqual(code, 0, out)
        return out

    def assert_recorded(self):
        state = store.load(self.home)
        self.assertEqual(state["concepts"][FIRST]["last_quiz"], self.quiz_id)
        return state


class AnErrorAfterTheSave(AnsweredQuiz):
    """The record is right in every case; what is checked is what the reply tells the tutor
    about it."""

    def test_a_bug_after_the_save_says_the_work_is_saved_and_how_to_read_it_back(self):
        with mock.patch.object(quizflow, "_reply", side_effect=RuntimeError("no reply")):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        state = self.assert_recorded()
        self.assertIs(out["saved"], True)
        self.assertEqual(out["saved_seq"], state["seq"])
        # C401: an unexpected error also names the line that raised it, lists the calls that led
        # there and says where the whole traceback is kept; the keys are still in a fixed order.
        self.assertEqual(list(out), ["ok", "code", "message", "where", "raised_in", "trace", "report", "fix",
                                     "saved", "saved_seq"])
        self.assertIn("was saved", out["fix"])
        self.assertIn("status", out["fix"])
        self.assertIn("quiz review", out["fix"])
        self.assertIn("do not invent", out["fix"])
        self.assertNotIn("without recording", out["fix"])

    def test_a_bug_before_any_save_carries_no_such_word(self):
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=RuntimeError("too early")):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertNotIn("saved", out)
        self.assertNotIn("saved_seq", out)
        # C405: the command was given a file, so the advice is first to correct it and send the
        # command once more, and only then to run doctor.
        self.assertIn("run doctor", out["fix"])
        self.assertNotIn("last_quiz", store.load(self.home)["concepts"].get(FIRST, {}))

    def test_a_refusal_after_the_save_says_so_and_keeps_its_own_advice(self):
        refusal = EttaError("E_WRITE_FAILED", "Could not write the page.", "Send the same command again.")
        with mock.patch.object(quizflow, "_reply", side_effect=refusal):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertEqual(out["fix"], "Send the same command again.", "a refusal's own advice is left alone")
        self.assertIs(out["saved"], True)
        self.assertEqual(out["saved_seq"], self.assert_recorded()["seq"])

    def test_a_refusal_before_any_save_carries_no_such_word(self):
        code, out = self.command("quiz", "record", "--file", self.put({"q1": {"verdict": "nonsense"}}))
        self.assertEqual(code, 2, out)
        self.assertNotIn("saved", out)

    def test_a_copy_in_progress_that_cannot_be_deleted_does_not_fail_the_recording(self):
        cannot = EttaError("E_WRITE_FAILED", "Could not delete pending/quiz.json in the learner's folder: denied",
                           "Check the folder.")
        with mock.patch.object(store, "clear_pending", side_effect=cannot):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["ok"], out["quiz_id"]), (0, True, self.quiz_id), out)
        self.assert_recorded()
        self.assertNotIn("pending/quiz.json", out["removed"])
        (warning,) = [text for text in out["warnings"] if "pending/quiz.json" in text]
        self.assertIn("is recorded", warning)
        self.assertIn("quiz discard", warning)
        # The copy that stayed is named as a leftover, and can be cleared once the folder allows it.
        status = self.run_ok("quiz", "status", minute=11)
        self.assertIs(status["already_recorded"], True)
        self.assertEqual(self.run_ok("quiz", "discard", minute=12)["removed"], ["pending/quiz.json"])

    def test_the_tutor_is_told_what_saved_means_after_an_internal_error(self):
        with open(os.path.join(_paths.SKILL_DIR, "SKILL.md"), encoding="utf-8") as handle:
            (row,) = [line for line in handle if line.startswith("| `E_INTERNAL`")]
        self.assertIn("`saved: true`", row)
        self.assertIn("without recording", row)

    def test_the_tutor_is_told_what_saved_means_on_a_refusal_too(self):
        # A refusal keeps its own advice, so the reference says what the two added keys mean, and
        # no longer says that nothing of a command refused with E_BUSY can have been saved.
        with open(os.path.join(_paths.SKILL_DIR, "references", "storage.md"), encoding="utf-8") as handle:
            text = handle.read()
        (line,) = [line for line in text.splitlines() if line.startswith("- **An error after the save**")]
        self.assertIn("`saved: true`", line)
        self.assertIn("`saved_seq`", line)
        self.assertIn("`fix`", line)
        (busy,) = [line for line in text.splitlines() if line.startswith("- **Two commands at once**")]
        self.assertIn("`saved: true`", busy)


class ASaveStoppedAtOneOfItsOwnWrites(unittest.TestCase):
    """C417: the history line is the point of no return, so a save that the folder stops after
    that line has saved the change, and its error says so; one stopped at the line itself has
    saved nothing, and says nothing of the kind. Before, the mark was set after state.json
    had been read back, and a refused state.json answered as though nothing was in the record."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-audit-receipt-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        self.addCleanup(HomeCase._restore_now, previous)
        self.assertEqual(self.command("init", minute=0)[0], 0)
        self.before = store.load(self.home)["settings"]["days_per_week"]
        self.assertNotEqual(self.before, 5)

    def command(self, *args, minute=10):
        return etta.run(["--home", self.home, "--now", "2026-12-21T15:%02d:00Z" % minute] + list(args))

    def set_days(self):
        return self.command("set", "days_per_week", "5")

    def last_line(self):
        with open(store.history_paths(self.home)[-1], "rb") as handle:
            return handle.read().splitlines()[-1]

    def test_a_refused_state_file_says_the_change_is_saved(self):
        real = store._write_file

        def refuse_the_snapshot(path, data):
            if os.path.basename(path) == store.STATE_FILE:
                raise OSError(28, "No space left on device")
            return real(path, data)
        with mock.patch.object(store, "_write_file", side_effect=refuse_the_snapshot):
            code, out = self.set_days()
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertIs(out.get("saved"), True, out)
        self.assertEqual(out.get("saved_seq"), json.loads(self.last_line())["seq"])
        self.assertEqual(list(out), ["ok", "code", "message", "fix", "saved", "saved_seq"])
        # The words fit the receipt: nothing here says the change could not be saved.
        self.assertNotIn("Could not save", out["message"])
        self.assertIn("state.json", out["message"])
        self.assertIn("No space left on device", out["message"])
        self.assertIn("`status`", out["fix"])
        self.assertIn("\"saved\": true", out["fix"])
        with open(os.path.join(self.home, store.STATE_FILE), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["settings"]["days_per_week"], self.before, "the file is behind")
        loaded = store.load(self.home)
        self.assertEqual((loaded["settings"]["days_per_week"], loaded["seq"]), (5, out["saved_seq"]))

    def test_a_state_file_that_does_not_read_back_says_the_change_is_saved(self):
        real = store._write_file

        def write_it_damaged(path, data):
            return real(path, data[:len(data) // 2] if os.path.basename(path) == store.STATE_FILE else data)
        with mock.patch.object(store, "_write_file", side_effect=write_it_damaged):
            code, out = self.set_days()
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertIs(out.get("saved"), True, out)
        self.assertIn("did not read back", out["message"])
        loaded = store.load(self.home)
        self.assertEqual((loaded["settings"]["days_per_week"], loaded["seq"]), (5, out["saved_seq"]))

    def test_a_refused_history_line_says_nothing_is_saved(self):
        with mock.patch.object(store, "_append_line", side_effect=OSError(28, "No space left on device")):
            code, out = self.set_days()
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertNotIn("saved", out)
        self.assertNotIn("saved_seq", out)
        self.assertIn("Could not save", out["message"])
        self.assertIn("`status`", out["fix"])
        loaded = store.load(self.home)
        self.assertEqual((loaded["settings"]["days_per_week"], loaded["seq"]), (self.before, 0))

    def test_a_history_line_cut_short_is_not_called_saved_and_the_step_can_be_repeated(self):
        # The folder took part of the line and then refused: no load reads a cut line as an
        # event, so nothing is saved, and the next save starts a new line after it.
        def cut_short(path, line):
            with open(path, "ab") as handle:
                handle.write(line.encode("utf-8")[:len(line) // 2])
            raise OSError(28, "No space left on device")
        with mock.patch.object(store, "_append_line", side_effect=cut_short):
            code, out = self.set_days()
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertNotIn("saved", out)
        self.assertEqual(self.command("status", minute=11)[0], 0)
        loaded = store.load(self.home)
        self.assertEqual((loaded["settings"]["days_per_week"], loaded["seq"]), (self.before, 0))
        code, again = self.set_days()
        self.assertEqual(code, 0, again)
        self.assertEqual(store.load(self.home)["settings"]["days_per_week"], 5)
        self.assertIs(self.command("doctor", minute=12)[1]["healthy"], True)

    def test_a_history_line_that_is_whole_in_the_file_is_saved_whatever_the_folder_then_said(self):
        # The folder reported a failure after it had taken the whole line (a share that drops
        # as the file is closed). The engine reads the day file back: the line is there, so the
        # next load holds the change, and the error must not send the tutor to record it again.
        real = store._append_line

        def fail_after_writing(path, line):
            real(path, line)
            raise OSError(5, "Input/output error")
        with mock.patch.object(store, "_append_line", side_effect=fail_after_writing):
            code, out = self.set_days()
        self.assertEqual((code, out["code"]), (2, "E_WRITE_FAILED"), out)
        self.assertIs(out.get("saved"), True, out)
        self.assertEqual(out.get("saved_seq"), 1)
        self.assertNotIn("Could not save", out["message"])
        loaded = store.load(self.home)
        self.assertEqual((loaded["settings"]["days_per_week"], loaded["seq"]), (5, 1))

    def test_the_rule_and_the_reference_say_when_the_mark_is_set(self):
        with open(os.path.join(os.path.dirname(_paths.DESIGN_DIR), "ARCHITECTURE.md"), encoding="utf-8") as handle:
            (row,) = [line for line in handle if line.startswith("| An error that comes after a command's save")]
        self.assertIn("as soon as the history line is written", row)


# --- an unexpected error keeps its traceback (C401), and says when a file may be the cause (C405) --

def not_json(*args, **kwargs):
    """Stands in for an engine function: fails inside Python's own library, as a save of a
    value JSON cannot hold does."""
    return json.dumps(float("nan"), allow_nan=False)


class AnUnexpectedErrorKeepsItsTraceback(AnsweredQuiz):
    """C401: the reply named only the innermost frame, often one of Python's own library, and
    the traceback was kept nowhere. The reply now names the engine's own line and lists the
    calls that led there, and the folder keeps the whole traceback in one small file."""

    REPORT = "exports/etta-error-report.txt"

    def report(self):
        with open(os.path.join(self.home, *self.REPORT.split("/")), encoding="utf-8") as handle:
            return handle.read()

    def test_the_reply_names_the_engines_own_line_and_the_calls_that_led_there(self):
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=not_json):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertRegex(out["where"], r"^quizflow\.py:\d+ in \w+$")
        self.assertRegex(out["raised_in"], r"^encoder\.py:\d+ in \w+$")
        self.assertRegex(out["trace"][0], r"^etta\.py:\d+ in run$")
        self.assertEqual(out["trace"][-1], out["raised_in"])
        self.assertIn(out["where"], out["trace"])
        self.assertLessEqual(len(out["trace"]), etta.TRACE_IN_REPLY)
        self.assertEqual(list(out), ["ok", "code", "message", "where", "raised_in", "trace", "report", "fix"])

    def test_an_error_raised_in_the_engine_itself_has_no_second_place(self):
        path = os.path.join(self.home, "state.json")
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        state["concepts"][FIRST] = {"attempts": "many"}       # no command writes this
        state["checksum"] = store.checksum(state)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        code, out = self.command("status")
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertNotIn("raised_in", out)
        self.assertEqual(out["trace"][-1], out["where"])
        name = out["where"].split(":")[0]
        self.assertTrue(os.path.isfile(os.path.join(_paths.SCRIPTS_DIR, name))
                        or os.path.isfile(os.path.join(_paths.SCRIPTS_DIR, "ettalib", name)), out["where"])

    def test_the_folder_keeps_the_whole_traceback_and_the_reply_says_where(self):
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=not_json):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual(out["report"], self.REPORT)
        self.assertIn(self.REPORT, out["fix"])
        text = self.report()
        self.assertIn("Engine: %s" % etta.C.SKILL_VERSION, text)
        self.assertIn("Command: quiz record", text)
        self.assertIn("When: 2026-12-21T15:10:00Z", text)
        self.assertIn("Error: ValueError", text)
        for frame in out["trace"]:
            self.assertIn("  " + frame, text)
        self.assertNotIn(self.tmp, text, "no path of this device")
        self.assertNotIn(self.home, text)

    def test_the_file_is_never_carried_and_is_left_out_of_an_export(self):
        self.assertIsNone(partkeys.part_key(self.REPORT))
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=not_json):
            self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual([item["path"] for item in partkeys.carried_files(self.home)["not_carried"]
                          if item["path"].startswith("exports")], ["exports/"])
        self.assertEqual(self.run_ok("doctor", minute=11)["healthy"], True)
        self.run_ok("quiz", "record", "--file", self.judgments, minute=12)
        self.assert_recorded()

    def test_the_file_never_holds_the_errors_own_words_which_can_quote_an_answer_key(self):
        key = "the-key-is-" + "4" * 40
        fault = ValueError("could not convert string to float: %r" % key)
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=fault):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertIn(key, out["message"], "the tutor, who wrote the key, is still told")
        self.assertNotIn(key, self.report())
        self.assertNotIn("could not convert", self.report())
        self.assertIn("Error: ValueError", self.report())

    def test_the_file_is_one_and_bounded_however_long_the_traceback(self):
        # A long traceback of a known length. This was a function that called itself without
        # end, for the interpreter to stop with RecursionError; Python 3.15 does not stop it
        # cleanly (the interpreter itself crashed, and GitHub's run on the newest Python was
        # killed three times), and the test is about the length of the file, not about that error.
        def deep(*args, levels=400, **kwargs):
            if not levels:
                raise RecursionError("400 calls deep")
            return deep(*args, levels=levels - 1, **kwargs)
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=deep):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertIn("RecursionError", out["message"])
        self.assertLessEqual(len(out["trace"]), etta.TRACE_IN_REPLY)
        first = self.report()
        self.assertLessEqual(len(first.encode("utf-8")), etta.REPORT_MAX_BYTES)
        self.assertIn("left out", first)
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=not_json):
            self.command("quiz", "record", "--file", self.judgments, minute=11)
        self.assertNotIn("RecursionError", self.report(), "a new error replaces the file")
        self.assertEqual(os.listdir(os.path.join(self.home, "exports")), ["etta-error-report.txt"])

    def test_an_error_that_came_up_while_another_was_handled_lists_both(self):
        def twice(*args, **kwargs):
            try:
                {}["first"]
            except KeyError:
                raise RuntimeError("second")
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=twice):
            self.command("quiz", "record", "--file", self.judgments)
        text = self.report()
        self.assertLess(text.index("Error: RuntimeError"), text.index("KeyError"))

    def test_without_an_etta_folder_nothing_is_written_and_the_reply_still_lists_the_calls(self):
        empty = os.path.join(self.tmp, "not-etta")
        os.makedirs(empty)
        with mock.patch.object(etta, "refuse_older_record", side_effect=RuntimeError("early")):
            code, out = etta.run(["--home", empty, "--now", "2026-12-21T15:10:00Z", "status"])
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertNotIn("report", out)
        self.assertTrue(out["trace"])
        self.assertEqual(os.listdir(empty), [])

    def test_a_folder_that_takes_no_file_still_gets_its_reply(self):
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=not_json), \
                mock.patch.object(store, "write_text", side_effect=OSError("read-only")):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertNotIn("report", out)
        self.assertNotIn(self.REPORT, out["fix"])

    def test_a_folder_in_an_older_data_format_gets_no_file_written_into_it(self):
        older = EttaError("E_OLDER_SCHEMA", "This folder is in an older data format.", "Start a new folder.")
        with mock.patch.object(etta, "cmd_doctor", side_effect=RuntimeError("no doctor")), \
                mock.patch.object(store, "refuse_older_schema", side_effect=older):
            code, out = self.command("doctor")
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertNotIn("report", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, "exports")))

    def test_an_import_or_a_sync_command_is_not_told_its_file_left_the_record_as_it_was(self):
        for args in (("import", self.judgments, "--apply"), ("sync", "adopt", "--file", self.judgments)):
            with mock.patch.object(etta, "refuse_while_load_unfinished", side_effect=RuntimeError("early")):
                code, out = self.command(*args)
            self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
            self.assertNotIn("not changed", out["fix"])
            self.assertIn("Run doctor", out["fix"])

    def test_a_reply_that_cannot_be_printed_is_a_bug_reported_as_one_object(self):
        # The last step, printing the reply, was outside every guard: a reply holding NaN was
        # printed as invalid JSON, and one holding a value JSON does not know as a Python traceback.
        for unprintable in (float("nan"), float("inf"), {1, 2}, b"bytes"):
            with mock.patch.object(etta, "finish", side_effect=lambda call, out: dict(out, odd=unprintable)):
                code, out = self.command("status")
            self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), repr(unprintable))
            json.loads(etta.as_text(out))

    def test_a_reply_that_cannot_be_printed_after_the_save_says_the_work_is_saved(self):
        with mock.patch.object(quizflow, "_reply", return_value={"score": float("nan")}):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertIs(out["saved"], True)
        self.assert_recorded()

    def test_with_a_file_given_the_advice_is_to_correct_it_and_try_once_more(self):
        # C405: the advice was to stop recording, although a file of the tutor's own is the
        # likeliest cause and a corrected one is taken.
        with mock.patch.object(quizflow, "_grade_and_save", side_effect=RuntimeError("too early")):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        for words in ("the file this command was given", "not changed", "still open", "once more",
                      "run doctor", "do not invent"):
            self.assertIn(words, out["fix"])
        self.assertLess(out["fix"].index("once more"), out["fix"].index("run doctor"))

    def test_with_no_file_given_the_advice_does_not_speak_of_one(self):
        with mock.patch.object(etta, "status_payload", side_effect=RuntimeError("no status")):
            code, out = self.command("status")
        self.assertEqual((code, out["code"]), (1, "E_INTERNAL"), out)
        self.assertNotIn("the file this command was given", out["fix"])
        self.assertIn("Run doctor", out["fix"])

    def test_after_the_save_the_advice_is_never_to_run_the_command_again(self):
        with mock.patch.object(quizflow, "_reply", side_effect=RuntimeError("no reply")):
            code, out = self.command("quiz", "record", "--file", self.judgments)
        self.assertIs(out["saved"], True)
        self.assertIn("Do not send the command again", out["fix"])
        self.assertNotIn("once more", out["fix"])


class AFileThatCannotBeReadRightNow(HomeCase):
    """C408: a file that is in the folder and cannot be read at the moment (a synced folder that
    is still bringing it in, a share that dropped) reads as missing, so the load falls back to
    an older copy. With the newest history file unreadable as well, the first save of a new day
    wrote that older record over the newer one."""

    def setUp(self):
        HomeCase.setUp(self)
        self.change("Ada Lovelace")                 # seq 2, the change the older copy lacks
        self.day_file = self.path("history", "2026-12", "2026-12-20.jsonl")

    def unreadable(self, *paths):
        """Reads of these files fail, as for a file the folder cannot hand over right now;
        writes still work."""
        real_open, refused = open, set(os.path.realpath(path) for path in paths)

        def fake_open(file, mode="r", *args, **kwargs):
            if "r" in mode and "+" not in mode and isinstance(file, str) and os.path.realpath(file) in refused:
                raise PermissionError(13, "Permission denied", file)
            return real_open(file, mode, *args, **kwargs)
        return mock.patch("builtins.open", fake_open)

    def test_only_the_snapshot_unreadable_still_loads_the_whole_record_and_saves(self):
        with self.unreadable(self.path("state.json")):
            loaded = store.load(self.home)
            self.assertEqual(loaded["learner"]["name"], "Ada Lovelace")
            self.assertNotIn("_warnings", loaded)
        loaded["learner"]["goal"] = "astronomy"
        store.commit(self.home, loaded, "test", {}, now=at("2026-12-21T09:00:00Z"))
        self.assertEqual(store.load(self.home)["learner"]["goal"], "astronomy")

    def test_the_newest_history_file_unreadable_too_is_said_and_nothing_is_saved_over_the_record(self):
        before = tree(self.home)
        with self.unreadable(self.path("state.json"), self.day_file):
            loaded = store.load(self.home)
            self.assertEqual(loaded["learner"]["name"], "Ada", "the older copy is all that could be read")
            (warning,) = loaded["_warnings"]
            self.assertIn("history/2026-12/2026-12-20.jsonl", warning)
            self.assertIn("cannot be read", warning)
            loaded["learner"]["goal"] = "astronomy"
            # The first save of the next day, which starts a new history file.
            error = self.assert_code("E_WRITE_FAILED", store.commit, self.home, loaded, "test", {},
                                     now=at("2026-12-21T09:00:00Z"))
        self.assertIn("history/2026-12/2026-12-20.jsonl", error.message)
        self.assertIn("nothing was saved", error.message)
        self.assertEqual(tree(self.home), before, "not a byte of the folder changed")
        # Once the files read again, the record is the whole one.
        self.assertEqual(store.load(self.home)["learner"]["name"], "Ada Lovelace")

    def test_an_older_snapshot_that_reads_is_not_saved_over_a_history_that_does_not(self):
        # The same loss without any recovery: state.json is a valid older copy (a synced folder
        # that has not brought the newest one in), and the history file holding the newer
        # change cannot be read.
        shutil.copy(self.path("state.json.bak"), self.path("state.json"))
        before = tree(self.home)
        with self.unreadable(self.day_file):
            loaded = store.load(self.home)
            self.assertEqual(loaded["learner"]["name"], "Ada")
            self.assertEqual(len(loaded["_warnings"]), 1)
            self.assert_code("E_WRITE_FAILED", store.commit, self.home, loaded, "test", {},
                             now=at("2026-12-21T09:00:00Z"))
        self.assertEqual(tree(self.home), before)

    def test_a_command_that_writes_a_file_of_its_own_is_stopped_before_it(self):
        with self.unreadable(self.day_file):
            loaded = store.load(self.home)
            self.assert_code("E_WRITE_FAILED", store.refuse_if_stale, self.home, loaded)


# --- a command stopped at each of its writes (C077) -----------------------------------------------

class EveryStopPoint(unittest.TestCase):
    """Each command here is run once for every low-level write it makes, with that one write
    refused by the folder, and held to the six rules of docs/ARCHITECTURE.md section 5:

      1. the command answers with one JSON object: E_WRITE_FAILED, or its result with a
         warning when all that failed was a safety copy;
      2. `status` opens the folder afterward;
      3. the same command, sent again after a refusal, succeeds;
      4. `doctor` then says the folder is healthy;
      5. the record is what a run that was never stopped leaves;
      6. and so are the files in the folder.

    Every write of a home goes through store._write_file_at (a whole file), store._append_line
    (a history line) or store._delete, so failing the k-th call of those three, for every k,
    reaches every stop point. The case-by-case tests of the quiz commands, the import and the
    shared record are in their own files; lesson notes and project reviews had none.
    A corrected lesson page (`lesson notes`) is held to the same rules since C411.

    KNOWN holds the stop points that break rule 5 or 6 today, each with the issue that owns
    it. One that starts to hold fails here too, so that its entry is taken out with the fix.
    (It held three stop points of `project record` until C126 was fixed, and is empty now.)

    One allowance, since C126: a project review sent again after its save reached the history
    is found already recorded and saves nothing, so state.json is brought up to date by the
    next change that is saved, and rule 4 is checked after one."""

    PROJECT = "alg_proj_03"
    WHEN = "2026-12-21T10:05:00Z"
    # (command, the write that is refused): the issue that owns it.
    KNOWN = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-stop-points-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.homes = 0
        self.inputs = {
            "notes": self.put("notes.md", "Slope is rise over run.\n"),
            "note": self.put("note.json", json.dumps({"text": "likes diagrams"})),
            "result": self.put("result.json", json.dumps({
                "score": 82, "summary": "A clear model.", "strengths": ["Every step is justified"],
                "improvements": ["State the domain"], "files": []})),
        }

    def put(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def run_etta(self, home, *args, now=WHEN):
        code, out = etta.run(["--home", home, "--now", now] + list(args))
        self.assertIsInstance(out, dict)
        return code, out

    def new_home(self):
        """A learner who has completed what the project draws on and has started a lesson."""
        from ettalib import curriculum
        self.homes += 1
        home = os.path.join(self.tmp, "home-%d" % self.homes, "Etta")
        store.init_home(home, SETTINGS, LEARNER, at(START))
        state = store.load(home)
        state["onboarding"] = {"complete": True, "placement": None}
        for cid in curriculum.default().projects()[self.PROJECT]["req"]:
            row = store.row(state, cid)
            row.update(attempts=1, mastery=0.95, completed_on="2026-12-20", last_attempt="2026-12-20")
            store.set_row(state, cid, row)
        store.commit(home, state, "test_setup", {}, now=at("2026-12-20T15:01:00Z"))
        self.assertEqual(self.run_etta(home, "lesson", "start", "alg_001", now="2026-12-21T10:00:00Z")[0], 0)
        return home

    def left(self, home):
        """What a command leaves: the record, and the names of the folder's files apart from
        the safety copies (a stop at one of those is allowed to leave it unwritten)."""
        state = store.load(home)
        files = sorted(path for path in tree(home)
                       if not path.startswith("backups/") and path != "state.json.bak")
        record = {key: state.get(key) for key in ("xp", "concepts", "projects", "settings", "learner",
                                                  "badges", "streak", "milestones")}
        return record, files

    def newest_seq(self, home):
        """The number of the newest event in the folder's history."""
        return max(event["seq"] for path in store.history_paths(home) for event in store.events_in(path))

    def stopped(self, home, args, stop):
        """Run the command with its `stop`th low-level write refused. Returns (exit code, reply,
        the writes it reached, in order, as "write <path>", "append <path>" or "delete <path>")."""
        reached = []

        def gate(kind, path):
            reached.append("%s %s" % (kind, os.path.relpath(path, home).replace(os.sep, "/")))
            return len(reached) == stop
        real_write, real_append, real_delete = store._write_file_at, store._append_line, store._delete

        def write(path, data, mtime_ns):
            if gate("write", path):
                raise OSError(28, "No space left on device")
            return real_write(path, data, mtime_ns)

        def append(path, line):
            if gate("append", path):
                raise OSError(28, "No space left on device")
            return real_append(path, line)

        def delete(folder, rel, state):
            if gate("delete", os.path.join(folder, *rel.split("/"))):
                raise EttaError("E_WRITE_FAILED", "Could not delete %s in the learner's folder." % rel,
                                "Check the folder is still connected and writable.")
            return real_delete(folder, rel, state)
        with mock.patch.object(store, "_write_file_at", side_effect=write), \
                mock.patch.object(store, "_append_line", side_effect=append), \
                mock.patch.object(store, "_delete", side_effect=delete):
            code, out = self.run_etta(home, *args)
        return code, out, reached

    def sweep(self, name, args, at_least, first_run=None):
        """`first_run`: a command run in each new home before the one that is stopped."""
        def new_home():
            home = self.new_home()
            if first_run:
                self.assertEqual(self.run_etta(home, *first_run, now="2026-12-21T10:02:00Z")[0], 0)
            return home
        control = new_home()
        self.assertEqual(self.run_etta(control, *args)[0], 0)
        want = self.left(control)
        stop, checked = 0, 0
        while True:
            stop += 1
            home = new_home()
            code, first, reached = self.stopped(home, args, stop)
            if len(reached) < stop:
                break                       # the command makes fewer writes than this
            checked += 1
            where = reached[stop - 1]
            with self.subTest(command=name, refused=where, stop=stop):
                if code == 0:
                    # Rule 1, second half: only a safety copy may fail and leave the command standing.
                    self.assertIn("safety copy", " ".join(first.get("warnings") or []), first)
                else:
                    self.assertEqual((code, first.get("code")), (2, "E_WRITE_FAILED"), first)
                    self.assertTrue(first.get("fix"))
                    # C417: the receipt itself, at every stop point. Sending the command again
                    # (rule 3) leaves the same record whether or not the first run saved, so the
                    # rules below cannot show a receipt that is missing or one that is untrue.
                    logged = [write for write in reached[:stop - 1] if write.startswith("append history/")]
                    if logged:
                        self.assertIs(first.get("saved"), True, "stopped after the history line: %s" % (first,))
                        self.assertEqual(first.get("saved_seq"), self.newest_seq(home))
                    else:
                        self.assertNotIn("saved", first, "stopped before the history line")
                        self.assertNotIn("saved_seq", first)
                self.assertEqual(self.run_etta(home, "status", now="2026-12-21T10:06:00Z")[0], 0, "rule 2")
                if code != 0:
                    again_code, again = self.run_etta(home, *args)
                    self.assertEqual(again_code, 0, "rule 3: %s" % (again,))
                    if again.get("already_recorded"):
                        # C126: the review was in the history, and sending it again saved nothing.
                        self.assertEqual((name, where), ("project record", "write state.json"))
                        self.assertEqual(self.run_etta(home, "next", "--clear", now="2026-12-21T10:06:30Z")[0], 0)
                doctor = self.run_etta(home, "doctor", now="2026-12-21T10:07:00Z")[1]
                self.assertIs(doctor["healthy"], True, "rule 4: %s" % (doctor,))
                self.assertEqual(temporary_files(home), [])
                same = self.left(home) == want
                issue = self.KNOWN.get((name, where))
                if issue:
                    self.assertFalse(same, "this stop point now holds: take its entry out of KNOWN (%s)" % issue)
                else:
                    self.assertEqual(self.left(home), want, "rules 5 and 6")
        self.assertGreaterEqual(checked, at_least, "the command no longer goes through the writes this test fails")
        return checked

    def test_lesson_done_with_a_notes_page(self):
        # The notes page, the history line, state.json.bak, state.json.
        self.sweep("lesson done", ("lesson", "done", "alg_001", "--notes-file", self.inputs["notes"]), 4)

    def test_a_corrected_lesson_page(self):
        # C411: the page, the history line, state.json.bak, state.json. The correction is saved
        # as one event, so it has the stop points of `lesson done`; it used to write the page
        # and nothing else.
        self.sweep("lesson notes", ("lesson", "notes", "alg_001", "--notes-file", self.inputs["notes"]), 4,
                   first_run=("lesson", "done", "alg_001", "--notes-file",
                              self.put("first.md", "Slope is run over rise.\n")))

    def test_a_note_about_the_learner(self):
        self.sweep("note", ("note", "--file", self.inputs["note"]), 3)

    def test_a_setting(self):
        self.sweep("set", ("set", "daily_goal_minutes", "45"), 3)

    def test_a_project_review(self):
        # The feedback page, the evaluation, the history line, state.json.bak, state.json.
        self.sweep("project record", ("project", "record", self.PROJECT, "--file", self.inputs["result"]), 5)

    def test_an_export(self):
        self.sweep("export", ("export",), 1)

    def test_every_known_exception_is_a_stop_point_that_exists(self):
        home = self.new_home()
        reached = self.stopped(home, ("project", "record", self.PROJECT, "--file", self.inputs["result"]), 0)[2]
        for name, where in self.KNOWN:
            self.assertEqual(name, "project record")
            self.assertIn(where, reached)


if __name__ == "__main__":
    unittest.main()
