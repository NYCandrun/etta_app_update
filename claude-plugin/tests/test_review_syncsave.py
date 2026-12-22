"""Tests for four faults an outside review found in saving the shared learner record and in the
command line around it, each with the controls that must keep working.

  1. A record's first save could be recorded as saved while the store held nothing: every
     document of a first save is new, so every version the tutor reports is 1, and a confirm
     for a write that was never made (or a confirm run twice) was taken. Now the head is read
     before a first save is recorded, and the head decides.
  2. A command run while a load was half moved into the folder (.etta-sync/apply.json exists)
     was accepted, and what it recorded was written over when `sync next` finished the load.
     Now every command but sync, open, doctor and selfcheck is refused until then.
  3. The write step told the tutor to paste the store's error line inside double quotes, where
     a shell still runs $( ) and backticks. Now the step prints single quotes.
  4. `sync next --check` after a closing save whose outcome was unknown saved the sitting as
     still open, so the learner's other device asked whether a session was still going on.

Real Etta folders are made with the engine's own commands; the store is the stand-in of
tests/sync_fake_store.py, and the sync steps are carried out by the tutor of
tests/sync_driver.py.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants, store, sync, syncids, syncjoin, syncload, syncpack, syncsave, syncstate, syncsteps  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402
import sync_driver as D  # noqa: E402
from sync_fake_store import FakeStore, version_of  # noqa: E402

SKILL_DIR = os.path.dirname(_paths.SCRIPTS_DIR)
UNFINISHED = "E_SYNC_LOAD_UNFINISHED"


def iso(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def command(argv, home=None, now=None):
    """One command through etta.run, as the tutor runs it: (exit code, the object printed)."""
    full = (["--home", home] if home else []) + (["--now", iso(now)] if now else []) + [str(item) for item in argv]
    saved = os.environ.get("ETTA_NOW")
    try:
        return etta.run(full)
    finally:
        if saved is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = saved


def snapshot(folder):
    """{relative path: SHA-256} of every file under `folder`."""
    seen = {}
    for base, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                seen[os.path.relpath(path, folder)] = hashlib.sha256(handle.read()).hexdigest()
    return seen


def notes_of(home):
    return [event["payload"].get("text") for event in D.events(home) if event["type"] == "note"]


def head_of(fake, rec):
    found = fake.document(syncids.head_path(rec))
    return syncpack.read_head(found["data"], rec=rec) if found else None


class ReviewTest(unittest.TestCase):
    """Ada's computer folder, linked to a record in the page that has no head yet."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-review-syncsave-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FakeStore()
        self.addCleanup(self.fake.close)
        self.start = self.fake.now()
        self.home = D.new_learner(os.path.join(self.tmp, "Etta"), "Ada", self.start)
        D.link_new(self.home, self.fake.slug, "computer", self.start)
        self.rec = syncstate.read_link(self.home)["rec"]
        self.computer = D.Tutor(self.fake, self.fake.default, home=self.home, now=self.at(1))
        self.sandbox = os.path.join(self.tmp, "sandbox")
        os.makedirs(self.sandbox)

    def at(self, minutes=0):
        return self.start + timedelta(minutes=minutes)

    def first_save(self):
        self.assertEqual(self.computer.next()["step"], "ready")

    def phone(self, name="phone", when=None):
        """A claude.ai chat on another device, with no working copy yet."""
        return D.Tutor(self.fake, self.fake.surface(name), kind="chat", now=when or self.at(60), choose="Ada")

    def note_and_save(self, tutor, text, when):
        tutor.now = when
        D.note(tutor.home, text, when)
        field, last = tutor.save_recorded()
        self.assertEqual(last["step"], "ready", tutor.steps[-3:])

    def note_file(self, text):
        path = os.path.join(self.tmp, "note-%d.txt" % len(os.listdir(self.tmp)))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def head_reads(self):
        return len(self.fake.calls(tool="db_get"))


# --- 1. a first save is recorded only once the head is seen in the store --------------------------------

class AFirstSaveIsConfirmedByTheHead(ReviewTest):

    def read_head(self, step):
        """Make a read of the head as printed: (data, version), or (None, None) when there is none."""
        reply = self.fake.default.run_code_step(step)
        if not reply.get("file"):
            return None, None
        found = syncsteps.read_saved(reply["file"])["documents"]
        return found[0]["data"], found[0]["version"]

    def small_calls(self, documents):
        limit = syncsteps.call_limit(None)
        limit[syncsteps.LIMIT_DOCUMENTS] = documents
        syncstate.set_call_limit(self.home, limit)

    def assertNotRecorded(self):
        self.assertIsNone(syncstate.read_base(self.home))
        self.assertTrue(sync.status_brief(self.home)["unsaved"])

    def test_a_confirm_for_a_write_that_was_never_made_is_not_taken(self):
        planned = syncsave.plan(self.home, now=self.at(2))
        self.assertEqual(planned["action"], syncsave.WRITE)
        # The tutor reports the expected version without having made the write.
        result = syncsave.confirm(self.home, 1, now=self.at(2))
        self.assertEqual((result["action"], result["why"]), (syncsave.READ_HEAD, syncsave.WHY_CHECK))
        self.assertNotRecorded()
        self.assertEqual(self.fake.documents(), {})
        # The head is not there, so the save is planned afresh: a write step again.
        again = syncsave.settle(self.home, *self.read_head(result["step"]), now=self.at(3))
        self.assertEqual(again["action"], syncsave.WRITE)
        self.assertNotRecorded()
        # Made honestly this time: the head is read once more, and only then is the save recorded.
        reply = self.fake.default.run_code_step(again["step"])
        result = syncsave.confirm(self.home, version_of(reply, syncids.head_path(self.rec)), now=self.at(4))
        self.assertEqual(result["action"], syncsave.READ_HEAD)
        self.assertNotRecorded()
        done = syncsave.settle(self.home, *self.read_head(result["step"]), now=self.at(4))
        self.assertEqual((done["action"], done["version"]), (syncsave.CONFIRMED, 1))
        self.assertEqual(syncstate.read_base(self.home)["head"]["plan"], head_of(self.fake, self.rec)["plan"])
        self.assertFalse(sync.status_brief(self.home)["unsaved"])

    def test_through_the_command_line_the_false_confirm_leaves_the_folder_unsaved_and_the_next_save_lands(self):
        home = os.path.join(self.tmp, "Ben")
        profile = os.path.join(self.tmp, "profile.json")
        with open(profile, "w", encoding="utf-8") as handle:
            json.dump({"name": "Ben"}, handle)
        self.assertEqual(command(["init", "--profile-file", profile], home=home, now=self.at(0))[0], 0)
        code, linked = command(["sync", "link", "--slug", self.fake.slug, "--new"], home=home, now=self.at(1))
        self.assertEqual((code, linked["step"]), (0, "write"))
        rec = syncstate.read_link(home)["rec"]
        code, reply = command(["sync", "next", "--wrote", "1"], home=home, now=self.at(2))
        self.assertEqual((code, reply["step"]), (0, "read"))
        self.assertIsNone(self.fake.document(syncids.head_path(rec)))
        for name in ("status", "open"):
            brief = command([name], home=home, now=self.at(2))[1]["sync"]
            self.assertIs(brief["unsaved"], True, name)
        # The tutor now follows the steps as printed: the head is created, and the folder is saved.
        tutor = D.Tutor(self.fake, self.fake.default, home=home, now=self.at(3))
        self.assertEqual(tutor.follow({key: value for key, value in reply.items() if key != "ok"})["step"], "ready")
        self.assertEqual(tutor.said, [])
        self.assertIsNotNone(self.fake.document(syncids.head_path(rec)))
        self.assertEqual(command(["status"], home=home, now=self.at(4))[1]["sync"],
                         {"linked": True, "unsaved": False, "unknown_outcome": False})

    def test_a_confirm_run_again_and_again_on_a_first_save_of_several_calls_never_records_it(self):
        # C356: this test used to report the number 1 with nothing else, and accepted that each
        # report marked the next call as made, so that only the commit call was printed again. A
        # report now names its call, and one run again prints the call in flight again.
        self.small_calls(1)
        result = syncsave.plan(self.home, now=self.at(2))
        calls = syncstate.read_plan(self.home)["calls"]
        self.assertGreater(len(calls), 2)
        self.assertEqual([call["confirm_version"] for call in calls], [1] * len(calls))
        self.fake.default.run_code_step(result["step"])       # call 1 is made; no later call is
        first = syncsave.call_mark(calls[0])
        for _ in calls:
            self.assertEqual(result["action"], syncsave.WRITE)
            result = syncsave.confirm(self.home, 1, now=self.at(2), call=first)
            self.assertEqual(result["step"]["retry_key"], calls[1]["retry_key"], "the second call, not a later one")
        self.assertEqual([call["status"] for call in syncstate.read_plan(self.home)["calls"]],
                         [syncsave.CALL_DONE, syncsave.CALL_SENT] + [syncsave.CALL_WAITING] * (len(calls) - 2))
        self.assertNotRecorded()
        self.assertIsNone(self.fake.document(syncids.head_path(self.rec)))
        # The head is not there: the call never made is printed again, and nothing is recorded yet.
        check = syncsave.check(self.home)
        self.assertEqual(check["action"], syncsave.READ_HEAD)
        again = syncsave.settle(self.home, *self.read_head(check["step"]), now=self.at(3))
        self.assertEqual(again["action"], syncsave.WRITE)
        self.assertEqual(again["step"]["retry_key"], calls[1]["retry_key"])
        self.assertNotRecorded()

    def test_each_write_step_of_a_save_of_several_calls_names_its_call(self):
        self.small_calls(1)
        result = syncsave.plan(self.home, now=self.at(2))
        calls = syncstate.read_plan(self.home)["calls"]
        marks = [syncsave.call_mark(call) for call in calls]
        self.assertEqual(len(set(marks)), len(calls))
        for call, mark in zip(calls, marks):
            self.assertEqual(result["action"], syncsave.WRITE)
            self.assertEqual(result["step"]["then"], "sync next --wrote <the version the reply gives for %s> --call %s"
                             % (call["confirm_path"], mark))
            self.assertRegex(mark, r"^[0-9a-f]{8}$")
            reply = self.fake.default.run_code_step(result["step"])
            result = syncsave.confirm(self.home, version_of(reply, call["confirm_path"]), now=self.at(2), call=mark)
        self.assertEqual(result["action"], syncsave.READ_HEAD, "a first save: the head decides")

    def test_a_write_step_of_a_save_of_one_call_is_printed_as_before(self):
        result = syncsave.plan(self.home, now=self.at(2))
        self.assertEqual(len(syncstate.read_plan(self.home)["calls"]), 1)
        self.assertEqual(result["step"]["then"], "sync next --wrote <the version the reply gives for %s>"
                         % syncids.head_path(self.rec))

    def test_a_report_that_does_not_name_its_call_is_refused_with_nothing_changed(self):
        self.small_calls(1)
        result = syncsave.plan(self.home, now=self.at(2))
        self.fake.default.run_code_step(result["step"])
        before = snapshot(syncstate.sync_dir(self.home))
        with self.assertRaises(EttaError) as caught:
            syncsave.confirm(self.home, 1, now=self.at(2))
        self.assertEqual(caught.exception.code, "E_USAGE")
        self.assertIn("--call", caught.exception.message)
        self.assertTrue(caught.exception.fix.endswith("Nothing was changed."))
        self.assertEqual(snapshot(syncstate.sync_dir(self.home)), before)
        # Through the command line, where the tutor meets it.
        code, reply = command(["sync", "next", "--wrote", "1"], home=self.home, now=self.at(2))
        self.assertEqual((code, reply["code"]), (2, "E_USAGE"), reply)
        code, reply = command(["sync", "next", "--call", "0a1b2c3d"], home=self.home, now=self.at(2))
        self.assertEqual((code, reply["code"]), (2, "E_USAGE"), reply)
        self.assertEqual(snapshot(syncstate.sync_dir(self.home)), before)
        mark = syncsave.call_mark(syncstate.read_plan(self.home)["calls"][0])
        code, reply = command(["sync", "next", "--wrote", "1", "--call", mark], home=self.home, now=self.at(2))
        self.assertEqual((code, reply["step"]), (0, "write"))

    def test_a_report_naming_a_call_the_plan_does_not_await_reads_the_head(self):
        self.small_calls(1)
        result = syncsave.plan(self.home, now=self.at(2))
        calls = syncstate.read_plan(self.home)["calls"]
        self.fake.default.run_code_step(result["step"])
        # The mark of a call not printed yet, and a mark of no call at all: neither is taken.
        for mark in (syncsave.call_mark(calls[2]), "00000000"):
            answer = syncsave.confirm(self.home, 1, now=self.at(2), call=mark)
            self.assertEqual((answer["action"], answer["why"]), (syncsave.READ_HEAD, syncsave.WHY_MISMATCH))
            self.assertEqual(syncstate.read_plan(self.home)["calls"][0]["status"], syncsave.CALL_SENT)
        self.assertNotRecorded()

    def test_an_honest_first_save_costs_one_read_of_the_head(self):
        self.first_save()
        self.assertEqual(self.head_reads(), 1)
        self.assertEqual(syncstate.read_base(self.home)["version"], 1)
        self.assertEqual(head_of(self.fake, self.rec)["gen"], 1)
        self.assertFalse(sync.status_brief(self.home)["unsaved"])

    def test_an_honest_first_save_of_several_calls_reads_the_head_once_at_its_commit(self):
        self.small_calls(2)
        self.first_save()
        self.assertEqual(self.head_reads(), 1)
        self.assertGreater(self.computer.writes, 1)
        reader = self.phone()
        self.assertEqual(reader.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertEqual(reader.said, [])

    def test_a_later_save_is_still_confirmed_by_its_number_with_no_read(self):
        self.first_save()
        reads = self.head_reads()
        self.note_and_save(self.computer, "A second save.", self.at(10))
        self.assertEqual(self.head_reads(), reads)
        self.assertEqual(self.fake.document(syncids.head_path(self.rec))["version"], 2)
        self.assertEqual(syncstate.read_base(self.home)["version"], 2)

    def test_a_wrong_number_on_a_first_save_still_reads_the_head_as_a_mismatch(self):
        syncsave.plan(self.home, now=self.at(2))
        result = syncsave.confirm(self.home, 7, now=self.at(2))
        self.assertEqual((result["action"], result["why"]), (syncsave.READ_HEAD, syncsave.WHY_MISMATCH))

    def test_a_first_save_whose_reply_was_lost_is_settled_by_the_head_as_before(self):
        result = syncsave.plan(self.home, now=self.at(2))
        self.fake.default.run_code_step(result["step"])       # the write was made; its reply never came
        asked = syncsave.check(self.home)
        done = syncsave.settle(self.home, *self.read_head(asked["step"]), now=self.at(3))
        self.assertEqual(done["action"], syncsave.CONFIRMED)


# --- 2. nothing is recorded in a folder while a load is half moved into it --------------------------------

class WhileALoadIsHalfMovedIn(ReviewTest):

    def setUp(self):
        ReviewTest.setUp(self)
        self.first_save()

    def interrupt_the_computers_load(self):
        """The phone saves a note; the computer's next sitting stops while that load is being
        moved into its folder, after the first file."""
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.note_and_save(phone, "From the phone.", self.at(61))
        real = store.write_raw
        moved = []

        def stops_after_one(*args, **kwargs):
            if os.path.abspath(args[0]) == self.home and not args[1].startswith(syncids.SYNC_DIR):
                moved.append(args[1])
            if len(moved) > 1:
                raise OSError("the session ended")
            return real(*args, **kwargs)

        self.computer.now = self.at(90)
        with mock.patch.object(store, "write_raw", stops_after_one):
            with self.assertRaises(OSError):
                self.computer.start()
        self.assertIsNotNone(syncstate.apply_pending(self.home))
        return phone

    def assertRefused(self, argv, home=None, when=None):
        home = home or self.home
        before = snapshot(home)
        code, out = command(argv, home=home, now=when or self.at(91))
        self.assertEqual((code, out.get("ok"), out.get("code")), (2, False, UNFINISHED), (argv, out))
        self.assertIn("`sync next` first", out["fix"])
        self.assertIn("Nothing was changed", out["fix"])
        self.assertEqual(snapshot(home), before, argv)
        return out

    def test_a_note_is_refused_and_is_kept_once_the_load_is_finished(self):
        self.interrupt_the_computers_load()
        note = self.note_file("Added after the interrupted load.")
        self.assertRefused(["note", "--file", note])
        self.assertNotIn("Added after the interrupted load.", notes_of(self.home))
        # `sync next`, as the refusal says: the load is finished, and the same command then works.
        self.computer.now = self.at(92)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertIsNone(syncstate.apply_pending(self.home))
        code, out = command(["note", "--file", note], home=self.home, now=self.at(93))
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.computer.now = self.at(94)
        self.assertEqual(self.computer.follow(dict(out["sync"]["step"], home=self.home))["step"], "ready")
        self.assertEqual(notes_of(self.home), ["From the phone.", "Added after the interrupted load."])
        # Nothing was written over: a third device sees both notes.
        tablet = self.phone("tablet", when=self.at(120))
        self.assertEqual(tablet.start(slug=self.fake.slug, root=os.path.join(self.tmp, "tablet"))["step"], "ready")
        self.assertEqual(notes_of(tablet.home), ["From the phone.", "Added after the interrupted load."])

    def test_every_command_that_reads_or_records_is_refused_with_nothing_changed(self):
        self.interrupt_the_computers_load()
        for argv in (["status"], ["session"], ["forecast"], ["mistakes"], ["quiz", "status"],
                     ["placement", "skip"], ["lesson", "start", "alg_001"], ["set", "daily_goal_minutes", "20"],
                     ["dashboard"], ["export"], ["rebuild"], ["project", "list"], ["concept", "alg_001"]):
            self.assertRefused(argv)

    def test_the_commands_that_finish_the_load_or_only_look_still_run(self):
        self.interrupt_the_computers_load()
        for argv in (["open"], ["doctor"], ["selfcheck"]):
            code, out = command(argv, home=self.home, now=self.at(91))
            self.assertEqual((code, out.get("ok")), (0, True), (argv, out))
            self.assertIsNotNone(syncstate.apply_pending(self.home), argv)
        code, out = command(["open", "--root", self.tmp], now=self.at(91))
        self.assertEqual((code, out.get("found")), (0, 1), out)
        # A sync command is never stopped by this check: what it says is its own.
        code, out = command(["sync", "status"], home=self.home, now=self.at(91))
        self.assertNotIn("`sync next` first", out.get("fix", ""))
        code, out = command(["sync", "next"], home=self.home, now=self.at(92))
        self.assertEqual(code, 0, out)
        self.assertIsNone(syncstate.apply_pending(self.home))

    def test_open_records_no_curriculum_upgrade_until_the_load_is_finished(self):
        # C015: `open` runs while a load is half moved in, and it used to record a curriculum
        # change it found there: a history line and a state written into the half-moved folder.
        self.interrupt_the_computers_load()
        before = snapshot(self.home)
        with mock.patch.object(constants, "CURRICULUM_VERSION", constants.CURRICULUM_VERSION + 1):
            code, out = command(["open"], home=self.home, now=self.at(91))
            self.assertEqual((code, out.get("ok")), (0, True), out)
            self.assertNotIn("curriculum_upgrade", out)
            self.assertNotIn("dirty", out)
            self.assertEqual(snapshot(self.home), before, "open changed nothing in the half-moved folder")
            # `sync next` finishes the load, and only then is the change recorded, once.
            self.computer.now = self.at(92)
            self.assertEqual(self.computer.next()["step"], "ready")
            self.assertIsNone(syncstate.apply_pending(self.home))
            code, out = command(["open"], home=self.home, now=self.at(93))
            self.assertEqual((code, out.get("ok")), (0, True), out)
            self.assertIn("curriculum_upgrade", out)
            code, again = command(["open"], home=self.home, now=self.at(94))
            self.assertNotIn("curriculum_upgrade", again)
        kinds = [event["type"] for event in D.events(self.home)]
        self.assertEqual(kinds.count("curriculum_upgrade"), 1)
        self.assertEqual(store.repeated_seqs(self.home), [])
        self.assertEqual(notes_of(self.home), ["From the phone."])

    def test_the_start_of_a_sitting_is_never_blocked(self):
        # What SKILL.md says to run at the start: open, then `sync next --start`, then status.
        self.interrupt_the_computers_load()
        code, opened = command(["open"], home=self.home, now=self.at(91))
        self.assertEqual((code, opened["sync"]["linked"]), (0, True), opened)
        code, reply = command(["sync", "next", "--start", "--surface", "code"], home=self.home, now=self.at(92))
        self.assertEqual(code, 0, reply)
        self.computer.now = self.at(92)
        self.assertEqual(self.computer.follow({key: value for key, value in reply.items() if key != "ok"})["step"],
                         "ready")
        code, status = command(["status"], home=self.home, now=self.at(93))
        self.assertEqual((code, status["sync"]), (0, {"linked": True, "unsaved": False, "unknown_outcome": False}))
        self.assertEqual(notes_of(self.home), ["From the phone."])

    def test_a_marker_that_cannot_be_read_still_refuses_until_sync_next_has_settled_it(self):
        with open(os.path.join(self.home, syncids.SYNC_DIR, syncstate.APPLY_FILE), "w", encoding="utf-8") as handle:
            handle.write("{ not JSON")
        self.assertRefused(["note", "--file", self.note_file("Too early.")])
        self.computer.now = self.at(92)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertIsNone(syncstate.apply_pending(self.home))
        self.assertEqual(command(["status"], home=self.home, now=self.at(93))[0], 0)

    def test_a_join_that_stopped_while_its_files_were_moved_refuses_a_note_and_is_then_finished(self):
        # The folder of the review's third finding: a twin of the folder, joined to the record
        # with both sides combined, stopped after the first file of the record was moved in. It
        # has no link.json yet, and its history and its state come from two different records.
        twin = os.path.join(self.tmp, "Twin")
        shutil.copytree(self.home, twin, ignore=shutil.ignore_patterns(syncids.SYNC_DIR))
        D.note(twin, "Only in the old folder.", self.at(20))
        self.note_and_save(self.computer, "Only in the record.", self.at(21))
        laptop = D.Tutor(self.fake, self.fake.surface("laptop"), home=twin, now=self.at(30))
        laptop.follow(sync.begin_join_load(twin, self.fake.slug, self.rec, surface="code", now=self.at(30)))
        details = sync.join_details(twin, label="laptop", now=self.at(31))
        real = store.write_raw
        moved = []

        def stops_after_one(*args, **kwargs):
            if os.path.abspath(args[0]) == twin and not args[1].startswith((syncids.SYNC_DIR, "exports/")):
                moved.append(args[1])
            if len(moved) > 1:
                raise OSError("the session ended")
            return real(*args, **kwargs)

        with mock.patch.object(store, "write_raw", stops_after_one):
            with self.assertRaises(OSError):
                syncjoin.join(twin, choice=syncjoin.COMBINE, incoming=syncload.record_dir(twin),
                              head=details["sync"]["head"], now=self.at(31), details=details, keep_marker=True)
        self.assertIsNotNone(syncstate.apply_pending(twin))
        self.assertIsNone(syncstate.read_link(twin))
        self.assertRefused(["note", "--file", self.note_file("Recorded too early.")], home=twin, when=self.at(32))
        self.assertRefused(["status"], home=twin, when=self.at(32))
        # The commands that still run change nothing the join minds: it can still be finished.
        for argv in (["open"], ["doctor"]):
            code, out = command(argv, home=twin, now=self.at(33))
            self.assertEqual((code, out.get("ok")), (0, True), (argv, out))
        # C015: not even when `open` finds a curriculum change waiting to be recorded. What it
        # wrote then made the join refuse to finish, every time.
        before = snapshot(twin)
        with mock.patch.object(constants, "CURRICULUM_VERSION", constants.CURRICULUM_VERSION + 1):
            code, out = command(["open"], home=twin, now=self.at(34))
        self.assertEqual((code, out.get("ok")), (0, True), out)
        self.assertNotIn("curriculum_upgrade", out)
        self.assertEqual(snapshot(twin), before)
        # `sync next` finishes the join; then the note is recorded and saved with the rest.
        laptop.now = self.at(40)
        self.assertEqual(laptop.next()["step"], "ready")
        self.assertEqual(syncstate.read_link(twin)["rec"], self.rec)
        code, out = command(["note", "--file", self.note_file("Recorded after the join.")], home=twin,
                            now=self.at(41))
        self.assertEqual((code, out["ok"]), (0, True), out)
        laptop.now = self.at(42)
        self.assertEqual(laptop.follow(dict(out["sync"]["step"], home=twin))["step"], "ready")
        self.assertEqual(sorted(notes_of(twin)),
                         ["Only in the old folder.", "Only in the record.", "Recorded after the join."])
        self.computer.now = self.at(50)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertEqual(sorted(notes_of(self.home)), sorted(notes_of(twin)))

    def test_a_folder_with_no_load_in_progress_is_not_touched_by_the_check(self):
        # Linked, nothing half moved in.
        code, out = command(["note", "--file", self.note_file("An ordinary note.")], home=self.home, now=self.at(5))
        self.assertEqual((code, out["ok"]), (0, True), out)
        # Kept on its own, with no .etta-sync/ at all.
        alone = D.new_learner(os.path.join(self.tmp, "Alone"), "Cy", self.at(0))
        code, out = command(["note", "--file", self.note_file("A note in a folder kept on its own.")], home=alone,
                            now=self.at(5))
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertNotIn("sync", out)
        self.assertFalse(os.path.exists(os.path.join(alone, syncids.SYNC_DIR)))
        # No folder at all.
        self.assertEqual(command(["concept", "alg_001"])[0], 0)

    def test_the_names_written_out_in_etta_py_are_the_sync_modules_own(self):
        self.assertEqual(etta.SYNC_APPLY_FILE, syncstate.APPLY_FILE)
        self.assertEqual(etta.SYNC_LOAD_UNFINISHED, syncstate.LOAD_UNFINISHED)
        parser = etta.build_parser()
        for name in etta.RUN_WHILE_LOAD_UNFINISHED:
            self.assertEqual(parser.parse_args(["sync", "status"] if name == "sync" else [name]).command, name)

    def test_the_refusal_imports_no_sync_module(self):
        self.interrupt_the_computers_load()
        script = ("import json, sys\n"
                  "sys.path.insert(0, sys.argv[1])\n"
                  "import etta\n"
                  "code, out = etta.run(['--home', sys.argv[2], 'status'])\n"
                  "loaded = sorted(name for name in sys.modules if name.startswith(('ettalib.sync', 'ettalib.replay'))"
                  " and name != 'ettalib.syncids')\n"
                  "print(json.dumps([code, out.get('code'), loaded]))\n")
        done = subprocess.run([sys.executable, "-B", "-c", script, _paths.SCRIPTS_DIR, self.home],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=self.tmp, timeout=300)
        self.assertEqual(done.stderr, b"")
        self.assertEqual(json.loads(done.stdout.decode("utf-8")), [2, UNFINISHED, []])

    def test_the_tutors_notes_say_which_commands_run_and_what_to_do(self):
        # the table of problems moved to sync-problems.md (C102)
        with open(os.path.join(SKILL_DIR, "references", "sync-problems.md"), encoding="utf-8") as handle:
            notes = handle.read()
        row = [line for line in notes.splitlines() if "`%s`" % UNFINISHED in line]
        self.assertEqual(len(row), 1)
        for name in etta.RUN_WHILE_LOAD_UNFINISHED:
            self.assertIn("`%s`" % name, row[0])
        self.assertIn("`ETTA sync next`", row[0])


# --- 3. the store's error line goes inside single quotes ---------------------------------------------------

class TheRefusedLineIsPastedInSingleQuotes(ReviewTest):

    HOSTILE = "version_mismatch: expected 2 $(touch ran-dollar) `touch ran-backtick` \"quoted\""

    def test_the_write_step_prints_single_quotes(self):
        self.assertEqual(syncsteps.IF_REFUSED, "sync next --refused '<the first line of the error>'")
        step = syncsave.plan(self.home, now=self.at(2))["step"]
        self.assertEqual(step["if_refused"], syncsteps.IF_REFUSED)
        self.assertNotIn('"', step["if_refused"])

    @unittest.skipUnless(os.name == "posix", "needs a POSIX shell")
    def test_a_shell_runs_nothing_that_the_pasted_line_holds(self):
        # The tutor fills in the placeholder as references/sync.md says, and a shell reads the
        # command. `set --` stands for the engine here: it takes the words and runs nothing.
        typed = syncsteps.IF_REFUSED.replace("<the first line of the error>", self.HOSTILE.replace("'", ""))
        done = subprocess.run(["sh", "-c", "set -- %s; printf '%%s' \"$4\"" % typed], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=self.tmp, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertEqual(done.stdout.decode("utf-8"), self.HOSTILE)
        self.assertEqual([name for name in os.listdir(self.tmp) if name.startswith("ran-")], [])
        # The same line inside double quotes, as the step used to print it, is what ran them.
        old = 'sync next --refused "%s"' % self.HOSTILE.replace('"', "'")
        subprocess.run(["sh", "-c", "set -- %s" % old], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       cwd=self.tmp, timeout=60)
        self.assertEqual(sorted(name for name in os.listdir(self.tmp) if name.startswith("ran-")),
                         ["ran-backtick", "ran-dollar"])

    def test_a_line_without_its_single_quotes_is_classified_the_same(self):
        line = "version_mismatch: document 'etta/x/p/head' expected 2, found 3"
        self.assertEqual(syncsteps.classify_refusal(line.replace("'", "")), syncsteps.classify_refusal(line))
        self.assertEqual(syncsteps.classify_refusal(line.replace("'", "")), syncsteps.VERSION_CONFLICT)

    def test_the_drivers_tutor_fills_the_placeholder_inside_either_kind_of_quote(self):
        for text in (syncsteps.IF_REFUSED, 'sync next --refused "<the first line of the error>"'):
            self.assertEqual(D.parse_command(text, lambda words: "rate_limited: slow down"),
                             {"refused": "rate_limited: slow down"})

    def test_a_refusal_still_goes_through_the_printed_command(self):
        # Another device saves first: the computer's write is refused, and the tutor runs the
        # step's if_refused as printed. The sitting ends saved, with both notes.
        self.first_save()
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        D.note(self.home, "From the computer.", self.at(70))
        self.computer.now = self.at(70)
        field = sync.reply_field(self.home, recorded=True, now=self.at(70), cur=D.CUR)
        self.note_and_save(phone, "From the phone.", self.at(71))
        self.computer.now = self.at(72)
        self.assertEqual(self.computer.follow(dict(field["step"], home=self.home))["step"], "ready")
        self.assertEqual(sorted(notes_of(self.home)), ["From the computer.", "From the phone."])
        self.assertFalse(sync.status_brief(self.home)["unsaved"])

    def test_the_usage_text_and_the_tutors_notes_say_single_quotes(self):
        with self.assertRaises(EttaError) as caught:
            sync.next_step(home=self.home, refused="   ", now=self.at(2), cur=D.CUR)
        self.assertEqual(caught.exception.code, "E_USAGE")
        self.assertIn("in single quotes", caught.exception.message)
        self.assertIn("sync next --refused '<first line>'", sync.__doc__)
        with open(os.path.join(SKILL_DIR, "references", "sync.md"), encoding="utf-8") as handle:
            notes = handle.read()
        self.assertIn("leave out any single quote in it", notes)
        self.assertNotIn("change any double quote", notes)


# --- 4. a closing save that --check settles is still a closing save -----------------------------------------

class ACheckKeepsAClosingSaveClosing(ReviewTest):

    def setUp(self):
        ReviewTest.setUp(self)
        self.first_save()

    def closing_save_cut_off(self):
        """A closing save whose write step was printed and never made (the turn was cut off)."""
        self.note_and_save(self.computer, "Remember this.", self.at(5))
        D.chart(self.home, "last", "a chart drawn at the end", self.at(8))
        self.computer.now = self.at(9)
        step = self.computer.call({"closing": True})
        self.assertEqual(step["step"], "write")

    def mine(self):
        device = syncstate.read_link(self.home)["device"]
        return [item for item in head_of(self.fake, self.rec)["open"] if item["device"] == device][0]

    def asked_on_the_phone(self):
        """Whether a phone starting 8 minutes later asks if a session is still open elsewhere."""
        phone = self.phone(when=self.at(20))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        return sync.PRESENCE_QUESTION in phone.said

    def test_continued_with_check_the_sitting_is_saved_as_closed(self):
        self.closing_save_cut_off()
        self.computer.now = self.at(12)
        self.assertEqual(self.computer.check()["step"], "ready")
        self.assertEqual(self.mine()["closed"], 1)
        self.assertFalse(sync.status_brief(self.home)["unsaved"])
        self.assertFalse(self.asked_on_the_phone())

    def test_continued_with_check_through_the_command_line(self):
        self.closing_save_cut_off()
        code, reply = command(["sync", "next", "--check"], home=self.home, now=self.at(12))
        self.assertEqual(code, 0, reply)
        self.computer.now = self.at(12)
        self.assertEqual(self.computer.follow({key: value for key, value in reply.items() if key != "ok"})["step"],
                         "ready")
        self.assertEqual(self.mine()["closed"], 1)

    def test_continued_in_the_other_two_ways_it_is_closed_as_before(self):
        for how in ({}, {"lost": True}):
            with self.subTest(how=how):
                self.closing_save_cut_off()
                self.computer.now = self.computer.now + timedelta(minutes=1)
                self.assertEqual(self.computer.run(dict(how))["step"], "ready")
                self.assertEqual(self.mine()["closed"], 1)

    def test_a_check_after_an_ordinary_save_does_not_close_the_sitting(self):
        D.note(self.home, "Mid-sitting.", self.at(5))
        field = sync.reply_field(self.home, recorded=True, now=self.at(5), cur=D.CUR)
        self.assertEqual(field["step"]["step"], "write")      # printed, and never made
        self.computer.now = self.at(12)
        self.assertEqual(self.computer.check()["step"], "ready")
        self.assertEqual(self.mine()["closed"], 0)
        self.assertTrue(self.asked_on_the_phone())

    def test_a_closing_save_that_finished_does_not_close_a_later_check(self):
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.closing()["step"], "ready")
        self.assertEqual(self.mine()["closed"], 1)
        # A new sitting's work, its save cut off, then --check: an ordinary save again.
        D.note(self.home, "The next sitting.", self.at(40))
        field = sync.reply_field(self.home, recorded=True, now=self.at(40), cur=D.CUR)
        self.assertEqual(field["step"]["step"], "write")
        self.computer.now = self.at(41)
        self.assertEqual(self.computer.check()["step"], "ready")
        self.assertEqual(self.mine()["closed"], 0)


if __name__ == "__main__":
    unittest.main()
